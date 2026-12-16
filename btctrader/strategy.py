"""The calm/hunt strategy, one decision per closed 1-minute candle.

The five rules, as described in the post this is built from:

1. One coin only: bitcoin. One chart, nothing else.
2. A boring default: CALM mode runs small scalps inside the current range, so the
   bot is already in the market when a move starts.
3. One clear trigger: switch to HUNT only when price breaks a key level AND
   liquidations spike in the same direction (longs liquidated on a breakdown,
   shorts liquidated on a breakout). No switching on a feeling.
4. No loyalty to a direction: in HUNT, trade with the move; when the move runs
   out (no new extreme for a few candles and a real pullback), flip.
5. Take the other side at the top: a fresh peak or bottom that stalls gets traded
   the other way, with the stop just past that extreme.

Every entry has a stop.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from .broker import PaperBroker
from .config import Settings
from .models import Candle, Mode, Side


@dataclass
class Range:
    low: float
    high: float

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2

    @property
    def width_pct(self) -> float:
        return (self.high - self.low) / self.mid * 100

    def position(self, price: float) -> float:
        """0 at the range low, 1 at the range high."""
        span = self.high - self.low
        return (price - self.low) / span if span > 0 else 0.5


class CalmHuntStrategy:
    def __init__(self, settings: Settings, broker: PaperBroker, has_liquidations: bool = True):
        self.s = settings
        self.broker = broker
        self.has_liq = has_liquidations
        self.history: deque[Candle] = deque(maxlen=max(240, settings.range_lookback * 2))
        self.mode = Mode.CALM
        self.range: Range | None = None
        # hunt state
        self.hunt_dir: Side | None = None
        self.extreme: float | None = None
        self.bars_since_extreme = 0
        self.quiet_bars = 0
        self.last_trigger: str = ""

    @property
    def warming_up(self) -> bool:
        return len(self.history) < self.s.range_lookback

    # ------------------------------------------------------------------ main step
    def on_candle(self, c: Candle) -> None:
        # Stops / targets / liquidation of the open position come first.
        self.broker.on_candle(c)

        if self.warming_up:
            self.history.append(c)
            return

        recent = list(self.history)[-self.s.range_lookback :]
        self.range = Range(min(x.low for x in recent), max(x.high for x in recent))
        prev_close = self.history[-1].close
        trigger = self._trigger(c, prev_close)
        spike = self._spike(c, side=None)

        if self.mode is Mode.CALM:
            if trigger is not None:
                self._start_hunt(trigger, c)
            else:
                self._calm(c)
        else:
            self._hunt(c, trigger, spike)

        self.history.append(c)

    # ------------------------------------------------------------------ trigger
    def _broke(self, c: Candle, prev_close: float) -> Side | None:
        """Did this candle close through a key level? Returns the direction."""
        buf = self.s.break_buffer_pct / 100
        rng = self.range
        step = self.s.round_level_step
        below = math.floor(prev_close / step) * step  # round level at/below
        above = math.ceil(prev_close / step) * step  # round level at/above

        down = c.close < rng.low * (1 - buf) or (prev_close >= below > c.close * (1 + buf))
        up = c.close > rng.high * (1 + buf) or (prev_close <= above < c.close * (1 - buf))
        if down and not up:
            return Side.SHORT
        if up and not down:
            return Side.LONG
        return None

    def _liq_baseline(self) -> float:
        """Typical liquidations per candle over recent history (USD).

        Median, not mean, so one big cascade doesn't raise the bar for the next.
        """
        hist = sorted(x.long_liq_usd + x.short_liq_usd for x in self.history)
        return hist[len(hist) // 2] if hist else 0.0

    def _spike(self, c: Candle, side: Side | None) -> bool:
        """Liquidation spike (or volume spike when there is no liquidation data).

        side=SHORT asks "are longs getting liquidated?" (fuel for a drop),
        side=LONG asks "are shorts getting liquidated?" (fuel for a squeeze),
        side=None asks about either.
        """
        if not self.has_liq:
            return self._volume_spike(c)

        n = self.s.liq_window
        window = list(self.history)[-(n - 1) :] + [c] if n > 1 else [c]
        if side is Side.SHORT:
            total = sum(x.long_liq_usd for x in window)
        elif side is Side.LONG:
            total = sum(x.short_liq_usd for x in window)
        else:
            total = sum(x.long_liq_usd + x.short_liq_usd for x in window)
        threshold = max(self.s.liq_min_usd, self.s.liq_spike_mult * self._liq_baseline() * n)
        return total >= threshold

    def _volume_spike(self, c: Candle) -> bool:
        """Stand-in for a liquidation spike when the feed has no liquidation data.

        A candle with volume_spike_mult times the typical (median) volume. If
        oi_drop_pct is set and the feed reports open interest, open interest
        must also have fallen by that much: liquidations close positions.
        """
        vols = sorted(x.volume for x in list(self.history)[-self.s.range_lookback :])
        typical = vols[len(vols) // 2] if vols else 0.0
        if typical <= 0 or c.volume < self.s.volume_spike_mult * typical:
            return False
        if self.s.oi_drop_pct > 0 and c.oi_change_pct is not None:
            return c.oi_change_pct <= -self.s.oi_drop_pct
        return True

    def _trigger(self, c: Candle, prev_close: float) -> Side | None:
        side = self._broke(c, prev_close)
        if side is None or not self._spike(c, side):
            return None
        what = "liquidations" if self.has_liq else "volume spike"
        lvl = "down through" if side is Side.SHORT else "up through"
        self.last_trigger = f"broke {lvl} a key level with {what}"
        return side

    # ------------------------------------------------------------------ calm
    def _calm(self, c: Candle) -> None:
        if not self.broker.is_flat:
            return
        last = self.broker.stats.trades[-1] if self.broker.stats.trades else None
        if last and last.reason_out in ("stop", "LIQUIDATED"):
            if (c.ts - last.closed_ts) < self.s.calm_pause_after_stop * 60_000:
                return  # just got stopped: let the range prove itself again
        rng = self.range
        if not (self.s.min_range_pct <= rng.width_pct <= self.s.max_range_pct):
            return
        p = rng.position(c.close)
        zone = self.s.calm_entry_zone
        buf = self.s.calm_stop_buffer_pct / 100
        tp = self.s.calm_tp_pct / 100
        # Don't buy a candle that is still making new lows (or sell new highs):
        # that's a breakdown in progress, not a bounce off the range edge.
        if p <= zone and c.low > rng.low:
            target = min(c.close * (1 + tp), rng.high)
            if target > c.close:
                self.broker.open(
                    Side.LONG, c.close, c.ts, stop=rng.low * (1 - buf), mode=Mode.CALM,
                    reason="calm scalp near range low", take_profit=target,
                )
        elif p >= 1 - zone and c.high < rng.high:
            target = max(c.close * (1 - tp), rng.low)
            if target < c.close:
                self.broker.open(
                    Side.SHORT, c.close, c.ts, stop=rng.high * (1 + buf), mode=Mode.CALM,
                    reason="calm scalp near range high", take_profit=target,
                )

    # ------------------------------------------------------------------ hunt
    def _start_hunt(self, side: Side, c: Candle) -> None:
        self.mode = Mode.HUNT
        self.hunt_dir = side
        self.extreme = c.low if side is Side.SHORT else c.high
        self.bars_since_extreme = 0
        self.quiet_bars = 0
        self.broker._log(c.ts, f"CALM -> HUNT: {self.last_trigger}")
        self._enter_with_move(side, c, "hunt: trade with the break")

    def _hunt_stop(self, side: Side, price: float) -> float:
        return price * (1 - side.sign * self.s.hunt_stop_pct / 100)

    def _enter_with_move(self, side: Side, c: Candle, reason: str) -> None:
        pos = self.broker.position
        if pos is not None:
            if pos.side is side:
                if pos.mode is Mode.CALM:
                    # Already in on the right side from a calm scalp: let it run
                    # as a hunt trade (no small target, trailing stop) instead
                    # of cashing out at the scalp target.
                    pos.mode = Mode.HUNT
                    pos.take_profit = None
                    pos.trail_pct = self.s.hunt_trail_pct
                    hunt = self._hunt_stop(side, c.close)
                    pos.stop = max(pos.stop, hunt) if side is Side.LONG else min(pos.stop, hunt)
                    self.broker._log(c.ts, f"Calm {side.value} kept as a hunt trade, stop {pos.stop:,.1f}")
                return
            self.broker.close(c.close, c.ts, "mode switch")
        stop = self._hunt_stop(side, c.close)
        self.broker.open(
            side, c.close, c.ts, stop=stop, mode=Mode.HUNT, reason=reason,
            trail_pct=self.s.hunt_trail_pct,
        )

    def _flip(self, c: Candle, why: str, *, on_trigger: bool = False) -> None:
        old_dir, old_extreme = self.hunt_dir, self.extreme
        new_dir = old_dir.opposite
        if self.broker.position is not None:
            self.broker.close(c.close, c.ts, "flip")
        self.hunt_dir = new_dir
        self.extreme = c.high if new_dir is Side.LONG else c.low
        self.bars_since_extreme = 0
        self.quiet_bars = 0  # give the new move time before calling it quiet
        buf = self.s.flip_stop_buffer_pct / 100
        # The stop goes just past the extreme the move just made.
        stop = old_extreme * (1 - buf) if new_dir is Side.LONG else old_extreme * (1 + buf)
        if on_trigger:
            # A fresh break the other way can come long after the old extreme,
            # which may be far off. Use the usual hunt stop if it's tighter.
            hunt = self._hunt_stop(new_dir, c.close)
            stop = max(stop, hunt) if new_dir is Side.LONG else min(stop, hunt)
        self.broker._log(c.ts, f"FLIP {old_dir.value} -> {new_dir.value}: {why}")
        self.broker.open(
            new_dir, c.close, c.ts, stop=stop, mode=Mode.HUNT,
            reason=f"take the other side after {'bottom' if new_dir is Side.LONG else 'peak'} "
            f"at {old_extreme:,.1f}",
            trail_pct=self.s.hunt_trail_pct,
        )

    def _hunt(self, c: Candle, trigger: Side | None, spike: bool) -> None:
        d = self.hunt_dir
        made_new_extreme = (c.low < self.extreme) if d is Side.SHORT else (c.high > self.extreme)
        if made_new_extreme:
            self.extreme = c.low if d is Side.SHORT else c.high
            self.bars_since_extreme = 0
        else:
            self.bars_since_extreme += 1
        self.quiet_bars = 0 if spike else self.quiet_bars + 1

        # A fresh trigger the other way (e.g. a short squeeze) flips at once.
        if trigger is not None and trigger is not d:
            self._flip(c, self.last_trigger, on_trigger=True)
            return

        # Has the move run out? No new extreme for a while and a real pullback.
        pullback = (c.close - self.extreme) / self.extreme * 100 * (-d.sign)
        if self.bars_since_extreme >= self.s.exhaust_bars and pullback >= self.s.flip_retrace_pct:
            self._flip(
                c,
                f"move ran out at {self.extreme:,.1f} "
                f"({self.bars_since_extreme} candles, {pullback:.2f}% pullback)",
            )
            return

        # Flat (trailing stop took us out) but the move is still going: rejoin it.
        if self.broker.is_flat and made_new_extreme:
            self._enter_with_move(d, c, "hunt: move continuing")
            return

        # Back to calm once liquidations dry up and price settles into a range.
        if self.quiet_bars >= self.s.calm_cooldown_bars:
            recent = list(self.history)[-self.s.calm_cooldown_bars :] + [c]
            settled = Range(min(x.low for x in recent), max(x.high for x in recent))
            if settled.width_pct <= self.s.max_range_pct:
                self.mode = Mode.CALM
                self.hunt_dir = None
                self.extreme = None
                quiet = "liquidations" if self.has_liq else "volume"
                self.broker._log(c.ts, f"HUNT -> CALM: {quiet} quiet, price back in a range")
