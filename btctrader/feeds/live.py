"""Shared polling loop for live, read-only feeds."""

from __future__ import annotations

import time
from collections.abc import Iterator

from ..models import Candle
from .base import Feed

MAX_BACKOFF_SECONDS = 60
STALE_AFTER_SECONDS = 180  # warn if no new candle for this long
MAX_CATCH_UP = 500  # most candles fetched at once after an outage


class FeedUnavailable(Exception):
    """The exchange couldn't be reached or sent something unusable."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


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

    def attach_liquidations(self, c: Candle, latest: bool = True) -> Candle:
        """Add extra data to a freshly closed candle. latest is False for all
        but the newest candle when several arrive at once (after an outage)."""
        return c

    def startup_hint(self) -> str:
        return ""

    def candles(self) -> Iterator[Candle | None]:
        try:
            self.last_price = self.fetch_price()
            warm = self.fetch_closed(self.warmup)
        except Exception as e:
            hint = self.startup_hint()
            raise SystemExit(
                f"Couldn't start the {self.name} feed: {e}.\n"
                "Check your internet connection and try again. "
                f"`python -m btctrader --check` tests the connection on its own.{hint}"
            ) from e
        if not warm:
            raise SystemExit(f"{self.name} returned no candles. Try again in a minute.")

        last_ts = 0
        for c in warm:
            last_ts = c.ts
            yield c
        failures = 0
        while self._running:
            # Back off after errors: 5s, 10s, 20s ... up to a minute.
            wait = min(self.poll_seconds * (2 ** failures), MAX_BACKOFF_SECONDS)
            time.sleep(wait)
            # Normally only the last few candles are new, but after an outage
            # fetch enough to cover the gap so no candle is skipped.
            missed = int((time.time() * 1000 - last_ts) // 60_000)
            limit = min(max(5, missed + 2), MAX_CATCH_UP)
            try:
                price = self.fetch_price()
                fresh = [c for c in self.fetch_closed(limit) if c.ts > last_ts]
            except Exception as e:  # network blips shouldn't kill the run
                failures += 1
                self.error = f"{e} (retrying, attempt {failures})"
                yield None
                continue
            failures = 0
            if price:
                self.last_price = price
            for n, c in enumerate(fresh):
                last_ts = c.ts
                yield self.attach_liquidations(c, latest=n == len(fresh) - 1)
            age = time.time() - (last_ts / 1000 + 60)
            self.error = (
                f"no new candle for {age / 60:.0f} minutes" if age > STALE_AFTER_SECONDS else ""
            )
            yield None

    def close(self) -> None:
        self._running = False
