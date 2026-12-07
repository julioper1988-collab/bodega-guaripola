# Definiciones matemáticas

Notación: barra cerrada `t` (nunca la abierta), `O,H,L,C` en BID, `ATR = ATR(14)` (por defecto media simple del TR, igual que MT5; configurable a Wilder), `pt` = point del símbolo, `sp_t` = spread de la barra en precio. Todos los umbrales son parámetros configurables (valores por defecto entre paréntesis). **Regla anti-lookahead:** cualquier decisión en `t` usa solo datos `≤ t`.

---

## 1. Primitivas

| Primitiva | Definición |
|---|---|
| **Pivot alto (k=3)** | `H_i > H_j ∀ j∈[i−k, i)` y `H_i ≥ H_j ∀ j∈(i, i+k]` (con máximos iguales cuenta el primero). Se confirma en `t = i+k` (no antes). |
| **Pivot bajo** | simétrico con `L` (`<` izquierda, `≤` derecha). |
| **HH / HL / LH / LL** | Comparar pivot actual con el anterior del mismo tipo, con tolerancia `ε = 0.1·ATR`: HH si `P_n > P_{n−1}+ε`, LH si `P_n < P_{n−1}−ε`, igual si dentro de ε. |
| **Pendiente EMA** | `slope_n = (EMA_n[t] − EMA_n[t−5]) / ATR[t]` |
| **Nivel S/R** | Cluster de pivots cuyo precio difiere `≤ 0.25·ATR`; nivel = media; válido si `toques ≥ 2`; fuerza = `toques + 0.5·(pivots en últimos 100 bars)`. Soporte si nivel < C, resistencia si > C. |
| **Rango lateral** | Ventana N(20): `(max H − min L) ≤ 3·ATR` y `ADX < 20`. Techo/piso = max H / min L. |
| **Tendencia TF** | ALCISTA: `C > EMA50 > EMA200`, `slope_50 > 0.1`, último pivot alto HH y último bajo HL, `ADX ≥ 20`. BAJISTA: simétrico. LATERAL: `ADX < 20` y `|slope_50| < 0.05`. TRANSICIÓN: resto. |
| **BOS alcista** | Estructura alcista y `C_t > último pivot alto confirmado`. |
| **CHoCH alcista** | Estructura bajista (LH+LL) y `C_t > último LH`. |
| **Retest de nivel X (tras ruptura en b)** | Existe `t ∈ (b, b+10]` con `L_t ≤ X + 0.25·ATR` y `C_t > X`. |
| **Falsa ruptura alcista (bull trap)** | `H_t > R + 0.1·ATR` y `C_t < R` (o `C_{t+1} < R` si `C_t > R`). |
| **Barrido de máximo** | `H_t > pivot alto` y `C_t < pivot alto` (mecha ≥ 0.1·ATR por encima). |
| **FVG alcista** | `L_t > H_{t−2}` y `L_t − H_{t−2} ≥ 0.2·ATR`. Zona `[H_{t−2}, L_t]`. Mitigado cuando `L ≤ H_{t−2}` en barra posterior. |
| **Order Block alcista** | Última vela bajista (`C<O`) antes de un impulso que produce BOS alcista con `rango del impulso ≥ 1.5·ATR` en ≤ 3 barras. Zona `[L, O]` de esa vela. *(Inferencia técnica, no dato institucional.)* |
| **Zona de liquidez** | Cluster de ≥2 pivots altos (o bajos) "iguales" (`≤ 0.1·ATR`) no barridos. *(Inferencia.)* |
| **Doble techo** | Dos pivots altos `P1,P2` con `|P1−P2| ≤ 0.3·ATR`, separación ≥ 5 barras, valle intermedio `V` con `min(P1,P2) − V ≥ 1·ATR`. Confirmado si `C_t < V`. Doble suelo: simétrico. |
| **Canal** | Regresión lineal sobre últimos ≥3 pivots altos y ≥3 bajos; pendientes mismo signo, `|m_h − m_l| / |m̄| ≤ 0.25`, `R² ≥ 0.8` en ambas. |
| **Divergencia regular alcista** | Dos pivots bajos con `L_2 < L_1` y `RSI(L_2) > RSI(L_1) + 2`, separados 5–60 barras. Oculta: `L_2 > L_1` y `RSI_2 < RSI_1`. Bajistas: simétricas en pivots altos. |
| **Pullback (en tendencia alcista)** | Desde último pivot alto, retroceso `≥ 0.382` del último impulso o contacto con EMA20/50. |

### Velas japonesas (`body=|C−O|`, `rng=H−L`, `up=H−max(O,C)`, `dn=min(O,C)−L`)

