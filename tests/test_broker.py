import pytest

from btctrader.broker import PaperBroker
from btctrader.config import Settings
from btctrader.models import Mode, Side

from helpers import candle


def broker(**kw):
    s = Settings(starting_balance=100.0, leverage=5, margin_fraction=0.5,
                 taker_fee_pct=0.0, slippage_pct=0.0, **kw)
    return PaperBroker(s)


def test_long_profit_and_fees():
    b = PaperBroker(Settings(starting_balance=100.0, leverage=10, margin_fraction=1.0,
                             taker_fee_pct=0.05, slippage_pct=0.0))
    b.open(Side.LONG, 50_000, 0, stop=49_000, mode=Mode.CALM, reason="t")
    t = b.close(50_500, 1, "test")
    # 1% move * 10x on $100 margin = $10 gross; fees 0.05% on ~$1000 notional each side
    assert t.pnl == pytest.approx(10 - 0.5 - 0.505, rel=1e-3)
    assert b.balance == pytest.approx(100 + t.pnl)
    assert b.is_flat


def test_stop_hit_on_candle():
    b = broker()
    b.open(Side.SHORT, 48_000, 0, stop=48_100, mode=Mode.HUNT, reason="t")
    t = b.on_candle(candle(1, 48_050, high=48_120, low=47_990))
    assert t is not None and t.reason_out == "stop" and t.exit == 48_100
    assert t.pnl < 0


def test_stop_beats_target_in_same_candle():
    b = broker()
    b.open(Side.LONG, 48_000, 0, stop=47_900, take_profit=48_100, mode=Mode.CALM, reason="t")
    t = b.on_candle(candle(1, 48_000, high=48_150, low=47_850))
    assert t.reason_out == "stop"


def test_target_hit():
    b = broker()
    b.open(Side.LONG, 48_000, 0, stop=47_900, take_profit=48_100, mode=Mode.CALM, reason="t")
    t = b.on_candle(candle(1, 48_090, high=48_120, low=47_990))
    assert t.reason_out == "target" and t.pnl > 0


def test_liquidation_when_stop_is_past_liq_price():
    s = Settings(starting_balance=100.0, leverage=100, margin_fraction=1.0,
                 taker_fee_pct=0.0, slippage_pct=0.0)
    b = PaperBroker(s)
    # 100x: liquidation roughly 0.5% away; stop at 2% never gets a chance
    b.open(Side.LONG, 50_000, 0, stop=49_000, mode=Mode.HUNT, reason="t")
    t = b.on_candle(candle(1, 49_500, high=50_000, low=49_400))
    assert t.reason_out == "LIQUIDATED"
    assert t.pnl == pytest.approx(-100.0)
    assert b.balance == pytest.approx(0.0)


def test_trailing_stop_only_tightens():
    b = broker()
    b.open(Side.LONG, 48_000, 0, stop=47_800, mode=Mode.HUNT, reason="t", trail_pct=0.5)
    b.on_candle(candle(1, 48_500, high=48_600, low=48_400))
    assert b.position.stop == pytest.approx(48_600 * 0.995)
    before = b.position.stop
    b.on_candle(candle(2, 48_400, high=48_450, low=48_380))
    assert b.position.stop == before


def test_rejects_stop_on_wrong_side():
    b = broker()
    assert b.open(Side.LONG, 48_000, 0, stop=48_100, mode=Mode.CALM, reason="t") is None
    assert b.is_flat


def test_cannot_lose_more_than_margin_on_gap():
    b = broker()
    b.open(Side.LONG, 48_000, 0, stop=47_000, mode=Mode.CALM, reason="t")
    t = b.close(30_000, 1, "gap")
    assert t.pnl == pytest.approx(-50.0)
