from btctrader.models import Candle

T0 = 1_765_000_000_000


def candle(i, close, *, high=None, low=None, open_=None, vol=100.0, long_liq=0.0, short_liq=0.0):
    o = close if open_ is None else open_
    return Candle(
        ts=T0 + i * 60_000, open=o,
        high=max(o, close) + 5 if high is None else high,
        low=min(o, close) - 5 if low is None else low,
        close=close, volume=vol, long_liq_usd=long_liq, short_liq_usd=short_liq,
    )


def flat_range(n, lo=47_800.0, hi=48_100.0, start=0, liq=100_000.0):
    """n candles zig-zagging inside [lo, hi]."""
    out = []
    mid = (lo + hi) / 2
    for i in range(n):
        c = mid + (hi - mid - 20) * (1 if i % 2 else -1) * ((i % 5) / 4)
        out.append(candle(start + i, c, high=min(c + 15, hi), low=max(c - 15, lo),
                          long_liq=liq, short_liq=liq))
    return out
