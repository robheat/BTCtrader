"""Binance USD-M futures, public market data only (no API key, no orders).

Candles: REST  /fapi/v1/klines
Price:   REST  /fapi/v1/ticker/price
Liquidations: public websocket stream btcusdt@forceOrder

Binance blocks some regions, including the US, from these endpoints. Use the
hyperliquid feed instead if requests fail with HTTP 451 or 403.

Binance's liquidation stream sends at most one liquidation per symbol per
second, so the totals undercount big cascades. That's fine for spotting a
spike, which is all the trigger needs.
"""

from __future__ import annotations

import json
import threading
from collections import defaultdict

import requests

from ..models import Candle
from .live import PollingFeed

REST = "https://fapi.binance.com"
WS = "wss://fstream.binance.com/ws/btcusdt@forceOrder"
SYMBOL = "BTCUSDT"


class BinanceFeed(PollingFeed):
    name = "binance"
    has_liquidations = True

    def __init__(self, poll_seconds: float = 5):
        super().__init__(poll_seconds)
        self.session = requests.Session()
        self._liq = defaultdict(lambda: [0.0, 0.0])  # minute ts -> [long_usd, short_usd]
        self._lock = threading.Lock()
        self._ws = None
        self._start_ws()

    def _start_ws(self) -> None:
        try:
            import websocket  # websocket-client
        except ImportError as e:
            raise SystemExit(
                "The binance feed needs websocket-client for liquidations: "
                "pip install websocket-client"
            ) from e

        def on_message(_ws, msg: str) -> None:
            o = json.loads(msg).get("o", {})
            try:
                usd = float(o["ap"]) * float(o["z"])
                minute = int(o["T"]) // 60_000 * 60_000
            except (KeyError, ValueError):
                return
            with self._lock:
                # A SELL liquidation order closes a long; a BUY closes a short.
                self._liq[minute][0 if o.get("S") == "SELL" else 1] += usd

        self._ws = websocket.WebSocketApp(WS, on_message=on_message)
        t = threading.Thread(
            target=self._ws.run_forever, kwargs={"ping_interval": 60, "reconnect": 5}, daemon=True
        )
        t.start()

    def startup_hint(self) -> str:
        return "\nBinance blocks some regions, including the US. Try --feed hyperliquid."

    def fetch_closed(self, limit: int) -> list[Candle]:
        r = self.session.get(
            f"{REST}/fapi/v1/klines",
            params={"symbol": SYMBOL, "interval": "1m", "limit": limit + 1},
            timeout=10,
        )
        r.raise_for_status()
        rows = r.json()[:-1]  # last row is the candle still forming
        return [
            Candle(
                ts=int(k[0]), open=float(k[1]), high=float(k[2]), low=float(k[3]),
                close=float(k[4]), volume=float(k[5]),
            )
            for k in rows
        ]

    def fetch_price(self) -> float | None:
        r = self.session.get(f"{REST}/fapi/v1/ticker/price", params={"symbol": SYMBOL}, timeout=10)
        r.raise_for_status()
        return float(r.json()["price"])

    def attach_liquidations(self, c: Candle, latest: bool = True) -> Candle:
        with self._lock:
            long_usd, short_usd = self._liq.pop(c.ts, (0.0, 0.0))
            for old in [k for k in self._liq if k < c.ts]:
                del self._liq[old]
        return Candle(
            c.ts, c.open, c.high, c.low, c.close, c.volume,
            long_liq_usd=long_usd, short_liq_usd=short_usd,
        )

    def close(self) -> None:
        super().close()
        if self._ws is not None:
            self._ws.close()
