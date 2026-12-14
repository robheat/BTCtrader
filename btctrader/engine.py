"""Wires a feed, the strategy and the paper broker together, and keeps a journal."""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path

from .broker import PaperBroker
from .config import Settings
from .feeds.base import Feed
from .strategy import CalmHuntStrategy
from .terminal import render, summary_lines, ts_str


class Journal:
    """Appends every trade and event to logs/<run>.jsonl."""

    def __init__(self, log_dir: str, run_name: str):
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        self.path = Path(log_dir) / f"{run_name}.jsonl"
        self._f = self.path.open("a")

    def write(self, kind: str, data: dict) -> None:
        self._f.write(json.dumps({"kind": kind, **data}, default=str) + "\n")
        self._f.flush()

    def close(self) -> None:
        self._f.close()


def run(feed: Feed, settings: Settings, *, watch: bool = False, quiet: bool = False,
        journal: bool = True, delay: float = 0.0) -> PaperBroker:
    broker = PaperBroker(settings)
    strategy = CalmHuntStrategy(settings, broker, has_liquidations=feed.has_liquidations)
    jr = Journal(settings.log_dir, f"{feed.name}-{time.strftime('%Y%m%d-%H%M%S')}") if journal else None
    if jr:
        jr.write("settings", asdict(settings))
    show_live = feed.live or watch
    seen_events = seen_trades = 0
    last_price = None
    checked_leverage = False
    try:
        for c in feed.candles():
            if c is not None:
                strategy.on_candle(c)
                last_price = c.close
            limit = getattr(feed, "max_leverage", None)
            if limit and not checked_leverage:
                checked_leverage = True
                if settings.leverage > limit:
                    broker._log(c.ts if c else 0, f"WARNING: {feed.name} allows at most {limit:g}x on BTC; "
                                f"you set {settings.leverage:g}x. Paper results won't match what's possible there.")
            price = feed.last_price or last_price
            new_events = broker.events[seen_events:]
            new_trades = broker.stats.trades[seen_trades:]
            seen_events, seen_trades = len(broker.events), len(broker.stats.trades)
            if jr:
                for e in new_events:
                    jr.write("event", {"ts": e.ts, "text": e.text})
                for t in new_trades:
                    jr.write("trade", {**asdict(t), "side": t.side.value, "mode": t.mode.value})
            if show_live:
                render(strategy, broker, feed.name, price, getattr(feed, "error", ""), feed.status())
                if delay:
                    time.sleep(delay)
            elif not quiet:
                for e in new_events:
                    print(f"{ts_str(e.ts)}  {e.text}")
    except KeyboardInterrupt:
        pass
    finally:
        feed.close()
        if jr:
            jr.close()

    print()
    print("Run summary (paper)")
    for line in summary_lines(broker, last_price):
        print("  " + line)
    if broker.position:
        p = broker.position
        print(f"  Still open: {p.side.value} @ {p.entry:,.1f}, stop {p.stop:,.1f}")
    if jr:
        print(f"  Journal: {jr.path}")
    return broker
