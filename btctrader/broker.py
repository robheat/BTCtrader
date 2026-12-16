"""Paper broker: simulated fills, fees, stops and liquidation. No real orders.

There is deliberately no code anywhere in this project that sends an order to an
exchange. Going live would be a separate, explicit piece of work.
"""

from __future__ import annotations

from .config import Settings, liq_price
from .models import Candle, Event, Mode, Position, Side, Stats, Trade


class PaperBroker:
    def __init__(self, settings: Settings):
        self.s = settings
        self.balance = settings.starting_balance  # realized cash, after fees
        self.position: Position | None = None
        self.stats = Stats()
        self.events: list[Event] = []
        self._broke_logged = False

    # ---- account ----
    def equity(self, price: float | None = None) -> float:
        if self.position is None or price is None:
            return self.balance
        pos = self.position
        # Isolated margin: an open position can't be worth less than nothing.
        return self.balance + pos.margin + max(pos.unrealized(price), -pos.margin)

    @property
    def is_flat(self) -> bool:
        return self.position is None

    def _fill(self, side: Side, price: float, opening: bool) -> float:
        """Price after slippage. Buying fills higher, selling lower."""
        slip = self.s.slippage_pct / 100
        buying = (side is Side.LONG) == opening
        return price * (1 + slip) if buying else price * (1 - slip)

    def liq_price(self, side: Side, entry: float, leverage: float) -> float:
        return liq_price(side is Side.LONG, entry, leverage, self.s.maintenance_margin_pct)

    # ---- orders ----
    def open(
        self,
        side: Side,
        price: float,
        ts: int,
        stop: float,
        mode: Mode,
        reason: str,
        take_profit: float | None = None,
        trail_pct: float | None = None,
    ) -> Position | None:
        if self.position is not None:
            raise RuntimeError("already in a position")
        if self.balance <= 1.0:
            if not self._broke_logged:
                self._broke_logged = True
                self._log(ts, "Balance too low to trade. Bot stopped opening positions.")
            return None
        fill = self._fill(side, price, opening=True)
        # Every entry needs a stop on the right side of price.
        if (side is Side.LONG and stop >= fill) or (side is Side.SHORT and stop <= fill):
            self._log(ts, f"Skipped {side.value}: stop {stop:,.1f} is on the wrong side of {fill:,.1f}")
            return None
        lev = self.s.leverage
        fee_rate = self.s.taker_fee_pct / 100
        # The entry fee comes out of the balance too, so with margin_fraction
        # near 1 shrink the margin until margin + fee fits.
        margin = min(self.balance * self.s.margin_fraction, self.balance / (1 + lev * fee_rate))
        qty = margin * lev / fill
        fee = qty * fill * fee_rate
        liq = self.liq_price(side, fill, lev)
        # A stop at or past the liquidation price would never fire: the position
        # is liquidated first. Pull it inside, 10% of the way from liquidation
        # back toward the entry.
        if (side is Side.LONG and stop <= liq) or (side is Side.SHORT and stop >= liq):
            new_stop = liq + (fill - liq) * 0.1
            self._log(ts, f"Stop {stop:,.1f} is past liquidation ({liq:,.1f}) at {lev:g}x; "
                          f"moved it to {new_stop:,.1f}")
            stop = new_stop
        self.balance -= margin + fee
        pos = Position(
            side=side,
            entry=fill,
            qty=qty,
            margin=margin,
            leverage=lev,
            stop=stop,
            take_profit=take_profit,
            liq_price=liq,
            opened_ts=ts,
            mode=mode,
            reason=reason,
            trail_pct=trail_pct,
            best=fill,
            entry_fee=fee,
        )
        self.position = pos
        tp = f", target {take_profit:,.1f}" if take_profit else ""
        self._log(ts, f"OPEN {side.value} {mode.value} @ {fill:,.1f}, stop {stop:,.1f}{tp} ({reason})")
        return pos

    def close(self, price: float, ts: int, reason: str, *, slipped: bool = True) -> Trade | None:
        pos = self.position
        if pos is None:
            return None
        exit_px = self._fill(pos.side, price, opening=False) if slipped else price
        exit_fee = pos.qty * exit_px * self.s.taker_fee_pct / 100
        gross = (exit_px - pos.entry) * pos.qty * pos.side.sign
        # Isolated margin: you can't lose more than the margin on the position,
        # and a liquidation takes all of it (the rest goes to the exchange).
        gross = -pos.margin if reason == "LIQUIDATED" else max(gross, -pos.margin)
        if reason == "LIQUIDATED":
            exit_fee = 0.0
        self.balance += pos.margin + gross - exit_fee
        trade = Trade(
            side=pos.side,
            mode=pos.mode,
            entry=pos.entry,
            exit=exit_px,
            qty=pos.qty,
            margin=pos.margin,
            leverage=pos.leverage,
            pnl=gross - pos.entry_fee - exit_fee,
            fees=pos.entry_fee + exit_fee,
            opened_ts=pos.opened_ts,
            closed_ts=ts,
            reason_in=pos.reason,
            reason_out=reason,
        )
        self.stats.trades.append(trade)
        self.position = None
        self._log(
            ts,
            f"CLOSE {pos.side.value} @ {exit_px:,.1f} ({reason}): "
            f"{trade.pnl:+,.2f} USD, {trade.return_on_margin:+.1%} on margin",
        )
        return trade

    # ---- per-candle checks for stops, targets, liquidation ----
    def on_candle(self, c: Candle) -> Trade | None:
        """Check the open position against this candle's range.

        When a stop and a target both fall inside one candle we can't know which
        came first, so we assume the worse one (the stop). Same for liquidation.
        """
        pos = self.position
        if pos is None:
            return None
        long = pos.side is Side.LONG
        adverse = c.low if long else c.high
        favorable = c.high if long else c.low

        liq_hit = adverse <= pos.liq_price if long else adverse >= pos.liq_price
        stop_hit = adverse <= pos.stop if long else adverse >= pos.stop
        stop_before_liq = (pos.stop > pos.liq_price) if long else (pos.stop < pos.liq_price)

        if stop_hit and stop_before_liq:
            # A candle that opens past the stop (a gap, or candles missed while
            # the feed was down) fills at the open, not at the stop.
            gapped = c.open <= pos.stop if long else c.open >= pos.stop
            gapped_past_liq = c.open <= pos.liq_price if long else c.open >= pos.liq_price
            if not gapped_past_liq:
                return self.close(c.open if gapped else pos.stop, c.ts, "stop")
        if liq_hit:
            return self.close(pos.liq_price, c.ts, "LIQUIDATED", slipped=False)
        if pos.take_profit is not None:
            tp_hit = favorable >= pos.take_profit if long else favorable <= pos.take_profit
            if tp_hit:
                return self.close(pos.take_profit, c.ts, "target", slipped=False)

        # Move the trailing stop after the candle (never loosen it).
        if long:
            pos.best = max(pos.best, c.high)
        else:
            pos.best = min(pos.best, c.low)
        if pos.trail_pct:
            trail = pos.best * (1 - pos.side.sign * pos.trail_pct / 100)
            pos.stop = max(pos.stop, trail) if long else min(pos.stop, trail)
        return None

    def _log(self, ts: int, text: str) -> None:
        self.events.append(Event(ts, text))
