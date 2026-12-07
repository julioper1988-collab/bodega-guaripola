"""Caché de velas por (símbolo, TF) con actualización incremental desde el gateway."""
from __future__ import annotations

import asyncio
import time

from services.mt5_gateway.timeframes import tf_seconds

WARMUP = 1500          # barras extra para que EMA200 converja (ver indicators.py)
MAX_BARS = 4000
FULL_RELOAD_S = 600    # recarga completa periódica (revalida huecos en todo el historial)
MIN_REFRESH_S = 0.5
STATUS_RANK = {"OK": 0, "DEGRADED": 1, "STALE": 2, "INVALID": 3, "DISCONNECTED": 4}


class CandleStore:
    def __init__(self, source, clock=time.monotonic):
        self.src = source
        self.clock = clock
        self._data: dict[tuple[str, str], dict] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    async def get(self, symbol: str, tf: str, need: int) -> dict:
        key = (symbol, tf)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            e = self._data.get(key)
            now = self.clock()
            full = (self.src.demo or e is None or len(e["candles"]) < need
                    or now - e["full_at"] > FULL_RELOAD_S)
            if full:
                r = await self.src.candles(symbol, tf, min(max(need, 2000), MAX_BARS))
                e = {"candles": r["candles"], "full_status": r["status"], "full_issues": r["issues"],
                     "status": r["status"], "issues": r["issues"], "full_at": now, "at": now}
                self._data[key] = e
            elif now - e["at"] >= MIN_REFRESH_S:
                r = await self.src.candles(symbol, tf, 5)
                inc = r["candles"]
                cached = e["candles"]
                if inc and cached and inc[0]["server_time"] > cached[-1]["server_time"] + tf_seconds(tf):
                    r = await self.src.candles(symbol, tf, min(max(need, 2000), MAX_BARS))
                    e.update(candles=r["candles"], full_status=r["status"], full_issues=r["issues"], full_at=now)
                elif inc:
                    first = inc[0]["server_time"]
                    e["candles"] = [c for c in cached if c["server_time"] < first][-(MAX_BARS - len(inc)):] + inc
                e.update(status=r["status"], issues=r["issues"], at=now)
            worst = max(e["status"], e["full_status"], key=lambda s: STATUS_RANK.get(s, 9))
            issues = e["issues"] + [i for i in e["full_issues"] if i not in e["issues"]]
            return {"candles": e["candles"], "status": worst, "issues": issues,
                    "signals_allowed": worst in ("OK", "DEGRADED") and not self.src.demo}
