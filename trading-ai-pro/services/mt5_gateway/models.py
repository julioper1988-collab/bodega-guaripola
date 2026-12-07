from enum import Enum

from pydantic import BaseModel


class DataStatus(str, Enum):
    OK = "OK"
    DEGRADED = "DEGRADED"        # datos usables con advertencias (p.ej. spread alto)
    STALE = "STALE"              # datos desactualizados: señales suspendidas
    DISCONNECTED = "DISCONNECTED"
    INVALID = "INVALID"          # datos incoherentes


class Issue(BaseModel):
    code: str
    severity: str  # "warning" | "error"
    message: str


class SymbolSpec(BaseModel):
    symbol: str
    description: str | None = None
    digits: int
    point: float
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    tick_size: float
    tick_value: float
    currency_base: str | None = None
    currency_profit: str | None = None
    currency_margin: str | None = None
    spread_floating: bool | None = None
    trade_mode: int | None = None
    visible: bool | None = None


class Tick(BaseModel):
    symbol: str
    bid: float
    ask: float
    last: float | None = None
    spread: float           # ask - bid (precio)
    spread_points: float    # (ask - bid) / point
    volume: float | None = None
    volume_real: float | None = None
    server_time_msc: int    # tal como lo entrega MT5 (hora servidor)
    utc_time_msc: int       # convertido con el offset
    age_seconds: float


class Candle(BaseModel):
    time_utc: int           # inicio de barra, epoch s UTC
    server_time: int        # inicio de barra, epoch s hora servidor
    open: float
    high: float
    low: float
    close: float
    tick_volume: int
    real_volume: int
    spread_points: int
    is_closed: bool


class TerminalStatus(BaseModel):
    connected: bool
    terminal_connected: bool | None = None
    trade_allowed: bool | None = None
    ping_ms: float | None = None
    company: str | None = None
    build: int | None = None
    last_error: str | None = None


class SymbolSnapshot(BaseModel):
    symbol: str
    status: DataStatus
    signals_allowed: bool
    tick: Tick | None = None
    issues: list[Issue] = []


class GatewayStatus(BaseModel):
    terminal: TerminalStatus
    server_utc_offset_hours: float | None
    offset_source: str
    symbols: list[SymbolSnapshot]
    updated_utc_msc: int
