# Trading AI Pro — Arquitectura y plan

Plataforma privada de **análisis** (no ejecución) para MT5/Exness. Intraday y scalping. Primer instrumento: `BTCUSDm`.

---

## 1. Análisis de requisitos: dependencias y limitaciones reales

| # | Limitación | Impacto | Decisión |
|---|---|---|---|
| L1 | Paquete `MetaTrader5` (Python) **solo funciona en Windows**, con el terminal MT5 instalado, abierto y logueado. | No dockerizable de forma soportada; no corre en Linux/Mac. | Servicio `mt5-gateway` aislado en **VPS Windows**. Es el único proceso que toca MT5. El resto es portable (Docker/Linux). |
| L2 | La librería no es thread-safe y es 1 terminal por proceso. | Concurrencia. | Un solo hilo de I/O con `Lock`; el resto consume snapshots. |
| L3 | Timestamps de MT5 = **hora del servidor del bróker** expresada como epoch. | Errores de hora/estancamiento. | Offset configurable (`SERVER_UTC_OFFSET_HOURS`) + autodetección con tick fresco + verificación de deriva de reloj. |
| L4 | La API Python **no expone horarios de sesión** (`SymbolInfoSessionTrade` es solo MQL5). | Requisito "horarios de negociación". | Fase 1: `trade_mode` + frescura de ticks. Futuro: tabla `trading_sessions` cargada manualmente o un mini-EA MQL5 que exporte sesiones. |
| L5 | En CFD de Exness `real_volume` suele ser 0. | VWAP/volumen. | Usar `tick_volume` y etiquetarlo como **volumen de ticks**; VWAP marcado como "aproximado (tick volume)". |
| L6 | Velas de MT5 son **BID**. ASK por barra = `bid + spread_barra * point`. | Disparo de SL/TP. | BUY: entrada en ASK, SL/TP evaluados en BID. SELL: entrada en BID, SL/TP en ASK. |
| L7 | Profundidad histórica limitada por "Máx. barras en gráfico" del terminal. | Backtesting. | Configurar terminal a "Unlimited"; descargar y persistir historial propio. |
| L8 | Sufijos de símbolos dependen del tipo de cuenta (`m` = Standard). | Multi-instrumento. | Tabla `instruments` con `broker_symbol` vs `canonical_symbol`. |
| L9 | OpenAI no tiene datos de mercado ni noticias en tiempo real fiables. | Alucinaciones. | La IA recibe JSON estructurado del motor y tiene prohibido introducir cifras nuevas (validación post-respuesta). |
| L10 | Noticias/calendario requieren proveedor externo (licencias). | Fase 14. | Módulo con interfaz `NewsProvider`; proveedor a elegir (ver costos). |
| L11 | Latencia VPS→navegador (iPhone) para scalping. | UX. | WS con deltas; M1 marcado como "precisión", no como base de decisión. |
| L12 | `order_send` existe en la librería. | Riesgo de ejecución. | **Prohibido**: el gateway no importa ni expone `order_send`/`order_check`; test que lo verifica. Solo `order_calc_margin`/`order_calc_profit` (cálculo puro). |

---

## 2. Arquitectura

```
                VPS Windows (siempre encendido)
 ┌──────────────────────────────────────────────────────────┐
 │  Terminal MT5 (Exness, logueado)                         │
 │        ▲  API oficial Python (solo lectura)              │
 │  ┌─────┴───────────────┐                                 │
 │  │ mt5-gateway          │  FastAPI 127.0.0.1:8001        │
 │  │ - ticks / velas      │  REST + WS, API key interna    │
 │  │ - specs / cuenta     │  Gate de calidad de datos      │
 │  │ - reconexión         │                                │
 │  └─────┬───────────────┘                                 │
 └────────┼─────────────────────────────────────────────────┘
          │ WS/REST (túnel privado: Tailscale/WireGuard o mismo host)
 ┌────────▼──────────────────────────────────────────────┐
 │ core (Python, monolito modular, Docker OK)            │
 │  market_data  → buffer de velas por símbolo/TF         │
 │  indicators   → EMA, RSI, MACD, ADX, ATR, BB, VWAP…    │
 │  structure    → pivots, S/R, BOS, CHoCH, FVG, OB…      │
 │  mtf          → tendencia por TF                       │
 │  strategies   → 18 reglas independientes, versionadas  │
 │  scoring      → confluencia 0–100 explicable           │
 │  signals      → máquina de estados + eventos           │
 │  risk         → lotaje, límites, protecciones          │
 │  ai           → OpenAI (event-driven, opcional)        │
 │  notify       → Telegram, Web Push, sonido             │
 │  backtest     → motor offline (mismo código de reglas) │
 │  api          → FastAPI público + WS al navegador      │
 └────────┬───────────────────────────┬──────────────────┘
          │                           │
   ┌──────▼──────┐             ┌──────▼──────────────┐
   │ Supabase    │             │ Frontend (React +    │
   │ Postgres+RLS│◄────auth────│ Lightweight Charts,  │
   │ Auth        │             │ PWA, tema oscuro)    │
   └─────────────┘             └──────────────────────┘
```

