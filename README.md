# Multi-Exchange Perpetual Futures Market Data Collector

A high-performance, asynchronous, containerized market data collector designed to capture and archive full-fidelity, real-time perpetual futures market data from **HashKey Global**, **Bullish**, **Bitget**, **Binance**, **Gate.io** and **OKX**. Built in Python using `asyncio`, `websockets`, and `aiohttp`, this application gathers, normalizes, and segments market data into program-friendly JSON Lines (`.jsonl`) files.

At the end of each UTC calendar day, the program compresses the full 24-hour directory into a `.zip` archive, uploads it to AWS S3, and purges the local cache to maintain a flat disk signature on the host.

This system is engineered specifically for **downstream back-testing engines and virtual exchanges**.

---

## 🏗️ System Architecture

```mermaid
graph TD
    subgraph Co-Routines (asyncio)
        HK_COL[Hashkey Collector]
        BL_COL[Bullish Collector]
        BG_COL[Bitget Collector]
        GT_COL[Gate Collector]
        OKX_COL[OKX Collector]
        BN_COL[Binance Collector]
    end

    subgraph Data Flow
        HK_COL -->|Unified Records| Writer[MarketDataWriter]
        BL_COL -->|Unified Records| Writer
        BG_COL -->|Unified Records| Writer
        GT_COL -->|Unified Records| Writer
        OKX_COL -->|Unified Records| Writer
        BN_COL -->|Unified Records| Writer
        
        Writer -->|Line-buffered write| Cache[(Local Disk Cache)]
    end

    subgraph Chron Job / Archive
        Uploader[MarketDataUploader] -->|Polls hourly for past days| Cache
        Uploader -->|Zips past day| Zip[Temp .zip]
        Zip -->|Uploads to S3| S3[(AWS S3 Bucket)]
        S3 -->|Success| Clean[Purge local cache & temp zip]
    end
    
    style S3 fill:#FF9900,stroke:#fff,stroke-width:2px,color:#000
    style Cache fill:#118888,stroke:#fff,stroke-width:2px,color:#fff
```

### Key Design Pillars:
1. **Abstracted Collector Core**: Uses a modular, inherited design (`BaseExchangeCollector`) that implements generalized WebSocket handling, connection recovery with exponential backoff, and REST polling.
2. **Config as the Single Symbol Source**: Each exchange's target symbols are listed only in `config.py` using that exchange's *native* names (e.g. Bitget `BTCUSDT`, Gate.io `BTC_USDT`, HashKey `BTCUSDT-PERPETUAL`). They are used verbatim for subscriptions, REST polling and the output folder names; collectors perform no symbol translation.
3. **Fault Tolerance & Self-Healing**: Connections use robust reconnection loops with exponential backoff.
4. **Rate Limit & IP Block Protection**: Incorporates an `AsyncRateLimiter` to keep REST queries under the official API limits for each exchange. It also detects HTTP 429 errors and automatically enforces a global 60-second backoff across polling coroutines.
5. **Data Integrity**: File writes are **line-buffered** (`buffering=1`). In the event of a system or container crash, data is already committed to disk and will not be lost.
6. **Dynamic Day Transitions**: At exactly `00:00:00 UTC`, the writer closes active file handles for the completed day and opens handles for the new day, avoiding race conditions.
7. **Zero-Maintenance Disk Signature**: Completed days are zipped, uploaded to S3, and deleted locally. If the container goes offline, it automatically retroactively zips and uploads any missed days once it restarts.

---

## 🧩 Exchange Function Matrix

Which files each collector writes, per `<exchange>/<symbol>/<market_type>/` folder. Perpetuals are written as
`market_type` `futures`. REST order books are 20 levels everywhere they are polled.

| Exchange | Markets | `kline_1m` (WS) | `trades` | `depth` (WS) | `bbo` | `orderbook_rest` | `kline_1m_rest` | `funding_rate` |
|---|---|---|---|---|---|---|---|---|
| Hashkey Global | perp | ✓ | ✓ | ✓ | ✓ | ✓ | - | - |
| Hashkey HK | spot | ✓ | ✓ | ✓ | ✓ | ✓ | - | - |
| Hashkey MENA | spot, perp | ✓ | ✓ | ✓ | ✓ | ✓ | - | ✓ REST poll |
| Bitget | spot, perp | ✓ | ✓ | ✓ | ✓ | ✓ | - | ✓ perp, ~60 s |
| Binance | spot, perp | ✓ | ✓ | ✓ 20 lvl | ✓ | ✓ | - | ✓ perp, on change + 60 s |
| OKX | spot, perp | ✓ | ✓ per fill | ✓ 5 lvl | ✓ | ✓ | - | ✓ perp, ~60 s |
| Gate.io | perp | ✓ | ✓ | ✓ 20 lvl | ✓ | ✓ | - | ✓ on change + 60 s |
| OSL | spot | - | ✓ | ✓ 15 lvl | ✓ | - | ✓ | - |
| Panther | spot | - | ✓ | ✓ 20 lvl | ✓ | ✓ | ✓ | - |

