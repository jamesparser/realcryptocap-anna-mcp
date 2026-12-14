"""RealCryptoCap Market Brief Executa for Anna AI OS.

Free core (no AI, zero Energy): get_market_overview (Top 50 real-cap table,
movers, sparklines, instant rule-based summary), get_watchlist_updates (what
changed since the last visit), get_news, get_price, get_24h_change.
Optional AI extra: get_ai_summary asks the Anna host LLM (sampling) to write a
short brief; the UI shows its Energy estimate and asks before running it.

Stdlib only. No third-party dependencies, so the Cloud Agent can spawn it with
no install step beyond the plugin file itself.
"""

import json
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

RCI_BASE = "https://realcryptocap.com"
# Free tier: bounded calls per calendar day against realcryptocap.com.
# Pro/Ultra customers pass RCI_API_KEY and skip the budget.
FREE_DAILY_BUDGET = 600
UNIVERSE_TTL = 45  # seconds; repeat views reuse one fetch

MANIFEST = {
    "name": "tool-jasonparser-realcryptocap-market-brief-srwkkp4n",
    "display_name": "RealCryptoCap Market Brief",
    "version": "0.2.0",
    "icon": "📈",
    "category": "data",
    "homepage": "https://realcryptocap.com/api",
    "license": "MIT",
    "description": (
        "Free crypto market dashboard: Top 50 by real market cap, watchlist with 1h/24h/7d/30d change, "
        "24h range, sparklines, movers, news and since-last-visit changes, all without AI. "
        "Optional AI-composed briefs. "
        "Real market cap methodology excludes stablecoins, wrapped/staked receipts, "
        "and tokenized assets. RealCryptoCap MCP for any agent: realcryptocap.com/api"
    ),
    "author": "Node0 Data Systems / RealCryptoCap <contact@realcryptocap.com>",
    "host_capabilities": ["llm.sample"],
    "tools": [
        {
            "name": "get_price",
            "description": (
                "Get current USD price, market cap, and rank for one or more native "
                "cryptocurrencies. Stablecoins, wrapped/staked receipts and tokenized "
                "assets are excluded by the RealCryptoCap filter. Pass coin names, ids "
                "or tickers such as bitcoin, eth, solana."
            ),
            "timeout": 90,
            "parameters": [
                {"name": "coin_ids", "type": "string", "required": False, "description": "Comma separated coins (name, id or ticker), e.g. 'bitcoin,ethereum' or 'btc,eth'. Default 'bitcoin'."}
            ],
        },
        {
            "name": "get_24h_change",
            "description": (
                "Get 24 hour price change percent, 24h high/low, and 24h volume for "
                "one or more native cryptocurrencies."
            ),
            "timeout": 90,
            "parameters": [
                {"name": "coin_ids", "type": "string", "required": False, "description": "Comma separated coins (name, id or ticker), e.g. 'bitcoin,ethereum' or 'btc,eth'. Default 'bitcoin'."}
            ],
        },
        {
            "name": "get_market_overview",
            "description": (
                "Free market dashboard data, no AI call: the Top 50 native coins by RealCryptoCap real market "
                "cap with price, rank, market cap, volume, 1h/24h/7d/30d change, 24h high/low, all-time high, "
                "circulating supply and a 7d sparkline; total real market cap, breadth (up/down count), top "
                "gainers and losers, and an instant rule-based market summary."
            ),
            "timeout": 60,
            "parameters": [
                {"name": "coin_ids", "type": "string", "required": False, "description": "Optional watchlist (comma separated names, ids or tickers) to summarise in the instant summary."},
                {"name": "spark", "type": "string", "required": False, "description": "'1' (default) to include 7d sparklines, '0' to omit."},
            ],
        },
        {
            "name": "get_news",
            "description": "Latest crypto headlines with source, UTC time and link, optionally filtered to coins. No AI call.",
            "timeout": 45,
            "parameters": [
                {"name": "coin_ids", "type": "string", "required": False, "description": "Optional comma separated coins to filter headlines by."},
                {"name": "limit", "type": "string", "required": False, "description": "Max headlines, default 20."},
            ],
        },
        {
            "name": "get_watchlist_updates",
            "description": (
                "What changed for the user's watchlist since their last visit: price now vs at last visit, "
                "24h change, highlights (big moves, at 24h high/low) and the headlines mentioning each coin "
                "published since then, each with source link and UTC timestamp. No AI call; fast."
            ),
            "timeout": 60,
            "parameters": [
                {"name": "coin_ids", "type": "string", "required": False, "description": "Comma separated coins of the watchlist (name, id or ticker)."},
                {"name": "since", "type": "string", "required": False, "description": "Last visit time, ISO-8601 or epoch ms. Omit for the last 48h of news."},
                {"name": "prev_prices", "type": "string", "required": False, "description": "JSON object of coin id -> price at last visit."},
            ],
        },
        {
            "name": "get_ai_summary",
            "description": (
                "Compose an AI market brief from live RealCryptoCap data. Fetches "
                "prices, 24h change and 24h range plus headline news (with links), then "
                "asks the Anna host LLM to write a short brief: bias, key levels (24h "
                "low/high, stated basis) and what to watch. Returns the brief, a data "
                "timestamp and source notes."
            ),
            "timeout": 90,
            "parameters": [
                {"name": "coin_ids", "type": "string", "required": False, "description": "Comma separated coins to focus on (name, id or ticker). Default 'bitcoin,ethereum'."},
                {"name": "style", "type": "string", "required": False, "description": "Brief length: 'short' (default, ~120 words) or 'detailed' (~220 words)."},
                {"name": "focus", "type": "string", "required": False, "description": "Emphasis: 'balanced' (default), 'levels' (price action and 24h range) or 'news' (headlines)."},
            ],
        },
    ],
}

