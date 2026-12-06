"""Orquesta el cálculo de riesgo con datos del gateway y el diario de operaciones reales."""
from __future__ import annotations

import time
import uuid
from dataclasses import fields

from . import risk
from .signals import Journal
from .sources import SourceError


def _spec(d: dict) -> risk.Spec:
    return risk.Spec(contract_size=d["contract_size"], volume_min=d["volume_min"], volume_max=d["volume_max"],
                     volume_step=d["volume_step"], tick_size=d["tick_size"], tick_value=d["tick_value"],
                     currency=d.get("currency_profit") or "USD")


class RiskService:
    def __init__(self, source, journal: Journal, clock=lambda: int(time.time() * 1000)):
        self.src, self.j, self.clock = source, journal, clock

    # ---------- configuración ----------
    def settings(self) -> risk.RiskSettings:
        stored = self.j.get_setting("risk") or {}
        names = {f.name for f in fields(risk.RiskSettings)}
        return risk.RiskSettings(**{k: v for k, v in stored.items() if k in names})

    def save_settings(self, data: dict) -> tuple[risk.RiskSettings | None, list[str]]:
        names = {f.name for f in fields(risk.RiskSettings)}
        unknown = set(data) - names
        if unknown:
            return None, [f"Campos desconocidos: {sorted(unknown)}"]
        try:
            st = risk.RiskSettings(**{**self.settings().dict(), **data})
        except TypeError as e:
            return None, [str(e)]
        errs = st.validate()
        if errs:
            return None, errs
        self.j.set_setting("risk", st.dict())
        return st, []

    # ---------- contexto de mercado/cuenta ----------
    async def context(self, symbol: str) -> tuple[risk.Spec | None, dict | None, list[str]]:
        notes = []
        try:
            spec = _spec(await self.src.spec(symbol))
        except (SourceError, KeyError) as e:
            spec = None
            notes.append(f"Especificación no disponible: {e}")
        try:
            acc = await self.src.account()
        except SourceError as e:
            acc = None
            notes.append(f"Cuenta no disponible: {e}")
        return spec, acc, notes

    def capital(self, st: risk.RiskSettings, acc: dict | None) -> float:
        return float((acc or {}).get("equity") or 0) if st.use_account_equity and acc else st.capital

    # ---------- cálculo ----------
    async def calc(self, symbol: str, direction: str, entry: float, stop_loss: float, tps: list[float | None],
                   spread_points: float | None = None) -> dict:
        st = self.settings()
        spec, acc, notes = await self.context(symbol)
        if spec is None:
            return {"ok": False, "reason": "; ".join(notes)}
        out = risk.calc(st, spec, acc, direction, entry, stop_loss, tps)
        if out.get("ok"):
            try:
                m = await self.src.margin(symbol, direction, out["lot"], entry)
                out["margin"], out["margin_source"] = round(m, 2), "MT5 order_calc_margin"
                free = (acc or {}).get("margin_free")
                out["margin_ok"] = free is None or m <= free
            except SourceError:
                pass
        g = risk.guard(st, self.capital(st, acc), self.j.trades(), self.clock(),
                       new_risk_amount=out.get("loss_at_sl", 0.0), spread_points=spread_points)
        out.update(guard=g, notes=notes, demo=bool(getattr(self.src, "demo", False)),
                   spec={"volume_min": spec.volume_min, "volume_step": spec.volume_step,
                         "contract_size": spec.contract_size, "tick_size": spec.tick_size, "tick_value": spec.tick_value})
        return out

    async def status(self) -> dict:
        st = self.settings()
        acc = None
        try:
            acc = await self.src.account()
        except SourceError:
            pass
        cap = self.capital(st, acc)
        return {"settings": st.dict(), "capital": cap, "account": acc,
                "guard": risk.guard(st, cap, self.j.trades(), self.clock())}

    # ---------- diario de operaciones reales ----------
    async def open_trade(self, d: dict) -> dict:
        spec, _, notes = await self.context(d["symbol"])
        if spec is None:
            raise ValueError("; ".join(notes))
        st = self.settings()
        dist = abs(d["entry_price"] - d["stop_loss"])
        t = {"id": str(uuid.uuid4()), "symbol": d["symbol"], "direction": d["direction"], "volume": d["volume"],
             "entry_price": d["entry_price"], "stop_loss": d["stop_loss"], "take_profit": d.get("take_profit"),
             "signal_id": d.get("signal_id"), "notes": d.get("notes", ""),
             "opened_at": d.get("opened_at") or self.clock(), "closed_at": None, "exit_price": None, "pnl": None,
             "risk_amount": round(risk.money_per_lot(dist, spec) * d["volume"] + st.commission_per_lot * d["volume"], 2),
             "real": True}
        self.j.save_trade(t)
        return t

    async def close_trade(self, tid: str, exit_price: float, closed_at: int | None = None) -> dict:
        t = self.j.trade(tid)
        if t is None:
            raise KeyError(tid)
        if t["closed_at"]:
            raise ValueError("Operación ya cerrada")
        spec, _, notes = await self.context(t["symbol"])
        if spec is None:
            raise ValueError("; ".join(notes))
        st = self.settings()
        sign = 1 if t["direction"] == "BUY" else -1
        gross = sign * (exit_price - t["entry_price"]) / spec.tick_size * spec.tick_value * t["volume"]
        t.update(exit_price=exit_price, closed_at=closed_at or self.clock(),
                 pnl=round(gross - st.commission_per_lot * t["volume"], 2))
        self.j.save_trade(t)
        return t
