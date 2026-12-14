# BTCtrader

A bitcoin-only trading terminal that runs a two-mode strategy: **calm** (small
scalps inside the range) and **hunt** (trade the breakout once liquidations
start, flip when the move runs out). It's built from the five-step strategy in
[this post](https://x.com/0xboan/status/2132177631508402240).

**Paper trading only.** There's no code in this repo that places a real order,
and none of the feeds needs an API key. Going live would be a separate,
deliberate piece of work.

## The strategy

1. **One coin only.** BTC perpetual, one chart.
2. **A boring default mode.** CALM: when price sits in a range, buy near the
   bottom of it and sell near the top, for small targets. The point is to
   already be in the market when the move starts.
3. **One clear trigger.** Switch to HUNT only when a candle closes through a key
   level (the range edge or a round number like 48,000) **and** liquidations
   spike in the same direction: longs getting liquidated on a breakdown, shorts
   on a breakout. Either one alone isn't enough.
4. **No loyalty to a direction.** In HUNT, trade with the move with a trailing
   stop. When the move runs out (no new extreme for a few candles plus a real
   pullback), flip.
5. **Take the other side at the top.** That flip trade goes against the fresh
   peak or bottom, with its stop just past that extreme.

Every entry has a stop. HUNT goes back to CALM once liquidations go quiet and
price settles into a range again.

## Run it

Needs Python 3.11+.

```bash
pip install -r requirements.txt

# A made-up day shaped like the post. No internet needed.
python -m btctrader

# Same, but watch it in the terminal view, one candle every 0.05 s
python -m btctrader --watch --delay 0.05

# Live BTC prices, paper trades (works from the US)
python -m btctrader --feed hyperliquid

# Live prices plus the real liquidation stream (Binance blocks US IPs)
python -m btctrader --feed binance

# Backtest your own 1-minute candles
python -m btctrader --feed csv --csv my_candles.csv
```

Useful flags: `--balance 101`, `--leverage 5`, `--quiet` (summary only),
`--no-journal`. Every trade and event is written to `logs/<feed>-<time>.jsonl`.

## Feeds

| Feed | Prices | Liquidations | Notes |
| --- | --- | --- | --- |
| `sim` | synthetic | synthetic | A made-up day for trying it out. Its results mean nothing about real performance: the day was shaped to look like the post. |
| `hyperliquid` | live, public | none | Uses a volume spike in place of the liquidation spike. |
| `binance` | live, public | live, public | The trigger as described. Binance's stream undercounts big cascades, which is fine for spotting a spike. Blocked in the US. |
| `csv` | your file | if your file has them | Columns: `timestamp, open, high, low, close`, optional `volume, long_liq_usd, short_liq_usd`. |

## Settings

Copy `config.example.toml` to `config.toml` (git ignores it) and change what
you like. Every setting is explained in that file.

**Leverage defaults to 5x.** The post ran 50x to 125x. At 125x a 0.8% move
against you is the whole margin, and the default hunt stop (0.35%) sits past the
liquidation price, so you'd be liquidated before the stop fires. The app warns
when leverage is above 10x or when a stop is past the liquidation distance.

## Secrets

This repo is public. Nothing here needs a key today. If keys are ever added,
they go in `.env` or `config.toml`, which git ignores, and never in the code.

## Tests

```bash
python -m pytest
```

## Layout

```
btctrader/
  strategy.py   calm/hunt state machine, one decision per closed 1m candle
  broker.py     paper broker: fills, fees, slippage, stops, targets, liquidation
  config.py     settings and their defaults
  engine.py     feed -> strategy -> broker loop, journal
  terminal.py   terminal view
  feeds/        sim, csv, hyperliquid, binance (all read-only)
tests/
```
