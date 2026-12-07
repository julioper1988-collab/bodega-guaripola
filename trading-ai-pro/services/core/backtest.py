"""Backtesting (Fase 7) con la MISMA lógica de detección, planificación, puntuación y máquina de estados.

Garantías anti-lookahead:
- Indicadores recursivos/causales calculados una vez; en la barra i solo se usan valores [0..i].
- Pivots: solo los confirmados en <= i (confirmed_index = índice + k).
- Tendencias de contexto: última vela de la TF superior CERRADA antes del cierre de la vela i.
- La señal detectada al cierre de i se sigue desde la vela i+1.

Ejecución simulada (conservadora):
- Velas en BID. BUY entra en ASK (BID + spread) y sale en BID; SELL al revés.
- Recorrido intravela desfavorable primero: BUY O→L→H→C, SELL O→H→L→C (SL antes que TP).
- Deslizamiento en entrada y SL (no en TP, que es límite). Comisión ida y vuelta por lote.
- Salidas parciales TP1/TP2/TP3 según reparto; el resto sale en SL. Sin martingala.
Resultados HIPOTÉTICOS: no garantizan resultados futuros.
"""
from __future__ import annotations

import bisect
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field

import numpy as np

from services.mt5_gateway.timeframes import tf_seconds

from . import mtf
from . import strategies as stg
from . import structure as st
from .engine import CTX_TFS, SETUP_TFS, Engine, ctx_trend
from .scoring import CTX_TF_WEIGHTS
from .signals import FINAL, SignalManager, SignalRepo


@dataclass
class BTParams:
    style: str = "intraday"
    tf: str = "M15"
    spread_min_points: float = 0.0      # piso de spread (el spread de vela de MT5 suele ser el mínimo)
    slippage_points: float = 0.0
    commission_per_lot: float = 0.0     # ida y vuelta, moneda de la cuenta
    risk_usd: float = 100.0             # riesgo fijo por operación para métricas en $
    split: tuple = (0.5, 0.3, 0.2)
    min_score: float = 0.0
    strategies: list | None = None
    warmup: int = 500
    segments: tuple = (0.6, 0.2, 0.2)   # desarrollo / validación / fuera de muestra

    def validate(self) -> list[str]:
        e = []
        if self.style not in SETUP_TFS or self.tf not in SETUP_TFS[self.style]:
            e.append(f"tf {self.tf} no es de setup para {self.style}")
        if abs(sum(self.split) - 1) > 1e-6 or len(self.split) != 3:
            e.append("split debe sumar 1 (3 valores)")
        if abs(sum(self.segments) - 1) > 1e-6:
            e.append("segments debe sumar 1")
        if min(self.spread_min_points, self.slippage_points, self.commission_per_lot) < 0 or self.risk_usd <= 0:
            e.append("costos >= 0 y risk_usd > 0")
        return e


# ---------------------------------------------------------------------------
# Series y tendencias precalculadas
# ---------------------------------------------------------------------------
@dataclass
class Series:
    tf: str
    candles: list
    s: dict
    ps: list
    conf_idx: list = field(default_factory=list)   # confirmed_index de cada pivot (ordenado)
    close_t: np.ndarray | None = None              # instante de cierre (s, UTC)
    trend: list | None = None

    def pivots_upto(self, i: int) -> list:
        return self.ps[:bisect.bisect_right(self.conf_idx, i)]


def prepare(tf: str, candles: list[dict], mp: mtf.Params, with_trend: bool) -> Series:
    closed = [c for c in candles if c.get("is_closed", True)]
    s = mtf.compute(closed, mp)
    ps = st.pivots(s["time"], s["high"], s["low"], mp.pivot_k, s["atr"])
    ps.sort(key=lambda p: (p.confirmed_index, p.index))
    se = Series(tf, closed, s, ps, [p.confirmed_index for p in ps], s["time"] + tf_seconds(tf))
    if with_trend:
        se.trend = ["INSUFICIENTE"] * len(closed)
        for i in range(249, len(closed)):
            if np.isfinite(s["atr"][i]) and s["atr"][i] > 0:
                se.trend[i] = mtf.trend_at(s, se.pivots_upto(i), i, mp)["trend"]
    return se