# ---------------------------------------------------------------- free tier
_budget_lock = threading.Lock()
_budget = {"day": "", "used": 0}


def _api_key():
    import os

    return (os.environ.get("RCI_API_KEY") or "").strip()


def _charge_free_call():
    """Enforce the free-tier daily budget. Raises when exhausted."""
    if _api_key():
        return
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with _budget_lock:
        if _budget["day"] != day:
            _budget["day"] = day
            _budget["used"] = 0
        if _budget["used"] >= FREE_DAILY_BUDGET:
            raise RuntimeError(
                "Free tier limit reached for today. Try again tomorrow, or use RealCryptoCap "
                "directly in your own agent with the RealCryptoCap MCP: https://realcryptocap.com/api"
            )
        _budget["used"] += 1


# ---------------------------------------------------------------- http
def _get_json(path_or_url):
    url = path_or_url if path_or_url.startswith("http") else RCI_BASE + path_or_url
    req = urllib.request.Request(url, headers={"accept": "application/json", "user-agent": "RealCryptoCap-Anna/0.1"})
    key = _api_key()
    if key and "/api/v1/" in url:
        req.add_header("Authorization", "Bearer " + key)
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8"))


# RealCryptoCap brand filter: real market cap excludes stablecoins, wrapped/staked
# receipts, tokenized assets and commodities. Keep this list in sync with the
# realcryptocap.com asset filter when the market adds new pegs.
_STABLE_IDS = {
    "tether", "usd-coin", "dai", "binance-usd", "frax", "true-usd", "gemini-dollar",
    "liquity-usd", "first-digital-usd", "paypal-usd", "usdd", "usds", "usd1", "usde",
    "ethena-usde", "wrapped-bitcoin", "weth", "wrapped-eeth", "wrapped-steth",
    "coinbase-wrapped-btc", "renbtc", "staked-ether", "rocket-pool-eth",
    "mantle-staked-ether", "tether-gold", "pax-gold", "lombard-staked-btc", "solv-btc",
}
_STABLE_NAME_RE = re.compile(
    r"usd|eur|gbp|jpy|dai|pax|gold|wrapped|staked|steth|weth|wbtc|tbill|treasury|stock|bond|tokenized|figr_|usyc|usdy|usdgo|rlusd|jaaa|ustb|bfusd|pyusd|usdf|usdg|eursafo|ousd|gho",
    re.I,
)


def _is_native(c):
    cid = (c.get("id") or "").lower()
    if cid in _STABLE_IDS:
        return False
    if _STABLE_NAME_RE.search(c.get("name") or "") or _STABLE_NAME_RE.search(c.get("symbol") or ""):
        return False
    return True


_uni_lock = threading.Lock()
_uni = {"at": 0.0, "coins": [], "raw": {}}


