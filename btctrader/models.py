"""Plain data types shared across the app."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Mode(str, Enum):
    CALM = "CALM"
    HUNT = "HUNT"


class Side(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"

    @property
    def sign(self) -> int:
        return 1 if self is Side.LONG else -1

    @property
    def opposite(self) -> "Side":
        return Side.SHORT if self is Side.LONG else Side.LONG


@dataclass(frozen=True)
class Candle:
    """One closed 1-minute candle. ts is the open time in epoch milliseconds."""

    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    # Liquidations that happened during this candle, in USD notional.
    # long_liq_usd = long positions force-closed (forced selling, pushes price down)
    # short_liq_usd = short positions force-closed (forced buying, pushes price up)
    long_liq_usd: float = 0.0
    short_liq_usd: float = 0.0
    # Change in open interest over this candle, in percent (Hyperliquid live
    # feed only; None when unknown).
    oi_change_pct: float | None = None


@dataclass
class Position:
    side: Side
    entry: float
    qty: float  # BTC
    margin: float  # USD put up for this position
    leverage: float
    stop: float
    take_profit: float | None
    liq_price: float
    opened_ts: int
    mode: Mode
    reason: str
    trail_pct: float | None = None  # trailing stop distance, if any
    best: float = 0.0  # best price seen since entry (for trailing)
    entry_fee: float = 0.0

    @property
    def notional(self) -> float:
        return self.qty * self.entry

    def unrealized(self, price: float) -> float:
        return (price - self.entry) * self.qty * self.side.sign


@dataclass
class Trade:
    side: Side
    mode: Mode
    entry: float
    exit: float
    qty: float
    margin: float
    leverage: float
    pnl: float  # after fees
    fees: float
    opened_ts: int
    closed_ts: int
    reason_in: str
    reason_out: str

    @property
    def return_on_margin(self) -> float:
        return self.pnl / self.margin if self.margin else 0.0

    @property
    def won(self) -> bool:
        return self.pnl > 0


@dataclass
class Event:
    ts: int
    text: str


@dataclass
class Stats:
    trades: list[Trade] = field(default_factory=list)

    @property
    def wins(self) -> int:
        return sum(1 for t in self.trades if t.won)

    @property
    def losses(self) -> int:
        return len(self.trades) - self.wins

    @property
    def win_rate(self) -> float:
        return self.wins / len(self.trades) if self.trades else 0.0
