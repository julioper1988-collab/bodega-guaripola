"""Señales hipotéticas: persistencia (SQLite local) y máquina de estados.

Una señal confirmada NO es una operación ejecutada. Todos los resultados son hipotéticos.
Eventos en orden cronológico con el lado de precio usado (BID/ASK).
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path

PRE_RANK = {"VIGILANDO": 0, "ACERCANDOSE": 1, "ESPERANDO_CIERRE": 2, "ESPERANDO_RETEST": 2,
            "CONFIRMACION_PARCIAL": 3, "CONFIRMADA": 4}
POST = ("ENTRADA_ALCANZADA", "TP1_ALCANZADO", "TP2_ALCANZADO")
FINAL = ("TP3_ALCANZADO", "SL_ALCANZADO", "INVALIDADA", "EXPIRADA")
STATE_LABEL = {
    "VIGILANDO": "Vigilando", "ACERCANDOSE": "Acercándose a la entrada", "ESPERANDO_CIERRE": "Esperando cierre de vela",
    "ESPERANDO_RETEST": "Esperando retesteo", "CONFIRMACION_PARCIAL": "Confirmación parcial",
    "CONFIRMADA": "Confirmada según las reglas", "ENTRADA_ALCANZADA": "Entrada hipotética alcanzada",
    "TP1_ALCANZADO": "TP1 alcanzado", "TP2_ALCANZADO": "TP2 alcanzado", "TP3_ALCANZADO": "TP3 alcanzado",
    "SL_ALCANZADO": "Stop Loss alcanzado", "INVALIDADA": "Invalidada", "EXPIRADA": "Expirada",
}

SCHEMA = """
create table if not exists signals (
  id text primary key, base_key text not null, dedup_key text not null unique,
  symbol text not null, timeframe text not null, state text not null, active integer not null,
  detected_at integer not null, data text not null
);
create index if not exists ix_sig_active on signals(active, symbol);
create index if not exists ix_sig_base on signals(base_key);
create table if not exists settings (key text primary key, value text not null);
create table if not exists real_trades (
  id text primary key, data text not null, opened_at integer not null, closed_at integer
);
create table if not exists signal_events (
  signal_id text not null, seq integer not null, event_time integer not null, state text not null,
  price real, price_side text, detail text not null default '{}',
  primary key (signal_id, seq)
);
"""


class SignalRepo:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def save(self, sig: dict) -> None:
        with self.lock, self.db:
            self.db.execute(
                "insert into signals(id, base_key, dedup_key, symbol, timeframe, state, active, detected_at, data) "
                "values (?,?,?,?,?,?,?,?,?) on conflict(id) do update set state=excluded.state, "
                "active=excluded.active, data=excluded.data",
                (sig["id"], sig["base_key"], sig["dedup_key"], sig["symbol"], sig["timeframe"], sig["state"],
                 int(sig["state"] not in FINAL), sig["detected_at"], json.dumps(sig)))

    def add_event(self, ev: dict) -> None:
        with self.lock, self.db:
            self.db.execute("insert into signal_events values (?,?,?,?,?,?,?)",
                            (ev["signal_id"], ev["seq"], ev["event_time"], ev["state"], ev.get("price"),
                             ev.get("price_side"), json.dumps(ev.get("detail", {}))))

    def active(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select data from signals where active=1").fetchall()
        return [json.loads(r[0]) for r in rows]

    def last_by_base(self, base_key: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select data from signals where base_key=? order by detected_at desc limit 1",
                                (base_key,)).fetchone()
        return json.loads(r[0]) if r else None

    def list(self, symbol: str | None = None, active: bool | None = None, limit: int = 200) -> list[dict]:
        q, args = "select data from signals where 1=1", []
        if symbol:
            q += " and symbol=?"
            args.append(symbol)
        if active is not None:
            q += " and active=?"
            args.append(int(active))
        q += " order by detected_at desc limit ?"
        args.append(limit)
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute(q, args).fetchall()]

    def get(self, sid: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select data from signals where id=?", (sid,)).fetchone()
        return json.loads(r[0]) if r else None

    def events(self, sid: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select seq, event_time, state, price, price_side, detail from signal_events "
                                   "where signal_id=? order by seq", (sid,)).fetchall()
        return [{"seq": r[0], "event_time": r[1], "state": r[2], "label": STATE_LABEL.get(r[2], r[2]),
                 "price": r[3], "price_side": r[4], "detail": json.loads(r[5])} for r in rows]


class Journal:
    """Configuración de riesgo y operaciones REALES registradas manualmente (separadas de las hipotéticas)."""

    def __init__(self, repo: SignalRepo):
        self.db, self.lock = repo.db, repo.lock

    def get_setting(self, key: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select value from settings where key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    def set_setting(self, key: str, value: dict) -> None:
        with self.lock, self.db:
            self.db.execute("insert into settings values (?,?) on conflict(key) do update set value=excluded.value",
                            (key, json.dumps(value)))

    def save_trade(self, t: dict) -> None:
        with self.lock, self.db:
            self.db.execute("insert into real_trades values (?,?,?,?) on conflict(id) do update set "
                            "data=excluded.data, closed_at=excluded.closed_at",
                            (t["id"], json.dumps(t), t["opened_at"], t.get("closed_at")))

    def trades(self, limit: int = 500) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select data from real_trades order by opened_at desc limit ?", (limit,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def trade(self, tid: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select data from real_trades where id=?", (tid,)).fetchone()
        return json.loads(r[0]) if r else None


class SignalManager:
    def __init__(self, repo: SignalRepo, clock=lambda: int(time.time() * 1000)):
        self.repo = repo
        self.clock = clock
        self.active: dict[str, dict] = {s["id"]: s for s in repo.active()}
        self.version = 0
        self.lock = threading.RLock()
        self.listeners: list = []   # fn(sig, state, detail): alertas (Fase 8)

    # ---------- utilidades ----------
    def _event(self, sig: dict, state: str, t: int, price: float | None, side: str | None, **detail) -> None:
        sig["seq"] = sig.get("seq", 0) + 1
        sig["state"] = state
        sig["state_label"] = STATE_LABEL[state]
        sig["updated_at"] = t
        self.repo.add_event({"signal_id": sig["id"], "seq": sig["seq"], "event_time": t, "state": state,
                             "price": price, "price_side": side, "detail": detail})
        if state in FINAL:
            sig["closed_at"] = t
            self.active.pop(sig["id"], None)
        self.repo.save(sig)
        self.version += 1
        for fn in self.listeners:
            try:
                fn(sig, state, detail)
            except Exception:  # una alerta fallida nunca debe romper la máquina de estados
                logging.getLogger("core.signals").exception("listener")

    # ---------- alta / actualización desde el detector ----------
    def upsert(self, cand: dict, t: int) -> dict | None:
        """cand: señal candidata ya planificada y puntuada (sin id). Devuelve la señal afectada."""
        with self.lock:
            base = cand["base_key"]
            cur = next((s for s in self.active.values() if s["base_key"] == base), None)
            if cur is None:
                last = self.repo.last_by_base(base)
                if last and last["state"] in FINAL and t - last.get("closed_at", 0) < cand["cooldown_ms"]:
                    return None  # recién cerrada: evitar duplicado
                sig = {**cand, "id": str(uuid.uuid4()), "dedup_key": f"{base}#{t}", "detected_at": t,
                       "seq": 0, "bars_seen": 0, "mfe": 0.0, "mae": 0.0, "outcome": "open", "best_tp": 0}
                state = cand["state"]
                self.active[sig["id"]] = sig
                self._event(sig, state, t, cand["trigger_price"], "BID", reason="detectada",
                            confirm=cand["confirm_conditions"])
                return sig
            if cur["state"] in POST:
                return cur  # ya en curso: no se reescriben niveles
            if PRE_RANK.get(cand["state"], -1) > PRE_RANK.get(cur["state"], -1):
                keep = {k: cur[k] for k in ("id", "dedup_key", "detected_at", "seq", "bars_seen", "mfe", "mae",
                                            "outcome", "best_tp")}
                cur.clear()
                cur.update({**cand, **keep})
                self._event(cur, cand["state"], t, cand["trigger_price"], "BID", reason="avance de confirmación",
                            confirm=cand["confirm_conditions"])
            else:
                cur["score"], cur["score_breakdown"] = cand["score"], cand["score_breakdown"]
                cur["confirm_conditions"] = cand["confirm_conditions"]
                self.repo.save(cur)
            return cur

    # ---------- cierre de vela ----------
    def on_bar_close(self, symbol: str, tf: str, bar: dict, t: int) -> None:
        with self.lock:
            for sig in list(self.active.values()):
                if sig["symbol"] != symbol or sig["timeframe"] != tf or sig["state"] in POST:
                    continue
                sig["bars_seen"] += 1
                c = bar["close"]
                inv = sig["invalidation"]["price"]
                if (sig["direction"] == "BUY" and c < inv) or (sig["direction"] == "SELL" and c > inv):
                    self._event(sig, "INVALIDADA", t, c, "BID", reason=sig["invalidation"]["desc"])
                elif sig["bars_seen"] >= sig["expiry_bars"]:
                    self._event(sig, "EXPIRADA", t, c, "BID", reason=f"sin entrada en {sig['expiry_bars']} velas")
                else:
                    self.repo.save(sig)

    # ---------- tick ----------
    def on_tick(self, symbol: str, bid: float, ask: float, t: int) -> None:
        with self.lock:
            for sig in list(self.active.values()):
                if sig["symbol"] == symbol:
                    self._tick_one(sig, bid, ask, t)

    def _tick_one(self, sig: dict, bid: float, ask: float, t: int) -> None:
        buy = sig["direction"] == "BUY"
        ein, eside = (ask, "ASK") if buy else (bid, "BID")       # precio de entrada
        ex, xside = (bid, "BID") if buy else (ask, "ASK")         # precio de salida
        st_ = sig["state"]
        sign = 1 if buy else -1
        if st_ in PRE_RANK:
            sl_hit = (ex <= sig["stop_loss"]) if buy else (ex >= sig["stop_loss"])
            if sl_hit:
                self._event(sig, "INVALIDADA", t, ex, xside, reason="precio tocó el SL antes de la entrada")
                return
            if st_ == "CONFIRMADA":
                if sig["entry_low"] <= ein <= sig["entry_high"]:
                    sig["entry_filled_price"] = ein
                    sig["entry_filled_at"] = t
                    self._event(sig, "ENTRADA_ALCANZADA", t, ein, eside, reason="precio dentro de la zona de entrada")
            elif st_ == "VIGILANDO" and abs(ein - sig["entry"]) <= sig["near_dist"]:
                self._event(sig, "ACERCANDOSE", t, ein, eside, reason="precio a ≤ 0.5 ATR de la entrada")
            return
        # en curso (hipotético)
        e = sig.get("entry_filled_price", sig["entry"])
        R = sig["risk"]
        fav = sign * (ex - e) / R
        prev = (sig["mfe"], sig["mae"])
        sig["mfe"] = round(max(sig["mfe"], fav), 3)
        sig["mae"] = round(min(sig["mae"], fav), 3)
        if (ex <= sig["stop_loss"]) if buy else (ex >= sig["stop_loss"]):  # conservador: SL primero
            sig["outcome"] = f"tp{sig['best_tp']}" if sig["best_tp"] else "sl"
            self._event(sig, "SL_ALCANZADO", t, ex, xside, reason="stop loss", r=round(fav, 2))
            return
        for k in (1, 2, 3):
            hit = (ex >= sig[f"tp{k}"]) if buy else (ex <= sig[f"tp{k}"])
            if hit and sig["best_tp"] < k:
                sig["best_tp"] = k
                sig["outcome"] = f"tp{k}"
                self._event(sig, f"TP{k}_ALCANZADO", t, ex, xside, reason=f"objetivo {k}", r=round(fav, 2))
                if k == 3:
                    return
        if (sig["mfe"], sig["mae"]) != prev and sig["id"] in self.active:
            self.repo.save(sig)  # solo si cambió MFE/MAE
