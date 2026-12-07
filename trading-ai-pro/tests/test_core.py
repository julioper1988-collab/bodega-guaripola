import httpx
import pytest
from fastapi.testclient import TestClient

from services.core.app import create_app
from services.core.config import CoreSettings
from services.core.sources import DemoSource, GatewaySource

TOKEN = "t" * 32
H = {"Authorization": f"Bearer {TOKEN}"}


def settings(**kw):
    base = dict(dashboard_token=TOKEN, symbols="BTCUSDm", db_path=":memory:", _env_file=None)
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


# ---------- Fase 3 ----------
import asyncio

from services.core.store import CandleStore


class SeqSource:
    """Fuente sintética: velas M1 consecutivas; `now_bar` controla la última."""
    demo = False

    def __init__(self):
        self.now_bar = 3000
        self.calls = []

    async def candles(self, symbol, tf, count):
        self.calls.append(count)
        start = self.now_bar - count + 1
        cs = [{"time_utc": i * 60, "server_time": i * 60, "open": i, "high": i + 1, "low": i - 1,
               "close": i + 0.5, "tick_volume": 1, "is_closed": i < self.now_bar} for i in range(start, self.now_bar + 1)]
        return {"candles": cs, "status": "OK", "issues": []}


def test_store_incremental_merge_and_gap_reload():
    src = SeqSource()
    t = [0.0]
    st = CandleStore(src, clock=lambda: t[0])
    run = asyncio.run
    d = run(st.get("X", "M1", 2000))
    assert src.calls == [2000] and len(d["candles"]) == 2000
    t[0] = 1; src.now_bar += 2
    d = run(st.get("X", "M1", 2000))
    assert src.calls[-1] == 5
    times = [c["server_time"] for c in d["candles"]]
    assert times == sorted(set(times)) and times[-1] == src.now_bar * 60
    assert all(c["is_closed"] for c in d["candles"][:-1]) and not d["candles"][-1]["is_closed"]
    t[0] = 2; src.now_bar += 50  # hueco > 5 barras → recarga completa
    run(st.get("X", "M1", 2000))
    assert src.calls[-2:] == [5, 2000]
    t[0] = 2.1  # < MIN_REFRESH → caché
    n = len(src.calls)
    run(st.get("X", "M1", 2000))
    assert len(src.calls) == n


def test_chart_and_analysis_demo():
    tc = TestClient(create_app(settings(demo_mode=True), start_source=False))
    r = tc.get("/api/chart?symbol=BTCUSDm&tf=M15&count=300", headers=H).json()
    d = r["data"]
    assert r["demo"] and len(d["candles"]) == 300 and len(d["indicators"]["ema200"]) == 300
    assert d["indicators"]["ema200"][-1] is not None and d["signals_allowed"] is False
    a = tc.get("/api/analysis?symbol=BTCUSDm", headers=H).json()["data"]
    assert set(a["timeframes"]) == {"M1", "M5", "M15", "M30", "H1", "H4", "D1"}
    for v in a["timeframes"].values():
        assert v["reliable"] is False  # demo nunca es confiable
        assert v["trend"] in ("ALCISTA", "BAJISTA", "LATERAL", "TRANSICION", "INSUFICIENTE")
    assert "principal" in a["summary"]
    assert tc.get("/api/chart?symbol=BTCUSDm&tf=M5&macd_fast=30&macd_slow=26", headers=H).status_code == 422
    assert tc.get("/api/chart?symbol=BTCUSDm&tf=M5&atr_method=xx", headers=H).status_code == 422


