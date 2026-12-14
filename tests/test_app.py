import pytest

from btctrader.config import Settings, load_settings
from btctrader.engine import run
from btctrader.feeds import CsvFeed, SimFeed
from btctrader.models import Mode


def test_sim_day_runs_both_modes_and_flips():
    b = run(SimFeed(seed=7, liquidations=True), Settings(), quiet=True, journal=False)
    texts = [e.text for e in b.events]
    assert any("CALM -> HUNT" in t for t in texts)
    assert any(t.startswith("FLIP") for t in texts)
    assert any(t.mode is Mode.CALM for t in b.stats.trades)
    assert not any(t.reason_out == "LIQUIDATED" for t in b.stats.trades)


def test_sim_is_deterministic():
    a = run(SimFeed(seed=3), Settings(), quiet=True, journal=False)
    b = run(SimFeed(seed=3), Settings(), quiet=True, journal=False)
    assert a.balance == b.balance


def test_journal_written(tmp_path):
    run(SimFeed(), Settings(log_dir=str(tmp_path)), quiet=True)
    files = list(tmp_path.glob("sim-*.jsonl"))
    assert files and '"kind": "trade"' in files[0].read_text()


def test_csv_feed(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("timestamp,open,high,low,close,volume\n"
                 "2026-12-12T13:00:00Z,48000,48010,47990,48005,12\n"
                 "1765544460,48005,48020,48000,48015,9\n")
    feed = CsvFeed(p)
    assert feed.has_liquidations is False
    cs = list(feed.candles())
    assert cs[0].close == 48005 and cs[1].ts == 1765544460000


def test_csv_missing_columns(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("time,price\n1,2\n")
    with pytest.raises(ValueError):
        CsvFeed(p)


def test_config_file_and_unknown_keys(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("leverage = 3\ncalm_tp_pct = 0.2\n")
    s = load_settings(p)
    assert s.leverage == 3 and s.calm_tp_pct == 0.2
    p.write_text("levrage = 3\n")
    with pytest.raises(ValueError):
        load_settings(p)


def test_high_leverage_warns():
    assert Settings(leverage=5).validate() == []
    s = load_settings(None, exchange="binance", leverage=125)
    s.hunt_stop_pct = 0.5
    warnings = s.validate()
    assert any("0.80%" in w for w in warnings)
    assert any("liquidated before the stop" in w for w in warnings)
    with pytest.raises(ValueError):
        load_settings(None, exchange="binance", leverage=500).validate()


def test_hyperliquid_is_the_default_profile():
    s = load_settings(None, exchange="hyperliquid")
    assert s == Settings()
    assert (s.taker_fee_pct, s.maintenance_margin_pct, s.max_leverage) == (0.045, 1.25, 40.0)
    with pytest.raises(ValueError, match="40"):
        load_settings(None, exchange="hyperliquid", leverage=50).validate()
    b = load_settings(None, exchange="binance")
    assert (b.taker_fee_pct, b.max_leverage) == (0.05, 125.0)


def test_config_file_beats_exchange_profile(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text("taker_fee_pct = 0.02\n")
    assert load_settings(p, exchange="binance").taker_fee_pct == 0.02


def test_sim_without_liquidations_uses_volume_trigger():
    b = run(SimFeed(seed=7, liquidations=False), Settings(), quiet=True, journal=False)
    assert any("with volume spike" in e.text for e in b.events)
