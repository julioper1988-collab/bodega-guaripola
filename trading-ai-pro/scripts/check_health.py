"""Monitoreo externo: consulta /api/health y avisa por Telegram si el sistema no responde o no está sano.

Pensado para el Programador de tareas cada 5 minutos. Lee TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID de .env.
Avisa una vez por cambio de estado (archivo logs/health_state.txt).
"""
import json
import sys
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
env = {}
if (root / ".env").exists():
    for line in (root / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
url = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000") + "/api/health"
try:
    with urllib.request.urlopen(url, timeout=10) as r:
        h = json.loads(r.read())
    age = h.get("max_tick_age_s")
    bad = [m for cond, m in ((not h.get("gateway_reachable"), "gateway no responde"),
                             (not h.get("terminal_connected"), "MT5 desconectado"),
                             (not h.get("engine_running"), "motor detenido"),
                             (age is not None and age > 120, f"último tick hace {age:.0f}s"))
           if cond]
    state = "OK" if not bad else "FALLA: " + ", ".join(bad)
except Exception as e:
    state = f"FALLA: dashboard no responde ({e.__class__.__name__})"
print(state)
sf = root / "logs" / "health_state.txt"
sf.parent.mkdir(exist_ok=True)
prev = sf.read_text(encoding="utf-8") if sf.exists() else "OK"
sf.write_text(state, encoding="utf-8")
tok, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
if state != prev and tok and chat:
    msg = f"Trading AI Pro — {'recuperado' if state == 'OK' else state}"
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                 data=json.dumps({"chat_id": chat, "text": msg}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        print("Telegram falló:", e, file=sys.stderr)
sys.exit(0 if state == "OK" else 1)
