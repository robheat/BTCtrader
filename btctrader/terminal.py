"""Plain-text terminal view. No dependencies."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from .broker import PaperBroker
from .models import Mode
from .strategy import CalmHuntStrategy

RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
GREEN, RED, YELLOW, CYAN = "\033[32m", "\033[31m", "\033[33m", "\033[36m"


def ts_str(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%a %H:%M UTC")


def color(v: float, text: str) -> str:
    return f"{GREEN if v > 0 else RED if v < 0 else ''}{text}{RESET}"


def summary_lines(broker: PaperBroker, price: float | None) -> list[str]:
    st = broker.stats
    start = broker.s.starting_balance
    eq = broker.equity(price)
    lines = [
        f"Equity   {color(eq - start, f'${eq:,.2f}')}  (started ${start:,.2f}, "
        f"{color(eq - start, f'{(eq / start - 1):+.1%}')})",
        f"Trades   {len(st.trades)}  ({st.wins} won, {st.losses} lost, {st.win_rate:.0%} win rate)",
    ]
    if st.trades:
        fees = sum(t.fees for t in st.trades)
        best = max(st.trades, key=lambda t: t.pnl)
        worst = min(st.trades, key=lambda t: t.pnl)
        lines.append(f"Fees     ${fees:,.2f}   best {best.pnl:+,.2f}   worst {worst.pnl:+,.2f}")
        liqs = sum(1 for t in st.trades if t.reason_out == "LIQUIDATED")
        if liqs:
            lines.append(f"{RED}{BOLD}Liquidated {liqs} time(s){RESET}")
    return lines


def render(strategy: CalmHuntStrategy, broker: PaperBroker, feed_name: str, price: float | None,
           error: str = "", status: str = "") -> None:
    out = ["\033[2J\033[H"]  # clear screen, cursor home
    mode = strategy.mode
    mcol = YELLOW if mode is Mode.HUNT else CYAN
    out.append(f"{BOLD}BTCtrader{RESET}  {DIM}PAPER TRADING · {feed_name} · BTC only{RESET}")
    out.append("")
    px = f"${price:,.1f}" if price else "…"
    out.append(f"BTC {BOLD}{px}{RESET}    mode {mcol}{BOLD}{mode.value}{RESET}")
    if status:
        out.append(f"{DIM}{status}{RESET}")
    if not strategy.has_liq:
        out.append(f"{DIM}trigger: level break + volume spike (no liquidation data on this feed){RESET}")
    if strategy.warming_up:
        out.append(f"{DIM}warming up: {len(strategy.history)}/{strategy.s.range_lookback} candles{RESET}")
    elif strategy.range:
        r = strategy.range
        out.append(f"range {r.low:,.1f} – {r.high:,.1f}  ({r.width_pct:.2f}% wide)")
    if mode is Mode.HUNT and strategy.hunt_dir:
        out.append(f"hunting {strategy.hunt_dir.value}, extreme {strategy.extreme:,.1f}, "
                   f"{strategy.bars_since_extreme} candles since")
    out.append("")
    pos = broker.position
    if pos:
        upnl = pos.unrealized(price) if price else 0.0
        out.append(
            f"{BOLD}{pos.side.value}{RESET} {pos.qty:.5f} BTC @ {pos.entry:,.1f}  {pos.leverage:g}x  "
            f"stop {pos.stop:,.1f}  liq {pos.liq_price:,.1f}"
            + (f"  target {pos.take_profit:,.1f}" if pos.take_profit else "")
        )
        out.append(f"open P&L {color(upnl, f'{upnl:+,.2f}')}  ({upnl / pos.margin:+.1%} on margin)")
    else:
        out.append(f"{DIM}flat{RESET}")
    out.append("")
    out.extend(summary_lines(broker, price))
    out.append("")
    out.append(f"{BOLD}Recent{RESET}")
    for e in broker.events[-10:]:
        out.append(f"  {DIM}{ts_str(e.ts)}{RESET}  {e.text}")
    if error:
        out.append(f"\n{RED}feed error: {error}{RESET}")
    out.append(f"\n{DIM}Ctrl+C to stop{RESET}")
    sys.stdout.write("\n".join(out) + "\n")
    sys.stdout.flush()
