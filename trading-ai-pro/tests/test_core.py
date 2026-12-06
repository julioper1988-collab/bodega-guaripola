import httpx
import pytest
from fastapi.testclient import TestClient

from services.core.app import create_app
from services.core.config import CoreSettings
from services.core.sources import DemoSource, GatewaySource

TOKEN = "t" * 32
H = {"Authorization": f"Bearer {TOKEN}"}


def settings(**kw):
    base = dict(dashboard_token=TOKEN, symbols="BTCUSDm", _env_file=None)
    base.update(kw)
    return CoreSettings(**base)


def test_requires_token_and_gateway_key():
    with pytest.raises(RuntimeError):
        create_app(settings(dashboard_token="x"))
    with pytest.raises(RuntimeError):
        create_app(settings(gateway_api_key=""))


def test_demo_is_labeled_and_auth_enforced():
    app = create_app(settings(demo_mode=True), start_source=False)
    tc = TestClient(app)
    assert tc.get("/api/config").status_code == 401
    assert tc.get("/api/config", headers={"Authorization": "Bearer nope"}).status_code == 401
    cfg = tc.get("/api/config", headers=H).json()
    assert cfg["demo"] is True and cfg["symbols"] == ["BTCUSDm"]
    r = tc.get("/api/candles?symbol=BTCUSDm&tf=M5&count=50", headers=H).json()
    assert r["demo"] is True
    cs = r["data"]["candles"]
    assert len(cs) == 50 and cs[-1]["is_closed"] is False and all(c["is_closed"] for c in cs[:-1])
    assert all(c["low"] <= min(c["open"], c["close"]) and c["high"] >= max(c["open"], c["close"]) for c in cs)
    assert r["data"]["signals_allowed"] is False  # nunca señales con datos demo
    assert tc.get("/api/candles?symbol=XXX&tf=M5", headers=H).status_code == 404
    assert tc.get("/api/candles?symbol=BTCUSDm&tf=W1", headers=H).status_code == 422


def test_static_and_security_headers():
    tc = TestClient(create_app(settings(demo_mode=True), start_source=False))
    r = tc.get("/")
    assert r.status_code == 200 and "Trading AI Pro" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_ws_rejects_bad_token_and_streams_demo():
    tc = TestClient(create_app(settings(demo_mode=True), start_source=False))
    with pytest.raises(Exception):
        with tc.websocket_connect("/api/ws?token=bad") as ws:
            ws.receive_json()
    with tc.websocket_connect(f"/api/ws?token={TOKEN}") as ws:
        msg = ws.receive_json()
        assert msg["demo"] is True and msg["data"]["symbols"][0]["tick"]["bid"] > 0


def _gateway_transport():
    def handler(req: httpx.Request):
        assert req.headers["X-API-Key"] == "k" * 32  # la clave va solo servidor→gateway
        if req.url.path == "/status":
            return httpx.Response(200, json={"terminal": {"connected": True}, "symbols": []})
        if req.url.path == "/symbols/BTCUSDm/candles":
            return httpx.Response(200, json={"candles": [], "status": "OK"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_gateway_proxy_not_demo():
    src = GatewaySource("http://gw", "k" * 32, transport=_gateway_transport())
    tc = TestClient(create_app(settings(gateway_api_key="k" * 32), source=src, start_source=False))
    r = tc.get("/api/status", headers=H).json()
    assert r["demo"] is False and r["gateway_reachable"] is True
    assert tc.get("/api/candles?symbol=BTCUSDm&tf=M1", headers=H).json()["data"]["status"] == "OK"


def test_gateway_down_returns_503():
    def boom(req):
        raise httpx.ConnectError("down")
    src = GatewaySource("http://gw", "k" * 32, transport=httpx.MockTransport(boom))
    tc = TestClient(create_app(settings(gateway_api_key="k" * 32), source=src, start_source=False))
    assert tc.get("/api/status", headers=H).status_code == 503
    assert tc.get("/api/candles?symbol=BTCUSDm&tf=M1", headers=H).status_code == 503


def test_demo_source_ticks_change_version():
    d = DemoSource(["BTCUSDm"])
    v = d.version
    d._tick()
    assert d.version == v + 1
