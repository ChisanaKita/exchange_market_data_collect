import os
from dotenv import load_dotenv

# Load environment variables from .env if present
load_dotenv()

# --- AWS & S3 Settings ---
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "your-market-data-bucket")
S3_REGION = os.getenv("S3_REGION", "ap-east-1")
AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", None)
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", None)

# Path prefix in the S3 bucket
S3_PREFIX = os.getenv("S3_PREFIX", "crypto-market-data/")

# --- Storage Settings ---
LOCAL_DATA_DIR = os.getenv("LOCAL_DATA_DIR", "./local_cache")

# --- Logging Settings ---
# Application log files (one per UTC day, split early at LOG_MAX_FILE_MB), deleted after LOG_RETENTION_DAYS.
# Keep outside LOCAL_DATA_DIR.
LOG_DIR = os.getenv("LOG_DIR", "./logs")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_RETENTION_DAYS = int(os.getenv("LOG_RETENTION_DAYS", "30"))
LOG_MAX_FILE_MB = int(os.getenv("LOG_MAX_FILE_MB", "100"))
# Upper bound for all log files together, so a log flood cannot fill the disk that holds the market data
LOG_MAX_TOTAL_MB = int(os.getenv("LOG_MAX_TOTAL_MB", "2000"))

# --- Telegram Alerts ---
# Alerts are off unless both are set. The chat id is numeric; get it by sending /start to the bot, then reading
# https://api.telegram.org/bot<token>/getUpdates (message.chat.id). A bot cannot message a @username directly.
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
# Shown at the start of every alert; defaults to the host name (the container id under Docker)
ALERT_INSTANCE_NAME = os.getenv("ALERT_INSTANCE_NAME", "")
# The same alert (ignoring numbers) is sent at most once per this many minutes
TELEGRAM_ALERT_COOLDOWN_MINUTES = float(os.getenv("TELEGRAM_ALERT_COOLDOWN_MINUTES", "60"))
# Alert when a configured symbol has written no data for this many minutes
STALE_DATA_ALERT_MINUTES = float(os.getenv("STALE_DATA_ALERT_MINUTES", "5"))

# Time (in minutes) to wait after midnight UTC before zipping and uploading the previous day's data
UPLOAD_DELAY_MINUTES = int(os.getenv("UPLOAD_DELAY_MINUTES", "5"))

# --- Target Symbols ---


def _symbols(items: list) -> list:
    """Upper-case and de-duplicate a symbol list, order preserved."""
    return list(dict.fromkeys(item.strip().upper() for item in items if item.strip()))


# Per-exchange target symbol lists. This file is the only source of truth: symbols are not read from the
# environment or .env (ADR 0010); change them here and redeploy. Every symbol is the
# exchange-native name and is used verbatim for subscriptions, REST polling and the output path
# (e.g. Bitget "BTCUSDT", Gate.io "BTC_USDT", HashKey "BTCUSDT-PERPETUAL"). Collectors do no translation.
# 1a. Hashkey Global
HASHKEY_GLOBAL_TARGET_SYMBOLS = _symbols(
    ["BTCUSDT-PERPETUAL", "ETHUSDT-PERPETUAL"],
)

# 1b. Hashkey HK
HASHKEY_HK_TARGET_SYMBOLS = _symbols(
    [
        "BTCUSD",
        "BTCUSDT",
        "ETHUSD",
        "ETHUSDT",
        "SOLUSD",
        "AVAXUSD",
        "XRPUSD",
        "LINKUSD",
        "ARBUSD",
        "USDTUSD",
        "USDTHKD"
    ],
)

# 1c. Hashkey MENA (UAE)
HASHKEY_MENA_TARGET_SYMBOLS = _symbols(
    [
        "BTCUSDT-PERPETUAL",
        "ETHUSDT-PERPETUAL",
        "SKHYNIXUSDT-PERPETUAL",
        "QQQUSDT-PERPETUAL",
        "SPCXUSDT-PERPETUAL",
        "SOXLUSDT-PERPETUAL",
        "USDTUSDC",
        "USDTAED",
    ],
)

