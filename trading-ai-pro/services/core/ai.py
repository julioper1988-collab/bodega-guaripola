"""Interpretación en español con la API de OpenAI (Fase 6).

- El motor matemático es la fuente: la IA solo recibe JSON estructurado y lo explica.
- Validación posterior: toda cifra >= 10 del texto debe existir en los datos de entrada (±0.1 %).
  Si no, la respuesta se descarta.
- Ahorro: solo se consulta si cambió el estado relevante (hash), con intervalo mínimo y tope diario.
- Sin clave o con la API caída, se muestra un resumen automático determinista (sin IA).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time

import httpx

log = logging.getLogger("core.ai")

SECTIONS = {
    "que_hace_el_mercado": "¿Qué está haciendo el mercado?",
    "tendencia_dominante": "Tendencia dominante",
    "escenario_alcista": "Escenario alcista",
    "escenario_bajista": "Escenario bajista",
    "mayor_confluencia": "Oportunidades con mayor confluencia técnica",
    "pendientes_confirmacion": "Señales que aún necesitan confirmación",
    "niveles_importantes": "Soportes y resistencias importantes",
    "invalidaciones": "Condiciones que invalidan cada escenario",
    "conviene_esperar": "¿Es preferible esperar?",
    "riesgos": "Riesgos actuales",
}

SYSTEM_PROMPT = (
    "Eres un analista técnico que explica en español claro los resultados de un motor cuantitativo. "
    "Reglas estrictas: 1) Usa SOLO los datos del JSON del usuario. 2) No inventes precios, niveles, "
    "indicadores, noticias ni probabilidades; si un dato no está, dilo. 3) La 'puntuación' es confluencia "
    "técnica, NO probabilidad de éxito. 4) No des órdenes de comprar o vender: describe escenarios y "
    "condiciones. 5) Las señales son hipotéticas. 6) Si los datos no son confiables o hay protecciones de "
    "riesgo activas, recomiéndalo explícitamente como motivo para esperar. 7) Copia los precios tal como "
    "aparecen en el JSON. 8) Menciona noticias solo si están en 'noticias', indicando si es dato confirmado, "
    "rumor o interpretación. Responde SOLO un objeto JSON con estas claves (texto breve, máx. 3 frases cada una): "
    + ", ".join(SECTIONS)
)


# ---------------------------------------------------------------------------
# Entrada estructurada
# ---------------------------------------------------------------------------
def build_input(symbol: str, snap: dict | None, analysis: dict, signals: list[dict], guard: dict | None,
                demo: bool, news: list[dict] | None = None) -> dict:
    tick = (snap or {}).get("tick") or {}
    tfs = {}
    for tf, r in analysis.get("timeframes", {}).items():
        tfs[tf] = {k: r.get(k) for k in ("trend", "lean", "role", "adx", "rsi", "ema_order_9_20_50", "reliable")}
        if tf in ("H4", "H1", "M15"):
            tfs[tf]["levels"] = r.get("levels")
            tfs[tf]["atr"] = r.get("atr")
            tfs[tf]["ema50"] = (r.get("ema") or {}).get("50")
            tfs[tf]["ema200"] = (r.get("ema") or {}).get("200")
    top = sorted(signals, key=lambda x: -x["score"])[:6]
    sigs = [{
        "estrategia": f"{x['strategy_code']} {x['strategy_name']}", "direccion": x["direction"], "tf": x["timeframe"],
        "estado": x.get("state_label", x["state"]), "puntuacion": x["score"], "contratendencia": x["counter_trend"],
        "entrada": [round(x["entry_low"], 2), round(x["entry_high"], 2)], "sl": round(x["stop_loss"], 2),
        "tp": [round(x["tp1"], 2), round(x["tp2"], 2), round(x["tp3"], 2)], "rr": [x["rr1"], x["rr2"], x["rr3"]],
        "condiciones_faltantes": [c["cond"] for c in x["confirm_conditions"] if not c["ok"]],
        "invalidacion": x["invalidation"]["desc"],
    } for x in top]
    return {
        "instrumento": symbol, "datos_ficticios_demo": demo,
        "precio": {"bid": tick.get("bid"), "ask": tick.get("ask"), "spread_pts": tick.get("spread_points")},
        "calidad_datos": (snap or {}).get("status"),
        "tendencia_principal_H4_H1": analysis.get("summary", {}).get("principal"),
        "temporalidades": tfs, "senales": sigs,
        "proteccion_riesgo": {"permitido": guard.get("allowed"), "bloqueos": guard.get("blocks"),
                              "avisos": guard.get("warnings")} if guard else None,
        # Solo noticias cargadas por el usuario/proveedor, con su clasificación. La IA no debe agregar otras.
        "noticias": [{"titulo": n["title"], "hora_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(n["time_utc"])), "impacto": n["impact"], "tipo": n["kind_label"],
                      "fuente": n["source"]} for n in (news or [])][:8],
    }


def state_hash(inp: dict, atr_bucket: float | None) -> str:
    """Cambia solo con cambios relevantes: tendencias, señales/estados, protecciones y precio por tramos de ATR."""
    price = (inp["precio"] or {}).get("bid")
    bucket = round(price / atr_bucket) if price and atr_bucket else None
    key = {
        "t": {tf: v.get("trend") for tf, v in inp["temporalidades"].items()},
        "s": [(x["estrategia"], x["direccion"], x["tf"], x["estado"]) for x in inp["senales"]],
        "g": inp["proteccion_riesgo"], "p": bucket, "q": inp["calidad_datos"],
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()[:24]


# ---------------------------------------------------------------------------
# Validación anti-invención
# ---------------------------------------------------------------------------
_NUM = re.compile(r"(?<![\w.,])(\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(?![\w])")


def _parse_num(tok: str) -> float | None:
    t = tok
    if "," in t and "." in t:  # 100.445,85 o 100,445.85
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        parts = t.split(",")
        t = t.replace(",", "") if len(parts[-1]) == 3 and len(parts) > 1 else t.replace(",", ".")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def _collect(obj, out: list[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect(v, out)
    elif isinstance(obj, str):
        for m in _NUM.finditer(obj):
            v = _parse_num(m.group(1))
            if v is not None:
                out.append(v)


def unknown_numbers(text_obj: dict, inp: dict, min_value: float = 10.0, tol: float = 0.001) -> list[float]:
    allowed: list[float] = []
    _collect(inp, allowed)
    found: list[float] = []
    for v in text_obj.values():
        if isinstance(v, str):
            for m in _NUM.finditer(v):
                tok = m.group(1)
                n = _parse_num(tok)
                if n is None:
                    continue
                cands = [n]
                if re.fullmatch(r"\d{1,3}\.\d{3}", tok):  # "105.000": miles (es) o decimal
                    cands.insert(0, float(tok.replace(".", "")))
                if max(cands) >= min_value:
                    found.append(cands)

    def ok(n: float) -> bool:
        return any(abs(n - a) <= max(tol * abs(a), 0.01) or abs(n - round(a)) < 1e-9 for a in allowed)

    return [c[0] for c in found if not any(ok(x) for x in c)]


# ---------------------------------------------------------------------------
# Resumen automático sin IA (siempre disponible)
# ---------------------------------------------------------------------------
def _px(v: float) -> str:
    return f"{v:.2f}" if abs(v) >= 100 else f"{v:.6g}"


def fallback(inp: dict) -> dict:
    t = inp["temporalidades"]
    main = inp["tendencia_principal_H4_H1"]
    conf = [s for s in inp["senales"] if s["estado"].startswith(("Confirmada", "Entrada", "TP"))]
    pend = [s for s in inp["senales"] if s not in conf]
    lv = (t.get("H1") or {}).get("levels") or {}
    sup = ", ".join(_px(x['price']) for x in lv.get("support", [])) or "sin niveles claros"
    res = ", ".join(_px(x['price']) for x in lv.get("resistance", [])) or "sin niveles claros"
    g = inp["proteccion_riesgo"] or {}
    wait = []
    if inp["calidad_datos"] not in ("OK", "DEGRADED"):
        wait.append(f"datos {inp['calidad_datos']}")
    if main in ("CONFLICTO", "INDEFINIDA"):
        wait.append(f"tendencia principal {main.lower()}")
    if g and not g.get("permitido", True):
        wait.append("protecciones de riesgo activas")
    if not conf:
        wait.append("no hay señales confirmadas")
    fmt = lambda s: f"{s['direccion']} {s['estrategia']} ({s['tf']}, puntuación {s['puntuacion']})"  # noqa: E731
    return {
        "que_hace_el_mercado": "Tendencias por temporalidad: " + ", ".join(f"{k} {v.get('trend')}" for k, v in t.items()) + ".",
        "tendencia_dominante": f"H4+H1: {main}.",
        "escenario_alcista": f"Por encima de las resistencias {res}.",
        "escenario_bajista": f"Por debajo de los soportes {sup}.",
        "mayor_confluencia": "; ".join(fmt(s) for s in conf[:3]) or "Ninguna señal confirmada.",
        "pendientes_confirmacion": "; ".join(f"{fmt(s)}: falta {', '.join(s['condiciones_faltantes']) or 'cierre'}"
                                             for s in pend[:3]) or "Ninguna.",
        "niveles_importantes": f"Soportes H1: {sup}. Resistencias H1: {res}.",
        "invalidaciones": "; ".join(f"{s['estrategia']}: {s['invalidacion']}" for s in inp["senales"][:3]) or "—",
        "conviene_esperar": ("Sí: " + ", ".join(wait) + ".") if wait else "Hay señales confirmadas; revisar riesgo antes de decidir.",
        "riesgos": "; ".join((g.get("bloqueos") or []) + (g.get("avisos") or [])) or "Sin protecciones activas.",
    }


# ---------------------------------------------------------------------------
# Servicio
# ---------------------------------------------------------------------------
class AIService:
    def __init__(self, api_key: str | None, model: str, repo_db=None, base_url: str = "https://api.openai.com/v1",
                 min_interval_s: int = 300, max_calls_per_day: int = 100, transport=None, clock=time.time):
        self.key, self.model, self.base = api_key, model, base_url.rstrip("/")
        self.min_interval, self.max_calls = min_interval_s, max_calls_per_day
        self.clock = clock
        self.http = httpx.AsyncClient(timeout=60, transport=transport)
        self.db = repo_db
        if self.db:
            self.db.execute("create table if not exists ai_analyses (input_hash text primary key, created_at integer, "
                            "model text, input text, output text, validation_ok integer, tokens_in integer, tokens_out integer)")
        self.last: dict[str, dict] = {}       # por símbolo
        self.calls: list[float] = []
        self.last_error: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.key and self.model)

    def _calls_today(self) -> int:
        day = int(self.clock() // 86400)
        self.calls = [c for c in self.calls if int(c // 86400) == day]
        return len(self.calls)

    def _cached(self, h: str) -> dict | None:
        if not self.db:
            return None
        r = self.db.execute("select output, model, created_at, validation_ok from ai_analyses where input_hash=?",
                            (h,)).fetchone()
        if r and r[3]:
            return {"sections": json.loads(r[0]), "model": r[1], "created_at": r[2], "cached": True}
        return None

    async def analyze(self, symbol: str, inp: dict, h: str, force: bool = False) -> dict:
        base = {"symbol": symbol, "hash": h, "fallback": fallback(inp), "labels": SECTIONS,
                "enabled": self.enabled, "demo": inp.get("datos_ficticios_demo")}
        prev = self.last.get(symbol)
        if not self.enabled:
            return {**base, "status": "desactivada", "detail": "Sin OPENAI_API_KEY/OPENAI_MODEL: se muestra resumen automático."}
        if prev and prev.get("hash") == h and prev.get("status") == "ok":
            return {**base, **prev, "fallback": base["fallback"]}
        hit = self._cached(h)
        if hit:
            res = {**base, "status": "ok", **hit}
            self.last[symbol] = res
            return res
        now = self.clock()
        if prev and now - prev.get("requested_at", 0) < (60 if force else self.min_interval):
            return {**base, **{k: v for k, v in prev.items() if k not in base}, "status": prev.get("status", "ok"),
                    "stale": True, "detail": "Intervalo mínimo entre consultas; se muestra el último análisis."}
        if self._calls_today() >= self.max_calls:
            return {**base, "status": "limite", "detail": f"Tope diario de {self.max_calls} consultas alcanzado."}
        self.calls.append(now)
        try:
            r = await self.http.post(f"{self.base}/chat/completions", headers={"Authorization": f"Bearer {self.key}"},
                                     json={"model": self.model, "temperature": 0.2,
                                           "response_format": {"type": "json_object"},
                                           "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                                                        {"role": "user", "content": json.dumps(inp, ensure_ascii=False)}]})
            r.raise_for_status()
            body = r.json()
            out = json.loads(body["choices"][0]["message"]["content"])
            usage = body.get("usage", {})
        except (httpx.HTTPError, KeyError, ValueError, json.JSONDecodeError) as e:
            self.last_error = str(e)[:300]
            log.warning("OpenAI no disponible: %s", self.last_error)
            res = {**base, "status": "error", "detail": f"IA no disponible: {self.last_error}", "requested_at": now}
            self.last[symbol] = res
            return res
        sections = {k: str(out.get(k, "")).strip() for k in SECTIONS}
        bad = unknown_numbers(sections, inp)
        ok = not bad
        if self.db:
            with self.db:
                self.db.execute("insert or replace into ai_analyses values (?,?,?,?,?,?,?,?)",
                                (h, int(now * 1000), self.model, json.dumps(inp), json.dumps(sections), int(ok),
                                 usage.get("prompt_tokens"), usage.get("completion_tokens")))
        if not ok:
            res = {**base, "status": "rechazada", "requested_at": now,
                   "detail": f"Respuesta descartada: cifras no presentes en los datos {bad[:5]}"}
        else:
            res = {**base, "status": "ok", "sections": sections, "model": self.model, "created_at": int(now * 1000),
                   "requested_at": now, "cached": False}
        self.last[symbol] = res
        return res
