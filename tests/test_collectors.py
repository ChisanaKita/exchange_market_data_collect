import asyncio
import json
import logging

import pytest

from collectors.base import BaseExchangeCollector
from collectors.bitget import BitgetCollector, PERP, SPOT, route_for, v3_funding_symbol
from collectors.gate import GateCollector
from collectors.okx import OKXCollector
from collectors.binance import BinanceCollector, PERP as BN_PERP, SPOT as BN_SPOT
from collectors.panther import PantherCollector


class RecordingWriter:
    def __init__(self):
        self.records = []

    async def write(self, **kwargs):
        self.records.append(kwargs)


def test_panther_orderbook_with_one_empty_side_is_written():
    # A thin book returns no `bids` key at all (seen live for USDT-USD on 2026-11-18)
    writer = RecordingWriter()
    collector = PantherCollector(writer, ["USDT-USD"], api_key="k", api_secret="s", passphrase="p")

    async def fake_get_json(path, params):
        return {"product_symbol": "USDT-USD", "asks": [{"price": "0.999", "size": "100000"}],
                "sequence": 2132843, "time": 1794974024022}
    collector._get_json = fake_get_json

    asyncio.run(collector._fetch_orderbook("USDT-USD"))

    assert len(writer.records) == 1
    record = writer.records[0]["record"]
    assert record["bids"] == []
    assert record["asks"] == [[0.999, 100000.0]]


def test_rest_poll_error_log_names_the_exception_type(caplog):
    # str(asyncio.TimeoutError()) is "", which left log lines like "Error polling REST data for BTCUSD: "
    class TimingOutCollector(BaseExchangeCollector):
        async def _fetch_and_write_rest(self, symbol):
            self.running = False
            raise asyncio.TimeoutError()

    collector = TimingOutCollector(RecordingWriter(), ["BTCUSD"], rest_rate_limit_rps=0, rest_poll_interval_ms=1)
    collector.running = True

    with caplog.at_level(logging.ERROR):
        asyncio.run(collector._run_rest_polling("BTCUSD"))

    assert "Error polling REST data for BTCUSD: TimeoutError" in caplog.text


# ---------------------------------------------------------------- Bitget


@pytest.mark.parametrize("market, symbol, expected", [
    (SPOT, "BTCUSDT", ("v2", "SPOT", "SPOT")),
    (PERP, "BTCUSDT", ("v2", "USDT-FUTURES", "USDT-FUTURES")),
    (PERP, "HYPEPERP", ("v2", "USDC-FUTURES", "USDC-FUTURES")),
    (PERP, "BTCUSD_CM", ("v3", "coin-futures", "COIN-FUTURES")),
])
def test_bitget_route_for(market, symbol, expected):
    route = route_for(market, symbol)
    assert (route.ws_version, route.ws_inst_type, route.rest_category) == expected


def test_bitget_rejects_unknown_market():
    with pytest.raises(ValueError):
        BitgetCollector(RecordingWriter(), ["BTCUSDT"], market="futures")


def test_bitget_spot_and_perp_streams_are_distinct():
    spot = BitgetCollector(RecordingWriter(), ["BTCUSDT"], market=SPOT)
    perp = BitgetCollector(RecordingWriter(), ["BTCUSDT"], market=PERP)
    assert spot.monitored_streams() == [("bitget", "spot", "BTCUSDT")]
    assert perp.monitored_streams() == [("bitget", "futures", "BTCUSDT")]


def test_bitget_v2_candle_close_time_is_not_the_usdt_volume():
    # v2 candle: [start, open, high, low, close, base vol, quote vol, USDT vol]; index 7 is not a close time
    writer = RecordingWriter()
    collector = BitgetCollector(writer, ["BTCUSDT"], market=SPOT)
    msg = {"action": "update", "arg": {"instType": "SPOT", "channel": "candle1m", "instId": "BTCUSDT"},
           "data": [["1795597680000", "59249.97", "59270", "59248.37", "59264.82", "0.799991",
                     "47402.96363795", "47402.96363795"]], "ts": 1795597705000}

    asyncio.run(collector._handle_ws_message(json.dumps(msg)))

    write = writer.records[0]
    assert write["market_type"] == "spot"
    assert write["category"] == "kline_1m"
    assert write["record"]["close_time"] == 1795597680000 + 59999
    assert write["record"]["close"] == 59264.82
    assert write["record"]["volume"] == 0.799991


