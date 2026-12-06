# Trading AI Pro

Plataforma privada de **análisis** de mercado sobre MetaTrader 5 / Exness. **No ejecuta órdenes.**

- Arquitectura, limitaciones, modelo de datos, plan, costos y criterios: [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md)
- Definiciones matemáticas de estructuras, estrategias, score y riesgo: [`docs/ESTRATEGIAS.md`](docs/ESTRATEGIAS.md)
- Esquema Supabase + RLS: [`db/migrations/001_init.sql`](db/migrations/001_init.sql)

## Estado

| Fase | Estado |
|---|---|
| 1 Conexión MT5 | Código + tests con doble de prueba. **Pendiente verificación con terminal real (Windows).** |
| 2 Dashboard | Gráfico en vivo, selector de instrumento/TF, BID/ASK/spread, estado de datos, tema claro/oscuro, responsive. Verificado en modo DEMO (escritorio + iPhone). **Pendiente con datos reales.** |
| 3–9 | Pendiente |

## Fase 1 — puesta en marcha (Windows, terminal MT5 abierto y logueado en Exness)

```powershell
cd trading-ai-pro
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-gateway.txt
copy .env.example .env   # completar GATEWAY_API_KEY
python -m services.mt5_gateway.verify_feed --symbol BTCUSDm --seconds 60
uvicorn services.mt5_gateway.api:app --host 127.0.0.1 --port 8001
```

En MT5: Herramientas → Opciones → Gráficos → "Máx. barras en gráfico" = Unlimited.

### Endpoints (header `X-API-Key`)

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/health` | Sin auth. `{"connected": bool}` |
| GET | `/status` | Terminal, offset horario, snapshot por símbolo con estado de calidad |
| GET | `/symbols/{s}/spec` | Contrato, lotes, tick size/value |
| GET | `/symbols/{s}/tick` | BID/ASK/spread/edad + `signals_allowed` |
| GET | `/symbols/{s}/candles?tf=M5&count=500` | Velas con `is_closed` + validación |
| WS | `/ws?key=...` | Stream del `/status` |

Estados de datos: `OK`, `DEGRADED` (advertencias, señales permitidas), `STALE`, `INVALID`, `DISCONNECTED` (señales suspendidas).

## Fase 2 — dashboard

```powershell
# Con gateway corriendo (Fase 1) y CORE_* en .env
uvicorn services.core.app:app --host 127.0.0.1 --port 8000
# Abrir http://127.0.0.1:8000 e ingresar CORE_DASHBOARD_TOKEN
```

Sin MT5 (solo para desarrollar UI): `CORE_DEMO_MODE=true` → banner amarillo **DEMO** fijo y señales siempre suspendidas.

Flujo: navegador ⇄ core (token) ⇄ gateway (API key, solo servidor) ⇄ MT5. La vela abierta se actualiza con cada BID; al cambiar de barra se resincroniza con el servidor. Acceso remoto (iPhone): exponer el core solo vía túnel privado (Tailscale) o HTTPS con proxy inverso; nunca el gateway.

Lightweight Charts 5.3.0 (Apache-2.0, © TradingView) incluido en `web/vendor/`.

## Tests (cualquier SO)

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
Los tests usan un doble del módulo MT5 con **datos sintéticos**; no validan precios reales.
