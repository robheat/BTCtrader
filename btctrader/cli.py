"""Command line entry point.

    python -m btctrader                     # synthetic demo day, no internet needed
    python -m btctrader --feed hyperliquid  # live BTC prices, paper trades
    python -m btctrader --feed binance      # live prices + liquidation stream
    python -m btctrader --feed csv --csv data.csv   # backtest your own candles
"""

from __future__ import annotations

import argparse
import sys

from .config import load_settings
from .engine import run
from .feeds import make_feed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="btctrader", description="Bitcoin-only calm/hunt bot. Paper trading only.")
    ap.add_argument("--feed", choices=["sim", "csv", "binance", "hyperliquid"], default="sim")
    ap.add_argument("--csv", help="CSV file for --feed csv")
    ap.add_argument("--config", default="config.toml", help="settings file (default: config.toml if present)")
    ap.add_argument("--balance", type=float, help="starting paper balance in USD")
    ap.add_argument("--leverage", type=float, help="leverage (default 5)")
    ap.add_argument("--seed", type=int, default=7, help="seed for the synthetic demo day")
    ap.add_argument("--watch", action="store_true", help="show the terminal view during sim/csv replays")
    ap.add_argument("--delay", type=float, default=0.0, help="seconds per candle with --watch")
    ap.add_argument("--quiet", action="store_true", help="only print the summary")
    ap.add_argument("--no-journal", action="store_true", help="don't write logs/*.jsonl")
    args = ap.parse_args(argv)

    settings = load_settings(args.config, starting_balance=args.balance, leverage=args.leverage)
    try:
        warnings = settings.validate()
    except ValueError as e:
        print(f"Bad setting: {e}", file=sys.stderr)
        return 2
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)

    if args.feed == "csv" and not args.csv:
        ap.error("--feed csv needs --csv FILE")
    feed = make_feed(args.feed, path=args.csv, seed=args.seed)
    if args.feed == "sim":
        print("Synthetic demo day (made-up prices shaped like the post). Not real performance.\n")
    run(feed, settings, watch=args.watch, quiet=args.quiet, journal=not args.no_journal, delay=args.delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
