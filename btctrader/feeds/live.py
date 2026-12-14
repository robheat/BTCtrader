"""Shared polling loop for live, read-only feeds."""

from __future__ import annotations

import time
from collections.abc import Iterator

from ..models import Candle
from .base import Feed


class PollingFeed(Feed):
    live = True
    warmup = 120  # closed candles fetched at start so the range is known at once

    def __init__(self, poll_seconds: float = 5):
        super().__init__()
        self.poll_seconds = poll_seconds
        self._running = True
        self.error = ""

    # Subclasses implement these two.
    def fetch_closed(self, limit: int) -> list[Candle]:
        """Most recent closed 1m candles, oldest first."""
        raise NotImplementedError

    def fetch_price(self) -> float | None:
        raise NotImplementedError

    def attach_liquidations(self, c: Candle) -> Candle:
        return c

    def candles(self) -> Iterator[Candle | None]:
        last_ts = 0
        try:
            warm = self.fetch_closed(self.warmup)
        except Exception as e:
            hint = (
                "\nBinance blocks some regions, including the US. Try --feed hyperliquid."
                if self.name == "binance" else ""
            )
            raise SystemExit(f"Couldn't get BTC candles from {self.name}: {e}{hint}") from e
        for c in warm:
            last_ts = c.ts
            self.last_price = c.close
            yield c
        while self._running:
            time.sleep(self.poll_seconds)
            try:
                price = self.fetch_price()
                if price:
                    self.last_price = price
                fresh = [c for c in self.fetch_closed(5) if c.ts > last_ts]
            except Exception as e:  # network blips shouldn't kill the run
                self.error = str(e)
                yield None
                continue
            self.error = ""
            for c in fresh:
                last_ts = c.ts
                yield self.attach_liquidations(c)
            yield None

    def close(self) -> None:
        self._running = False
