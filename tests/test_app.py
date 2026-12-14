import pytest

from btctrader.config import Settings, load_settings
from btctrader.engine import run
from btctrader.feeds import CsvFeed, SimFeed
from btctrader.models import Mode


def test_sim_day_runs_both_modes_and_flips():
    b = run(SimFeed(seed=7), Settings(), quiet=True, journal=False)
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
    warnings = Settings(leverage=125).validate()
    assert any("0.80%" in w for w in warnings)
    assert any("liquidated before the stop" in w for w in warnings)
    with pytest.raises(ValueError):
        Settings(leverage=500).validate()
