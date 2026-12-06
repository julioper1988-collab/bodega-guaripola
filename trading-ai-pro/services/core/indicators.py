"""Indicadores técnicos (funciones puras, causales: el valor en i usa solo datos <= i).

Convenciones elegidas para poder verificarse contra indicadores integrados de MT5:
- EMA: semilla = primer precio (igual que Moving Average de MT5). NaN en las primeras n-1 barras.
- RSI: Wilder, semilla = media simple de las primeras n variaciones (igual que RSI de MT5).
- ATR: method="sma" (igual que ATR de MT5) o "wilder".
- ADX/+DI/-DI: Wilder (igual que "ADX Wilder" de MT5).
- MACD: señal "sma" (igual que MACD de MT5) o "ema" (clásica).
- Bollinger: desviación estándar poblacional (igual que Bands de MT5).
Los valores dependen del historial inicial: usar >= ~1500 barras de calentamiento para EMA200.
"""
from __future__ import annotations

import numpy as np

NaN = np.nan


def _arr(x) -> np.ndarray:
    return np.asarray(x, dtype=float)


def _ema_raw(x: np.ndarray, n: int, start: int = 0) -> np.ndarray:
    out = np.full_like(x, NaN)
    if len(x) <= start:
        return out
    a = 2.0 / (n + 1)
    out[start] = x[start]
    for i in range(start + 1, len(x)):
        out[i] = x[i] * a + out[i - 1] * (1 - a)
    return out


def ema(x, n: int) -> np.ndarray:
    x = _arr(x)
    out = _ema_raw(x, n)
    out[: n - 1] = NaN
    return out


def sma(x, n: int, start: int = 0) -> np.ndarray:
    x = _arr(x)
    out = np.full_like(x, NaN)
    if len(x) - start < n:
        return out
    c = np.cumsum(np.insert(x[start:], 0, 0.0))
    out[start + n - 1:] = (c[n:] - c[:-n]) / n
    return out


def rma(x, n: int, start: int = 0) -> np.ndarray:
    """Media de Wilder. Semilla = SMA de x[start:start+n]."""
    x = _arr(x)
    out = np.full_like(x, NaN)
    if len(x) - start < n:
        return out
    seed = start + n - 1
    out[seed] = x[start:start + n].mean()
    for i in range(seed + 1, len(x)):
        out[i] = (out[i - 1] * (n - 1) + x[i]) / n
    return out


def rsi(close, n: int = 14) -> np.ndarray:
    c = _arr(close)
    out = np.full_like(c, NaN)
    if len(c) <= n:
        return out
    d = np.diff(c, prepend=c[0])
    g, lo = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
    ag, al = rma(g, n, start=1), rma(lo, n, start=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = 100 - 100 / (1 + ag / al)
    r = np.where(al == 0, np.where(ag == 0, 50.0, 100.0), r)
    out[n:] = r[n:]
    return out


def true_range(high, low, close) -> np.ndarray:
    h, l, c = _arr(high), _arr(low), _arr(close)
    pc = np.roll(c, 1)
    tr = np.maximum(h, pc) - np.minimum(l, pc)
    tr[0] = h[0] - l[0]
    return tr


def atr(high, low, close, n: int = 14, method: str = "sma") -> np.ndarray:
    tr = true_range(high, low, close)
    if method == "sma":
        out = sma(tr, n, start=1)
    elif method == "wilder":
        out = rma(tr, n, start=1)
    else:
        raise ValueError("method: sma|wilder")
    return out


def adx(high, low, close, n: int = 14) -> dict[str, np.ndarray]:
    h, l = _arr(high), _arr(low)
    up = np.diff(h, prepend=h[0])
    dn = -np.diff(l, prepend=l[0])
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = true_range(h, l, close)
    str_, sp, sn = rma(tr, n, 1), rma(pdm, n, 1), rma(ndm, n, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * sp / str_
        ndi = 100 * sn / str_
        dx = 100 * np.abs(pdi - ndi) / (pdi + ndi)
    dx = np.where((pdi + ndi) == 0, 0.0, dx)
    first = n  # primer DX válido
    a = rma(np.nan_to_num(dx), n, start=first)
    return {"adx": a, "pdi": pdi, "ndi": ndi}


def macd(close, fast: int = 12, slow: int = 26, signal: int = 9, signal_method: str = "sma") -> dict[str, np.ndarray]:
    c = _arr(close)
    m = _ema_raw(c, fast) - _ema_raw(c, slow)
    m[: slow - 1] = NaN
    start = slow - 1
    if signal_method == "sma":
        s = sma(np.nan_to_num(m), signal, start=start)
    elif signal_method == "ema":
        s = _ema_raw(np.nan_to_num(m), signal, start=start)
        s[: start + signal - 1] = NaN
    else:
        raise ValueError("signal_method: sma|ema")
    return {"macd": m, "signal": s, "hist": m - s}


def bollinger(close, n: int = 20, k: float = 2.0) -> dict[str, np.ndarray]:
    c = _arr(close)
    mid = sma(c, n)
    sd = np.full_like(c, NaN)
    if len(c) >= n:
        w = np.lib.stride_tricks.sliding_window_view(c, n)
        sd[n - 1:] = w.std(axis=1)  # poblacional (ddof=0)
    return {"mid": mid, "upper": mid + k * sd, "lower": mid - k * sd}


def vwap(server_time, high, low, close, volume, anchor_secs: int = 86400) -> np.ndarray:
    """VWAP anclado por sesión (día del servidor). Con tick_volume es APROXIMADO."""
    t = np.asarray(server_time, dtype=np.int64)
    tp = (_arr(high) + _arr(low) + _arr(close)) / 3
    v = _arr(volume)
    out = np.full_like(tp, NaN)
    pv = vv = 0.0
    prev = None
    for i in range(len(tp)):
        day = t[i] // anchor_secs
        if day != prev:
            pv = vv = 0.0
            prev = day
        pv += tp[i] * v[i]
        vv += v[i]
        out[i] = pv / vv if vv > 0 else NaN
    return out


FIB_RETR = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)
FIB_EXT = (1.272, 1.618)


def fibonacci(swing_low: float, swing_high: float, up: bool) -> dict[str, float]:
    """up=True: impulso de low→high (retrocesos medidos desde high hacia abajo)."""
    rng = swing_high - swing_low
    levels: dict[str, float] = {}
    for r in FIB_RETR:
        levels[f"{r:g}"] = swing_high - r * rng if up else swing_low + r * rng
    for e in FIB_EXT:
        levels[f"ext {e:g}"] = swing_low + e * rng if up else swing_high - e * rng
    return levels


def to_list(a: np.ndarray, digits: int = 6) -> list[float | None]:
    return [None if not np.isfinite(v) else round(float(v), digits) for v in a]
