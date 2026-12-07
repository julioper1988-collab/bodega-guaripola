# Producción (Fase 9) — VPS Windows

> El sistema **no envía órdenes**. Producción = análisis y alertas 24/7 con datos reales verificados.
> No pase a producción sin completar la **lista de verificación previa** (sección 7).

## 1. Servidor

- VPS Windows Server 2019/2022 (o Windows 10/11), 2 vCPU, 4 GB RAM, 40 GB SSD. Cercano al servidor del bróker (latencia baja).
- Usuario Windows dedicado, contraseña fuerte, RDP solo por Tailscale/VPN o IP restringida (no 3389 abierto a Internet).
- Windows Update automático fuera del horario de mercado de interés; zona horaria indiferente (todo se maneja en UTC).
- Python 3.12 de python.org (Add to PATH). Repositorio clonado en p.ej. `C:\TradingAIPro`.

## 2. MetaTrader 5

1. Instalar MT5 de Exness, iniciar sesión, marcar *Guardar contraseña*.
2. *Herramientas → Opciones → Gráficos → Máx. barras en gráfico*: 100000 (backtests largos).
3. Abrir MT5 al iniciar sesión (acceso directo en `shell:startup`).
4. Inicio de sesión automático del usuario (`netplwiz`) para que todo vuelva tras un reinicio.
5. El gateway solo **lee** datos (no existe código de envío de órdenes; un test lo verifica).

## 3. Instalación y configuración

```bat
scripts\instalar.bat
```
Editar `.env` (creado por `configurar.py`, nunca se sube a git):

| Variable | Producción |
|---|---|
| `CORE_ENV` | `prod` (el core rechaza arrancar con DEMO, claves < 32 caracteres o host expuesto) |
| `CORE_DEMO_MODE` | `false` |
| `MT5_PATH` | ruta de `terminal64.exe` si hay más de una instalación |
| `CORE_DB_PATH` | `data/signals.db` (prod) — use `data/signals_test.db` en pruebas |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | opcional |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | alertas y monitoreo |
| `CORE_VAPID_SUBJECT` | `mailto:` con un correo suyo |
| `LOG_DIR` | `logs` (por defecto) |

**Separación de entornos**: una carpeta por entorno (`C:\TradingAIPro-dev`, `-test`, `-prod`) con su propio `.env`, base de datos y puertos (`8000/8001` prod; p.ej. `8100/8101` test). Desarrollo en su PC con `CORE_DEMO_MODE=true`.

## 4. Arranque automático, reinicio y monitoreo

En PowerShell (usuario del servicio):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\registrar_tareas.ps1
```
- `TradingAIPro-Inicio`: al iniciar sesión ejecuta `iniciar_produccion.bat` → gateway y core con **reinicio automático** (`bucle.bat`, registro en `logs\reinicios.log`).
- `TradingAIPro-Backup`: diario 03:17 → `backups\*.db` (API de backup de SQLite + `integrity_check`, conserva 30).
- `TradingAIPro-Salud`: cada 5 min `GET /api/health`; si falla (dashboard caído, MT5 desconectado, tick > 120 s, motor detenido) avisa por Telegram una vez por cambio de estado.
- Además, el vigilante interno avisa (dashboard/Telegram/push) de desconexión, calidad de datos, spread, volatilidad, límites y noticias.

Logs con rotación (10 MB × 10): `logs\core.log`, `logs\gateway.log`. Auditoría de cambios (método, ruta, resultado, IP): `GET /api/audit`.

## 5. Acceso remoto seguro (iPhone, otra PC)

Los servicios escuchan solo en `127.0.0.1`. Opciones:

**A. Tailscale (recomendado, sin abrir puertos)**
1. Instalar Tailscale en el VPS y en el iPhone/PC (misma cuenta).
2. En el VPS: `tailscale serve --bg --https=443 http://127.0.0.1:8000` → `https://<vps>.<tailnet>.ts.net` con certificado válido (necesario para Web Push e instalación como app en iPhone).
3. El gateway (8001) **nunca** se publica.

