"""Bucle de sondeo: mantiene el último snapshot por símbolo y reconecta con backoff."""
from __future__ import annotations

import logging
import threading
import time

from . import quality
from .models import DataStatus, GatewayStatus, Issue, SymbolSnapshot, SymbolSpec, TerminalStatus
from .mt5_client import MT5Client, MT5Error, _get

log = logging.getLogger("mt5_gateway.feed")


class FeedService:
    def __init__(self, client: MT5Client, settings):
        self.c = client
        self.s = settings
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._specs: dict[str, SymbolSpec] = {}
        self._last_msc: dict[str, int] = {}
        self._terminal = TerminalStatus(connected=False, last_error="iniciando")
        self._snapshots: dict[str, SymbolSnapshot] = {}
        self.version = 0  # se incrementa en cada cambio (para WS)

    # ---------- ciclo de vida ----------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="mt5-feed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        try:
            self.c.shutdown()
        except Exception:
            pass

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                if not self._terminal.connected:
                    self.c.connect()
                    self._specs = {s: self.c.symbol_spec(s) for s in self.s.symbol_list}
                    log.info("Conectado a MT5")
                    backoff = 1.0
                self.poll_once()
                self._stop.wait(self.s.poll_interval_ms / 1000.0)
            except MT5Error as e:
                log.warning("MT5: %s (reintento en %.0fs)", e, backoff)
                self._mark_disconnected(str(e))
                self._stop.wait(backoff)
                backoff = min(backoff * 2, self.s.reconnect_max_backoff_s)
            except Exception:  # no matar el hilo por errores inesperados
                log.exception("Error inesperado en feed")
                self._mark_disconnected("error inesperado")
                self._stop.wait(backoff)
                backoff = min(backoff * 2, self.s.reconnect_max_backoff_s)

    # ---------- sondeo ----------
    def poll_once(self) -> None:
        term = self.c.terminal_status()
        if not term.connected:
            raise MT5Error(f"Terminal desconectado del servidor: {term.last_error or ''}")
        snaps: dict[str, SymbolSnapshot] = {}
        for sym in self.s.symbol_list:
            spec = self._specs.get(sym) or self.c.symbol_spec(sym)
            self._specs[sym] = spec
            raw = self.c.raw_tick(sym)
            msc = int(_get(raw, "time_msc", 0) or 0) or int(_get(raw, "time", 0)) * 1000
            prev = self._last_msc.get(sym)
            if prev is not None and msc > prev and self.c.offset_source != "config":
                self.c.detect_offset(msc / 1000.0)  # solo con tick que acaba de cambiar
            self._last_msc[sym] = msc
            tick = self.c.tick(sym, spec.point)
            issues = quality.check_tick(
                tick,
                stale_seconds=self.s.stale_tick_seconds,
                offset_known=self.c.offset_hours is not None,
                max_spread_points=self.s.max_spread_points,
            )
            status, allowed = quality.evaluate(True, issues)
            snaps[sym] = SymbolSnapshot(symbol=sym, status=status, signals_allowed=allowed, tick=tick, issues=issues)
        with self._lock:
            changed = snaps != self._snapshots or term != self._terminal
            self._terminal = term
            self._snapshots = snaps
            if changed:
                self.version += 1

    def _mark_disconnected(self, err: str) -> None:
        with self._lock:
            self._terminal = TerminalStatus(connected=False, last_error=err)
            issue = Issue(code="disconnected", severity="error", message=err)
            self._snapshots = {
                s: SymbolSnapshot(symbol=s, status=DataStatus.DISCONNECTED, signals_allowed=False,
                                  tick=(self._snapshots.get(s).tick if self._snapshots.get(s) else None),
                                  issues=[issue])
                for s in self.s.symbol_list
            }
            self.version += 1

    # ---------- lectura ----------
    def status(self) -> GatewayStatus:
        with self._lock:
            return GatewayStatus(
                terminal=self._terminal,
                server_utc_offset_hours=self.c.offset_hours,
                offset_source=self.c.offset_source,
                symbols=list(self._snapshots.values()),
                updated_utc_msc=int(time.time() * 1000),
            )

    def snapshot(self, symbol: str) -> SymbolSnapshot | None:
        with self._lock:
            return self._snapshots.get(symbol)

    def spec(self, symbol: str) -> SymbolSpec | None:
        return self._specs.get(symbol)