Notes:
- **Funding cadence** (see [ADR 0011](docs/adr/0011-funding-rates-and-okx-collector.md)): "on change + 60 s" means a
  line whenever the rate or next settlement time changes, and at least one a minute.
- **Panther** needs API credentials and is skipped without them ([ADR 0004](docs/adr/0004-panther-collector.md)).
- **Bitget** coin-margined perpetuals (`_CM`) and every perpetual's funding rate use the v3 WebSocket
  ([ADR 0009](docs/adr/0009-bitget-spot-and-perp-lists-and-v3-coin-margined.md)).

---

## 🎯 Target Symbols

Native exchange names, set only in `config.py` ([ADR 0010](docs/adr/0010-symbols-only-in-config-py.md)). Change them there
and redeploy; keep this table in step.

| Exchange | Market | Count | Symbols |
|---|---|---|---|
| Hashkey Global | perp | 2 | `BTCUSDT-PERPETUAL`, `ETHUSDT-PERPETUAL` |
| Hashkey HK | spot | 11 | `BTCUSD`, `BTCUSDT`, `ETHUSD`, `ETHUSDT`, `SOLUSD`, `AVAXUSD`, `XRPUSD`, `LINKUSD`, `ARBUSD`, `USDTUSD`, `USDTHKD` |
| Hashkey MENA | perp | 6 | `BTCUSDT-PERPETUAL`, `ETHUSDT-PERPETUAL`, `SKHYNIXUSDT-PERPETUAL`, `QQQUSDT-PERPETUAL`, `SPCXUSDT-PERPETUAL`, `SOXLUSDT-PERPETUAL` |
| Hashkey MENA | spot | 2 | `USDTUSDC`, `USDTAED` |
| Bitget | spot | 23 | `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT`, `BNBUSDT`, `ADAUSDT`, `TRXUSDT`, `NEARUSDT`, `SUIUSDT`, `BGBUSDT`, `USDCUSDT`, `USDGOUSDT`, `DOGEUSDT`, `PEPEUSDT`, `XAUTUSDT`, `ZECUSDT`, `HYPEUSDT`, `WLDUSDT`, `ENAUSDT`, `WLFIUSDT`, `STRKUSDT`, `LITUSDT`, `XPLUSDT` |
| Bitget | perp | 31 | `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `HYPEUSDT`, `HYPEPERP`, `NEARUSDT`, `LISTAUSDT`, `BTCUSD_CM`, `NVDAUSDT`, `TSLAUSDT`, `AAPLUSDT`, `METAUSDT`, `AMZNUSDT`, `MSTRUSDT`, `PLTRUSDT`, `HONHAIUSDT`, `MEDIATEKUSDT`, `OPENAIUSDT`, `BZUSDT`, `CLUSDT`, `NATGASUSDT`, `DXYUSDT`, `TQQQUSDT`, `SKHYNIXUSDT`, `XMRUSDT`, `WLFIUSDT`, `RUNEUSDT`, `ENAUSDT`, `STRKUSDT`, `LITUSDT`, `XPLUSDT` |
| Binance | spot | 5 | `WLFIUSDT`, `RUNEUSDT`, `ENAUSDT`, `STRKUSDT`, `XPLUSDT` |
| Binance | perp | 7 | `XMRUSDT`, `WLFIUSDT`, `RUNEUSDT`, `ENAUSDT`, `STRKUSDT`, `LITUSDT`, `XPLUSDT` |
| OKX | spot | 5 | `ENA-USDT`, `STRK-USDT`, `LIT-USDT`, `WLFI-USDT`, `XPL-USDT` |
| OKX | perp | 7 | `BTC-USDT-SWAP`, `ETH-USDT-SWAP`, `ENA-USDT-SWAP`, `STRK-USDT-SWAP`, `LIT-USDT-SWAP`, `WLFI-USDT-SWAP`, `XPL-USDT-SWAP` |
| Gate.io | perp | 3 | `BTC_USDT`, `ETH_USDT`, `BTC_USD` |
| OSL | spot | 2 | `BTCUSD`, `USDTUSD` |
| Panther | spot | 4 | `USDT-USD`, `USDT-HKD`, `BTC-USD`, `ETH-USD` |

Requested on 2026-12-07 but skipped because the market does not exist or is halted: Bitget spot `XMRUSDT` and `RUNEUSDT`
(not listed), Binance spot `XMRUSDT` and `LITUSDT` (status `BREAK`).

---

## 📂 Directory & Zip Structure

The zipped file uploaded to S3 contains the following program-friendly nested hierarchy:

```text
20260618.zip (1 calendar day, UTC)
└── 20260618/
    ├── hashkey/            # HashKey Hong Kong (site=HK)
    │   ├── BTCUSDT-PERPETUAL/
    │   │   └── futures/
    │   │       ├── kline_1m.jsonl
    │   │       ├── trades.jsonl
    │   │       ├── depth.jsonl
    │   │       ├── bbo.jsonl
    │   │       └── orderbook_rest.jsonl
    │   └── ...
    ├── hashkey_global/     # HashKey Global (same layout)
    ├── hashkey_mena/       # HashKey MENA / UAE (same layout, plus funding_rate.jsonl)
    ├── bullish/
    │   ├── BTCUSDT-PERPETUAL/
    │   │   └── futures/
    │   │       └── ...
    │   └── ...
    ├── bitget/
    │   ├── BTCUSDT/
    │   │   ├── spot/       # same symbol can be in both markets
    │   │   │   └── ...
    │   │   └── futures/    # includes funding_rate.jsonl
    │   │       └── ...
    │   └── ...
    ├── binance/            # spot and futures, like bitget
    │   └── ...
    ├── gate/
    │   ├── BTC_USDT/
    │   │   └── futures/    # includes funding_rate.jsonl
    │   │       └── ...
    │   └── ...
    └── okx/
        ├── BTC-USDT-SWAP/
        │   └── futures/    # includes funding_rate.jsonl
        │       └── ...
        └── ...
