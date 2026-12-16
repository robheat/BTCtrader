"""Hyperliquid BTC perp, public market data only. No wallet, no keys, no orders.

Everything comes from Hyperliquid's public info endpoint (POST /info):
  candleSnapshot     1-minute BTC candles
  metaAndAssetCtxs   mark price, open interest, and BTC's max leverage

Hyperliquid has no public liquidation feed, so the strategy uses a volume
spike in place of a liquidation spike (see volume_spike_mult and oi_drop_pct
in config.example.toml). Open interest is tracked per candle so you can see
when positions are being closed out.

Rate limits: Hyperliquid allows 1200 request weight per minute per IP. One
poll here is two requests (about 40-45 weight), so polling every 5 seconds
uses well under half of that.
"""

from __future__ import annotations

import time

import requests

from ..models import Candle
from .live import FeedUnavailable, PollingFeed

INFO = "https://api.hyperliquid.xyz/info"
COIN = "BTC"


class HyperliquidFeed(PollingFeed):
    name = "hyperliquid"
    has_liquidations = False

    def __init__(self, poll_seconds: float = 5, url: str = INFO):
        super().__init__(poll_seconds)
        self.url = url
        self.session = requests.Session()
        self.open_interest: float | None = None  # BTC
        self.max_leverage: float | None = None
        self._oi_at_last_candle: float | None = None
        self._oi_candle_ts: int | None = None  # candle that reading was taken for

    def _post(self, body: dict):
        try:
            r = self.session.post(self.url, json=body, timeout=10)
        except requests.RequestException as e:
            raise FeedUnavailable(f"can't reach Hyperliquid ({type(e).__name__})") from e
        if r.status_code == 429:
            raise FeedUnavailable("Hyperliquid is rate-limiting this IP", retry=True)
        if r.status_code >= 400:
            raise FeedUnavailable(f"Hyperliquid answered HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise FeedUnavailable("Hyperliquid sent a reply that isn't JSON") from e

    def fetch_closed(self, limit: int) -> list[Candle]:
        now = int(time.time() * 1000)
        rows = self._post(
            {
                "type": "candleSnapshot",
                "req": {
                    "coin": COIN,
                    "interval": "1m",
                    "startTime": now - (limit + 2) * 60_000,
                    "endTime": now,
                },
            }
        )
        if not isinstance(rows, list):
            raise FeedUnavailable(f"unexpected candle reply from Hyperliquid: {str(rows)[:120]}")
        try:
            out = [
                Candle(
                    ts=int(k["t"]), open=float(k["o"]), high=float(k["h"]), low=float(k["l"]),
                    close=float(k["c"]), volume=float(k["v"]),
                )
                for k in rows
                if int(k["T"]) < now  # closed candles only
            ]
        except (KeyError, TypeError, ValueError) as e:
            raise FeedUnavailable(f"unexpected candle data from Hyperliquid ({e!r})") from e
        out.sort(key=lambda c: c.ts)
        return out[-limit:]

    def fetch_price(self) -> float | None:
        """Mark price; also refreshes open interest and BTC's max leverage."""
        data = self._post({"type": "metaAndAssetCtxs"})
        try:
            universe, ctxs = data[0]["universe"], data[1]
            i = next(n for n, a in enumerate(universe) if a.get("name") == COIN)
            ctx = ctxs[i]
            self.max_leverage = float(universe[i].get("maxLeverage") or 0) or None
            self.open_interest = float(ctx["openInterest"])
            return float(ctx.get("markPx") or ctx.get("midPx"))
        except (KeyError, IndexError, TypeError, ValueError, StopIteration) as e:
            raise FeedUnavailable("couldn't find BTC in Hyperliquid's market data") from e

    def attach_liquidations(self, c: Candle, latest: bool = True) -> Candle:
        """Hyperliquid has no liquidation data; attach the open-interest change.

        Open interest is read once per poll, so the change only belongs to a
        candle when it is the newest one and the reading before it was taken
        for the candle just before. Otherwise (startup, catching up after an
        outage) the change is unknown and left as None.
        """
        if not latest:
            return c
        change = None
        prev_ok = self._oi_candle_ts is not None and c.ts - self._oi_candle_ts == 60_000
        if self.open_interest and self._oi_at_last_candle and prev_ok:
            change = (self.open_interest - self._oi_at_last_candle) / self._oi_at_last_candle * 100
        self._oi_at_last_candle = self.open_interest
        self._oi_candle_ts = c.ts
        return Candle(c.ts, c.open, c.high, c.low, c.close, c.volume, oi_change_pct=change)

    def status(self) -> str:
        bits = []
        if self.open_interest:
            bits.append(f"open interest {self.open_interest:,.0f} BTC")
        if self.max_leverage:
            bits.append(f"max {self.max_leverage:g}x")
        return ", ".join(bits)