| Patrón | Condición |
|---|---|
| Doji | `body ≤ 0.1·rng` |
| Martillo / Pin alcista | `dn ≥ 2·body`, `up ≤ 0.3·body` (o `≤0.1·rng`), `rng ≥ 0.5·ATR` |
| Estrella fugaz | simétrico con `up` |
| Envolvente alcista | `C_{t−1}<O_{t−1}`, `C_t>O_t`, `O_t ≤ C_{t−1}`, `C_t ≥ O_{t−1}`, `body_t ≥ 1.2·body_{t−1}` |
| Inside bar | `H_t < H_{t−1}` y `L_t > L_{t−1}` |

---

## 2. Plantilla común de señal

- **Precio de ejecución hipotético**: BUY = ASK = `BID + spread`; SELL = BID.
- **Evaluación de SL/TP**: BUY sobre BID; SELL sobre ASK (`H + sp`, `L + sp`).
- **SL** = extremo estructural ± `buffer` donde `buffer = max(0.3·ATR, 2·spread)`.
- **R** = `|entrada − SL|`.
- **TP1** = `entrada ± 1.0R`, o el nivel opuesto más cercano si su RR ≥ 1.0 y < 1.5.
- **TP2** = primer S/R opuesto con RR en [1.5, 3], si no `±2R`.
- **TP3** = extensión Fibonacci 1.618 del último impulso si RR en [2.5, 5], si no `±3R` (siempre más allá de TP2).
- **Vigencia** = `n_exp` barras del TF de la señal (12) sin alcanzar la entrada → Expirada.
- **Filtros duros (descartan, no puntúan)**: `data_status≠OK`, `spread > máx`, `RR(TP2) < 1.2`, lotaje mínimo > riesgo permitido, evento de alto impacto en ±15 min (cuando exista módulo de noticias), señal duplicada.

### Estados (transiciones permitidas)

```
VIGILANDO → ACERCANDOSE (dist ≤ 0.5·ATR) → ESPERANDO_CIERRE | ESPERANDO_RETEST
→ CONFIRMACION_PARCIAL → CONFIRMADA → ENTRADA_ALCANZADA → TP1 → TP2 → TP3
cualquiera antes de ENTRADA_ALCANZADA → INVALIDADA | EXPIRADA
ENTRADA_ALCANZADA / TP1 / TP2 → SL_ALCANZADO
```
Cada transición se guarda en `signal_events` con `seq`, hora del servidor, precio y lado (BID/ASK). Si en una misma barra se tocan SL y TP → se asume **SL primero** (conservador) salvo que existan ticks para desempatar.

---

## 3. Estrategias (TF de setup por defecto: M15/M30; confirmación M5; contexto H1/H4)

`T_ctx` = tendencia H1/H4. "A favor" = mismo sentido que `T_ctx`; "contra" = señal marcada **contratendencia** con penalización de score.

| Código | Setup | Trigger (barra cerrada) | Entrada | SL | Invalidación |
|---|---|---|---|---|---|
| B1 Soporte | Precio a ≤ 0.5·ATR de soporte (fuerza ≥2) | Vela alcista de rechazo (martillo/envolvente) con `L ≤ S+0.25ATR`, `C > S` | C_t (ASK) | `S − buffer` | `C < S − 0.25ATR` |
| B2 Ruptura resistencia | Resistencia R, `T_ctx` ≠ bajista | `C_t > R + 0.1ATR`, `body ≥ 0.6·rng`, vol_ticks > SMA20 | C_t | `min(L_t, R) − buffer` | `C < R` en 2 barras |
| B3 Retest | B2 ocurrido en b | Retest de R (def.) + vela alcista | `R + 0.1ATR` límite | `R − buffer` | `C < R − 0.25ATR` |
| B4 Cruce EMA | — | EMA9 cruza ↑ EMA20; ambas > EMA50; slope_50 > 0 | C_t | último pivot bajo − buffer | EMA9 < EMA20 |
| B5 Pullback EMA | Tendencia alcista TF; `max_{j∈[t−5,t)} (C_j − EMA_n,j) ≥ 0.5ATR` y `L_{t−1} > EMA_n + 0.1ATR` (primer contacto) | `L_t ≤ EMA_n + 0.1ATR` y `C_t > EMA_n` (n∈{9,20,50}) | C_t | `min(L_t, EMA_n) − buffer` | `C < EMA50` |
| B6 Reversión | Tendencia bajista madura o barrido de mínimo | CHoCH alcista en TF de setup | C_t / retest | pivot bajo − buffer | nuevo LL |
| B7 Divergencia | Divergencia regular alcista en pivot bajo | Cierre > máximo de la vela del pivot | C_t | pivot − buffer | `C < pivot` |
| B8 Rango | Rango lateral válido | Rechazo en piso (`L ≤ piso+0.2ATR`, `C > piso`) | C_t | `piso − buffer` | ruptura del piso |
| B9 Fibonacci profundo | Tendencia alcista; impulso SL→SH | `L_t ∈ [0.618, 0.786]` del retroceso y vela de rechazo | C_t | debajo de 0.886 o del SL del impulso − buffer | `C < 0.886` |
| S1–S8 | Simétricas de B1–B8 | | | | |
| S9 Falsa ruptura alcista | Bull trap en resistencia | Definición de falsa ruptura | C_t (BID) | `H_trap + buffer` | `C > H_trap` |