```

---

## 📊 Collected Streams & Normalized Schemas

Every line in the `.jsonl` file is a valid self-contained JSON object. All files share a **unified metadata header**, standard **normalized fields** at the top level, and the unmodified raw payload under the `"raw"` key.

### Common Header Fields (Unified):
```json
{
  "timestamp": 1781568000000,
  "datetime": "2026-06-18T16:00:00.000000Z",
  "exchange": "hashkey", // HK; or "hashkey_global", "hashkey_mena", "bitget", "gate", "osl", "panther", "okx", "binance"
  "symbol": "BTCUSDT-PERPETUAL",
  "market_type": "futures",
  "category": "<stream_category>"
}
```

### 1. WS Kline (`category: "kline_1m"`)
Real-time 1-minute candlestick bar updates.
```json
{
  "timestamp": 1781774280000,
  "datetime": "2026-06-18T17:18:00.000000Z",
  "exchange": "hashkey",
  "symbol": "BTCUSDT-PERPETUAL",
  "market_type": "futures",
  "category": "kline_1m",
  "open_time": 1781774280000,
  "close_time": 1781774339999,
  "open": 64405.3,
  "high": 64405.3,
  "low": 64405.3,
  "close": 64405.3,
  "volume": 0.0,
  "raw": { ... }
}
```

### 2. WS Trade (`category: "trades"`)
Full tick execution stream of every trade matching on the order book.
```json
{
  "timestamp": 1781774280000,
  "datetime": "2026-06-18T17:18:00.000000Z",
  "exchange": "hashkey",
  "symbol": "BTCUSDT-PERPETUAL",
  "market_type": "futures",
  "category": "trades",
  "price": 64405.3,
  "quantity": 0.015,
  "side": "sell",
  "trade_id": "12345678",
  "raw": { ... }
}
```

### 3. WS Depth (`category: "depth"`)
Real-time order book level changes.
```json
{
  "timestamp": 1781773472970,
  "datetime": "2026-06-18T17:04:32.970000Z",
  "exchange": "hashkey",
  "symbol": "BTCUSDT-PERPETUAL",
  "market_type": "futures",
  "category": "depth",
  "bids": [[64335.9, 1.0], [64335.5, 2.0]],
  "asks": [[64349.2, 2.0]],
  "version": "29161378_1",
  "raw": { ... }
}
```

### 4. WS BBO (`category: "bbo"`)
Top of order book Best Bid / Offer (level 1 depth) updates.
```json
{
  "timestamp": 1781773496239,
  "datetime": "2026-06-18T17:04:56.239000Z",
  "exchange": "hashkey",
  "symbol": "BTCUSDT-PERPETUAL",
  "market_type": "futures",
  "category": "bbo",
  "bid_price": 64335.5,
  "bid_quantity": 2.0,
  "ask_price": 64369.3,
  "ask_quantity": 746.0,
  "version": "29161416_18",
  "raw": { ... }
}
```

### 5. REST Order Book (`category: "orderbook_rest"`)
High-frequency order book snapshot fetched via REST API (by default every 200 ms).
```json
{
  "timestamp": 1781772441368,
  "datetime": "2026-06-18T16:47:21.368000Z",
  "exchange": "hashkey",
  "symbol": "BTCUSDT-PERPETUAL",
  "market_type": "futures",
  "category": "orderbook_rest",
  "bids": [[64483.6, 2.0], [64482.6, 1.0]],
  "asks": [[64483.8, 2.0]],
  "raw": { ... }
}
```

### 6. Funding Rate (`category: "funding_rate"`, perpetuals on Hashkey MENA, Bitget, Binance, Gate.io and OKX)
Current funding rate per perpetual. `rate` is the rate for the period that settles at `next_funding_time` (ms). How it is collected differs per exchange ([ADR 0011](docs/adr/0011-funding-rates-and-okx-collector.md)):

| Exchange | Source | When a line is written | `timestamp` |
|---|---|---|---|
| Hashkey MENA | REST `GET /api/v2/futures/fundingRate`, polled sequentially with a 500 ms delay between symbols | every poll | query time |
| Bitget (perp) | v3 WS `funding-rate` topic, for every perpetual | on subscribe, then about every 60 s | push `ts` |
| Gate.io | WS `futures.tickers` (`funding_rate`, `funding_next_apply`) | when the funding fields change, and at least every 60 s | ticker `t` |
| Binance (perp) | WS `markPrice@1s` (`r`, `T`) | when the funding fields change, and at least every 60 s | push `E` |
| OKX (`-SWAP`) | WS `funding-rate` channel (`fundingRate`, `fundingTime`) | every push, about once a minute | push `ts` |

```json
{
  "timestamp": 1789365000000,
  "datetime": "2026-09-14T05:50:00.000000Z",
  "exchange": "hashkey_mena",
  "symbol": "BTCUSDT-PERPETUAL",
  "market_type": "futures",
  "category": "funding_rate",
  "rate": 0.0001,
  "next_funding_time": 1789372800000,
  "raw": { ... }
}
```

---

### Binance (spot and USD-M perpetual)

One collector per market, as for Bitget. Spot uses one combined-stream connection (`wss://stream.binance.com:9443/stream`): `kline_1m`, `trade`, `depth20@100ms`, `bookTicker`. Perpetuals use two, because Binance split the USD-M WebSocket: `/public/stream` (`trade`, `depth20@100ms`, `bookTicker`) and `/market/stream` (`kline_1m`, `markPrice@1s` -> `funding_rate`). REST depth: `GET /api/v3/depth` (spot) and `GET /fapi/v1/depth` (perp), 20 levels.
Spot depth and spot BBO pushes carry no time, so their `timestamp` is the receive time. See [ADR 0012](docs/adr/0012-binance-collector.md).

