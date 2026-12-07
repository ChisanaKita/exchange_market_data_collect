"""Binance spot and USD-M perpetual collector (ADR 0012).

One instance collects one market (`market="spot"` or `market="perp"`); main.py runs one of each, both writing
under exchange "binance" with market_type "spot" or "futures", as Bitget does (ADR 0009). Symbols are native
Binance names (BTCUSDT), upper case in config and lower case in stream names.

All connections use combined streams (`/stream`, every message is {"stream": ..., "data": ...}) and the
SUBSCRIBE method:

- spot, wss://stream.binance.com:9443/stream: kline_1m, trade, depth20@100ms, bookTicker.
- perp, wss://fstream.binance.com/public/stream: trade, depth20@100ms, bookTicker.
- perp, wss://fstream.binance.com/market/stream: kline_1m, markPrice@1s (funding rate).

Binance split the USD-M WebSocket into /public and /market; the old /stream URL silently drops the /market
streams. REST depth comes from GET /api/v3/depth (spot) and GET /fapi/v1/depth (perp).
"""
import asyncio
import json
import logging
from datetime import datetime, timezone
from functools import partial
from typing import Any, Dict, List

from collectors.base import BaseExchangeCollector, FundingThrottle
from writer import MarketDataWriter

BINANCE_SPOT_WS_URL = "wss://stream.binance.com:9443/stream"
BINANCE_PERP_PUBLIC_WS_URL = "wss://fstream.binance.com/public/stream"
BINANCE_PERP_MARKET_WS_URL = "wss://fstream.binance.com/market/stream"
BINANCE_SPOT_REST_URL = "https://api.binance.com"
BINANCE_PERP_REST_URL = "https://fapi.binance.com"

SPOT = "spot"
PERP = "perp"

# At most 4 streams per symbol, so 50 symbols stay at 200 streams per connection
WS_SYMBOLS_PER_CONNECTION = 50


