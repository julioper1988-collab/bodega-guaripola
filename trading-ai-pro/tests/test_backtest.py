"""Fase 7: backtesting. Datos SINTÉTICOS (caminata aleatoria); no validan rentabilidad real."""
import random

import pytest

from services.core import backtest as bt
from services.core import mtf
from services.core import strategies as stg

SPEC = {"point": 0.01, "tick_size": 0.01, "tick_value": 0.01}


def walk_m15(n, seed=5, start=100_000.0, vol=0.003):
    rng = random.Random(seed)
    t0 = 1_700_000_000 - 1_700_000_000 % 14400
    out, c = [], start
    for k in range(n):
        o = c
        c = o * (1 + rng.gauss(0, vol))
        h = max(o, c) * (1 + abs(rng.gauss(0, vol / 3)))
        lo = min(o, c) * (1 - abs(rng.gauss(0, vol / 3)))
        t = t0 + k * 900
        out.append({"time_utc": t, "server_time": t, "open": round(o, 2), "high": round(h, 2), "low": round(lo, 2),
                    "close": round(c, 2), "tick_volume": rng.randint(50, 900), "spread_points": 1000, "is_closed": True})
    return out


def agg(m15, mult):
    out = []
    for k in range(0, len(m15) - mult + 1, mult):
        g = m15[k:k + mult]
        out.append({**g[0], "high": max(x["high"] for x in g), "low": min(x["low"] for x in g), "close": g[-1]["close"],
                    "tick_volume": sum(x["tick_volume"] for x in g)})
    return out


def data(n):
    m15 = walk_m15(n)
    return {"M15": m15, "M30": agg(m15, 2), "H1": agg(m15, 4), "H4": agg(m15, 16)}


def test_needed_tfs():
    assert bt.needed_tfs(bt.BTParams()) == ["H1", "H4", "M15", "M30"]
    assert bt.BTParams(tf="M1").validate()


def test_ctx_matches_live_builder():
    """El contexto del backtest en la barra i equivale a build_ctx en vivo con velas [0..i]."""
    d = data(1200)
    mp = mtf.Params()
    se = bt.prepare("M15", d["M15"], mp, with_trend=True)
    for i in (400, 777, 1199):
        trends = {"M15": se.trend[i], "H1": "ALCISTA", "H4": "ALCISTA", "M30": "?"}
        x_bt = bt.ctx_at("X", se, i, "intraday", "ALCISTA", trends, 10.0, stg.StratParams())
        x_live = stg.build_ctx("X", "M15", "intraday", d["M15"][:i + 1], mp, "ALCISTA", trends, 10.0)
        a = [(s.code, s.state, s.ref, round(s.trigger_price, 6)) for s in stg.detect_all(x_bt)]
        b = [(s.code, s.state, s.ref, round(s.trigger_price, 6)) for s in stg.detect_all(x_live)]
        assert a == b
        assert se.trend[i] == mtf.classify(d["M15"][:i + 1], mp)["trend"]


def test_no_lookahead_truncation():
    """Operaciones cerradas antes del corte son idénticas con o sin datos futuros."""
    d = data(1500)
    bp = bt.BTParams(warmup=400, spread_min_points=500, slippage_points=100)
    full = bt.run_from_candles("X", d, SPEC, bp)
    cut_t = d["M15"][1100]["time_utc"]
    dc = {tf: [c for c in v if c["time_utc"] < cut_t] for tf, v in d.items()}
    part = bt.run_from_candles("X", dc, SPEC, bp)
    key = lambda t: (t["strategy"], t["direction"], t["detected_at"], t["entry"], t["r"])  # noqa: E731
    lim = (cut_t - 900 * 16) * 1000   # margen: velas H4 parcialmente formadas
    a = sorted(key(t) for t in part["trades"] if t["closed_at"] < lim)
    b = sorted(key(t) for t in full["trades"] if t["closed_at"] < lim)
    assert a and a == b


def test_sl_first_intrabar():
    assert bt._path(10, 12, 8, 11, True) == [10, 8, 12, 11]
    assert bt._path(10, 12, 8, 11, False) == [10, 12, 8, 11]
    # zona de entrada atravesada entre puntos
    assert bt._with_entry([10, 8, 12], 9.0, 9.2) == [10, 9.2, 8, 9.0, 12]
    assert bt._with_entry([10, 12], 9.0, 9.2) == [10, 12]


def sig(**k):
    base = {"direction": "BUY", "risk": 10.0, "entry_filled_price": 100.0, "stop_loss": 90.0,
            "tp1": 110.0, "tp2": 120.0, "tp3": 130.0, "best_tp": 0, "state": "SL_ALCANZADO"}
    return {**base, **k}


def test_result_r():
    assert bt.result_r(sig()) == -1.0
    assert bt.result_r(sig(best_tp=1)) == pytest.approx(0.5 * 1 - 0.5)
    assert bt.result_r(sig(best_tp=3, state="TP3_ALCANZADO")) == pytest.approx(0.5 + 0.6 + 0.6)
    s = sig(direction="SELL", entry_filled_price=100, stop_loss=110, tp1=90, tp2=80, tp3=70, best_tp=2)
    assert bt.result_r(s) == pytest.approx(0.5 + 0.6 - 0.2)
    assert bt.result_r(sig(), slip=1.0) == pytest.approx(-1.2)          # entrada y SL peor
    assert bt.result_r(sig(), commission_r=0.05) == pytest.approx(-1.05)
    assert bt.result_r({"direction": "BUY"}) is None                    # sin entrada
    assert bt.result_r(sig(state="ENTRADA_ALCANZADA")) is None          # abierta
    assert bt.result_r(sig(state="ENTRADA_ALCANZADA"), mark=105) == pytest.approx(0.5)


def test_metrics():
    m = bt.metrics([{"r": x} for x in (1, -1, -1, 2, -1)])
    assert m["trades"] == 5 and m["win_rate"] == 0.4 and m["profit_factor"] == 1.0
    assert m["max_dd_r"] == 2 and m["max_consec_losses"] == 2 and m["net_r"] == 0


def test_run_report_and_repo():
    d = data(1300)
    res = bt.run_from_candles("X", d, SPEC, bt.BTParams(warmup=400, commission_per_lot=0.0))
    assert set(res["segments"]) == {"desarrollo", "validacion", "fuera_de_muestra"}
    assert res["report"]["total"]["trades"] == len(res["trades"])
    import sqlite3
    repo = bt.BacktestRepo(sqlite3.connect(":memory:"))
    rid = repo.save(res)
    assert repo.get(rid)["symbol"] == "X" and repo.list()[0]["id"] == rid
