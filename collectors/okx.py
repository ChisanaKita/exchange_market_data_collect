"""OKX collector (API v5, public data only; ADR 0011).

Symbols are native OKX instrument ids, used verbatim: "BTC-USDT-SWAP" (perpetual swap), "BTC-USD-251226"
(delivery future) or "BTC-USDT" (spot). Swaps and futures write market_type "futures", spot writes "spot".

OKX splits public channels over two WebSocket endpoints:

- /ws/v5/public: books5 (depth), bbo-tbt (BBO) and, for swaps only, funding-rate.
- /ws/v5/business: candle1m and trades-all (one push per fill; "trades" on /public aggregates fills).

REST depth comes from GET /api/v5/market/books.
"""
import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Dict, List

from collectors.base import BaseExchangeCollector
from writer import MarketDataWriter

# Port 443: OKX is retiring port 8443 (notice code 64010)
OKX_PUBLIC_WS_URL = "wss://ws.okx.com/ws/v5/public"
OKX_BUSINESS_WS_URL = "wss://ws.okx.com/ws/v5/business"
OKX_REST_URL = "https://www.okx.com"

# OKX drops a connection that receives nothing for 30 seconds; a text "ping" is answered with "pong"
WS_PING_INTERVAL_SEC = 20


def is_swap(symbol: str) -> bool:
    return symbol.endswith("-SWAP")


def okx_market_type(symbol: str) -> str:
    """Spot ids have two parts (BTC-USDT); swaps (BTC-USDT-SWAP) and futures (BTC-USD-251226) have three."""
    return "futures" if symbol.count("-") >= 2 else "spot"