def test_bitget_v2_depth_version_comes_from_seq():
    writer = RecordingWriter()
    collector = BitgetCollector(writer, ["BTCUSDT"], market=PERP)
    msg = {"action": "update", "arg": {"instType": "USDT-FUTURES", "channel": "books", "instId": "BTCUSDT"},
           "data": [{"asks": [["59230.4", "3.4898"]], "bids": [], "ts": "1795597705601",
                     "seq": 1306201093551, "pseq": 1306201088805}], "ts": 1795597705602}

    asyncio.run(collector._handle_ws_message(json.dumps(msg)))

    write = writer.records[0]
    assert write["market_type"] == "futures"
    assert write["record"]["version"] == "1306201093551"
    assert write["record"]["asks"] == [[59230.4, 3.4898]]
    assert write["record"]["bids"] == []


def _v3(topic, data, **arg):
    return json.dumps({"action": "update", "arg": {"instType": "coin-futures", "topic": topic,
                                                   "symbol": "BTCUSD_CM", **arg},
                       "data": data, "ts": 1795597643041})


def test_bitget_v3_messages_are_written_like_v2():
    # Payloads captured from wss://ws.bitget.com/v3/ws/public on 2026-11-25
    writer = RecordingWriter()
    collector = BitgetCollector(writer, ["BTCUSD_CM"], market=PERP)
    for raw in (
        _v3("kline", [{"start": "1795597620000", "open": "59141.5", "close": "59160.9", "high": "59164.3",
                       "low": "59141.5", "volume": "0.1184", "turnover": "6997"}], interval="1m"),
        _v3("publicTrade", [{"i": "1509411404596895744", "p": "59160.9", "v": "1998", "S": "buy",
                             "T": "1795597643040", "L": "1509411404596895745", "isRPI": "no"}]),
        _v3("books", [{"a": [["59171.6", "32976"]], "b": [["57688.5", "0"]], "seq": 706187742002,
                       "pseq": 706187738805, "ts": "1795597639006", "maxdepth": "1000"}]),
        _v3("books1", [{"a": [["59182.4", "30119"]], "b": [["59172.4", "30999"]], "seq": 706179628814,
                        "pseq": 0, "ts": "1795597468244"}]),
        "pong",
        json.dumps({"event": "subscribe", "arg": {"instType": "coin-futures", "topic": "books1",
                                                  "symbol": "BTCUSD_CM"}}),
    ):
        asyncio.run(collector._handle_v3_ws_message(raw))

    by_category = {w["category"]: w for w in writer.records}
    assert list(by_category) == ["kline_1m", "trades", "depth", "bbo"]
    assert all(w["symbol"] == "BTCUSD_CM" and w["market_type"] == "futures" for w in writer.records)

    kline = by_category["kline_1m"]["record"]
    assert (kline["open_time"], kline["close_time"]) == (1795597620000, 1795597679999)
    assert (kline["open"], kline["high"], kline["low"], kline["close"]) == (59141.5, 59164.3, 59141.5, 59160.9)

    trade = by_category["trades"]["record"]
    assert (trade["timestamp"], trade["price"], trade["quantity"], trade["side"], trade["trade_id"]) == (
        1795597643040, 59160.9, 1998.0, "buy", "1509411404596895744")

    depth = by_category["depth"]["record"]
    assert (depth["asks"], depth["bids"], depth["version"]) == ([[59171.6, 32976.0]], [[57688.5, 0.0]],
                                                                "706187742002")

    bbo = by_category["bbo"]["record"]
    assert (bbo["bid_price"], bbo["bid_quantity"], bbo["ask_price"], bbo["ask_quantity"]) == (
        59172.4, 30999.0, 59182.4, 30119.0)


def test_bitget_subscribe_splits_by_protocol_and_chunk():
    sent = {}

    class FakeWs:
        def __init__(self, name):
            self.name = name

        async def send(self, payload):
            sent[self.name] = json.loads(payload)["args"]

    perps = [f"S{i}USDT" for i in range(13)] + ["HYPEPERP", "BTCUSD_CM"]
    collector = BitgetCollector(RecordingWriter(), perps, market=PERP)

    async def run():
        await collector._subscribe_v2(perps[:12], FakeWs("v2a"))
        await collector._subscribe_v3(["BTCUSD_CM"], FakeWs("v3"))
    asyncio.run(run())

    assert len(sent["v2a"]) == 48
    assert {a["instType"] for a in sent["v2a"]} == {"USDT-FUTURES"}
    assert sent["v3"] == [
        {"instType": "coin-futures", "topic": "kline", "symbol": "BTCUSD_CM", "interval": "1m"},
        {"instType": "coin-futures", "topic": "publicTrade", "symbol": "BTCUSD_CM"},
        {"instType": "coin-futures", "topic": "books", "symbol": "BTCUSD_CM"},
        {"instType": "coin-futures", "topic": "books1", "symbol": "BTCUSD_CM"},
    ]


