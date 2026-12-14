from __future__ import annotations

from collections.abc import Iterator

from ..models import Candle


class Feed:
    """A source of closed 1-minute BTC candles.

    candles() yields a Candle each time one closes. Live feeds also yield None
    between candles as a heartbeat, after updating last_price, so the terminal
    can show the live price.
    """

    name = "base"
    live = False
    has_liquidations = True

    def __init__(self) -> None:
        self.last_price: float | None = None

    def candles(self) -> Iterator[Candle | None]:
        raise NotImplementedError

    def status(self) -> str:
        return ""

    def close(self) -> None:
        pass
