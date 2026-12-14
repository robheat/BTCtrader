"""Hyperliquid BTC perp, public market data only (no wallet, no orders).

Candles: POST /info {"type": "candleSnapshot"}
Price:   POST /info {"type": "allMids"}

Hyperliquid has no public liquidation feed, so with this feed the strategy
uses a volume spike in place of a liquidation spike for its trigger.
"""

from __future__ import annotations

import time

import requests

from ..models import Candle
from .live import PollingFeed

INFO = "https://api.hyperliquid.xyz/info"


class HyperliquidFeed(PollingFeed):
    name = "hyperliquid"
    has_liquidations = False

    def __init__(self, poll_seconds: float = 5):
        super().__init__(poll_seconds)
        self.session = requests.Session()

    def _post(self, body: dict):
        r = self.session.post(INFO, json=body, timeout=10)
        r.raise_for_status()
        return r.json()

    def fetch_closed(self, limit: int) -> list[Candle]:
        now = int(time.time() * 1000)
        rows = self._post(
            {
                "type": "candleSnapshot",
                "req": {
                    "coin": "BTC",
                    "interval": "1m",
                    "startTime": now - (limit + 2) * 60_000,
                    "endTime": now,
                },
            }
        )
        out = [
            Candle(
                ts=int(k["t"]), open=float(k["o"]), high=float(k["h"]), low=float(k["l"]),
                close=float(k["c"]), volume=float(k["v"]),
            )
            for k in rows
            if int(k["T"]) < now  # closed candles only
        ]
        return out[-limit:]

    def fetch_price(self) -> float | None:
        mids = self._post({"type": "allMids"})
        return float(mids["BTC"]) if "BTC" in mids else None
