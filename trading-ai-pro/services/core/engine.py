"""Orquestador: tendencias MTF (con caché), detección al cierre de vela y seguimiento por tick."""
from __future__ import annotations

import asyncio
import logging
import time

import numpy as np

from services.mt5_gateway.timeframes import tf_seconds

from . import mtf, risk, scoring
from . import strategies as stg
from .signals import SignalManager
from .store import WARMUP, CandleStore

log = logging.getLogger("core.engine")

SETUP_TFS = {"intraday": ("M15", "M30"), "scalping": ("M1", "M5")}
CTX_TFS = {"intraday": ("H4", "H1"), "scalping": ("H1", "M15")}


def ctx_trend(trends: dict, style: str) -> str:
    a, b = (trends.get(tf) for tf in CTX_TFS[style])
    if a == b and a in ("ALCISTA", "BAJISTA", "LATERAL"):
        return a
    if {a, b} == {"ALCISTA", "BAJISTA"}:
        return "CONFLICTO"
    return "INDEFINIDA"


class Engine:
    def __init__(self, source, store: CandleStore, manager: SignalManager, symbols: list[str],
                 mp: mtf.Params | None = None, sp: stg.StratParams | None = None, risk_service=None):
        self.src, self.store, self.mgr, self.symbols = source, store, manager, symbols
        self.risk = risk_service
        self.news = None   # NewsService opcional (Fase 8)
        self.mp = mp or mtf.Params()
        self.sp = sp or stg.StratParams()
        self._cache: dict[tuple, dict] = {}
        self._last_bar: dict[tuple, int] = {}
        self._evaluated: dict[tuple, int] = {}
        self.status: dict[str, dict] = {}
        self.discarded: list[dict] = []   # últimas oportunidades descartadas por filtros duros
        self._task: asyncio.Task | None = None

    # ---------- tendencias ----------
    async def analysis(self, symbol: str, p: mtf.Params) -> dict[str, dict]:
        per_tf: dict[str, dict] = {}
        for tf in mtf.TREND_TFS:
            try:
                d = await self.store.get(symbol, tf, 300 + WARMUP)
            except Exception as e:  # SourceError u otros
                per_tf[tf] = {"trend": "SIN_DATOS", "reason": str(e), "status": "DISCONNECTED", "reliable": False,
                              "role": mtf.ROLE[tf]}
                continue
            closed = [c for c in d["candles"] if c["is_closed"]]
            key = (symbol, tf, closed[-1]["server_time"] if closed else 0, tuple(p.__dict__.items()))
            res = None if self.src.demo else self._cache.get(key)
            if res is None:
                res = await asyncio.to_thread(mtf.classify, closed, p)
                self._cache[key] = res
                if len(self._cache) > 500:
                    self._cache.pop(next(iter(self._cache)))
            per_tf[tf] = {**res, "role": mtf.ROLE[tf], "status": d["status"],
                          "reliable": d["status"] in ("OK", "DEGRADED") and not self.src.demo}
        return per_tf

    # ---------- bucle ----------
    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _run(self) -> None:
        while True:
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Error en motor de estrategias")
            await asyncio.sleep(0.5)

    async def step(self) -> None:
        st = self.src.latest
        if not st:
            return
        for snap in st.get("symbols", []):
            sym, tick = snap["symbol"], snap.get("tick")
            if sym not in self.symbols:
                continue
            ok = self.src.reachable and st["terminal"]["connected"] and tick and \
                (snap["signals_allowed"] or self.src.demo)
            if not ok:
                self.status[sym] = {"active": False, "reason": f"datos {snap['status']}: señales suspendidas"}
                continue
            self.status[sym] = {"active": True, "reason": "DEMO (ficticio)" if self.src.demo else "OK",
                                "data_status": snap["status"]}
            t = int(tick["utc_time_msc"])
            self.mgr.on_tick(sym, tick["bid"], tick["ask"], t)
            server_s = tick["server_time_msc"] // 1000
            for style, tfs in SETUP_TFS.items():
                for tf in tfs:
                    bar = server_s - server_s % tf_seconds(tf)
                    if self._last_bar.get((sym, tf)) != bar:
                        self._last_bar[(sym, tf)] = bar
                        await self.evaluate(sym, tf, style, tick, snap["status"])

    async def evaluate(self, sym: str, tf: str, style: str, tick: dict, data_status: str) -> int:
        d = await self.store.get(sym, tf, 300 + WARMUP)
        if not (d["signals_allowed"] or self.src.demo):
            return 0
        closed = [c for c in d["candles"] if c["is_closed"]]
        if not closed:
            return 0
        last = closed[-1]
        key = (sym, tf)
        t = int(tick["utc_time_msc"])
        if self._evaluated.get(key) == last["server_time"]:
            return 0
        first = key not in self._evaluated
        self._evaluated[key] = last["server_time"]
        if not first:
            self.mgr.on_bar_close(sym, tf, last, t)
        per_tf = await self.analysis(sym, self.mp)
        trends = {k: v.get("trend") for k, v in per_tf.items()}
        spread = float(tick["ask"] - tick["bid"])
        x = await asyncio.to_thread(stg.build_ctx, sym, tf, style, closed, self.mp, ctx_trend(trends, style),
                                    trends, spread, self.sp)
        if x is None:
            return 0
        setups = await asyncio.to_thread(stg.detect_all, x)
        rctx = await self.risk_ctx(sym, t, tick)
        n = 0
        for su in setups:
            cand = self.candidate(x, su, per_tf, data_status, last, tick, rctx)
            if cand is None:
                continue
            self.mgr.upsert(cand, t)
            n += 1
        return n

    async def risk_ctx(self, sym: str, t: int, tick: dict) -> dict | None:
        if self.risk is None:
            return None
        spec, acc, notes = await self.risk.context(sym)
        st = self.risk.settings()
        cap = self.risk.capital(st, acc)
        g = risk.guard(st, cap, self.risk.j.trades(), t, spread_points=tick.get("spread_points"))
        return {"spec": spec, "account": acc, "settings": st, "capital": cap, "guard": g, "notes": notes}

    def candidate(self, x: stg.Ctx, su: stg.Setup, per_tf: dict, data_status: str, last: dict, tick: dict,
                  rctx: dict | None = None) -> dict | None:
        pl = stg.plan(x, su)
        if pl is None:
            return None
        filt = scoring.hard_filters(x, pl, self.sp.rr_min)
        fixed_tp, st = None, rctx["settings"] if rctx else None
        pip = risk.pip_value(st, rctx["spec"]) if st else None
        if pip:
            sl_pips = abs(pl["entry"] - pl["stop_loss"]) / pip
            if st.max_sl_pips and sl_pips > st.max_sl_pips:
                filt.append(f"SL {sl_pips:.0f} pips > máximo {st.max_sl_pips:g}")
            if st.fixed_tp_pips:
                sign = 1 if su.direction == "BUY" else -1
                fixed_tp = {"price": round(pl["entry"] + sign * st.fixed_tp_pips * pip, 6), "pips": st.fixed_tp_pips,
                            "sl_pips": round(sl_pips, 1), "pip_size": pip,
                            "rr": round(st.fixed_tp_pips / sl_pips, 2) if sl_pips else None}
        risk_info = None
        if not filt and rctx and rctx["spec"] and rctx["capital"] > 0:
            rc = risk.calc(rctx["settings"], rctx["spec"], rctx["account"], su.direction, pl["entry"],
                           pl["stop_loss"], [pl["tp1"], pl["tp2"], pl["tp3"]])
            if not rc.get("ok"):
                if rc.get("compatible") is False and "min_lot_loss" in rc and rctx["settings"].show_incompatible:
                    risk_info = {"incompatible": True, "reason": rc["reason"], "min_lot": rctx["spec"].volume_min,
                                 "min_lot_loss": rc["min_lot_loss"], "min_lot_risk_pct": rc["min_lot_risk_pct"],
                                 "capital": rc["capital"], "risk_pct": rc["risk_pct"]}
                else:
                    filt = [rc.get("reason", "lotaje incompatible")]
            else:
                risk_info = {k: rc[k] for k in ("lot", "loss_at_sl", "risk_pct_real", "split", "margin",
                                                "margin_source", "capital", "risk_pct") if k in rc}
                risk_info["tps"] = [{"tp": r["tp"], "profit_full_lot": r["profit_full_lot"]} for r in rc["tps"]]
        if filt:
            self.discarded = (self.discarded + [{"symbol": x.symbol, "tf": x.tf, "code": su.code,
                                                 "direction": su.direction, "reasons": filt,
                                                 "time": int(time.time() * 1000)}])[-50:]
            return None
        sc = scoring.score(x, su, pl)
        confirm = list(su.confirm)
        if x.style == "intraday":
            m5 = per_tf.get("M5", {})
            if m5.get("close") is not None and m5.get("ema", {}).get("20") is not None:
                ok = m5["close"] > m5["ema"]["20"] if su.direction == "BUY" else m5["close"] < m5["ema"]["20"]
                confirm.append({"cond": f"Confirmación M5: cierre {'>' if su.direction == 'BUY' else '<'} EMA20", "ok": bool(ok)})
        warnings = ["Señal hipotética: no es una operación ejecutada."]
        if sc["counter_trend"]:
            warnings.append(f"Contratendencia respecto a {'/'.join(CTX_TFS[x.style])} ({x.ctx_trend}).")
        if data_status == "DEGRADED":
            warnings.append("Datos con advertencias (DEGRADED).")
        a_hist = x.s["atr"][max(x.i - 99, 0):x.i + 1]
        if np.isfinite(np.nanmean(a_hist)) and x.atr / np.nanmean(a_hist) > 2.5:
            warnings.append("Volatilidad extrema (ATR > 2.5× su media).")
        if self.src.demo:
            warnings.insert(0, "DEMO: generada con datos ficticios.")
        if risk_info and risk_info.get("incompatible"):
            warnings.append(f"LOTE INCOMPATIBLE con su capital: el lote mínimo {risk_info['min_lot']} pierde "
                            f"{risk_info['min_lot_loss']:.2f} en el SL ({risk_info['min_lot_risk_pct']:.1f}% del capital, "
                            f"límite {risk_info['risk_pct']}%). Solo informativa.")
        if fixed_tp and fixed_tp["rr"] is not None and fixed_tp["rr"] < 1:
            warnings.append(f"TP fijo {fixed_tp['pips']:g} pips vs SL {fixed_tp['sl_pips']:g} pips (RR {fixed_tp['rr']}): "
                            f"necesitás acertar más del {100 / (1 + fixed_tp['rr']):.0f}% para no perder.")
        if risk_info is None:
            warnings.append("Lotaje no verificado: " + ("capital no definido" if rctx and rctx["capital"] <= 0
                                                       else "especificación/cuenta no disponible"))
        if rctx and not rctx["guard"]["allowed"]:
            warnings += [f"Protección activa: {b}" for b in rctx["guard"]["blocks"]]
        if rctx:
            warnings += rctx["guard"]["warnings"]
        if self.news is not None:
            warnings += self.news.warnings(x.symbol)
        secs = tf_seconds(x.tf)
        exp_bars = self.sp.expiry_bars
        return {
            "base_key": f"{x.symbol}|{su.code}|{x.tf}|{su.direction}|{su.ref}",
            "symbol": x.symbol, "strategy_code": su.code, "strategy_name": stg.NAMES[su.code],
            "strategy_version": stg.STRATEGY_VERSION, "direction": su.direction, "timeframe": x.tf,
            "style": x.style, "counter_trend": sc["counter_trend"], "state": su.state,
            "setup_bar_time": int(last["time_utc"]), "trigger_price": su.trigger_price,
            **{k: round(v, 6) if isinstance(v, float) else v for k, v in pl.items()},
            "score": sc["score"], "score_breakdown": sc["breakdown"], "score_note": sc["note"],
            "reasons": su.reasons, "confirm_conditions": confirm,
            "invalidation": {"price": su.invalidation_bid, "desc": su.invalidation_desc},
            "level": su.level, "warnings": warnings, "expiry_bars": exp_bars,
            "expires_at": int((last["time_utc"] + secs * (exp_bars + 1)) * 1000),
            "cooldown_ms": exp_bars * secs * 1000, "near_dist": self.sp.near_atr * x.atr,
            "data_status_at_detection": data_status, "demo": bool(self.src.demo), "risk_calc": risk_info,
            "fixed_tp": fixed_tp,
            "context": {"ctx_trend": x.ctx_trend, "tf_trend": x.tf_trend, "atr": round(x.atr, 6),
                        "spread": round(x.spread, 6), "mtf": per_tf_summary(per_tf)},
        }


def per_tf_summary(per_tf: dict) -> dict:
    return {tf: {"trend": v.get("trend"), "adx": v.get("adx"), "rsi": v.get("rsi")} for tf, v in per_tf.items()}