---

### OKX (API v5)

OKX is collected from public v5 data. `/ws/v5/public`: `books5` -> `depth`, `bbo-tbt` -> `bbo`, `funding-rate` -> `funding_rate` (swaps only). `/ws/v5/business`: `candle1m` -> `kline_1m`, `trades-all` -> `trades` (one line per fill). REST `GET /api/v5/market/books` (20 levels) -> `orderbook_rest`.
Symbols are native instrument ids (`BTC-USDT-SWAP`). Derivative sizes and kline volume are in contracts, as on Gate.io. See [ADR 0011](docs/adr/0011-funding-rates-and-okx-collector.md).

---

### OSL (API v5)

OSL is collected from the v5 public API (IP limit: 1800 weight/min at 1 weight per call, so the default `OSL_REST_RATE_LIMIT_RPS=2.0` is well inside it): WS `ticker` -> `bbo`, `books15` -> `depth`, `trade` -> `trades`,
and REST `/kline` -> `kline_1m_rest`. All OSL data is `spot`. See [ADR 0003](docs/adr/0003-osl-v5-collector.md).

---

### Panther (PantherTrade)

Panther is a spot venue whose WS and REST are **both authenticated** (a read-only "View" key is enough, and the server IP must be whitelisted on the key). Without `PANTHER_API_KEY`, `PANTHER_API_SECRET` and `PANTHER_PASSPHRASE` the collector is skipped with a warning.
WS `ticker` -> `bbo`, `trade` -> `trades`, `book` (depth 20, snapshot + deltas rebuilt into full books) -> `depth`; REST `/orderbook` -> `orderbook_rest` and `/ohlc` -> `kline_1m_rest` (closed candles only, polled once a minute).
Symbols are `BASE-QUOTE` (`BTC-USD`). See [ADR 0004](docs/adr/0004-panther-collector.md).

