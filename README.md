# RealCryptoCap Market Brief for Anna AI OS

A free crypto market dashboard for Anna AI OS, built on RealCryptoCap real market cap data. The core works without AI and costs no Energy; an AI-written brief is an optional extra.

## What it does

Free core (no AI, zero Energy):

- **Watchlist**: live price, 1h/24h/7d/30d change, 7-day sparkline and 24h range bar per coin; tap for market cap, volume, all-time high and supply. Sort, add by name or ticker, remove.
- **Since your last visit**: price then vs now, highlights (big moves, near 24h high/low) and headlines mentioning each coin.
- **Instant summary**: rule-based market read (breadth, BTC/ETH, top movers, where each watchlist coin sits in its 24h range).
- **Top 50**: native coins by real market cap with search, sorting, market breadth and top gainers/losers.
- **News**: latest headlines with source, UTC time and link, filterable to your coins.
- **Export**: copy or download any table as CSV, copy the summary.

Optional (uses Anna AI credits, shown before running): **AI brief** for up to 8 coins, short or detailed, balanced/levels/news focus. Past briefs are saved in History and reopen for free.

Executa tools: `get_market_overview`, `get_watchlist_updates`, `get_news`, `get_price`, `get_24h_change` (all no AI) and `get_ai_summary` (host sampling).

## Real market cap methodology

RealCryptoCap measures market cap without the noise. Stablecoins and fiat pegs, wrapped and staked receipt assets, tokenized stocks, funds, treasuries and RWA products, commodities and other duplicate or non-native assets are excluded. If a coin is missing from the results, that is why.

## Pricing and tiers

The whole dashboard is free inside Anna. The AI brief uses the user's Anna AI credits.

The full RealCryptoCap product line is paid.

- **MCP:** add RealCryptoCap market data and prices to any agent with the RealCryptoCap MCP: [realcryptocap.com/api](https://realcryptocap.com/api).
- Pro: $25/mo or $250/yr. Ultra: $59/mo or $588/yr.
- Full product: real crypto market cap, native Top 500, coin lookup, market briefs, signals, derivatives and more.

Add RealCryptoCap market data and prices to your agent: **[realcryptocap.com/api](https://realcryptocap.com/api)**.

## Project layout

```
manifest.json          Anna App manifest (schema 2, UI + executa + prompt directives)
app.json               store listing metadata
bundle/                interactive UI (static SPA served in the Anna iframe)
  index.html
  app.js
  styles.css
executas/
  realcryptocap-market-brief/
    realcryptocap_market_brief_plugin.py    Executa plugin (stdio, JSON-RPC 2.0)
    pyproject.toml
```

## How the optional AI brief works

`get_ai_summary` fetches the same live data and headlines, then asks the Anna host LLM (sampling, capped at 450 tokens short / 700 detailed) to write a brief: bias, key levels (24h low/high, named as such) and what to watch. It runs only when the user presses the button, the UI shows the Energy estimate first, and a circuit breaker stops repeat attempts after two failures. If sampling is unavailable it returns a plain data summary instead.

## Local development

Prerequisites: Node 22+, `uv`, and the `anna-app` CLI (`npm i -g @anna-ai/cli`).

```bash
anna-app doctor
anna-app dev          # mock dashboard at http://localhost:5180/
anna-app validate --strict
```

The Executa is plain Python stdlib. No third-party dependencies. Smoke test it directly:

```bash
echo '{"jsonrpc":"2.0","method":"describe","id":1}' | python3 executas/realcryptocap-market-brief/realcryptocap_market_brief_plugin.py
echo '{"jsonrpc":"2.0","method":"invoke","id":2,"params":{"tool":"get_price","arguments":{"coin_ids":"bitcoin"}}}' \
  | python3 executas/realcryptocap-market-brief/realcryptocap_market_brief_plugin.py
```

## Configuration

| Variable | Meaning |
| --- | --- |
| `RCI_API_KEY` | Optional. RealCryptoCap Pro/Ultra API key. When set, the free-tier call budget is skipped and you can point the tools at the Pro `/api/v1` surface. |
| `RCI_BASE` | Optional. Defaults to `https://realcryptocap.com`. |

## Data sources

- `https://realcryptocap.com/api/cg?topCoins=1` : filtered native coins with price, 24h change, cap and volume. Cached with multi-provider fallback.
- `https://realcryptocap.com/api/market-analysis` : RealCryptoCap AI 24h market analysis.
- `https://realcryptocap.com/api/news` : headline context.

## Links

- RealCryptoCap: [realcryptocap.com](https://realcryptocap.com)
- Paid API, CLI and MCP: [realcryptocap.com/api](https://realcryptocap.com/api)
- RealCryptoCap MCP: [realcryptocap.com/api](https://realcryptocap.com/api)
- Anna developer docs: [anna.partners/developers](https://anna.partners/developers)

## License

See LICENSE. Contact: contact@realcryptocap.com
