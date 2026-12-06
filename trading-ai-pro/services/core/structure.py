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
