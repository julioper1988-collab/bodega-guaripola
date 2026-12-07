"""API interna del gateway. Escuchar solo en 127.0.0.1 o tras túnel privado.

Ejecutar (Windows):  uvicorn services.mt5_gateway.api:app --host 127.0.0.1 --port 8001
"""
from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect, status

from . import quality
from .config import Settings
from .feed import FeedService
from .models import Candle, GatewayStatus, Issue, SymbolSnapshot, SymbolSpec
from .mt5_client import MT5Client, MT5Error
from .timeframes import TIMEFRAME_SECONDS, tf_seconds

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None, client: MT5Client | None = None, start_feed: bool = True) -> FastAPI:
    settings = settings or Settings()
    if not settings.gateway_api_key or len(settings.gateway_api_key) < 24:
        raise RuntimeError("GATEWAY_API_KEY obligatorio (>= 24 caracteres)")
    client = client or MT5Client(settings)
    feed = FeedService(client, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_feed:
            feed.start()
        yield
        if start_feed:
            await asyncio.to_thread(feed.stop)

    app = FastAPI(title="Trading AI Pro — MT5 Gateway", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.state.feed = feed
    app.state.client = client

    def _check_key(key: str | None) -> None:
        if not key or not secrets.compare_digest(key, settings.gateway_api_key):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "API key inválida")

    def auth(x_api_key: str | None = Header(default=None)) -> None:
        _check_key(x_api_key)

    def _known(symbol: str) -> None:
        if symbol not in settings.symbol_list:
            raise HTTPException(404, f"Símbolo no habilitado: {symbol}")

    @app.get("/health")
    def health():
        st = feed.status()
        return {"connected": st.terminal.connected}

    @app.get("/status", response_model=GatewayStatus, dependencies=[Depends(auth)])
    def get_status():
        return feed.status()

    @app.get("/symbols/{symbol}/spec", response_model=SymbolSpec, dependencies=[Depends(auth)])
    def get_spec(symbol: str):
        _known(symbol)
        spec = feed.spec(symbol)
        if spec is None:
            raise HTTPException(503, "Especificaciones aún no disponibles (MT5 no conectado)")
        return spec

    @app.get("/symbols/{symbol}/tick", response_model=SymbolSnapshot, dependencies=[Depends(auth)])
    def get_tick(symbol: str):
        _known(symbol)
        snap = feed.snapshot(symbol)
        if snap is None:
            raise HTTPException(503, "Sin datos aún")
        return snap

    @app.get("/account", dependencies=[Depends(auth)])
    def account():
        if not feed.status().terminal.connected:
            raise HTTPException(503, "MT5 desconectado")
        try:
            acc = client.account_summary()
        except MT5Error as e:
            raise HTTPException(503, str(e)) from e
        login = str(acc.get("login") or "")
        acc["login"] = ("***" + login[-3:]) if login else None
        acc["mode"] = {0: "DEMO", 1: "CONCURSO", 2: "REAL"}.get(acc.get("trade_mode"), "?")
        return acc

    @app.get("/symbols/{symbol}/margin", dependencies=[Depends(auth)])
    def margin(symbol: str, direction: str = Query(..., pattern="^(BUY|SELL)$"),
               volume: float = Query(..., gt=0, le=1000), price: float = Query(..., gt=0)):
        """Margen vía order_calc_margin (cálculo local del terminal; no envía nada)."""
        _known(symbol)
        try:
            m = client.calc_margin(symbol, direction, volume, price)
        except MT5Error as e:
            raise HTTPException(503, str(e)) from e
        if m is None:
            raise HTTPException(503, "order_calc_margin no disponible")
        return {"symbol": symbol, "direction": direction, "volume": volume, "price": price, "margin": m}

    @app.get("/symbols/{symbol}/candles", dependencies=[Depends(auth)])
    def get_candles(symbol: str, tf: str = Query("M5"), count: int = Query(500, ge=1, le=100_000)):
        _known(symbol)
        if tf not in TIMEFRAME_SECONDS:
            raise HTTPException(422, f"tf inválido. Opciones: {list(TIMEFRAME_SECONDS)}")
        if not feed.status().terminal.connected:
            raise HTTPException(503, "MT5 desconectado")
        try:
            candles: list[Candle] = client.candles(symbol, tf, count)
        except MT5Error as e:
            raise HTTPException(503, str(e)) from e
        issues: list[Issue] = quality.check_candles(candles, tf_seconds(tf), continuous_market=_is_24_7(symbol))
        st, allowed = quality.evaluate(True, issues)
        return {"symbol": symbol, "tf": tf, "status": st, "signals_allowed": allowed,
                "issues": issues, "candles": candles}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket, key: str | None = Query(default=None)):
        try:
            _check_key(key or websocket.headers.get("x-api-key"))
        except HTTPException:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        last = -1
        try:
            while True:
                if feed.version != last:
                    last = feed.version
                    await websocket.send_text(feed.status().model_dump_json())
                await asyncio.sleep(settings.poll_interval_ms / 1000.0)
        except WebSocketDisconnect:
            return

    return app


def _is_24_7(symbol: str) -> bool:
    s = symbol.upper()
    return s.startswith(("BTC", "ETH", "LTC", "XRP", "SOL"))


def __getattr__(name: str):  # `app` perezoso para uvicorn sin crear la app al importar en tests
    if name == "app":
        from services.logs import setup_logging
        setup_logging("gateway")
        return create_app()
    raise AttributeError(name)
