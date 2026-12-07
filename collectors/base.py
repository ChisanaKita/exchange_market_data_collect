import asyncio
import logging
import aiohttp
from typing import List, Dict, Any, Tuple
from writer import MarketDataWriter

logger = logging.getLogger("BaseExchangeCollector")


class AsyncRateLimiter:
    """Non-blocking rate limiter to throttle requests to a safe rate."""
    def __init__(self, rps: float):
        self.rps = rps
        self.time_between_requests = 1.0 / rps if rps > 0 else 0.0
        self.last_request_time = 0.0
        self.lock = asyncio.Lock()

    async def acquire(self):
        if self.rps <= 0:
            return
        async with self.lock:
            now = asyncio.get_event_loop().time()
            elapsed = now - self.last_request_time
            if elapsed < self.time_between_requests:
                sleep_time = self.time_between_requests - elapsed
                await asyncio.sleep(sleep_time)
            self.last_request_time = asyncio.get_event_loop().time()


class FundingThrottle:
    """Thins out funding rates pushed every second or so (ADR 0011).

    A line is due when the funding fields differ from the last line written for that symbol, or when
    `heartbeat_ms` (exchange time) have passed since it, so the series keeps at least one line per interval.
    """

    def __init__(self, heartbeat_ms: int = 60_000):
        self.heartbeat_ms = heartbeat_ms
        self.last: Dict[str, Tuple[Tuple[Any, ...], int]] = {}

    def due(self, symbol: str, fields: Tuple[Any, ...], ts: int) -> bool:
        last = self.last.get(symbol)
        if last is not None and last[0] == fields and ts - last[1] < self.heartbeat_ms:
            return False
        self.last[symbol] = (fields, ts)
        return True


class BaseExchangeCollector:
    exchange_name: str = "base"

    def __init__(
        self,
        writer: MarketDataWriter,
        target_symbols: List[str],
        rest_rate_limit_rps: float,
        rest_poll_interval_ms: int
    ):
        self.writer = writer
        self.target_symbols = target_symbols
        self.rest_rate_limit_rps = rest_rate_limit_rps
        self.rest_poll_interval_ms = rest_poll_interval_ms
        self.session = None
        self.running = False
        self.tasks: List[asyncio.Task] = []
        self.rate_limiter = AsyncRateLimiter(rest_rate_limit_rps)
        self.global_backoff_until = 0.0
        self.logger = logging.getLogger(self.__class__.__name__)

    async def start(self):
        """Start the collector services."""
        self.running = True
        self.session = aiohttp.ClientSession()

        # Start WebSocket loop(s)
        ws_tasks = self._start_ws_tasks()
        self.tasks.extend(ws_tasks)

        # Start REST polling loop for each symbol
        for symbol in self.target_symbols:
            self.tasks.append(asyncio.create_task(self._run_rest_polling(symbol)))

        self.logger.info(f"{self.exchange_name.capitalize()} Collector successfully started.")

    async def stop(self):
        """Stop the collector gracefully."""
        self.running = False
        # Cancel all background tasks
        for task in self.tasks:
            task.cancel()
        
        # Wait for all tasks to be completed / cancelled
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
            self.tasks.clear()

        # Close aiohttp session
        if self.session:
            await self.session.close()
            self.session = None

        self.logger.info(f"{self.exchange_name.capitalize()} Collector stopped.")

    def get_market_type(self, symbol: str) -> str:
        """market_type the collector writes for this symbol; override when it is not always "futures"."""
        return "futures"

    def monitored_streams(self) -> List[Tuple[str, str, str]]:
        """(exchange, market_type, symbol) for every configured symbol, as read by DataFreshnessMonitor."""
        return [(self.exchange_name, self.get_market_type(symbol), symbol) for symbol in self.target_symbols]

    def _start_ws_tasks(self) -> List[asyncio.Task]:
        """Override in subclass to define which WebSocket loops to run."""
        raise NotImplementedError

    async def _run_ws_loop(self, ws_url: str, subscribe_func, heartbeat_func, message_handler_func):
        """WebSocket manager with exponential backoff on connection failure."""
        import websockets
        backoff = 1
        while self.running:
            try:
                self.logger.info(f"Connecting to {self.exchange_name.capitalize()} WS at {ws_url}...")
                async with websockets.connect(ws_url, ping_interval=20, ping_timeout=10) as ws:
                    backoff = 1  # Reset backoff on successful connection
                    self.logger.info(f"Successfully connected to {self.exchange_name.capitalize()} WebSocket.")

                    # Start heartbeat task if provided
                    heartbeat_task = None
                    if heartbeat_func:
                        heartbeat_task = asyncio.create_task(heartbeat_func(ws))
                    
                    try:
                        # Subscribe to streams
                        await subscribe_func(ws)

                        # Main receive loop
                        async for message in ws:
                            if not self.running:
                                break
                            await message_handler_func(message)
                    finally:
                        if heartbeat_task:
                            heartbeat_task.cancel()

            except asyncio.CancelledError:
                break
            except Exception as e:
                self.logger.error(f"{self.exchange_name.capitalize()} WS connection error: {e}. Reconnecting in {backoff} seconds...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _run_rest_polling(self, symbol: str):
        """Generic REST poller loop with custom rate limiter and global 429 backoff."""
        poll_interval_sec = self.rest_poll_interval_ms / 1000.0

        while self.running:
            start_time = asyncio.get_event_loop().time()

            # Apply global backoff if active
            now = asyncio.get_event_loop().time()
            if now < self.global_backoff_until:
                sleep_duration = self.global_backoff_until - now
                self.logger.debug(f"REST Poller for {symbol} sleeping during active global backoff: {sleep_duration:.1f}s")
                await asyncio.sleep(sleep_duration)
                continue

            try:
                # Acquire slot from rate limiter
                await self.rate_limiter.acquire()

                # Perform fetch
                await self._fetch_and_write_rest(symbol)

            except asyncio.CancelledError:
                break
            except aiohttp.ClientResponseError as cre:
                if cre.status in (429, 418):
                    # 429 = throttled, 418 = temporary IP ban; honour Retry-After when the server sends it
                    try:
                        backoff = float((cre.headers or {}).get("Retry-After", 60.0))
                    except (TypeError, ValueError):
                        backoff = 60.0
                    backoff = max(backoff, 1.0)
                    self.logger.warning(f"REST polling hit HTTP {cre.status}. Setting global backoff for {backoff:.0f} seconds...")
                    self.global_backoff_until = asyncio.get_event_loop().time() + backoff
                else:
                    self.logger.error(f"HTTP error fetching REST data for {symbol}: status={cre.status}, msg={cre.message}")
            except Exception as e:
                # repr, not str: a timeout's str() is empty
                self.logger.error(f"Error polling REST data for {symbol}: {e!r}")

            # Space out consecutive requests of the same poller task
            elapsed = asyncio.get_event_loop().time() - start_time
            sleep_time = max(0.01, poll_interval_sec - elapsed)
            await asyncio.sleep(sleep_time)

    async def _fetch_and_write_rest(self, symbol: str):
        """Fetch the REST market-data snapshot for a symbol and write it. Must be implemented in subclass."""
        raise NotImplementedError
