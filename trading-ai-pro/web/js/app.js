/* Trading AI Pro — dashboard (Fase 2). Sin dependencias salvo Lightweight Charts. */
(() => {
  "use strict";
  const LWC = window.LightweightCharts;
  const $ = (id) => document.getElementById(id);
  const TF_SECS = { M1: 60, M5: 300, M15: 900, M30: 1800, H1: 3600, H4: 14400, D1: 86400 };
  const TZ_SHIFT = -new Date().getTimezoneOffset() * 60; // LWC muestra UTC: desplazar a hora local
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
      timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 6 },
      crosshair: { mode: LWC.CrosshairMode.Normal },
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

  $("symbol").onchange = (e) => { state.symbol = e.target.value; localStorage.setItem("tap_symbol", state.symbol); loadCandles(); loadAnalysis(); loadSignals(); };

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
    if (!list.length) { box.replaceChildren(el("p", "empty", state.scope === "active" ? "Sin oportunidades activas que cumplan los filtros." : "Sin historial.")); return; }
    if (state.scope === "history") { box.replaceChildren(...list.map(sigCard)); return; }
    const conf = list.filter((x) => !PENDING.includes(x.state)), pend = list.filter((x) => PENDING.includes(x.state));
    box.replaceChildren(
      el("div", "group-title", `Confirmadas / en curso (${conf.length})`), ...(conf.length ? conf.map(sigCard) : [el("p", "empty", "Ninguna.")]),
      el("div", "group-title", `Pendientes de confirmación (${pend.length})`), ...(pend.length ? pend.map(sigCard) : [el("p", "empty", "Ninguna.")]));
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
    b.replaceChildren(sec("Niveles"), lvl, sec("Motivos técnicos"), ul(x.reasons),
      sec("Condiciones de confirmación"), ul(x.confirm_conditions.map((c) => el("li", c.ok ? "up" : "down", `${c.ok ? "✔" : "✘"} ${c.cond}`))),
      sec("Puntuación (transparente)"), brk, el("p", "muted small", x.score_note),
      sec("Advertencias"), ul(x.warnings), sec("Eventos"), ev, el("p"), show);
    $("sig-dialog").showModal();
  }

  async function showOnChart(x) {
    if (state.tf !== x.timeframe) { state.tf = x.timeframe; buildTfs(Object.keys(TF_SECS)); await loadCandles(); }
    state.sigLines.forEach((l) => candles.removePriceLine(l)); state.sigLines = [];
    const add = (price, color, title, style = 0) => state.sigLines.push(candles.createPriceLine({ price, color, title, lineWidth: 2, lineStyle: style, axisLabelVisible: true }));
    add(x.entry_high, css("--accent"), `Entrada ${x.entry_side}`, 2); add(x.entry_low, css("--accent"), "", 2);
    add(x.stop_loss, css("--down"), `SL ${x.exit_side}`);
    [1, 2, 3].forEach((k) => add(x[`tp${k}`], css("--up"), `TP${k}`, 1));
    $("chart").scrollIntoView({ behavior: "smooth" });
  }

  document.querySelectorAll("#radar .tab").forEach((t) => (t.onclick = () => {
    document.querySelectorAll("#radar .tab").forEach((x) => x.classList.toggle("active", x === t));
    state.scope = t.dataset.scope; loadSignals();
  }));
  ["f-style", "f-dir", "f-tf", "f-strat", "f-state", "f-score", "f-rr"].forEach((id) => $(id).addEventListener("input", renderRadar));
  $("sd-close").onclick = () => $("sig-dialog").close();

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
  const saveCfg = () => localStorage.setItem("tap_ind", JSON.stringify(state.cfg));

  document.documentElement.dataset.theme = localStorage.getItem("tap_theme") || "dark";
  start();
})();