Principios:
- **Un solo código de reglas** para tiempo real y backtesting (funciones puras sobre velas cerradas).
- **Gate de calidad**: estados `OK` y `DEGRADED` (con advertencias) permiten señales; `STALE`, `INVALID` y `DISCONNECTED` las suspenden.
- **Event sourcing ligero** para señales: tabla append-only `signal_events`; el estado es derivado.
- **IA desacoplada**: si falla, el sistema sigue igual (solo falta el texto explicativo).
- Despliegue mínimo: gateway + core en el mismo VPS Windows (core puede ir en WSL/Docker o nativo). Escalable a separar core en Linux.

---

## 3. Estructura de archivos

```
trading-ai-pro/
├── docs/
│   ├── ARQUITECTURA.md          # este documento
│   └── ESTRATEGIAS.md           # definiciones matemáticas
├── db/migrations/
│   └── 001_init.sql             # esquema Supabase + RLS
├── services/
│   ├── mt5_gateway/             # FASE 1 (Windows)
│   │   ├── config.py
│   │   ├── timeframes.py
│   │   ├── models.py
│   │   ├── mt5_client.py
│   │   ├── quality.py
│   │   ├── feed.py
│   │   ├── api.py
│   │   └── verify_feed.py
│   └── core/                    # FASES 3–8
│       ├── market_data/  indicators/  structure/  mtf/
│       ├── strategies/   scoring/     signals/    risk/
│       ├── ai/           notify/      news/       backtest/
│       └── api/
├── web/                         # FASE 2 (React + Vite + Lightweight Charts)
├── tests/
├── reports/                     # salidas de verify_feed (no versionadas)
├── .env.example
├── requirements-gateway.txt
├── requirements-dev.txt
└── README.md
```

---

## 4. Modelo de datos (resumen; detalle en `db/migrations/001_init.sql`)

| Tabla | Propósito | Clave anti-duplicado |
|---|---|---|
| `instruments` | Símbolo canónico/bróker, specs (contract_size, volume_min/step, digits) | `broker_symbol` |
| `user_settings` | Tema, capital, % riesgo, preferencias | `user_id` |
| `indicator_configs` | Parámetros y on/off por usuario | `(user_id, indicator)` |
| `strategy_configs` | Reglas versionadas (JSON), pesos de score | `(strategy_code, version)` |
| `signals` | Señal hipotética: entrada, SL, TP1-3, RR, score, MFE/MAE, resultado | `dedup_key` (símbolo+estrategia+TF+dirección+barra de setup) |
| `signal_events` | Historial cronológico de estados con precio BID/ASK usado | `(signal_id, seq)` |
| `signal_snapshots` | Indicadores/estructura al detectar | `signal_id` |
| `real_trades` | Operaciones **reales** registradas manualmente (separadas) | — |
| `risk_limits` / `risk_daily_state` | Protecciones y consumo diario | `(user_id, trade_date)` |
| `ai_analyses` | Entrada JSON + salida IA + hash | `input_hash` |
| `alerts_log` | Notificaciones enviadas | `(user_id, alert_key)` |
| `news_items` | Fuente, hora, tipo (hecho/rumor/interpretación), impacto | `(source, external_id)` |
| `backtest_runs` / `backtest_trades` | Config + métricas + operaciones | — |
| `system_health` | Estado de conexión/latencia | — |
| `audit_log` | Cambios de config/reglas | — |

