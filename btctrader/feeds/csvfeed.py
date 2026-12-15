"""Replay candles from a CSV file (for backtests).

Required columns: timestamp, open, high, low, close
Optional columns: volume, long_liq_usd, short_liq_usd

timestamp may be epoch milliseconds, epoch seconds, or ISO 8601.
If the file has no liquidation columns, the strategy uses a volume spike as
the trigger instead.
"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from ..models import Candle
from .base import Feed


def _parse_ts(v: str) -> int:
    v = v.strip()
    try:
        n = float(v)
        return int(n if n > 1e11 else n * 1000)
    except ValueError:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)


class CsvFeed(Feed):
    name = "csv"

    def __init__(self, path: str | Path):
        super().__init__()
        self.path = Path(path)
        with self.path.open(newline="") as f:
            header = next(csv.reader(f))
        cols = {h.strip().lower() for h in header}
        missing = {"timestamp", "open", "high", "low", "close"} - cols
        if missing:
            raise ValueError(f"{self.path} is missing columns: {', '.join(sorted(missing))}")
        self.has_liquidations = {"long_liq_usd", "short_liq_usd"} <= cols

    def candles(self) -> Iterator[Candle]:
        last_ts = None
        with self.path.open(newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                line = reader.line_num
                row = {(k or "").strip().lower(): v for k, v in row.items()}
                try:
                    c = self._row(row)
                except (KeyError, TypeError, ValueError) as e:
                    raise ValueError(f"{self.path}, line {line}: can't read this row ({e})") from e
                if c.high < c.low:
                    raise ValueError(f"{self.path}, line {line}: high is below low")
                if last_ts is not None and c.ts <= last_ts:
                    raise ValueError(
                        f"{self.path}, line {line}: timestamps must go forward, oldest candle first"
                    )
                last_ts = c.ts
                self.last_price = c.close
                yield c

    @staticmethod
    def _row(row: dict) -> Candle:
        return Candle(
            ts=_parse_ts(row["timestamp"]),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row.get("volume") or 0),
            long_liq_usd=float(row.get("long_liq_usd") or 0),
            short_liq_usd=float(row.get("short_liq_usd") or 0),
        )