def _universe():
    """RealCryptoCap filtered native-coin list (Top 50), cached briefly."""
    with _uni_lock:
        if _uni["coins"] and time.time() - _uni["at"] < UNIVERSE_TTL:
            return _uni["coins"], _uni["raw"]
    rows = _get_json("/api/cg?topCoins=1&limit=300")
    coins = rows.get("coins") if isinstance(rows, dict) else rows
    raw = rows if isinstance(rows, dict) else {}
    coins = [c for c in (coins or []) if _is_native(c)]
    with _uni_lock:
        _uni.update({"at": time.time(), "coins": coins, "raw": raw})
    return coins, raw


def _spark(c, points=42):
    s = [x for x in (((c.get("sparkline_in_7d") or {}).get("price")) or []) if isinstance(x, (int, float))]
    if len(s) <= points:
        return [round(x, 8) for x in s]
    step = (len(s) - 1) / float(points - 1)
    return [round(s[int(round(i * step))], 8) for i in range(points)]


def _row(c, requested=None, spark=False):
    r = {
        "requested": requested or (c.get("id") or ""),
        "id": c.get("id"),
        "symbol": (c.get("symbol") or "").upper(),
        "name": c.get("name"),
        "price": c.get("current_price"),
        "market_cap": c.get("market_cap"),
        "rank": c.get("market_cap_rank"),
        "change_1h_pct": c.get("price_change_percentage_1h_in_currency"),
        "change_24h_pct": c.get("price_change_percentage_24h"),
        "change_7d_pct": c.get("price_change_percentage_7d_in_currency"),
        "change_30d_pct": c.get("price_change_percentage_30d_in_currency"),
        "high_24h": c.get("high_24h"),
        "low_24h": c.get("low_24h"),
        "volume_24h": c.get("total_volume"),
        "ath": c.get("ath"),
        "ath_change_pct": c.get("ath_change_percentage"),
        "circulating_supply": c.get("circulating_supply"),
        "max_supply": c.get("max_supply"),
        "last_updated": c.get("last_updated"),
        "levels": _levels(c),
    }
    if spark:
        r["spark_7d"] = _spark(c)
    return r


def _cg_markets(coin_ids):
    """Rows for the requested coins (matched by id, ticker or name) from the
    RealCryptoCap filtered native universe. Unknown coins come back not_found."""
    wanted = [c.lower() for c in coin_ids]
    coins, raw = _universe()
    _META["cached_at_ms"] = raw.get("cachedAt") or raw.get("universeTs")
    by_id = {}
    for c in coins:
        cid = (c.get("id") or "").lower()
        if cid:
            by_id[cid] = c
    for c in coins:
        for alias in ((c.get("symbol") or "").lower(), (c.get("name") or "").lower().replace(" ", "-"), (c.get("name") or "").lower()):
            if alias and alias not in by_id:
                by_id[alias] = c
    out = []
    seen = set()
    _META["aliases"] = {}
    for cid in wanted:
        c = by_id.get(cid)
        if not c:
            if cid not in seen:
                seen.add(cid)
                out.append({"id": cid, "requested": cid, "symbol": cid.upper(), "name": cid, "price": None, "not_found": True})
            continue
        canon = (c.get("id") or "").lower()
        if cid != canon:
            _META["aliases"][cid] = canon
        if canon in seen:
            continue
        seen.add(canon)
        out.append(_row(c, requested=cid))
    return out


def _range_pos(r):
    lo, hi, p = r.get("low_24h"), r.get("high_24h"), r.get("price")
    if all(isinstance(x, (int, float)) for x in (lo, hi, p)) and hi > lo:
        return max(0.0, min(100.0, (p - lo) / (hi - lo) * 100.0))
    return None


def _pct(v):
    return ("%+.2f%%" % v) if isinstance(v, (int, float)) else "n/a"


