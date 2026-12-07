"""Tests con SERIES SINTÉTICAS (no son datos de mercado)."""
import math
import random

import numpy as np
import pytest

from services.core import indicators as ind
from services.core import mtf
from services.core.structure import pivots

rng = random.Random(1)
N = 600
CLOSE = [100.0]
for _ in range(N - 1):
    CLOSE.append(CLOSE[-1] * (1 + rng.gauss(0, 0.01)))
OPEN = [CLOSE[0]] + CLOSE[:-1]
HIGH = [max(o, c) * (1 + abs(rng.gauss(0, 0.003))) for o, c in zip(OPEN, CLOSE)]
LOW = [min(o, c) * (1 - abs(rng.gauss(0, 0.003))) for o, c in zip(OPEN, CLOSE)]
VOL = [rng.randint(1, 100) for _ in range(N)]


# ---------- referencias ingenuas independientes ----------
def ref_ema(x, n):
    a, out, prev = 2 / (n + 1), [], None
    for v in x:
        prev = v if prev is None else v * a + prev * (1 - a)
        out.append(prev)
    return [None] * (n - 1) + out[n - 1:]


def ref_rsi(c, n):
    gains = [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    losses = [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out = [None] * n + [100 - 100 / (1 + ag / al)]
    for g, l in zip(gains[n:], losses[n:]):
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
        out.append(100 - 100 / (1 + ag / al))
    return out


def ref_atr_sma(h, l, c, n):
    tr = [h[0] - l[0]] + [max(h[i], c[i - 1]) - min(l[i], c[i - 1]) for i in range(1, len(c))]
    return [None] * n + [sum(tr[i - n + 1:i + 1]) / n for i in range(n, len(c))]


def close_lists(a, b, tol=1e-9):
    assert len(a) == len(b)
    for x, y in zip(a, b):
        if y is None:
            assert not np.isfinite(x)
        else:
            assert x == pytest.approx(y, rel=tol)


def test_ema_matches_reference():
    for n in (9, 20, 200):
        close_lists(ind.ema(CLOSE, n), ref_ema(CLOSE, n))


def test_rsi_matches_reference_and_bounds():
    r = ind.rsi(CLOSE, 14)
    close_lists(r, ref_rsi(CLOSE, 14))
    v = r[np.isfinite(r)]
    assert ((v >= 0) & (v <= 100)).all()


def test_rsi_all_gains_is_100():
    assert ind.rsi(list(range(1, 40)), 14)[-1] == 100


def test_atr_sma_matches_reference():
    close_lists(ind.atr(HIGH, LOW, CLOSE, 14, "sma"), ref_atr_sma(HIGH, LOW, CLOSE, 14))


def test_bollinger_population_std():
    b = ind.bollinger(CLOSE, 20, 2)
    w = np.array(CLOSE[-20:])
    assert b["upper"][-1] == pytest.approx(w.mean() + 2 * w.std(ddof=0))


def test_macd_relationship():
    m = ind.macd(CLOSE, 12, 26, 9, "sma")
    i = N - 1
    assert m["hist"][i] == pytest.approx(m["macd"][i] - m["signal"][i])
    assert m["signal"][i] == pytest.approx(np.mean(m["macd"][i - 8:i + 1]))
    assert not np.isfinite(m["macd"][24]) and np.isfinite(m["macd"][25])


def test_adx_bounds():
    a = ind.adx(HIGH, LOW, CLOSE, 14)
    for k in ("adx", "pdi", "ndi"):
        v = a[k][np.isfinite(a[k])]
        assert len(v) > 0 and ((v >= 0) & (v <= 100)).all()


def test_vwap_resets_each_day():
    t = [0, 60, 86400, 86460]
    v = ind.vwap(t, [2, 4, 10, 20], [2, 4, 10, 20], [2, 4, 10, 20], [1, 1, 1, 3])
    assert list(v) == [2, 3, 10, pytest.approx(17.5)]


def test_fibonacci_levels():
    f = ind.fibonacci(100, 200, up=True)
    assert f["0.618"] == pytest.approx(138.2) and f["ext 1.618"] == pytest.approx(261.8)
    f = ind.fibonacci(100, 200, up=False)
    assert f["0.618"] == pytest.approx(161.8)


@pytest.mark.parametrize("fn", [
    lambda c, h, l: ind.ema(c, 50),
    lambda c, h, l: ind.rsi(c, 14),
    lambda c, h, l: ind.atr(h, l, c, 14, "wilder"),
    lambda c, h, l: ind.adx(h, l, c, 14)["adx"],
    lambda c, h, l: ind.macd(c, 12, 26, 9, "ema")["signal"],
    lambda c, h, l: ind.bollinger(c, 20, 2)["lower"],
])
def test_no_lookahead(fn):
    """El valor en i no cambia al añadir barras futuras."""
    full = fn(CLOSE, HIGH, LOW)
    part = fn(CLOSE[:400], HIGH[:400], LOW[:400])
    np.testing.assert_allclose(full[:400], part, equal_nan=True)


def test_pivots_confirmed_only_after_k():
    h = [1, 2, 3, 9, 3, 2, 1, 2]
    l = [x - 1 for x in h]
    ps = pivots(list(range(8)), h, l, k=3)
    hi = [p for p in ps if p.kind == "high"]
    assert hi[0].index == 3 and hi[0].confirmed_index == 6
    assert pivots(list(range(6)), h[:6], l[:6], k=3) == []  # aún no confirmado


def _candles(closes, step=300):
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append({"time_utc": i * step, "server_time": i * step, "open": o, "high": max(o, c) + 0.3,
                    "low": min(o, c) - 0.3, "close": c, "tick_volume": 10, "is_closed": True})
    return out


def test_classify_trends():
    up = [100 + 0.5 * i + 12 * math.sin(i / 5) for i in range(400)]
    down = [400 - 0.5 * i - 12 * math.sin(i / 5) for i in range(400)]
    flat = [100 + 2 * math.sin(i / 3) for i in range(400)]
    p = mtf.Params()
    assert mtf.classify(_candles(up), p)["trend"] == "ALCISTA"
    assert mtf.classify(_candles(down), p)["trend"] == "BAJISTA"
    r = mtf.classify(_candles(flat), p)
    assert r["trend"] in ("LATERAL", "TRANSICION") and r["checks"]
    assert mtf.classify(_candles(up[:100]), p)["trend"] == "INSUFICIENTE"


def test_summary():
    assert mtf.summarize({"H4": {"trend": "ALCISTA"}, "H1": {"trend": "ALCISTA"}})["principal"] == "ALCISTA"
    assert mtf.summarize({"H4": {"trend": "ALCISTA"}, "H1": {"trend": "BAJISTA"}})["principal"] == "CONFLICTO"
