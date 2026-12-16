"""Command line entry point.

    python -m btctrader                     # live Hyperliquid prices, paper trades
    python -m btctrader --check             # test the Hyperliquid connection and exit
    python -m btctrader --feed sim          # synthetic demo day, no internet needed
    python -m btctrader --feed binance      # live prices + liquidation stream (not from the US)
    python -m btctrader --feed csv --csv data.csv   # backtest your own candles
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from .config import load_settings
from .engine import run
from .feeds import make_feed


def check(feed) -> int:
    """Fetch a few things from a live feed, print them, and exit."""
    print(f"Checking {feed.name} (public market data, no keys)...")
    try:
        price = feed.fetch_price()
        candles = feed.fetch_closed(3)
    except Exception as e:
        print(f"Failed: {e}", file=sys.stderr)
        hint = getattr(feed, "startup_hint", lambda: "")()
        if hint:
            print(hint.strip(), file=sys.stderr)
        return 1
    finally:
        feed.close()
    print(f"  BTC price      ${price:,.1f}")
    if feed.status():
        print(f"  {feed.status()}")
    for c in candles:
        t = datetime.fromtimestamp(c.ts / 1000, tz=timezone.utc).strftime("%H:%M UTC")
        print(f"  candle {t}   open {c.open:,.1f}  high {c.high:,.1f}  low {c.low:,.1f}  "
              f"close {c.close:,.1f}  volume {c.volume:,.2f} BTC")
    print("OK. Run `python -m btctrader` to start paper trading.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="btctrader", description="Bitcoin-only calm/hunt bot. Paper trading only.")
    ap.add_argument("--feed", choices=["hyperliquid", "sim", "csv", "binance"], default="hyperliquid",
                    help="price source (default: hyperliquid)")
    ap.add_argument("--check", action="store_true", help="test the live feed connection and exit")
    ap.add_argument("--csv", help="CSV file for --feed csv")
    ap.add_argument("--config", default="config.toml", help="settings file (default: config.toml if present)")
    ap.add_argument("--balance", type=float, help="starting paper balance in USD")
    ap.add_argument("--leverage", type=float, help="leverage (default 5)")
    ap.add_argument("--poll", type=float, default=5.0, help="seconds between live polls (default 5)")
    ap.add_argument("--seed", type=int, default=7, help="seed for the synthetic demo day")
    ap.add_argument("--sim-liquidations", action="store_true",
                    help="give the demo day liquidation data (by default it has none, like Hyperliquid)")
    ap.add_argument("--watch", action="store_true", help="show the terminal view during sim/csv replays")
    ap.add_argument("--delay", type=float, default=0.0, help="seconds per candle with --watch")
    ap.add_argument("--quiet", action="store_true", help="only print the summary")
    ap.add_argument("--no-journal", action="store_true", help="don't write logs/*.jsonl")
    args = ap.parse_args(argv)

    if args.feed == "csv" and not args.csv:
        ap.error("--feed csv needs --csv FILE")
    if args.check and args.feed not in ("hyperliquid", "binance"):
        ap.error("--check is for live feeds (hyperliquid or binance)")
    if args.poll < 1:
        ap.error("--poll must be at least 1 second")

    # Binance runs use Binance's fees and limits; everything else uses Hyperliquid's.
    exchange = "binance" if args.feed == "binance" else "hyperliquid"
    try:
        settings = load_settings(args.config, exchange=exchange,
                                 starting_balance=args.balance, leverage=args.leverage)
        warnings = settings.validate()
    except ValueError as e:
        print(f"Bad setting: {e}", file=sys.stderr)
        return 2
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)

    try:
        feed = make_feed(args.feed, path=args.csv, seed=args.seed, poll_seconds=args.poll,
                         sim_liquidations=args.sim_liquidations)
    except (OSError, ValueError) as e:
        print(f"Can't open the {args.feed} feed: {e}", file=sys.stderr)
        return 2
    if args.check:
        return check(feed)
    if args.feed == "sim":
        print("Synthetic demo day (made-up prices shaped like the post). Not real performance.\n")
    try:
        run(feed, settings, watch=args.watch, quiet=args.quiet, journal=not args.no_journal,
            delay=args.delay)
    except ValueError as e:
        if args.feed != "csv":
            raise
        print(f"Bad CSV: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