Cada estrategia es una función pura `detect(ctx) -> list[Setup]` (`services/core/strategies.py`, `STRATEGY_VERSION`).

Notas de implementación (v1):
- Estado inicial según lo cumplido en la última vela cerrada: VIGILANDO/ACERCANDOSE (cerca del nivel), ESPERANDO_CIERRE (nivel tocado sin vela de rechazo), ESPERANDO_RETEST (ruptura sin retesteo), CONFIRMACION_PARCIAL (trigger sin todos los filtros), CONFIRMADA.
- S5 requiere tendencia bajista del TF; B2/S2 se omiten si el contexto es opuesto.
- Clave de deduplicación: símbolo|estrategia|TF|dirección|referencia (nivel o barra). Tras cerrarse, la misma clave no genera señal hasta pasar `expiry_bars` velas.
- Pendiente: canales (regresión sobre pivots) — no usado por ninguna estrategia v1.

---

## 4. Puntuación de confluencia (0–100, no es probabilidad)

`score = Σ w_i · c_i`, `c_i ∈ [0,1]`, `Σ w_i = 100`. Pesos iniciales (se ajustan solo tras backtest validado, por estrategia):

| Componente | w | c_i |
|---|---|---|
| Tendencia multitemporal | 15 | fracción de TF de contexto alineados (H4,H1 ×2; M30,M15 ×1) |
| Posición/pendiente EMA | 10 | 1 si orden 9>20>50 (BUY) y slope_50>0.1; 0.5 parcial |
| Cruce EMA reciente | 5 | 1 si cruce a favor ≤ 5 barras |
| Fuerza ADX | 8 | `clip((ADX−15)/20, 0, 1)` (inverso para rango) |
| S/R | 12 | `min(fuerza/4,1)` del nivel usado |
| Cierre de vela | 8 | 1 si trigger en barra cerrada con `body ≥ 0.5·rng` |
| Retest | 7 | 1 si hubo retest válido |
| Volumen (ticks) | 6 | `clip(vol/SMA20 − 0.8, 0, 1)` |
| Volatilidad | 6 | 1 si `ATR/ATR_SMA100 ∈ [0.7, 1.8]`, decae fuera |
| Spread | 5 | `1 − clip(spread/(0.1·ATR), 0, 1)` |
| Riesgo/beneficio | 8 | `clip((RR_TP2 − 1)/2, 0, 1)` |
| Estructura | 6 | 1 si BOS/CHoCH a favor |
| Divergencia | 4 | 1 si divergencia a favor |

Contratendencia: `score × 0.8`. Salida: score + lista de condiciones cumplidas/faltantes con su aporte.

---

## 5. Riesgo

```
riesgo_$      = capital · %riesgo
pérdida/lote  = (|E − SL| / tick_size) · tick_value + spread_cost/lote + comisión/lote
lote_raw      = riesgo_$ / pérdida/lote
lote          = floor(lote_raw / volume_step) · volume_step
si lote < volume_min → INCOMPATIBLE (advertir, descartar)
margen        = mt5.order_calc_margin(...)  (cálculo, no envía órdenes)
reparto TP    = p1,p2,p3 (ej. 50/30/20) redondeado a volume_step; resto al TP1
```
Protecciones: pérdida diaria máx., riesgo acumulado abierto máx., operaciones/día, N pérdidas consecutivas → aviso + descanso, spread > p95 histórico → aviso, `ATR/ATR_SMA100 > 2.5` → volatilidad extrema. **Sin martingala** ni aumentos de lote tras pérdidas.

## 6. Backtesting

- Iteración barra a barra con el mismo `detect()`; señales solo en barras cerradas.
- Llenado: entrada en siguiente tick/barra con spread de la barra + slippage configurable; comisión por lote.
- Split cronológico 60% desarrollo / 20% validación / 20% fuera de muestra (no tocado hasta el final). Walk-forward opcional.
- Métricas: n, win rate, profit factor, expectativa (R y $), max drawdown, racha perdedora, por estrategia/hora/TF/régimen (tendencia/rango/volatilidad).
