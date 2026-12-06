# Trading AI Pro

Plataforma privada de **análisis** de mercado sobre MetaTrader 5 / Exness. **No ejecuta órdenes.**

- Arquitectura, limitaciones, modelo de datos, plan, costos y criterios: [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md)
- Definiciones matemáticas de estructuras, estrategias, score y riesgo: [`docs/ESTRATEGIAS.md`](docs/ESTRATEGIAS.md)
- Esquema Supabase + RLS: [`db/migrations/001_init.sql`](db/migrations/001_init.sql)

## Estado

| Fase | Estado |
|---|---|
| 1 Conexión MT5 | Código + tests con doble de prueba. **Pendiente verificación con terminal real (Windows).** |
| 2–9 | Pendiente |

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

## Tests (cualquier SO)

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
Los tests usan un doble del módulo MT5 con **datos sintéticos**; no validan precios reales.
