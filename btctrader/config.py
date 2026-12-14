"""Settings. Defaults live here; override any of them in config.toml (untracked).

Every setting is a plain field so it can be set from config.toml with the same
name, e.g.  leverage = 3  or  calm_tp_pct = 0.12
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

# Above this the app still runs, but prints a loud warning. The tweet ran 50-125x;
# at 125x a 0.8% move against you wipes the margin.
LEVERAGE_WARN_ABOVE = 10
LEVERAGE_HARD_CAP = 125


@dataclass
class Settings:
    # --- account (paper) ---
    starting_balance: float = 101.0
    leverage: float = 5.0
    margin_fraction: float = 0.5  # share of equity used as margin per trade
    taker_fee_pct: float = 0.05  # per side, in percent
    slippage_pct: float = 0.01  # per fill, in percent
    maintenance_margin_pct: float = 0.5  # used to estimate the liquidation price

    # --- range / key levels ---
    range_lookback: int = 60  # candles used to define "the current range"
    round_level_step: float = 500.0  # round-number levels, e.g. 47,500 / 48,000
    break_buffer_pct: float = 0.03  # how far past a level counts as a break

    # --- calm mode: small scalps inside the range ---
    calm_entry_zone: float = 0.25  # buy in bottom 25% of range, sell in top 25%
    calm_tp_pct: float = 0.15
    calm_stop_buffer_pct: float = 0.08  # stop sits this far outside the range edge
    min_range_pct: float = 0.15  # range narrower than this: don't scalp
    max_range_pct: float = 1.5  # range wider than this isn't "calm"
    calm_pause_after_stop: int = 10  # candles to sit out after a stop-out

    # --- the trigger: level break + liquidations ---
    liq_window: int = 3  # candles of liquidations summed for the trigger
    liq_min_usd: float = 2_000_000.0  # absolute floor for a "spike"
    liq_spike_mult: float = 4.0  # or this many times the recent average
    # When the feed has no liquidation data (CSV without it, Hyperliquid),
    # a volume spike stands in for it.
    volume_spike_mult: float = 3.0

    # --- hunt mode: trade with the move, flip when it runs out ---
    hunt_stop_pct: float = 0.35
    hunt_trail_pct: float = 0.30
    exhaust_bars: int = 4  # candles without a new extreme
    flip_retrace_pct: float = 0.20  # pullback from the extreme that confirms it
    flip_stop_buffer_pct: float = 0.05  # flip trade's stop sits just past the extreme
    calm_cooldown_bars: int = 30  # quiet candles before going back to calm

    # --- running ---
    log_dir: str = "logs"

    def validate(self) -> list[str]:
        """Return warnings; raise on settings that make no sense."""
        if not 1 <= self.leverage <= LEVERAGE_HARD_CAP:
            raise ValueError(f"leverage must be between 1 and {LEVERAGE_HARD_CAP}")
        if not 0 < self.margin_fraction <= 1:
            raise ValueError("margin_fraction must be in (0, 1]")
        if self.range_lookback < 10:
            raise ValueError("range_lookback must be at least 10 candles")
        warnings = []
        if self.leverage > LEVERAGE_WARN_ABOVE:
            move = 100 / self.leverage
            warnings.append(
                f"Leverage {self.leverage:g}x: a {move:.2f}% move against a position "
                "wipes its margin. Keep it low until the bot has a track record."
            )
        for name in ("calm_stop_buffer_pct", "hunt_stop_pct"):
            stop = getattr(self, name)
            if stop >= (100 / self.leverage) - self.maintenance_margin_pct:
                warnings.append(
                    f"{name}={stop}% is at or past the liquidation distance at "
                    f"{self.leverage:g}x, so positions would be liquidated before the stop."
                )
        return warnings


def load_settings(path: str | Path | None = None, **overrides) -> Settings:
    s = Settings()
    if path:
        p = Path(path)
        if p.exists():
            data = tomllib.loads(p.read_text())
            known = {f.name for f in fields(Settings)}
            unknown = set(data) - known
            if unknown:
                raise ValueError(f"Unknown settings in {p}: {', '.join(sorted(unknown))}")
            for k, v in data.items():
                setattr(s, k, type(getattr(s, k))(v))
    for k, v in overrides.items():
        if v is not None:
            setattr(s, k, type(getattr(s, k))(v))
    return s
