"""Verificación FASE 1 contra el terminal MT5 real (Windows).

Uso:  python -m services.mt5_gateway.verify_feed --symbol BTCUSDm --seconds 60
Sale con código 1 si alguna verificación falla. Guarda JSON en reports/.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import quality
from .config import Settings
from .mt5_client import MT5Client, MT5Error, _get
from .timeframes import TIMEFRAME_SECONDS


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default=None)
    ap.add_argument("--seconds", type=int, default=60, help="duración del muestreo de ticks")
    ap.add_argument("--bars", type=int, default=1000)
    args = ap.parse_args()

    s = Settings()
    symbol = args.symbol or s.symbol_list[0]
    if symbol not in s.symbol_list:
        s.symbols = f"{s.symbols},{symbol}"
    c = MT5Client(s)
    report: dict = {"symbol": symbol, "started_utc": datetime.now(timezone.utc).isoformat(), "checks": {}}
    failures: list[str] = []

    def check(name: str, ok: bool, detail):
        report["checks"][name] = {"ok": ok, "detail": detail}
        print(f"[{'OK' if ok else 'FALLA'}] {name}: {detail}")
        if not ok:
            failures.append(name)

    try:
        c.connect()
    except MT5Error as e:
        print(f"[FALLA] conexión: {e}")
        return 1

    try:
        term = c.terminal_status()
        check("terminal_conectado", term.connected, term.model_dump())
        acc = c.account_summary()
        login = str(acc.get("login") or "")
        acc["login"] = ("***" + login[-3:]) if login else None
        acc["modo"] = {0: "DEMO", 1: "CONCURSO", 2: "REAL"}.get(acc.get("trade_mode"), "?")
        report["account"] = acc
        print(f"Cuenta: {acc}")

        spec = c.symbol_spec(symbol)
        report["spec"] = spec.model_dump()
        print(f"Especificación: {spec.model_dump()}")
        check("spec_valida", spec.point > 0 and spec.volume_step > 0 and spec.contract_size > 0, "point/step/contract > 0")

        # --- muestreo de ticks: frescura, offset, spread, frecuencia ---
        print(f"Muestreando ticks {args.seconds}s ...")
        t_end = time.time() + args.seconds
        last_msc, changes, max_gap, last_change_wall = None, 0, 0.0, time.time()
        spreads, offsets = [], []
        while time.time() < t_end:
            raw = c.raw_tick(symbol)
            msc = int(_get(raw, "time_msc") or 0)
            now = time.time()
            if last_msc is not None and msc > last_msc:
                changes += 1
                max_gap = max(max_gap, now - last_change_wall)
                last_change_wall = now
                off = c.detect_offset(msc / 1000.0)
                if off is not None:
                    offsets.append(off)
                bid, ask = float(_get(raw, "bid")), float(_get(raw, "ask"))
                spreads.append((ask - bid) / spec.point)
            last_msc = msc
            time.sleep(0.1)
        max_gap = max(max_gap, time.time() - last_change_wall)
        report["ticks"] = {"cambios": changes, "max_seg_sin_tick": round(max_gap, 2),
                           "spread_pts_min": min(spreads, default=None),
                           "spread_pts_max": max(spreads, default=None),
                           "spread_pts_medio": round(sum(spreads) / len(spreads), 2) if spreads else None}
        print(f"Ticks: {report['ticks']}")
        check("ticks_recibidos", changes > 0, f"{changes} cambios en {args.seconds}s")

        uniq = sorted(set(offsets))
        report["offset"] = {"configurado": s.server_utc_offset_hours, "detectados": uniq, "usado": c.offset_hours}
        if s.server_utc_offset_hours is not None and uniq:
            check("offset_coincide", uniq == [s.server_utc_offset_hours],
                  f"config={s.server_utc_offset_hours} detectado={uniq}")
        else:
            check("offset_determinado", c.offset_hours is not None and len(uniq) <= 1, f"detectado={uniq}")

        tick = c.tick(symbol, spec.point)
        si = c.mt5.symbol_info(symbol)
        tick_issues = quality.check_tick(tick, s.stale_tick_seconds, c.offset_hours is not None,
                                         s.max_spread_points, reported_spread_points=_get(si, "spread"))
        st, allowed = quality.evaluate(True, tick_issues)
        report["tick_final"] = tick.model_dump()
        check("tick_calidad", allowed, {"estado": st, "issues": [i.model_dump() for i in tick_issues]})
        print(f"Tick: BID={tick.bid} ASK={tick.ask} spread={tick.spread_points}pts edad={tick.age_seconds}s")
        print(">>> Compare manualmente BID/ASK con 'Observación de mercado' del terminal.")

        # --- velas por temporalidad ---
        report["candles"] = {}
        for tf, secs in TIMEFRAME_SECONDS.items():
            cs = c.candles(symbol, tf, args.bars)
            issues = quality.check_candles(cs, secs, continuous_market=symbol.upper().startswith(("BTC", "ETH")))
            stc, ok = quality.evaluate(True, issues)
            last = cs[-1] if cs else None
            closed = [x for x in cs if x.is_closed]
            detail = {
                "n": len(cs),
                "desde_utc": datetime.fromtimestamp(cs[0].time_utc, timezone.utc).isoformat() if cs else None,
                "ultima_abierta": (last is not None and not last.is_closed),
                "cerradas": len(closed),
                "real_volume_disponible": any(x.real_volume > 0 for x in cs),
                "estado": stc,
                "issues": [i.model_dump() for i in issues],
            }
            report["candles"][tf] = detail
            check(f"velas_{tf}", ok and detail["ultima_abierta"], {k: detail[k] for k in ("n", "ultima_abierta", "estado")})
            if detail["issues"]:
                print(f"     issues {tf}: {[i['message'] for i in detail['issues']]}")
    finally:
        c.shutdown()

    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    report["resultado"] = "OK" if not failures else f"FALLAS: {failures}"
    out = Path("reports") / f"verify_{symbol}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"\nResultado: {report['resultado']}\nReporte: {out}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
