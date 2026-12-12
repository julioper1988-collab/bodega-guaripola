"""Cálculo de indicadores por serie y clasificación de tendencia por temporalidad."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import indicators as ind
from .structure import last_impulse, last_of, pivots

EMA_PERIODS = (9, 20, 50, 100, 200)
TREND_TFS = ("H4", "H1", "M30", "M15", "M5", "M1", "D1")
ROLE = {"D1": "contexto", "H4": "tendencia principal", "H1": "tendencia principal",
        "M30": "oportunidades", "M15": "oportunidades", "M5": "confirmación", "M1": "precisión"}


@dataclass
class Params:
    rsi_n: int = 14
    atr_n: int = 14
    atr_method: str = "sma"
    adx_n: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    macd_signal_method: str = "sma"
    bb_n: int = 20
    bb_k: float = 2.0
    pivot_k: int = 3
    slope_lookback: int = 5
    adx_trend: float = 20.0
    slope_trend: float = 0.1
    slope_flat: float = 0.05


def compute(candles: list[dict], p: Params) -> dict[str, np.ndarray]:
    t = np.array([c["time_utc"] for c in candles], dtype=np.int64)
    st = np.array([c["server_time"] for c in candles], dtype=np.int64)
    o = np.array([c["open"] for c in candles], float)
    h = np.array([c["high"] for c in candles], float)
    l = np.array([c["low"] for c in candles], float)
    c = np.array([c_["close"] for c_ in candles], float)
    v = np.array([c_["tick_volume"] for c_ in candles], float)
    out: dict[str, np.ndarray] = {"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v}
    for n in EMA_PERIODS:
        out[f"ema{n}"] = ind.ema(c, n)
    out["rsi"] = ind.rsi(c, p.rsi_n)
    out["atr"] = ind.atr(h, l, c, p.atr_n, p.atr_method)
    out.update(ind.adx(h, l, c, p.adx_n))
    m = ind.macd(c, p.macd_fast, p.macd_slow, p.macd_signal, p.macd_signal_method)
    out.update({"macd": m["macd"], "macd_signal": m["signal"], "macd_hist": m["hist"]})
    b = ind.bollinger(c, p.bb_n, p.bb_k)
    out.update({"bb_mid": b["mid"], "bb_upper": b["upper"], "bb_lower": b["lower"]})
    out["vwap"] = ind.vwap(st, h, l, c, v)
    return out


def _f(x) -> float | None:
    return None if x is None or not np.isfinite(x) else round(float(x), 6)


def trend_at(s: dict, ps: list, i: int, p: Params) -> dict:
    """Regla de tendencia en la barra i. `ps`: pivots confirmados hasta i (sin futuro)."""
    c, e50, e200, atr_ = s["close"][i], s["ema50"][i], s["ema200"][i], s["atr"][i]
    lb = p.slope_lookback
    slope = (e50 - s["ema50"][i - lb]) / atr_ if atr_ and np.isfinite(atr_) and atr_ > 0 else np.nan
    adx_ = s["adx"][i]
    ph, pl = last_of(ps, "high"), last_of(ps, "low")
    hl = (ph.label if ph else "", pl.label if pl else "")

    bull = {
        "C > EMA50 > EMA200": bool(c > e50 > e200),
        f"pendiente EMA50 > {p.slope_trend}": bool(slope > p.slope_trend),
        "último máximo HH y mínimo HL": hl == ("HH", "HL"),
        f"ADX ≥ {p.adx_trend}": bool(adx_ >= p.adx_trend),
    }
    bear = {
        "C < EMA50 < EMA200": bool(c < e50 < e200),
        f"pendiente EMA50 < -{p.slope_trend}": bool(slope < -p.slope_trend),
        "último máximo LH y mínimo LL": hl == ("LH", "LL"),
        f"ADX ≥ {p.adx_trend}": bool(adx_ >= p.adx_trend),
    }
    flat = {f"ADX < {p.adx_trend}": bool(adx_ < p.adx_trend),
            f"|pendiente EMA50| < {p.slope_flat}": bool(abs(slope) < p.slope_flat)}
    if all(bull.values()):
        trend, checks = "ALCISTA", bull
    elif all(bear.values()):
        trend, checks = "BAJISTA", bear
    elif all(flat.values()):
        trend, checks = "LATERAL", flat
    else:
        trend = "TRANSICION"
        # mostrar el lado con más condiciones cumplidas
        checks = bull if sum(bull.values()) >= sum(bear.values()) else bear
    lean = "alcista" if sum(bull.values()) > sum(bear.values()) else "bajista" if sum(bear.values()) > sum(bull.values()) else "neutral"
    return {"trend": trend, "checks": checks, "lean": lean, "slope": slope}


def classify(closed: list[dict], p: Params) -> dict:
    """Tendencia en la última vela CERRADA según docs/ESTRATEGIAS.md §1."""
    if len(closed) < 250:
        return {"trend": "INSUFICIENTE", "reason": f"{len(closed)} velas cerradas (< 250)"}
    s = compute(closed, p)
    i = len(closed) - 1
    ps = pivots(s["time"], s["high"], s["low"], p.pivot_k, s["atr"])
    r = trend_at(s, ps, i, p)
    trend, checks, lean, slope = r["trend"], r["checks"], r["lean"], r["slope"]
    c, atr_, adx_, pdi, ndi = s["close"][i], s["atr"][i], s["adx"][i], s["pdi"][i], s["ndi"][i]

    from .structure import sr_levels
    lv = sr_levels(ps, atr_, c, i) if np.isfinite(atr_) else []
    sup = sorted([x for x in lv if x.kind == "support"], key=lambda x: c - x.price)[:3]
    res = sorted([x for x in lv if x.kind == "resistance"], key=lambda x: x.price - c)[:3]
    levels = {"support": [{"price": _f(x.price), "touches": x.touches} for x in sup],
              "resistance": [{"price": _f(x.price), "touches": x.touches} for x in res]}
    imp = last_impulse(ps)
    fib = None
    if imp:
        lo, hi, up = imp
        fib = {"from": lo.dict() if up else hi.dict(), "to": hi.dict() if up else lo.dict(), "up": up,
               "levels": ind.fibonacci(lo.price, hi.price, up)}
    order = [n for n in (9, 20, 50) if np.isfinite(s[f"ema{n}"][i])]
    ema_vals = [s[f"ema{n}"][i] for n in order]
    ema_order = ("alcista" if all(a > b for a, b in zip(ema_vals, ema_vals[1:]))
                 else "bajista" if all(a < b for a, b in zip(ema_vals, ema_vals[1:])) else "mixto")
    return {
        "rejection": rejection(s, i, atr_),
        "last_break": last_break(s, ps, i),
        "trend": trend,
        "lean": lean,
        "checks": [{"cond": k, "ok": v} for k, v in checks.items()],
        "bar_time": int(s["time"][i]),
        "close": _f(c),
        "ema": {str(n): _f(s[f"ema{n}"][i]) for n in EMA_PERIODS},
        "ema_order_9_20_50": ema_order,
        "slope_ema50_atr": _f(slope),
        "rsi": _f(s["rsi"][i]),
        "atr": _f(atr_),
        "adx": _f(adx_), "pdi": _f(pdi), "ndi": _f(ndi),
        "macd": _f(s["macd"][i]), "macd_signal": _f(s["macd_signal"][i]),
        "last_pivots": [x.dict() for x in ps[-4:]],
        "fibonacci": fib,
        "levels": levels,
    }


def rejection(s: dict, i: int, atr_: float, look: int = 3) -> dict | None:
    """Vela con mecha larga (≥ 2× cuerpo y ≥ 0.5 ATR) en las últimas `look` velas cerradas."""
    if not np.isfinite(atr_) or atr_ <= 0:
        return None
    for k in range(look):
        j = i - k
        if j < 0:
            break
        o, h, l, c = s["open"][j], s["high"][j], s["low"][j], s["close"][j]
        body = max(abs(c - o), 1e-12)
        up, dn = h - max(o, c), min(o, c) - l
        for side, wick, price in (("bear", up, h), ("bull", dn, l)):
            if wick >= 2 * body and wick >= 0.5 * atr_ and wick >= (dn if side == "bear" else up):
                return {"side": side, "price": _f(price), "wick_atr": _f(wick / atr_), "bars_ago": k,
                        "time": int(s["time"][j])}
    return None


def last_break(s: dict, ps: list, i: int, look: int = 5) -> dict | None:
    """Cierre por encima del último máximo / por debajo del último mínimo en las últimas `look` velas."""
    ph, pl = last_of(ps, "high"), last_of(ps, "low")
    for k in range(look):
        j = i - k
        c = s["close"][j]
        if ph and j > ph.confirmed_index and c > ph.price:
            return {"dir": "up", "level": _f(ph.price), "bars_ago": k}
        if pl and j > pl.confirmed_index and c < pl.price:
            return {"dir": "down", "level": _f(pl.price), "bars_ago": k}
    return None


def summarize(per_tf: dict[str, dict]) -> dict:
    """Contexto intraday: H4+H1 = tendencia principal. No exige que todo coincida."""
    h4, h1 = per_tf.get("H4", {}).get("trend"), per_tf.get("H1", {}).get("trend")
    if h4 and h4 == h1 and h4 in ("ALCISTA", "BAJISTA"):
        main = h4
    elif h4 in ("ALCISTA", "BAJISTA") and h1 in ("ALCISTA", "BAJISTA") and h4 != h1:
        main = "CONFLICTO"
    elif "LATERAL" in (h4, h1) and not ({h4, h1} & {"ALCISTA", "BAJISTA"}):
        main = "LATERAL"
    else:
        main = "INDEFINIDA"
    return {"principal": main, "h4": h4, "h1": h1}
