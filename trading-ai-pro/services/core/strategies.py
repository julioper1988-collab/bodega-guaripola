"""Motor de estrategias (docs/ESTRATEGIAS.md §2-3). Funciones puras sobre velas CERRADAS.

Convenciones de precio:
- Velas en BID. Precio hipotético de entrada: BUY = ASK (BID + spread), SELL = BID.
- SL/TP de BUY se evalúan con BID; de SELL con ASK. Por eso los niveles de SELL se
  expresan en precio ASK (nivel BID + spread) y los de BUY en BID.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from . import indicators as ind
from . import mtf
from . import structure as st

STRATEGY_VERSION = 1

NAMES = {
    "B1": "Compra en soporte", "B2": "Compra por ruptura de resistencia", "B3": "Compra tras retesteo",
    "B4": "Compra por cruce alcista EMA 9/20", "B5": "Compra en retroceso a EMA", "B6": "Compra por reversión alcista (CHoCH)",
    "B7": "Compra por divergencia alcista", "B8": "Compra en piso de rango", "B9": "Compra en retroceso Fibonacci profundo",
    "S1": "Venta en resistencia", "S2": "Venta por ruptura de soporte", "S3": "Venta tras retesteo",
    "S4": "Venta por cruce bajista EMA 9/20", "S5": "Venta en retroceso a EMA", "S6": "Venta por reversión bajista (CHoCH)",
    "S7": "Venta por divergencia bajista", "S8": "Venta en techo de rango", "S9": "Venta tras falsa ruptura alcista",
}

# Estados (docs/ESTRATEGIAS.md §2)
VIGILANDO, ACERCANDOSE, ESPERANDO_CIERRE, ESPERANDO_RETEST = "VIGILANDO", "ACERCANDOSE", "ESPERANDO_CIERRE", "ESPERANDO_RETEST"
CONF_PARCIAL, CONFIRMADA = "CONFIRMACION_PARCIAL", "CONFIRMADA"


@dataclass
class StratParams:
    near_atr: float = 0.5          # distancia para "acercándose"
    level_touch_atr: float = 0.25
    break_atr: float = 0.1
    buffer_atr: float = 0.3
    min_body_break: float = 0.6
    retest_bars: int = 10
    expiry_bars: int = 12
    rr_min: float = 1.2            # filtro duro sobre TP2
    entry_zone_atr: float = 0.1
    tp2_max_r: float = 3.0         # nivel estructural para TP2 solo si RR en [1.5, 3]
    tp3_max_r: float = 5.0         # extensión Fibonacci para TP3 solo si RR en [2.5, 5]


@dataclass
class Ctx:
    symbol: str
    tf: str
    style: str                     # intraday | scalping
    s: dict                        # series de mtf.compute (solo cerradas)
    ps: list
    levels: list
    rng: dict | None
    ctx_trend: str                 # tendencia de contexto (ALCISTA/BAJISTA/LATERAL/...)
    tf_trend: str
    mtf_trends: dict
    spread: float                  # en precio
    i: int
    p: StratParams = field(default_factory=StratParams)
    cache: dict = field(default_factory=dict)   # memo de cálculos que solo dependen de barras <= b

    @property
    def atr(self) -> float:
        return float(self.s["atr"][self.i])


@dataclass
class Setup:
    code: str
    direction: str
    state: str
    ref: str                        # parte de la clave de deduplicación
    trigger_price: float            # precio BID de referencia (cierre de la barra trigger o nivel)
    stop_bid: float                 # extremo estructural en BID (antes de spread/buffer)
    invalidation_bid: float         # cierre que invalida (BID)
    invalidation_desc: str
    reasons: list[str]
    confirm: list[dict]
    level: float | None = None
    level_strength: float = 0.0
    limit_entry: float | None = None  # si la entrada es en un nivel (retest), en BID
    flags: dict = field(default_factory=dict)

    def dict(self):
        return asdict(self)


def _c(cond: str, ok: bool) -> dict:
    return {"cond": cond, "ok": bool(ok)}


# ---------------------------------------------------------------------------
# Contexto
# ---------------------------------------------------------------------------
def build_ctx(symbol: str, tf: str, style: str, closed: list[dict], mp: mtf.Params,
              ctx_trend: str, mtf_trends: dict, spread: float, sp: StratParams | None = None) -> Ctx | None:
    if len(closed) < 250:
        return None
    s = mtf.compute(closed, mp)
    i = len(closed) - 1
    if not np.isfinite(s["atr"][i]) or s["atr"][i] <= 0:
        return None
    ps = st.pivots(s["time"], s["high"], s["low"], mp.pivot_k, s["atr"])
    levels = st.sr_levels(st.confirmed_before(ps, i + 1), s["atr"][i], s["close"][i], i)
    rng = st.range_box(s["high"], s["low"], s["atr"], s["adx"], i)
    tf_trend = mtf_trends.get(tf, "?")
    return Ctx(symbol, tf, style, s, ps, levels, rng, ctx_trend, tf_trend, mtf_trends, spread, i, sp or StratParams())


# ---------------------------------------------------------------------------
# Estrategias (cada una independiente)
# ---------------------------------------------------------------------------
def _sr_touch(x: Ctx, buy: bool) -> list[Setup]:
    s, i, a = x.s, x.i, x.atr
    o, h, l, c = s["open"], s["high"], s["low"], s["close"]
    kind = "support" if buy else "resistance"
    lv = st.nearest([v for v in x.levels if v.touches >= 2], c[i], kind)
    if lv is None:
        return []
    cf = st.candle(o, h, l, c, s["atr"], i)
    code = "B1" if buy else "S1"
    if buy:
        touched = l[i] <= lv.price + x.p.level_touch_atr * a and c[i] > lv.price
        rejection = cf["bull_rejection"]
        dist = (c[i] - lv.price) / a
    else:
        touched = h[i] >= lv.price - x.p.level_touch_atr * a and c[i] < lv.price
        rejection = cf["bear_rejection"]
        dist = (lv.price - c[i]) / a
    if dist > x.p.near_atr and not touched:
        return []
    confirm = [_c(f"Precio en {'soporte' if buy else 'resistencia'} {lv.price:.2f} (±{x.p.level_touch_atr} ATR)", touched),
               _c(f"Vela de rechazo {'alcista' if buy else 'bajista'} cerrada", rejection)]
    state = CONFIRMADA if touched and rejection else (ESPERANDO_CIERRE if touched else ACERCANDOSE)
    inv = lv.price - x.p.level_touch_atr * a if buy else lv.price + x.p.level_touch_atr * a
    return [Setup(code, "BUY" if buy else "SELL", state, f"L{lv.price:.5g}", float(c[i]),
                  float(min(l[i], lv.price) if buy else max(h[i], lv.price)), float(inv),
                  f"Cierre {'<' if buy else '>'} {inv:.2f}",
                  [f"{'Soporte' if buy else 'Resistencia'} con {lv.touches} toques (fuerza {lv.strength:.1f})"],
                  confirm, lv.price, lv.strength, flags={"trigger_closed": state == CONFIRMADA,
                                                          "body_ratio": cf["body_ratio"]})]


def _breakout(x: Ctx, buy: bool) -> list[Setup]:
    s, i, a = x.s, x.i, x.atr
    o, h, l, c, v = s["open"], s["high"], s["low"], s["close"], s["volume"]
    if buy and x.ctx_trend == "BAJISTA" or (not buy and x.ctx_trend == "ALCISTA"):
        return []
    kind = "resistance" if buy else "support"
    # Nivel previo al cierre actual: usar niveles con relación al cierre anterior
    prev_levels = st.sr_levels(st.confirmed_before(x.ps, i), a, c[i - 1], i - 1)
    lv = st.nearest(prev_levels, c[i - 1], kind)
    if lv is None:
        return []
    cf = st.candle(o, h, l, c, s["atr"], i)
    vol_ok = bool(i >= 20 and v[i] > np.mean(v[i - 20:i]))
    if buy:
        broke = c[i] > lv.price + x.p.break_atr * a and c[i - 1] <= lv.price + x.p.break_atr * a
        near = 0 <= (lv.price - c[i]) / a <= x.p.near_atr
    else:
        broke = c[i] < lv.price - x.p.break_atr * a and c[i - 1] >= lv.price - x.p.break_atr * a
        near = 0 <= (c[i] - lv.price) / a <= x.p.near_atr
    body_ok = cf["body_ratio"] >= x.p.min_body_break
    if not broke and not near:
        return []
    code = "B2" if buy else "S2"
    confirm = [_c(f"Cierre {'>' if buy else '<'} nivel {lv.price:.2f} {'+' if buy else '-'} {x.p.break_atr} ATR", broke),
               _c(f"Cuerpo ≥ {x.p.min_body_break:.0%} del rango", body_ok),
               _c("Volumen de ticks > media 20", vol_ok)]
    state = CONFIRMADA if broke and body_ok and vol_ok else (CONF_PARCIAL if broke else ESPERANDO_CIERRE)
    return [Setup(code, "BUY" if buy else "SELL", state, f"L{lv.price:.5g}", float(c[i]),
                  float(min(l[i], lv.price) if buy else max(h[i], lv.price)), float(lv.price),
                  f"Cierre {'<' if buy else '>'} {lv.price:.2f} (vuelta dentro del nivel)",
                  [f"{'Resistencia' if buy else 'Soporte'} de {lv.touches} toques"], confirm, lv.price, lv.strength,
                  flags={"trigger_closed": broke, "body_ratio": cf["body_ratio"]})]


def _retest(x: Ctx, buy: bool) -> list[Setup]:
    s, i, a = x.s, x.i, x.atr
    o, h, l, c = s["open"], s["high"], s["low"], s["close"]
    code = "B3" if buy else "S3"
    for b in range(i - 1, max(i - x.p.retest_bars - 1, 21), -1):
        prev_levels = x.cache.get(("lv", b))
        if prev_levels is None:
            prev_levels = x.cache[("lv", b)] = st.sr_levels(st.confirmed_before(x.ps, b), s["atr"][b], c[b - 1], b - 1)
        lv = st.nearest(prev_levels, c[b - 1], "resistance" if buy else "support")
        if lv is None:
            continue
        ab = s["atr"][b]
        if buy:
            broke = c[b] > lv.price + x.p.break_atr * ab and c[b - 1] <= lv.price + x.p.break_atr * ab
        else:
            broke = c[b] < lv.price - x.p.break_atr * ab and c[b - 1] >= lv.price - x.p.break_atr * ab
        if not broke:
            continue
        lvl = lv.price
        # invalidado si después cerró de nuevo del otro lado
        after = c[b + 1:i + 1]
        if (buy and np.any(after < lvl - x.p.level_touch_atr * a)) or (not buy and np.any(after > lvl + x.p.level_touch_atr * a)):
            return []
        cf = st.candle(o, h, l, c, s["atr"], i)
        if buy:
            retested = l[i] <= lvl + x.p.level_touch_atr * a and c[i] > lvl
            trig = retested and c[i] > o[i]
        else:
            retested = h[i] >= lvl - x.p.level_touch_atr * a and c[i] < lvl
            trig = retested and c[i] < o[i]
        confirm = [_c(f"Ruptura de {lvl:.2f} hace {i - b} barras", True),
                   _c(f"Retesteo del nivel (±{x.p.level_touch_atr} ATR) con cierre del lado correcto", retested),
                   _c(f"Vela {'alcista' if buy else 'bajista'} en el retesteo", trig)]
        state = CONFIRMADA if trig else ESPERANDO_RETEST
        inv = lvl - x.p.level_touch_atr * a if buy else lvl + x.p.level_touch_atr * a
        limit = lvl + x.p.break_atr * a if buy else lvl - x.p.break_atr * a
        return [Setup(code, "BUY" if buy else "SELL", state, f"L{lvl:.5g}@{int(s['time'][b])}",
                      float(c[i] if trig else limit), float(lvl), float(inv), f"Cierre {'<' if buy else '>'} {inv:.2f}",
                      [f"Nivel roto {'al alza' if buy else 'a la baja'} y retesteado"], confirm, lvl, lv.strength,
                      limit_entry=None if trig else float(limit),
                      flags={"retest": bool(retested), "trigger_closed": trig, "body_ratio": cf["body_ratio"]})]
    return []


def _ema_cross(x: Ctx, buy: bool) -> list[Setup]:
    s, i = x.s, x.i
    e9, e20, e50 = s["ema9"], s["ema20"], s["ema50"]
    if not all(np.isfinite(v) for v in (e9[i - 1], e20[i - 1], e50[i - 5])):
        return []
    slope = (e50[i] - e50[i - 5]) / x.atr
    if buy:
        cross = e9[i - 1] <= e20[i - 1] and e9[i] > e20[i]
        above, slope_ok = e9[i] > e50[i] and e20[i] > e50[i], slope > 0
    else:
        cross = e9[i - 1] >= e20[i - 1] and e9[i] < e20[i]
        above, slope_ok = e9[i] < e50[i] and e20[i] < e50[i], slope < 0
    if not cross:
        return []
    ps = st.confirmed_before(x.ps, i + 1)
    piv = st.last_of(ps, "low" if buy else "high")
    if piv is None:
        return []
    confirm = [_c("Cruce EMA9/EMA20 en vela cerrada", True),
               _c(f"EMA9 y EMA20 {'>' if buy else '<'} EMA50", above),
               _c(f"Pendiente EMA50 {'>' if buy else '<'} 0", slope_ok)]
    state = CONFIRMADA if above and slope_ok else CONF_PARCIAL
    code = "B4" if buy else "S4"
    return [Setup(code, "BUY" if buy else "SELL", state, f"X{int(s['time'][i])}", float(s["close"][i]),
                  float(piv.price), float(piv.price), f"EMA9 cruza de vuelta EMA20 o cierre {'<' if buy else '>'} {piv.price:.2f}",
                  ["Cruce de medias a favor"], confirm, flags={"cross": True, "trigger_closed": True})]


def _ema_pullback(x: Ctx, buy: bool) -> list[Setup]:
    s, i, a = x.s, x.i, x.atr
    o, h, l, c = s["open"], s["high"], s["low"], s["close"]
    if x.tf_trend != ("ALCISTA" if buy else "BAJISTA"):
        return []
    for n in (9, 20, 50):
        e = s[f"ema{n}"][i]
        if not np.isfinite(e):
            continue
        en = s[f"ema{n}"]
        touch = (l[i] <= e + 0.1 * a and c[i] > e) if buy else (h[i] >= e - 0.1 * a and c[i] < e)
        # primer contacto tras alejarse >= 0.5 ATR en las 5 velas previas
        first = (l[i - 1] > en[i - 1] + 0.1 * a) if buy else (h[i - 1] < en[i - 1] - 0.1 * a)
        away = max(((c[j] - en[j]) if buy else (en[j] - c[j])) / a for j in range(i - 5, i)) >= 0.5
        if touch and first and away:
            e50 = s["ema50"][i]
            confirm = [_c(f"Tendencia {x.tf} {'alcista' if buy else 'bajista'}", True),
                       _c(f"Precio alejado ≥ 0.5 ATR de EMA{n} en las 5 velas previas", True),
                       _c(f"Primer contacto con EMA{n} y cierre del lado de la tendencia", True)]
            return [Setup("B5" if buy else "S5", "BUY" if buy else "SELL", CONFIRMADA, f"E{n}@{int(s['time'][i])}",
                          float(c[i]), float(min(l[i], e) if buy else max(h[i], e)), float(e50),
                          f"Cierre {'<' if buy else '>'} EMA50 ({e50:.2f})",
                          [f"Retroceso a EMA{n} en tendencia"], confirm, flags={"trigger_closed": True}, level=float(e))]
    return []


def _reversal(x: Ctx, buy: bool) -> list[Setup]:
    s, i = x.s, x.i
    ev = st.break_events(x.ps, s["close"], i)
    if not ev["choch_bull" if buy else "choch_bear"]:
        return []
    prior = st.confirmed_before(x.ps, i)
    piv = st.last_of(prior, "low" if buy else "high")
    if piv is None:
        return []
    sw = any(st.sweep(x.ps, s["high"], s["low"], s["close"], s["atr"], j)["low" if buy else "high"]
             for j in range(max(i - 10, 1), i + 1))
    confirm = [_c(f"CHoCH {'alcista' if buy else 'bajista'}: cierre {'>' if buy else '<'} último {'LH' if buy else 'HL'}", True),
               _c(f"Barrido previo de {'mínimos' if buy else 'máximos'} (≤10 barras)", sw)]
    return [Setup("B6" if buy else "S6", "BUY" if buy else "SELL", CONFIRMADA, f"C{int(s['time'][i])}",
                  float(s["close"][i]), float(piv.price), float(piv.price),
                  f"Nuevo {'LL' if buy else 'HH'} (cierre {'<' if buy else '>'} {piv.price:.2f})",
                  ["Cambio de carácter de la estructura"], confirm,
                  flags={"structure": True, "trigger_closed": True})]


def _divergence(x: Ctx, buy: bool) -> list[Setup]:
    s, i = x.s, x.i
    d = st.divergence(x.ps, s["rsi"], i)["bull" if buy else "bear"]
    if not d:
        return []
    p2 = d["p2"]
    j = p2["index"]
    trig_level = s["high"][j] if buy else s["low"][j]
    trig = s["close"][i] > trig_level if buy else s["close"][i] < trig_level
    confirm = [_c(f"Divergencia RSI ({d['rsi1']:.0f}→{d['rsi2']:.0f}) con precio {'LL' if buy else 'HH'}", True),
               _c(f"Cierre {'>' if buy else '<'} {'máximo' if buy else 'mínimo'} de la vela del pivot ({trig_level:.2f})", trig)]
    return [Setup("B7" if buy else "S7", "BUY" if buy else "SELL", CONFIRMADA if trig else CONF_PARCIAL,
                  f"D{p2['time']}", float(s["close"][i] if trig else trig_level), float(p2["price"]), float(p2["price"]),
                  f"Cierre {'<' if buy else '>'} {p2['price']:.2f}", ["Divergencia regular RSI"], confirm,
                  flags={"divergence": True, "trigger_closed": bool(trig)})]


def _range(x: Ctx, buy: bool) -> list[Setup]:
    if not x.rng:
        return []
    s, i, a = x.s, x.i, x.atr
    o, h, l, c = s["open"], s["high"], s["low"], s["close"]
    top, bot = x.rng["top"], x.rng["bottom"]
    cf = st.candle(o, h, l, c, s["atr"], i)
    if buy:
        touch = l[i] <= bot + 0.2 * a and c[i] > bot
        trig = touch and (cf["bull_rejection"] or c[i] > o[i])
        near = (c[i] - bot) / a <= x.p.near_atr
    else:
        touch = h[i] >= top - 0.2 * a and c[i] < top
        trig = touch and (cf["bear_rejection"] or c[i] < o[i])
        near = (top - c[i]) / a <= x.p.near_atr
    if not (touch or near):
        return []
    lvl = bot if buy else top
    confirm = [_c(f"Rango lateral {bot:.2f}–{top:.2f} (ADX<20, ancho ≤3 ATR)", True),
               _c(f"Rechazo en el {'piso' if buy else 'techo'}", trig)]
    return [Setup("B8" if buy else "S8", "BUY" if buy else "SELL", CONFIRMADA if trig else ACERCANDOSE,
                  f"R{lvl:.5g}", float(c[i]), float(min(l[i], bot) if buy else max(h[i], top)),
                  float(bot if buy else top), f"Ruptura del {'piso' if buy else 'techo'} ({lvl:.2f})",
                  ["Operación dentro de rango"], confirm, level=float(lvl), level_strength=2.0,
                  flags={"range": True, "trigger_closed": bool(trig), "range_target": float(top if buy else bot)})]


def _fib_deep(x: Ctx) -> list[Setup]:
    s, i = x.s, x.i
    if x.tf_trend != "ALCISTA":
        return []
    imp = st.last_impulse(st.confirmed_before(x.ps, i + 1))
    if not imp or not imp[2]:
        return []
    lo, hi, _ = imp
    f = ind.fibonacci(lo.price, hi.price, True)
    z_hi, z_lo, f886 = f["0.618"], f["0.786"], hi.price - 0.886 * (hi.price - lo.price)
    l_, c_, o_ = s["low"][i], s["close"][i], s["open"][i]
    in_zone = z_lo <= l_ <= z_hi
    cf = st.candle(s["open"], s["high"], s["low"], s["close"], s["atr"], i)
    trig = in_zone and (cf["bull_rejection"] or c_ > o_) and c_ > z_lo
    if not in_zone:
        return []
    confirm = [_c(f"Mínimo en zona 0.618–0.786 ({z_lo:.2f}–{z_hi:.2f})", True), _c("Vela de rechazo alcista", trig)]
    return [Setup("B9", "BUY", CONFIRMADA if trig else ESPERANDO_CIERRE, f"F{lo.time}-{hi.time}", float(c_),
                  float(min(l_, f886)), float(f886), f"Cierre < 0.886 ({f886:.2f})",
                  [f"Retroceso profundo del impulso {lo.price:.2f}→{hi.price:.2f}"], confirm, level=float(z_hi),
                  flags={"trigger_closed": bool(trig), "fib_ext": f["ext 1.618"]})]


def _bull_trap(x: Ctx) -> list[Setup]:
    s, i, a = x.s, x.i, x.atr
    h, c = s["high"], s["close"]
    lv = st.nearest(st.sr_levels(st.confirmed_before(x.ps, i), a, c[i - 1], i - 1), c[i - 1], "resistance")
    if lv is None:
        return []
    R = lv.price
    trap_now = h[i] > R + x.p.break_atr * a and c[i] < R
    trap_two = c[i - 1] > R and h[i - 1] > R + x.p.break_atr * a and c[i] < R
    if not (trap_now or trap_two):
        return []
    hi = float(max(h[i], h[i - 1]))
    confirm = [_c(f"Máximo > resistencia {R:.2f} + {x.p.break_atr} ATR", True), _c("Cierre de vuelta < resistencia", True)]
    return [Setup("S9", "SELL", CONFIRMADA, f"T{R:.5g}@{int(s['time'][i])}", float(c[i]), hi, hi,
                  f"Cierre > {hi:.2f}", ["Falsa ruptura alcista (trampa)"], confirm, R, lv.strength,
                  flags={"trigger_closed": True, "structure": True})]


DETECTORS = {
    "B1": lambda x: _sr_touch(x, True), "S1": lambda x: _sr_touch(x, False),
    "B2": lambda x: _breakout(x, True), "S2": lambda x: _breakout(x, False),
    "B3": lambda x: _retest(x, True), "S3": lambda x: _retest(x, False),
    "B4": lambda x: _ema_cross(x, True), "S4": lambda x: _ema_cross(x, False),
    "B5": lambda x: _ema_pullback(x, True), "S5": lambda x: _ema_pullback(x, False),
    "B6": lambda x: _reversal(x, True), "S6": lambda x: _reversal(x, False),
    "B7": lambda x: _divergence(x, True), "S7": lambda x: _divergence(x, False),
    "B8": lambda x: _range(x, True), "S8": lambda x: _range(x, False),
    "B9": _fib_deep, "S9": _bull_trap,
}


def detect_all(x: Ctx, enabled: set[str] | None = None) -> list[Setup]:
    out: list[Setup] = []
    for code, fn in DETECTORS.items():
        if enabled is None or code in enabled:
            out.extend(fn(x))
    return out


# ---------------------------------------------------------------------------
# Planificación: entrada, SL, TP1-3
# ---------------------------------------------------------------------------
def plan(x: Ctx, su: Setup) -> dict | None:
    """Devuelve niveles en el lado de precio con el que se evalúan (ver docstring del módulo)."""
    a, sp = x.atr, x.spread
    buf = max(x.p.buffer_atr * a, 2 * sp)
    buy = su.direction == "BUY"
    base = su.limit_entry if su.limit_entry is not None else su.trigger_price  # BID
    if buy:
        entry = base + sp                                   # ASK
        sl = su.stop_bid - buf                              # BID
        R = entry - sl
    else:
        entry = base                                        # BID
        sl = su.stop_bid + buf + sp                         # ASK
        R = sl - entry
    if R <= 0:
        return None
    zone = x.p.entry_zone_atr * a
    sign = 1 if buy else -1

    def rr(tp):
        return round(sign * (tp - entry) / R, 2)

    # TP1: 1R o nivel opuesto cercano con RR en [1,1.5)
    opp_kind = "resistance" if buy else "support"
    opp = sorted([lv.price + (0 if buy else sp) for lv in x.levels if lv.kind == opp_kind
                  and sign * ((lv.price + (0 if buy else sp)) - entry) > 0], key=lambda p: sign * (p - entry))
    tp1 = entry + sign * R
    for p in opp:
        if 1.0 <= rr(p) < 1.5:
            tp1 = p
            break
    tp2 = entry + sign * 2 * R
    for p in opp:
        if 1.5 <= rr(p) <= x.p.tp2_max_r:
            tp2 = p
            break
    if su.flags.get("range_target"):
        rt = su.flags["range_target"] + (0 if buy else sp)
        if 1.5 <= rr(rt) <= x.p.tp2_max_r:
            tp2 = rt
    tp3 = entry + sign * 3 * R
    ext = su.flags.get("fib_ext")
    if ext is None:
        imp = st.last_impulse(st.confirmed_before(x.ps, x.i + 1))
        if imp and imp[2] == buy:
            ext = ind.fibonacci(imp[0].price, imp[1].price, buy)["ext 1.618"]
    if ext is not None:
        ext_p = ext + (0 if buy else sp)
        if 2.5 <= rr(ext_p) <= x.p.tp3_max_r and sign * (ext_p - tp2) > 0:
            tp3 = ext_p
    if sign * (tp3 - tp2) <= 0:
        tp3 = tp2 + sign * R
    return {
        "entry": entry, "entry_low": entry - zone, "entry_high": entry + zone,
        "stop_loss": sl, "tp1": tp1, "tp2": tp2, "tp3": tp3,
        "rr1": rr(tp1), "rr2": rr(tp2), "rr3": rr(tp3), "risk": R,
        "entry_side": "ASK" if buy else "BID", "exit_side": "BID" if buy else "ASK",
    }