# 2. Bitget, one list per market (ADR 0009); the same symbol may appear in both.
# Perpetuals are routed by suffix: "_CM" coin-margined (v3 WS), "PERP" USDC-margined, anything else USDT-margined.
BITGET_SPOT_TARGET_SYMBOLS = _symbols(
    [
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "XRPUSDT",
        "BNBUSDT",
        "ADAUSDT",
        "TRXUSDT",
        "NEARUSDT",
        "SUIUSDT",
        "BGBUSDT",
        "USDCUSDT",
        "USDGOUSDT",
        "DOGEUSDT",
        "PEPEUSDT",
        "XAUTUSDT",
        "ZECUSDT",
        "HYPEUSDT",
        "WLDUSDT",
        "ENAUSDT",
        # Added 2026-12-07; XMRUSDT and RUNEUSDT were requested but have no Bitget spot market
        "WLFIUSDT",
        "STRKUSDT",
        "LITUSDT",
        "XPLUSDT",
    ],
)
BITGET_PERP_TARGET_SYMBOLS = _symbols(
    [
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "HYPEUSDT",
        "HYPEPERP",
        "NEARUSDT",
        "LISTAUSDT",
        "BTCUSD_CM",
        "NVDAUSDT",
        "TSLAUSDT",
        "AAPLUSDT",
        "METAUSDT",
        "AMZNUSDT",
        "MSTRUSDT",
        "PLTRUSDT",
        "HONHAIUSDT",
        "MEDIATEKUSDT",
        "OPENAIUSDT",
        "BZUSDT",
        "CLUSDT",
        "NATGASUSDT",
        "DXYUSDT",
        "TQQQUSDT",
        "SKHYNIXUSDT",
        # Added 2026-12-07
        "XMRUSDT",
        "WLFIUSDT",
        "RUNEUSDT",
        "ENAUSDT",
        "STRKUSDT",
        "LITUSDT",
        "XPLUSDT",
    ],
)
# Symbol env vars (from the environment or .env) are ignored; main.py warns about any still set
IGNORED_SYMBOL_ENV_VARS = sorted(name for name in os.environ if name.endswith("_TARGET_SYMBOLS"))

# 3. Gate.io
GATE_TARGET_SYMBOLS = _symbols(
    ["BTC_USDT", "ETH_USDT", "BTC_USD"],
)

# 4. OSL
OSL_TARGET_SYMBOLS = _symbols(["BTCUSD", "USDTUSD"])

# 5. Panther (PantherTrade, spot; symbols are BASE-QUOTE)
PANTHER_TARGET_SYMBOLS = _symbols(
    ["USDT-USD", "USDT-HKD", "BTC-USD", "ETH-USD"],
)

# 6. OKX (native instrument ids: "-SWAP" perpetuals, "BTC-USD-251226" futures, "BTC-USDT" spot; ADR 0011).
# Funding rates are collected for "-SWAP" symbols.
OKX_TARGET_SYMBOLS = _symbols(
    [
        "BTC-USDT-SWAP",
        "ETH-USDT-SWAP",
        # Added 2026-12-07, spot and perpetual
        "ENA-USDT",
        "ENA-USDT-SWAP",
        "STRK-USDT",
        "STRK-USDT-SWAP",
        "LIT-USDT",
        "LIT-USDT-SWAP",
        "WLFI-USDT",
        "WLFI-USDT-SWAP",
        "XPL-USDT",
        "XPL-USDT-SWAP",
    ],
)

# 7. Binance, one list per market like Bitget (ADR 0012); the same symbol may appear in both.
# Perpetuals are USD-M (fapi). XMRUSDT and LITUSDT spot were requested but are halted (status BREAK).
BINANCE_SPOT_TARGET_SYMBOLS = _symbols(
    ["WLFIUSDT", "RUNEUSDT", "ENAUSDT", "STRKUSDT", "XPLUSDT"],
)
BINANCE_PERP_TARGET_SYMBOLS = _symbols(
    ["XMRUSDT", "WLFIUSDT", "RUNEUSDT", "ENAUSDT", "STRKUSDT", "LITUSDT", "XPLUSDT"],
)

# Registry dictionary mapping exchange keys to target symbol lists
EXCHANGE_TARGET_SYMBOLS = {
    "hashkey_global": HASHKEY_GLOBAL_TARGET_SYMBOLS,
    "hashkey": HASHKEY_HK_TARGET_SYMBOLS,
    "hashkey_mena": HASHKEY_MENA_TARGET_SYMBOLS,
    "bitget": list(dict.fromkeys(BITGET_SPOT_TARGET_SYMBOLS + BITGET_PERP_TARGET_SYMBOLS)),
    "gate": GATE_TARGET_SYMBOLS,
    "osl": OSL_TARGET_SYMBOLS,
    "panther": PANTHER_TARGET_SYMBOLS,
    "okx": OKX_TARGET_SYMBOLS,
    "binance": list(dict.fromkeys(BINANCE_SPOT_TARGET_SYMBOLS + BINANCE_PERP_TARGET_SYMBOLS)),
}