**B. Dominio propio + Caddy** (HTTPS automático): `reverse_proxy 127.0.0.1:8000`, firewall solo 443, y además restringir por IP o poner autenticación adicional en Caddy. Más superficie expuesta que A.

Protecciones del core: token Bearer (≥ 32 caracteres en prod), bloqueo de IP tras 10 intentos fallidos en 15 min, CSP estricta, `no-store` en API, WebSocket con token.

## 6. Copias de seguridad y restauración

- Automáticas en `backups\`. Copie esa carpeta fuera del VPS (OneDrive/Drive/S3) — por ejemplo con una tarea adicional.
- `.env` **no** se incluye (secretos): guárdelo cifrado en un gestor de contraseñas.
- Restaurar: detener la tarea de inicio (cerrar las ventanas *TAP*), copiar `backups\signals-AAAAMMDD-HHMMSS.db` a `data\signals.db`, iniciar.
- Probar una restauración al menos una vez antes de depender de ella.

## 7. Lista de verificación previa a producción (obligatoria)

Calidad de datos
- [ ] `scripts\verificar.bat` sin errores durante 24 h de mercado; `reports\` revisado (offset, huecos, spreads).
- [ ] Velas M1/M5/H1 del dashboard coinciden con el gráfico MT5 (OHLC y hora) en 10 muestras.

Indicadores
- [ ] EMA/RSI/MACD/ADX/ATR/Bollinger del panel vs indicadores de MT5 en la misma vela cerrada: diferencia ≤ 0,01 % (criterio en `ARQUITECTURA.md`).

Riesgo
- [ ] 10 cálculos de lote/pérdida en SL contra MT5 (README Fase 5). Margen contra el terminal.
- [ ] Límites (pérdida diaria, operaciones/día, pérdidas seguidas) probados registrando operaciones de prueba.

Estrategias
- [ ] Backtest con histórico real ≥ 6 meses por estilo con spread real (`spread_min_points`), deslizamiento y comisión.
- [ ] Solo habilitar en el radar/alertas las estrategias con ≥ 100 operaciones, PF > 1,2 y expectativa > 0 en desarrollo, validación y fuera de muestra.
- [ ] Paper trading: ≥ 4 semanas de señales en vivo (`Backtest → Señales en vivo`) consistentes con el backtest.

Seguridad
- [ ] `CORE_ENV=prod` arranca sin errores; `.env` fuera de git; RDP no expuesto; solo HTTPS por Tailscale/Caddy.
- [ ] Tokens rotados respecto de desarrollo. Backups fuera del VPS y restauración probada.
- [ ] Alerta de prueba recibida por Telegram y push; chequeo de salud probado cerrando MT5.

## 8. Operación

- Actualizar: cerrar ventanas *TAP*, `git pull`, `.venv\Scripts\pip install -r requirements-gateway.txt`, `python -m pytest -q`, reiniciar sesión o ejecutar `iniciar_produccion.bat`.
- Rotar `CORE_DASHBOARD_TOKEN` / `GATEWAY_API_KEY` cada 90 días o ante sospecha (editar `.env` y reiniciar).
- Revisar semanalmente `logs\`, `GET /api/audit`, backups y estadísticas en vivo vs backtest.

## 9. Opcionales y pendientes

- **Supabase**: el esquema con RLS está en `db/migrations/001_init.sql`, pero el sistema usa SQLite local; la sincronización/migración y Supabase Auth **no están implementadas**. SQLite es suficiente para un usuario en un VPS.
- **Docker** (`Dockerfile.core`): solo el core; el gateway requiere Windows + MT5. Imagen **no verificada** en este entorno.
- **WhatsApp**: futuro (API de WhatsApp Business requiere cuenta verificada).
- **Noticias automáticas**: implementar un `NewsProvider` para un calendario económico con API oficial.