def _instant_summary(rows, watch):
    """Rule-based market summary. Pure computation, no AI."""
    if not rows:
        return "No market data right now."
    ups = [r for r in rows if isinstance(r.get("change_24h_pct"), (int, float)) and r["change_24h_pct"] > 0]
    downs = [r for r in rows if isinstance(r.get("change_24h_pct"), (int, float)) and r["change_24h_pct"] < 0]
    total = sum(r.get("market_cap") or 0 for r in rows)
    by_ch = sorted([r for r in rows if isinstance(r.get("change_24h_pct"), (int, float))], key=lambda r: r["change_24h_pct"])
    tone = "risk-on" if len(ups) >= len(rows) * 0.65 else "risk-off" if len(downs) >= len(rows) * 0.65 else "mixed"
    lines = [
        "Market is %s: %d of the Top %d native coins are up over 24h and %d are down. Combined real market cap %s."
        % (tone, len(ups), len(rows), len(downs), _fmt_usd(total) or "n/a")
    ]
    lead = [r for r in rows if (r.get("id") or "") in ("bitcoin", "ethereum")]
    if lead:
        lines.append(" ".join("%s %s (%s 24h, %s 7d)." % (r["name"], _fmt_usd(r.get("price")), _pct(r.get("change_24h_pct")), _pct(r.get("change_7d_pct"))) for r in lead))
    if by_ch:
        g, l = by_ch[-1], by_ch[0]
        lines.append("Top gainer: %s %s. Top loser: %s %s." % (g["name"], _pct(g["change_24h_pct"]), l["name"], _pct(l["change_24h_pct"])))
    for r in watch:
        if r.get("not_found"):
            continue
        pos = _range_pos(r)
        where = ""
        if pos is not None:
            where = " near its 24h high" if pos >= 85 else " near its 24h low" if pos <= 15 else " mid-range (%d%% of its 24h range)" % pos
        lines.append("%s %s, %s 24h,%s." % (r.get("symbol") or r.get("name"), _fmt_usd(r.get("price")), _pct(r.get("change_24h_pct")), where))
    return " ".join(lines)


def _market_overview(watch_ids, spark=True):
    coins, raw = _universe()
    _META["cached_at_ms"] = raw.get("cachedAt") or raw.get("universeTs")
    rows = [_row(c, spark=spark) for c in coins]
    rows.sort(key=lambda r: (r.get("rank") or 10 ** 6))
    watch = _cg_markets(watch_ids) if watch_ids else []
    valid = [r for r in rows if isinstance(r.get("change_24h_pct"), (int, float))]
    by_ch = sorted(valid, key=lambda r: r["change_24h_pct"])
    slim = lambda r: {k: r.get(k) for k in ("id", "symbol", "name", "price", "change_24h_pct", "rank")}
    return {
        "coins": rows,
        "count": len(rows),
        "total_real_market_cap": sum(r.get("market_cap") or 0 for r in rows),
        "breadth": {"up": sum(1 for r in valid if r["change_24h_pct"] > 0), "down": sum(1 for r in valid if r["change_24h_pct"] < 0)},
        "gainers": [slim(r) for r in by_ch[::-1][:5]],
        "losers": [slim(r) for r in by_ch[:5]],
        "watchlist": [{k: r.get(k) for k in ("requested", "id", "not_found")} for r in watch],
        "aliases": dict(_META.get("aliases") or {}),
        "instant_summary": _instant_summary(rows, watch),
        "meta": _data_meta(rows),
    }


_META = {}

SOURCES = [
    {"name": "RealCryptoCap", "url": "https://realcryptocap.com", "note": "Real market cap, rank and native-coin list (stablecoins, wrapped tokens and tokenized assets removed). Prices from HTX."},
    {"name": "Headlines", "note": "Each headline links to the original article with its publication time."},
]
SOURCE_NOTE = "RealCryptoCap (prices: HTX)"
LEVELS_NOTE = "Key levels = 24h low (support) and 24h high (resistance)."


def _levels(c):
    """Support/resistance with an explicit, reproducible basis."""
    hi, lo = c.get("high_24h"), c.get("low_24h")
    if isinstance(hi, (int, float)) and isinstance(lo, (int, float)) and hi > 0 and lo > 0:
        return {"support": lo, "resistance": hi, "basis": "24h low / 24h high"}
    spark = ((c.get("sparkline_in_7d") or {}).get("price")) or []
    last = [x for x in spark[-24:] if isinstance(x, (int, float))]
    if len(last) >= 6:
        return {"support": min(last), "resistance": max(last), "basis": "24h low / high from hourly 7d sparkline"}
    return None


def _iso_utc(ms_or_iso):
    if not ms_or_iso:
        return None
    try:
        if isinstance(ms_or_iso, (int, float)):
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms_or_iso / 1000.0))
        return str(ms_or_iso)[:19].replace(" ", "T") + "Z" if not str(ms_or_iso).endswith("Z") else str(ms_or_iso)[:19] + "Z"
    except Exception:
        return None


