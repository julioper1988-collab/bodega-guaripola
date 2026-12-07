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
| 3 Motor técnico | EMA 9/20/50/100/200, RSI, MACD, ADX/±DI, ATR, Bollinger, VWAP (aprox.), Fibonacci, pivots HH/HL/LH/LL, tendencia por TF (M1–D1) con condiciones explicadas. Configurable desde el panel. Tests vs implementaciones de referencia + anti-lookahead. **Pendiente comparación contra MT5 real.** |
| 4 Estrategias | 18 reglas (B1–B9, S1–S9), SL/TP1-3 con RR, puntuación 0–100 desglosada, máquina de estados por tick (BID/ASK), historial SQLite, radar con filtros y detalle. Probado con series sintéticas y DEMO. **Pendiente con datos reales y backtesting (Fase 7) antes de confiar en pesos/reglas.** |
| 5 Riesgo | Lotaje por capital/%/SL/tick value/step/mínimo/máximo/comisión, margen (MT5 `order_calc_margin`), ganancia por TP y reparto, protecciones (pérdida diaria, riesgo acumulado, operaciones/día, pérdidas consecutivas + descanso, spread, volatilidad). Descarta oportunidades con lotaje mínimo incompatible. Diario de operaciones reales manual. **Pendiente validar contra MT5 real.** |
| 6 IA | Explicación en español (OpenAI) de datos ya calculados, 10 secciones. Validación anti-invención de cifras, caché por estado, intervalo mínimo y tope diario. Sin clave → resumen automático determinista. **Pendiente probar con clave real.** |
| 7 Backtesting | Misma lógica de detección/plan/puntuación/estados que en vivo, sin lookahead (test de truncamiento y de paridad con el constructor en vivo), SL antes que TP intravela, spread por vela + piso, deslizamiento, comisión, salidas parciales, métricas (PF, expectativa, DD, rachas) por estrategia/dirección/hora/condición, segmentos 60/20/20, corridas guardadas. Estadísticas de señales en vivo (paper trading). **Pendiente correr con histórico real de MT5.** |
| 8 Alertas y noticias | Alertas de señales (nueva, acercándose, confirmada, invalidada, entrada, TP, SL, expirada) y de sistema (MT5 desconectado, calidad de datos, spread alto, volatilidad extrema, límite de riesgo, noticia de alto impacto). Canales: dashboard con sonido, Telegram, Web Push (PWA). Deduplicación y límite por minuto. Calendario de noticias manual/JSON con clasificación dato/rumor/interpretación y aviso en ventana. WhatsApp: futuro. **Pendiente probar Telegram/push reales.** |
| 9 Producción | Guía VPS Windows (`docs/PRODUCCION.md`): arranque automático con reinicio, tareas programadas, backups SQLite verificados, chequeo de salud con aviso Telegram, logs rotativos, auditoría, bloqueo por fuerza bruta, `CORE_ENV=prod` con validaciones, acceso por Tailscale HTTPS, lista de verificación previa. Supabase y Docker: opcionales/no verificados. **Producción solo tras completar la lista de verificación.** |

## Prueba rápida en Windows (scripts)