def test_bitget_starts_one_ws_loop_per_protocol_chunk():
    perps = [f"S{i}USDT" for i in range(13)] + ["HYPEPERP", "BTCUSD_CM"]
    collector = BitgetCollector(RecordingWriter(), perps, market=PERP)
    urls = []

    async def fake_loop(ws_url, subscribe_func, heartbeat_func, message_handler_func):
        urls.append(ws_url)

    collector._run_ws_loop = fake_loop

    async def run():
        await asyncio.gather(*collector._start_ws_tasks())
    asyncio.run(run())

    # 14 v2 symbols -> 2 connections (12 + 2), 1 v3 symbol -> 1 connection, 15 funding channels -> 1 v3 connection
    assert sorted(urls) == sorted([collector.ws_url, collector.ws_url, collector.v3_ws_url, collector.v3_ws_url])


def test_bitget_funding_rate_maps_push_symbol_to_configured_name():
    # Captured from wss://ws.bitget.com/v3/ws/public on 2026-12-07: subscribed as HYPEPERP, pushed as HYPEUSDC
    writer = RecordingWriter()
    collector = BitgetCollector(writer, ["BTCUSDT", "HYPEPERP"], market=PERP)
    msg = {"action": "snapshot", "arg": {"instType": "usdc-futures", "topic": "funding-rate", "symbol": "HYPEUSDC"},
           "data": [{"baseInterestRate": "0.0001", "cashDividend": "", "cashDividendNextUpdate": "",
                     "fundingRate": "0.00005", "fundingRateInterval": "4", "impactMarginNotional": "10000",
                     "lastFundingRate": "0.00005", "maxFundingRate": "0.02", "minFundingRate": "-0.02",
                     "nextFundingRate": "0.00005", "nextUpdate": "1796630400000", "symbol": "HYPEUSDC"}],
           "ts": 1796624088063}

    asyncio.run(collector._handle_v3_ws_message(json.dumps(msg)))

    write = writer.records[0]
    assert (write["symbol"], write["market_type"], write["category"]) == ("HYPEPERP", "futures", "funding_rate")
    assert write["record"]["timestamp"] == 1796624088063
    assert write["record"]["rate"] == 0.00005
    assert write["record"]["next_funding_time"] == 1796630400000


def test_bitget_funding_subscribes_every_perp_on_v3():
    perps = ["BTCUSDT", "HYPEPERP", "BTCUSD_CM"]
    collector = BitgetCollector(RecordingWriter(), perps, market=PERP)
    sent = []

    class FakeWs:
        async def send(self, payload):
            sent.append(json.loads(payload))

    asyncio.run(collector._subscribe_funding(perps, FakeWs()))

    assert sent[0]["args"] == [
        {"instType": "usdt-futures", "topic": "funding-rate", "symbol": "BTCUSDT"},
        {"instType": "usdc-futures", "topic": "funding-rate", "symbol": "HYPEPERP"},
        {"instType": "coin-futures", "topic": "funding-rate", "symbol": "BTCUSD_CM"},
    ]
    assert v3_funding_symbol("HYPEPERP") == "HYPEUSDC"


def test_bitget_funding_connections_only_for_perp():
    def ws_urls(market, symbols):
        collector = BitgetCollector(RecordingWriter(), symbols, market=market)
        urls = []

        async def fake_loop(ws_url, subscribe_func, heartbeat_func, message_handler_func):
            urls.append(ws_url)
        collector._run_ws_loop = fake_loop

        async def run():
            await asyncio.gather(*collector._start_ws_tasks())
        asyncio.run(run())
        return urls, collector

    spot_urls, spot = ws_urls(SPOT, ["BTCUSDT"])
    assert spot_urls == [spot.ws_url]
    # 49 USDT perps: 5 v2 market-data connections, 2 v3 funding connections (48 + 1)
    perp_urls, perp = ws_urls(PERP, [f"S{i}USDT" for i in range(49)])
    assert sorted(perp_urls) == sorted([perp.ws_url] * 5 + [perp.v3_ws_url] * 2)


