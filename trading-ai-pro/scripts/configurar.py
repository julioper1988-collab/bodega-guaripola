"""Crea .env a partir de .env.example con claves aleatorias. No sobrescribe un .env existente."""
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
env, example = root / ".env", root / ".env.example"
demo = "--demo" in sys.argv
if env.exists():
    print(f".env ya existe ({env}); no se modifica.")
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("CORE_DASHBOARD_TOKEN="):
            print("Token del dashboard:", line.split("=", 1)[1])
    sys.exit(0)
gw, tok = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
out = []
for line in example.read_text(encoding="utf-8").splitlines():
    k = line.split("=", 1)[0]
    if k in ("GATEWAY_API_KEY", "CORE_GATEWAY_API_KEY"):
        line = f"{k}={gw}"
    elif k == "CORE_DASHBOARD_TOKEN":
        line = f"{k}={tok}"
    elif k == "CORE_DEMO_MODE":
        line = f"{k}={'true' if demo else 'false'}"
    out.append(line)
env.write_text("\n".join(out) + "\n", encoding="utf-8")
print(f".env creado ({'DEMO' if demo else 'MT5 real'}).")
print("Token del dashboard (guárdelo):", tok)
