import pytest

from btctrader.broker import PaperBroker
from btctrader.config import Settings
from btctrader.models import Mode, Side
from btctrader.strategy import CalmHuntStrategy

from helpers import candle, flat_range


def setup(has_liq=True, **kw):
    s = Settings(starting_balance=100.0, taker_fee_pct=0.0, slippage_pct=0.0, **kw)
    b = PaperBroker(s)
    return s, b, CalmHuntStrategy(s, b, has_liquidations=has_liq)


def warm(strat, n=60):
    for c in flat_range(n):
        strat.on_candle(c)
    return n


def test_calm_scalps_long_near_range_low():
    s, b, st = setup()
    i = warm(st)
    st.on_candle(candle(i, 47_830, high=47_850, low=47_815))
    assert b.position is not None
    assert b.position.side is Side.LONG and b.position.mode is Mode.CALM
    assert b.position.stop < st.range.low  # every entry has a stop


def test_break_without_liquidations_stays_calm():
    s, b, st = setup()
    i = warm(st)
    st.on_candle(candle(i, 47_600, open_=47_900, high=47_910, low=47_590, long_liq=50_000))
    assert st.mode is Mode.CALM


def test_liquidations_without_break_stays_calm():
    s, b, st = setup()
    i = warm(st)
    st.on_candle(candle(i, 48_040, high=48_060, low=48_020, long_liq=20_000_000))
    assert st.mode is Mode.CALM


def test_breakdown_with_long_liquidations_hunts_short():
    s, b, st = setup()
    i = warm(st)
    st.on_candle(candle(i, 47_600, open_=47_900, high=47_910, low=47_590, long_liq=10_000_000))
    assert st.mode is Mode.HUNT and st.hunt_dir is Side.SHORT
    assert b.position.side is Side.SHORT and b.position.mode is Mode.HUNT


def test_breakdown_needs_longs_liquidated_not_shorts():
    s, b, st = setup()
    i = warm(st)
    st.on_candle(candle(i, 47_600, open_=47_900, high=47_910, low=47_590, short_liq=10_000_000))
    assert st.mode is Mode.CALM


def test_flips_when_move_runs_out():
    s, b, st = setup(exhaust_bars=3, flip_retrace_pct=0.2)
    i = warm(st)
    st.on_candle(candle(i, 47_600, open_=47_900, high=47_910, low=47_590, long_liq=10_000_000))
    i += 1
    # keep dropping to a bottom at 47,300
    for p in (47_500, 47_400, 47_310):
        st.on_candle(candle(i, p, long_liq=5_000_000)); i += 1
    # stall above the bottom, then bounce
    for p in (47_330, 47_340, 47_350, 47_420):
        st.on_candle(candle(i, p, low=p - 5, high=p + 5)); i += 1
    assert st.hunt_dir is Side.LONG
    assert b.position.side is Side.LONG
    assert b.position.stop < 47_305  # stop just past the bottom
    assert any("FLIP SHORT -> LONG" in e.text for e in b.events)
    assert b.stats.trades[-1].side is Side.SHORT and b.stats.trades[-1].pnl > 0


def test_volume_spike_stands_in_without_liquidation_data():
    s, b, st = setup(has_liq=False)
    i = warm(st)
    st.on_candle(candle(i, 48_400, open_=48_000, high=48_410, low=47_990, vol=1_000))
    assert st.mode is Mode.HUNT and st.hunt_dir is Side.LONG


def test_no_trades_while_warming_up():
    s, b, st = setup()
    for c in flat_range(30):
        st.on_candle(c)
    assert st.warming_up and b.is_flat


def test_volume_trigger_uses_typical_volume_not_average():
    # One huge candle in the history shouldn't raise the bar for the next spike.
    s, b, st = setup(has_liq=False)
    i = warm(st)
    st.history[-30] = candle(0, 47_950, vol=50_000)
    st.on_candle(candle(i, 48_400, open_=48_000, high=48_410, low=47_990, vol=400))
    assert st.mode is Mode.HUNT


def test_open_interest_check_when_enabled():
    from dataclasses import replace
    brk = dict(open_=48_000, high=48_410, low=47_990, vol=1_000)
    # OI rose: not liquidations, so no trigger
    s, b, st = setup(has_liq=False, oi_drop_pct=0.1)
    i = warm(st)
    st.on_candle(replace(candle(i, 48_400, **brk), oi_change_pct=0.3))
    assert st.mode is Mode.CALM
    # OI fell: positions closed out, trigger
    s, b, st = setup(has_liq=False, oi_drop_pct=0.1)
    i = warm(st)
    st.on_candle(replace(candle(i, 48_400, **brk), oi_change_pct=-0.4))
    assert st.mode is Mode.HUNT
    # OI unknown (warm-up candles): volume alone decides
    s, b, st = setup(has_liq=False, oi_drop_pct=0.1)
    i = warm(st)
    st.on_candle(candle(i, 48_400, **brk))
    assert st.mode is Mode.HUNT


def test_calm_position_on_the_right_side_becomes_a_hunt_trade():
    s, b, st = setup()
    i = warm(st)
    st.on_candle(candle(i, 47_830, high=47_850, low=47_815))  # calm long near range low
    i += 1
    assert b.position.mode is Mode.CALM and b.position.take_profit is not None
    # A breakout up with shorts liquidated, but on a candle that never reached
    # the scalp target (so the calm trade is still open).
    pos = b.position
    pos.take_profit = 49_000
    st.on_candle(candle(i, 48_200, open_=48_050, high=48_210, low=48_040, short_liq=10_000_000))
    assert st.mode is Mode.HUNT and st.hunt_dir is Side.LONG
    assert b.position is pos and pos.mode is Mode.HUNT
    assert pos.take_profit is None and pos.trail_pct == s.hunt_trail_pct
    assert pos.stop == pytest.approx(48_200 * (1 - s.hunt_stop_pct / 100))


def test_flip_on_a_fresh_trigger_uses_a_sensible_stop():
    s, b, st = setup()
    i = warm(st)
    st.on_candle(candle(i, 47_600, open_=47_900, high=47_910, low=47_590, long_liq=10_000_000))
    i += 1
    # The drop bottoms far below, then a sharp squeeze breaks back up with
    # shorts liquidated before the move has time to look exhausted.
    for p in (47_400, 46_800):
        st.on_candle(candle(i, p, long_liq=5_000_000)); i += 1
    st.on_candle(candle(i, 47_550, open_=46_820, high=47_560, low=46_810, short_liq=40_000_000))
    assert st.hunt_dir is Side.LONG and b.position.side is Side.LONG
    # The old bottom (46,795) is 1.6% away; the usual hunt stop is tighter.
    assert b.position.stop == pytest.approx(47_550 * (1 - s.hunt_stop_pct / 100))