def test_gate_ticker_is_written_as_funding_rate():
    # Captured from wss://fx-ws.gateio.ws/v4/ws/usdt on 2026-12-07
    writer = RecordingWriter()
    collector = GateCollector(writer, ["BTC_USDT"])
    msg = {"time": 1796624088, "time_ms": 1796624088622, "channel": "futures.tickers", "event": "update",
           "result": [{"contract": "BTC_USDT", "last": "48153.1", "mark_price": "48147.08",
                       "funding_rate": "-0.0000671", "funding_rate_indicative": "-0.0000671",
                       "funding_interval": 28800, "funding_offset": 0, "funding_next_apply": 1796630400,
                       "index_price": "48177.11", "t": 1796624088474}]}

    asyncio.run(collector._handle_ws_message(json.dumps(msg)))

    write = writer.records[0]
    assert (write["symbol"], write["market_type"], write["category"]) == ("BTC_USDT", "futures", "funding_rate")
    assert write["record"]["timestamp"] == 1796624088474
    assert write["record"]["rate"] == -0.0000671
    assert write["record"]["next_funding_time"] == 1796630400000


def test_gate_subscribes_to_tickers():
    sent = []

    class FakeWs:
        async def send(self, payload):
            sent.append(json.loads(payload))

    asyncio.run(GateCollector(RecordingWriter(), ["BTC_USDT"])._subscribe_ws_streams(FakeWs(), ["BTC_USDT"]))

    assert {"channel": "futures.tickers", "payload": ["BTC_USDT"]} in [
        {"channel": m["channel"], "payload": m["payload"]} for m in sent]


# ---------------------------------------------------------------- OKX


def _okx(channel, data, inst="BTC-USDT-SWAP"):
    return json.dumps({"arg": {"channel": channel, "instId": inst}, "data": data})


def test_okx_messages_are_normalized():
    # Payloads captured from wss://ws.okx.com/ws/v5/{public,business} on 2026-12-07
    writer = RecordingWriter()
    collector = OKXCollector(writer, ["BTC-USDT-SWAP"])
    for raw in (
        _okx("candle1m", [["1796624040000", "48044.1", "48175.1", "48039.0", "48140.8", "60759.17", "607.5917",
                           "29238187.31080000", "0"]]),
        _okx("trades-all", [{"instId": "BTC-USDT-SWAP", "tradeId": "3239735963", "px": "48072.9", "sz": "76.49",
                             "side": "buy", "ts": "1796624179567", "source": "0"}]),
        _okx("books5", [{"asks": [["48144.5", "137.14", "0", "15"], ["48144.6", "0.02", "0", "2"]],
                         "bids": [["48144.4", "262.74", "0", "15"]], "instId": "BTC-USDT-SWAP",
                         "ts": "1796624087701", "seqId": 362811044400}]),
        _okx("bbo-tbt", [{"asks": [["48144.5", "137.14", "0", "15"]], "bids": [["48144.4", "262.74", "0", "15"]],
                          "ts": "1796624087701", "seqId": 362811044400}]),
        _okx("funding-rate", [{"formulaType": "withRate", "fundingRate": "-0.0001113192243616",
                               "fundingTime": "1796630400000", "instId": "BTC-USDT-SWAP", "instType": "SWAP",
                               "method": "current_period", "nextFundingRate": "", "nextFundingTime": "1796659200000",
                               "ts": "1796624068637"}]),
        "pong",
        json.dumps({"event": "subscribe", "arg": {"channel": "books5", "instId": "BTC-USDT-SWAP"}, "connId": "x"}),
        json.dumps({"event": "notice", "msg": "WebSocket port 8443 will be retired soon.", "code": "64010"}),
    ):
        asyncio.run(collector._handle_ws_message(raw))

    by_category = {w["category"]: w for w in writer.records}
    assert list(by_category) == ["kline_1m", "trades", "depth", "bbo", "funding_rate"]
    assert all(w["exchange"] == "okx" and w["symbol"] == "BTC-USDT-SWAP" and w["market_type"] == "futures"
               for w in writer.records)

    kline = by_category["kline_1m"]["record"]
    assert (kline["open_time"], kline["close_time"], kline["close"], kline["volume"]) == (
        1796624040000, 1796624099999, 48140.8, 60759.17)
    trade = by_category["trades"]["record"]
    assert (trade["timestamp"], trade["price"], trade["quantity"], trade["side"], trade["trade_id"]) == (
        1796624179567, 48072.9, 76.49, "buy", "3239735963")
    depth = by_category["depth"]["record"]
    assert depth["asks"] == [[48144.5, 137.14], [48144.6, 0.02]]
    assert depth["version"] == "362811044400"
    bbo = by_category["bbo"]["record"]
    assert (bbo["bid_price"], bbo["bid_quantity"], bbo["ask_price"], bbo["ask_quantity"]) == (
        48144.4, 262.74, 48144.5, 137.14)
    funding = by_category["funding_rate"]["record"]
    assert (funding["timestamp"], funding["rate"], funding["next_funding_time"]) == (
        1796624068637, -0.0001113192243616, 1796630400000)


