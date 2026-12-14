"""Live feeds, tested against canned API responses (no network)."""

import time

from btctrader.feeds import live
from btctrader.feeds.hyperliquid import HyperliquidFeed
from btctrader.models import Candle


class FakeResp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


def test_hyperliquid_parses_closed_candles_only(monkeypatch):
    now = int(time.time() * 1000)
    m = now // 60_000 * 60_000
    rows = [
        {"t": m - 120_000, "T": m - 60_001, "o": "48000", "h": "48050", "l": "47990", "c": "48010", "v": "12.5"},
        {"t": m - 60_000, "T": m - 1, "o": "48010", "h": "48030", "l": "48000", "c": "48020", "v": "8"},
        {"t": m, "T": m + 59_999, "o": "48020", "h": "48040", "l": "48015", "c": "48035", "v": "3"},
    ]
    f = HyperliquidFeed()
    monkeypatch.setattr(f.session, "post", lambda url, json, timeout: FakeResp(
        rows if json["type"] == "candleSnapshot" else {"BTC": "48036.5"}))
    cs = f.fetch_closed(10)
    assert [c.close for c in cs] == [48010.0, 48020.0]  # forming candle left out
    assert f.fetch_price() == 48036.5
    assert f.has_liquidations is False


def test_polling_loop_yields_new_candles_and_survives_errors(monkeypatch):
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    calls = {"n": 0}

    class Fake(live.PollingFeed):
        name = "fake"
        warmup = 2

        def fetch_closed(self, limit):
            calls["n"] += 1
            if calls["n"] == 2:
                raise ConnectionError("blip")
            k = calls["n"]
            return [Candle(ts=i * 60_000, open=1, high=1, low=1, close=float(i)) for i in range(k, k + 2)]

        def fetch_price(self):
            return 123.0

    f = Fake()
    got = []
    for item in f.candles():
        got.append(item)
        if len(got) >= 7:
            f.close()
            break
    candles = [g for g in got if g is not None]
    assert [c.close for c in candles] == [1.0, 2.0, 3.0, 4.0, 5.0]  # no repeats
    assert None in got and f.last_price == 123.0