class OKXCollector(BaseExchangeCollector):
    exchange_name: str = "okx"

    def __init__(
        self,
        writer: MarketDataWriter,
        target_symbols: List[str],
        rest_rate_limit_rps: float = 5.0,
        rest_poll_interval_ms: int = 200,
        public_ws_url: str = OKX_PUBLIC_WS_URL,
        business_ws_url: str = OKX_BUSINESS_WS_URL,
        rest_url: str = OKX_REST_URL
    ):
        super().__init__(writer, target_symbols, rest_rate_limit_rps, rest_poll_interval_ms)
        self.public_ws_url = public_ws_url
        self.business_ws_url = business_ws_url
        self.rest_url = rest_url

    def get_market_type(self, symbol: str) -> str:
        return okx_market_type(symbol)

    # ------------------------------------------------------------------ WebSocket

    def public_args(self) -> List[Dict[str, str]]:
        args = []
        for symbol in self.target_symbols:
            args.append({"channel": "books5", "instId": symbol})
            args.append({"channel": "bbo-tbt", "instId": symbol})
            if is_swap(symbol):
                args.append({"channel": "funding-rate", "instId": symbol})
        return args

    def business_args(self) -> List[Dict[str, str]]:
        args = []
        for symbol in self.target_symbols:
            args.append({"channel": "candle1m", "instId": symbol})
            args.append({"channel": "trades-all", "instId": symbol})
        return args

    def _start_ws_tasks(self) -> List[asyncio.Task]:
        tasks = []
        for url, args in ((self.public_ws_url, self.public_args()), (self.business_ws_url, self.business_args())):
            if not args:
                continue
            tasks.append(
                asyncio.create_task(
                    self._run_ws_loop(
                        ws_url=url,
                        subscribe_func=lambda ws, args=args: self._subscribe(ws, args),
                        heartbeat_func=self._run_ws_heartbeat,
                        message_handler_func=self._handle_ws_message
                    )
                )
            )
        return tasks

    async def _subscribe(self, ws, args: List[Dict[str, str]]):
        self.logger.info(f"Subscribing to OKX WS: {len(args)} channels")
        await ws.send(json.dumps({"op": "subscribe", "args": args}))

    async def _run_ws_heartbeat(self, ws):
        try:
            while self.running:
                await asyncio.sleep(WS_PING_INTERVAL_SEC)
                await ws.send("ping")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            self.logger.error(f"Error sending OKX WS heartbeat: {e!r}")

    def _parse_bids_asks(self, levels: Any) -> List[List[float]]:
        """OKX levels are [price, size, deprecated "0", order count]; keep price and size."""
        parsed = []
        for item in levels or []:
            try:
                parsed.append([float(item[0]), float(item[1])])
            except (ValueError, TypeError, IndexError) as e:
                self.logger.warning(f"Error parsing OKX orderbook item {item}: {e}")
        return parsed

    async def _handle_ws_message(self, raw_message: str):
        try:
            if raw_message == "pong":
                return
            msg = json.loads(raw_message)
            event = msg.get("event")
            if event == "subscribe":
                self.logger.info(f"OKX subscribed successfully to channel: {msg.get('arg')}")
                return
            if event == "error":
                self.logger.error(f"OKX WS error message: {msg}")
                return
            if event == "notice":
                # 64008: service upgrade, the connection closes in 60 s and _run_ws_loop reconnects
                self.logger.warning(f"OKX WS notice: {msg}")
                return
            arg = msg.get("arg") or {}
            data = msg.get("data")
            if not data:
                return
            channel = arg.get("channel")
            symbol = arg.get("instId")
            market_type = okx_market_type(symbol)

            if channel == "candle1m":
                # [ts, open, high, low, close, vol (contracts for derivatives, base for spot), volCcy,
                #  volCcyQuote, confirm]
                for candle in data:
                    open_time = int(candle[0])
                    await self._write(symbol, market_type, "kline_1m", {
                        "timestamp": open_time,
                        "open_time": open_time,
                        "close_time": open_time + 59999,
                        "open": float(candle[1]),
                        "high": float(candle[2]),
                        "low": float(candle[3]),
                        "close": float(candle[4]),
                        "volume": float(candle[5]),
                        "raw": msg
                    })
            elif channel == "trades-all":
                for trade in data:
                    await self._write(symbol, market_type, "trades", {
                        "timestamp": int(trade["ts"]),
                        "price": float(trade["px"]),
                        "quantity": float(trade["sz"]),
                        "side": trade.get("side", "sell"),
                        "trade_id": str(trade.get("tradeId")),
                        "raw": msg
                    })
            elif channel == "books5":
                for depth in data:
                    await self._write(symbol, market_type, "depth", {
                        "timestamp": int(depth["ts"]),
                        "bids": self._parse_bids_asks(depth.get("bids")),
                        "asks": self._parse_bids_asks(depth.get("asks")),
                        "version": str(depth.get("seqId") or ""),
                        "raw": msg
                    })
            elif channel == "bbo-tbt":
                for bbo in data:
                    bids = self._parse_bids_asks(bbo.get("bids")) or [[0.0, 0.0]]
                    asks = self._parse_bids_asks(bbo.get("asks")) or [[0.0, 0.0]]
                    await self._write(symbol, market_type, "bbo", {
                        "timestamp": int(bbo["ts"]),
                        "bid_price": bids[0][0],
                        "bid_quantity": bids[0][1],
                        "ask_price": asks[0][0],
                        "ask_quantity": asks[0][1],
                        "version": str(bbo.get("seqId") or ""),
                        "raw": msg
                    })
            elif channel == "funding-rate":
                # fundingTime is the settlement time of the current period; nextFundingTime the one after
                for funding in data:
                    funding_time = funding.get("fundingTime")
                    await self._write(symbol, market_type, "funding_rate", {
                        "timestamp": int(funding["ts"]),
                        "rate": float(funding["fundingRate"]),
                        "next_funding_time": int(funding_time) if funding_time else None,
                        "raw": msg
                    })
        except Exception as e:
            self.logger.error(f"Error parsing OKX WS message: {e}", exc_info=True)

    async def _write(self, symbol: str, market_type: str, category: str, record: Dict[str, Any]):
        await self.writer.write(
            exchange=self.exchange_name,
            symbol=symbol,
            market_type=market_type,
            category=category,
            record=record
        )

    # ------------------------------------------------------------------ REST

    async def _fetch_and_write_rest(self, symbol: str):
        """Fetch depth from GET /api/v5/market/books (40 requests / 2 s / IP)."""
        url = f"{self.rest_url}/api/v5/market/books"
        params = {"instId": symbol, "sz": "20"}
        async with self.session.get(url, params=params, timeout=5) as response:
            raw_data = await response.json(content_type=None)

        # {"code":"0","msg":"","data":[{"asks":[[px,sz,"0",count],...],"bids":[...],"ts":"...","seqId":...}]}
        # Errors carry a non-"0" code, e.g. 51001 "Instrument ID does not exist."
        if raw_data.get("code") != "0" or not raw_data.get("data"):
            raise ValueError(f"OKX orderbook request for {symbol} failed: {raw_data}")

        book = raw_data["data"][0]
        await self._write(symbol, okx_market_type(symbol), "orderbook_rest", {
            "timestamp": int(book.get("ts") or int(datetime.now(timezone.utc).timestamp() * 1000)),
            "bids": self._parse_bids_asks(book.get("bids")),
            "asks": self._parse_bids_asks(book.get("asks")),
            "raw": raw_data
        })
