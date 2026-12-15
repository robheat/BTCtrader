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

# Exchange numbers the paper account copies. Hyperliquid is the default.
# Hyperliquid (docs, Dec 2026): base-tier taker fee 0.045%; BTC max leverage 40x
# up to 150M notional; maintenance margin is half the initial margin at max
# leverage, so 1.25% for BTC.
# Binance USD-M BTCUSDT: base taker fee 0.05%, max 125x, first-tier
# maintenance margin 0.4%.
EXCHANGE_PROFILES = {
    "hyperliquid": {"taker_fee_pct": 0.045, "maintenance_margin_pct": 1.25, "max_leverage": 40.0},
    "binance": {"taker_fee_pct": 0.05, "maintenance_margin_pct": 0.4, "max_leverage": 125.0},
}


def liq_price(long: bool, entry: float, leverage: float, maintenance_margin_pct: float) -> float:
    """Isolated-margin liquidation price.

    Liquidation happens when the position's equity (margin plus unrealized
    P&L) falls to the maintenance margin on its current value. Solving
    entry/lev + (p - entry) = mm * p for a long gives the formula below; it is
    the same as Hyperliquid's documented formula for isolated positions.
    """
    mm = maintenance_margin_pct / 100
    if long:
        return entry * (1 - 1 / leverage) / (1 - mm)
    return entry * (1 + 1 / leverage) / (1 + mm)


def liq_distance_pct(leverage: float, maintenance_margin_pct: float) -> float:
    """How far price can move against a fresh position before liquidation, in
    percent (the nearer of the long and short cases)."""
    long = 1 - liq_price(True, 1.0, leverage, maintenance_margin_pct)
    short = liq_price(False, 1.0, leverage, maintenance_margin_pct) - 1
    return min(long, short) * 100


@dataclass
class Settings:
    # --- account (paper) ---
    starting_balance: float = 101.0
    leverage: float = 5.0
    margin_fraction: float = 0.5  # share of equity used as margin per trade
    # Fee, maintenance margin and max leverage default to Hyperliquid's for BTC.
    # Using --feed binance switches them to Binance's unless you set them in
    # config.toml, which is why they're commented out in config.example.toml.
    taker_fee_pct: float = 0.045  # per side, in percent
    slippage_pct: float = 0.01  # per fill, in percent
    maintenance_margin_pct: float = 1.25  # used to work out the liquidation price
    max_leverage: float = 40.0  # the exchange's limit for BTC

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
    # Hyperliquid has no public liquidation feed (nor do CSVs without the
    # columns), so a volume spike stands in: a candle's volume at least this many
    # times the typical (median) candle volume over range_lookback.
    volume_spike_mult: float = 3.0
    # Optional extra check on Hyperliquid: liquidations close positions, so open
    # interest falls. If set above 0, a volume spike only counts when open
    # interest also fell by at least this much (percent) during the candle.
    # 0 = off. Leave off until you've watched a few real breakouts.
    oi_drop_pct: float = 0.0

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
        if not 1 <= self.leverage <= self.max_leverage:
            raise ValueError(
                f"leverage must be between 1 and {self.max_leverage:g} "
                f"(the exchange's limit for BTC)"
            )
        if not 0 < self.margin_fraction <= 1:
            raise ValueError("margin_fraction must be in (0, 1]")
        if self.range_lookback < 10:
            raise ValueError("range_lookback must be at least 10 candles")
        if self.starting_balance <= 0:
            raise ValueError("starting_balance must be above 0")
        if self.taker_fee_pct < 0 or self.slippage_pct < 0:
            raise ValueError("taker_fee_pct and slippage_pct can't be negative")
        if not 0 <= self.maintenance_margin_pct < 100 / self.leverage:
            raise ValueError(
                f"maintenance_margin_pct must be below {100 / self.leverage:.2f} at "
                f"{self.leverage:g}x, or positions are liquidated as soon as they open"
            )
        if self.round_level_step <= 0:
            raise ValueError("round_level_step must be above 0")
        if not 0 < self.calm_entry_zone <= 0.5:
            raise ValueError("calm_entry_zone must be in (0, 0.5]")
        if self.min_range_pct >= self.max_range_pct:
            raise ValueError("min_range_pct must be below max_range_pct")
        for name in ("liq_window", "exhaust_bars", "calm_cooldown_bars"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be at least 1")
        warnings = []
        if self.leverage > LEVERAGE_WARN_ABOVE:
            move = 100 / self.leverage
            warnings.append(
                f"Leverage {self.leverage:g}x: a {move:.2f}% move against a position "
                "wipes its margin. Keep it low until the bot has a track record."
            )
        liq_dist = liq_distance_pct(self.leverage, self.maintenance_margin_pct)
        # A calm stop sits below the range low, and entries can be up to
        # calm_entry_zone of the widest allowed range above it.
        worst_calm = self.calm_entry_zone * self.max_range_pct + self.calm_stop_buffer_pct
        for name, stop in (("calm stop (worst case)", worst_calm), ("hunt_stop_pct", self.hunt_stop_pct)):
            if stop >= liq_dist:
                warnings.append(
                    f"{name} {stop:.2f}% is at or past the liquidation distance "
                    f"({liq_dist:.2f}%) at {self.leverage:g}x. Such stops get pulled in "
                    "just before liquidation, so they will be tighter than set."
                )
        return warnings


def load_settings(path: str | Path | None = None, exchange: str | None = None,
                  **overrides) -> Settings:
    """Defaults, then the exchange profile, then config.toml, then CLI flags."""
    s = Settings()
    for k, v in EXCHANGE_PROFILES.get(exchange or "", {}).items():
        setattr(s, k, v)
    if path:
        p = Path(path)
        if p.exists():
            data = tomllib.loads(p.read_text())
            known = {f.name for f in fields(Settings)}
            unknown = set(data) - known
            if unknown:
                raise ValueError(f"Unknown settings in {p}: {', '.join(sorted(unknown))}")
            for k, v in data.items():
                setattr(s, k, _coerce(k, getattr(s, k), v))
    for k, v in overrides.items():
        if v is not None:
            setattr(s, k, _coerce(k, getattr(s, k), v))
    return s


def _coerce(name: str, default, value):
    """Convert a config value to the setting's type, refusing silent changes
    like 2.5 -> 2 for a whole-number setting or true -> 1.0."""
    kind = type(default)
    if isinstance(value, bool) or (kind is int and isinstance(value, float) and not value.is_integer()):
        raise ValueError(f"{name} must be a {'whole number' if kind is int else kind.__name__}, got {value!r}")
    try:
        return kind(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{name} must be a {kind.__name__}, got {value!r}") from e