def test_engine_demo_signals_endpoint():
    app = create_app(settings(demo_mode=True), start_source=False)
    eng = app.state.engine
    asyncio.run(eng.step())
    assert eng.status["BTCUSDm"]["active"] is True
    tc = TestClient(app)
    r = tc.get("/api/signals?symbol=BTCUSDm", headers=H).json()
    assert r["demo"] is True and "signals" in r["data"]
    for sg in r["data"]["signals"]:
        assert sg["demo"] is True and "DEMO" in sg["warnings"][0]
        assert 0 <= sg["score"] <= 100 and sg["timeframe"] in ("M1", "M5", "M15", "M30")
        d = tc.get(f"/api/signals/{sg['id']}", headers=H).json()["data"]
        assert d["events"][0]["seq"] == 1
    assert tc.get("/api/signals/nope", headers=H).status_code == 404
    print("señales demo:", len(r["data"]["signals"]))


def test_engine_suspended_when_data_not_allowed():
    src = DemoSource(["BTCUSDm"])
    src.demo = False                      # simula fuente real con datos STALE
    src.latest["symbols"][0]["signals_allowed"] = False
    src.latest["symbols"][0]["status"] = "STALE"
    app = create_app(settings(gateway_api_key="k" * 32), source=src, start_source=False)
    asyncio.run(app.state.engine.step())
    st = app.state.engine.status["BTCUSDm"]
    assert st["active"] is False and "STALE" in st["reason"]
    assert app.state.manager.active == {}


def test_backtest_and_stats_endpoints_demo():
    tc = TestClient(create_app(settings(demo_mode=True), start_source=False))
    body = {"symbol": "BTCUSDm", "style": "intraday", "tf": "M15", "bars": 800, "warmup": 300}
    r = tc.post("/api/backtest", json=body, headers=H)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["demo"] and any("DEMO" in n for n in d["notes"])
    assert tc.get("/api/backtest", headers=H).json()["data"][0]["id"] == d["id"]
    assert tc.get(f"/api/backtest/{d['id']}", headers=H).json()["data"]["symbol"] == "BTCUSDm"
    assert tc.post("/api/backtest", json={**body, "tf": "M1"}, headers=H).status_code == 422
    assert tc.get("/api/stats", headers=H).json()["data"]["report"]["total"]["trades"] >= 0


def test_prod_guardrails():
    with pytest.raises(RuntimeError, match="DEMO"):
        create_app(settings(env="prod", demo_mode=True, gateway_api_key="k" * 40))
    with pytest.raises(RuntimeError, match="GATEWAY"):
        create_app(settings(env="prod", gateway_api_key="short-key-but-24-chars-xx"))
    with pytest.raises(RuntimeError, match="HOST"):
        create_app(settings(env="prod", gateway_api_key="k" * 40, host="0.0.0.0"))
    app = create_app(settings(env="prod", gateway_api_key="k" * 40), start_source=False)
    assert TestClient(app).get("/api/config", headers=H).json()["env"] == "prod"


def test_health_audit_and_bruteforce_lockout():
    tc = TestClient(create_app(settings(demo_mode=True), start_source=False))
    h = tc.get("/api/health").json()
    assert h["demo"] is True and "dashboard_token" not in str(h) and h["engine_running"] is False
    tc.put("/api/risk/settings", json={"risk_pct": 0.5}, headers=H)
    a = tc.get("/api/audit", headers=H).json()["data"]
    assert a[0]["method"] == "PUT" and a[0]["path"] == "/api/risk/settings"
    for _ in range(10):
        assert tc.get("/api/config", headers={"Authorization": "Bearer malo"}).status_code == 401
    assert tc.get("/api/config", headers=H).status_code == 429     # IP bloqueada aunque el token sea válido


def test_rotating_logs(tmp_path):
    import logging
    from services.logs import setup_logging
    setup_logging("unit", str(tmp_path))
    setup_logging("unit", str(tmp_path))            # idempotente
    logging.getLogger("x").warning("hola-log")
    root = logging.getLogger()
    fh = [hd for hd in root.handlers if getattr(hd, "baseFilename", "").endswith("unit.log")]
    assert len(fh) == 1
    fh[0].flush()
    assert "hola-log" in (tmp_path / "unit.log").read_text(encoding="utf-8")
    root.removeHandler(fh[0])
    fh[0].close()
