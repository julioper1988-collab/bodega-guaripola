"""Validaciones puras de calidad de datos. Sin dependencias de MT5."""
from __future__ import annotations

from .models import Candle, DataStatus, Issue, Tick


def _e(code: str, msg: str) -> Issue:
    return Issue(code=code, severity="error", message=msg)


def _w(code: str, msg: str) -> Issue:
    return Issue(code=code, severity="warning", message=msg)


def check_tick(tick: Tick, stale_seconds: float, offset_known: bool,
               max_spread_points: float | None = None, reported_spread_points: float | None = None) -> list[Issue]:
    issues: list[Issue] = []
    if tick.bid <= 0 or tick.ask <= 0:
        issues.append(_e("price_non_positive", f"BID/ASK no positivos ({tick.bid}/{tick.ask})"))
    if tick.ask < tick.bid:
        issues.append(_e("crossed_quote", f"ASK < BID ({tick.ask} < {tick.bid})"))
    if not offset_known:
        issues.append(_e("offset_unknown", "Offset hora servidor/UTC desconocido: frescura no verificable"))
    if tick.age_seconds > stale_seconds:
        issues.append(_e("stale_tick", f"Último tick hace {tick.age_seconds:.1f}s (> {stale_seconds}s)"))
    elif tick.age_seconds < -5:
        issues.append(_e("future_tick", f"Tick en el futuro ({tick.age_seconds:.1f}s): revisar reloj/offset"))
    if max_spread_points is not None and tick.spread_points > max_spread_points:
        issues.append(_w("high_spread", f"Spread {tick.spread_points} pts > {max_spread_points}"))
    if reported_spread_points is not None and abs(reported_spread_points - tick.spread_points) > 1:
        issues.append(_w("spread_mismatch",
                          f"Spread informado {reported_spread_points} vs calculado {tick.spread_points}"))
    return issues


def check_candles(candles: list[Candle], tf_secs: int, continuous_market: bool) -> list[Issue]:
    """continuous_market=True (cripto 24/7): cualquier hueco es anómalo."""
    issues: list[Issue] = []
    if not candles:
        return [_e("no_candles", "Sin velas")]
    bad_ohlc = [c.server_time for c in candles
                if not (c.low <= min(c.open, c.close) and c.high >= max(c.open, c.close) and c.low > 0)]
    if bad_ohlc:
        issues.append(_e("ohlc_inconsistent", f"{len(bad_ohlc)} velas con OHLC incoherente (p.ej. {bad_ohlc[0]})"))
    times = [c.server_time for c in candles]
    if len(set(times)) != len(times):
        issues.append(_e("duplicate_bars", "Velas duplicadas"))
    if any(b <= a for a, b in zip(times, times[1:])):
        issues.append(_e("non_monotonic", "Tiempos no crecientes"))
    open_bars = [c for c in candles if not c.is_closed]
    if len(open_bars) > 1 or (open_bars and open_bars[0] is not candles[-1]):
        issues.append(_e("open_bar_position", "Vela abierta que no es la última"))
    if tf_secs < 86400:
        gaps = [(a, b) for a, b in zip(times, times[1:]) if b - a > tf_secs]
        if gaps:
            missing = sum((b - a) // tf_secs - 1 for a, b in gaps)
            fn = _e if continuous_market else _w
            issues.append(fn("gaps", f"{len(gaps)} huecos, {missing} barras faltantes"))
    zero_vol = sum(1 for c in candles if c.is_closed and c.tick_volume == 0)
    if zero_vol:
        issues.append(_w("zero_volume", f"{zero_vol} velas cerradas con tick_volume=0"))
    return issues


def evaluate(terminal_connected: bool, issues: list[Issue]) -> tuple[DataStatus, bool]:
    """Devuelve (estado, señales_permitidas). OK/DEGRADED permiten señales (DEGRADED con advertencias)."""
    if not terminal_connected:
        return DataStatus.DISCONNECTED, False
    codes = {i.code for i in issues if i.severity == "error"}
    if codes & {"price_non_positive", "crossed_quote", "ohlc_inconsistent", "duplicate_bars",
                "non_monotonic", "open_bar_position", "future_tick"}:
        return DataStatus.INVALID, False
    if codes & {"stale_tick", "offset_unknown", "no_candles", "gaps"}:
        return DataStatus.STALE, False
    if any(i.severity == "warning" for i in issues):
        return DataStatus.DEGRADED, True
    return DataStatus.OK, True
