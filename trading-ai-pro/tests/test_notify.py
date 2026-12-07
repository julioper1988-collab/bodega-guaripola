"""Fase 8: alertas, Web Push y noticias. Sin red: transportes simulados."""
import asyncio
import base64
import json
import os

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from services.core import webpush
from services.core.news import NewsService, validate
from services.core.notifier import Notifier, SystemWatcher
from services.core.signals import Journal, SignalManager, SignalRepo


def journal():
    return Journal(SignalRepo(":memory:"))


# ---------------- Web Push ----------------
def test_webpush_roundtrip_and_vapid():
    ua = ec.generate_private_key(ec.SECP256R1())
    auth = os.urandom(16)
    sub = {"endpoint": "https://push.example.com/abc",
           "keys": {"p256dh": webpush.b64u(webpush._pub_bytes(ua.public_key())), "auth": webpush.b64u(auth)}}
    v = webpush.Vapid.generate()
    url, headers, body = webpush.request(sub, {"title": "hola", "body": "ñ"}, v, "mailto:x@example.invalid", now=1000)
    assert url == sub["endpoint"] and headers["Content-Encoding"] == "aes128gcm"
    assert json.loads(webpush.decrypt(body, ua, auth)) == {"title": "hola", "body": "ñ"}
    # JWT ES256 verificable con la clave pública publicada
    t = headers["Authorization"].split("t=")[1].split(",")[0]
    h, c, sig = t.split(".")
    claims = json.loads(webpush.unb64u(c))
    assert claims["aud"] == "https://push.example.com" and claims["exp"] == 1000 + 12 * 3600
    raw = webpush.unb64u(sig)
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.unb64u(v.public_b64u()))
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{h}.{c}".encode(), ec.ECDSA(hashes.SHA256()))
    assert webpush.Vapid.from_raw(v.raw_private()).public_b64u() == v.public_b64u()
    with pytest.raises(ValueError):
        webpush.request({**sub, "endpoint": "http://x"}, {}, v, "mailto:a@b.c")


# ---------------- Notifier ----------------
SIG = {"id": "s1", "symbol": "BTCUSDm", "timeframe": "M15", "direction": "BUY", "strategy_code": "B2",
       "strategy_name": "Compra por ruptura", "score": 72.0, "entry_low": 100000.0, "entry_high": 100100.0,
       "stop_loss": 99500.0, "tp1": 100600.0, "tp2": 101100.0, "tp3": 101600.0, "rr2": 2.0, "demo": True,
       "state_label": "Confirmada"}


def test_signal_events_dedup_and_filters():
    n = Notifier(journal())
    n.on_signal(SIG, "CONFIRMADA", {"reason": "detectada"})
    n.on_signal(SIG, "CONFIRMADA", {"reason": "detectada"})       # duplicado
    n.on_signal({**SIG, "id": "s2", "score": 30}, "CONFIRMADA", {})  # bajo puntuación mínima
    n.on_signal(SIG, "SL_ALCANZADO", {})
    n.on_signal(SIG, "EXPIRADA", {})                                # desactivado por defecto
    kinds = [x["kind"] for x in n.since(0)]
    assert kinds == ["confirmada", "sl"]
    it = n.since(0)[0]
    assert it["title"].startswith("[DEMO] BUY BTCUSDm") and "hipotética" in it["body"] and "100.000,00" in it["body"]
    n.save_config({"events": {"expirada": True}, "min_score": 20})
    n.on_signal({**SIG, "id": "s3"}, "EXPIRADA", {})
    n.on_signal({**SIG, "id": "s2", "score": 30}, "CONFIRMADA", {})
    assert [x["kind"] for x in n.since(2)] == ["expirada", "confirmada"]


def test_manager_listener_never_breaks_state_machine():
    m = SignalManager(SignalRepo(":memory:"))
    m.listeners.append(lambda *a: 1 / 0)
    seen = []
    m.listeners.append(lambda sig, state, d: seen.append(state))
    sig = {"id": "x", "base_key": "b", "dedup_key": "b#1", "symbol": "S", "timeframe": "M5", "detected_at": 1, "seq": 0}
    m.active["x"] = sig
    m._event(sig, "INVALIDADA", 5, 1.0, "BID", reason="test")
    assert seen == ["INVALIDADA"] and "x" not in m.active


def test_telegram_push_and_rate_limit():
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        if "push.example" in str(req.url):
            return httpx.Response(410)
        return httpx.Response(200, json={"ok": True})

    async def go():
        ua = ec.generate_private_key(ec.SECP256R1())
        n = Notifier(journal(), "TOKEN", "123", webpush.Vapid.generate(), transport=httpx.MockTransport(handler),
                     telegram_base="https://tg.example")
        n.add_sub({"endpoint": "https://push.example/1",
                   "keys": {"p256dh": webpush.b64u(webpush._pub_bytes(ua.public_key())), "auth": webpush.b64u(b"0" * 16)}})
        n.save_config({"rate_per_min": 2})
        await n.start()
        for i in range(4):
            n.emit("datos", f"t{i}", "b", key=f"k{i}")
        await asyncio.sleep(0.2)
        await n.stop()
        return n

    n = asyncio.run(go())
    tg = [c for c in calls if "tg.example" in str(c.url)]
    assert len(tg) == 2                                    # límite por minuto
    assert json.loads(tg[0].content)["chat_id"] == "123" and "/botTOKEN/sendMessage" in str(tg[0].url)
    assert n.subs() == []                                  # 410: suscripción eliminada
    assert len(n.since(0)) == 4                            # el dashboard recibe todas