def test_okx_channels_are_split_by_endpoint_and_funding_is_swap_only():
    collector = OKXCollector(RecordingWriter(), ["BTC-USDT-SWAP", "BTC-USDT"])
    assert collector.public_args() == [
        {"channel": "books5", "instId": "BTC-USDT-SWAP"},
        {"channel": "bbo-tbt", "instId": "BTC-USDT-SWAP"},
        {"channel": "funding-rate", "instId": "BTC-USDT-SWAP"},
        {"channel": "books5", "instId": "BTC-USDT"},
        {"channel": "bbo-tbt", "instId": "BTC-USDT"},
    ]
    assert {a["channel"] for a in collector.business_args()} == {"candle1m", "trades-all"}
    assert collector.monitored_streams() == [("okx", "futures", "BTC-USDT-SWAP"), ("okx", "spot", "BTC-USDT")]


def test_okx_rest_error_code_raises():
    collector = OKXCollector(RecordingWriter(), ["NOPE-USDT-SWAP"])

    class FakeResponse:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def json(self, content_type=None):
            return {"code": "51001", "msg": "Instrument ID does not exist."}

    class FakeSession:
        def get(self, *args, **kwargs):
            return FakeResponse()

    collector.session = FakeSession()
    with pytest.raises(ValueError, match="51001"):
        asyncio.run(collector._fetch_and_write_rest("NOPE-USDT-SWAP"))


def test_gate_funding_is_written_on_change_or_once_a_minute():
    writer = RecordingWriter()
    collector = GateCollector(writer, ["BTC_USDT"])

    def tick(t, rate, next_apply=1796630400):
        return json.dumps({"channel": "futures.tickers", "event": "update", "time_ms": t,
                           "result": [{"contract": "BTC_USDT", "funding_rate": rate, "funding_interval": 28800,
                                       "funding_next_apply": next_apply, "t": t}]})

    t0 = 1796624088000
    for raw in (
        tick(t0, "-0.0000671"),            # first push: written
        tick(t0 + 1000, "-0.0000671"),     # unchanged: skipped
        tick(t0 + 2000, "-0.0000698"),     # rate changed: written
        tick(t0 + 30000, "-0.0000698"),    # unchanged: skipped
        tick(t0 + 62000, "-0.0000698"),    # 60 s since last line: written
        tick(t0 + 63000, "-0.0000698", next_apply=1796659200),  # next settlement changed: written
    ):
        asyncio.run(collector._handle_ws_message(raw))

    assert [w["record"]["timestamp"] - t0 for w in writer.records] == [0, 2000, 62000, 63000]


# ---------------------------------------------------------------- Binance


def _bn(stream, data):
    return json.dumps({"stream": stream, "data": data})