1. Instalar Python 3.12 desde python.org (marcar **Add python.exe to PATH**).
2. Descargar el código (rama `claude/youthful-gates-2x1c53`) y abrir la carpeta `trading-ai-pro`.
3. `scripts\instalar.bat` → crea `.venv`, instala dependencias y genera `.env` con claves. **Anotar el token del dashboard.**
4. Sin MT5: `scripts\demo.bat` → abre http://127.0.0.1:8000 con datos FICTICIOS.
5. Con MT5 (abierto, logueado en Exness, `BTCUSDm` en Observación de mercado):
   - `scripts\verificar.bat` → reporte de Fase 1 en `reports\`.
   - `scripts\iniciar.bat` → gateway + dashboard con datos reales.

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

## Fase 3 — motor técnico

- `GET /api/chart?symbol&tf&count` → velas + series de indicadores (la última barra puede estar abierta).
- `GET /api/analysis?symbol` → tendencia por TF **solo con velas cerradas**, condiciones cumplidas/faltantes, pivots, Fibonacci del último impulso, resumen H4+H1.
- Parámetros opcionales: `rsi_n, atr_n, atr_method(sma|wilder), adx_n, macd_fast, macd_slow, macd_signal, macd_signal_method(sma|ema), bb_n, bb_k, pivot_k`.
- Se piden 1500 barras extra de calentamiento para que EMA200 converja.

**Verificación contra MT5** (criterio de aceptación): en el terminal agregar Moving Average (Exponential, Close), RSI, ATR, *ADX Wilder*, MACD, Bands con los mismos periodos y comparar los valores de las últimas velas cerradas con `/api/chart`. Equivalencias: ATR `sma` = ATR de MT5; MACD señal `sma` = MACD de MT5; ADX = "Average Directional Movement Index Wilder".

## Fase 4 — estrategias y radar

- Motor en segundo plano: al cerrar cada vela de M1/M5 (scalping) y M15/M30 (intraday) ejecuta las 18 reglas; en cada tick avanza estados (entrada con ASK/BID, SL/TP con BID/ASK, SL primero si coinciden).
- Señales suspendidas si los datos no están `OK/DEGRADED`. Filtros duros: RR(TP2) < 1.2, spread > 0.25 ATR.
- `GET /api/signals?symbol&scope=active|history|all`, `GET /api/signals/{id}` (con eventos).
- Historial en `CORE_DB_PATH` (SQLite, por defecto `data/signals.db`; DEMO usa `data/signals_demo.db`). Migración a Supabase en Fase 9 (esquema en `db/migrations`).
- Reglas y fórmulas: `docs/ESTRATEGIAS.md`. Pesos de puntuación **sin validar**.

## Fase 5 — riesgo

- `GET /api/risk/status`, `PUT /api/risk/settings`, `POST /api/risk/calc`, `GET/POST /api/trades`, `POST /api/trades/{id}/close`.
- Gateway: `GET /account` (login enmascarado), `GET /symbols/{s}/margin` (cálculo del terminal, no envía órdenes).
- `lote = floor((capital × %riesgo) / (|E−SL| / tick_size × tick_value + comisión) / step) × step`. Si `< volume_min` → incompatible y la oportunidad se descarta.
- Sin martingala: el lote nunca depende de pérdidas previas (test incluido).
- Límites diarios basados en **operaciones reales registradas manualmente** (el sistema no ejecuta órdenes).

**Verificación con MT5** (criterio de aceptación): para 10 combinaciones entrada/SL comparar `loss_at_sl` con la pérdida que muestra MT5 al arrastrar un SL en una orden de prueba (sin enviarla), o con `order_calc_profit`, y el margen con el que informa el terminal.

## Fase 6 — análisis IA

- `.env`: `OPENAI_API_KEY`, `OPENAI_MODEL` (sin ellos funciona igual con resumen automático). `CORE_AI_MIN_INTERVAL_S` (300), `CORE_AI_MAX_CALLS_PER_DAY` (100).
- `GET /api/ai?symbol=…&force=true`. Solo se consulta a la IA si cambió el estado (tendencias, señales, protecciones, precio en pasos de 0,5 ATR M15).
- La IA recibe solo JSON calculado por el motor. Toda cifra ≥ 10 de la respuesta debe existir en esos datos (±0,1 %); si no, se descarta y se muestra el resumen automático.
- Respuestas guardadas en `ai_analyses` (SQLite) con tokens usados.

## Fase 7 — backtesting

- Dashboard → botón **Backtest**, o `POST /api/backtest` (`symbol, style, tf, bars, spread_min_points, slippage_points, commission_per_lot, risk_usd, min_score, strategies`). `GET /api/backtest`, `GET /api/backtest/{id}`, `GET /api/stats` (señales en vivo cerradas).
- Histórico: el gateway pide hasta 100.000 velas; MT5 entrega como máximo lo configurado en *Herramientas → Opciones → Gráficos → Máx. barras en gráfico*.
- El spread de vela de MT5 suele ser el **mínimo** del período: usar `spread_min_points` con el spread típico real.
- Resultado en R (1R = distancia entrada–SL planificada) y en $ con riesgo fijo por operación. Reparto TP 50/30/20, el resto sale en SL (sin mover a break-even).
- Segmentos cronológicos 60/20/20 (desarrollo/validación/fuera de muestra). No se optimiza nada automáticamente: si se ajustan pesos o reglas, hacerlo mirando solo *desarrollo* y confirmar en *validación*; *fuera de muestra* se mira una sola vez al final.
- Criterio mínimo sugerido antes de confiar en una estrategia: ≥ 100 operaciones, PF > 1,2 y expectativa > 0 en los tres segmentos con costos realistas.

## Fase 8 — alertas y noticias

- Tarjeta **Alertas**: eventos, canales, puntuación mínima, *Enviar prueba*.
- **Telegram**: crear bot con @BotFather, obtener chat id (p.ej. @userinfobot), poner `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` en `.env`, reiniciar, *Enviar prueba*.
- **Web Push**: requiere HTTPS (o `localhost`). Claves VAPID generadas automáticamente y guardadas en la base local. Poner un correo real en `CORE_VAPID_SUBJECT`. En **iPhone** (iOS 16.4+): abrir el dashboard por HTTPS en Safari → Compartir → *Agregar a inicio* → abrir desde el ícono → *Activar push en este dispositivo*.
- **Sonido**: el navegador lo habilita tras el primer toque/clic en la página.
- **Noticias**: tarjeta *Noticias* (carga manual) o archivo `data/news_calendar.json`: `[{"time_utc": 1767225600, "title": "...", "impact": "alto|medio|bajo", "kind": "dato|rumor|interpretacion", "assets": ["USD","BTC"], "source": "..."}]`. Los eventos de impacto alto agregan advertencia a las señales y a la IA dentro de la ventana (`CORE_NEWS_BEFORE_MIN`/`AFTER_MIN`). No se descargan noticias de terceros todavía (interfaz `NewsProvider` lista).
- API: `GET/PUT /api/notify/config`, `POST /api/notify/test`, `GET /api/notifications?after=`, `POST /api/push/subscribe|unsubscribe`, `GET/POST /api/news`, `DELETE /api/news/{id}`.

## Fase 9 — producción

Ver **`docs/PRODUCCION.md`** (servidor, MT5, `.env` por entorno, `scripts\registrar_tareas.ps1`, acceso remoto seguro, backups, lista de verificación previa obligatoria). `GET /api/health` (sin auth, sin datos sensibles) para monitoreo; `GET /api/audit` para auditoría.

## Tests (cualquier SO)

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
Los tests usan un doble del módulo MT5 con **datos sintéticos**; no validan precios reales.
