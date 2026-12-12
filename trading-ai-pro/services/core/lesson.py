"""Lectura educativa del gráfico (modo aprendizaje). Funciones puras, sin IA.

Traduce a lenguaje simple el análisis ya calculado (mtf.classify): contexto, tendencia, estructura,
fuerza, momento, zonas clave, Fibonacci y escenarios. Solo describe datos reales; no predice.
"""
from __future__ import annotations

CONTEXT = {"M1": ["H1", "M15"], "M5": ["H4", "H1"], "M15": ["H4", "H1"], "M30": ["H4", "H1"],
           "H1": ["D1", "H4"], "H4": ["D1"], "D1": []}
UP, DOWN = ("ALCISTA",), ("BAJISTA",)


def _p(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:,.2f}" if abs(x) >= 100 else f"{x:.5f}"


def _dir(trend: str | None, lean: str | None = None) -> str:
    if trend == "ALCISTA" or (trend == "TRANSICION" and lean == "alcista"):
        return "up"
    if trend == "BAJISTA" or (trend == "TRANSICION" and lean == "bajista"):
        return "down"
    return "flat"


def _step(title: str, text: str, learn: str, tone: str = "") -> dict:
    return {"title": title, "text": text, "learn": learn, "tone": tone}


def read(per_tf: dict[str, dict], tf: str) -> dict:
    r = per_tf.get(tf) or {}
    if r.get("trend") in (None, "INSUFICIENTE", "SIN_DATOS"):
        return {"tf": tf, "steps": [], "bias": "flat",
                "note": f"Sin lectura para {tf}: {r.get('reason', 'datos insuficientes')}"}
    steps: list[dict] = []
    c, atr = r.get("close"), r.get("atr") or 0

    # 1. Contexto
    ctx = [(t, per_tf.get(t, {}).get("trend"), per_tf.get(t, {}).get("lean")) for t in CONTEXT.get(tf, [])]
    dirs = {_dir(t, ln) for _, t, ln in ctx if t}
    ctx_bias = dirs.pop() if len(dirs) == 1 else "flat"
    if ctx:
        desc = ", ".join(f"{t}: {(tr or '—').replace('TRANSICION', 'TRANSICIÓN')}" for t, tr, _ in ctx)
        verdict = {"up": "el contexto favorece COMPRAS", "down": "el contexto favorece VENTAS",
                   "flat": "el contexto no es claro (mixto o lateral): más cuidado"}[ctx_bias]
        steps.append(_step("Contexto (temporalidades mayores)", f"{desc} → {verdict}.",
                           "Empezá siempre por el TF mayor: marca la dirección del mercado. Operar a favor "
                           "del contexto suele dar mejores resultados que ir en contra.", ctx_bias))

    # 2. Tendencia del TF
    e = r.get("ema", {})
    e50, e200 = e.get("50"), e.get("200")
    pos = []
    if c is not None and e50 is not None:
        pos.append(f"precio {'sobre' if c > e50 else 'bajo'} la EMA50")
    if c is not None and e200 is not None:
        pos.append(f"{'sobre' if c > e200 else 'bajo'} la EMA200")
    tr = r["trend"] if r["trend"] != "TRANSICION" else f"TRANSICIÓN (inclinada {r.get('lean')})"
    tf_bias = _dir(r["trend"], r.get("lean"))
    steps.append(_step(f"Tendencia en {tf}",
                       f"{tr}. EMAs 9/20/50 en orden {r.get('ema_order_9_20_50', '—')}; {', '.join(pos) or '—'}.",
                       "Las EMAs son promedios del precio. Precio sobre EMA50 y EMA200 = tendencia alcista; "
                       "debajo = bajista. EMAs entrelazadas = mercado sin dirección.", tf_bias))

    # 3. Estructura
    piv = r.get("last_pivots") or []
    labels = [p for p in piv if p.get("label")]
    if labels:
        seq = " → ".join(f"{p['label']} {_p(p['price'])}" for p in labels)
        hs = [p["label"] for p in labels if p["kind"] == "high"][-1:]
        ls = [p["label"] for p in labels if p["kind"] == "low"][-1:]
        last = (hs[0] if hs else "", ls[0] if ls else "")
        meaning = ("máximos y mínimos crecientes = estructura ALCISTA" if last == ("HH", "HL") else
                   "máximos y mínimos decrecientes = estructura BAJISTA" if last == ("LH", "LL") else
                   "estructura mixta: el mercado está decidiendo (posible cambio o rango)")
        steps.append(_step("Estructura (pivotes)", f"{seq}: {meaning}.",
                           "HH = máximo más alto, HL = mínimo más alto, LH = máximo más bajo, LL = mínimo más bajo. "
                           "Si un precio rompe el último pivote en contra de la estructura, puede cambiar la tendencia.",
                           "up" if last == ("HH", "HL") else "down" if last == ("LH", "LL") else "flat"))

    # 4. Fuerza
    adx, pdi, ndi = r.get("adx"), r.get("pdi"), r.get("ndi")
    if adx is not None:
        f = ("sin fuerza: mercado en rango" if adx < 20 else "fuerza moderada" if adx < 25
             else "tendencia fuerte" if adx < 40 else "tendencia muy fuerte (cuidado con agotamiento)")
        dom = "" if pdi is None or ndi is None else (" · dominan compradores (+DI > −DI)" if pdi > ndi
                                                      else " · dominan vendedores (−DI > +DI)")
        steps.append(_step("Fuerza (ADX)", f"ADX {adx:.0f}: {f}{dom}.",
                           "El ADX mide la fuerza, no la dirección. Menos de 20 = rango (rebotes entre zonas); "
                           "más de 25 = tendencia con fuerza (seguir la dirección)."))

    # 5. Momento
    rsi, macd, sig = r.get("rsi"), r.get("macd"), r.get("macd_signal")
    if rsi is not None:
        z = ("sobrecompra (>70): posible pausa o retroceso" if rsi > 70 else
             "sobreventa (<30): posible rebote" if rsi < 30 else
             "momento comprador (>50)" if rsi >= 50 else "momento vendedor (<50)")
        m = "" if macd is None or sig is None else (" · MACD sobre su señal (impulso alcista)" if macd > sig
                                                     else " · MACD bajo su señal (impulso bajista)")
        steps.append(_step("Momento (RSI / MACD)", f"RSI {rsi:.0f}: {z}{m}.",
                           "Sobrecompra no significa vender ya: en tendencias fuertes el RSI puede quedarse "
                           "arriba de 70 mucho tiempo. Usalo para no entrar tarde, no como señal sola."))

    # 6. Zonas clave
    lv = r.get("levels") or {}
    res, sup = (lv.get("resistance") or [None])[0], (lv.get("support") or [None])[0]
    parts = []
    for name, x in (("Resistencia", res), ("Soporte", sup)):
        if x and c is not None:
            d = abs(x["price"] - c)
            parts.append(f"{name} más cercana {_p(x['price'])} ({x['touches']} toques, "
                         f"a {d / atr:.1f} ATR)" if atr else f"{name} {_p(x['price'])}")
    if parts:
        steps.append(_step("Zonas clave", "; ".join(parts) + ".",
                           "Soporte = zona donde el precio rebotó hacia arriba; resistencia = donde rebotó hacia abajo. "
                           "Más toques = zona más importante. Entrar cerca de una zona en contra deja poco recorrido."))

    # 7. Fibonacci
    fib = r.get("fibonacci")
    if fib and c is not None:
        lvls = fib["levels"]
        a, b = lvls.get("0.382"), lvls.get("0.618")
        if a is not None and b is not None:
            lo, hi = min(a, b), max(a, b)
            where = ("dentro de la zona 38,2 %–61,8 % (retroceso sano)" if lo <= c <= hi
                     else "fuera de la zona 38,2 %–61,8 %")
            steps.append(_step("Fibonacci del último impulso",
                               f"Impulso {'alcista' if fib['up'] else 'bajista'}; precio {where} "
                               f"({_p(lo)}–{_p(hi)}).",
                               "Tras un impulso, el precio suele retroceder antes de seguir. La zona 38,2 %–61,8 % "
                               "es donde muchos buscan entrar a favor del impulso."))

    bias = ctx_bias if ctx_bias != "flat" else tf_bias

    # Rechazos (mechas): TF de una hora como referencia y el TF actual
    rej = []
    for t in dict.fromkeys(["H1", tf]):
        rj = (per_tf.get(t) or {}).get("rejection")
        if rj:
            ago = "en la última vela cerrada" if rj["bars_ago"] == 0 else f"hace {rj['bars_ago'] + 1} velas"
            rej.append(f"{t}: mecha {'superior' if rj['side'] == 'bear' else 'inferior'} de {rj['wick_atr']:.1f} ATR "
                       f"en {_p(rj['price'])} {ago} → rechazo {'vendedor' if rj['side'] == 'bear' else 'comprador'}; "
                       f"el precio puede volver a buscar esa zona")
    steps.append(_step("Rechazos (mechas)", "; ".join(rej) + "." if rej else
                       "Sin rechazos fuertes recientes en H1 ni en este TF.",
                       "Una mecha larga muestra que el precio fue a una zona y lo echaron con fuerza. Esa zona queda "
                       "marcada: muchas veces el precio vuelve a visitarla. Mecha arriba = vendedores; abajo = compradores.",
                       "down" if rej and "vendedor" in rej[-1] else "up" if rej else ""))

    # Confirmación en M1
    m1 = per_tf.get("M1") or {}
    if tf != "M1" and m1.get("trend") not in (None, "INSUFICIENTE", "SIN_DATOS") and bias != "flat":
        brk = m1.get("last_break")
        want = "up" if bias == "up" else "down"
        piv = [p for p in (m1.get("last_pivots") or []) if p["kind"] == ("high" if want == "up" else "low")]
        lvl = _p(piv[-1]["price"]) if piv else "—"
        if brk and brk["dir"] == want:
            txt = (f"✔ M1 rompió el último {'máximo' if want == 'up' else 'mínimo'} ({_p(brk['level'])}): "
                   f"hay confirmación a favor de {'compras' if want == 'up' else 'ventas'}.")
            tone = want
        else:
            txt = (f"Sin confirmación en M1: esperar un cierre {'por encima del último máximo' if want == 'up' else 'por debajo del último mínimo'} "
                   f"({lvl}) antes de entrar.")
            tone = ""
        steps.append(_step("Confirmación en M1", txt,
                           "La temporalidad chica sirve para el gatillo: la idea sale del TF grande, pero se entra cuando "
                           "M1 rompe su último pivote en la dirección buscada. Sin confirmación, no hay entrada.", tone))

    # Escenarios
    if bias == "up":
        sc = (f"Buscar COMPRAS: esperar retroceso hacia soporte {_p(sup['price']) if sup else '—'} o EMA20 "
              f"({_p(e.get('20'))}) y una vela de confirmación alcista. "
              f"Objetivo: resistencia {_p(res['price']) if res else '—'}. Se invalida si cierra bajo el último HL.")
    elif bias == "down":
        sc = (f"Buscar VENTAS: esperar retroceso hacia resistencia {_p(res['price']) if res else '—'} o EMA20 "
              f"({_p(e.get('20'))}) y una vela de confirmación bajista. "
              f"Objetivo: soporte {_p(sup['price']) if sup else '—'}. Se invalida si cierra sobre el último LH.")
    else:
        sc = (f"Sin dirección clara: esperar. Opciones: rebotes en los extremos del rango "
              f"({_p(sup['price']) if sup else '—'} / {_p(res['price']) if res else '—'}) o la ruptura con cierre "
              f"fuera de una de esas zonas.")
    if ctx and ctx_bias == "flat" and bias != "flat":
        sc = "Con cautela (el contexto mayor no acompaña). " + sc
    steps.append(_step("Qué esperar", sc,
                       "Antes de entrar definí: dónde entro, dónde está mi SL (punto donde la idea queda invalidada) "
                       "y dónde tomo ganancia. Si no podés definir los tres, no hay operación.", bias))
    for n, st in enumerate(steps, 1):
        st["title"] = f"{n}. {st['title']}"
    return {"tf": tf, "bias": bias, "steps": steps,
            "note": "Lectura automática con velas cerradas. Educativa: no es una recomendación de inversión."}
