"""Live feeds, tested against canned API responses (no network)."""

import time

import pytest
import requests

from btctrader import cli
from btctrader.feeds import live
from btctrader.feeds.hyperliquid import HyperliquidFeed
from btctrader.feeds.live import FeedUnavailable
from btctrader.models import Candle


class FakeResp:
    def __init__(self, data, status=200):
        self._d = data
        self.status_code = status

    def json(self):
        if isinstance(self._d, Exception):
            raise self._d
        return self._d


def meta(oi="12000.5", mark="48036.5", max_lev=40):
    return [
        {"universe": [{"name": "ETH", "maxLeverage": 25}, {"name": "BTC", "maxLeverage": max_lev}]},
        [{"openInterest": "1", "markPx": "3000"}, {"openInterest": oi, "markPx": mark, "midPx": "48036"}],
    ]


def hl_rows(now_ms):
    m = now_ms // 60_000 * 60_000
    return [
        {"t": m - 120_000, "T": m - 60_001, "o": "48000", "h": "48050", "l": "47990", "c": "48010", "v": "12.5"},
        {"t": m - 60_000, "T": m - 1, "o": "48010", "h": "48030", "l": "48000", "c": "48020", "v": "8"},
        {"t": m, "T": m + 59_999, "o": "48020", "h": "48040", "l": "48015", "c": "48035", "v": "3"},
    ]


def hl_feed(monkeypatch, replies):
    """replies: callable(body) -> FakeResp"""
    f = HyperliquidFeed()
    monkeypatch.setattr(f.session, "post", lambda url, json, timeout: replies(json))
    return f


def test_hyperliquid_candles_closed_only(monkeypatch):
    now = int(time.time() * 1000)
    f = hl_feed(monkeypatch, lambda b: FakeResp(hl_rows(now)))
    cs = f.fetch_closed(10)
    assert [c.close for c in cs] == [48010.0, 48020.0]  # forming candle left out
    assert f.has_liquidations is False


def test_hyperliquid_price_open_interest_and_max_leverage(monkeypatch):
    f = hl_feed(monkeypatch, lambda b: FakeResp(meta()))
    assert f.fetch_price() == 48036.5
    assert f.open_interest == 12000.5
    assert f.max_leverage == 40
    assert "12,000 BTC" in f.status() and "40x" in f.status()


def test_hyperliquid_open_interest_change_per_candle(monkeypatch):
    f = hl_feed(monkeypatch, lambda b: FakeResp(meta()))
    def c(minute):
        return Candle(ts=minute * 60_000, open=1, high=1, low=1, close=1, volume=5)
    f.open_interest = 10_000
    assert f.attach_liquidations(c(0)).oi_change_pct is None  # nothing to compare yet
    f.open_interest = 9_950
    got = f.attach_liquidations(c(1))
    assert got.oi_change_pct == pytest.approx(-0.5)
    assert got.volume == 5 and got.long_liq_usd == 0
    # After an outage several candles arrive at once: one OI reading can't be
    # split across them, so the earlier ones and the gap get no OI change.
    f.open_interest = 9_000
    assert f.attach_liquidations(c(2), latest=False).oi_change_pct is None
    assert f.attach_liquidations(c(5)).oi_change_pct is None  # 4 minutes since the last reading
    f.open_interest = 8_910
    assert f.attach_liquidations(c(6)).oi_change_pct == pytest.approx(-1.0)


def test_hyperliquid_bad_candle_rows(monkeypatch):
    f = hl_feed(monkeypatch, lambda b: FakeResp([{"t": 1}]))
    with pytest.raises(FeedUnavailable, match="unexpected candle data"):
        f.fetch_closed(5)


@pytest.mark.parametrize("reply, text", [
    (FakeResp({}, status=429), "rate-limiting"),
    (FakeResp({}, status=500), "HTTP 500"),
    (FakeResp(ValueError("bad")), "isn't JSON"),
    (FakeResp(meta()[0:1]), "couldn't find BTC"),
])
def test_hyperliquid_clear_errors(monkeypatch, reply, text):
    f = hl_feed(monkeypatch, lambda b: reply)
    with pytest.raises(FeedUnavailable, match=text):
        f.fetch_price()