RLS: todas las tablas de usuario con `user_id = auth.uid()`. Señales/eventos los escribe solo el backend con `service_role`; el usuario solo lee.

---

## 5. Plan de implementación y criterios de aceptación

| Fase | Entregable | Criterios de aceptación |
|---|---|---|
| **1 Conexión** | `mt5-gateway` + `verify_feed` | (a) Conecta y reconecta solo tras cerrar/abrir el terminal. (b) BID/ASK/spread coinciden con la ventana "Observación de mercado" (muestreo manual 20 ticks, diferencia 0). (c) Velas M1–D1 sin errores OHLC, sin duplicados, última vela marcada abierta y el resto cerradas. (d) Detecta tick viejo > umbral → `STALE` y `signals_allowed=false`. (e) Offset de hora del servidor verificado. (f) Ningún endpoint de órdenes. |
| **2 Dashboard** | React + Lightweight Charts + WS | Vela en vivo se actualiza < 1 s; responsive en iPhone (Safari) y desktop; tema oscuro/claro; banner de estado de conexión; datos demo etiquetados "DEMO". |
| **3 Motor técnico** | Indicadores + MTF | Indicadores iguales a los integrados de MT5 (EMA/RSI/ATR/ADX Wilder/MACD/Bands) con tolerancia ≤ 1e-6 relativo en las últimas 500 barras (con 1500 de calentamiento); tendencia por TF reproducible; cálculos solo sobre velas cerradas (test anti-lookahead). |
| **4 Estrategias** | 18 reglas + radar + máquina de estados | Cada regla con tests unitarios sobre series sintéticas y casos reales grabados; dedup; eventos ordenados; score con desglose. |
| **5 Riesgo** | Calculadora + protecciones | Lotaje igual a cálculo manual (y a `order_calc_profit`) en 10 casos; redondeo hacia abajo a `volume_step`; rechazo si `volume_min` excede riesgo. |
| **6 IA** | Explicaciones en español | Respuestas citan solo cifras del input (validador); cache por hash; sistema funciona con IA caída. |
| **7 Backtesting** | Motor + métricas | Mismas señales que en vivo para un período grabado; split 60/20/20; costos (spread, comisión, slippage) aplicados; regla conservadora SL-primero intrabarra. |
| **8 Notificaciones** | Telegram + Web Push | Sin duplicados (alert_key), rate-limit, alerta de desconexión MT5 < 30 s. |
| **9 Producción** | VPS + backups + monitoreo | Funcionamiento 7 días continuos, backups verificados, secretos fuera del repo, entornos dev/test/prod separados. |

No se pasa a producción sin: calidad de datos verificada (F1), tests de riesgo (F5) y resultados fuera de muestra (F7) + paper trading.

---

## 6. Costos estimados (mensuales, USD, verificar precios vigentes)

| Servicio | Opción | Estimado |
|---|---|---|
| VPS Windows (2 vCPU, 4 GB) | Contabo / Vultr / Hetzner+licencia / AWS Lightsail Windows | 15 – 45 |
| Exness + MT5 | Cuenta demo/real | 0 |
| Supabase | Free (dev) → Pro | 0 – 25 |
| OpenAI API | Event-driven, modelo económico para resúmenes, ~50–200 llamadas/día | 3 – 30 |
| Telegram Bot API | — | 0 |
| Web Push (VAPID) | — | 0 |
| Calendario/noticias | RSS públicos (0) / proveedor pago | 0 – 50+ |
| Dominio + TLS | Cloudflare | ~1 |
| Túnel privado | Tailscale (personal) | 0 |
| **Total** | | **~20 – 150** |

---

## 7. Seguridad (transversal)

- Credenciales de Exness solo en `.env` del VPS (o ya logueado en el terminal); nunca en frontend ni en BD.
- Gateway escucha en `127.0.0.1`; acceso externo solo por túnel privado + `GATEWAY_API_KEY`.
- Backend público valida JWT de Supabase; RLS en todas las tablas.
- `.env` en `.gitignore`; claves rotables; logs sin secretos.
- Entornos separados: proyectos Supabase distintos para dev y prod.
