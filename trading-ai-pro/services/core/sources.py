"""Fuentes de datos para el core: gateway MT5 real o DEMO (ficticia, etiquetada)."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import time

import httpx

from services.mt5_gateway.timeframes import TIMEFRAME_SECONDS

log = logging.getLogger("core.sources")


class SourceError(RuntimeError):
    pass


class GatewaySource:
    """Consume el gateway (REST + WS) con la API key del lado servidor. El navegador nunca la ve."""

    demo = False

    def __init__(self, url: str, api_key: str, transport: httpx.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/")
        self.key = api_key
        self.http = httpx.AsyncClient(base_url=self.url, headers={"X-API-Key": api_key},
                                      timeout=10.0, transport=transport)
        self.latest: dict | None = None
        self.reachable = False
        self.version = 0
        self._task: asyncio.Task | None = None
        self._cache: dict[str, tuple[float, dict]] = {}

    async def start(self) -> None:
        self._task = asyncio.create_task(self._stream())

    async def _get(self, path: str, ttl: float = 0, **params) -> dict:
        import time as _t
        key = path + repr(sorted(params.items()))
        hit = self._cache.get(key)
        if ttl and hit and _t.monotonic() - hit[0] < ttl:
            return hit[1]
        try:
            r = await self.http.get(path, params=params or None)
        except httpx.HTTPError as e:
            raise SourceError(f"Gateway no disponible: {e}") from e
        if r.status_code != 200:
            raise SourceError(f"Gateway {r.status_code}: {r.text[:200]}")
        data = r.json()
        if ttl:
            self._cache[key] = (_t.monotonic(), data)
        return data

    async def spec(self, symbol: str) -> dict:
        return await self._get(f"/symbols/{symbol}/spec", ttl=60)

    async def account(self) -> dict:
        return await self._get("/account", ttl=5)

    async def margin(self, symbol: str, direction: str, volume: float, price: float) -> float:
        return (await self._get(f"/symbols/{symbol}/margin", direction=direction, volume=volume, price=price))["margin"]

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        await self.http.aclose()

    def _set(self, status: dict | None, reachable: bool) -> None:
        self.latest, self.reachable = status, reachable
        self.version += 1

    async def _stream(self) -> None:
        import websockets

        ws_url = self.url.replace("http", "ws", 1) + "/ws"
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(ws_url, additional_headers={"X-API-Key": self.key},
                                              open_timeout=10, ping_interval=20) as ws:
                    backoff = 1.0
                    async for msg in ws:
                        self._set(json.loads(msg), True)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Gateway WS no disponible: %s (reintento %.0fs)", e, backoff)
                self._set(self.latest, False)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def status(self) -> dict:
        try:
            r = await self.http.get("/status")
            r.raise_for_status()
            self.reachable = True
            return r.json()
        except httpx.HTTPError as e:
            self.reachable = False
            raise SourceError(f"Gateway no disponible: {e}") from e

    async def candles(self, symbol: str, tf: str, count: int) -> dict:
        try:
            r = await self.http.get(f"/symbols/{symbol}/candles", params={"tf": tf, "count": count})
        except httpx.HTTPError as e:
            raise SourceError(f"Gateway no disponible: {e}") from e
        if r.status_code != 200:
            raise SourceError(f"Gateway {r.status_code}: {r.text[:200]}")
        return r.json()


class DemoSource:
    """DATOS FICTICIOS para desarrollar la interfaz. Nunca usar para decisiones."""

    demo = True

    def __init__(self, symbols: list[str], seed: int = 7, start_price: float = 100_000.0, point: float = 0.01):
        self.symbols = symbols
        self.point = point
        self.rng = random.Random(seed)
        self.price = {s: start_price for s in symbols}
        self.latest: dict | None = None
        self.reachable = True
        self.version = 0
        self._task: asyncio.Task | None = None
        self._tick()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            self._tick()

    def _tick(self) -> None:
        now_ms = int(time.time() * 1000)
        snaps = []
        for s in self.symbols:
            p = self.price[s] * (1 + self.rng.gauss(0, 0.00015))
            self.price[s] = round(p, 2)
            spread = round(self.rng.uniform(800, 1800)) * self.point
            bid = self.price[s]
            snaps.append({
                "symbol": s, "status": "OK", "signals_allowed": False,
                "tick": {"symbol": s, "bid": bid, "ask": round(bid + spread, 2), "last": None,
                         "spread": spread, "spread_points": round(spread / self.point),
                         "volume": None, "volume_real": None, "server_time_msc": now_ms,
                         "utc_time_msc": now_ms, "age_seconds": 0.0},
                "issues": [{"code": "demo", "severity": "warning", "message": "DATOS FICTICIOS (DEMO)"}],
            })
        self.latest = {
            "terminal": {"connected": True, "company": "DEMO", "ping_ms": None},
            "server_utc_offset_hours": 0.0, "offset_source": "demo",
            "symbols": snaps, "updated_utc_msc": now_ms,
        }
        self.version += 1

    async def status(self) -> dict:
        return self.latest

    async def spec(self, symbol: str) -> dict:
        """Especificación FICTICIA tipo BTC (contrato 1, lote mín 0.01)."""
        return {"symbol": symbol, "digits": 2, "point": self.point, "contract_size": 1.0, "volume_min": 0.01,
                "volume_max": 100.0, "volume_step": 0.01, "tick_size": 0.01, "tick_value": 0.01,
                "currency_profit": "USD", "demo": True}

    async def account(self) -> dict:
        return {"login": "DEMO", "server": "DEMO", "currency": "USD", "leverage": 400, "balance": 1000.0,
                "equity": 1000.0, "margin_free": 1000.0, "mode": "DEMO (ficticia)", "demo": True}

    async def margin(self, symbol: str, direction: str, volume: float, price: float) -> float:
        raise SourceError("Sin cálculo de margen en DEMO")

    async def candles(self, symbol: str, tf: str, count: int) -> dict:
        if symbol not in self.price:
            raise SourceError(f"Símbolo no habilitado: {symbol}")
        secs = TIMEFRAME_SECONDS[tf]
        now = int(time.time())
        last_start = now - now % secs
        rng = random.Random(f"{symbol}-{tf}")
        vol = 0.0015 * math.sqrt(secs / 60)
        # Caminata hacia atrás anclada al precio actual
        close = self.price[symbol]
        bars = []
        for i in range(count):
            t = last_start - i * secs
            o = close * (1 + rng.gauss(0, vol))
            hi = max(o, close) * (1 + abs(rng.gauss(0, vol / 2)))
            lo = min(o, close) * (1 - abs(rng.gauss(0, vol / 2)))
            bars.append({"time_utc": t, "server_time": t, "open": round(o, 2), "high": round(hi, 2),
                         "low": round(lo, 2), "close": round(close, 2), "tick_volume": rng.randint(50, 900),
                         "real_volume": 0, "spread_points": 1200, "is_closed": i > 0})
            close = o
        bars.reverse()
        return {"symbol": symbol, "tf": tf, "status": "OK", "signals_allowed": False,
                "issues": [{"code": "demo", "severity": "warning", "message": "DATOS FICTICIOS (DEMO)"}],
                "candles": bars}
