"""Primitivas de estructura (ver docs/ESTRATEGIAS.md §1). Solo velas cerradas."""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np


@dataclass
class Pivot:
    index: int
    time: int          # time_utc de la barra del pivot
    price: float
    kind: str          # "high" | "low"
    confirmed_index: int
    label: str = ""    # HH/LH/EQH o HL/LL/EQL (vs pivot anterior del mismo tipo)

    def dict(self):
        return asdict(self)


def pivots(times, high, low, k: int = 3, atr=None, eps_atr: float = 0.1) -> list[Pivot]:
    """Fractal de k barras: estricto a la izquierda, >= a la derecha (máximos iguales: cuenta el primero). Confirmado en i+k."""
    h, l = np.asarray(high, float), np.asarray(low, float)
    n = len(h)
    out: list[Pivot] = []
    for i in range(k, n - k):
        left_h, right_h = h[i - k:i], h[i + 1:i + k + 1]
        if h[i] > left_h.max() and h[i] >= right_h.max():
            out.append(Pivot(i, int(times[i]), float(h[i]), "high", i + k))
        left_l, right_l = l[i - k:i], l[i + 1:i + k + 1]
        if l[i] < left_l.min() and l[i] <= right_l.min():
            out.append(Pivot(i, int(times[i]), float(l[i]), "low", i + k))
    last = {"high": None, "low": None}
    for p in out:
        prev = last[p.kind]
        if prev is not None:
            eps = eps_atr * float(atr[p.index]) if atr is not None and np.isfinite(atr[p.index]) else 0.0
            if p.price > prev.price + eps:
                p.label = "HH" if p.kind == "high" else "HL"
            elif p.price < prev.price - eps:
                p.label = "LH" if p.kind == "high" else "LL"
            else:
                p.label = "EQH" if p.kind == "high" else "EQL"
        last[p.kind] = p
    return out


def last_of(ps: list[Pivot], kind: str, nth: int = 1) -> Pivot | None:
    sel = [p for p in ps if p.kind == kind]
    return sel[-nth] if len(sel) >= nth else None


def last_impulse(ps: list[Pivot]) -> tuple[Pivot, Pivot, bool] | None:
    """Último tramo entre un pivot bajo y uno alto. Devuelve (low, high, up)."""
    lo, hi = last_of(ps, "low"), last_of(ps, "high")
    if lo is None or hi is None:
        return None
    return lo, hi, lo.index < hi.index


# ---------------------------------------------------------------------------
# Fase 4: niveles, patrones y eventos de estructura (docs/ESTRATEGIAS.md §1)
# ---------------------------------------------------------------------------
@dataclass
class Level:
    price: float
    kind: str           # "support" | "resistance" (relativo al cierre actual)
    touches: int
    strength: float
    last_index: int

    def dict(self):
        return asdict(self)


def confirmed_before(ps: list[Pivot], i: int) -> list[Pivot]:
    """Pivots ya confirmados ANTES de la barra i (sin mirar el futuro)."""
    return [p for p in ps if p.confirmed_index <= i - 1]


def sr_levels(ps: list[Pivot], atr_last: float, close_last: float, i_last: int,
              tol_atr: float = 0.25, recent: int = 100) -> list[Level]:
    if not ps or not np.isfinite(atr_last) or atr_last <= 0:
        return []
    tol = tol_atr * atr_last
    pts = sorted(ps, key=lambda p: p.price)
    clusters: list[list[Pivot]] = [[pts[0]]]
    ssum = pts[0].price
    for p in pts[1:]:
        cl = clusters[-1]
        if p.price - ssum / len(cl) <= tol:
            cl.append(p)
            ssum += p.price
        else:
            clusters.append([p])
            ssum = p.price
    out = []
    for cl in clusters:
        if len(cl) < 2:
            continue
        price = sum(x.price for x in cl) / len(cl)
        rec = sum(1 for x in cl if x.index >= i_last - recent)
        out.append(Level(price, "support" if price < close_last else "resistance", len(cl),
                         len(cl) + 0.5 * rec, max(x.index for x in cl)))
    return out


def nearest(levels: list[Level], price: float, kind: str) -> Level | None:
    sel = [lv for lv in levels if lv.kind == kind]
    if not sel:
        return None
    return min(sel, key=lambda lv: abs(lv.price - price))


def range_box(h, l, atr, adx, i: int, n: int = 20, max_atr: float = 3.0, adx_max: float = 20.0) -> dict | None:
    if i < n or not np.isfinite(atr[i]) or not np.isfinite(adx[i]):
        return None
    top, bot = float(np.max(h[i - n + 1:i + 1])), float(np.min(l[i - n + 1:i + 1]))
    if top - bot <= max_atr * atr[i] and adx[i] < adx_max:
        return {"top": top, "bottom": bot, "bars": n}
    return None


