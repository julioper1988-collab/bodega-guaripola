"""Cliente de solo lectura sobre el paquete oficial MetaTrader5 (Windows).

Reglas:
- Este módulo NO expone funciones de envío/verificación de órdenes.
- Todas las llamadas a MT5 pasan por un Lock (la librería no es thread-safe).
"""
from __future__ import annotations

import threading
import time
from typing import Any

from .models import Candle, SymbolSpec, TerminalStatus, Tick
from .timeframes import mt5_constant, tf_seconds


class MT5Error(RuntimeError):
    pass


def _load_mt5():
    try:
        import MetaTrader5 as mt5  # type: ignore
    except ImportError as e:  # pragma: no cover - depende del SO
        raise MT5Error(
            "Paquete MetaTrader5 no disponible. Requiere Windows + `pip install MetaTrader5` "
            "y el terminal MT5 instalado."
        ) from e
    return mt5


def _get(obj: Any, name: str, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    try:
        return obj[name]  # numpy.void / mapping
    except (KeyError, IndexError, TypeError, ValueError):
        return getattr(obj, name, default)


class MT5Client:
    def __init__(self, settings, mt5_module=None, clock=time.time):
        self.s = settings
        self._mt5 = mt5_module
        self._lock = threading.RLock()
        self._clock = clock
        self._connected = False
        self.offset_hours: float | None = settings.server_utc_offset_hours
        self.offset_source = "config" if self.offset_hours is not None else "unknown"

    # ---------- conexión ----------
    @property
    def mt5(self):
        if self._mt5 is None:
            self._mt5 = _load_mt5()
        return self._mt5

    def _err(self) -> str:
        try:
            code, msg = self.mt5.last_error()
            return f"{code}: {msg}"
        except Exception:
            return "desconocido"

    def connect(self) -> None:
        with self._lock:
            kwargs: dict[str, Any] = {"timeout": self.s.mt5_timeout_ms}
            if self.s.mt5_login:
                kwargs.update(login=int(self.s.mt5_login), password=self.s.mt5_password or "",
                              server=self.s.mt5_server or "")
            args = (self.s.mt5_path,) if self.s.mt5_path else ()
            if not self.mt5.initialize(*args, **kwargs):
                self._connected = False
                raise MT5Error(f"initialize() falló: {self._err()}")
            self._connected = True
            for sym in self.s.symbol_list:
                if not self.mt5.symbol_select(sym, True):
                    raise MT5Error(f"No se pudo seleccionar {sym}: {self._err()}")

    def shutdown(self) -> None:
        with self._lock:
            try:
                self.mt5.shutdown()
            finally:
                self._connected = False

    def terminal_status(self) -> TerminalStatus:
        with self._lock:
            if not self._connected:
                return TerminalStatus(connected=False, last_error="no inicializado")
            info = self.mt5.terminal_info()
            if info is None:
                self._connected = False
                return TerminalStatus(connected=False, last_error=self._err())
            ping = _get(info, "ping_last")
            return TerminalStatus(
                connected=bool(_get(info, "connected")),
                terminal_connected=bool(_get(info, "connected")),
                trade_allowed=_get(info, "trade_allowed"),
                ping_ms=(ping / 1000.0) if ping is not None else None,
                company=_get(info, "company"),
                build=_get(info, "build"),
            )

    def account_summary(self) -> dict:
        with self._lock:
            a = self.mt5.account_info()
            if a is None:
                raise MT5Error(f"account_info() falló: {self._err()}")
            return {
                "login": _get(a, "login"),
                "server": _get(a, "server"),
                "currency": _get(a, "currency"),
                "leverage": _get(a, "leverage"),
                "balance": _get(a, "balance"),
                "equity": _get(a, "equity"),
                "margin_free": _get(a, "margin_free"),
                "trade_mode": _get(a, "trade_mode"),  # 0 demo, 1 contest, 2 real
            }

    # ---------- tiempo ----------
    def now_utc(self) -> float:
        return self._clock()

    def detect_offset(self, tick_server_s: float) -> float | None:
        """Estima offset (h, múltiplos de 0.5) a partir de un tick QUE ACABA DE CAMBIAR.

        No llamar con ticks viejos (mercado cerrado): daría un offset falso.
        """
        diff = tick_server_s - self.now_utc()
        offset = round(diff / 1800.0) / 2.0
        residual = abs(diff - offset * 3600)
        if -12 <= offset <= 14 and residual <= 120:
            if self.offset_source != "config":
                self.offset_hours = offset
                self.offset_source = "auto"
            return offset
        return None

    def server_to_utc(self, server_s: float) -> float:
        return server_s - (self.offset_hours or 0.0) * 3600

    # ---------- datos ----------
    def symbol_spec(self, symbol: str) -> SymbolSpec:
        with self._lock:
            i = self.mt5.symbol_info(symbol)
            if i is None:
                raise MT5Error(f"symbol_info({symbol}) falló: {self._err()}")
            return SymbolSpec(
                symbol=symbol,
                description=_get(i, "description"),
                digits=_get(i, "digits"),
                point=_get(i, "point"),
                contract_size=_get(i, "trade_contract_size"),
                volume_min=_get(i, "volume_min"),
                volume_max=_get(i, "volume_max"),
                volume_step=_get(i, "volume_step"),
                tick_size=_get(i, "trade_tick_size"),
                tick_value=_get(i, "trade_tick_value"),
                currency_base=_get(i, "currency_base"),
                currency_profit=_get(i, "currency_profit"),
                currency_margin=_get(i, "currency_margin"),
                spread_floating=_get(i, "spread_float"),
                trade_mode=_get(i, "trade_mode"),
                visible=_get(i, "visible"),
            )

    def raw_tick(self, symbol: str):
        with self._lock:
            t = self.mt5.symbol_info_tick(symbol)
            if t is None:
                raise MT5Error(f"symbol_info_tick({symbol}) falló: {self._err()}")
            return t

    def tick(self, symbol: str, point: float) -> Tick:
        t = self.raw_tick(symbol)
        bid, ask = float(_get(t, "bid")), float(_get(t, "ask"))
        msc = int(_get(t, "time_msc") or int(_get(t, "time")) * 1000)
        utc_msc = int(self.server_to_utc(msc / 1000.0) * 1000)
        return Tick(
            symbol=symbol,
            bid=bid,
            ask=ask,
            last=_get(t, "last"),
            spread=ask - bid,
            spread_points=round((ask - bid) / point, 2) if point else 0.0,
            volume=_get(t, "volume"),
            volume_real=_get(t, "volume_real"),
            server_time_msc=msc,
            utc_time_msc=utc_msc,
            age_seconds=round(self.now_utc() - utc_msc / 1000.0, 3),
        )

    def candles(self, symbol: str, tf: str, count: int, server_now_s: float | None = None) -> list[Candle]:
        """Últimas `count` velas. La más reciente puede estar ABIERTA (is_closed=False)."""
        if not 1 <= count <= 100_000:
            raise ValueError("count fuera de rango")
        secs = tf_seconds(tf)
        with self._lock:
            rates = self.mt5.copy_rates_from_pos(symbol, mt5_constant(self.mt5, tf), 0, count)
            if rates is None:
                raise MT5Error(f"copy_rates_from_pos({symbol},{tf}) falló: {self._err()}")
        if server_now_s is None:
            server_now_s = self.now_utc() + (self.offset_hours or 0.0) * 3600
        out: list[Candle] = []
        for r in rates:
            st = int(_get(r, "time"))
            out.append(Candle(
                time_utc=int(self.server_to_utc(st)),
                server_time=st,
                open=float(_get(r, "open")),
                high=float(_get(r, "high")),
                low=float(_get(r, "low")),
                close=float(_get(r, "close")),
                tick_volume=int(_get(r, "tick_volume")),
                real_volume=int(_get(r, "real_volume") or 0),
                spread_points=int(_get(r, "spread") or 0),
                is_closed=st + secs <= server_now_s,
            ))
        return out

    def calc_margin(self, symbol: str, direction: str, volume: float, price: float) -> float | None:
        """Cálculo de margen (no envía nada al servidor de trading)."""
        with self._lock:
            kind = self.mt5.ORDER_TYPE_BUY if direction == "BUY" else self.mt5.ORDER_TYPE_SELL
            return self.mt5.order_calc_margin(kind, symbol, volume, price)
