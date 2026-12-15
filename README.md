# BTCtrader

A bitcoin-only trading terminal that runs a two-mode strategy: **calm** (small
scalps inside the range) and **hunt** (trade the breakout once liquidations
start, flip when the move runs out). It's built from the five-step strategy in
[this post](https://x.com/0xboan/status/2132177631508402240).

**Paper trading only.** It reads live prices from Hyperliquid but never places
an order, and nothing here needs an API key or wallet. Going live would be a
separate, deliberate piece of work.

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

## How the paper account fills

- Entries and stop exits pay the taker fee and slippage; targets fill at the
  target price.
- If a candle opens past a stop (a gap, or candles caught up after the feed
  was down), the stop fills at that candle's open, not at the stop price.
- When a stop and a target both fall inside one candle, the stop is assumed
  to have come first.
- Liquidation uses Hyperliquid's isolated-margin formula and takes the whole
  margin on that trade. A stop set past the liquidation price would never
  fire, so it's pulled in just before liquidation and the change is logged.
- With `margin_fraction = 1` the margin is sized so the entry fee still fits
  in the balance.

## Run it

Needs Python 3.11+.

```bash
pip install -r requirements.txt

# Check the connection to Hyperliquid (prints the BTC price and recent candles)
python -m btctrader --check

# Live Hyperliquid BTC prices, paper trades. This is the default.
python -m btctrader

# A made-up day shaped like the post, no internet needed, in the terminal view
python -m btctrader --feed sim --watch --delay 0.05

# Backtest your own 1-minute candles
python -m btctrader --feed csv --csv my_candles.csv
```

Useful flags: `--balance 101`, `--leverage 5`, `--poll 5` (seconds between
live updates), `--quiet` (summary only), `--no-journal`. Every trade and event
is written to `logs/<feed>-<time>.jsonl`.

## Hyperliquid

Hyperliquid is the default feed and the default exchange numbers:

- **Data:** BTC perp candles, mark price and open interest from Hyperliquid's
  public info API. No wallet, no keys.
- **Fees:** 0.045% per side (Hyperliquid's base-tier taker fee).
- **Leverage:** 5x by default, capped at 40x, BTC's maximum on Hyperliquid.
- **Liquidation price:** uses Hyperliquid's 1.25% maintenance margin for BTC.
- **Trigger:** Hyperliquid has no public liquidation feed, so a candle with
  3x the typical volume stands in for the liquidation spike, together with
  the level break. The terminal shows open interest. If you set
  `oi_drop_pct`, the volume spike only counts when open interest also fell,
  which is what liquidations do. It's off by default until it's been
  watched on some real breakouts.
- **Connection problems:** the app retries with growing waits (5s up to a
  minute), shows the error on screen, and warns if no new candle has arrived
  for three minutes. When the connection comes back it fetches the candles it
  missed (up to 500), so stops and the strategy still see every minute.
  `--check` tests the connection on its own.

## Feeds

| Feed | Prices | Liquidations | Notes |
| --- | --- | --- | --- |
| `hyperliquid` | live, public | none (volume spike instead) | Default. Works from the US. |
| `sim` | synthetic | none unless `--sim-liquidations` | A made-up day for trying it out. Its results mean nothing about real performance: the day was shaped to look like the post. |
| `binance` | live, public | live, public | The trigger as described. Blocked in the US. Uses Binance's fees and 125x limit. Needs `websocket-client`. |
| `csv` | your file | if your file has them | Columns: `timestamp, open, high, low, close`, optional `volume, long_liq_usd, short_liq_usd`. 1-minute candles, oldest first. |

## Settings

Copy `config.example.toml` to `config.toml` (git ignores it) and change what
you like. Every setting is explained in that file.

**Leverage defaults to 5x.** The post ran 50x to 125x; Hyperliquid allows 40x
on BTC. At 40x a 2.5% move against you is the whole margin, and liquidation
comes sooner than that because of the maintenance margin. The app warns when
leverage is above 10x or when a stop sits past the liquidation price.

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
  feeds/        hyperliquid (default), sim, csv, binance (all read-only)
tests/
```