class Src:
    demo = False
    reachable = True

    def __init__(self):
        self.latest = {"terminal": {"connected": True},
                       "symbols": [{"symbol": "BTCUSDm", "status": "OK", "issues": [], "tick": {"spread_points": 900}}]}


def test_system_watcher_transitions():
    async def go():
        n = Notifier(journal())
        src = Src()
        w = SystemWatcher(n, src, None, None, None, ["BTCUSDm"])
        w._vol_t = 1e18
        await w.check()
        assert n.since(0) == []                             # estado inicial: sin alerta
        src.latest["terminal"]["connected"] = False
        src.latest["symbols"][0]["status"] = "STALE"
        src.latest["symbols"][0]["issues"] = [{"code": "high_spread", "message": "Spread 3000 pts > 2000"}]
        await w.check()
        await w.check()                                     # sin cambios: sin repetir
        titles = [x["title"] for x in n.since(0)]
        assert titles == ["MT5 desconectado", "BTCUSDm: datos STALE", "BTCUSDm: spread elevado"]
        src.latest["terminal"]["connected"] = True
        await w.check()
        assert n.since(0)[-1]["title"] == "MT5 reconectado"
    asyncio.run(go())


# ---------------- Noticias ----------------
def test_news_window_and_validation(tmp_path):
    now = [1_800_000_000]
    f = tmp_path / "cal.json"
    f.write_text(json.dumps([{"time_utc": now[0] + 3600, "title": "FOMC", "impact": "alto", "kind": "dato",
                              "assets": ["USD"]}]), encoding="utf-8")
    from services.core.news import JsonFileProvider
    ns = NewsService(journal(), [JsonFileProvider(str(f))], 30, 15, clock=lambda: now[0])
    ns.add({"time_utc": now[0] + 600, "title": "Rumor ETF", "impact": "alto", "kind": "rumor", "assets": ["BTC"],
            "source": "X"})
    ns.add({"time_utc": now[0] + 300, "title": "Dato menor", "impact": "bajo", "kind": "dato"})
    assert [x["title"] for x in ns.upcoming("BTCUSDm")] == ["Dato menor", "Rumor ETF", "FOMC"]
    w = ns.warnings("BTCUSDm")
    assert len(w) == 1 and "en 10 min" in w[0] and "Rumor" in w[0]
    now[0] += 3600                                         # ahora es la hora del FOMC; el rumor fue hace 50 min
    assert [x["title"] for x in ns.active("BTCUSDm")] == ["FOMC"]
    assert ns.active("EURJPY") == []
    for bad in ({"time_utc": 1, "title": "x", "impact": "enorme", "kind": "dato"},
                {"time_utc": 1, "title": "", "impact": "alto", "kind": "dato"},
                {"time_utc": 1, "title": "x", "impact": "alto", "kind": "opinion"}):
        with pytest.raises(ValueError):
            validate(bad)
    nid = ns.upcoming(None, past_hours=48)[0]["id"]
    assert ns.delete(nid) and not ns.delete(nid)
    f.write_text("{no json", encoding="utf-8")
    assert any(x.get("error") for x in ns.items())          # proveedor roto: se informa, no se inventa


def test_endpoints_demo():
    from fastapi.testclient import TestClient
    from services.core.app import create_app
    from tests.test_core import H, settings
    tc = TestClient(create_app(settings(demo_mode=True), start_source=False))
    cfg = tc.get("/api/notify/config", headers=H).json()["data"]
    assert cfg["push_available"] and not cfg["telegram_configured"] and len(base64.urlsafe_b64decode(cfg["push_public_key"] + "=")) == 65
    assert tc.put("/api/notify/config", json={"min_score": 80}, headers=H).json()["data"]["min_score"] == 80
    t = tc.post("/api/notify/test", headers=H).json()["data"]
    assert t["kind"] == "prueba" and t["title"].startswith("[DEMO]")
    assert tc.get("/api/notifications?after=0", headers=H).json()["data"][0]["seq"] == t["seq"]
    assert tc.post("/api/push/subscribe", json={"endpoint": "http://x", "keys": {"p256dh": "a", "auth": "b"}},
                   headers=H).status_code == 422
    r = tc.post("/api/news", json={"time_utc": 1_900_000_000, "title": "CPI", "impact": "alto", "kind": "dato",
                                   "assets": ["USD"]}, headers=H)
    assert r.status_code == 200
    assert tc.post("/api/news", json={"title": "x"}, headers=H).status_code == 422
    d = tc.get("/api/news?symbol=BTCUSDm&hours=720", headers=H).json()["data"]
    assert d["items"] == [] and d["active"] == []           # evento lejano (2030): fuera de la ventana