def trend_at_time(se: Series, t_close: int) -> str:
    j = int(np.searchsorted(se.close_t, t_close, side="right")) - 1
    return se.trend[j] if j >= 0 else "INSUFICIENTE"


def ctx_at(sym: str, se: Series, i: int, style: str, ctx_trend_s: str, trends: dict, spread: float,
           sp: stg.StratParams, cache: dict | None = None) -> stg.Ctx | None:
    s = {k: v[:i + 1] for k, v in se.s.items()}
    a = s["atr"][i]
    if not np.isfinite(a) or a <= 0:
        return None
    ps = se.pivots_upto(i)
    levels = st.sr_levels(st.confirmed_before(ps, i + 1), a, s["close"][i], i)
    rng = st.range_box(s["high"], s["low"], s["atr"], s["adx"], i)
    return stg.Ctx(sym, se.tf, style, s, ps, levels, rng, ctx_trend_s, trends.get(se.tf, "?"), trends, spread, i, sp,
                   cache if cache is not None else {})


# ---------------------------------------------------------------------------
# Resultado de una señal en R (compartido con estadísticas en vivo)
# ---------------------------------------------------------------------------
def result_r(sig: dict, split=(0.5, 0.3, 0.2), slip: float = 0.0, commission_r: float = 0.0,
             mark: float | None = None) -> float | None:
    """R hipotético de una señal con entrada. None si no hubo entrada o sigue abierta sin `mark`."""
    if "entry_filled_price" not in sig:
        return None
    buy = sig["direction"] == "BUY"
    sign = 1 if buy else -1
    R = sig["risk"]
    e = sig["entry_filled_price"] + sign * slip
    best = int(sig.get("best_tp") or 0)
    r = sum(split[k - 1] * sign * (sig[f"tp{k}"] - e) / R for k in range(1, best + 1))
    rest = sum(split[best:])
    if rest > 1e-12:
        if sig["state"] == "SL_ALCANZADO":
            r += rest * sign * (sig["stop_loss"] - sign * slip - e) / R
        elif mark is not None:
            r += rest * sign * (mark - e) / R
        else:
            return None
    return round(r - commission_r, 4)


# ---------------------------------------------------------------------------
# Métricas
# ---------------------------------------------------------------------------
def metrics(trades: list[dict], risk_usd: float = 100.0) -> dict:
    rs = [t["r"] for t in trades]
    n = len(rs)
    if n == 0:
        return {"trades": 0}
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gp, gl = sum(wins), -sum(losses)
    eq = np.cumsum(rs)
    dd = float(np.max(np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:] - eq)) if n else 0.0
    mcl = cur = 0
    for r in rs:
        cur = cur + 1 if r <= 0 else 0
        mcl = max(mcl, cur)
    return {
        "trades": n, "win_rate": round(len(wins) / n, 4),
        "profit_factor": round(gp / gl, 3) if gl > 0 else None,
        "expectancy_r": round(float(np.mean(rs)), 4), "net_r": round(float(eq[-1]), 3),
        "net_usd": round(float(eq[-1]) * risk_usd, 2), "max_dd_r": round(dd, 3), "max_dd_usd": round(dd * risk_usd, 2),
        "avg_win_r": round(float(np.mean(wins)), 3) if wins else None,
        "avg_loss_r": round(float(np.mean(losses)), 3) if losses else None,
        "max_consec_losses": mcl,
    }


def group(trades: list[dict], key: str, risk_usd: float) -> dict:
    out: dict = {}
    for t in trades:
        out.setdefault(str(t[key]), []).append(t)
    return {k: metrics(v, risk_usd) for k, v in sorted(out.items())}


