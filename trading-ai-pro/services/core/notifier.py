"""Alertas (Fase 8): dashboard (con sonido), Telegram y Web Push. WhatsApp: futuro.

- Eventos de señales (vía SignalManager.listeners) y de sistema (SystemWatcher).
- Deduplicación por clave + límite de envíos externos por minuto.
- Los mensajes indican siempre que son señales hipotéticas y marcan DEMO.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import time

import httpx
import numpy as np

from . import indicators as ind

log = logging.getLogger("core.notify")

EVENTS = {
    "nueva": "Nueva oportunidad", "acercandose": "Precio acercándose a la entrada", "confirmada": "Señal confirmada",
    "invalidada": "Señal invalidada", "entrada": "Entrada hipotética alcanzada", "tp": "Take Profit alcanzado",
    "sl": "Stop Loss alcanzado", "expirada": "Señal expirada", "datos": "Conexión / calidad de datos",
    "spread": "Spread elevado", "volatilidad": "Volatilidad extrema", "limite": "Límite de riesgo alcanzado",
    "noticia": "Noticia de alto impacto", "prueba": "Prueba",
}
CHANNELS = ("dashboard", "sound", "telegram", "push")
DEFAULT_CFG = {
    "events": {k: k not in ("expirada", "nueva", "acercandose") for k in EVENTS},
    "channels": {c: True for c in CHANNELS},
    "min_score": 60, "rate_per_min": 10, "cooldown_s": 600,
}
STATE_EVENT = {"ACERCANDOSE": "acercandose", "CONFIRMADA": "confirmada", "INVALIDADA": "invalidada",
               "ENTRADA_ALCANZADA": "entrada", "TP1_ALCANZADO": "tp", "TP2_ALCANZADO": "tp", "TP3_ALCANZADO": "tp",
               "SL_ALCANZADO": "sl", "EXPIRADA": "expirada"}
SCORED = ("nueva", "acercandose", "confirmada")


def _px(v) -> str:
    return "—" if v is None else f"{v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def signal_text(sig: dict, state_label: str) -> tuple[str, str]:
    demo = "[DEMO] " if sig.get("demo") else ""
    title = f"{demo}{sig['direction']} {sig['symbol']} {sig['timeframe']} — {state_label}"
    body = (f"{sig['strategy_code']} {sig['strategy_name']} · Puntuación {sig['score']:.0f}/100\n"
            f"Entrada {_px(sig['entry_low'])}–{_px(sig['entry_high'])} · SL {_px(sig['stop_loss'])}\n"
            f"TP1 {_px(sig['tp1'])} · TP2 {_px(sig['tp2'])} ({sig['rr2']}R) · TP3 {_px(sig['tp3'])}\n"
            "Señal hipotética: no es una orden ejecutada.")
    return title, body


class Notifier:
    def __init__(self, journal, telegram_token: str | None = None, telegram_chat_id: str | None = None,
                 vapid=None, vapid_subject: str = "mailto:admin@example.invalid", transport=None,
                 telegram_base: str = "https://api.telegram.org", clock=time.time):
        self.j = journal
        self.tg_token, self.tg_chat = telegram_token, telegram_chat_id
        self.tg_base = telegram_base.rstrip("/")
        self.vapid, self.vapid_subject = vapid, vapid_subject
        self.http = httpx.AsyncClient(timeout=15, transport=transport)
        self.clock = clock
        self.items: collections.deque = collections.deque(maxlen=200)
        self.seq = 0
        self._keys: dict[str, float] = {}
        self._sent: collections.deque = collections.deque()
        self.queue: asyncio.Queue | None = None
        self._task: asyncio.Task | None = None
        self.last_errors: collections.deque = collections.deque(maxlen=10)

    # ---------- configuración ----------
    def config(self) -> dict:
        c = self.j.get_setting("notify") or {}
        return {**DEFAULT_CFG, **c, "events": {**DEFAULT_CFG["events"], **c.get("events", {})},
                "channels": {**DEFAULT_CFG["channels"], **c.get("channels", {})}}

    def save_config(self, body: dict) -> dict:
        c = self.config()
        for k in ("events", "channels"):
            for e, v in (body.get(k) or {}).items():
                if e in c[k]:
                    c[k][e] = bool(v)
        for k, lo, hi in (("min_score", 0, 100), ("rate_per_min", 1, 120), ("cooldown_s", 0, 86400)):
            if k in body:
                c[k] = max(lo, min(hi, float(body[k])))
        self.j.set_setting("notify", c)
        return c

    @property
    def telegram_ok(self) -> bool:
        return bool(self.tg_token and self.tg_chat)

    def subs(self) -> list[dict]:
        return (self.j.get_setting("push_subs") or {}).get("subs", [])

    def add_sub(self, sub: dict) -> int:
        subs = [s for s in self.subs() if s["endpoint"] != sub["endpoint"]] + [sub]
        self.j.set_setting("push_subs", {"subs": subs[-20:]})
        return len(subs)

    def remove_sub(self, endpoint: str) -> None:
        self.j.set_setting("push_subs", {"subs": [s for s in self.subs() if s["endpoint"] != endpoint]})

    # ---------- ciclo ----------
    async def start(self) -> None:
        self.queue = asyncio.Queue(maxsize=500)
        self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        await self.http.aclose()

    # ---------- emisión ----------
    def emit(self, kind: str, title: str, body: str, key: str | None = None, data: dict | None = None,
             force: bool = False) -> dict | None:
        cfg = self.config()
        if not force and not cfg["events"].get(kind, False):
            return None
        now = self.clock()
        key = key or f"{kind}|{title}"
        if not force and key in self._keys and now - self._keys[key] < cfg["cooldown_s"]:
            return None
        self._keys[key] = now
        if len(self._keys) > 2000:
            self._keys = {k: v for k, v in self._keys.items() if now - v < cfg["cooldown_s"]}
        self.seq += 1
        item = {"seq": self.seq, "time": int(now * 1000), "kind": kind, "kind_label": EVENTS.get(kind, kind),
                "title": title, "body": body, "data": data or {},
                "sound": cfg["channels"]["sound"] and cfg["channels"]["dashboard"]}
        if cfg["channels"]["dashboard"]:
            self.items.append(item)
        ext = [c for c in ("telegram", "push") if cfg["channels"][c]]
        while self._sent and now - self._sent[0] > 60:
            self._sent.popleft()
        if ext and self.queue is not None:
            if len(self._sent) >= cfg["rate_per_min"] and not force:
                log.warning("Límite de alertas externas por minuto alcanzado; solo dashboard: %s", title)
            else:
                self._sent.append(now)
                try:
                    self.queue.put_nowait((item, ext))
                except asyncio.QueueFull:
                    log.warning("Cola de alertas llena")
        return item

    def since(self, after: int) -> list[dict]:
        return [x for x in self.items if x["seq"] > after]

    # ---------- señales ----------
    def on_signal(self, sig: dict, state: str, detail: dict) -> None:
        cfg = self.config()
        kind = "nueva" if detail.get("reason") == "detectada" and state != "CONFIRMADA" else STATE_EVENT.get(state)
        if kind is None:
            return
        if kind in SCORED and (sig.get("score") or 0) < cfg["min_score"]:
            return
        title, body = signal_text(sig, sig.get("state_label", state))
        if kind == "invalidada" and detail.get("reason"):
            body = f"Motivo: {detail['reason']}\n" + body
        self.emit(kind, title, body, key=f"sig|{sig['id']}|{state}", data={"signal_id": sig["id"]})

    # ---------- envío ----------
    async def _worker(self) -> None:
        while True:
            item, chans = await self.queue.get()
            for c in chans:
                try:
                    if c == "telegram" and self.telegram_ok:
                        await self.send_telegram(item)
                    elif c == "push" and self.vapid is not None:
                        await self.send_push(item)
                except Exception as e:
                    self.last_errors.append({"time": int(self.clock() * 1000), "channel": c, "error": str(e)[:200]})
                    log.warning("Alerta %s falló: %s", c, e)

    async def send_telegram(self, item: dict) -> None:
        r = await self.http.post(f"{self.tg_base}/bot{self.tg_token}/sendMessage",
                                 json={"chat_id": self.tg_chat, "text": f"{item['title']}\n{item['body']}",
                                       "disable_web_page_preview": True})
        if r.status_code != 200:
            raise RuntimeError(f"Telegram {r.status_code}: {r.text[:150]}")

    async def send_push(self, item: dict) -> None:
        from . import webpush
        for sub in self.subs():
            url, headers, body = webpush.request(sub, {"title": item["title"], "body": item["body"],
                                                       "tag": item["kind"], "data": item["data"]},
                                                 self.vapid, self.vapid_subject)
            r = await self.http.post(url, headers=headers, content=body)
            if r.status_code in (404, 410):
                self.remove_sub(sub["endpoint"])  # suscripción caducada
            elif r.status_code >= 300:
                raise RuntimeError(f"Push {r.status_code}: {r.text[:150]}")


class SystemWatcher:
    """Detecta transiciones de estado del sistema y emite alertas una vez por transición."""

    def __init__(self, notifier: Notifier, source, store, risk_service, news=None, symbols: list[str] | None = None,
                 interval_s: float = 5.0, vol_ratio: float = 2.5):
        self.n, self.src, self.store, self.risk, self.news = notifier, source, store, risk_service, news
        self.symbols = symbols or []
        self.interval, self.vol_ratio = interval_s, vol_ratio
        self.prev: dict[str, object] = {}
        self._task: asyncio.Task | None = None
        self._vol_t = 0.0

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _run(self) -> None:
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("SystemWatcher: %s", e)
            await asyncio.sleep(self.interval)

    def _transition(self, key: str, value, kind: str, title: str, body: str, alert_when) -> None:
        old = self.prev.get(key)
        self.prev[key] = value
        if old is not None and old != value and alert_when(value, old):
            self.n.emit(kind, title, body, key=f"{key}|{value}")

    async def check(self) -> None:
        st = self.src.latest
        demo = "[DEMO] " if self.src.demo else ""
        conn = bool(self.src.reachable and st and st.get("terminal", {}).get("connected"))
        self._transition("conn", conn, "datos", f"{demo}{'MT5 reconectado' if conn else 'MT5 desconectado'}",
                         "Señales suspendidas hasta recuperar datos válidos." if not conn else "Datos recibidos de nuevo.",
                         lambda v, o: True)
        for snap in (st or {}).get("symbols", []):
            sym = snap["symbol"]
            if sym not in self.symbols:
                continue
            status = snap.get("status")
            self._transition(f"status|{sym}", status, "datos", f"{demo}{sym}: datos {status}",
                             "; ".join(i["message"] for i in snap.get("issues", [])[:3]) or "Estado actualizado.",
                             lambda v, o: v in ("STALE", "INVALID", "DISCONNECTED") or o in ("STALE", "INVALID", "DISCONNECTED"))
            hs = any(i.get("code") == "high_spread" for i in snap.get("issues", []))
            sp = (snap.get("tick") or {}).get("spread_points")
            self._transition(f"spread|{sym}", hs, "spread", f"{demo}{sym}: spread elevado",
                             f"Spread actual {sp} puntos.", lambda v, o: v)
            if self.news:
                act = tuple(x["id"] for x in self.news.active(sym))
                old = set(self.prev.get(f"news|{sym}") or ())
                self.prev[f"news|{sym}"] = act
                for w, x in zip(self.news.warnings(sym), self.news.active(sym)):
                    if x["id"] not in old:
                        self.n.emit("noticia", f"{sym}: noticia de alto impacto", w, key=f"news|{sym}|{x['id']}")
        now = time.monotonic()
        if now - self._vol_t > 60:
            self._vol_t = now
            for sym in self.symbols:
                try:
                    d = await self.store.get(sym, "M15", 300)
                except Exception:
                    continue
                c = [x for x in d["candles"] if x["is_closed"]]
                if len(c) < 120:
                    continue
                h, lo, cl = (np.array([x[k] for x in c], float) for k in ("high", "low", "close"))
                a = ind.atr(h, lo, cl, 14)
                ratio = float(a[-1] / np.nanmean(a[-100:])) if np.isfinite(a[-1]) else 0.0
                ext = ratio > self.vol_ratio
                self._transition(f"vol|{sym}", ext, "volatilidad", f"{demo}{sym}: volatilidad extrema",
                                 f"ATR(14) M15 = {ratio:.1f}× su media de 100 velas.", lambda v, o: v)
        if self.risk:
            g = (await self.risk.status())["guard"]
            self._transition("guard", bool(g["allowed"]), "limite", f"{demo}Protección de riesgo activa",
                             "; ".join(g["blocks"]) or "—", lambda v, o: not v)