# --- Connection Settings ---

# 1a. Hashkey Global Settings
HASHKEY_GLOBAL_WS_URL = os.getenv(
    "HASHKEY_GLOBAL_WS_URL",
    os.getenv("HASHKEY_WS_URL", "wss://stream-glb.hashkey.com/quote/ws/v2"),
)
HASHKEY_GLOBAL_REST_URL = os.getenv(
    "HASHKEY_GLOBAL_REST_URL",
    os.getenv("HASHKEY_REST_URL", "https://api-glb.hashkey.com"),
)
HASHKEY_GLOBAL_REST_POLL_INTERVAL_MS = int(
    os.getenv(
        "HASHKEY_GLOBAL_REST_POLL_INTERVAL_MS",
        os.getenv("HASHKEY_REST_POLL_INTERVAL_MS", "200"),
    )
)
HASHKEY_GLOBAL_REST_RATE_LIMIT_RPS = float(
    os.getenv(
        "HASHKEY_GLOBAL_REST_RATE_LIMIT_RPS",
        os.getenv("HASHKEY_REST_RATE_LIMIT_RPS", "1.5"),
    )
)

# Legacy HASHKEY_* env vars (no site prefix) are still read above as fallbacks for Global.

# 1b. Hashkey HK Settings — served from the HK platform hosts with site=HK
HASHKEY_HK_WS_URL = os.getenv(
    "HASHKEY_HK_WS_URL", "wss://stream-pro.hashkey.com/quote/ws/v2"
)
HASHKEY_HK_REST_URL = os.getenv("HASHKEY_HK_REST_URL", "https://api-pro.hashkey.com")
HASHKEY_HK_REST_POLL_INTERVAL_MS = int(
    os.getenv("HASHKEY_HK_REST_POLL_INTERVAL_MS", "200")
)
HASHKEY_HK_REST_RATE_LIMIT_RPS = float(
    os.getenv("HASHKEY_HK_REST_RATE_LIMIT_RPS", "1.5")
)

# 1c. Hashkey MENA (UAE) Settings — served from the HK platform hosts with site=MENA
HASHKEY_MENA_WS_URL = os.getenv(
    "HASHKEY_MENA_WS_URL", "wss://stream-pro.hashkey.com/quote/ws/v2"
)
HASHKEY_MENA_REST_URL = os.getenv(
    "HASHKEY_MENA_REST_URL", "https://api-pro.hashkey.com"
)
HASHKEY_MENA_REST_POLL_INTERVAL_MS = int(
    os.getenv("HASHKEY_MENA_REST_POLL_INTERVAL_MS", "200")
)
HASHKEY_MENA_REST_RATE_LIMIT_RPS = float(
    os.getenv("HASHKEY_MENA_REST_RATE_LIMIT_RPS", "1.5")
)
# Delay between consecutive (sequential) funding rate queries
HASHKEY_MENA_FUNDING_RATE_DELAY_MS = int(
    os.getenv("HASHKEY_MENA_FUNDING_RATE_DELAY_MS", "500")
)

# 2. Bitget Settings
BITGET_WS_URL = os.getenv("BITGET_WS_URL", "wss://ws.bitget.com/v2/ws/public")
# Only coin-margined perpetuals ("_CM") use v3; the v2 WebSocket no longer lists them
BITGET_V3_WS_URL = os.getenv("BITGET_V3_WS_URL", "wss://ws.bitget.com/v3/ws/public")
BITGET_REST_URL = os.getenv("BITGET_REST_URL", "https://api.bitget.com")
BITGET_REST_POLL_INTERVAL_MS = int(os.getenv("BITGET_REST_POLL_INTERVAL_MS", "200"))
# Applied to the spot and the perp collector separately, so Bitget gets twice this in total. The orderbook
# endpoint allows 20 req/s/IP.
BITGET_REST_RATE_LIMIT_RPS = float(os.getenv("BITGET_REST_RATE_LIMIT_RPS", "5.0"))

