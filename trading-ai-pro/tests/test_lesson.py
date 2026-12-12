from fastapi.testclient import TestClient

from services.core import lesson
from tests.test_risk import H, app


def _tf(trend, lean="neutral", **kw):
    base = {"trend": trend, "lean": lean, "close": 100.0, "atr": 1.0, "ema": {"20": 99.5, "50": 99.0, "200": 95.0},
            "ema_order_9_20_50": "alcista", "adx": 30, "pdi": 25, "ndi": 10, "rsi": 60, "macd": 1, "macd_signal": 0.5,
            "last_pivots": [{"kind": "low", "price": 97.0, "label": "HL", "time": 1}, {"kind": "high", "price": 103.0, "label": "HH", "time": 2}],
            "levels": {"support": [{"price": 98.0, "touches": 3}], "resistance": [{"price": 102.0, "touches": 2}]},
            "fibonacci": {"up": True, "levels": {"0.382": 101.0, "0.618": 99.0}}}
    return {**base, **kw}


def test_read_bullish():
    r = lesson.read({"M5": _tf("ALCISTA"), "H4": _tf("ALCISTA"), "H1": _tf("ALCISTA")}, "M5")
    assert r["bias"] == "up" and len(r["steps"]) == 9 and r["steps"][0]["title"].startswith("1. ")
    txt = " ".join(s["text"] for s in r["steps"])
    assert "COMPRAS" in txt and "estructura ALCISTA" in txt and "102.00000" not in txt
    assert all(s["learn"] for s in r["steps"])


def test_read_conflict_and_insufficient():
    r = lesson.read({"M5": _tf("LATERAL", adx=15), "H4": _tf("ALCISTA"), "H1": _tf("BAJISTA")}, "M5")
    assert r["bias"] == "flat" and "esperar" in r["steps"][-1]["text"]
    r = lesson.read({"M5": {"trend": "INSUFICIENTE", "reason": "pocas velas"}}, "M5")
    assert r["steps"] == [] and "pocas velas" in r["note"]


def test_api_analysis_includes_lessons():
    tc = TestClient(app())
    d = tc.get("/api/analysis?symbol=BTCUSDm", headers=H).json()["data"]
    assert "M5" in d["lessons"] and "note" in d["lessons"]["M5"]


def test_rejection_and_m1_confirmation():
    per = {"M5": _tf("ALCISTA"), "H4": _tf("ALCISTA"), "H1": _tf("ALCISTA", rejection={"side": "bull", "price": 97.5,
           "wick_atr": 1.2, "bars_ago": 0, "time": 1}),
           "M1": _tf("ALCISTA", last_break={"dir": "up", "level": 103.0, "bars_ago": 1})}
    r = lesson.read(per, "M5")
    t = {s["title"].split(". ", 1)[1]: s["text"] for s in r["steps"]}
    assert "rechazo comprador" in t["Rechazos (mechas)"] and "✔ M1 rompió" in t["Confirmación en M1"]
    per["M1"]["last_break"] = None
    t = {s["title"].split(". ", 1)[1]: s["text"] for s in lesson.read(per, "M5")["steps"]}
    assert "Sin confirmación en M1" in t["Confirmación en M1"] and "103.00" in t["Confirmación en M1"]


def test_mtf_rejection_and_break():
    import numpy as np
    from services.core import mtf
    from services.core.structure import Pivot
    s = {k: np.array(v, float) for k, v in {"open": [10, 10], "high": [11, 10.2], "low": [9, 7.0],
                                           "close": [10, 10.1], "time": [1, 2]}.items()}
    rj = mtf.rejection(s, 1, 1.0)
    assert rj["side"] == "bull" and rj["price"] == 7.0 and rj["bars_ago"] == 0
    s["close"] = np.array([10, 12.0])
    br = mtf.last_break(s, [Pivot(0, 1, 11.0, "high", 0, "HH")], 1)
    assert br == {"dir": "up", "level": 11.0, "bars_ago": 0}


def test_manage_hint():
    from services.core.risk import manage_hint
    assert "entrada" in manage_hint("SELL", 100, 105, 90, 94.9, 95.0)["text"]          # +1R
    assert "+0,5R" in manage_hint("SELL", 100, 105, 80, 92.4, 92.5)["text"]            # +1.5R
    h = manage_hint("SELL", 3759.1, 3764, 3749, 3751.0, 3751.2)                         # a 2.2 del TP
    assert h["level"] == "good" and "Muy cerca del TP" in h["text"]
    assert "SL" in manage_hint("BUY", 100, 95, 110, 94.9, 95.0)["text"]
    assert manage_hint("BUY", 100, 95, None, 101, 101.1)["level"] == "info"


def test_api_trades_include_hint():
    a = app()
    tc = TestClient(a)
    a.state.engine.src.latest = {"symbols": [{"symbol": "BTCUSDm", "tick": {"bid": 101.0, "ask": 101.1}}]}
    tc.post("/api/trades", json={"symbol": "BTCUSDm", "direction": "BUY", "entry_price": 100, "stop_loss": 99,
                                 "volume": 0.01}, headers=H)
    ts = tc.get("/api/trades", headers=H).json()["data"]["trades"]
    assert ts and ts[0]["hint"]["r"] == 1.0
