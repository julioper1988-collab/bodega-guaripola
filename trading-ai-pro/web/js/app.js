/* Trading AI Pro — dashboard (Fase 2). Sin dependencias salvo Lightweight Charts. */
(() => {
  "use strict";
  const LWC = window.LightweightCharts;
  const $ = (id) => document.getElementById(id);
  const TF_SECS = { M1: 60, M5: 300, M15: 900, M30: 1800, H1: 3600, H4: 14400, D1: 86400 };
  const TZ_SHIFT = -new Date().getTimezoneOffset() * 60; // LWC muestra UTC: desplazar a hora local
  const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
  const p2_ = (n) => String(n).padStart(2, "0");
  const hhmm = (t) => { const d = new Date(t * 1000); return `${p2_(d.getUTCHours())}:${p2_(d.getUTCMinutes())}`; };
  const ddmm = (t) => { const d = new Date(t * 1000); return `${p2_(d.getUTCDate())}/${p2_(d.getUTCMonth() + 1)}`; };
  const STALE_MS = 5000;

  const state = {
    token: localStorage.getItem("tap_token") || "",
    symbol: localStorage.getItem("tap_symbol") || "",
    tf: localStorage.getItem("tap_tf") || "M5",
    demo: false,
    lastBar: null,       // en UTC (sin desplazar)
    offsetH: 0,
    lastMsgAt: 0,
    ws: null,
    wsBackoff: 1000,
    refetchTimer: null,
  };

  // ---------- API ----------
  async function api(path) {
    const r = await fetch(path, { headers: { Authorization: `Bearer ${state.token}` } });
    if (r.status === 401) { askToken(true); throw new Error("401"); }
    if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
    return r.json();
  }

  async function apiSend(method, path, body) {
    const r = await fetch(path, { method, headers: { Authorization: `Bearer ${state.token}`, "Content-Type": "application/json" },
                                  body: JSON.stringify(body) });
    if (r.status === 401) { askToken(true); throw new Error("401"); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail || r.status));
    return j;
  }

  function askToken(failed) {
    $("login-err").hidden = !failed;
    if (!$("login").open) $("login").showModal();
  }

  // ---------- configuración de indicadores (localStorage; BD en fases siguientes) ----------
  const EMA_COLORS = { 9: "#2962FF", 20: "#F23645", 50: "#FF9800", 100: "#00BCD4", 200: "#3949AB" };
  const DEFAULT_CFG = {
    show: { ema9: true, ema20: true, ema50: true, ema100: false, ema200: true, bb: false, vwap: false,
            fib: false, volume: true, rsi: true, macd: false, adx: false },
    p: { rsi_n: 14, atr_n: 14, atr_method: "sma", adx_n: 14, macd_fast: 12, macd_slow: 26, macd_signal: 9,
         macd_signal_method: "sma", bb_n: 20, bb_k: 2, pivot_k: 3 },
  };
  const loadCfg = () => {
    try {
      const c = JSON.parse(localStorage.getItem("tap_ind") || "{}");
      return { show: { ...DEFAULT_CFG.show, ...c.show }, p: { ...DEFAULT_CFG.p, ...c.p } };
    } catch { return structuredClone(DEFAULT_CFG); }
  };
  state.cfg = loadCfg();
  const paramQS = () => new URLSearchParams(Object.entries(state.cfg.p).map(([k, v]) => [k, String(v)])).toString();

  // ---------- gráfico ----------
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  let chart, candles, volume, ind = {}, fibLines = [];

  function buildChart() {
    if (chart) chart.remove();
    ind = {}; fibLines = []; state.sigLines = [];
    chart = LWC.createChart($("chart"), {
      autoSize: true,
      timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 6,
        // Hora:minuto en cada marca; la fecha solo al cambiar de día/mes/año
        tickMarkFormatter: (t, type) => (type >= 3 ? hhmm(t) : type === 2 ? ddmm(t) : type === 1 ? MESES[new Date(t * 1000).getUTCMonth()] : String(new Date(t * 1000).getUTCFullYear())) },
      localization: { timeFormatter: (t) => `${ddmm(t)} ${hhmm(t)}` },   // etiqueta del cursor: fecha + hora:minuto
      crosshair: { mode: LWC.CrosshairMode.Normal },
    });
    // Leyenda de la vela bajo el cursor (o la última): hora de apertura + OHLC
    const legend = $("chart-legend");
    const showLegend = (b) => { legend.textContent = b ? `${ddmm(b.time)} ${hhmm(b.time)} · A ${fmt(b.open)} · Máx ${fmt(b.high)} · Mín ${fmt(b.low)} · C ${fmt(b.close)}` : ""; };
    chart.subscribeCrosshairMove((p) => {
      const b = p && p.time != null ? p.seriesData.get(candles) : null;
      showLegend(b ? { ...b, time: p.time } : candles.data().at(-1));
    });
    candles = chart.addSeries(LWC.CandlestickSeries, { priceFormat: { type: "price", precision: 2, minMove: 0.01 } });
    volume = null;
    const sh = state.cfg.show;
    const line = (color, title, pane = 0, extra = {}) => chart.addSeries(LWC.LineSeries, {
      color, lineWidth: 1, title, priceLineVisible: false, lastValueVisible: pane !== 0 || title.startsWith("EMA"),
      crosshairMarkerVisible: false, ...extra,
    }, pane);
    if (sh.volume) {
      volume = chart.addSeries(LWC.HistogramSeries, {
        priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false,
        title: "vol. ticks",
      });
      chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    }
    for (const n of [9, 20, 50, 100, 200])
      if (sh[`ema${n}`]) ind[`ema${n}`] = line(EMA_COLORS[n], `EMA ${n}`, 0, { lineWidth: n >= 100 ? 2 : 1 });
    if (sh.bb) {
      const c = css("--muted");
      ind.bb_upper = line(c, "BB+"); ind.bb_mid = line(c, "BB", 0, { lineStyle: 2 }); ind.bb_lower = line(c, "BB-");
    }
    if (sh.vwap) ind.vwap = line("#AB47BC", "VWAP≈", 0, { lineWidth: 2, lineStyle: 1 });
    let pane = 1;
    if (sh.rsi) {
      ind.rsi = line("#7E57C2", `RSI ${state.cfg.p.rsi_n}`, pane);
      for (const lv of [70, 30]) ind.rsi.createPriceLine({ price: lv, color: css("--muted"), lineStyle: 2, lineWidth: 1, axisLabelVisible: false });
      pane++;
    }
    if (sh.macd) {
      ind.macd_hist = chart.addSeries(LWC.HistogramSeries, { priceLineVisible: false, lastValueVisible: false, title: "Hist" }, pane);
      ind.macd = line("#2962FF", "MACD", pane); ind.macd_signal = line("#FF9800", "Señal", pane);
      pane++;
    }
    if (sh.adx) {
      ind.adx = line(css("--text"), "ADX", pane, { lineWidth: 2 });
      ind.pdi = line(css("--up"), "+DI", pane); ind.ndi = line(css("--down"), "-DI", pane);
      ind.adx.createPriceLine({ price: 20, color: css("--muted"), lineStyle: 2, lineWidth: 1, axisLabelVisible: false });
      pane++;
    }
    try {
      const panes = chart.panes();
      panes[0].setStretchFactor(panes.length > 1 ? 3 : 1);   // gráfico principal ~3x cada sub-panel
      panes.slice(1).forEach((p) => p.setStretchFactor(1));
    } catch { /* versión sin API de panes */ }
    applyTheme();
  }

  function applyTheme() {
    const up = css("--up"), down = css("--down");
    chart.applyOptions({
      layout: { background: { color: css("--panel") }, textColor: css("--text") },
      grid: { vertLines: { color: css("--panel-2") }, horzLines: { color: css("--panel-2") } },
      rightPriceScale: { borderColor: css("--border") },
      timeScale: { borderColor: css("--border") },
    });
    candles.applyOptions({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down, borderVisible: false });
    state.upVol = up + "66"; state.downVol = down + "66";
  }

  const toBar = (c) => ({ time: c.time_utc + TZ_SHIFT, open: c.open, high: c.high, low: c.low, close: c.close });
  const toVol = (c) => ({ time: c.time_utc + TZ_SHIFT, value: c.tick_volume,
                          color: c.close >= c.open ? state.upVol : state.downVol });

  function setLine(series, cs, vals) {
    series.setData(cs.map((c, i) => (vals[i] == null ? { time: c.time_utc + TZ_SHIFT } : { time: c.time_utc + TZ_SHIFT, value: vals[i] })));
  }

  async function loadCandles() {
    $("chart-title").textContent = `${state.symbol} · ${state.tf}`;
    try {
      const res = await api(`/api/chart?symbol=${encodeURIComponent(state.symbol)}&tf=${state.tf}&count=500&${paramQS()}`);
      const cs = res.data.candles, iv = res.data.indicators;
      candles.setData(cs.map(toBar));
      if (volume) volume.setData(cs.map(toVol));
      for (const [k, s] of Object.entries(ind)) {
        if (k === "macd_hist") {
          s.setData(cs.map((c, i) => (iv.macd_hist[i] == null ? { time: c.time_utc + TZ_SHIFT }
            : { time: c.time_utc + TZ_SHIFT, value: iv.macd_hist[i], color: iv.macd_hist[i] >= 0 ? state.upVol : state.downVol })));
        } else if (iv[k]) setLine(s, cs, iv[k]);
      }
      const last = cs[cs.length - 1];
      state.lastBar = last ? { ...last } : null;
      // EMA de la barra previa cerrada para actualizar la vela abierta en vivo
      const pi = last && !last.is_closed ? cs.length - 2 : cs.length - 1;
      state.emaPrev = {};
      for (const n of [9, 20, 50, 100, 200]) state.emaPrev[n] = iv[`ema${n}`][pi];
      state.barTimes = cs.map((c) => c.time_utc);
      renderBarState();
      drawFib();
      renderLesson();
    } catch (e) {
      if (e.message !== "401") showConn(`No se pudieron cargar velas: ${e.message}`);
    }
  }

  function drawFib() {
    fibLines.forEach((l) => candles.removePriceLine(l)); fibLines = [];
    const f = state.analysis?.timeframes?.[state.tf]?.fibonacci;
    if (!state.cfg.show.fib || !f) return;
    for (const [lbl, price] of Object.entries(f.levels))
      fibLines.push(candles.createPriceLine({ price, color: lbl.startsWith("ext") ? "#AB47BC" : "#B0884A",
        lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: `Fib ${lbl}` }));
  }

  function updateLiveEma(px) {
    for (const n of [9, 20, 50, 100, 200]) {
      const s = ind[`ema${n}`], prev = state.emaPrev?.[n];
      if (!s || prev == null) continue;
      const a = 2 / (n + 1);
      s.update({ time: state.lastBar.time_utc + TZ_SHIFT, value: px * a + prev * (1 - a) });
    }
  }

  function scheduleRefetch() {
    clearTimeout(state.refetchTimer);
    state.refetchTimer = setTimeout(() => { loadCandles(); loadAnalysis(); }, 1500);
  }

  // Actualiza la vela abierta con el BID (las velas de MT5 son BID).
  function onTick(tick) {
    const b = state.lastBar;
    if (!b || !tick) return;
    const secs = TF_SECS[state.tf];
    const off = state.offsetH * 3600;
    const tUtc = Math.floor(tick.utc_time_msc / 1000);
    const barStart = Math.floor((tUtc + off) / secs) * secs - off; // alineado a hora servidor
    const px = tick.bid;
    if (barStart > b.time_utc) {
      state.lastBar = { time_utc: barStart, open: px, high: px, low: px, close: px, tick_volume: 0, is_closed: false };
      scheduleRefetch(); // sincroniza la vela cerrada con el servidor
    } else if (barStart === b.time_utc) {
      b.high = Math.max(b.high, px); b.low = Math.min(b.low, px); b.close = px; b.is_closed = false;
    } else return;
    candles.update(toBar(state.lastBar));
    if (barStart === b.time_utc) updateLiveEma(px);
    renderBarState();
  }

  // ---------- análisis multitemporal ----------
  const TREND_CLS = { ALCISTA: "up", BAJISTA: "down", LATERAL: "warn", TRANSICION: "warn" };
  async function loadAnalysis() {
    try {
      const res = await api(`/api/analysis?symbol=${encodeURIComponent(state.symbol)}&${paramQS()}`);
      state.analysis = res.data;
      renderAnalysis();
      drawFib();
      renderLesson();
    } catch (e) { if (e.message !== "401") $("mtf-summary").textContent = `Error: ${e.message}`; }
  }

  function renderAnalysis() {
    const a = state.analysis; if (!a) return;
    const sm = a.summary.principal;
    const el = $("mtf-summary");
    el.textContent = `Tendencia principal (H4+H1): ${sm}`;
    el.className = TREND_CLS[sm] || (sm === "CONFLICTO" ? "warn" : "muted");
    const rows = ["H4", "H1", "M30", "M15", "M5", "M1", "D1"].map((tf) => {
      const r = a.timeframes[tf] || {};
      const tr = document.createElement("tr");
      tr.className = "mtf-row";
      const cell = (txt, cls) => { const td = document.createElement("td"); td.textContent = txt; if (cls) td.className = cls; tr.append(td); };
      cell(tf);
      cell(r.trend === "TRANSICION" ? `TRANSICIÓN (${r.lean})` : r.trend || "—", TREND_CLS[r.trend] || "muted");
      cell(r.adx != null ? r.adx.toFixed(0) : "—", "num");
      cell(r.rsi != null ? r.rsi.toFixed(0) : "—", "num");
      cell(r.reliable ? "" : "⚠", "warn");
      tr.title = `${r.role || ""}${r.reliable ? "" : " · datos no confiables"}`;
      const det = document.createElement("tr");
      det.className = "mtf-detail"; det.hidden = true;
      const td = document.createElement("td"); td.colSpan = 5;
      const checks = (r.checks || []).map((c) => `${c.ok ? "✔" : "✘"} ${c.cond}`).join("\n");
      td.textContent = `${r.role || ""}\n${checks || r.reason || ""}\nEMA orden 9/20/50: ${r.ema_order_9_20_50 || "—"} · pendiente EMA50/ATR: ${r.slope_ema50_atr ?? "—"}`;
      det.append(td);
      tr.onclick = () => { det.hidden = !det.hidden; };
      return [tr, det];
    }).flat();
    $("mtf-body").replaceChildren(...rows);
  }

  // ---------- lectura del gráfico (modo aprendizaje) ----------
  let lessonLines = [];
  function renderLesson() {
    const L = state.analysis?.lessons?.[state.tf];
    $("lesson-tf").textContent = `(${state.tf})`;
    $("lesson-steps").replaceChildren(...(L?.steps || []).map((st) => {
      const li = el("li", st.tone ? `t-${st.tone}` : null);
      const det = el("details"); det.append(el("summary", null, "¿Qué significa?"), el("p", null, st.learn));
      li.append(el("div", "l-title", st.title), el("div", null, st.text), det);
      return li;
    }));
    $("lesson-note").textContent = L ? L.note : "Calculando…";
    drawLesson();
  }
  function drawLesson() {
    lessonLines.forEach((l) => candles.removePriceLine(l)); lessonLines = [];
    if (state.mkSeries !== candles) { state.mk = LWC.createSeriesMarkers ? LWC.createSeriesMarkers(candles, []) : null; state.mkSeries = candles; }
    const r = state.analysis?.timeframes?.[state.tf];
    const on = $("lesson-draw").checked && r;
    state.mk?.setMarkers(on ? (r.last_pivots || []).filter((p) => p.label).map((p) => ({
      time: p.time + TZ_SHIFT, position: p.kind === "high" ? "aboveBar" : "belowBar", shape: p.kind === "high" ? "arrowDown" : "arrowUp",
      color: /HH|HL/.test(p.label) ? css("--up") : /LH|LL/.test(p.label) ? css("--down") : css("--muted"), text: p.label,
    })) : []);
    if (!on) return;
    for (const [k, color, name] of [["support", css("--up"), "Soporte"], ["resistance", css("--down"), "Resistencia"]])
      (r.levels?.[k] || []).forEach((x) => lessonLines.push(candles.createPriceLine({ price: x.price, color, lineWidth: 1, lineStyle: 3,
        axisLabelVisible: true, title: `${name} (${x.touches})` })));
  }
  $("lesson-draw").onchange = drawLesson;

  // Cuenta regresiva hasta el cierre de la vela actual (velas alineadas a la hora del servidor)
  function renderBarTimer() {
    const el_ = $("bar-timer"), secs = TF_SECS[state.tf];
    if (state.srvDelta == null || !secs) { el_.textContent = ""; return; }
    const now = Math.floor((Date.now() + state.srvDelta) / 1000);
    const rem = secs - (now % secs);
    const h = Math.floor(rem / 3600), m = Math.floor((rem % 3600) / 60), s_ = rem % 60;
    const p2 = (n) => String(n).padStart(2, "0");
    el_.textContent = `⏱ cierre en ${h ? h + ":" + p2(m) : p2(m)}:${p2(s_)}`;
    el_.classList.toggle("soon", rem <= 10);
  }
  setInterval(renderBarTimer, 1000);

  function renderBarState() {
    const b = state.lastBar;
    $("bar-state").textContent = b ? (b.is_closed ? "última vela cerrada" : "vela en formación") : "";
  }

  // ---------- estado ----------
  function showConn(msg) {
    const el = $("conn-banner");
    el.hidden = !msg; el.textContent = msg || "";
  }

  const fmt = (n) => (n == null ? "—" : Number(n).toLocaleString("es", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

  function onStatus(env) {
    state.lastMsgAt = Date.now();
    if (env.signals_version !== state.sigVersion) { state.sigVersion = env.signals_version; scheduleSignals(); }
    if (env.notif_seq != null && env.notif_seq !== state.notifSeq) pullNotifications(env.notif_seq);
    const es = env.engine?.[state.symbol];
    $("engine-status").textContent = es ? `Motor: ${es.active ? "activo" : "suspendido"} · ${es.reason}` : "Motor: iniciando…";
    $("engine-status").className = es?.active ? "up" : "down";
    state.demo = env.demo;
    $("demo-banner").hidden = !env.demo;
    const st = env.data;
    if (!env.gateway_reachable) showConn("Sin conexión con el gateway MT5 — datos no confiables, señales suspendidas.");
    else if (!st || !st.terminal.connected) showConn("MetaTrader 5 desconectado — señales suspendidas.");
    else showConn("");
    if (!st) return;
    state.offsetH = st.server_utc_offset_hours || 0;
    const snap = (st.symbols || []).find((s) => s.symbol === state.symbol);
    $("q-term").textContent = st.terminal.connected ? `conectado${st.terminal.ping_ms ? ` · ${st.terminal.ping_ms.toFixed(0)} ms` : ""}` : "desconectado";
    $("q-offset").textContent = st.server_utc_offset_hours == null ? "desconocido" : `UTC${st.server_utc_offset_hours >= 0 ? "+" : ""}${st.server_utc_offset_hours} (${st.offset_source})`;
    const pill = $("status-pill");
    if (!snap) { pill.className = "pill pill-neutral"; pill.textContent = "—"; return; }
    const cls = { OK: "pill-ok", DEGRADED: "pill-warn" }[snap.status] || "pill-bad";
    pill.className = `pill ${cls}`;
    pill.textContent = env.demo ? `DEMO · ${snap.status}` : snap.status;
    $("q-signals").textContent = env.demo ? "solo DEMO (ficticias)" : snap.signals_allowed ? "permitidas" : "suspendidas";
    $("q-signals").className = env.demo ? "warn" : snap.signals_allowed ? "up" : "down";
    const t = snap.tick;
    if (t) {
      $("bid").textContent = fmt(t.bid);
      $("ask").textContent = fmt(t.ask);
      $("spread").textContent = `${t.spread_points} pts`;
      $("q-age").textContent = `${t.age_seconds.toFixed(1)} s`;
      state.lastTick = t;
      // reloj del servidor estimado: hora del último tick + su antigüedad
      if (t.server_time_msc != null) state.srvDelta = t.server_time_msc + (t.age_seconds || 0) * 1000 - Date.now();
      document.title = `${fmt(t.bid)} · ${state.symbol} · Trading AI Pro`;
      if (env.gateway_reachable && st.terminal.connected) onTick(t);
    }
    const ul = $("q-issues");
    ul.replaceChildren(...(snap.issues || []).map((i) => {
      const li = document.createElement("li");
      li.className = i.severity; li.textContent = i.message; return li;
    }));
  }

  // ---------- WebSocket ----------
  function connectWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/api/ws?token=${encodeURIComponent(state.token)}`);
    state.ws = ws;
    ws.onopen = () => { state.wsBackoff = 1000; };
    ws.onmessage = (ev) => onStatus(JSON.parse(ev.data));
    ws.onclose = (ev) => {
      if (ev.code === 1008) { askToken(true); return; }
      showConn("Conexión en tiempo real perdida — reintentando…");
      setTimeout(connectWs, state.wsBackoff);
      state.wsBackoff = Math.min(state.wsBackoff * 2, 30000);
    };
  }

  setInterval(() => {
    if (state.lastMsgAt && Date.now() - state.lastMsgAt > STALE_MS)
      showConn(`Sin actualizaciones hace ${Math.round((Date.now() - state.lastMsgAt) / 1000)} s — datos posiblemente desactualizados.`);
  }, 1000);

  // ---------- UI ----------
  function buildTfs(tfs) {
    $("tfs").replaceChildren(...tfs.map((tf) => {
      const b = document.createElement("button");
      b.textContent = tf; b.dataset.tf = tf; b.type = "button";
      b.classList.toggle("active", tf === state.tf);
      b.onclick = () => {
        state.tf = tf; localStorage.setItem("tap_tf", tf);
        document.querySelectorAll("#tfs button").forEach((x) => x.classList.toggle("active", x.dataset.tf === tf));
        loadCandles();
      };
      return b;
    }));
  }

  $("theme").onclick = () => {
    const html = document.documentElement;
    const next = html.dataset.theme === "dark" ? "light" : "dark";
    html.dataset.theme = next; localStorage.setItem("tap_theme", next);
    buildChart(); loadCandles();
  };

  $("symbol").onchange = (e) => { state.symbol = e.target.value; localStorage.setItem("tap_symbol", state.symbol); loadCandles(); loadAnalysis(); loadSignals(); loadAI(); };

  $("login-form").addEventListener("submit", () => {
    state.token = $("token").value.trim();
    localStorage.setItem("tap_token", state.token);
    start();
  });

  async function start() {
    if (!state.token) return askToken(false);
    let cfg;
    try { cfg = await api("/api/config"); } catch { return; }
    state.demo = cfg.demo;
    $("demo-banner").hidden = !cfg.demo;
    if (!cfg.symbols.includes(state.symbol)) state.symbol = cfg.symbols[0];
    $("symbol").replaceChildren(...cfg.symbols.map((s) => new Option(s, s, false, s === state.symbol)));
    if (!cfg.timeframes.includes(state.tf)) state.tf = "M5";
    buildTfs(cfg.timeframes);
    buildSettings();
    buildChart();
    await loadCandles();
    loadAnalysis();
    loadSignals();
    loadRisk();
    clearInterval(state.riskTimer);
    state.riskTimer = setInterval(loadRisk, 30000);
    loadAI();
    loadAlerts(); loadNews();
    clearInterval(state.newsTimer);
    state.newsTimer = setInterval(loadNews, 60000);
    clearInterval(state.aiTimer);
    state.aiTimer = setInterval(loadAI, 60000);
    clearInterval(state.anaTimer);
    state.anaTimer = setInterval(loadAnalysis, 30000);
    if (state.ws) { state.ws.onclose = null; state.ws.close(); }
    connectWs();
  }

  // ---------- radar de oportunidades (Fase 4) ----------
  const PENDING = ["VIGILANDO", "ACERCANDOSE", "ESPERANDO_CIERRE", "ESPERANDO_RETEST", "CONFIRMACION_PARCIAL"];
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const px = (v) => (v == null ? "—" : Number(v).toLocaleString("es", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  state.scope = "active"; state.signals = []; state.sigLines = [];

  function scheduleSignals() { clearTimeout(state.sigTimer); state.sigTimer = setTimeout(loadSignals, 300); }

  async function loadSignals() {
    try {
      const res = await api(`/api/signals?symbol=${encodeURIComponent(state.symbol)}&scope=${state.scope}`);
      state.signals = res.data.signals;
      state.discarded = (res.data.discarded || []).filter((d) => d.symbol === state.symbol);
      const sel = $("f-strat"), cur = sel.value;
      const names = [...new Map(state.signals.map((x) => [x.strategy_code, x.strategy_name])).entries()].sort();
      sel.replaceChildren(new Option("Estrategia: todas", ""), ...names.map(([c, n]) => new Option(`${c} · ${n}`, c, false, c === cur)));
      renderRadar();
    } catch (e) { if (e.message !== "401") $("radar-list").replaceChildren(el("p", "empty", `Error: ${e.message}`)); }
  }

  function filtered() {
    const f = (id) => $(id).value;
    return state.signals.filter((x) =>
      (!f("f-style") || x.style === f("f-style")) && (!f("f-dir") || x.direction === f("f-dir")) &&
      (!f("f-tf") || x.timeframe === f("f-tf")) && (!f("f-strat") || x.strategy_code === f("f-strat")) &&
      (!f("f-state") || (f("f-state") === "pending") === PENDING.includes(x.state)) &&
      x.score >= Number(f("f-score") || 0) && x.rr2 >= Number(f("f-rr") || 0));
  }

  function lastBid() {
    const t = state.lastTick; return t ? t : null;
  }

  function sigCard(x) {
    const c = el("div", "sig");
    c.append(el("div", `dir ${x.direction}`, x.direction));
    const m = el("div", "sig-main");
    const title = el("div", "sig-title", `${x.strategy_code} · ${x.strategy_name}`);
    if (x.counter_trend) title.append(el("span", "tag warn", "contratendencia"));
    if (x.demo) title.append(el("span", "tag warn", "DEMO"));
    if (x.risk_calc?.incompatible) title.append(el("span", "tag bad", `lote mín. = ${x.risk_calc.min_lot_risk_pct}% del capital`));
    m.append(title);
    const stCls = PENDING.includes(x.state) ? "warn" : ["SL_ALCANZADO", "INVALIDADA", "EXPIRADA"].includes(x.state) ? "bad" : "ok";
    const meta = el("div", "sig-meta", `${x.timeframe} · ${x.style} · `);
    meta.append(el("span", `tag ${stCls}`, x.state_label));
    const t = lastBid();
    if (t && state.scope === "active") {
      const cur = x.entry_side === "ASK" ? t.ask : t.bid;
      meta.append(document.createTextNode(` · a ${(Math.abs(cur - x.entry) / x.context.atr).toFixed(2)} ATR de la entrada`));
    }
    m.append(meta);
    c.append(m);
    const sc = el("div", "score"); sc.append(el("b", null, x.score.toFixed(0)));
    const bar = el("div", "bar"); const fill = el("i"); fill.style.width = `${x.score}%`; bar.append(fill); sc.append(bar);
    c.append(sc);
    const lv = el("div", "sig-levels");
    lv.append(el("span", null, `Entrada ${px(x.entry_low)}–${px(x.entry_high)} (${x.entry_side})`),
      el("span", "down", `SL ${px(x.stop_loss)}`),
      ...[1, 2, 3].map((k) => el("span", "up", `TP${k} ${px(x[`tp${k}`])} (${x[`rr${k}`]}R)`)));
    if (state.scope === "history") lv.append(el("span", null, `Resultado: ${x.outcome} · MFE ${x.mfe}R · MAE ${x.mae}R`));
    c.append(lv);
    c.onclick = () => openSignal(x.id);
    return c;
  }

  function renderRadar() {
    const list = filtered().sort((a, b) => b.score - a.score);
    const box = $("radar-list");
    const disc = discardedBlock();
    if (!list.length && state.scope === "active" && disc.length) {
      box.replaceChildren(el("p", "empty", "Sin oportunidades activas que cumplan los filtros."), ...disc); return;
    }
    if (!list.length) { box.replaceChildren(el("p", "empty", state.scope === "active" ? "Sin oportunidades activas que cumplan los filtros." : "Sin historial.")); return; }
    if (state.scope === "history") { box.replaceChildren(...list.map(sigCard)); return; }
    const conf = list.filter((x) => !PENDING.includes(x.state)), pend = list.filter((x) => PENDING.includes(x.state));
    box.replaceChildren(
      el("div", "group-title", `Confirmadas / en curso (${conf.length})`), ...(conf.length ? conf.map(sigCard) : [el("p", "empty", "Ninguna.")]),
      el("div", "group-title", `Pendientes de confirmación (${pend.length})`), ...(pend.length ? pend.map(sigCard) : [el("p", "empty", "Ninguna.")]),
      ...disc);
  }

  // Oportunidades detectadas pero descartadas por filtros duros (spread, RR, lote incompatible con el riesgo)
  function discardedBlock() {
    const seen = new Map();
    for (const d of state.discarded || []) seen.set(`${d.code}|${d.tf}|${d.direction}`, d);
    const items = [...seen.values()].sort((a, b) => b.time - a.time).slice(0, 8);
    if (!items.length) return [];
    const det = el("details");
    det.append(el("summary", "group-title", `Descartadas por filtros (${items.length}) — ver motivo`));
    for (const d of items) {
      const row = el("div", "sig-meta", `${new Date(d.time).toLocaleTimeString()} · ${d.direction} ${d.code} ${d.tf}: ${d.reasons.join("; ")}`);
      det.append(row);
    }
    if (items.some((d) => d.reasons.some((x) => /lot|lote/i.test(x))))
      det.append(el("p", "muted small", "Lote incompatible: con el capital y % de riesgo configurados, el lote mínimo del instrumento arriesga más de lo permitido. Ajuste en Riesgo → Ajustes (capital manual o % de riesgo) o use una cuenta con más saldo / demo."));
    return [det];
  }

  async function openSignal(id) {
    let d;
    try { d = (await api(`/api/signals/${id}`)).data; } catch { return; }
    const x = d.signal, b = $("sd-body");
    $("sd-title").textContent = `${x.direction} · ${x.strategy_code} ${x.strategy_name} · ${x.symbol} ${x.timeframe}`;
    const sec = (t) => el("h4", null, t);
    const ul = (items) => { const u = el("ul"); items.forEach((i) => u.append(typeof i === "string" ? el("li", null, i) : i)); return u; };
    const lvl = el("table");
    [["Estado", x.state_label], ["Puntuación", `${x.score} / 100${x.counter_trend ? " (×0.8 contratendencia)" : ""}`],
     ["Entrada", `${px(x.entry_low)} – ${px(x.entry_high)} (${x.entry_side})`], ["Stop Loss", `${px(x.stop_loss)} (${x.exit_side})`],
     ["TP1", `${px(x.tp1)} · RR ${x.rr1}`], ["TP2", `${px(x.tp2)} · RR ${x.rr2}`], ["TP3", `${px(x.tp3)} · RR ${x.rr3}`],
     ["Invalidación", x.invalidation.desc], ["Vigencia", `${x.expiry_bars} velas ${x.timeframe} (hasta ${new Date(x.expires_at).toLocaleString()})`],
     ["Detectada", new Date(x.detected_at).toLocaleString()], ["Contexto", `${x.context.ctx_trend} · TF ${x.context.tf_trend}`],
     ...(x.fixed_tp ? [["TP fijo", `${px(x.fixed_tp.price)} · ${x.fixed_tp.pips} pips (SL ${x.fixed_tp.sl_pips} pips · RR ${x.fixed_tp.rr})`]] : []),
     ["Lote sugerido", x.risk_calc?.incompatible
        ? `INCOMPATIBLE: lote mínimo ${x.risk_calc.min_lot} pierde ${money(x.risk_calc.min_lot_loss)} en SL (${x.risk_calc.min_lot_risk_pct}% del capital; su límite ${x.risk_calc.risk_pct}%)`
        : x.risk_calc ? `${x.risk_calc.lot} (pérdida en SL ${money(x.risk_calc.loss_at_sl)} = ${x.risk_calc.risk_pct_real}%)` : "no verificado"],
    ].forEach(([k, v]) => { const tr = el("tr"); tr.append(el("th", null, k), el("td", null, v)); lvl.append(tr); });
    const brk = el("table");
    const hr = el("tr"); ["Componente", "Peso", "Aporte", "Detalle"].forEach((h) => hr.append(el("th", null, h))); brk.append(hr);
    x.score_breakdown.forEach((c) => {
      const tr = el("tr"); tr.append(el("td", c.met ? "up" : "muted", `${c.met ? "✔" : "✘"} ${c.label}`), el("td", "num", c.weight),
        el("td", "num", c.points), el("td", "muted", c.detail)); brk.append(tr);
    });
    const ev = el("table");
    d.events.forEach((e) => { const tr = el("tr"); tr.append(el("td", null, new Date(e.event_time).toLocaleString()), el("td", null, e.label),
      el("td", "num", e.price != null ? `${px(e.price)} ${e.price_side || ""}` : ""), el("td", "muted", e.detail.reason || "")); ev.append(tr); });
    const show = el("button", null, "Ver en el gráfico"); show.type = "button";
    show.onclick = () => { $("sig-dialog").close(); showOnChart(x); };
    const calcB = el("button", null, "Calcular riesgo"); calcB.type = "button";
    calcB.onclick = () => { $("sig-dialog").close(); fillCalc(x); };
    const tradeB = el("button", null, "Registrar operación real…"); tradeB.type = "button";
    tradeB.onclick = () => { $("sig-dialog").close(); fillTrade(x); };
    b.replaceChildren(sec("Niveles"), lvl, sec("Motivos técnicos"), ul(x.reasons),
      sec("Condiciones de confirmación"), ul(x.confirm_conditions.map((c) => el("li", c.ok ? "up" : "down", `${c.ok ? "✔" : "✘"} ${c.cond}`))),
      sec("Puntuación (transparente)"), brk, el("p", "muted small", x.score_note),
      sec("Advertencias"), ul(x.warnings),
      ...lessonFor(x), sec("Eventos"), ev, el("p"), show, document.createTextNode(" "), calcB,
      document.createTextNode(" "), tradeB);
    $("sig-dialog").showModal();
  }

  // Explicación educativa de la señal: lectura del TF de la señal + por qué entra/sale donde entra/sale
  function lessonFor(x) {
    const L = state.analysis?.lessons?.[x.timeframe];
    const buy = x.direction === "BUY";
    const items = [
      `Entrada: zona ${px(x.entry_low)}–${px(x.entry_high)}. Se entra al ${buy ? "ASK (compra)" : "BID (venta)"}.`,
      `Stop Loss ${px(x.stop_loss)}: es el punto donde la idea queda invalidada (${x.invalidation.desc}). Nunca se mueve en contra.`,
      `TP1 ${px(x.tp1)} (RR ${x.rr1}): por cada 1 que arriesgás, ganás ${x.rr1}. Con RR ≥ 1,5 no necesitás acertar siempre para ganar.`,
      `Contexto ${x.context.ctx_trend}${x.counter_trend ? ": la señal va EN CONTRA del contexto (más riesgo)" : ": la señal va a favor del contexto"}.`,
      ...(L?.steps || []).map((s) => `${s.title}: ${s.text}`),
    ];
    const det = el("details"); det.append(el("summary", "sub", "Aprender: cómo leer esta señal"));
    const u = el("ul"); items.forEach((t) => u.append(el("li", null, t))); det.append(u);
    return [det];
  }

  async function showOnChart(x) {
    if (state.tf !== x.timeframe) { state.tf = x.timeframe; buildTfs(Object.keys(TF_SECS)); await loadCandles(); }
    state.sigLines.forEach((l) => candles.removePriceLine(l)); state.sigLines = [];
    const add = (price, color, title, style = 0) => state.sigLines.push(candles.createPriceLine({ price, color, title, lineWidth: 2, lineStyle: style, axisLabelVisible: true }));
    add(x.entry_high, css("--accent"), `Entrada ${x.entry_side}`, 2); add(x.entry_low, css("--accent"), "", 2);
    add(x.stop_loss, css("--down"), `SL ${x.exit_side}`);
    [1, 2, 3].forEach((k) => add(x[`tp${k}`], css("--up"), `TP${k}`, 1));
    if (x.fixed_tp) add(x.fixed_tp.price, css("--accent"), `TP fijo ${x.fixed_tp.pips}p`, 1);
    $("chart").scrollIntoView({ behavior: "smooth" });
  }

  document.querySelectorAll("#radar .tab").forEach((t) => (t.onclick = () => {
    document.querySelectorAll("#radar .tab").forEach((x) => x.classList.toggle("active", x === t));
    state.scope = t.dataset.scope; loadSignals();
  }));
  ["f-style", "f-dir", "f-tf", "f-strat", "f-state", "f-score", "f-rr"].forEach((id) => $(id).addEventListener("input", renderRadar));
  $("sd-close").onclick = () => $("sig-dialog").close();

  // ---------- riesgo (Fase 5) ----------
  const money = (v) => (v == null ? "—" : Number(v).toLocaleString("es", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const SETTINGS_DEFS = [
    ["use_account_equity", "Usar equity de la cuenta", "bool"], ["capital", "Capital manual"], ["risk_pct", "Riesgo por operación %"],
    ["commission_per_lot", "Comisión por lote (ida+vuelta)"], ["leverage", "Apalancamiento (0 = cuenta)"],
    ["max_daily_loss_pct", "Pérdida diaria máx. %"], ["max_open_risk_pct", "Riesgo acumulado máx. %"],
    ["max_trades_per_day", "Operaciones/día máx."], ["max_consecutive_losses", "Pérdidas consecutivas máx."],
    ["cooldown_minutes", "Descanso (min)"], ["max_spread_points", "Spread máx. pts (0 = sin límite)"],
    ["extreme_vol_ratio", "Volatilidad extrema (× ATR medio)"],
    ["show_incompatible", "Mostrar señales aunque el lote mínimo supere mi riesgo", "bool"],
    ["lock_rest_of_day", "Tras las pérdidas seguidas: bloquear hasta mañana", "bool"],
    ["session_enabled", "Avisar fuera de mi horario de operación", "bool"],
    ["session_start", "Horario desde (hora local)", "time"], ["session_end", "Horario hasta (hora local)", "time"],
    ["utc_offset_hours", "Zona horaria (UTC, Argentina = -3)", "signed"],
    ["fixed_tp_pips", "TP fijo en pips (0 = desactivado)"], ["max_sl_pips", "SL máximo en pips (0 = sin límite)"],
    ["pip_size", "Tamaño del pip (0 = automático)"],
  ];

  async function loadRisk() {
    let d;
    try { d = (await api("/api/risk/status")).data; } catch { return; }
    const g = d.guard, t = g.today, st = d.settings;
    const kv = $("risk-status");
    kv.replaceChildren();
    [["Capital", `${money(d.capital)} ${d.account?.currency || ""} (${st.use_account_equity ? "equity" : "manual"})${d.account?.demo ? " DEMO" : ""}`],
     ["Riesgo/operación", `${st.risk_pct}%`], ["P&L hoy (real)", money(t.pnl)], ["Operaciones hoy", `${t.trades} / ${st.max_trades_per_day}`],
     ["Pérdidas seguidas", `${t.consecutive_losses} / ${st.max_consecutive_losses}`], ["Riesgo abierto", money(t.open_risk)],
    ].forEach(([k, v]) => kv.append(el("dt", null, k), el("dd", null, v)));
    $("risk-guard").replaceChildren(...g.blocks.map((b) => el("li", "error", `⛔ ${b}`)), ...g.warnings.map((w) => el("li", "warning", w)),
      ...(g.allowed && !g.warnings.length ? [el("li", "up", "Sin límites alcanzados")] : []));
    buildRiskSettings(st);
    loadTrades();
  }

  function buildRiskSettings(st) {
    const f = $("risk-settings");
    if (f.dataset.built) return;
    f.dataset.built = "1";
    const items = SETTINGS_DEFS.map(([k, lbl, type]) => {
      const l = el("label", type === "bool" ? "chk-l" : null);
      const i = el("input"); i.name = k;
      if (type === "bool") { i.type = "checkbox"; i.checked = !!st[k]; l.append(i, document.createTextNode(lbl)); }
      else if (type === "time") { i.type = "time"; i.value = st[k]; l.append(document.createTextNode(lbl), i); }
      else { i.type = "number"; i.step = "any"; if (type !== "signed") i.min = "0"; i.value = st[k]; l.append(document.createTextNode(lbl), i); }
      return l;
    });
    const btn = el("button", null, "Guardar"); btn.type = "submit";
    const msg = el("p", "small muted"); msg.id = "rs-msg";
    f.replaceChildren(...items, btn, msg);
    f.onsubmit = async (e) => {
      e.preventDefault();
      const body = {};
      SETTINGS_DEFS.forEach(([k, , type]) => { const i = f.elements[k]; body[k] = type === "bool" ? i.checked : type === "time" ? i.value : Number(i.value); });
      try { await apiSend("PUT", "/api/risk/settings", body); msg.textContent = "Guardado."; msg.className = "small up"; loadRisk(); }
      catch (err) { msg.textContent = err.message; msg.className = "small down"; }
    };
  }

  $("calc-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, num = (n) => (f.elements[n].value === "" ? null : Number(f.elements[n].value));
    const body = { symbol: state.symbol, direction: f.elements.direction.value, entry: num("entry"), stop_loss: num("stop_loss"),
                   tp1: num("tp1"), tp2: num("tp2"), tp3: num("tp3") };
    const out = $("calc-out");
    try { renderCalc((await apiSend("POST", "/api/risk/calc", body)).data); }
    catch (err) { out.replaceChildren(el("p", "down", err.message)); }
  };

  function renderCalc(r) {
    const out = $("calc-out"), box = el("div", "calc-res");
    if (r.demo) box.append(el("p", "warn small", "DEMO: cuenta y especificación ficticias."));
    if (!r.ok) { box.append(el("p", "down", r.reason || "No calculable")); out.replaceChildren(box); return; }
    box.append(el("div", "big", `${r.lot} lotes`),
      el("div", null, `Pérdida en SL: ${money(r.loss_at_sl)} (${r.risk_pct_real}% de ${money(r.capital)})`),
      el("div", "muted small", `Riesgo objetivo ${money(r.risk_amount)} · por lote ${money(r.loss_per_lot)}${r.capped_by_max ? " · limitado por lote máximo" : ""}`));
    if (r.tps?.length) {
      const tb = el("table");
      r.tps.forEach((t) => { const tr = el("tr"); tr.append(el("td", null, `TP${t.tp} · ${t.rr}R`), el("td", "up", `+${money(t.profit_full_lot)}`),
        el("td", "muted", `parcial ${t.volume_part} → ${money(t.profit_part)}`)); tb.append(tr); });
      box.append(tb, el("div", "muted small", `Reparto TP1/TP2/TP3: ${r.split.join(" / ")} lotes`));
    }
    box.append(el("div", r.margin_ok ? null : "down", `Margen: ${r.margin != null ? money(r.margin) : "—"} ${r.margin_source ? `(${r.margin_source})` : ""}`));
    (r.warnings || []).forEach((w) => box.append(el("div", "down small", w)));
    r.guard.blocks.forEach((b) => box.append(el("div", "down small", `⛔ ${b}`)));
    r.guard.warnings.forEach((w) => box.append(el("div", "warn small", w)));
    box.append(el("p", "muted small", r.note));
    out.replaceChildren(box);
  }

  function fillCalc(x) {
    const f = $("calc-form");
    f.elements.direction.value = x.direction;
    ["entry", "stop_loss", "tp1", "tp2", "tp3"].forEach((k) => (f.elements[k].value = x[k] != null ? +x[k].toFixed(5) : ""));
    $("risk-card").scrollIntoView({ behavior: "smooth" });
    f.requestSubmit();
  }

  function fillTrade(x) {
    const f = $("trade-form");
    f.elements.direction.value = x.direction; f.elements.entry_price.value = +x.entry.toFixed(5);
    f.elements.stop_loss.value = +x.stop_loss.toFixed(5); f.elements.take_profit.value = +x.tp1.toFixed(5);
    f.elements.volume.value = x.risk_calc?.incompatible ? x.risk_calc.min_lot : (x.risk_calc?.lot || ""); f.elements.signal_id.value = x.id;
    f.closest("details").open = true;
    $("risk-card").scrollIntoView({ behavior: "smooth" });
  }

  $("trade-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, n = (k) => (f.elements[k].value === "" ? null : Number(f.elements[k].value));
    const body = { symbol: state.symbol, direction: f.elements.direction.value, volume: n("volume"), entry_price: n("entry_price"),
                   stop_loss: n("stop_loss"), take_profit: n("take_profit"), signal_id: f.elements.signal_id.value || null };
    try { await apiSend("POST", "/api/trades", body); f.reset(); loadRisk(); }
    catch (err) { alert(`No se registró: ${err.message}`); }
  };

  async function loadTrades() {
    let ts;
    try { ts = (await api("/api/trades")).data.trades; } catch { return; }
    const rows = ts.slice(0, 20).map((t) => {
      const r = el("div", "trade");
      const txt = `${t.direction} ${t.volume} @ ${money(t.entry_price)} SL ${money(t.stop_loss)}` +
        (t.closed_at ? ` → ${money(t.exit_price)} = ${money(t.pnl)}` : " · abierta");
      r.append(el("span", t.closed_at ? (t.pnl >= 0 ? "up" : "down") : null, txt));
      if (!t.closed_at) {
        const b = el("button", null, "Cerrar"); b.type = "button";
        b.onclick = async () => {
          const v = prompt("Precio de salida real:");
          if (!v) return;
          try { await apiSend("POST", `/api/trades/${t.id}/close`, { exit_price: Number(v) }); loadRisk(); }
          catch (err) { alert(err.message); }
        };
        r.append(b);
        if (t.hint) r.append(el("div", `small hint ${t.hint.level === "good" ? "up" : t.hint.level === "warn" ? "down" : "muted"}`,
          `💡 ${t.hint.text} (sugerencia: el SL se mueve a mano en MT5)`));
      }
      return r;
    });
    $("trades-list").replaceChildren(...(rows.length ? rows : [el("p", "empty", "Sin operaciones registradas.")]));
  }

  // ---------- panel de configuración de indicadores ----------
  const SHOW_LABELS = { ema9: "EMA 9", ema20: "EMA 20", ema50: "EMA 50", ema100: "EMA 100", ema200: "EMA 200",
    bb: "Bollinger", vwap: "VWAP (aprox.)", fib: "Fibonacci", volume: "Volumen (ticks)", rsi: "RSI", macd: "MACD", adx: "ADX/DI" };
  const PARAM_DEFS = [
    ["rsi_n", "RSI periodo"], ["atr_n", "ATR periodo"], ["atr_method", "ATR método", ["sma", "wilder"]],
    ["adx_n", "ADX periodo"], ["macd_fast", "MACD rápida"], ["macd_slow", "MACD lenta"], ["macd_signal", "MACD señal"],
    ["macd_signal_method", "MACD señal tipo", ["sma", "ema"]], ["bb_n", "BB periodo"], ["bb_k", "BB desviaciones"],
    ["pivot_k", "Pivots (k barras)"],
  ];
  function buildSettings() {
    const box = $("ind-settings");
    const checks = Object.entries(SHOW_LABELS).map(([k, lbl]) => {
      const l = document.createElement("label"); l.className = "chk";
      const i = document.createElement("input"); i.type = "checkbox"; i.checked = !!state.cfg.show[k];
      if (k.startsWith("ema")) l.style.setProperty("--sw", EMA_COLORS[k.slice(3)]);
      i.onchange = () => { state.cfg.show[k] = i.checked; saveCfg(); buildChart(); loadCandles(); };
      l.append(i, document.createTextNode(" " + lbl)); return l;
    });
    const params = PARAM_DEFS.map(([k, lbl, opts]) => {
      const l = document.createElement("label"); l.className = "param";
      let i;
      if (opts) { i = document.createElement("select"); opts.forEach((o) => i.append(new Option(o, o, false, state.cfg.p[k] === o))); }
      else { i = document.createElement("input"); i.type = "number"; i.step = k === "bb_k" ? "0.1" : "1"; i.min = "1"; i.value = state.cfg.p[k]; }
      i.onchange = () => {
        state.cfg.p[k] = opts ? i.value : Number(i.value);
        saveCfg(); buildChart(); loadCandles(); loadAnalysis();
      };
      l.append(document.createTextNode(lbl), i); return l;
    });
    const reset = document.createElement("button"); reset.type = "button"; reset.textContent = "Restablecer";
    reset.onclick = () => { state.cfg = structuredClone(DEFAULT_CFG); saveCfg(); buildSettings(); buildChart(); loadCandles(); loadAnalysis(); };
    const g1 = document.createElement("div"); g1.className = "chk-grid"; g1.append(...checks);
    const g2 = document.createElement("div"); g2.className = "param-grid"; g2.append(...params);
    box.replaceChildren(g1, g2, reset);
  }
  // ---------- Alertas (Fase 8) ----------
  let audioCtx = null;
  document.addEventListener("pointerdown", () => { if (!audioCtx && window.AudioContext) audioCtx = new AudioContext(); }, { once: true });
  function beep(kind) {
    if (!audioCtx) return;
    const freqs = { sl: [440, 330], invalidada: [440, 330], tp: [660, 880], confirmada: [660, 880], datos: [300, 300] }[kind] || [740];
    let t = audioCtx.currentTime;
    for (const f of freqs) {
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.frequency.value = f; g.gain.setValueAtTime(0.15, t); g.gain.exponentialRampToValueAtTime(0.001, t + 0.18);
      o.connect(g).connect(audioCtx.destination); o.start(t); o.stop(t + 0.2); t += 0.22;
    }
  }
  function toast(it) {
    const d = el("div", "toast " + it.kind); d.append(el("b", "", it.title), document.createTextNode(it.body));
    d.onclick = () => { d.remove(); if (it.data?.signal_id) openSignal(it.data.signal_id); };
    $("toasts").prepend(d); setTimeout(() => d.remove(), 12000);
    while ($("toasts").children.length > 4) $("toasts").lastChild.remove();
  }
  async function pullNotifications(seq) {
    const first = state.notifSeq == null || seq < state.notifSeq;  // primer mensaje o servidor reiniciado
    const after = first ? seq : state.notifSeq;
    state.notifSeq = seq;
    if (first) return;
    let items; try { items = (await api(`/api/notifications?after=${after}`)).data; } catch { return; }
    items.forEach((it) => { toast(it); if (it.sound) beep(it.kind); });
  }
  async function loadAlerts() {
    let d; try { d = (await api("/api/notify/config")).data; } catch { return; }
    state.notifyCfg = d;
    const c = d.config, box = $("alerts-cfg");
    const ev = el("div", "chk-grid");
    for (const [k, lbl] of Object.entries(d.events)) {
      if (k === "prueba") continue;
      const l = el("label", "chk"), i = document.createElement("input"); i.type = "checkbox"; i.checked = !!c.events[k];
      i.onchange = () => saveAlerts({ events: { [k]: i.checked } }); l.append(i, document.createTextNode(" " + lbl)); ev.append(l);
    }
    const ch = el("div", "chk-grid");
    const CH = { dashboard: "Dashboard", sound: "Sonido", telegram: `Telegram${d.telegram_configured ? "" : " (sin configurar)"}`, push: `Push (${d.push_subscriptions} disp.)` };
    for (const [k, lbl] of Object.entries(CH)) {
      const l = el("label", "chk"), i = document.createElement("input"); i.type = "checkbox"; i.checked = !!c.channels[k];
      i.onchange = () => saveAlerts({ channels: { [k]: i.checked } }); l.append(i, document.createTextNode(" " + lbl)); ch.append(l);
    }
    const ms = el("label", "param", "Puntuación mínima (nueva/acercándose/confirmada)");
    const mi = document.createElement("input"); mi.type = "number"; mi.min = 0; mi.max = 100; mi.value = c.min_score;
    mi.onchange = () => saveAlerts({ min_score: +mi.value }); ms.append(mi);
    box.replaceChildren(el("h4", "sub", "Eventos"), ev, el("h4", "sub", "Canales"), ch, ms);
    const errs = (d.errors || []).slice(-2).map((e) => `${e.channel}: ${e.error}`).join(" · ");
    $("alerts-info").textContent = (d.telegram_configured ? "" : "Telegram: defina TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID en .env. ") +
      (window.isSecureContext ? "" : "Push requiere HTTPS (o localhost). En iPhone: abrir por HTTPS, 'Agregar a inicio' y activar desde la app. ") +
      (errs ? "Últimos errores: " + errs : "");
    $("push-btn").disabled = !d.push_available || !("serviceWorker" in navigator) || !window.isSecureContext || !("PushManager" in window);
  }
  async function saveAlerts(body) { try { await apiSend("PUT", "/api/notify/config", body); } catch (e) { alert(e.message); } loadAlerts(); }
  $("test-alert").onclick = async () => { try { await apiSend("POST", "/api/notify/test", {}); } catch (e) { alert(e.message); } };
  const urlB64 = (s) => Uint8Array.from(atob((s + "=".repeat((4 - (s.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  $("push-btn").onclick = async () => {
    try {
      if ((await Notification.requestPermission()) !== "granted") throw new Error("Permiso de notificaciones denegado");
      const reg = await navigator.serviceWorker.register("sw.js");
      await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64(state.notifyCfg.push_public_key) });
      await apiSend("POST", "/api/push/subscribe", sub.toJSON());
      loadAlerts();
    } catch (e) { $("alerts-info").textContent = "Push: " + e.message; }
  };

  // ---------- Noticias (preparación) ----------
  async function loadNews() {
    let d; try { d = (await api(`/api/news?symbol=${encodeURIComponent(state.symbol)}&hours=168`)).data; } catch { return; }
    $("news-win").textContent = d.window_min.join("/");
    const now = Date.now() / 1000, [bef, aft] = d.window_min;
    const rows = d.items.map((x) => {
      const act = x.impact === "alto" && !x.error && now >= x.time_utc - bef * 60 && now <= x.time_utc + aft * 60;
      const r = el("div", "news-item" + (act ? " active" : ""));
      const txt = el("span", "", `${new Date(x.time_utc * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })} · ${x.title}`);
      txt.append(el("span", "tag" + (x.impact === "alto" ? " bad" : x.impact === "medio" ? " warn" : ""), x.impact), el("span", "tag", x.kind_label));
      txt.title = `Fuente: ${x.source}`; r.append(txt);
      if (!x.error && x.source !== undefined && !x.id.startsWith("err-")) {
        const b = el("button", "btn-ghost", "×"); b.title = "Eliminar";
        b.onclick = async () => { try { await apiSend("DELETE", `/api/news/${x.id}`); } catch (e) { alert(e.message); } loadNews(); };
        r.append(b);
      }
      return r;
    });
    $("news-list").replaceChildren(...(rows.length ? rows : [el("p", "empty", "Sin eventos cargados para los próximos 7 días.")]));
    $("news-badge").hidden = !d.active.length; $("news-badge").className = "tag warn"; $("news-badge").textContent = d.active.length ? "AVISO" : "";
  }
  $("news-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const fd = Object.fromEntries(new FormData(ev.target));
    const body = { time_utc: Math.floor(new Date(fd.when).getTime() / 1000), title: fd.title, impact: fd.impact, kind: fd.kind,
      assets: fd.assets.split(",").map((x) => x.trim()).filter(Boolean), source: fd.source || "manual" };
    try { await apiSend("POST", "/api/news", body); ev.target.reset(); ev.target.elements.assets.value = "*"; } catch (e) { alert(e.message); }
    loadNews();
  };

  // ---------- Backtesting (Fase 7) ----------
  const pct = (v) => (v == null ? "—" : (v * 100).toFixed(1) + "%");
  const nr = (v, d = 2) => (v == null ? "—" : Number(v).toFixed(d));
  const COLS = [["Ops", "trades", (v) => v], ["Acierto", "win_rate", pct], ["PF", "profit_factor", nr],
    ["Esp. R", "expectancy_r", (v) => nr(v, 3)], ["Neto R", "net_r", nr], ["Neto $", "net_usd", nr],
    ["DD máx R", "max_dd_r", nr], ["Pérd. seg.", "max_consec_losses", (v) => v ?? "—"]];
  function mTable(rows, first) {
    const t = el("table", "bt-table"), hr = el("tr");
    hr.append(el("th", "", first), ...COLS.map(([h]) => el("th", "num", h))); t.append(hr);
    for (const [name, m] of rows) {
      const tr = el("tr"); tr.append(el("td", "", name), ...COLS.map(([, k, f]) => el("td", "num", m && m.trades ? f(m[k]) : (k === "trades" ? 0 : "—"))));
      t.append(tr);
    }
    return t;
  }
  function kpis(m) {
    const box = el("div", "bt-kpis");
    COLS.forEach(([h, k, f]) => { const d = el("div", "", h); d.prepend(el("b", "", m && m.trades ? f(m[k]) : "—")); box.append(d); });
    return box;
  }
  const SEG = { desarrollo: "Desarrollo (60%)", validacion: "Validación (20%)", fuera_de_muestra: "Fuera de muestra (20%)" };
  function renderReport(box, d, live) {
    const out = [];
    if (d.demo) out.push(el("p", "tag warn", "DEMO: datos ficticios, resultados sin valor."));
    if (!live) {
      const p = d.period, f = d.funnel;
      out.push(el("p", "muted small", `${d.symbol} ${d.params.style} ${d.params.tf} · ${new Date(p.from * 1000).toLocaleDateString()} → ${new Date(p.to * 1000).toLocaleDateString()} · ${p.bars} velas · ${d.elapsed_s}s`));
      out.push(el("p", "muted small", `Detectadas ${f.detectadas} · descartadas por filtros ${f.descartadas_filtro} · con entrada ${f.con_entrada} · ` +
        Object.entries(f.estados_finales).map(([k, v]) => `${k} ${v}`).join(" · ")));
    }
    out.push(kpis(d.report.total));
    if (!live) { out.push(el("h4", "", "Por segmento cronológico")); out.push(mTable(Object.entries(d.segments).map(([k, v]) => [SEG[k] || k, v]), "Segmento")); }
    const groups = [["by_strategy", "Por estrategia", (k) => `${k} ${STRAT_NAMES[k] || ""}`], ["by_direction", "Por dirección"],
      ["by_condition", "Por condición de mercado (contexto)"], ["by_hour", "Por hora (UTC)"], ["by_tf", "Por temporalidad"]];
    for (const [k, title, lab] of groups) {
      const g = d.report[k] || {}; if (!Object.keys(g).length) continue;
      const det = el("details"); det.append(el("summary", "sub", title), mTable(Object.entries(g).map(([n, m]) => [lab ? lab(n) : n, m]), "")); out.push(det);
    }
    (d.notes || []).forEach((n) => out.push(el("p", "muted small", n)));
    box.replaceChildren(...out);
  }
  const STRAT_NAMES = {};
  async function loadRuns() {
    let runs; try { runs = (await api("/api/backtest")).data; } catch { return; }
    if (!runs.length) return $("bt-runs").replaceChildren(el("p", "empty", "Sin corridas."));
    const t = el("table", "bt-table"), hr = el("tr");
    hr.append(...["Fecha", "Config.", "Ops", "PF", "Esp. R", "Esp. R fuera de muestra"].map((h) => el("th", "", h))); t.append(hr);
    for (const r of runs) {
      const tr = el("tr", "bt-run");
      tr.append(el("td", "", new Date(r.created_at).toLocaleString()), el("td", "", `${r.symbol} ${r.params.style} ${r.params.tf}${r.demo ? " DEMO" : ""}`),
        el("td", "num", r.total.trades || 0), el("td", "num", nr(r.total.profit_factor)), el("td", "num", nr(r.total.expectancy_r, 3)),
        el("td", "num", nr(r.segments.fuera_de_muestra.expectancy_r, 3)));
      tr.onclick = async () => renderReport($("bt-out"), (await api(`/api/backtest/${r.id}`)).data);
      t.append(tr);
    }
    $("bt-runs").replaceChildren(t);
  }
  async function loadLive() {
    try { renderReport($("bt-live"), (await api(`/api/stats?symbol=${encodeURIComponent(state.symbol)}`)).data, true); }
    catch (e) { $("bt-live").textContent = "Error: " + e.message; }
  }
  $("bt-open").onclick = () => { state.signals.forEach((x) => (STRAT_NAMES[x.strategy_code] = x.strategy_name)); $("bt-dialog").showModal(); loadRuns(); };
  $("bt-close").onclick = () => $("bt-dialog").close();
  document.querySelectorAll("[data-bt]").forEach((b) => (b.onclick = () => {
    document.querySelectorAll("[data-bt]").forEach((x) => x.classList.toggle("active", x === b));
    $("bt-run").hidden = b.dataset.bt !== "run"; $("bt-live").hidden = b.dataset.bt !== "live";
    if (b.dataset.bt === "live") loadLive();
  }));
  $("bt-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = ev.target, fd = Object.fromEntries(new FormData(f));
    const [style, tf] = fd.stf.split("|");
    const body = { symbol: state.symbol, style, tf, bars: +fd.bars, spread_min_points: +fd.spread_min_points, slippage_points: +fd.slippage_points,
      commission_per_lot: +fd.commission_per_lot, risk_usd: +fd.risk_usd, min_score: +fd.min_score,
      strategies: fd.strategies.trim() ? fd.strategies.split(",").map((x) => x.trim().toUpperCase()).filter(Boolean) : null };
    const btn = f.querySelector("button"); btn.disabled = true; btn.textContent = "Ejecutando… (puede tardar)";
    try { renderReport($("bt-out"), (await apiSend("POST", "/api/backtest", body)).data); loadRuns(); }
    catch (e) { $("bt-out").replaceChildren(el("p", "err", e.message)); }
    finally { btn.disabled = false; btn.textContent = "Ejecutar backtest"; }
  };

  // ---------- Análisis IA (Fase 6) ----------
  const AI_STATUS = {
    ok: ["IA verificada", "ok"], desactivada: ["IA desactivada — resumen automático", ""],
    error: ["IA no disponible — resumen automático", "bad"], rechazada: ["Respuesta IA descartada (cifras no verificables) — resumen automático", "warn"],
    limite: ["Tope diario de IA — resumen automático", "warn"],
  };
  async function loadAI(force) {
    let d;
    try { d = (await api(`/api/ai?symbol=${encodeURIComponent(state.symbol)}${force ? "&force=true" : ""}`)).data; }
    catch (e) { $("ai-status").textContent = "Error: " + e.message; return; }
    const useAI = d.status === "ok" && d.sections;
    const [txt, cls] = AI_STATUS[d.status] || [d.status, ""];
    const st = $("ai-status"); st.replaceChildren(el("span", "tag " + cls, txt));
    if (d.demo) st.append(el("span", "tag warn", "DEMO"));
    if (useAI) st.append(document.createTextNode(` ${d.model || ""} · ${new Date(d.created_at).toLocaleTimeString()}${d.cached ? " · caché" : ""}`));
    if (d.stale || (!useAI && d.detail)) st.append(el("div", "", d.detail || ""));
    const sec = useAI ? d.sections : d.fallback;
    $("ai-body").replaceChildren(...Object.entries(d.labels).map(([k, lbl]) => {
      const p = el("p", "ai-sec"); p.append(el("b", "", lbl), document.createTextNode(sec[k] || "—")); return p;
    }));
  }
  $("ai-refresh").onclick = () => loadAI(true);

  const saveCfg = () => localStorage.setItem("tap_ind", JSON.stringify(state.cfg));

  document.documentElement.dataset.theme = localStorage.getItem("tap_theme") || "dark";
  start();
})();
