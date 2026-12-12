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
    assert r["bias"] == "up" and len(r["steps"]) == 8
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