def test_hyperliquid_unreachable(monkeypatch):
    def boom(b):
        raise requests.ConnectionError("no route")
    f = hl_feed(monkeypatch, boom)
    with pytest.raises(FeedUnavailable, match="can't reach Hyperliquid"):
        f.fetch_closed(5)


def test_startup_failure_is_a_clear_exit(monkeypatch):
    f = hl_feed(monkeypatch, lambda b: FakeResp({}, status=503))
    with pytest.raises(SystemExit, match="Couldn't start the hyperliquid feed"):
        next(f.candles())


class Fake(live.PollingFeed):
    name = "fake"
    warmup = 2

    def __init__(self, script):
        super().__init__(poll_seconds=5)
        self.script = script  # list of candle-close lists, or Exception
        self.n = 0

    def fetch_closed(self, limit):
        step = self.script[min(self.n, len(self.script) - 1)]
        self.n += 1
        if isinstance(step, Exception):
            raise step
        return [Candle(ts=int(v) * 60_000, open=1, high=1, low=1, close=float(v)) for v in step]

    def fetch_price(self):
        return 123.0


def drain(feed, n):
    got = []
    for item in feed.candles():
        got.append(item)
        if len(got) >= n:
            feed.close()
            break
    return got


def test_polling_loop_yields_each_candle_once_and_backs_off(monkeypatch):
    sleeps = []
    monkeypatch.setattr(live.time, "sleep", sleeps.append)
    monkeypatch.setattr(live.time, "time", lambda: 6 * 60)  # keep the stale check quiet
    f = Fake([[1, 2], FeedUnavailable("blip"), FeedUnavailable("blip"), [3, 4], [4, 5]])
    got = drain(f, 8)
    assert [c.close for c in got if c is not None] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert sleeps[:4] == [5, 10, 20, 5]  # doubles after each failure, resets after success
    assert f.last_price == 123.0


def test_polling_loop_flags_stale_data(monkeypatch):
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    monkeypatch.setattr(live.time, "time", lambda: 10 * 60)  # 8 minutes after candle 1 closed
    f = Fake([[0, 1], [0, 1]])
    drain(f, 3)
    assert "no new candle" in f.error


def test_cli_defaults_to_hyperliquid_and_check(monkeypatch, capsys):
    made = {}

    class Checked:
        name = "hyperliquid"

        def fetch_price(self):
            return 48000.0

        def fetch_closed(self, n):
            return [Candle(ts=0, open=1, high=2, low=0.5, close=1.5, volume=3)]

        def status(self):
            return "open interest 12,000 BTC, max 40x"

        def close(self):
            pass

    def fake_make(name, **kw):
        made["name"] = name
        return Checked()

    monkeypatch.setattr(cli, "make_feed", fake_make)
    assert cli.main(["--check", "--config", "nope.toml"]) == 0
    assert made["name"] == "hyperliquid"
    out = capsys.readouterr().out
    assert "$48,000.0" in out and "OK." in out


def test_cli_rejects_leverage_over_hyperliquid_limit(capsys):
    assert cli.main(["--leverage", "50", "--config", "nope.toml"]) == 2
    assert "40" in capsys.readouterr().err


def test_polling_loop_catches_up_after_an_outage(monkeypatch):
    clock = {"now": 3 * 60}
    asked = []
    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    monkeypatch.setattr(live.time, "time", lambda: clock["now"])

    class Gap(Fake):
        def fetch_closed(self, limit):
            asked.append(limit)
            self.n += 1
            if self.n == 1:  # warm-up
                return [Candle(ts=v * 60_000, open=1, high=1, low=1, close=float(v)) for v in (1, 2)]
            if self.n == 2:  # the feed goes down for half an hour
                clock["now"] = 30 * 60
                raise FeedUnavailable("down")
            return [Candle(ts=v * 60_000, open=1, high=1, low=1, close=float(v))
                    for v in range(max(1, 30 - limit), 30)]

    got = drain(Gap([]), 30)
    closes = [c.close for c in got if c is not None]
    assert closes[:5] == [1.0, 2.0, 3.0, 4.0, 5.0]  # nothing skipped
    assert max(asked) >= 27