def candle(o, h, l, c, atr, i: int) -> dict[str, bool]:
    body, rng = abs(c[i] - o[i]), h[i] - l[i]
    up, dn = h[i] - max(o[i], c[i]), min(o[i], c[i]) - l[i]
    big = np.isfinite(atr[i]) and rng >= 0.5 * atr[i]
    f = {
        "doji": rng > 0 and body <= 0.1 * rng,
        "hammer": bool(big and dn >= 2 * body and up <= max(0.3 * body, 0.1 * rng)),
        "shooting_star": bool(big and up >= 2 * body and dn <= max(0.3 * body, 0.1 * rng)),
        "bull_engulfing": False, "bear_engulfing": False, "inside": False,
        "body_ratio": float(body / rng) if rng > 0 else 0.0,
    }
    if i >= 1:
        pb = abs(c[i - 1] - o[i - 1])
        f["bull_engulfing"] = bool(c[i - 1] < o[i - 1] and c[i] > o[i] and o[i] <= c[i - 1]
                                   and c[i] >= o[i - 1] and body >= 1.2 * pb)
        f["bear_engulfing"] = bool(c[i - 1] > o[i - 1] and c[i] < o[i] and o[i] >= c[i - 1]
                                   and c[i] <= o[i - 1] and body >= 1.2 * pb)
        f["inside"] = bool(h[i] < h[i - 1] and l[i] > l[i - 1])
    f["bull_rejection"] = f["hammer"] or f["bull_engulfing"]
    f["bear_rejection"] = f["shooting_star"] or f["bear_engulfing"]
    return f


def structure_bias(ps: list[Pivot]) -> str:
    h, l = last_of(ps, "high"), last_of(ps, "low")
    if not h or not l:
        return "none"
    if h.label == "HH" and l.label == "HL":
        return "bull"
    if h.label == "LH" and l.label == "LL":
        return "bear"
    return "mixed"


def break_events(ps: list[Pivot], c, i: int) -> dict:
    """BOS/CHoCH producidos por el cierre de la barra i (primer cruce)."""
    prior = confirmed_before(ps, i)
    out = {"bos_bull": False, "bos_bear": False, "choch_bull": False, "choch_bear": False,
           "level_up": None, "level_dn": None}
    if i < 1 or not prior:
        return out
    bias = structure_bias(prior)
    ph, pl = last_of(prior, "high"), last_of(prior, "low")
    if ph and c[i] > ph.price >= c[i - 1]:
        out["level_up"] = ph.price
        out["bos_bull"] = bias == "bull"
        out["choch_bull"] = bias == "bear" and ph.label == "LH"
    if pl and c[i] < pl.price <= c[i - 1]:
        out["level_dn"] = pl.price
        out["bos_bear"] = bias == "bear"
        out["choch_bear"] = bias == "bull" and pl.label == "HL"
    return out


def recent_break(ps, c, i: int, lookback: int, key: str) -> int | None:
    for j in range(i, max(i - lookback, 0), -1):
        if break_events(ps, c, j)[key]:
            return j
    return None


def divergence(ps: list[Pivot], rsi, i: int, min_sep: int = 5, max_sep: int = 60,
               recent: int = 10, rsi_gap: float = 2.0) -> dict:
    """Divergencias regulares en los dos últimos pivots confirmados (<= i)."""
    prior = [p for p in ps if p.confirmed_index <= i]
    out = {"bull": None, "bear": None}
    lows = [p for p in prior if p.kind == "low"]
    highs = [p for p in prior if p.kind == "high"]
    if len(lows) >= 2:
        a, b = lows[-2], lows[-1]
        if (min_sep <= b.index - a.index <= max_sep and b.price < a.price and i - b.confirmed_index <= recent
                and np.isfinite(rsi[a.index]) and np.isfinite(rsi[b.index]) and rsi[b.index] > rsi[a.index] + rsi_gap):
            out["bull"] = {"p1": a.dict(), "p2": b.dict(), "rsi1": float(rsi[a.index]), "rsi2": float(rsi[b.index])}
    if len(highs) >= 2:
        a, b = highs[-2], highs[-1]
        if (min_sep <= b.index - a.index <= max_sep and b.price > a.price and i - b.confirmed_index <= recent
                and np.isfinite(rsi[a.index]) and np.isfinite(rsi[b.index]) and rsi[b.index] < rsi[a.index] - rsi_gap):
            out["bear"] = {"p1": a.dict(), "p2": b.dict(), "rsi1": float(rsi[a.index]), "rsi2": float(rsi[b.index])}
    return out


