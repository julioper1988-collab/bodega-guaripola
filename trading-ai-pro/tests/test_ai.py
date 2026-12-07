import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from services.core import ai
from services.core.app import create_app
from services.core.config import CoreSettings

INP = {"instrumento": "BTCUSDm", "datos_ficticios_demo": False, "precio": {"bid": 100445.85, "ask": 100460.1, "spread_pts": 1425},
       "calidad_datos": "OK", "tendencia_principal_H4_H1": "ALCISTA",
       "temporalidades": {"H1": {"trend": "ALCISTA", "levels": {"support": [{"price": 99800.5, "touches": 3}], "resistance": []}}},
       "senales": [{"estrategia": "B1 Compra en soporte", "direccion": "BUY", "tf": "M15", "estado": "Confirmada según las reglas",
                    "puntuacion": 62.5, "contratendencia": False, "entrada": [100400.0, 100480.0], "sl": 99700.0,
                    "tp": [101100.0, 101800.0, 102500.0], "rr": [1, 2, 3], "condiciones_faltantes": [], "invalidacion": "x"}],
       "proteccion_riesgo": {"permitido": True, "bloqueos": [], "avisos": []}}


def good(text="El soporte en 99.800,5 y la entrada 100400 coinciden; RSI 3 pasos."):
    return {k: text for k in ai.SECTIONS}


def svc(responder, **kw):
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        return responder(req)
    s = ai.AIService("sk-test", "modelo-x", None, transport=httpx.MockTransport(handler), **kw)
    return s, calls


def ok_resp(sections):
    return lambda req: httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(sections)}}],
                                                 "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


def test_valid_response_and_hash_cache():
    s, calls = svc(ok_resp(good()))
    r = asyncio.run(s.analyze("BTCUSDm", INP, "h1"))
    assert r["status"] == "ok" and r["sections"]["riesgos"]
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert "No inventes" in calls[0]["messages"][0]["content"]
    r2 = asyncio.run(s.analyze("BTCUSDm", INP, "h1"))
    assert len(calls) == 1 and r2["status"] == "ok"           # mismo estado: sin nueva consulta


def test_invented_price_rejected():
    s, _ = svc(ok_resp(good("Objetivo en 105.000 con probabilidad alta")))
    r = asyncio.run(s.analyze("BTCUSDm", INP, "h2"))
    assert r["status"] == "rechazada" and "105000" in r["detail"].replace(".0", "")
    assert r["fallback"]["tendencia_dominante"].startswith("H4+H1: ALCISTA")


def test_api_error_falls_back():
    s, _ = svc(lambda req: httpx.Response(500, json={"error": "x"}))
    r = asyncio.run(s.analyze("BTCUSDm", INP, "h3"))
    assert r["status"] == "error" and r["fallback"]["niveles_importantes"]


def test_min_interval_and_daily_cap():
    t = [1000.0]
    s, calls = svc(ok_resp(good()), clock=lambda: t[0], max_calls_per_day=2)
    asyncio.run(s.analyze("X", INP, "a"))
    r = asyncio.run(s.analyze("X", INP, "b"))                  # cambió pero antes del intervalo
    assert len(calls) == 1 and r.get("stale")
    t[0] += 400
    asyncio.run(s.analyze("X", INP, "c"))
    t[0] += 400
    r = asyncio.run(s.analyze("X", INP, "d"))
    assert len(calls) == 2 and r["status"] == "limite"


def test_number_parsing():
    assert ai._parse_num("100.445,85") == 100445.85 and ai._parse_num("100,445.85") == 100445.85
    assert ai._parse_num("1.234.567") == 1234567 and ai._parse_num("62,5") == 62.5
    assert ai.unknown_numbers({"a": "precio 100.445,85 y 101100"}, INP) == []


def test_disabled_and_endpoint_demo():
    tc = TestClient(create_app(CoreSettings(dashboard_token="t" * 32, demo_mode=True, db_path=":memory:",
                                            openai_api_key=None, _env_file=None), start_source=False))
    r = tc.get("/api/ai?symbol=BTCUSDm", headers={"Authorization": "Bearer " + "t" * 32}).json()["data"]
    assert r["status"] == "desactivada" and r["demo"] is True and set(r["fallback"]) == set(ai.SECTIONS)
