"""Puntuación de confluencia 0-100 (docs/ESTRATEGIAS.md §4). NO es una probabilidad de éxito.

Pesos iniciales sin validar: deben ajustarse por estrategia solo tras backtesting (Fase 7).
"""
from __future__ import annotations

import numpy as np

from . import structure as st
from .strategies import Ctx, Setup

WEIGHTS = {
    "mtf": 15, "ema": 10, "cross": 5, "adx": 8, "sr": 12, "close": 8, "retest": 7,
    "volume": 6, "volatility": 6, "spread": 5, "rr": 8, "structure": 6, "divergence": 4,
}
LABELS = {
    "mtf": "Tendencia multitemporal", "ema": "Posición/pendiente EMA", "cross": "Cruce EMA reciente",
    "adx": "Fuerza (ADX)", "sr": "Soporte/resistencia", "close": "Cierre de vela", "retest": "Retesteo",
    "volume": "Volumen (ticks)", "volatility": "Volatilidad", "spread": "Spread", "rr": "Riesgo/beneficio",
    "structure": "Estructura (BOS/CHoCH)", "divergence": "Divergencia",
}
CTX_TF_WEIGHTS = {"intraday": {"H4": 2, "H1": 2, "M30": 1, "M15": 1},
                  "scalping": {"H1": 2, "M15": 2, "M5": 1, "M1": 1}}
COUNTER_TREND_FACTOR = 0.8


def _clip(v: float) -> float:
    return float(min(max(v, 0.0), 1.0)) if np.isfinite(v) else 0.0


def score(x: Ctx, su: Setup, pl: dict) -> dict:
    s, i, a = x.s, x.i, x.atr
    buy = su.direction == "BUY"
    want = "ALCISTA" if buy else "BAJISTA"
    comp: dict[str, tuple[float, str]] = {}

    w = CTX_TF_WEIGHTS[x.style]
    al = sum(wt for tf, wt in w.items() if x.mtf_trends.get(tf) == want)
    comp["mtf"] = (al / sum(w.values()), f"{al}/{sum(w.values())} (ponderado) a favor")

    e9, e20, e50 = s["ema9"][i], s["ema20"][i], s["ema50"][i]
    slope = (e50 - s["ema50"][i - 5]) / a
    order = (e9 > e20 > e50) if buy else (e9 < e20 < e50)
    sl_ok = slope > 0.1 if buy else slope < -0.1
    comp["ema"] = (1.0 if order and sl_ok else 0.5 if order or sl_ok else 0.0,
                   f"orden 9/20/50 {'sí' if order else 'no'}, pendiente EMA50 {slope:+.2f} ATR")

    crossed = False
    for j in range(max(i - 4, 1), i + 1):
        if buy and s["ema9"][j - 1] <= s["ema20"][j - 1] and s["ema9"][j] > s["ema20"][j]:
            crossed = True
        if not buy and s["ema9"][j - 1] >= s["ema20"][j - 1] and s["ema9"][j] < s["ema20"][j]:
            crossed = True
    comp["cross"] = (1.0 if crossed else 0.0, "cruce a favor ≤5 velas" if crossed else "sin cruce reciente")

    adx = s["adx"][i]
    if su.flags.get("range"):
        comp["adx"] = (_clip((25 - adx) / 10), f"ADX {adx:.0f} (rango: menor es mejor)")
    else:
        comp["adx"] = (_clip((adx - 15) / 20), f"ADX {adx:.0f}")

    comp["sr"] = (_clip(su.level_strength / 4), f"fuerza del nivel {su.level_strength:.1f}" if su.level else "sin nivel")

    closed_ok = su.flags.get("trigger_closed") and su.flags.get("body_ratio", 0.5) >= 0.5
    comp["close"] = (1.0 if closed_ok else 0.5 if su.flags.get("trigger_closed") else 0.0,
                     "trigger en vela cerrada" if su.flags.get("trigger_closed") else "esperando cierre")

    comp["retest"] = (1.0 if su.flags.get("retest") else 0.0, "retesteo válido" if su.flags.get("retest") else "sin retesteo")

    v = s["volume"]
    vr = v[i] / np.mean(v[i - 20:i]) if i >= 20 and np.mean(v[i - 20:i]) > 0 else np.nan
    comp["volume"] = (_clip(vr - 0.8), f"vol/media20 = {vr:.2f}" if np.isfinite(vr) else "sin datos")

    atr_hist = s["atr"][max(i - 99, 0):i + 1]
    ratio = a / np.nanmean(atr_hist) if np.isfinite(np.nanmean(atr_hist)) else np.nan
    if 0.7 <= ratio <= 1.8:
        vol_c = 1.0
    else:
        vol_c = _clip(1 - (abs(ratio - (0.7 if ratio < 0.7 else 1.8)) / 0.7))
    comp["volatility"] = (vol_c, f"ATR/ATR medio100 = {ratio:.2f}")

    comp["spread"] = (_clip(1 - x.spread / (0.1 * a)), f"spread = {x.spread / a:.3f} ATR")
    comp["rr"] = (_clip((pl["rr2"] - 1) / 2), f"RR TP2 = {pl['rr2']:.2f}")

    br = st.recent_break(x.ps, s["close"], i, 10, "bos_bull" if buy else "bos_bear") is not None or \
        st.recent_break(x.ps, s["close"], i, 10, "choch_bull" if buy else "choch_bear") is not None
    comp["structure"] = (1.0 if br or su.flags.get("structure") else 0.0, "BOS/CHoCH a favor ≤10 velas" if br else "sin ruptura a favor")

    dv = su.flags.get("divergence") or bool(st.divergence(x.ps, s["rsi"], i, recent=20)["bull" if buy else "bear"])
    comp["divergence"] = (1.0 if dv else 0.0, "divergencia a favor" if dv else "sin divergencia")

    total = sum(WEIGHTS[k] * c for k, (c, _) in comp.items())
    counter = x.ctx_trend in ("ALCISTA", "BAJISTA") and x.ctx_trend != want
    if counter:
        total *= COUNTER_TREND_FACTOR
    breakdown = [{"key": k, "label": LABELS[k], "weight": WEIGHTS[k], "value": round(c, 2),
                  "points": round(WEIGHTS[k] * c, 1), "detail": d, "met": c >= 0.5} for k, (c, d) in comp.items()]
    return {"score": round(total, 1), "counter_trend": counter, "breakdown": breakdown,
            "note": "Confluencia técnica, no probabilidad. Pesos pendientes de validación por backtesting."}


def hard_filters(x: Ctx, pl: dict, rr_min: float, max_spread_atr: float = 0.25) -> list[str]:
    """Motivos de descarte (lista vacía = pasa)."""
    out = []
    if pl["rr2"] < rr_min:
        out.append(f"RR TP2 {pl['rr2']:.2f} < {rr_min}")
    if x.spread > max_spread_atr * x.atr:
        out.append(f"Spread {x.spread:.2f} > {max_spread_atr} ATR")
    return out
