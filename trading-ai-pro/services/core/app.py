"""API pública del dashboard + estáticos.

Ejecutar:  uvicorn services.core.app:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from services.mt5_gateway.timeframes import TIMEFRAME_SECONDS

from .config import CoreSettings
from .sources import DemoSource, GatewaySource, SourceError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
WEB_DIR = Path(__file__).resolve().parents[2] / "web"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'")


def create_app(settings: CoreSettings | None = None, source=None, start_source: bool = True) -> FastAPI:
    s = settings or CoreSettings()
    if len(s.dashboard_token) < 24:
        raise RuntimeError("CORE_DASHBOARD_TOKEN obligatorio (>= 24 caracteres)")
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
        yield
        if start_source:
            await source.stop()

    app = FastAPI(title="Trading AI Pro", version="0.2.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.source = source

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def _valid(token: str | None) -> bool:
        return bool(token) and secrets.compare_digest(token, s.dashboard_token)

    def auth(authorization: str | None = Header(default=None)) -> None:
        token = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
        if not _valid(token):
            raise HTTPException(401, "No autorizado")

    def envelope(data) -> dict:
        return {"demo": source.demo, "gateway_reachable": source.reachable, "data": data}

    @app.get("/api/config", dependencies=[Depends(auth)])
    def config():
        return {"demo": source.demo, "symbols": s.symbol_list, "timeframes": list(TIMEFRAME_SECONDS)}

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

    @app.websocket("/api/ws")
    async def ws(websocket: WebSocket, token: str | None = Query(default=None)):
        if not _valid(token):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        last = -1
        try:
            while True:
                if source.version != last:
                    last = source.version
                    await websocket.send_json(envelope(source.latest))
                await asyncio.sleep(0.2)
        except (WebSocketDisconnect, RuntimeError):
            return

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def __getattr__(name: str):
    if name == "app":
        return create_app()
    raise AttributeError(name)