def _data_meta(rows):
    stamps = [r.get("last_updated") for r in rows if r.get("last_updated")]
    as_of = _iso_utc(_META.get("cached_at_ms")) or (max(stamps)[:19] + "Z" if stamps else None)
    return {
        "data_as_of_utc": as_of,
        "fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": SOURCE_NOTE,
        "levels_basis": LEVELS_NOTE,
        "source_url": "https://realcryptocap.com",
    }


def _market_analysis():
    try:
        return _get_json("/api/market-analysis")
    except Exception:
        return {}


def _news_headlines(limit=4):
    try:
        data = _get_json("/api/news")
        items = data.get("items") if isinstance(data, dict) else data
        out = []
        for it in (items or [])[:limit]:
            url = (it.get("url") or "").split("?utm_")[0].split("&utm_")[0]
            out.append(
                {
                    "title": it.get("title"),
                    "source": it.get("source"),
                    "date": it.get("date"),
                    "published_utc": _iso_utc(it.get("ts")),
                    "ts": it.get("ts"),
                    "summary": (it.get("description") or "")[:240],
                    "url": url if url.startswith("http") else None,
                }
            )
        return out
    except Exception:
        return []


def _news(coin_ids, limit):
    items = _news_headlines(60)
    rows = [r for r in _cg_markets(coin_ids) if not r.get("not_found")] if coin_ids else []
    out = []
    for n in items:
        tags = [r["symbol"] for r in rows if _mentions(n, r)]
        if rows and not tags:
            continue
        m = {k: n.get(k) for k in ("title", "source", "published_utc", "url", "summary")}
        m["coins"] = tags
        out.append(m)
    return out[:limit]


def _parse_since(v):
    """Accept epoch ms/seconds or ISO-8601; return epoch ms or None."""
    if v in (None, ""):
        return None
    try:
        f = float(v)
        return int(f if f > 1e11 else f * 1000)
    except (TypeError, ValueError):
        pass
    try:
        import datetime as _dt
        d = _dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return int(d.timestamp() * 1000)
    except Exception:
        return None


def _mentions(item, coin):
    text = " %s %s " % (item.get("title") or "", item.get("summary") or "")
    name = (coin.get("name") or "").strip()
    sym = (coin.get("symbol") or "").strip()
    if name and re.search(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(name), text, re.I):
        return True
    if sym and len(sym) >= 3 and re.search(r"(?<![A-Za-z$])\$?%s(?![A-Za-z])" % re.escape(sym), text):
        return True
    return False


def _watchlist_updates(ids, since_ms, prev_prices):
    rows = _cg_markets(ids)
    meta = _data_meta(rows)
    news = _news_headlines(60)
    now_ms = int(time.time() * 1000)
    coins = []
    for r in rows:
        if r.get("not_found"):
            coins.append({"id": r["id"], "requested": r.get("requested"), "not_found": True})
            continue
        p0 = (prev_prices or {}).get(r["id"])
        since_pct = ((r["price"] - p0) / p0 * 100.0) if (isinstance(p0, (int, float)) and p0 and r.get("price")) else None
        related = [
            {k: n.get(k) for k in ("title", "source", "published_utc", "url")}
            for n in news
            if _mentions(n, r) and (since_ms is None or (n.get("ts") or 0) > since_ms)
        ][:4]
        flags = []
        if since_pct is not None and abs(since_pct) >= 3:
            flags.append("moved %+.1f%% since your last visit" % since_pct)
        ch = r.get("change_24h_pct")
        if isinstance(ch, (int, float)) and abs(ch) >= 5:
            flags.append("%+.1f%% in 24h" % ch)
        lv = r.get("levels") or {}
        if lv and r.get("price"):
            if r["price"] <= lv["support"] * 1.005:
                flags.append("near its 24h low (within 0.5%)")
            elif r["price"] >= lv["resistance"] * 0.995:
                flags.append("near its 24h high (within 0.5%)")
        coins.append(
            {
                "requested": r.get("requested"), "id": r["id"], "name": r.get("name"), "symbol": r.get("symbol"), "rank": r.get("rank"),
                "price": r.get("price"), "price_at_last_visit": p0, "change_since_last_visit_pct": since_pct,
                "change_24h_pct": ch, "levels": r.get("levels"), "last_updated": r.get("last_updated"),
                "highlights": flags, "news": related,
            }
        )
    general = [
        {k: n.get(k) for k in ("title", "source", "published_utc", "url")}
        for n in news
        if since_ms is None or (n.get("ts") or 0) > since_ms
    ][:5]
    score = lambda c: (len(c.get("highlights") or []) * 10 + len(c.get("news") or []) * 3 + abs(c.get("change_since_last_visit_pct") or 0))
    coins.sort(key=score, reverse=True)
    return {
        "since_utc": _iso_utc(since_ms) if since_ms else None,
        "now_utc": _iso_utc(now_ms),
        "coins": coins,
        "market_news_since": general,
        "aliases": dict(_META.get("aliases") or {}),
        "meta": meta,
        "sources": SOURCES,
    }


