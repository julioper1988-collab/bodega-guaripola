"""Estrategias, scoring y máquina de estados. SERIES SINTÉTICAS (no son datos de mercado)."""
import random
from collections import Counter

import numpy as np
import pytest

from services.core import mtf, scoring
from services.core import strategies as stg
from services.core.signals import SignalManager, SignalRepo


def walk(n=900, seed=3, vol=0.004):
    r = random.Random(seed)
    c, out = 100.0, []
    for i in range(n):
        o = c
        c = c * (1 + r.gauss(0, vol) + 0.0015 * np.sin(i / 40))
        hi = max(o, c) * (1 + abs(r.gauss(0, vol / 2)))
        lo = min(o, c) * (1 - abs(r.gauss(0, vol / 2)))
        out.append({"time_utc": i * 900, "server_time": i * 900, "open": o, "high": hi, "low": lo,
                    "close": c, "tick_volume": r.randint(20, 200), "is_closed": True})
    return out


TRENDS = {"H4": "ALCISTA", "H1": "ALCISTA", "M30": "TRANSICION", "M15": "ALCISTA", "M5": "ALCISTA", "M1": "LATERAL"}


def scan(seed, step=2):
    cs = walk(seed=seed)
    found = []
    for i in range(300, len(cs), step):
        x = stg.build_ctx("X", "M15", "intraday", cs[:i + 1], mtf.Params(), "ALCISTA", TRENDS, 0.01)
        if x is None:
            continue
        for su in stg.detect_all(x):
            found.append((x, su))
    return found


@pytest.fixture(scope="module")
def found():
    return scan(3) + scan(11)


def test_strategies_produce_variety(found):
    codes = Counter(su.code for _, su in found)
    assert len(codes) >= 12, codes  # la mayoría de reglas se activan en series variadas


def test_plans_are_consistent(found):
    n = 0
    for x, su in found:
        pl = stg.plan(x, su)
        if pl is None:
            continue
        n += 1
        if su.direction == "BUY":
            assert pl["stop_loss"] < pl["entry"] < pl["tp1"] < pl["tp2"] < pl["tp3"], (su.code, pl)
            assert pl["entry_side"] == "ASK" and pl["exit_side"] == "BID"
        else:
            assert pl["stop_loss"] > pl["entry"] > pl["tp1"] > pl["tp2"] > pl["tp3"], (su.code, pl)
        assert pl["rr1"] <= pl["rr2"] <= pl["rr3"]
        assert pl["rr1"] < 1.5 and pl["rr2"] <= 3.01 and pl["rr3"] <= 5.01
        assert pl["entry_low"] < pl["entry"] < pl["entry_high"]
    assert n > 50


def test_score_transparent(found):
    for x, su in found[:200]:
        pl = stg.plan(x, su)
        if pl is None:
            continue
        sc = scoring.score(x, su, pl)
        assert 0 <= sc["score"] <= 100
        raw = sum(b["points"] for b in sc["breakdown"])
        expect = raw * (scoring.COUNTER_TREND_FACTOR if sc["counter_trend"] else 1)
        assert sc["score"] == pytest.approx(expect, abs=0.5)
        assert {b["key"] for b in sc["breakdown"]} == set(scoring.WEIGHTS)
    assert sum(scoring.WEIGHTS.values()) == 100


def test_ema_cross_matches_definition(found):
    for x, su in found:
        if su.code in ("B4", "S4"):
            e9, e20, i = x.s["ema9"], x.s["ema20"], x.i
            if su.code == "B4":
                assert e9[i - 1] <= e20[i - 1] and e9[i] > e20[i]
            else:
                assert e9[i - 1] >= e20[i - 1] and e9[i] < e20[i]


def test_breakout_requires_close_beyond_level(found):
    for x, su in found:
        if su.code == "B2" and su.state == stg.CONFIRMADA:
            assert x.s["close"][x.i] > su.level + 0.1 * x.atr * 0.999


def test_counter_trend_penalty(found):
    x, su = next((x, su) for x, su in found if su.direction == "SELL" and stg.plan(x, su))
    pl = stg.plan(x, su)
    sc = scoring.score(x, su, pl)
    assert sc["counter_trend"] is True  # contexto ALCISTA, señal SELL


