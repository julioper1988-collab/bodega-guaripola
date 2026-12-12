"""Riesgo: casos calculados a mano. Especificaciones FICTICIAS de prueba."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from services.core import risk
from services.core.app import create_app
from services.core.config import CoreSettings

BTC = risk.Spec(contract_size=1, volume_min=0.01, volume_max=100, volume_step=0.01, tick_size=0.01, tick_value=0.01)
EUR = risk.Spec(contract_size=100000, volume_min=0.01, volume_max=200, volume_step=0.01, tick_size=0.00001, tick_value=1)
DAY = 1_800_000_000_000  # ms fijo


def test_lot_basic_btc():
    r = risk.position_size(1000, 1, 100_000, 99_500, BTC)          # 1 USD por punto por lote
    assert r["loss_per_lot"] == 500 and r["lot"] == 0.02 and r["loss_at_sl"] == 10


def test_lot_floor_precision():
    assert risk.position_size(1500, 1, 100_000, 99_500, BTC)["lot"] == 0.03   # 15/500 = 0.03 exacto
    assert risk.position_size(1499, 1, 100_000, 99_500, BTC)["lot"] == 0.02   # 0.02998 → abajo


def test_lot_eurusd():
    r = risk.position_size(10_000, 1, 1.10000, 1.09800, EUR)        # 200 ticks × 1 USD
    assert r["loss_per_lot"] == pytest.approx(200) and r["lot"] == 0.5


def test_commission_reduces_lot():
    r = risk.position_size(1000, 1, 100_000, 99_500, BTC, commission_per_lot=7)
    assert r["loss_per_lot"] == 507 and r["lot"] == 0.01


def test_min_lot_incompatible():
    r = risk.position_size(100, 0.5, 100_000, 99_500, BTC)          # 0.5 USD vs 5 USD del lote mínimo
    assert r["ok"] is False and r["compatible"] is False and "incompatible" in r["reason"]


def test_volume_max_cap():
    r = risk.position_size(10_000_000, 5, 100_000, 99_999, BTC)
    assert r["lot"] == 100 and r["capped_by_max"]


def test_split():
    assert risk.split_volume(0.05, [0.5, 0.3, 0.2], BTC) == [0.03, 0.01, 0.01]
    assert risk.split_volume(0.01, [0.5, 0.3, 0.2], BTC) == [0.01, 0.0, 0.0]
    assert sum(risk.split_volume(0.37, [0.5, 0.3, 0.2], BTC)) == pytest.approx(0.37)


def test_calc_tps_and_margin_and_side():
    st = risk.RiskSettings(use_account_equity=False, capital=1000, risk_pct=1, leverage=100)
    r = risk.calc(st, BTC, None, "BUY", 100_000, 99_500, [100_500, 101_000, None])
    assert r["lot"] == 0.02 and r["tps"][0]["rr"] == 1 and r["tps"][0]["profit_full_lot"] == 10
    assert r["tps"][1]["profit_full_lot"] == 20 and len(r["tps"]) == 2
    assert r["margin"] == pytest.approx(100_000 * 1 * 0.02 / 100) and "estimado" in r["margin_source"]
    bad = risk.calc(st, BTC, None, "SELL", 100_000, 99_500, [None, None, None])
    assert bad["ok"] is False and "lado" in bad["reason"]


def test_uses_account_equity():
    st = risk.RiskSettings(use_account_equity=True, risk_pct=1)
    r = risk.calc(st, BTC, {"equity": 2000, "leverage": 0}, "SELL", 100_000, 100_500, [99_500, None, None])
    assert r["capital"] == 2000 and r["lot"] == 0.04


def T(pnl, closed_min_ago=None, opened=DAY - 3_600_000, risk_amount=0):
    return {"pnl": pnl, "opened_at": opened, "risk_amount": risk_amount,
            "closed_at": None if closed_min_ago is None else DAY - closed_min_ago * 60_000}


def test_guard_daily_loss():
    g = risk.guard(risk.RiskSettings(), 1000, [T(-15, 30), T(-6, 20)], DAY)
    assert not g["allowed"] and "pérdida diaria" in g["blocks"][0] and g["lock_until"] > DAY


def test_guard_max_trades():
    g = risk.guard(risk.RiskSettings(max_trades_per_day=2, max_consecutive_losses=9), 1000, [T(1, 5), T(1, 4)], DAY)
    assert not g["allowed"] and "Máximo" in g["blocks"][0]


def test_guard_consecutive_losses_cooldown():
    st = risk.RiskSettings(max_consecutive_losses=3, cooldown_minutes=120, max_daily_loss_pct=20, max_trades_per_day=10)
    trades = [T(-1, 50), T(-1, 30), T(-1, 10)]
    g = risk.guard(st, 1000, trades, DAY)
    assert not g["allowed"] and g["lock_until"] == DAY - 10 * 60_000 + 120 * 60_000
    g2 = risk.guard(st, 1000, trades, DAY + 3 * 3_600_000)
    assert g2["allowed"] and "consecutivas" in g2["warnings"][0]


def test_guard_open_risk_and_spread():
    st = risk.RiskSettings(max_open_risk_pct=2, max_spread_points=1000)
    g = risk.guard(st, 1000, [T(None, risk_amount=15)], DAY, new_risk_amount=10, spread_points=1500)
    assert not g["allowed"] and "acumulado" in g["blocks"][0] and "Spread" in g["warnings"][0]


def test_settings_validation():
    assert risk.RiskSettings(risk_pct=10).validate()
    assert risk.RiskSettings(tp_split=[0.5, 0.5, 0.5]).validate()
    assert risk.RiskSettings().validate() == []


# ---------- API (DEMO) ----------
TOKEN = "t" * 32
H = {"Authorization": f"Bearer {TOKEN}"}


def app():
    return create_app(CoreSettings(dashboard_token=TOKEN, demo_mode=True, db_path=":memory:", _env_file=None),
                      start_source=False)


def test_api_risk_flow_and_no_martingale():
    a = app()
    tc = TestClient(a)
    assert tc.put("/api/risk/settings", json={"risk_pct": 9}, headers=H).status_code == 422
    assert tc.put("/api/risk/settings", json={"foo": 1}, headers=H).status_code == 422
    assert tc.put("/api/risk/settings", json={"risk_pct": 1, "max_consecutive_losses": 2}, headers=H).status_code == 200
    body = {"symbol": "BTCUSDm", "direction": "BUY", "entry": 100_000, "stop_loss": 99_500, "tp1": 100_500}
    r1 = tc.post("/api/risk/calc", json=body, headers=H).json()["data"]
    assert r1["demo"] and r1["lot"] == 0.02 and r1["guard"]["allowed"]       # equity demo 1000
    # dos pérdidas reales registradas
    for _ in range(2):
        t = tc.post("/api/trades", json={"symbol": "BTCUSDm", "direction": "BUY", "volume": 0.01,
                                         "entry_price": 100_000, "stop_loss": 99_500}, headers=H).json()["data"]
        assert t["risk_amount"] == 5 and t["real"] is True
        c = tc.post(f"/api/trades/{t['id']}/close", json={"exit_price": 99_500}, headers=H).json()["data"]
        assert c["pnl"] == -5
    assert tc.post(f"/api/trades/{t['id']}/close", json={"exit_price": 1}, headers=H).status_code == 409
    r2 = tc.post("/api/risk/calc", json=body, headers=H).json()["data"]
    assert r2["lot"] == r1["lot"]                    # sin martingala: mismo lote tras pérdidas
    assert not r2["guard"]["allowed"] and r2["guard"]["today"]["consecutive_losses"] == 2
    st = tc.get("/api/risk/status", headers=H).json()["data"]
    assert st["guard"]["today"]["pnl"] == -10 and st["capital"] == 1000
    assert tc.post("/api/trades", json={"symbol": "BTCUSDm", "direction": "SELL", "volume": 0.01,
                                        "entry_price": 100_000, "stop_loss": 99_000}, headers=H).status_code == 422


def test_engine_discards_incompatible_lot_when_disabled():
    a = app()
    tc = TestClient(a)
    tc.put("/api/risk/settings", json={"use_account_equity": False, "capital": 1, "risk_pct": 0.1,
                                       "show_incompatible": False}, headers=H)
    asyncio.run(a.state.engine.step())
    assert a.state.manager.active == {}
    assert any("incompatible" in r for d in a.state.engine.discarded for r in d["reasons"])


def test_engine_shows_incompatible_lot_with_warning_by_default():
    a = app()
    tc = TestClient(a)
    tc.put("/api/risk/settings", json={"use_account_equity": False, "capital": 1, "risk_pct": 0.1}, headers=H)
    asyncio.run(a.state.engine.step())
    sigs = list(a.state.manager.active.values())
    assert sigs and all(sg["risk_calc"]["incompatible"] and sg["risk_calc"]["min_lot_risk_pct"] > 0.1 for sg in sigs)
    assert all(any("LOTE INCOMPATIBLE" in w for w in sg["warnings"]) for sg in sigs)


def test_engine_attaches_risk():
    a = app()
    asyncio.run(a.state.engine.step())
    sigs = list(a.state.manager.active.values())
    assert sigs and all(sg["risk_calc"] for sg in sigs)
    ok = [sg for sg in sigs if not sg["risk_calc"].get("incompatible")]
    assert all(sg["risk_calc"]["lot"] >= 0.01 for sg in ok)


def test_session_window_and_offset():
    st = risk.RiskSettings(session_enabled=True, session_start="09:00", session_end="12:00", utc_offset_hours=-3)
    # DAY = 08:00 UTC = 05:00 Argentina -> fuera de horario
    g = risk.guard(st, 1000, [], DAY)
    assert g["allowed"] and any("Fuera de tu horario" in w for w in g["warnings"])
    g = risk.guard(st, 1000, [], DAY + 5 * 3_600_000)  # 10:00 Argentina
    assert not any("horario" in w for w in g["warnings"])
    assert risk.in_session(risk.RiskSettings(session_start="22:00", session_end="02:00", utc_offset_hours=0),
                           DAY + 16 * 3_600_000)  # 00:00 UTC, ventana que cruza medianoche
    assert risk.RiskSettings(session_start="25:00").validate()


def test_lock_rest_of_day():
    st = risk.RiskSettings(max_consecutive_losses=3, lock_rest_of_day=True, utc_offset_hours=-3,
                           max_daily_loss_pct=20, max_trades_per_day=10)
    trades = [T(-1, 50), T(-1, 30), T(-1, 10)]
    g = risk.guard(st, 1000, trades, DAY + 6 * 3_600_000)  # 6 h después: el cooldown de 120 min no alcanza
    assert not g["allowed"] and "mañana" in g["blocks"][0]
    # se libera al empezar el día siguiente en hora local (03:00 UTC)
    nxt = risk.end_of_local_day(DAY - 10 * 60_000, -3) + 1000
    assert nxt % 86_400_000 == 3 * 3_600_000 and risk.guard(st, 1000, trades, nxt)["allowed"]


def test_pip_value():
    assert risk.pip_value(risk.RiskSettings(), BTC) == 0.1
    assert risk.pip_value(risk.RiskSettings(pip_size=0.5), None) == 0.5


def test_engine_fixed_tp_and_max_sl():
    a = app()
    tc = TestClient(a)
    tc.put("/api/risk/settings", json={"fixed_tp_pips": 10, "pip_size": 1}, headers=H)
    asyncio.run(a.state.engine.step())
    sigs = list(a.state.manager.active.values())
    assert sigs
    for sg in sigs:
        ft, sign = sg["fixed_tp"], 1 if sg["direction"] == "BUY" else -1
        assert ft["pips"] == 10 and abs(ft["price"] - (sg["entry"] + sign * 10)) < 1e-6
    b = app()
    TestClient(b).put("/api/risk/settings", json={"max_sl_pips": 0.001, "pip_size": 1}, headers=H)
    asyncio.run(b.state.engine.step())
    assert not b.state.manager.active and any("SL" in r for d in b.state.engine.discarded for r in d["reasons"])
