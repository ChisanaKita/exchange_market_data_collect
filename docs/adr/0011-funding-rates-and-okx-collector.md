# 0011. Funding rates for Bitget, Gate.io and OKX, and an OKX collector

- Status: Accepted (funding throttle moved to `FundingThrottle` in ADR 0012)
- Date: 2026-12-07
- Extends: [0009](0009-bitget-spot-and-perp-lists-and-v3-coin-margined.md) (Bitget v3 use)

## Context

The business asked for funding rates from Bitget, Gate.io and OKX. Until now only Hashkey MENA wrote
`funding_rate.jsonl`, by polling REST. The repo had no OKX collector: the only OKX code was the pre-git v1
container described in ADR 0008, which is not in the repo. The user chose to add a full OKX collector
(the same streams as the others) rather than a funding-only one.

Checked against the live APIs on 2026-12-07:

- **Bitget.** The v3 public WebSocket has a `funding-rate` topic (instType `usdt-futures`, `usdc-futures`,
  `coin-futures`). It accepts every perpetual we collect, including the ones whose market data stays on v2.
  It pushes a snapshot after subscribing, and a full snapshot again every 60 s (the documented heartbeat;
  observed live), plus a push when the settlement interval changes. The USDC perpetual is subscribed as `HYPEPERP` but pushed as `HYPEUSDC`.
- **Gate.io.** `futures.tickers` carries `funding_rate`, `funding_next_apply` (seconds) and
  `funding_interval`, on both the USDT and the BTC settle endpoints. It pushes about once a second per
  active contract.
- **OKX.** The `funding-rate` channel on `/ws/v5/public` pushes about once a minute. `fundingTime` is the
  settlement time of the current period and matches Bitget `nextUpdate` and Gate `funding_next_apply`
  (`nextFundingTime` is the period after). `candle1m` and `trades-all` are refused on `/ws/v5/public`
  (60018) and live on `/ws/v5/business`. Port 8443 sends a retirement notice (64010).

## Decision

- **One schema for every exchange.** Each line is `category: "funding_rate"` with `rate`,
  `next_funding_time` (ms, the settlement time `rate` applies to) and `raw`, as Hashkey MENA already writes.
  `timestamp` is the exchange's push time.
- **Bitget funding uses v3 for every perpetual**, on v3 connections of their own (one channel per symbol,
  up to 48 per connection). We did not add `funding-rate` to the existing v3 `_CM` connections, nor move
  v2 symbols to v3: either would mix funding into connections whose layout ADR 0009 fixed. Pushed symbols
  are mapped back to the configured name (`HYPEUSDC` -> `HYPEPERP`), so files land under the configured
  folder (ADR 0002).
- **Gate funding comes from `futures.tickers`, written on change, with a 60 s heartbeat.** A line is
  written when `funding_rate`, `funding_next_apply` or `funding_interval` differs from the last line for
  that contract, or when 60 s (ticker time) have passed since it. Every change is kept at the time it was
  seen, and the series gets at least a line a minute, like Bitget and OKX. We first wrote every push, but
  that is about 86,000 lines per contract per day, almost all repeats, and the user asked to cut the
  volume. We rejected writing only on change: the gap between lines would then mean either "unchanged" or
  "feed down", and a reader could not tell which. The last-written state is in memory, so a restart writes
  one extra line per contract.
- **OKX collector.** Native instrument ids (`BTC-USDT-SWAP`) are used verbatim; ids with three parts are
  `futures`, two parts `spot`. `/ws/v5/public`: `books5` -> `depth`, `bbo-tbt` -> `bbo`, `funding-rate`
  (swaps only). `/ws/v5/business`: `candle1m` -> `kline_1m`, `trades-all` -> `trades`. REST
  `GET /api/v5/market/books` (20 levels) -> `orderbook_rest`. We chose `trades-all` over `trades`, which
  aggregates fills of one taker order (`count` > 1), so each line is one fill as on Gate and Bitget. We
  chose `books5` (5-level snapshots every 100 ms) because deeper public books are incremental
  (`books`) or need login (`books50-l2-tbt`); the REST poll gives 20 levels. The client sends a text `ping`
  every 20 s because OKX closes a connection that receives nothing for 30 s. Port 443 is used.
- **Default OKX symbols** are `BTC-USDT-SWAP` and `ETH-USDT-SWAP` in `config.py`, until the business names
  others.

## Consequences

- New files: `bitget/<perp>/futures/funding_rate.jsonl`, `gate/<contract>/futures/funding_rate.jsonl`,
  and the whole `okx/` tree.
- OKX output folders are `okx/BTC-USDT-SWAP/...`, not `okx/ETHUSDT/...` as the v1 container wrote.
- Funding lines arrive about once a minute on every exchange, and Gate's also on each rate change.
- OKX derivative `quantity` and kline `volume` are in contracts (`ctVal` 0.01 BTC for `BTC-USDT-SWAP`), as
  Gate's are.
- Bitget opens one more v3 connection for perpetual funding (24 symbols today).