def report(trades: list[dict], risk_usd: float) -> dict:
    return {"total": metrics(trades, risk_usd),
            **{f"by_{k}": group(trades, k, risk_usd) for k in ("strategy", "direction", "hour", "condition", "tf")}}


# ---------------------------------------------------------------------------
# Simulación
# ---------------------------------------------------------------------------
def _path(o, h, l, c, buy: bool) -> list[float]:
    return [o, l, h, c] if buy else [o, h, l, c]


def _with_entry(path: list[float], zlo: float, zhi: float) -> list[float]:
    """Inserta el primer punto donde el recorrido entra en la zona de entrada [zlo, zhi] (en BID)."""
    out = [path[0]]
    for a, b in zip(path, path[1:]):
        if not (zlo <= a <= zhi) and min(a, b) <= zhi and max(a, b) >= zlo:
            out.append(zlo if a < zlo else zhi)
        out.append(b)
    return out


def run(symbol: str, setup: Series, ctx_series: dict[str, Series], spec: dict, bp: BTParams,
        sp: stg.StratParams | None = None, demo: bool = False) -> dict:
    sp = sp or stg.StratParams()
    point = float(spec.get("point") or 0.01)
    tick_size = float(spec.get("tick_size") or point)
    tick_value = float(spec.get("tick_value") or 0)
    slip = bp.slippage_points * point
    enabled = set(bp.strategies) if bp.strategies else None
    mgr = SignalManager(SignalRepo(":memory:"), clock=lambda: 0)
    eng = Engine(type("Src", (), {"demo": demo})(), None, mgr, [symbol], sp=sp)
    secs = tf_seconds(bp.tf)
    cs = setup.candles
    n = len(cs)
    start = max(bp.warmup, 250)
    if n - start < 50:
        raise ValueError(f"Datos insuficientes: {n} velas cerradas (mínimo {start + 50})")
    weights_tfs = list(CTX_TF_WEIGHTS[bp.style])
    funnel = {"detectadas": 0, "descartadas_filtro": 0, "bajo_score": 0}
    closed_sigs: list[dict] = []

    def spread_of(k: int) -> float:
        return max(float(cs[k].get("spread_points") or 0), bp.spread_min_points) * point

    def finalize():
        for sig in list(mgr.repo_closed):
            closed_sigs.append(sig)
        mgr.repo_closed.clear()

    mgr.repo_closed = []
    orig_event = mgr._event

    def _event(sig, state, t, price, side, **detail):
        orig_event(sig, state, t, price, side, **detail)
        if state in FINAL:
            mgr.repo_closed.append(sig)
    mgr._event = _event

    cache: dict = {}
    t0 = time.time()
    for i in range(start, n):
        if i % 200 == 0:
            for k in [k for k in cache if k[1] < i - 50]:
                del cache[k]
        bar = cs[i]
        t_open = int(bar["time_utc"]) * 1000
        t_close = (int(bar["time_utc"]) + secs) * 1000
        spr = spread_of(i)
        # 1) recorrido intravela para señales activas (detectadas en velas anteriores)
        for sig in list(mgr.active.values()):
            buy = sig["direction"] == "BUY"
            pts = _path(bar["open"], bar["high"], bar["low"], bar["close"], buy)
            if sig["state"] == "CONFIRMADA":
                off = spr if buy else 0.0
                pts = _with_entry(pts, sig["entry_low"] - off, sig["entry_high"] - off)
            for k, b in enumerate(pts):
                if sig["id"] not in mgr.active:
                    break
                mgr._tick_one(sig, b, b + spr, t_open + k)
        # 2) cierre de vela: invalidación / expiración
        mgr.on_bar_close(symbol, bp.tf, bar, t_close)
        finalize()
        # 3) detección al cierre de i
        trends = {tf: trend_at_time(se, t_close // 1000) for tf, se in ctx_series.items()}
        trends[bp.tf] = setup.trend[i] if setup.trend else trends.get(bp.tf, "?")
        for tf in weights_tfs:
            trends.setdefault(tf, "?")
        x = ctx_at(symbol, setup, i, bp.style, ctx_trend(trends, bp.style), trends, spr, sp, cache)
        if x is None:
            continue
        for su in stg.detect_all(x, enabled):
            funnel["detectadas"] += 1
            cand = eng.candidate(x, su, {tf: {"trend": v} for tf, v in trends.items()}, "OK", bar,
                                 {"bid": bar["close"], "ask": bar["close"] + spr})
            if cand is None:
                funnel["descartadas_filtro"] += 1
                continue
            if cand["score"] < bp.min_score:
                funnel["bajo_score"] += 1
                continue
            cand["bar_index"] = i
            mgr.upsert(cand, t_close)
    finalize()
    last_close = cs[-1]["close"]
    open_at_end = [s_ for s_ in mgr.active.values() if "entry_filled_price" in s_]

    # 4) resultados
    trades = []
    states: dict[str, int] = {}
    for sig in closed_sigs:
        states[sig["state"]] = states.get(sig["state"], 0) + 1
        comm_r = 0.0
        if bp.commission_per_lot and tick_value > 0:
            comm_r = bp.commission_per_lot * tick_size / (sig["risk"] * tick_value)
        r = result_r(sig, bp.split, slip, comm_r)
        if r is None:
            continue
        ti = sig["bar_index"]
        trades.append({
            "id": sig["id"], "strategy": sig["strategy_code"], "direction": sig["direction"], "tf": sig["timeframe"],
            "score": sig["score"], "condition": sig["context"]["ctx_trend"], "counter_trend": sig["counter_trend"],
            "hour": time.gmtime(sig["detected_at"] // 1000).tm_hour, "detected_at": sig["detected_at"],
            "entry_at": sig.get("entry_filled_at"), "closed_at": sig.get("closed_at"), "bar_index": ti,
            "entry": round(sig["entry_filled_price"], 6), "stop_loss": round(sig["stop_loss"], 6),
            "tp": [round(sig[f"tp{k}"], 6) for k in (1, 2, 3)], "best_tp": sig["best_tp"], "final": sig["state"],
            "r": r, "usd": round(r * bp.risk_usd, 2),
        })
    trades.sort(key=lambda t: t["entry_at"] or 0)
    # 5) segmentos cronológicos por índice de vela
    span = n - start
    b1 = start + int(span * bp.segments[0])
    b2 = b1 + int(span * bp.segments[1])
    seg = {"desarrollo": [t for t in trades if t["bar_index"] < b1],
           "validacion": [t for t in trades if b1 <= t["bar_index"] < b2],
           "fuera_de_muestra": [t for t in trades if t["bar_index"] >= b2]}
    bt = lambda k: int(cs[k]["time_utc"])  # noqa: E731
    return {
        "symbol": symbol, "params": {**asdict(bp), "strat": asdict(sp)}, "demo": demo,
        "period": {"from": bt(start), "to": bt(n - 1), "bars": span,
                   "segments": {"desarrollo": [bt(start), bt(b1 - 1)], "validacion": [bt(b1), bt(b2 - 1)],
                                "fuera_de_muestra": [bt(b2), bt(n - 1)]}},
        "funnel": {**funnel, "estados_finales": states, "con_entrada": len(trades),
                   "abiertas_al_final": len(open_at_end), "pendientes_al_final": len(mgr.active) - len(open_at_end)},
        "report": report(trades, bp.risk_usd),
        "segments": {k: metrics(v, bp.risk_usd) for k, v in seg.items()},
        "open_at_end_mark": [{"id": s_["id"], "strategy": s_["strategy_code"],
                              "r_mark": result_r(s_, bp.split, slip, 0.0, last_close)} for s_ in open_at_end],
        "trades": trades, "elapsed_s": round(time.time() - t0, 2),
        "notes": ["Resultados hipotéticos sobre datos históricos; no garantizan resultados futuros.",
                  "Recorrido intravela desfavorable primero (conservador).",
                  "Pesos/umbrales no optimizados: los segmentos sirven para comprobar estabilidad, no para ajustar sobre fuera de muestra."]
        + (["DEMO: datos ficticios, los resultados no tienen valor."] if demo else []),
    }


def run_from_candles(symbol: str, candles_by_tf: dict[str, list], spec: dict, bp: BTParams,
                     mp: mtf.Params | None = None, sp: stg.StratParams | None = None, demo: bool = False) -> dict:
    mp = mp or mtf.Params()
    setup = prepare(bp.tf, candles_by_tf[bp.tf], mp, with_trend=True)
    others = {tf: prepare(tf, c, mp, with_trend=True) for tf, c in candles_by_tf.items() if tf != bp.tf}
    return run(symbol, setup, others, spec, bp, sp, demo)


def needed_tfs(bp: BTParams) -> list[str]:
    return sorted({bp.tf, *CTX_TFS[bp.style], *CTX_TF_WEIGHTS[bp.style]})


# ---------------------------------------------------------------------------
# Persistencia de corridas
# ---------------------------------------------------------------------------
class BacktestRepo:
    SCHEMA = """create table if not exists backtest_runs (
      id text primary key, created_at integer not null, symbol text not null, data text not null)"""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.execute(self.SCHEMA)

    def save(self, res: dict) -> str:
        rid = str(uuid.uuid4())
        with self.lock, self.db:
            self.db.execute("insert into backtest_runs values (?,?,?,?)",
                            (rid, int(time.time() * 1000), res["symbol"], json.dumps(res)))
        return rid

    def list(self, limit: int = 20) -> list[dict]:
        rows = self.db.execute("select id, created_at, data from backtest_runs order by created_at desc limit ?",
                               (limit,)).fetchall()
        out = []
        for rid, ts, data in rows:
            d = json.loads(data)
            out.append({"id": rid, "created_at": ts, "symbol": d["symbol"], "params": d["params"], "demo": d["demo"],
                        "period": d["period"], "total": d["report"]["total"], "segments": d["segments"]})
        return out

    def get(self, rid: str) -> dict | None:
        r = self.db.execute("select data from backtest_runs where id=?", (rid,)).fetchone()
        return json.loads(r[0]) if r else None


# ---------------------------------------------------------------------------
# Estadísticas de señales en vivo (paper trading hipotético)
# ---------------------------------------------------------------------------
def live_report(sigs: list[dict], risk_usd: float = 100.0, split=(0.5, 0.3, 0.2)) -> dict:
    """Señales cerradas del motor en vivo. Fills al BID/ASK real del tick; sin deslizamiento ni comisión."""
    trades, states = [], {}
    for sg in sigs:
        states[sg["state"]] = states.get(sg["state"], 0) + 1
        if sg["state"] not in FINAL:
            continue
        r = result_r(sg, split)
        if r is None:
            continue
        trades.append({"strategy": sg["strategy_code"], "direction": sg["direction"], "tf": sg["timeframe"],
                       "condition": (sg.get("context") or {}).get("ctx_trend"), "score": sg.get("score"),
                       "hour": time.gmtime(sg["detected_at"] // 1000).tm_hour, "r": r,
                       "closed_at": sg.get("closed_at"), "demo": sg.get("demo", False)})
    trades.sort(key=lambda t: t["closed_at"] or 0)
    return {"states": states, "report": report(trades, risk_usd),
            "notes": ["Señales hipotéticas (paper trading): no son operaciones ejecutadas.",
                      "Fills al precio del tick; sin deslizamiento ni comisión."]}