def test_binance_spot_messages_are_normalized():
    # Captured from wss://stream.binance.com:9443/stream on 2026-12-07; spot depth and bookTicker have no symbol
    writer = RecordingWriter()
    collector = BinanceCollector(writer, ["BTCUSDT"], market=BN_SPOT)
    for raw in (
        json.dumps({"result": None, "id": 1}),
        _bn("btcusdt@kline_1m", {"e": "kline", "E": 1796626324017, "s": "BTCUSDT", "k": {
            "t": 1796626320000, "T": 1796626379999, "s": "BTCUSDT", "i": "1m", "o": "48225.46000000",
            "c": "48223.37000000", "h": "48230.06000000", "l": "48223.36000000", "v": "0.42919000", "x": False}}),
        _bn("btcusdt@trade", {"e": "trade", "E": 1796626323761, "s": "BTCUSDT", "t": 6990669647,
                              "p": "48223.37000000", "q": "0.00070000", "T": 1796626323760, "m": True, "M": True}),
        _bn("btcusdt@depth20@100ms", {"lastUpdateId": 104774702074, "bids": [["48223.36000000", "0.00132000"]],
                                      "asks": [["48223.37000000", "1.62597000"]]}),
        _bn("btcusdt@bookTicker", {"u": 104774702063, "s": "BTCUSDT", "b": "48223.36000000", "B": "0.00132000",
                                   "a": "48223.37000000", "A": "1.62597000"}),
    ):
        asyncio.run(collector._handle_ws_message(raw))

    by_category = {w["category"]: w for w in writer.records}
    assert list(by_category) == ["kline_1m", "trades", "depth", "bbo"]
    assert all(w["exchange"] == "binance" and w["symbol"] == "BTCUSDT" and w["market_type"] == "spot"
               for w in writer.records)
    kline = by_category["kline_1m"]["record"]
    assert (kline["open_time"], kline["close_time"], kline["close"], kline["volume"]) == (
        1796626320000, 1796626379999, 48223.37, 0.42919)
    trade = by_category["trades"]["record"]
    assert (trade["timestamp"], trade["side"], trade["trade_id"]) == (1796626323760, "sell", "6990669647")
    depth = by_category["depth"]["record"]
    assert (depth["bids"], depth["asks"], depth["version"]) == ([[48223.36, 0.00132]], [[48223.37, 1.62597]],
                                                                "104774702074")
    bbo = by_category["bbo"]["record"]
    assert (bbo["bid_price"], bbo["ask_quantity"], bbo["version"]) == (48223.36, 1.62597, "104774702063")


def test_binance_perp_depth_bbo_and_funding():
    # Captured from wss://fstream.binance.com/{public,market}/stream on 2026-12-07
    writer = RecordingWriter()
    collector = BinanceCollector(writer, ["BTCUSDT"], market=BN_PERP)

    def mark(e, r):
        return _bn("btcusdt@markPrice@1s", {"e": "markPriceUpdate", "E": e, "s": "BTCUSDT", "p": "48197.58",
                                            "i": "48221.53", "r": r, "T": 1796630400000, "st": 1})

    for raw in (
        _bn("btcusdt@depth20@100ms", {"e": "depthUpdate", "E": 1796626323327, "T": 1796626323326, "s": "BTCUSDT",
                                      "U": 12366733240107, "u": 12366733247899, "pu": 12366733239883,
                                      "b": [["48192.20", "0.956"]], "a": [["48192.30", "3.075"]]}),
        _bn("btcusdt@bookTicker", {"e": "bookTicker", "u": 12366733247772, "s": "BTCUSDT", "b": "48192.20",
                                   "B": "0.956", "a": "48192.30", "A": "3.075", "T": 1796626323324,
                                   "E": 1796626323324}),
        mark(1796626324007, "-0.00012472"),
        mark(1796626325007, "-0.00012472"),   # unchanged within 60 s: skipped
        mark(1796626326007, "-0.00012480"),   # changed: written
    ):
        asyncio.run(collector._handle_ws_message(raw))

    assert [w["category"] for w in writer.records] == ["depth", "bbo", "funding_rate", "funding_rate"]
    assert all(w["market_type"] == "futures" for w in writer.records)
    depth = writer.records[0]["record"]
    assert (depth["timestamp"], depth["bids"], depth["asks"], depth["version"]) == (
        1796626323326, [[48192.2, 0.956]], [[48192.3, 3.075]], "12366733247899")
    funding = writer.records[2]["record"]
    assert (funding["timestamp"], funding["rate"], funding["next_funding_time"]) == (
        1796626324007, -0.00012472, 1796630400000)


def test_binance_perp_splits_streams_over_public_and_market():
    collector = BinanceCollector(RecordingWriter(), ["BTCUSDT"], market=BN_PERP)
    plan = {url: collector.stream_names(["BTCUSDT"], suffixes) for url, suffixes in collector.connection_plan()}
    assert plan == {
        collector.perp_public_ws_url: ["btcusdt@trade", "btcusdt@depth20@100ms", "btcusdt@bookTicker"],
        collector.perp_market_ws_url: ["btcusdt@kline_1m", "btcusdt@markPrice@1s"],
    }
    spot = BinanceCollector(RecordingWriter(), ["BTCUSDT"], market=BN_SPOT)
    assert [url for url, _ in spot.connection_plan()] == [spot.spot_ws_url]
    assert spot.monitored_streams() == [("binance", "spot", "BTCUSDT")]
    assert collector.monitored_streams() == [("binance", "futures", "BTCUSDT")]


def test_binance_rejects_unknown_market():
    with pytest.raises(ValueError):
        BinanceCollector(RecordingWriter(), ["BTCUSDT"], market="futures")