def fvgs(h, l, atr, times, i: int, lookback: int = 60, min_atr: float = 0.2) -> list[dict]:
    """Fair Value Gaps de 3 velas no mitigados (inferencia técnica)."""
    out = []
    for t in range(max(2, i - lookback), i + 1):
        a = atr[t] if np.isfinite(atr[t]) else 0
        if a <= 0:
            continue
        if l[t] > h[t - 2] and l[t] - h[t - 2] >= min_atr * a:
            mitigated = bool(np.any(l[t + 1:i + 1] <= h[t - 2]))
            if not mitigated:
                out.append({"kind": "bull", "top": float(l[t]), "bottom": float(h[t - 2]), "time": int(times[t])})
        if h[t] < l[t - 2] and l[t - 2] - h[t] >= min_atr * a:
            mitigated = bool(np.any(h[t + 1:i + 1] >= l[t - 2]))
            if not mitigated:
                out.append({"kind": "bear", "top": float(l[t - 2]), "bottom": float(h[t]), "time": int(times[t])})
    return out


def order_blocks(o, h, l, c, atr, times, ps, i: int, lookback: int = 60, impulse_atr: float = 1.5) -> list[dict]:
    """Última vela contraria antes de un impulso >= 1.5 ATR en <= 3 barras que rompe un pivot (inferencia)."""
    out = []
    for j in range(max(4, i - lookback), i + 1):
        ev = break_events(ps, c, j)
        if not (ev["level_up"] or ev["level_dn"]) or not np.isfinite(atr[j]):
            continue
        up = ev["level_up"] is not None
        for k in range(j - 1, max(j - 4, 0), -1):
            bear_candle, bull_candle = c[k] < o[k], c[k] > o[k]
            if (up and bear_candle) or (not up and bull_candle):
                imp = (max(h[k + 1:j + 1]) - l[k]) if up else (h[k] - min(l[k + 1:j + 1]))
                if imp >= impulse_atr * atr[j]:
                    out.append({"kind": "bull" if up else "bear", "top": float(o[k] if up else h[k]),
                                "bottom": float(l[k] if up else o[k]), "time": int(times[k])})
                break
    return out[-5:]


def double_patterns(ps: list[Pivot], atr, l, h, c, i: int, tol_atr: float = 0.3, min_sep: int = 5,
                    depth_atr: float = 1.0) -> dict:
    prior = [p for p in ps if p.confirmed_index <= i]
    out = {"double_top": None, "double_bottom": None}
    hs = [p for p in prior if p.kind == "high"]
    ls = [p for p in prior if p.kind == "low"]
    a_ = atr[i] if np.isfinite(atr[i]) else 0
    if len(hs) >= 2 and a_ > 0:
        p1, p2 = hs[-2], hs[-1]
        if abs(p1.price - p2.price) <= tol_atr * a_ and p2.index - p1.index >= min_sep:
            valley = float(np.min(l[p1.index:p2.index + 1]))
            if min(p1.price, p2.price) - valley >= depth_atr * a_:
                out["double_top"] = {"p1": p1.price, "p2": p2.price, "neckline": valley, "confirmed": bool(c[i] < valley)}
    if len(ls) >= 2 and a_ > 0:
        p1, p2 = ls[-2], ls[-1]
        if abs(p1.price - p2.price) <= tol_atr * a_ and p2.index - p1.index >= min_sep:
            peak = float(np.max(h[p1.index:p2.index + 1]))
            if peak - max(p1.price, p2.price) >= depth_atr * a_:
                out["double_bottom"] = {"p1": p1.price, "p2": p2.price, "neckline": peak, "confirmed": bool(c[i] > peak)}
    return out


def sweep(ps: list[Pivot], h, l, c, atr, i: int, min_atr: float = 0.1) -> dict:
    prior = confirmed_before(ps, i)
    ph, pl = last_of(prior, "high"), last_of(prior, "low")
    a_ = atr[i] if np.isfinite(atr[i]) else 0
    return {
        "high": bool(ph and h[i] >= ph.price + min_atr * a_ and c[i] < ph.price),
        "low": bool(pl and l[i] <= pl.price - min_atr * a_ and c[i] > pl.price),
        "high_level": ph.price if ph else None, "low_level": pl.price if pl else None,
    }


def liquidity_zones(ps: list[Pivot], h, l, atr_last: float, i: int, tol_atr: float = 0.1) -> list[dict]:
    """>= 2 pivots 'iguales' (<= 0.1 ATR) aún no barridos (inferencia)."""
    out = []
    for kind in ("high", "low"):
        sel = [p for p in ps if p.kind == kind and p.confirmed_index <= i][-12:]
        for a_idx in range(len(sel)):
            for b_idx in range(a_idx + 1, len(sel)):
                a, b = sel[a_idx], sel[b_idx]
                if abs(a.price - b.price) <= tol_atr * atr_last:
                    lvl = max(a.price, b.price) if kind == "high" else min(a.price, b.price)
                    after = h[b.index + 1:i + 1] if kind == "high" else l[b.index + 1:i + 1]
                    swept = bool(np.any(after > lvl)) if kind == "high" else bool(np.any(after < lvl))
                    if not swept:
                        out.append({"kind": "buy_side" if kind == "high" else "sell_side", "price": float(lvl)})
    return out
