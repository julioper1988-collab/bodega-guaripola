"""API pública del dashboard + estáticos.

Ejecutar:  uvicorn services.core.app:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles

from services.mt5_gateway.timeframes import TIMEFRAME_SECONDS

from . import indicators as ind
from . import lesson, mtf, risk
from .config import CoreSettings
from .sources import DemoSource, GatewaySource, SourceError
from .ai import AIService, build_input, state_hash
from .engine import Engine
from .risk_service import RiskService
from . import backtest
from .news import KINDS, JsonFileProvider, NewsService
from .notifier import EVENTS, Notifier, SystemWatcher
from .audit import AuditLog
from .signals import Journal, SignalManager, SignalRepo
from .store import WARMUP, CandleStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
WEB_DIR = Path(__file__).resolve().parents[2] / "web"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'")


def create_app(settings: CoreSettings | None = None, source=None, start_source: bool = True,
               db_path: str | None = None) -> FastAPI:
    s = settings or CoreSettings()
    if len(s.dashboard_token) < 24:
        raise RuntimeError("CORE_DASHBOARD_TOKEN obligatorio (>= 24 caracteres)")
    if s.env == "prod":  # Fase 9: producción nunca con datos ficticios ni secretos débiles
        problems = [m for bad, m in ((s.demo_mode, "CORE_DEMO_MODE=true"),
                                     (len(s.dashboard_token) < 32, "CORE_DASHBOARD_TOKEN < 32 caracteres"),
                                     (len(s.gateway_api_key or "") < 32, "CORE_GATEWAY_API_KEY < 32 caracteres"),
                                     (s.host not in ("127.0.0.1", "localhost", "::1"), "CORE_HOST expuesto: usar 127.0.0.1 + proxy HTTPS"))
                    if bad]
        if problems:
            raise RuntimeError("Configuración no apta para CORE_ENV=prod: " + "; ".join(problems))
    if source is None:
        if s.demo_mode:
            source = DemoSource(s.symbol_list)
        else:
            if not s.gateway_api_key:
                raise RuntimeError("CORE_GATEWAY_API_KEY obligatorio (o CORE_DEMO_MODE=true)")
            source = GatewaySource(s.gateway_url, s.gateway_api_key)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_source:
            await source.start()
            await engine.start()
            await notifier.start()
            if watcher:
                await watcher.start()
        yield
        if start_source:
            if watcher:
                await watcher.stop()
            await notifier.stop()
            await engine.stop()
            await source.stop()

    app = FastAPI(title="Trading AI Pro", version="0.2.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.source = source
    store = CandleStore(source)
    app.state.store = store
    # Señales DEMO en base separada para no mezclarlas nunca con las reales
    repo = SignalRepo(db_path or (s.db_path.replace(".db", "_demo.db") if source.demo else s.db_path))
    manager = SignalManager(repo)
    risk_svc = RiskService(source, Journal(repo))
    engine = Engine(source, store, manager, s.symbol_list, risk_service=risk_svc)
    app.state.engine, app.state.manager, app.state.risk = engine, manager, risk_svc
    ai_svc = AIService(s.openai_api_key, s.openai_model or "", repo.db, s.openai_base_url,
                       s.ai_min_interval_s, s.ai_max_calls_per_day)
    app.state.ai = ai_svc
    audit = AuditLog(repo.db)
    # ---------- Fase 8: noticias y alertas ----------
    journal = risk_svc.j
    news_svc = NewsService(journal, [JsonFileProvider(s.news_file)], s.news_before_min, s.news_after_min)
    engine.news = news_svc
    vapid = None
    try:
        from . import webpush
        v = journal.get_setting("vapid")
        vapid = webpush.Vapid.from_raw(v["private"]) if v else webpush.Vapid.generate()
        if not v:
            journal.set_setting("vapid", {"private": vapid.raw_private()})
    except ImportError:
        logging.getLogger("core").warning("cryptography no instalado: Web Push desactivado")
    notifier = Notifier(journal, s.telegram_bot_token, s.telegram_chat_id, vapid, s.vapid_subject)
    manager.listeners.append(notifier.on_signal)
    watcher = SystemWatcher(notifier, source, store, risk_svc, news_svc, s.symbol_list) if s.watcher_enabled else None
    app.state.notifier, app.state.news = notifier, news_svc

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                audit.log(request.method, request.url.path, resp.status_code, request.client.host if request.client else "")
        return resp

    def _valid(token: str | None) -> bool:
        return bool(token) and secrets.compare_digest(token, s.dashboard_token)

    fails: dict[str, list[float]] = {}

    def auth(request: Request, authorization: str | None = Header(default=None)) -> None:
        ip = request.client.host if request.client else "?"
        now = time.time()
        recent = [t for t in fails.get(ip, []) if now - t < 900]
        if len(recent) >= 10:  # fuerza bruta: 10 fallos en 15 min bloquean la IP 15 min
            raise HTTPException(429, "Demasiados intentos fallidos; espere 15 minutos")
        token = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
        if not _valid(token):
            fails[ip] = recent + [now]
            if len(fails[ip]) in (5, 10):
                logging.getLogger("core.auth").warning("Accesos fallidos desde %s: %d", ip, len(fails[ip]))
            raise HTTPException(401, "No autorizado")
        fails.pop(ip, None)

    def envelope(data) -> dict:
        return {"demo": source.demo, "gateway_reachable": source.reachable, "data": data,
                "signals_version": manager.version, "engine": engine.status, "notif_seq": notifier.seq}

    @app.get("/api/config", dependencies=[Depends(auth)])
    def config():
        return {"demo": source.demo, "symbols": s.symbol_list, "timeframes": list(TIMEFRAME_SECONDS), "env": s.env}

    @app.get("/api/health")
    def health():
        """Sin autenticación y sin datos sensibles: para monitoreo externo."""
        st = source.latest or {}
        ages = [(x.get("tick") or {}).get("age_seconds") for x in st.get("symbols", [])]
        ages = [a for a in ages if a is not None]
        ok = bool(source.reachable and st.get("terminal", {}).get("connected")) and engine._task is not None
        return {"ok": ok, "env": s.env, "demo": source.demo, "gateway_reachable": source.reachable,
                "terminal_connected": bool(st.get("terminal", {}).get("connected")),
                "max_tick_age_s": max(ages) if ages else None, "engine_running": engine._task is not None,
                "statuses": {x["symbol"]: x.get("status") for x in st.get("symbols", [])}}

    @app.get("/api/audit", dependencies=[Depends(auth)])
    def audit_list(limit: int = Query(200, ge=1, le=2000)):
        return envelope(audit.list(limit))

    @app.get("/api/status", dependencies=[Depends(auth)])
    async def status():
        try:
            return envelope(await source.status())
        except SourceError as e:
            raise HTTPException(503, str(e)) from e

    @app.get("/api/candles", dependencies=[Depends(auth)])
    async def candles(symbol: str, tf: str = "M5", count: int = Query(500, ge=10, le=5000)):
        if symbol not in s.symbol_list:
            raise HTTPException(404, "Símbolo no habilitado")
        if tf not in TIMEFRAME_SECONDS:
            raise HTTPException(422, "Temporalidad inválida")
        try:
            return envelope(await source.candles(symbol, tf, count))
        except SourceError as e:
            raise HTTPException(503, str(e)) from e

    def params(
        rsi_n: int = Query(14, ge=2, le=100), atr_n: int = Query(14, ge=2, le=100),
        atr_method: str = Query("sma", pattern="^(sma|wilder)$"), adx_n: int = Query(14, ge=2, le=100),
        macd_fast: int = Query(12, ge=2, le=100), macd_slow: int = Query(26, ge=3, le=200),
        macd_signal: int = Query(9, ge=2, le=100), macd_signal_method: str = Query("sma", pattern="^(sma|ema)$"),
        bb_n: int = Query(20, ge=2, le=200), bb_k: float = Query(2.0, gt=0, le=5),
        pivot_k: int = Query(3, ge=1, le=10),
    ) -> mtf.Params:
        if macd_fast >= macd_slow:
            raise HTTPException(422, "macd_fast debe ser < macd_slow")
        return mtf.Params(rsi_n=rsi_n, atr_n=atr_n, atr_method=atr_method, adx_n=adx_n, macd_fast=macd_fast,
                          macd_slow=macd_slow, macd_signal=macd_signal, macd_signal_method=macd_signal_method,
                          bb_n=bb_n, bb_k=bb_k, pivot_k=pivot_k)

    def _check_sym_tf(symbol: str, tf: str) -> None:
        if symbol not in s.symbol_list:
            raise HTTPException(404, "Símbolo no habilitado")
        if tf not in TIMEFRAME_SECONDS:
            raise HTTPException(422, "Temporalidad inválida")

    @app.get("/api/chart", dependencies=[Depends(auth)])
    async def chart(symbol: str, tf: str = "M5", count: int = Query(500, ge=10, le=2500),
                    p: mtf.Params = Depends(params)):
        """Velas + series de indicadores (incluye la vela abierta: valores de la última barra pueden cambiar)."""
        _check_sym_tf(symbol, tf)
        try:
            d = await store.get(symbol, tf, count + WARMUP)
        except SourceError as e:
            raise HTTPException(503, str(e)) from e
        cs = d["candles"]

        def work():
            series = mtf.compute(cs, p)
            keys = [f"ema{n}" for n in mtf.EMA_PERIODS] + ["rsi", "atr", "adx", "pdi", "ndi", "macd",
                    "macd_signal", "macd_hist", "bb_mid", "bb_upper", "bb_lower", "vwap"]
            return {k: ind.to_list(series[k][-count:]) for k in keys}

        series = await asyncio.to_thread(work)
        return envelope({"symbol": symbol, "tf": tf, "status": d["status"], "issues": d["issues"],
                         "signals_allowed": d["signals_allowed"], "candles": cs[-count:],
                         "indicators": series, "params": p.__dict__,
                         "notes": {"vwap": "aproximado: usa volumen de ticks", "volume": "volumen de ticks"}})

    @app.get("/api/analysis", dependencies=[Depends(auth)])
    async def analysis(symbol: str, p: mtf.Params = Depends(params)):
        """Tendencia por temporalidad calculada SOLO con velas cerradas."""
        _check_sym_tf(symbol, "M5")
        per_tf = await engine.analysis(symbol, p)
        return envelope({"symbol": symbol, "timeframes": per_tf, "summary": mtf.summarize(per_tf),
                         "lessons": {tf: lesson.read(per_tf, tf) for tf in per_tf}})

    @app.get("/api/signals", dependencies=[Depends(auth)])
    def signals(symbol: str | None = None, scope: str = Query("active", pattern="^(active|history|all)$"),
                limit: int = Query(200, ge=1, le=1000)):
        active = {"active": True, "history": False, "all": None}[scope]
        return envelope({"signals": repo.list(symbol, active, limit), "discarded": engine.discarded[-20:]})

    @app.get("/api/signals/{sid}", dependencies=[Depends(auth)])
    def signal_detail(sid: str):
        sig = repo.get(sid)
        if not sig:
            raise HTTPException(404, "Señal no encontrada")
        return envelope({"signal": sig, "events": repo.events(sid)})

    # ---------- Fase 6: IA ----------
    @app.get("/api/ai", dependencies=[Depends(auth)])
    async def ai(symbol: str, force: bool = False):
        _check_sym_tf(symbol, "M5")
        snap = next((x for x in (source.latest or {}).get("symbols", []) if x["symbol"] == symbol), None)
        per_tf = await engine.analysis(symbol, mtf.Params())
        an = {"timeframes": per_tf, "summary": mtf.summarize(per_tf)}
        sigs = [x for x in manager.active.values() if x["symbol"] == symbol]
        guard = (await risk_svc.status())["guard"]
        inp = build_input(symbol, snap, an, sigs, guard, source.demo, news_svc.upcoming(symbol, hours=24, past_hours=2))
        atr = (per_tf.get("M15") or {}).get("atr")
        h = state_hash(inp, 0.5 * atr if atr else None)
        return envelope(await ai_svc.analyze(symbol, inp, h, force=force))

    # ---------- Fase 5: riesgo ----------
    @app.get("/api/risk/status", dependencies=[Depends(auth)])
    async def risk_status():
        return envelope(await risk_svc.status())

    @app.put("/api/risk/settings", dependencies=[Depends(auth)])
    async def risk_settings(body: dict = Body(...)):
        st, errs = risk_svc.save_settings(body)
        if errs:
            raise HTTPException(422, "; ".join(errs))
        return envelope(st.dict())

    @app.post("/api/risk/calc", dependencies=[Depends(auth)])
    async def risk_calc(body: RiskCalcIn):
        if body.symbol not in s.symbol_list:
            raise HTTPException(404, "Símbolo no habilitado")
        snap = next((x for x in (source.latest or {}).get("symbols", []) if x["symbol"] == body.symbol), None)
        sp = snap["tick"]["spread_points"] if snap and snap.get("tick") else None
        return envelope(await risk_svc.calc(body.symbol, body.direction, body.entry, body.stop_loss,
                                            [body.tp1, body.tp2, body.tp3], spread_points=sp))

    @app.get("/api/trades", dependencies=[Depends(auth)])
    def trades():
        ticks = {x["symbol"]: x.get("tick") for x in (getattr(source, "latest", None) or {}).get("symbols", [])}
        out = []
        for t in risk_svc.j.trades():
            tk = ticks.get(t["symbol"])
            if not t.get("closed_at") and tk:
                t = {**t, "hint": risk.manage_hint(t["direction"], t["entry_price"], t["stop_loss"],
                                                   t.get("take_profit"), tk["bid"], tk["ask"])}
            out.append(t)
        return envelope({"trades": out})

    @app.post("/api/trades", dependencies=[Depends(auth)])
    async def open_trade(body: TradeIn):
        if body.symbol not in s.symbol_list:
            raise HTTPException(404, "Símbolo no habilitado")
        if (body.direction == "BUY") != (body.entry_price > body.stop_loss):
            raise HTTPException(422, "SL del lado incorrecto")
        try:
            return envelope(await risk_svc.open_trade(body.model_dump()))
        except ValueError as e:
            raise HTTPException(503, str(e)) from e

    @app.post("/api/trades/{tid}/close", dependencies=[Depends(auth)])
    async def close_trade(tid: str, body: TradeCloseIn):
        try:
            return envelope(await risk_svc.close_trade(tid, body.exit_price))
        except KeyError:
            raise HTTPException(404, "Operación no encontrada") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    # ---------- Fase 7: backtesting y estadísticas ----------
    bt_repo = backtest.BacktestRepo(repo.db)
    bt_lock = asyncio.Lock()

    @app.post("/api/backtest", dependencies=[Depends(auth)])
    async def run_backtest(body: BacktestIn):
        if body.symbol not in s.symbol_list:
            raise HTTPException(404, "Símbolo no habilitado")
        bp = backtest.BTParams(**body.model_dump(exclude={"symbol", "bars"}))
        errs = bp.validate()
        if errs:
            raise HTTPException(422, "; ".join(errs))
        if bt_lock.locked():
            raise HTTPException(409, "Ya hay un backtest en curso")
        async with bt_lock:
            try:
                spec = await source.spec(body.symbol)
                secs = TIMEFRAME_SECONDS[bp.tf]
                data = {}
                for tf in backtest.needed_tfs(bp):
                    cnt = min(100_000, body.bars * secs // TIMEFRAME_SECONDS[tf] + bp.warmup + 300)
                    data[tf] = (await source.candles(body.symbol, tf, cnt))["candles"]
            except SourceError as e:
                raise HTTPException(503, str(e)) from e
            try:
                res = await asyncio.to_thread(backtest.run_from_candles, body.symbol, data, spec, bp,
                                              None, None, source.demo)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
            res["id"] = bt_repo.save(res)
        return envelope(res)

    @app.get("/api/backtest", dependencies=[Depends(auth)])
    def list_backtests(limit: int = Query(20, ge=1, le=100)):
        return envelope(bt_repo.list(limit))

    @app.get("/api/backtest/{rid}", dependencies=[Depends(auth)])
    def get_backtest(rid: str):
        r = bt_repo.get(rid)
        if r is None:
            raise HTTPException(404, "No encontrado")
        return envelope(r)

    @app.get("/api/stats", dependencies=[Depends(auth)])
    def stats(symbol: str | None = None, risk_usd: float = Query(100.0, gt=0)):
        return envelope(backtest.live_report(repo.list(symbol, False, 5000), risk_usd))

    # ---------- Fase 8: alertas ----------
    @app.get("/api/notify/config", dependencies=[Depends(auth)])
    def notify_config():
        return envelope({"config": notifier.config(), "events": EVENTS, "telegram_configured": notifier.telegram_ok,
                         "push_available": vapid is not None, "push_public_key": vapid.public_b64u() if vapid else None,
                         "push_subscriptions": len(notifier.subs()), "errors": list(notifier.last_errors)})

    @app.put("/api/notify/config", dependencies=[Depends(auth)])
    def notify_save(body: dict = Body(...)):
        return envelope(notifier.save_config(body))

    @app.post("/api/notify/test", dependencies=[Depends(auth)])
    def notify_test():
        it = notifier.emit("prueba", ("[DEMO] " if source.demo else "") + "Alerta de prueba",
                           "Si ve este mensaje, el canal funciona.", key=f"test|{time.time()}", force=True)
        return envelope(it)

    @app.get("/api/notifications", dependencies=[Depends(auth)])
    def notifications(after: int = 0):
        return envelope(notifier.since(after))

    @app.post("/api/push/subscribe", dependencies=[Depends(auth)])
    def push_subscribe(body: PushSubIn):
        if vapid is None:
            raise HTTPException(503, "Web Push no disponible (falta cryptography)")
        if not body.endpoint.startswith("https://"):
            raise HTTPException(422, "endpoint debe ser https")
        return envelope({"subscriptions": notifier.add_sub(body.model_dump())})

    @app.post("/api/push/unsubscribe", dependencies=[Depends(auth)])
    def push_unsubscribe(body: dict = Body(...)):
        notifier.remove_sub(str(body.get("endpoint", "")))
        return envelope({"subscriptions": len(notifier.subs())})

    # ---------- noticias ----------
    @app.get("/api/news", dependencies=[Depends(auth)])
    def news(symbol: str | None = None, hours: float = Query(48, gt=0, le=24 * 30)):
        return envelope({"items": news_svc.upcoming(symbol, hours), "active": news_svc.warnings(symbol) if symbol else [],
                         "kinds": KINDS, "window_min": [s.news_before_min, s.news_after_min]})

    @app.post("/api/news", dependencies=[Depends(auth)])
    def news_add(body: dict = Body(...)):
        try:
            return envelope(news_svc.add(body))
        except (KeyError, ValueError, TypeError) as e:
            raise HTTPException(422, f"Noticia inválida: {e}") from e

    @app.delete("/api/news/{nid}", dependencies=[Depends(auth)])
    def news_delete(nid: str):
        if not news_svc.delete(nid):
            raise HTTPException(404, "No encontrada")
        return envelope({"ok": True})

    @app.websocket("/api/ws")
    async def ws(websocket: WebSocket, token: str | None = Query(default=None)):
        if not _valid(token):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        last = None
        try:
            while True:
                if (source.version, manager.version) != last:
                    last = (source.version, manager.version)
                    await websocket.send_json(envelope(source.latest))
                await asyncio.sleep(0.2)
        except (WebSocketDisconnect, RuntimeError):
            return

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


class RiskCalcIn(BaseModel):
    symbol: str
    direction: str = Field(pattern="^(BUY|SELL)$")
    entry: float = Field(gt=0)
    stop_loss: float = Field(gt=0)
    tp1: float | None = Field(default=None, gt=0)
    tp2: float | None = Field(default=None, gt=0)
    tp3: float | None = Field(default=None, gt=0)


class TradeIn(BaseModel):
    """Operación REAL ejecutada manualmente por el usuario en MT5 (el sistema no envía órdenes)."""
    symbol: str
    direction: str = Field(pattern="^(BUY|SELL)$")
    volume: float = Field(gt=0, le=1000)
    entry_price: float = Field(gt=0)
    stop_loss: float = Field(gt=0)
    take_profit: float | None = Field(default=None, gt=0)
    signal_id: str | None = None
    notes: str = Field(default="", max_length=500)


class BacktestIn(BaseModel):
    symbol: str
    style: str = Field("intraday", pattern="^(intraday|scalping)$")
    tf: str = "M15"
    bars: int = Field(5000, ge=500, le=50_000)
    spread_min_points: float = Field(0.0, ge=0)
    slippage_points: float = Field(0.0, ge=0)
    commission_per_lot: float = Field(0.0, ge=0)
    risk_usd: float = Field(100.0, gt=0)
    min_score: float = Field(0.0, ge=0, le=100)
    strategies: list[str] | None = None
    warmup: int = Field(500, ge=250, le=5000)


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class PushSubIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: PushKeys


class TradeCloseIn(BaseModel):
    exit_price: float = Field(gt=0)


def __getattr__(name: str):
    if name == "app":
        from services.logs import setup_logging
        setup_logging("core")
        return create_app()
    raise AttributeError(name)