# ---------------------------------------------------------------- sampling
_agent_requests = queue.Queue()
_host_responses = {}
_host_lock = threading.Lock()


_EOF = object()


def _reader():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if "method" in msg:
            _agent_requests.put(msg)
        else:
            with _host_lock:
                q = _host_responses.pop(msg.get("id"), None)
            if q is not None:
                q.put(msg)
    _agent_requests.put(_EOF)


def _send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _complete_sentences(text):
    t = (text or "").strip()
    if not t or t[-1] in ".!?\")'":
        return t
    cut = max(t.rfind(". "), t.rfind("! "), t.rfind("? "), t.rfind(".\n"))
    return t[: cut + 1].strip() if cut > len(t) * 0.25 else t.rstrip(",;: ") + "."


def _sample(invoke_id, prompt, max_tokens=450):
    """One host LLM completion. Raises on any sampling failure."""
    rid = str(uuid.uuid4())
    q = queue.Queue()
    with _host_lock:
        _host_responses[rid] = q
    _send(
        {
            "jsonrpc": "2.0",
            "id": rid,
            "method": "sampling/createMessage",
            "params": {
                "messages": [{"role": "user", "content": {"type": "text", "text": prompt}}],
                "maxTokens": max_tokens,
                "systemPrompt": (
                    "You are a crypto market analyst writing a short brief for a trader. "
                    "Be direct. State the bias first, then key levels, then what to watch. "
                    "No hype, no financial advice disclaimers, no bullet-point spam. "
                    "Use plain sentences. Follow the length asked for in the request and always finish your last sentence."
                ),
                "temperature": 0.3,
                "includeContext": "none",
                "metadata": {"executa_invoke_id": invoke_id},
            },
        }
    )
    resp = q.get(timeout=90)
    if "error" in resp:
        raise RuntimeError("sampling failed: " + str(resp["error"]))
    return _complete_sentences(resp["result"]["content"]["text"])


# ---------------------------------------------------------------- tools
def _parse_ids(raw, default, cap=8):
    raw = (raw or "").strip()
    if not raw:
        return list(default)
    ids = [p.strip().lower() for p in raw.split(",") if p.strip()]
    return ids[:cap] if ids else list(default)


def _fmt_usd(n):
    try:
        n = float(n)
    except Exception:
        return None
    if n >= 1_000_000_000_000:
        return "$%.2fT" % (n / 1_000_000_000_000)
    if n >= 1_000_000_000:
        return "$%.2fB" % (n / 1_000_000_000)
    if n >= 1_000_000:
        return "$%.2fM" % (n / 1_000_000)
    if n >= 1:
        return "$%s" % ("{:,.2f}".format(n))
    return "$%.6f" % n


def _lines_for(rows):
    out = []
    for r in rows:
        ch = r.get("change_24h_pct")
        ch_s = ("%+.2f%%" % ch) if isinstance(ch, (int, float)) else "n/a"
        out.append(
            "%s (%s): %s, 24h %s, cap %s, rank %s, support %s / resistance %s (basis: %s)"
            % (
                r.get("name") or r.get("id"),
                r.get("symbol") or "",
                _fmt_usd(r.get("price")) or "n/a",
                ch_s,
                _fmt_usd(r.get("market_cap")) or "n/a",
                r.get("rank") if r.get("rank") is not None else "n/a",
                _fmt_usd((r.get("levels") or {}).get("support")) or "n/a",
                _fmt_usd((r.get("levels") or {}).get("resistance")) or "n/a",
                (r.get("levels") or {}).get("basis") or "unavailable",
            )
        )
    return out