---

## 🛠️ Configuration (.env)

Adjust parameters by copying `.env.example` to `.env` or setting system environment variables.

**Target symbols are not configured here.** They are set only in `config.py` (the `*_TARGET_SYMBOLS` lists); `*_TARGET_SYMBOLS` environment variables are ignored and logged as a warning ([ADR 0010](docs/adr/0010-symbols-only-in-config-py.md)). Symbols are exchange-native and used verbatim ([ADR 0002](docs/adr/0002-config-is-the-single-symbol-source.md)); Bitget's spot/perp lists and perp routing are in [ADR 0009](docs/adr/0009-bitget-spot-and-perp-lists-and-v3-coin-margined.md); the HashKey site naming is in [ADR 0001](docs/adr/0001-per-exchange-symbols-and-hashkey-site-naming.md).

| Key | Description | Default |
|---|---|---|
| `S3_BUCKET_NAME` | S3 bucket where zipped archives will be uploaded | `your-market-data-bucket` |
| `S3_REGION` | AWS Region of S3 bucket | `ap-east-1` |
| `S3_PREFIX` | S3 folder prefix where day packages are stored | `crypto-market-data/` |
| `LOCAL_DATA_DIR` | Directory on disk where raw data is temporarily cached | `./local_cache` |
| `UPLOAD_DELAY_MINUTES` | Wait minutes after UTC midnight before archiving the past day | `5` |
| `OSL_WS_URL` / `OSL_REST_URL` | OSL v5 public WebSocket and REST base URL (REST polling reads `/kline`) | `wss://stream-hk.osl.com/ws/v5/public` / `https://trade-hk.osl.com/api/v5` |
| `PANTHER_API_KEY` / `PANTHER_API_SECRET` / `PANTHER_PASSPHRASE` | Panther API credentials (required; the collector is skipped if any is empty) | empty |
| `PANTHER_WS_URL` / `PANTHER_REST_URL` | Panther WebSocket and REST base URL (UAT: `ws-api-uat` / `web-api-uat.panthertrade.com`, separate credentials) | `wss://ws-api.panthertrade.com/v1` / `https://web-api.panthertrade.com` |
| `PANTHER_REST_POLL_INTERVAL_MS` / `PANTHER_REST_RATE_LIMIT_RPS` | REST poll interval and request cap. The documented limit is 2 rps/IP across all endpoints | `200` / `1.5` |
| `HASHKEY_GLOBAL_WS_URL` / `HASHKEY_GLOBAL_REST_URL` | Hashkey Global endpoints. Fall back to legacy `HASHKEY_WS_URL` / `HASHKEY_REST_URL` | `wss://stream-glb.hashkey.com/quote/ws/v2` / `https://api-glb.hashkey.com` |
| `HASHKEY_GLOBAL_REST_POLL_INTERVAL_MS` | Frequency of Hashkey Global REST depth requests in milliseconds. Falls back to legacy `HASHKEY_REST_POLL_INTERVAL_MS` | `200` |
| `HASHKEY_GLOBAL_REST_RATE_LIMIT_RPS` | Global safety cap of requests per second for Hashkey Global REST queries. Falls back to legacy `HASHKEY_REST_RATE_LIMIT_RPS` | `1.5` |
| `HASHKEY_HK_WS_URL` | Hashkey HK WebSocket URL (HK platform host; `site=HK` is sent on every subscription) | `wss://stream-pro.hashkey.com/quote/ws/v2` |
| `HASHKEY_HK_REST_URL` | Hashkey HK REST base URL (`site=HK` is sent on every request) | `https://api-pro.hashkey.com` |
| `HASHKEY_HK_REST_POLL_INTERVAL_MS` | Frequency of Hashkey HK REST depth requests in milliseconds | `200` |
| `HASHKEY_HK_REST_RATE_LIMIT_RPS` | Global safety cap of requests per second for Hashkey HK REST queries. HK and MENA share one host/IP, so budget `HK + MENA` against the documented 5 rps query limit | `1.5` |
| `HASHKEY_MENA_WS_URL` | Hashkey MENA (UAE) WebSocket URL (HK platform host; `site=MENA` is sent on every subscription) | `wss://stream-pro.hashkey.com/quote/ws/v2` |
| `HASHKEY_MENA_REST_URL` | Hashkey MENA (UAE) REST base URL (HK platform host; `site=MENA` is sent on every request) | `https://api-pro.hashkey.com` |
| `HASHKEY_MENA_REST_POLL_INTERVAL_MS` | Frequency of Hashkey MENA REST depth requests in milliseconds | `200` |
| `HASHKEY_MENA_REST_RATE_LIMIT_RPS` | Global safety cap of requests per second for Hashkey MENA REST queries | `1.5` |
| `HASHKEY_MENA_FUNDING_RATE_DELAY_MS` | Delay between sequential Hashkey MENA funding rate queries (one perpetual per query) | `500` |
| `BITGET_REST_POLL_INTERVAL_MS` | Frequency of Bitget REST depth requests in milliseconds | `200` |
| `BITGET_REST_RATE_LIMIT_RPS` | Cap of Bitget REST requests per second, applied to the spot and the perp collector separately (the orderbook endpoint allows 20 req/s/IP) | `5.0` |
| `BITGET_WS_URL` / `BITGET_V3_WS_URL` | Bitget v2 public WebSocket, and the v3 one used for coin-margined (`_CM`) perpetuals and for every perpetual's funding rate | `wss://ws.bitget.com/v2/ws/public` / `wss://ws.bitget.com/v3/ws/public` |
| `GATE_REST_POLL_INTERVAL_MS` | Frequency of Gate.io REST depth requests in milliseconds | `200` |
| `GATE_REST_RATE_LIMIT_RPS` | Global safety cap of requests per second for Gate.io REST queries | `2.0` |
| `BINANCE_SPOT_WS_URL` | Binance spot combined-stream WebSocket | `wss://stream.binance.com:9443/stream` |
| `BINANCE_PERP_PUBLIC_WS_URL` / `BINANCE_PERP_MARKET_WS_URL` | Binance USD-M WebSockets: public (trades, depth, BBO) and market (klines, funding) | `wss://fstream.binance.com/public/stream` / `wss://fstream.binance.com/market/stream` |
| `BINANCE_SPOT_REST_URL` / `BINANCE_PERP_REST_URL` | Binance spot and USD-M REST base URLs | `https://api.binance.com` / `https://fapi.binance.com` |
| `BINANCE_REST_POLL_INTERVAL_MS` / `BINANCE_REST_RATE_LIMIT_RPS` | Binance REST depth poll interval and request cap, per collector (spot depth weighs 5 of 6000/min, perp 2 of 2400/min) | `200` / `5.0` |
| `OKX_PUBLIC_WS_URL` / `OKX_BUSINESS_WS_URL` | OKX public WebSocket (depth, BBO, funding rate) and business WebSocket (candles, trades) | `wss://ws.okx.com/ws/v5/public` / `wss://ws.okx.com/ws/v5/business` |
| `OKX_REST_URL` | OKX REST base URL | `https://www.okx.com` |
| `OKX_REST_POLL_INTERVAL_MS` / `OKX_REST_RATE_LIMIT_RPS` | OKX REST depth poll interval and request cap (`/market/books` allows 40 requests / 2 s / IP) | `200` / `5.0` |

---

## 🚀 Running Locally & via Docker

### Running Locally

1. Create and source virtual environment:
   ```bash
   uv venv .venv
   source .venv/bin/activate
   ```

2. Install dependencies:
   ```bash
   uv pip install -r requirements.txt
   ```

3. Launch application:
   ```bash
   python main.py
   ```

### Running with Docker Compose

Build and run the background data collector container:
```bash
docker-compose up -d --build
```

View real-time logs:
```bash
docker-compose logs -f
```

Application logs are also written to `./logs/app_YYYY-MM-DD.log` (one file per UTC day) and kept for 30 days (`LOG_RETENTION_DAYS`).

Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` to get Telegram alerts for startup and shutdown, symbols that stop producing data, daily S3 archives, and upload or disk errors (see `DEPLOYMENT_TUTORIAL.md`).

Stop the container safely (flushes active file buffers):
```bash
docker-compose down
```
