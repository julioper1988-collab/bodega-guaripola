"""Gestión de riesgo (docs/ESTRATEGIAS.md §5). Funciones puras.

- El lotaje depende SOLO del capital, el % de riesgo configurado y la distancia al SL.
  Nunca de pérdidas previas: sin martingala ni aumentos para recuperar.
- La distancia entrada→SL ya incluye el spread (BUY entra en ASK y sale en BID; SELL al revés).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class Spec:
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    tick_size: float
    tick_value: float          # ganancia/pérdida por tick por 1 lote, en moneda de la cuenta
    currency: str = "USD"


@dataclass
class RiskSettings:
    capital: float = 0.0               # 0 => usar equity de la cuenta
    use_account_equity: bool = True
    risk_pct: float = 0.5              # % por operación
    commission_per_lot: float = 0.0    # ida y vuelta, moneda de la cuenta
    leverage: float = 0.0              # 0 => usar el de la cuenta
    tp_split: list[float] = field(default_factory=lambda: [0.5, 0.3, 0.2])
    # protecciones
    max_daily_loss_pct: float = 2.0
    max_open_risk_pct: float = 2.0
    max_trades_per_day: int = 5
    max_consecutive_losses: int = 3
    cooldown_minutes: int = 120
    max_spread_points: float = 0.0     # 0 => sin límite
    extreme_vol_ratio: float = 2.5
    # True: mostrar oportunidades aunque el lote mínimo supere el riesgo (con advertencia). False: descartarlas.
    show_incompatible: bool = True
    # opciones de estilo personal (desactivadas por defecto)
    session_enabled: bool = False      # avisar fuera del horario elegido
    session_start: str = "09:00"       # hora local (HH:MM)
    session_end: str = "12:00"
    utc_offset_hours: float = -3.0     # zona horaria local (Argentina = -3)
    lock_rest_of_day: bool = False     # tras N pérdidas seguidas: bloquear hasta el día siguiente
    fixed_tp_pips: float = 0.0         # 0 => off. Muestra un TP fijo adicional en pips
    max_sl_pips: float = 0.0           # 0 => off. Descarta señales con SL más lejano
    pip_size: float = 0.0              # 0 => auto (10 × tick_size del símbolo)

    def validate(self) -> list[str]:
        e = []
        if not 0 < self.risk_pct <= 5:
            e.append("risk_pct debe estar entre 0 y 5")
        if self.capital < 0 or self.commission_per_lot < 0 or self.leverage < 0:
            e.append("valores negativos no permitidos")
        if len(self.tp_split) != 3 or any(x < 0 for x in self.tp_split) or abs(sum(self.tp_split) - 1) > 1e-6:
            e.append("tp_split: 3 valores >= 0 que sumen 1")
        if not 0 < self.max_daily_loss_pct <= 20 or not 0 < self.max_open_risk_pct <= 20:
            e.append("límites de pérdida/riesgo entre 0 y 20 %")
        if self.max_trades_per_day < 1 or self.max_consecutive_losses < 1 or self.cooldown_minutes < 0:
            e.append("límites de operaciones inválidos")
        for t in (self.session_start, self.session_end):
            if hhmm_minutes(t) is None:
                e.append(f"hora inválida: {t} (use HH:MM)")
        if not -12 <= self.utc_offset_hours <= 14:
            e.append("utc_offset_hours entre -12 y 14")
        if self.fixed_tp_pips < 0 or self.max_sl_pips < 0 or self.pip_size < 0:
            e.append("pips no pueden ser negativos")
        return e

    def dict(self):
        return asdict(self)


def hhmm_minutes(t: str) -> int | None:
    try:
        h, m = (int(x) for x in str(t).split(":"))
    except ValueError:
        return None
    return h * 60 + m if 0 <= h <= 23 and 0 <= m <= 59 else None


def in_session(settings: RiskSettings, now_ms: int) -> bool:
    a, b = hhmm_minutes(settings.session_start), hhmm_minutes(settings.session_end)
    if a is None or b is None:
        return True
    m = int((now_ms // 60_000 + settings.utc_offset_hours * 60) % 1440)
    return a <= m < b if a <= b else (m >= a or m < b)


def end_of_local_day(ms: int, utc_offset_hours: float) -> int:
    off = int(utc_offset_hours * 3_600_000)
    return (ms + off) // 86_400_000 * 86_400_000 + 86_400_000 - off - 1000


def pip_value(settings: RiskSettings, spec: Spec | None) -> float | None:
    if settings.pip_size > 0:
        return settings.pip_size
    return spec.tick_size * 10 if spec and spec.tick_size > 0 else None


def _decimals(step: float) -> int:
    s = f"{step:.10f}".rstrip("0")
    return len(s.split(".")[1]) if "." in s else 0


def floor_step(x: float, step: float) -> float:
    n = math.floor(x / step + 1e-9)
    return round(n * step, _decimals(step))


def money_per_lot(distance: float, spec: Spec) -> float:
    """Resultado monetario de 1 lote para una distancia de precio (>0)."""
    return distance / spec.tick_size * spec.tick_value


def position_size(capital: float, risk_pct: float, entry: float, stop_loss: float, spec: Spec,
                  commission_per_lot: float = 0.0) -> dict:
    if capital <= 0:
        return {"ok": False, "reason": "Capital no definido"}
    dist = abs(entry - stop_loss)
    if dist <= 0:
        return {"ok": False, "reason": "Entrada y SL iguales"}
    risk_amount = capital * risk_pct / 100
    loss_per_lot = money_per_lot(dist, spec) + commission_per_lot
    raw = risk_amount / loss_per_lot
    lot = min(floor_step(raw, spec.volume_step), spec.volume_max)
    min_loss = loss_per_lot * spec.volume_min
    if lot < spec.volume_min:
        return {"ok": False, "compatible": False, "risk_amount": round(risk_amount, 2),
                "loss_per_lot": round(loss_per_lot, 2), "lot_raw": raw, "lot": 0.0,
                "min_lot_loss": round(min_loss, 2), "min_lot_risk_pct": round(min_loss / capital * 100, 3),
                "reason": (f"Lote mínimo {spec.volume_min} arriesga {min_loss:.2f} "
                           f"({min_loss / capital * 100:.2f}% > {risk_pct}%): incompatible con el capital")}
    loss = loss_per_lot * lot
    return {"ok": True, "compatible": True, "risk_amount": round(risk_amount, 2), "loss_per_lot": round(loss_per_lot, 2),
            "lot_raw": raw, "lot": lot, "loss_at_sl": round(loss, 2), "risk_pct_real": round(loss / capital * 100, 3),
            "capped_by_max": lot == spec.volume_max and raw > spec.volume_max}


def split_volume(lot: float, split: list[float], spec: Spec) -> list[float]:
    """Reparte el lote entre TP1/2/3 redondeando hacia abajo; el resto va a TP1. Partes < mínimo pasan a TP1."""
    parts = [floor_step(lot * w, spec.volume_step) for w in split]
    for k in (2, 1):
        if 0 < parts[k] < spec.volume_min:
            parts[0] += parts[k]
            parts[k] = 0.0
    parts[0] = round(lot - parts[1] - parts[2], _decimals(spec.volume_step))
    return parts


def calc(settings: RiskSettings, spec: Spec, account: dict | None, direction: str, entry: float,
         stop_loss: float, tps: list[float | None], margin_fn=None) -> dict:
    cap = account.get("equity") if settings.use_account_equity and account else settings.capital
    cap = float(cap or 0)
    ps = position_size(cap, settings.risk_pct, entry, stop_loss, spec, settings.commission_per_lot)
    out = {"capital": cap, "capital_source": "equity de la cuenta" if settings.use_account_equity and account else "manual",
           "risk_pct": settings.risk_pct, "direction": direction, "entry": entry, "stop_loss": stop_loss, **ps}
    sign = 1 if direction == "BUY" else -1
    if sign * (entry - stop_loss) <= 0:
        out.update(ok=False, compatible=False, reason="SL del lado incorrecto para la dirección")
        return out
    if not ps.get("ok"):
        return out
    lot, R = ps["lot"], abs(entry - stop_loss)
    parts = split_volume(lot, settings.tp_split, spec)
    tp_rows, total = [], 0.0
    for k, tp in enumerate(tps):
        if tp is None:
            continue
        d = sign * (tp - entry)
        gross_full = money_per_lot(d, spec) * lot
        part_profit = money_per_lot(d, spec) * parts[k] - settings.commission_per_lot * parts[k]
        total += part_profit
        tp_rows.append({"tp": k + 1, "price": tp, "rr": round(d / R, 2), "profit_full_lot": round(gross_full, 2),
                        "volume_part": parts[k], "profit_part": round(part_profit, 2)})
    lev = settings.leverage or (account or {}).get("leverage") or 0
    margin, margin_src = None, None
    if margin_fn:
        margin = margin_fn(direction, lot, entry)
        margin_src = "MT5 order_calc_margin"
    if margin is None and lev:
        margin = entry * spec.contract_size * lot / lev
        margin_src = f"estimado (precio × contrato × lote / {lev})"
    free = (account or {}).get("margin_free")
    out.update(tps=tp_rows, split=parts, total_if_all_tps=round(total, 2),
               margin=round(margin, 2) if margin is not None else None, margin_source=margin_src,
               margin_ok=(margin is None or free is None or margin <= free),
               note="Distancia al SL incluye spread. Resultados hipotéticos; no se envían órdenes.")
    if not out["margin_ok"]:
        out["warnings"] = [f"Margen requerido {margin:.2f} > margen libre {free:.2f}"]
    return out


# ---------------------------------------------------------------------------
# Protecciones (sobre operaciones REALES registradas manualmente)
# ---------------------------------------------------------------------------
def day_key(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")


def guard(settings: RiskSettings, capital: float, trades: list[dict], now_ms: int,
          new_risk_amount: float = 0.0, spread_points: float | None = None, vol_ratio: float | None = None) -> dict:
    """Evalúa límites. trades: operaciones reales (abiertas y cerradas) con pnl, risk_amount, opened_at, closed_at."""
    today = day_key(now_ms)
    closed_today = [t for t in trades if t.get("closed_at") and day_key(t["closed_at"]) == today]
    opened_today = [t for t in trades if day_key(t["opened_at"]) == today]
    open_ = [t for t in trades if not t.get("closed_at")]
    pnl = sum(t.get("pnl") or 0 for t in closed_today)
    closed_sorted = sorted([t for t in trades if t.get("closed_at")], key=lambda t: t["closed_at"])
    streak = 0
    for t in reversed(closed_sorted):
        if (t.get("pnl") or 0) < 0:
            streak += 1
        else:
            break
    open_risk = sum(t.get("risk_amount") or 0 for t in open_)
    blocks, warns = [], []
    lock_until = None
    if capital > 0 and pnl <= -settings.max_daily_loss_pct / 100 * capital:
        blocks.append(f"Límite de pérdida diaria alcanzado ({pnl:.2f} ≤ -{settings.max_daily_loss_pct}%)")
    if len(opened_today) >= settings.max_trades_per_day:
        blocks.append(f"Máximo de {settings.max_trades_per_day} operaciones por día alcanzado")
    if capital > 0 and open_risk + new_risk_amount > settings.max_open_risk_pct / 100 * capital:
        blocks.append(f"Riesgo acumulado {open_risk + new_risk_amount:.2f} > {settings.max_open_risk_pct}% del capital")
    if streak >= settings.max_consecutive_losses and closed_sorted:
        last_close = closed_sorted[-1]["closed_at"]
        until = (end_of_local_day(last_close, settings.utc_offset_hours) if settings.lock_rest_of_day
                 else last_close + settings.cooldown_minutes * 60_000)
        if now_ms < until:
            lock_until = until
            blocks.append(f"{streak} pérdidas consecutivas: descanso hasta " + (
                "mañana" if settings.lock_rest_of_day
                else f"{datetime.fromtimestamp(until / 1000, timezone.utc):%H:%M} UTC"))
        else:
            warns.append(f"{streak} pérdidas consecutivas: revisar antes de operar")
    if blocks and lock_until is None and any("pérdida diaria" in b for b in blocks):
        lock_until = int(datetime.fromtimestamp(now_ms / 1000, timezone.utc)
                         .replace(hour=23, minute=59, second=59).timestamp() * 1000)
    if settings.session_enabled and not in_session(settings, now_ms):
        warns.append(f"Fuera de tu horario de operación ({settings.session_start}–{settings.session_end})")
    if settings.max_spread_points and spread_points is not None and spread_points > settings.max_spread_points:
        warns.append(f"Spread elevado: {spread_points:.0f} pts > {settings.max_spread_points:.0f}")
    if vol_ratio is not None and vol_ratio > settings.extreme_vol_ratio:
        warns.append(f"Volatilidad extrema: ATR {vol_ratio:.1f}× su media")
    return {"allowed": not blocks, "blocks": blocks, "warnings": warns, "lock_until": lock_until,
            "today": {"date": today, "pnl": round(pnl, 2), "trades": len(opened_today),
                      "consecutive_losses": streak, "open_risk": round(open_risk, 2), "open_trades": len(open_)}}


def manage_hint(direction: str, entry: float, stop_loss: float, take_profit: float | None,
                bid: float, ask: float) -> dict:
    """Sugerencia educativa para una operación abierta (no modifica nada; el SL se mueve a mano en MT5).
    R = distancia entrada→SL registrada. Se evalúa al precio de salida (BUY sale en BID, SELL en ASK)."""
    sign = 1 if direction == "BUY" else -1
    price = bid if direction == "BUY" else ask
    R = abs(entry - stop_loss)
    if R <= 0:
        return {"r": None, "price": price, "level": "info", "text": "SL igual a la entrada: sin referencia de riesgo."}
    r = sign * (price - entry) / R
    out = {"r": round(r, 2), "price": price}
    if sign * (price - stop_loss) <= 0:
        return {**out, "level": "warn", "text": "El precio alcanzó tu SL: registrá el cierre real."}
    if take_profit is not None:
        to_tp = sign * (take_profit - price)
        if to_tp <= 0:
            return {**out, "level": "good", "text": "El precio alcanzó tu TP: registrá el cierre real."}
        if to_tp <= 0.25 * abs(take_profit - entry):
            lock = entry + 0.5 * (price - entry)
            return {**out, "level": "good",
                    "text": f"Muy cerca del TP ({to_tp:.2f} de distancia): considerá subir el SL a {lock:.2f} "
                            f"para asegurar parte de la ganancia si el precio se da vuelta."}
    if r >= 1.5:
        lock = entry + sign * 0.5 * R
        return {**out, "level": "good",
                "text": f"Vas +{r:.1f}R: podés asegurar ganancia moviendo el SL a {lock:.2f} (+0,5R)."}
    if r >= 1:
        return {**out, "level": "good",
                "text": f"Vas +{r:.1f}R: podés mover el SL a tu entrada ({entry:.2f}) y operar sin riesgo."}
    if r <= -0.7:
        return {**out, "level": "warn", "text": f"Cerca del SL ({r:.1f}R): no lo muevas en contra; la idea puede estar invalidándose."}
    return {**out, "level": "info",
            "text": f"En curso ({r:+.1f}R). Dejá trabajar la operación; a +1R podés pasar el SL a la entrada."}
