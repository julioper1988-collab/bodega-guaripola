from pathlib import Path

import pytest

from services.mt5_gateway import quality
from services.mt5_gateway.config import Settings
from services.mt5_gateway.feed import FeedService
from services.mt5_gateway.models import DataStatus
from services.mt5_gateway.mt5_client import MT5Client, MT5Error
from tests.fake_mt5 import FakeMT5, make_rates

UTC_NOW = 1_800_000_000  # reloj fijo para tests
OFFSET_H = 2


def settings(**kw):
    base = dict(symbols="BTCUSDm", stale_tick_seconds=30, server_utc_offset_hours=None,
                gateway_api_key="x" * 32, _env_file=None)
    base.update(kw)
    return Settings(**base)


def client(fake, **kw):
    c = MT5Client(settings(**kw), mt5_module=fake, clock=lambda: UTC_NOW)
    c.connect()
    return c


def test_connect_failure_raises():
    with pytest.raises(MT5Error, match="No IPC"):
        client(FakeMT5(UTC_NOW, init_ok=False))


def test_offset_autodetect_and_tick_age():
    fake = FakeMT5(UTC_NOW + OFFSET_H * 3600 - 2)  # tick de hace 2 s en hora servidor
    c = client(fake)
    assert c.detect_offset(fake.tick_time_msc / 1000) == OFFSET_H
    t = c.tick("BTCUSDm", 0.01)
    assert t.age_seconds == pytest.approx(2.0)
    assert t.spread_points == pytest.approx(50)
    assert t.utc_time_msc == (UTC_NOW - 2) * 1000


def test_offset_not_detected_from_odd_diff():
    c = client(FakeMT5(UTC_NOW))
    assert c.detect_offset(UTC_NOW + 1000) is None  # residuo > 120 s
    assert c.offset_hours is None


def test_config_offset_not_overwritten():
    c = client(FakeMT5(UTC_NOW), server_utc_offset_hours=0)
    c.detect_offset(UTC_NOW + 3 * 3600)
    assert c.offset_hours == 0 and c.offset_source == "config"


def test_last_candle_open_rest_closed():
    fake = FakeMT5(UTC_NOW)
    c = client(fake, server_utc_offset_hours=0)
    start = (UTC_NOW // 300) * 300 - 4 * 300  # 5 velas M5, la última empieza en la barra actual
    fake.rates = make_rates(start, 300, 5)
    cs = c.candles("BTCUSDm", "M5", 5)
    assert [x.is_closed for x in cs] == [True, True, True, True, False]
    assert quality.check_candles(cs, 300, continuous_market=True) == []


def test_candle_quality_detects_problems():
    fake = FakeMT5(UTC_NOW)
    c = client(fake, server_utc_offset_hours=0)
    start = (UTC_NOW // 60) * 60 - 10 * 60
    r = make_rates(start, 60, 5)
    r[1]["high"] = r[1]["low"] - 1          # OHLC incoherente
    r[4]["time"] = r[3]["time"] + 180       # hueco de 2 barras
    fake.rates = r
    cs = c.candles("BTCUSDm", "M1", 5)
    codes = {i.code for i in quality.check_candles(cs, 60, continuous_market=True)}
    assert {"ohlc_inconsistent", "gaps"} <= codes
    st, allowed = quality.evaluate(True, quality.check_candles(cs, 60, True))
    assert st == DataStatus.INVALID and not allowed


def test_stale_tick_suspends_signals():
    fake = FakeMT5(UTC_NOW - 120)  # último tick hace 2 min
    c = client(fake, server_utc_offset_hours=0)
    issues = quality.check_tick(c.tick("BTCUSDm", 0.01), 30, True)
    assert quality.evaluate(True, issues) == (DataStatus.STALE, False)


def test_crossed_quote_invalid():
    c = client(FakeMT5(UTC_NOW, bid=101, ask=100), server_utc_offset_hours=0)
    issues = quality.check_tick(c.tick("BTCUSDm", 0.01), 30, True)
    assert quality.evaluate(True, issues)[0] == DataStatus.INVALID


def test_high_spread_is_degraded_with_warning():
    c = client(FakeMT5(UTC_NOW), server_utc_offset_hours=0)
    issues = quality.check_tick(c.tick("BTCUSDm", 0.01), 30, True, max_spread_points=10)
    assert quality.evaluate(True, issues) == (DataStatus.DEGRADED, True)


def test_unknown_offset_blocks_signals():
    c = client(FakeMT5(UTC_NOW))
    issues = quality.check_tick(c.tick("BTCUSDm", 0.01), 30, offset_known=False)
    assert quality.evaluate(True, issues) == (DataStatus.STALE, False)


def test_feed_poll_and_disconnect():
    fake = FakeMT5(UTC_NOW)
    s = settings(server_utc_offset_hours=0)
    c = MT5Client(s, mt5_module=fake, clock=lambda: UTC_NOW)
    c.connect()
    f = FeedService(c, s)
    f._terminal = c.terminal_status()
    f._specs = {"BTCUSDm": c.symbol_spec("BTCUSDm")}
    f.poll_once()
    snap = f.snapshot("BTCUSDm")
    assert snap.status == DataStatus.OK and snap.signals_allowed
    fake.connected = False
    with pytest.raises(MT5Error):
        f.poll_once()
    f._mark_disconnected("test")
    assert f.snapshot("BTCUSDm").status == DataStatus.DISCONNECTED


def test_no_order_execution_code():
    src = Path(__file__).parents[1] / "services" / "mt5_gateway"
    for p in src.glob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert "order_send" not in text and "order_check" not in text, p


def test_api_auth_and_endpoints():
    from fastapi.testclient import TestClient

    from services.mt5_gateway.api import create_app

    fake = FakeMT5(UTC_NOW)
    s = settings(server_utc_offset_hours=0)
    c = MT5Client(s, mt5_module=fake, clock=lambda: UTC_NOW)
    c.connect()
    app = create_app(s, client=c, start_feed=False)
    f = app.state.feed
    f._terminal = c.terminal_status()
    f._specs = {"BTCUSDm": c.symbol_spec("BTCUSDm")}
    f.poll_once()
    fake.rates = make_rates((UTC_NOW // 300) * 300 - 2 * 300, 300, 3)
    tc = TestClient(app)
    assert tc.get("/status").status_code == 401
    h = {"X-API-Key": "x" * 32}
    assert tc.get("/status", headers=h).json()["terminal"]["connected"] is True
    assert tc.get("/symbols/ETHUSDm/tick", headers=h).status_code == 404
    r = tc.get("/symbols/BTCUSDm/candles?tf=M5&count=3", headers=h).json()
    assert r["status"] == "OK" and r["candles"][-1]["is_closed"] is False
    assert tc.get("/symbols/BTCUSDm/candles?tf=W1", headers=h).status_code == 422
    acc = tc.get("/account", headers=h).json()
    assert acc["login"] == "***678" and acc["mode"] == "DEMO"
    m = tc.get("/symbols/BTCUSDm/margin?direction=BUY&volume=0.1&price=100", headers=h).json()
    assert m["margin"] == pytest.approx(0.1)
    assert tc.get("/symbols/BTCUSDm/margin?direction=XX&volume=0.1&price=100", headers=h).status_code == 422


def test_api_requires_strong_key():
    from services.mt5_gateway.api import create_app
    with pytest.raises(RuntimeError):
        create_app(settings(gateway_api_key="short"), client=object(), start_feed=False)