_PRO_ONLY_RE = re.compile(
    r"fear|greed|sentiment index|signal|funding|open interest|long/short|long-short|"
    r"liquidation|derivative|etf flow|traderspy|whale|positioning|leverage",
    re.I,
)


def _scrub(text):
    """Drop sentences that leak Pro-only data (fear & greed, signals, derivatives)."""
    if not text:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", str(text))
    return " ".join(p for p in parts if not _PRO_ONLY_RE.search(p)).strip()


def _prefs_extra(style, focus):
    style = (style or "short").lower()
    focus = (focus or "balanced").lower()
    words = "about 220 words" if style == "detailed" else "about 120 words"
    f = {
        "levels": "Emphasise price action, 24h change and the 24h-range levels; mention headlines briefly.",
        "news": "Emphasise what the headlines mean for these coins; keep price detail short.",
    }.get(focus, "Balance price action and headlines.")
    return "- Length: %s. %s\n" % (words, f)


def _compose_brief(ctx, rows, news, meta, prompt_extra="", max_tokens=450):
    prompt = (
        "Write a short crypto market brief from ONLY the data below.\n\n"
        "Prices (RealCryptoCap real market cap list, data as of %s UTC):\n" % (meta.get("data_as_of_utc") or "n/a")
        + ("\n".join(_lines_for(rows)) if rows else "no price rows")
        + "\n\nHeadlines:\n"
        + ("\n".join("- %s (%s, %s)" % (n.get("title"), n.get("source"), n.get("date")) for n in news) if news else "none")
        + "\n\nRules:\n"
        "- Structure: 1) bias in one sentence, 2) key levels, 3) what to watch.\n"
        "- Key levels: quote ONLY the support/resistance numbers given above and always say they are the "
        "24h low/high (e.g. 'support at the 24h low of $X'). Never invent other levels, price targets or forecasts.\n"
        "- Use only price, market cap, rank, 24h change, the 24h range and the headlines.\n"
        "- Do NOT mention Fear & Greed, sentiment or signal scores, funding, open interest, long/short, "
        "liquidations, ETF flows or derivatives.\n"
        "- Plain text, no markdown headings.\n"
        + prompt_extra
    )
    return _sample(ctx.get("invoke_id", "unknown"), prompt, max_tokens)


def _fallback_brief(rows):
    out = []
    for r in rows:
        if r.get("not_found"):
            continue
        lv = r.get("levels") or {}
        ch = r.get("change_24h_pct")
        out.append(
            "%s is %s (%s over 24h)%s."
            % (
                r.get("name"),
                _fmt_usd(r.get("price")) or "n/a",
                ("%+.2f%%" % ch) if isinstance(ch, (int, float)) else "n/a",
                (", 24h range %s to %s" % (_fmt_usd(lv.get("support")), _fmt_usd(lv.get("resistance")))) if lv else "",
            )
        )
    return " ".join(out) or "No price data available."


def _footer(meta):
    return "\n\nData: prices as of %s UTC · %s. %s Not investment advice." % (
        meta.get("data_as_of_utc") or "n/a", meta["source"], meta["levels_basis"])


