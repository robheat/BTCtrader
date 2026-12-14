"""Market data feeds. All of them are read-only: none needs API keys."""

from .base import Feed
from .csvfeed import CsvFeed
from .sim import SimFeed


def make_feed(name: str, **kw) -> Feed:
    if name == "sim":
        return SimFeed(seed=kw.get("seed", 7), liquidations=kw.get("sim_liquidations", False))
    if name == "csv":
        return CsvFeed(kw["path"])
    if name == "binance":
        from .binance import BinanceFeed

        return BinanceFeed(poll_seconds=kw.get("poll_seconds", 5))
    if name == "hyperliquid":
        from .hyperliquid import HyperliquidFeed

        return HyperliquidFeed(poll_seconds=kw.get("poll_seconds", 5))
    raise ValueError(f"unknown feed: {name}")


__all__ = ["Feed", "make_feed"]
