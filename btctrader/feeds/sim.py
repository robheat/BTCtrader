"""A made-up day of BTC, shaped like the session in the post.

This is synthetic data for trying the app with no internet and no keys. It is
not a backtest of real prices and says nothing about real performance.

Shape: a quiet range for five hours, a breakdown through 48,000 with longs
getting liquidated, a bottom near 47,400, a squeeze up to about 48,650 with
shorts getting liquidated, a stall at the top, a pullback, then quiet again.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from datetime import datetime, timezone

from ..models import Candle
from .base import Feed

# (minutes, anchor price at end of segment, mean-reversion strength,
#  noise per minute, (long_liq range USD), (short_liq range USD), volume multiplier)
SEGMENTS = [
    (300, 48_030, 0.30, 22, (20e3, 250e3), (20e3, 250e3), 1.0),  # calm range
    (25, 47_405, 0.45, 30, (3e6, 15e6), (0, 200e3), 4.0),  # breakdown, longs liquidated
    (20, 47_470, 0.35, 25, (100e3, 800e3), (100e3, 800e3), 1.6),  # bottoming
    (95, 48_644, 0.40, 28, (0, 300e3), (1e6, 6e6), 3.0),  # squeeze, shorts liquidated
    (15, 48_600, 0.35, 20, (100e3, 600e3), (100e3, 600e3), 1.4),  # stall at the top
    (40, 48_260, 0.40, 25, (500e3, 2.5e6), (0, 300e3), 2.0),  # pullback
    (240, 48_260, 0.30, 20, (20e3, 250e3), (20e3, 250e3), 1.0),  # quiet again
]

START = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)


def generate(seed: int = 7) -> list[Candle]:
    rnd = random.Random(seed)
    ts = int(START.timestamp() * 1000)
    price = 48_030.0
    anchor_start = price
    out: list[Candle] = []
    for minutes, anchor_end, pull, noise, lliq, sliq, volmult in SEGMENTS:
        for i in range(minutes):
            anchor = anchor_start + (anchor_end - anchor_start) * (i + 1) / minutes
            o = price
            # walk a few ticks inside the minute to get a believable high/low
            path = [o]
            p = o
            for _ in range(4):
                p += pull * (anchor - p) / 4 + rnd.gauss(0, noise / 2)
                path.append(p)
            c = path[-1]
            hi = max(path) + abs(rnd.gauss(0, noise / 4))
            lo = min(path) - abs(rnd.gauss(0, noise / 4))
            vol = rnd.uniform(40, 140) * volmult
            out.append(
                Candle(
                    ts=ts,
                    open=round(o, 1),
                    high=round(hi, 1),
                    low=round(lo, 1),
                    close=round(c, 1),
                    volume=round(vol, 3),
                    long_liq_usd=round(rnd.uniform(*lliq)),
                    short_liq_usd=round(rnd.uniform(*sliq)),
                )
            )
            price = c
            ts += 60_000
        anchor_start = anchor_end
    return out


class SimFeed(Feed):
    name = "sim"

    def __init__(self, seed: int = 7, liquidations: bool = False):
        """liquidations=False mimics Hyperliquid: no liquidation data, so the
        strategy triggers on volume spikes instead."""
        super().__init__()
        self.seed = seed
        self.has_liquidations = liquidations

    def candles(self) -> Iterator[Candle]:
        for c in generate(self.seed):
            if not self.has_liquidations:
                c = Candle(c.ts, c.open, c.high, c.low, c.close, c.volume)
            self.last_price = c.close
            yield c