# 4. Gate.io Settings
GATE_USDT_WS_URL = os.getenv("GATE_USDT_WS_URL", "wss://fx-ws.gateio.ws/v4/ws/usdt")
GATE_BTC_WS_URL = os.getenv("GATE_BTC_WS_URL", "wss://fx-ws.gateio.ws/v4/ws/btc")
GATE_REST_URL = os.getenv("GATE_REST_URL", "https://fx-api.gateio.ws/api/v4")
GATE_REST_POLL_INTERVAL_MS = int(os.getenv("GATE_REST_POLL_INTERVAL_MS", "200"))
GATE_REST_RATE_LIMIT_RPS = float(os.getenv("GATE_REST_RATE_LIMIT_RPS", "2.0"))

# 5. OSL Settings
OSL_REST_URL = os.getenv("OSL_REST_URL", "https://trade-hk.osl.com/api/v5")
OSL_WS_URL = os.getenv("OSL_WS_URL", "wss://stream-hk.osl.com/ws/v5/public")
OSL_REST_POLL_INTERVAL_MS = int(os.getenv("OSL_REST_POLL_INTERVAL_MS", "200"))
OSL_REST_RATE_LIMIT_RPS = float(os.getenv("OSL_REST_RATE_LIMIT_RPS", "2.0"))

# 6. Panther Settings. Every WS connection and REST request is authenticated, so credentials are required.
# UAT: wss://ws-api-uat.panthertrade.com/v1 and https://web-api-uat.panthertrade.com (separate credentials).
PANTHER_WS_URL = os.getenv("PANTHER_WS_URL", "wss://ws-api.panthertrade.com/v1")
PANTHER_REST_URL = os.getenv("PANTHER_REST_URL", "https://web-api.panthertrade.com")
PANTHER_API_KEY = os.getenv("PANTHER_API_KEY", "")
PANTHER_API_SECRET = os.getenv("PANTHER_API_SECRET", "")
PANTHER_PASSPHRASE = os.getenv("PANTHER_PASSPHRASE", "")
PANTHER_REST_POLL_INTERVAL_MS = int(os.getenv("PANTHER_REST_POLL_INTERVAL_MS", "200"))
# The documented limit is 2 rps/IP across all REST endpoints
PANTHER_REST_RATE_LIMIT_RPS = float(os.getenv("PANTHER_REST_RATE_LIMIT_RPS", "1.5"))

# 7. OKX Settings. Candles and trades are on the business endpoint, everything else on public.
OKX_PUBLIC_WS_URL = os.getenv("OKX_PUBLIC_WS_URL", "wss://ws.okx.com/ws/v5/public")
OKX_BUSINESS_WS_URL = os.getenv("OKX_BUSINESS_WS_URL", "wss://ws.okx.com/ws/v5/business")
OKX_REST_URL = os.getenv("OKX_REST_URL", "https://www.okx.com")
OKX_REST_POLL_INTERVAL_MS = int(os.getenv("OKX_REST_POLL_INTERVAL_MS", "200"))
# GET /api/v5/market/books allows 40 requests / 2 s / IP
OKX_REST_RATE_LIMIT_RPS = float(os.getenv("OKX_REST_RATE_LIMIT_RPS", "5.0"))

# 8. Binance Settings. USD-M perpetuals use two WebSockets: /public (trades, depth, BBO) and /market
# (klines, mark price / funding rate).
BINANCE_SPOT_WS_URL = os.getenv("BINANCE_SPOT_WS_URL", "wss://stream.binance.com:9443/stream")
BINANCE_PERP_PUBLIC_WS_URL = os.getenv("BINANCE_PERP_PUBLIC_WS_URL", "wss://fstream.binance.com/public/stream")
BINANCE_PERP_MARKET_WS_URL = os.getenv("BINANCE_PERP_MARKET_WS_URL", "wss://fstream.binance.com/market/stream")
BINANCE_SPOT_REST_URL = os.getenv("BINANCE_SPOT_REST_URL", "https://api.binance.com")
BINANCE_PERP_REST_URL = os.getenv("BINANCE_PERP_REST_URL", "https://fapi.binance.com")
BINANCE_REST_POLL_INTERVAL_MS = int(os.getenv("BINANCE_REST_POLL_INTERVAL_MS", "200"))
# Applied to the spot and the perp collector separately. Spot depth costs 5 weight of 6000/min, perp depth 2 of
# 2400/min, so 5 rps uses a quarter of either budget.
BINANCE_REST_RATE_LIMIT_RPS = float(os.getenv("BINANCE_REST_RATE_LIMIT_RPS", "5.0"))
