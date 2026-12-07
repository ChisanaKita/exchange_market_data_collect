# 0012. Binance spot and USD-M perpetual collector

- Status: Accepted
- Date: 2026-12-07
- Builds on: [0009](0009-bitget-spot-and-perp-lists-and-v3-coin-margined.md) (one collector per market),
  [0011](0011-funding-rates-and-okx-collector.md) (funding schema and throttle)

## Context

The business asked for Binance spot and perpetual data for XMRUSDT, WLFIUSDT, RUNEUSDT, ENAUSDT, STRKUSDT,
LITUSDT and XPLUSDT, with the same streams as the other exchanges. The repo had no Binance collector.

Checked against the live APIs on 2026-12-07:

- All 7 are USD-M perpetuals with status TRADING. On spot, XMRUSDT and LITUSDT have status `BREAK` (listed,
  trading halted); the other 5 are TRADING.
- Binance has split the USD-M WebSocket. `wss://fstream.binance.com/public/stream` serves `trade`,
  `depth20@100ms` and `bookTicker`; `wss://fstream.binance.com/market/stream` serves `kline_1m`,
  `aggTrade` and `markPrice@1s`. The old `wss://fstream.binance.com/stream` accepts a SUBSCRIBE for all of
  them but only delivers the public ones, without an error.
- Spot `depth20@100ms` (`{lastUpdateId, bids, asks}`) and spot `bookTicker` carry neither a symbol nor a
  time. Perp versions carry both (`s`, `E`, `T`).
- `markPrice@1s` carries the funding rate (`r`) and the next settlement time (`T`, ms) every second.

## Decision

- **Two lists, two collectors**, as for Bitget: `BINANCE_SPOT_TARGET_SYMBOLS` and
  `BINANCE_PERP_TARGET_SYMBOLS`, one `BinanceCollector(market="spot"|"perp")` each, writing exchange
  `binance` with `market_type` `spot` or `futures`.
- **Halted spot pairs are left out.** XMRUSDT and LITUSDT spot would produce no data and trip the stale-data
  alert. Add them back if Binance resumes trading.
- **Combined streams with SUBSCRIBE** (`/stream`, messages `{"stream", "data"}`), so the symbol comes from
  the stream name when the payload has none. Spot uses one connection type; perpetuals use `/public` and
  `/market`. Each connection carries at most 50 symbols (200 streams).
- **Streams.** `trade` (one line per trade, as on Bitget and OKX `trades-all`), not `aggTrade`.
  `depth20@100ms` snapshots, which match the 20 levels used elsewhere. Spot depth and BBO `timestamp` is the
  receive time because the push has none; `version` is `lastUpdateId` / `u`.
- **Funding from `markPrice@1s` with the shared throttle.** Gate's change-or-60-s rule moved into
  `collectors/base.py:FundingThrottle`, and both Gate and Binance use it. A line is written when `r` or `T`
  changes, or 60 s after the last line.
- **REST depth**: `GET /api/v3/depth` (weight 5 of 6000/min) and `GET /fapi/v1/depth` (weight 2 of
  2400/min), 20 levels, 5 rps per collector by default. HTTP 418/429 raise into the base poller's global
  backoff, which honours `Retry-After`.
- No client heartbeat: Binance sends ping frames, and the websockets library answers them. Binance closes
  connections after 24 h; `_run_ws_loop` reconnects.

## Consequences

- New `binance/<symbol>/{spot,futures}/` folders.
- Spot depth and BBO timestamps include network latency, unlike the perp ones.
- Binance funding lines arrive about once a minute, more often when the rate moves.
- Binance blocks some regions (HTTP 451 / 403). The production host's region must be allowed, or every
  Binance request fails and the stale-data alert fires.
