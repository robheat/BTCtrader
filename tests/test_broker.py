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
    # All-in: the margin shrinks so margin + entry fee fit in $100.
    margin = 100 / 1.005
    assert t.margin == pytest.approx(margin)
    # 1% move * 10x = 10% of margin gross; fees 0.05% on the notional each side
    gross = margin * 10 * 0.01
    fees = margin * 10 * 0.0005 + margin * 10 * 1.01 * 0.0005
    assert t.pnl == pytest.approx(gross - fees, rel=1e-6)
    assert b.balance == pytest.approx(100 + t.pnl)
    assert b.is_flat


def test_all_in_never_leaves_a_negative_balance():
    b = PaperBroker(Settings(starting_balance=100.0, leverage=40, margin_fraction=1.0,
                             taker_fee_pct=0.045, slippage_pct=0.01))
    b.open(Side.LONG, 50_000, 0, stop=49_900, mode=Mode.CALM, reason="t")
    assert b.balance >= 0
    assert b.balance == pytest.approx(0.0, abs=1e-9)


def test_liquidation_price_matches_hyperliquid_formula():
    b = broker(maintenance_margin_pct=1.25)
    # Equity hits maintenance margin: entry/lev + (p - entry) = mm * p
    assert b.liq_price(Side.LONG, 50_000, 5) == pytest.approx(50_000 * 0.8 / 0.9875)
    assert b.liq_price(Side.SHORT, 50_000, 5) == pytest.approx(50_000 * 1.2 / 1.0125)
    for side in Side:
        p = b.liq_price(side, 50_000, 5)
        equity = 10_000 + (p - 50_000) * 1 * side.sign  # 1 BTC, $10k margin
        assert equity == pytest.approx(0.0125 * p)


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


def test_stop_past_liq_price_is_pulled_inside():
    s = Settings(starting_balance=100.0, leverage=100, margin_fraction=1.0,
                 taker_fee_pct=0.0, slippage_pct=0.0, max_leverage=125, maintenance_margin_pct=0.4)
    b = PaperBroker(s)
    # 100x: liquidation about 0.6% away, so a stop 2% away would never fire.
    pos = b.open(Side.LONG, 50_000, 0, stop=49_000, mode=Mode.HUNT, reason="t")
    assert pos.liq_price < pos.stop < 50_000
    assert any("past liquidation" in e.text for e in b.events)
    t = b.on_candle(candle(1, 49_500, open_=50_000, high=50_000, low=49_400))
    assert t.reason_out == "stop" and t.exit == pytest.approx(pos.stop)
    assert -100 < t.pnl < 0


def test_liquidation_when_candle_gaps_past_it():
    s = Settings(starting_balance=100.0, leverage=10, margin_fraction=1.0,
                 taker_fee_pct=0.0, slippage_pct=0.0)
    b = PaperBroker(s)
    pos = b.open(Side.LONG, 50_000, 0, stop=49_000, mode=Mode.HUNT, reason="t")
    t = b.on_candle(candle(1, 44_000, open_=44_500, high=44_600, low=43_900))
    assert pos.liq_price > 44_500
    assert t.reason_out == "LIQUIDATED"
    assert t.pnl == pytest.approx(-100.0)
    assert b.balance == pytest.approx(0.0)


def test_stop_fills_at_open_when_candle_gaps_past_it():
    b = broker()
    b.open(Side.LONG, 48_000, 0, stop=47_900, mode=Mode.HUNT, reason="t")
    t = b.on_candle(candle(1, 47_820, open_=47_850, high=47_860, low=47_800))
    assert t.reason_out == "stop" and t.exit == 47_850
    b.open(Side.SHORT, 48_000, 2, stop=48_100, mode=Mode.HUNT, reason="t")
    t = b.on_candle(candle(3, 48_200, open_=48_150, high=48_210, low=48_140))
    assert t.exit == 48_150


def test_equity_never_counts_more_than_the_margin_lost():
    b = broker()
    b.open(Side.LONG, 48_000, 0, stop=47_000, mode=Mode.CALM, reason="t")
    assert b.equity(10_000) == pytest.approx(50.0)  # the other half of the balance


def test_low_balance_message_once():
    b = broker()
    b.balance = 0.5
    for i in range(3):
        assert b.open(Side.LONG, 48_000, i, stop=47_900, mode=Mode.CALM, reason="t") is None
    assert sum("Balance too low" in e.text for e in b.events) == 1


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
