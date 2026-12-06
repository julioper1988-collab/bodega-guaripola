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

  // ---------- gráfico ----------
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const chart = LWC.createChart($("chart"), {
    autoSize: true,
    timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 6 },
    crosshair: { mode: LWC.CrosshairMode.Normal },
  });
  const candles = chart.addSeries(LWC.CandlestickSeries, {
    priceFormat: { type: "price", precision: 2, minMove: 0.01 },
  });
  const volume = chart.addSeries(LWC.HistogramSeries, {
    priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false,
    title: "vol. ticks",
  });
  chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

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

  async function loadCandles() {
    $("chart-title").textContent = `${state.symbol} · ${state.tf}`;
    try {
      const res = await api(`/api/candles?symbol=${encodeURIComponent(state.symbol)}&tf=${state.tf}&count=500`);
      const cs = res.data.candles;
      candles.setData(cs.map(toBar));
      volume.setData(cs.map(toVol));
      const last = cs[cs.length - 1];
      state.lastBar = last ? { ...last } : null;
      renderBarState();
    } catch (e) {
      if (e.message !== "401") showConn(`No se pudieron cargar velas: ${e.message}`);
    }
  }

  function scheduleRefetch() {
    clearTimeout(state.refetchTimer);
    state.refetchTimer = setTimeout(loadCandles, 1500);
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
    renderBarState();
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
    $("q-signals").textContent = snap.signals_allowed ? "permitidas" : "suspendidas";
    $("q-signals").className = snap.signals_allowed ? "up" : "down";
    const t = snap.tick;
    if (t) {
      $("bid").textContent = fmt(t.bid);
      $("ask").textContent = fmt(t.ask);
      $("spread").textContent = `${t.spread_points} pts`;
      $("q-age").textContent = `${t.age_seconds.toFixed(1)} s`;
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
    applyTheme(); loadCandles();
  };

  $("symbol").onchange = (e) => { state.symbol = e.target.value; localStorage.setItem("tap_symbol", state.symbol); loadCandles(); };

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
    await loadCandles();
    if (state.ws) { state.ws.onclose = null; state.ws.close(); }
    connectWs();
  }

  document.documentElement.dataset.theme = localStorage.getItem("tap_theme") || "dark";
  applyTheme();
  start();
})();