# ---------------- máquina de estados ----------------
def cand(direction="BUY", state="CONFIRMADA", **kw):
    buy = direction == "BUY"
    base = dict(base_key=f"X|B1|M15|{direction}|L1", symbol="X", strategy_code="B1", strategy_name="t",
                strategy_version=1, direction=direction, timeframe="M15", style="intraday", counter_trend=False,
                state=state, setup_bar_time=0, trigger_price=100.0,
                entry=100.0, entry_low=99.9, entry_high=100.1,
                stop_loss=99.0 if buy else 101.0, tp1=101.0 if buy else 99.0, tp2=102.0 if buy else 98.0,
                tp3=103.0 if buy else 97.0, rr1=1, rr2=2, rr3=3, risk=1.0,
                entry_side="ASK" if buy else "BID", exit_side="BID" if buy else "ASK",
                score=50, score_breakdown=[], reasons=[], confirm_conditions=[],
                invalidation={"price": 99.5 if buy else 100.5, "desc": "x"}, warnings=[], expiry_bars=3,
                cooldown_ms=60_000, near_dist=0.5, symbol_demo=False)
    base.update(kw)
    return base


def mgr():
    return SignalManager(SignalRepo(":memory:"))


def states(m, sid):
    return [(e["state"], e["price_side"]) for e in m.repo.events(sid)]


def test_buy_lifecycle_bid_ask():
    m = mgr()
    s = m.upsert(cand(), 1)
    m.on_tick("X", 100.5, 100.6, 2)          # ASK fuera de zona
    assert s["state"] == "CONFIRMADA"
    m.on_tick("X", 99.95, 100.05, 3)          # ASK en zona → entrada
    m.on_tick("X", 101.2, 101.3, 4)           # BID ≥ TP1
    m.on_tick("X", 102.1, 102.2, 5)           # BID ≥ TP2
    m.on_tick("X", 98.9, 99.0, 6)             # BID ≤ SL
    assert states(m, s["id"]) == [("CONFIRMADA", "BID"), ("ENTRADA_ALCANZADA", "ASK"), ("TP1_ALCANZADO", "BID"),
                                  ("TP2_ALCANZADO", "BID"), ("SL_ALCANZADO", "BID")]
    sig = m.repo.get(s["id"])
    assert sig["outcome"] == "tp2" and sig["mfe"] >= 2.0 and sig["id"] not in m.active
    times = [e["event_time"] for e in m.repo.events(s["id"])]
    assert times == sorted(times)


def test_sell_uses_ask_for_exits_and_jumps_multiple_tps():
    m = mgr()
    s = m.upsert(cand("SELL"), 1)
    m.on_tick("X", 100.0, 100.05, 2)           # BID en zona → entrada
    m.on_tick("X", 96.5, 96.9, 3)              # ASK ≤ TP3 (salta TP1,TP2,TP3)
    assert [x[0] for x in states(m, s["id"])] == ["CONFIRMADA", "ENTRADA_ALCANZADA", "TP1_ALCANZADO",
                                                   "TP2_ALCANZADO", "TP3_ALCANZADO"]
    assert states(m, s["id"])[-1][1] == "ASK"


def test_sl_before_entry_invalidates():
    m = mgr()
    s = m.upsert(cand(), 1)
    m.on_tick("X", 98.9, 99.0, 2)
    assert m.repo.get(s["id"])["state"] == "INVALIDADA"


def test_close_invalidation_and_expiry():
    m = mgr()
    s = m.upsert(cand(state="ESPERANDO_CIERRE"), 1)
    m.on_bar_close("X", "M15", {"close": 99.4}, 2)
    assert m.repo.get(s["id"])["state"] == "INVALIDADA"
    m2 = mgr()
    s2 = m2.upsert(cand(state="VIGILANDO", base_key="k2"), 1)
    for t in range(3):
        m2.on_bar_close("X", "M15", {"close": 100.3}, 10 + t)
    assert m2.repo.get(s2["id"])["state"] == "EXPIRADA"


def test_dedup_upgrade_and_cooldown():
    m = mgr()
    a = m.upsert(cand(state="ESPERANDO_CIERRE"), 1)
    b = m.upsert(cand(state="ESPERANDO_CIERRE"), 2)
    assert a["id"] == b["id"] and len(m.repo.events(a["id"])) == 1
    m.upsert(cand(state="CONFIRMADA"), 3)
    assert [x[0] for x in states(m, a["id"])] == ["ESPERANDO_CIERRE", "CONFIRMADA"]
    m.upsert(cand(state="VIGILANDO"), 4)                      # retroceso de estado: ignorado
    assert m.repo.get(a["id"])["state"] == "CONFIRMADA"
    m.on_tick("X", 98.0, 98.1, 5)                              # invalida
    assert m.upsert(cand(), 6) is None                         # dentro del cooldown
    assert m.upsert(cand(), 6 + 60_000) is not None            # después: nueva señal


def test_approaching():
    m = mgr()
    s = m.upsert(cand(state="VIGILANDO", entry=101.0, entry_low=100.9, entry_high=101.1), 1)
    m.on_tick("X", 100.3, 100.4, 2)
    assert s["state"] == "VIGILANDO"
    m.on_tick("X", 100.55, 100.6, 3)
    assert s["state"] == "ACERCANDOSE"