def _chunks(items: List[str], size: int) -> List[List[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


class BinanceCollector(BaseExchangeCollector):
    exchange_name: str = "binance"

    def __init__(
        self,
        writer: MarketDataWriter,
        target_symbols: List[str],
        market: str,
        rest_rate_limit_rps: float = 5.0,
        rest_poll_interval_ms: int = 200,
        spot_ws_url: str = BINANCE_SPOT_WS_URL,
        perp_public_ws_url: str = BINANCE_PERP_PUBLIC_WS_URL,
        perp_market_ws_url: str = BINANCE_PERP_MARKET_WS_URL,
        spot_rest_url: str = BINANCE_SPOT_REST_URL,
        perp_rest_url: str = BINANCE_PERP_REST_URL
    ):
        if market not in (SPOT, PERP):
            raise ValueError(f"Binance market must be '{SPOT}' or '{PERP}', got {market!r}")
        super().__init__(writer, target_symbols, rest_rate_limit_rps, rest_poll_interval_ms)
        self.market = market
        self.market_type = "spot" if market == SPOT else "futures"
        self.spot_ws_url = spot_ws_url
        self.perp_public_ws_url = perp_public_ws_url
        self.perp_market_ws_url = perp_market_ws_url
        self.rest_url = spot_rest_url if market == SPOT else perp_rest_url
        # markPrice@1s pushes every second; write funding on change or once a minute
        self.funding_throttle = FundingThrottle()
        # Must end with "Collector": alerts.py treats ERRORs from collector loggers as transient
        self.logger = logging.getLogger(f"Binance{market.capitalize()}Collector")

    def get_market_type(self, symbol: str) -> str:
        return self.market_type

    # ------------------------------------------------------------------ WebSocket

    def connection_plan(self) -> List[tuple]:
        """(url, stream suffixes) per connection type for this market."""
        if self.market == SPOT:
            return [(self.spot_ws_url, ["kline_1m", "trade", "depth20@100ms", "bookTicker"])]
        return [
            (self.perp_public_ws_url, ["trade", "depth20@100ms", "bookTicker"]),
            (self.perp_market_ws_url, ["kline_1m", "markPrice@1s"]),
        ]

    def stream_names(self, symbols: List[str], suffixes: List[str]) -> List[str]:
        return [f"{symbol.lower()}@{suffix}" for symbol in symbols for suffix in suffixes]

    def _start_ws_tasks(self) -> List[asyncio.Task]:
        tasks = []
        for url, suffixes in self.connection_plan():
            for chunk in _chunks(self.target_symbols, WS_SYMBOLS_PER_CONNECTION):
                tasks.append(
                    asyncio.create_task(
                        self._run_ws_loop(
                            ws_url=url,
                            subscribe_func=partial(self._subscribe, self.stream_names(chunk, suffixes)),
                            # Binance sends ping frames; the websockets library answers them
                            heartbeat_func=None,
                            message_handler_func=self._handle_ws_message
                        )
                    )
                )
        return tasks

    async def _subscribe(self, streams: List[str], ws):
        self.logger.info(f"Subscribing to Binance {self.market} WS: {len(streams)} streams")
        await ws.send(json.dumps({"method": "SUBSCRIBE", "params": streams, "id": 1}))

    def _parse_bids_asks(self, levels: Any) -> List[List[float]]:
        parsed = []
        for item in levels or []:
            try:
                parsed.append([float(item[0]), float(item[1])])
            except (ValueError, TypeError, IndexError) as e:
                self.logger.warning(f"Error parsing Binance orderbook item {item}: {e}")
        return parsed

    async def _handle_ws_message(self, raw_message: str):
        try:
            msg = json.loads(raw_message)
            if "stream" not in msg:
                # SUBSCRIBE reply: {"result": null, "id": 1}, or an error {"error": {...}, "id": 1}
                if msg.get("error"):
                    self.logger.error(f"Binance WS error message: {msg}")
                else:
                    self.logger.info(f"Binance {self.market} subscribed successfully: {msg}")
                return
            stream_symbol, _, kind = msg["stream"].partition("@")
            data = msg.get("data") or {}
            # Spot partial depth and spot bookTicker carry no symbol or time; take them from the stream name
            # and the receive time
            symbol = (data.get("s") or stream_symbol).upper()

            if kind == "kline_1m":
                k = data["k"]
                await self._write(symbol, "kline_1m", {
                    "timestamp": int(k["t"]),
                    "open_time": int(k["t"]),
                    "close_time": int(k["T"]),
                    "open": float(k["o"]),
                    "high": float(k["h"]),
                    "low": float(k["l"]),
                    "close": float(k["c"]),
                    "volume": float(k["v"]),
                    "raw": msg
                })
            elif kind == "trade":
                # m: the buyer is the maker, so the taker sold
                await self._write(symbol, "trades", {
                    "timestamp": int(data["T"]),
                    "price": float(data["p"]),
                    "quantity": float(data["q"]),
                    "side": "sell" if data.get("m") else "buy",
                    "trade_id": str(data.get("t")),
                    "raw": msg
                })
            elif kind == "depth20@100ms":
                # spot: {lastUpdateId, bids, asks}; perp: {E, T, s, u, b, a, ...}
                await self._write(symbol, "depth", {
                    "timestamp": int(data.get("T") or data.get("E") or _now_ms()),
                    "bids": self._parse_bids_asks(data.get("bids", data.get("b"))),
                    "asks": self._parse_bids_asks(data.get("asks", data.get("a"))),
                    "version": str(data.get("lastUpdateId") or data.get("u") or ""),
                    "raw": msg
                })
            elif kind == "bookTicker":
                await self._write(symbol, "bbo", {
                    "timestamp": int(data.get("T") or data.get("E") or _now_ms()),
                    "bid_price": float(data["b"]),
                    "bid_quantity": float(data["B"]),
                    "ask_price": float(data["a"]),
                    "ask_quantity": float(data["A"]),
                    "version": str(data.get("u") or ""),
                    "raw": msg
                })
            elif kind == "markPrice@1s":
                # r: funding rate for the period settling at T (ms); empty for symbols without funding
                if data.get("r") in (None, ""):
                    return
                ts = int(data["E"])
                if not self.funding_throttle.due(symbol, (data["r"], data.get("T")), ts):
                    return
                await self._write(symbol, "funding_rate", {
                    "timestamp": ts,
                    "rate": float(data["r"]),
                    "next_funding_time": int(data["T"]) if data.get("T") else None,
                    "raw": msg
                })
        except Exception as e:
            self.logger.error(f"Error parsing Binance WS message: {e}", exc_info=True)

    async def _write(self, symbol: str, category: str, record: Dict[str, Any]):
        await self.writer.write(
            exchange=self.exchange_name,
            symbol=symbol,
            market_type=self.market_type,
            category=category,
            record=record
        )

    # ------------------------------------------------------------------ REST

    async def _fetch_and_write_rest(self, symbol: str):
        """Fetch 20 levels: GET /api/v3/depth (spot, weight 5) or GET /fapi/v1/depth (perp, weight 2)."""
        path = "/api/v3/depth" if self.market == SPOT else "/fapi/v1/depth"
        params = {"symbol": symbol, "limit": "20"}
        async with self.session.get(f"{self.rest_url}{path}", params=params, timeout=5) as response:
            # 429/418 raise ClientResponseError, which the base poller turns into a global backoff
            if response.status in (418, 429):
                response.raise_for_status()
            raw_data = await response.json(content_type=None)

        # Errors are {"code": -1121, "msg": "Invalid symbol."}
        if "bids" not in raw_data:
            raise ValueError(f"Binance orderbook request for {symbol} failed: {raw_data}")

        await self._write(symbol, "orderbook_rest", {
            "timestamp": int(raw_data.get("T") or raw_data.get("E") or _now_ms()),
            "bids": self._parse_bids_asks(raw_data.get("bids")),
            "asks": self._parse_bids_asks(raw_data.get("asks")),
            "raw": raw_data
        })