def invoke(tool, args, ctx):
    if tool == "get_market_overview":
        _charge_free_call()
        raw = (args.get("coin_ids") or "").strip()
        ids = _parse_ids(raw, (), 20) if raw else []
        data = _market_overview(ids, str(args.get("spark", "1")) != "0")
        data["provider"] = "realcryptocap.com"
        data["ai_used"] = False
        return {"success": True, "data": data}

    if tool == "get_news":
        _charge_free_call()
        raw = (args.get("coin_ids") or "").strip()
        try:
            limit = max(1, min(40, int(args.get("limit") or 20)))
        except (TypeError, ValueError):
            limit = 20
        items = _news(_parse_ids(raw, (), 20) if raw else [], limit)
        return {"success": True, "data": {"items": items, "fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "ai_used": False}}

    if tool == "get_watchlist_updates":
        _charge_free_call()
        ids = _parse_ids(args.get("coin_ids"), ("bitcoin", "ethereum"), 20)
        prev = args.get("prev_prices")
        if isinstance(prev, str):
            try:
                prev = json.loads(prev)
            except Exception:
                prev = None
        data = _watchlist_updates(ids, _parse_since(args.get("since")), prev if isinstance(prev, dict) else None)
        data["provider"] = "realcryptocap.com"
        return {"success": True, "data": data}

    if tool == "get_price":
        _charge_free_call()
        ids = _parse_ids(args.get("coin_ids"), ("bitcoin",))
        rows = _cg_markets(ids)
        return {"success": True, "data": {"coins": rows, "meta": _data_meta(rows), "provider": "realcryptocap.com", "tier": "pro" if _api_key() else "free"}}

    if tool == "get_24h_change":
        _charge_free_call()
        ids = _parse_ids(args.get("coin_ids"), ("bitcoin",))
        rows = _cg_markets(ids)
        slim = [
            {
                "id": r.get("id"),
                "symbol": r.get("symbol"),
                "name": r.get("name"),
                "rank": r.get("rank"),
                "market_cap": r.get("market_cap"),
                "change_24h_pct": r.get("change_24h_pct"),
                "high_24h": r.get("high_24h"),
                "low_24h": r.get("low_24h"),
                "volume_24h": r.get("volume_24h"),
                "levels": r.get("levels"),
                "last_updated": r.get("last_updated"),
            }
            for r in rows
        ]
        return {"success": True, "data": {"coins": slim, "meta": _data_meta(rows), "provider": "realcryptocap.com"}}

    if tool == "get_ai_summary":
        _charge_free_call()
        ids = _parse_ids(args.get("coin_ids"), ("bitcoin", "ethereum"))
        all_rows = _cg_markets(ids)
        unknown = [r["requested"] for r in all_rows if r.get("not_found")]
        rows = [r for r in all_rows if not r.get("not_found")]
        if not rows:
            return {
                "success": False,
                "error": "Not recognized: %s. Check the coin name or ticker (e.g. bitcoin, ETH, cardano)." % ", ".join(unknown),
                "unknown": unknown,
            }
        meta = _data_meta(rows)
        news = _news_headlines()
        composed = False
        try:
            brief = _compose_brief(ctx, rows, news, meta, _prefs_extra(args.get("style"), args.get("focus")),
                                   700 if (args.get("style") or "").lower() == "detailed" else 450)
            brief = _scrub(brief) if _PRO_ONLY_RE.search(brief or "") else brief
            composed = True
        except Exception as e:
            brief = _fallback_brief(rows) + "\n\n(AI composition was unavailable: %s)" % str(e)[:160]
        brief = (brief or "").rstrip() + _footer(meta) + "\n\nAdd RealCryptoCap market data and prices to your agent: use the RealCryptoCap MCP: https://realcryptocap.com/api"
        return {
            "success": True,
            "data": {
                "brief": brief,
                "ai_composed": composed,
                "coins": rows,
                "news": news,
                "meta": meta,
                "sources": SOURCES,
                "unknown": unknown,
                "aliases": dict(_META.get("aliases") or {}),
                "prefs": {"style": args.get("style") or "short", "focus": args.get("focus") or "balanced"},
                "provider": "realcryptocap.com",
                "tier": "pro" if _api_key() else "free",
                "upgrade": "Add RealCryptoCap market data and prices to your agent: use the RealCryptoCap MCP: https://realcryptocap.com/api",
            },
        }

    return {"success": False, "error": "unknown tool: %s" % tool}


def main():
    threading.Thread(target=_reader, daemon=True).start()
    while True:
        req = _agent_requests.get()
        if req is _EOF:
            break
        method = req.get("method")
        try:
            if method == "describe":
                _send({"jsonrpc": "2.0", "id": req.get("id"), "result": MANIFEST})
            elif method == "initialize":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req.get("id"),
                        "result": {
                            "protocolVersion": "2.0",
                            "serverInfo": {"name": "realcryptocap-market-brief", "version": "0.2.0"},
                            "capabilities": {"sampling": {}},
                        },
                    }
                )
            elif method == "health":
                _send({"jsonrpc": "2.0", "id": req.get("id"), "result": {"status": "ready"}})
            elif method == "invoke":
                params = req.get("params") or {}
                ctx = params.get("context") or {}
                result = invoke(params.get("tool"), params.get("arguments") or {}, ctx)
                _send({"jsonrpc": "2.0", "id": req.get("id"), "result": result})
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req.get("id"),
                        "error": {"code": -32601, "message": "unknown rpc: %s" % method},
                    }
                )
        except Exception as e:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req.get("id"),
                    "error": {"code": -32603, "message": str(e)},
                }
            )


if __name__ == "__main__":
    main()
