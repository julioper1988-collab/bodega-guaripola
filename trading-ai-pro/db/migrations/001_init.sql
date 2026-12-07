-- Trading AI Pro — esquema inicial (Supabase / PostgreSQL)
-- Aplicar en un proyecto Supabase DEDICADO (no en el de la bodega).

create extension if not exists pgcrypto;

-- ---------- Catálogo ----------
create table instruments (
  id              bigint generated always as identity primary key,
  canonical_symbol text not null,              -- BTCUSD
  broker_symbol   text not null unique,         -- BTCUSDm
  asset_class     text not null check (asset_class in ('crypto','metal','fx','index','other')),
  digits          int,
  point           numeric,
  contract_size   numeric,
  volume_min      numeric,
  volume_step     numeric,
  volume_max      numeric,
  tick_size       numeric,
  tick_value      numeric,
  currency_profit text,
  enabled         boolean not null default false,
  updated_at      timestamptz not null default now()
);

-- ---------- Configuración por usuario ----------
create table user_settings (
  user_id         uuid primary key references auth.users(id) on delete cascade,
  theme           text not null default 'dark' check (theme in ('dark','light')),
  capital         numeric check (capital >= 0),
  risk_pct        numeric not null default 0.5 check (risk_pct > 0 and risk_pct <= 5),
  commission_per_lot numeric not null default 0,
  tp_split        numeric[] not null default '{0.5,0.3,0.2}',
  updated_at      timestamptz not null default now()
);

create table indicator_configs (
  user_id   uuid not null references auth.users(id) on delete cascade,
  indicator text not null,                     -- ema9, rsi, macd...
  enabled   boolean not null default true,
  params    jsonb not null default '{}',       -- {"period":9,"color":"#2962FF"}
  primary key (user_id, indicator)
);

create table strategy_configs (
  id            bigint generated always as identity primary key,
  strategy_code text not null,                 -- B1..B9, S1..S9
  version       int  not null,
  params        jsonb not null,
  weights       jsonb not null,
  status        text not null default 'draft' check (status in ('draft','validated','production','retired')),
  validated_by_backtest bigint,
  created_at    timestamptz not null default now(),
  unique (strategy_code, version)
);

create table risk_limits (
  user_id              uuid primary key references auth.users(id) on delete cascade,
  max_daily_loss_pct   numeric not null default 2,
  max_open_risk_pct    numeric not null default 2,
  max_trades_per_day   int     not null default 5,
  max_consecutive_losses int   not null default 3,
  cooldown_minutes     int     not null default 120,
  max_spread_points    numeric,
  extreme_vol_ratio    numeric not null default 2.5
);

create table risk_daily_state (
  user_id       uuid not null references auth.users(id) on delete cascade,
  trade_date    date not null,
  realized_pnl  numeric not null default 0,
  trades        int not null default 0,
  consecutive_losses int not null default 0,
  locked_until  timestamptz,
  primary key (user_id, trade_date)
);

-- ---------- Señales (hipotéticas) ----------
create table signals (
  id              uuid primary key default gen_random_uuid(),
  dedup_key       text not null unique,        -- symbol|strategy|tf|dir|setup_bar_time
  instrument_id   bigint not null references instruments(id),
  strategy_code   text not null,
  strategy_version int not null,
  direction       text not null check (direction in ('BUY','SELL')),
  timeframe       text not null check (timeframe in ('M1','M5','M15','M30','H1','H4','D1')),
  style           text not null check (style in ('intraday','scalping')),
  counter_trend   boolean not null default false,
  detected_at     timestamptz not null,
  setup_bar_time  timestamptz not null,
  entry_low       numeric not null,
  entry_high      numeric not null,
  stop_loss       numeric not null,
  tp1 numeric not null, tp2 numeric not null, tp3 numeric not null,
  rr1 numeric not null, rr2 numeric not null, rr3 numeric not null,
  score           numeric not null check (score between 0 and 100),
  score_breakdown jsonb not null,
  reasons         jsonb not null,
  confirm_conditions jsonb not null,
  invalidation    jsonb not null,
  warnings        jsonb not null default '[]',
  expires_at      timestamptz not null,
  state           text not null,
  outcome         text check (outcome in ('tp1','tp2','tp3','sl','invalidated','expired','open')),
  entry_filled_at timestamptz,
  closed_at       timestamptz,
  mfe             numeric,                     -- en R
  mae             numeric,                     -- en R
  data_status_at_detection text not null
);
create index on signals (instrument_id, detected_at desc);
create index on signals (state);

create table signal_events (
  signal_id   uuid not null references signals(id) on delete cascade,
  seq         int  not null,
  event_time  timestamptz not null,           -- UTC (convertido desde hora servidor)
  state       text not null,
  price       numeric,
  price_side  text check (price_side in ('BID','ASK')),
  detail      jsonb not null default '{}',
  primary key (signal_id, seq)
);

create table signal_snapshots (
  signal_id   uuid primary key references signals(id) on delete cascade,
  indicators  jsonb not null,
  structure   jsonb not null,
  mtf_trend   jsonb not null,
  market      jsonb not null                  -- spread, atr, vol
);

-- ---------- Operaciones reales (manuales, separadas) ----------
create table real_trades (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references auth.users(id) on delete cascade,
  signal_id   uuid references signals(id),
  instrument_id bigint not null references instruments(id),
  direction   text not null check (direction in ('BUY','SELL')),
  volume      numeric not null,
  entry_price numeric not null,
  exit_price  numeric,
  opened_at   timestamptz not null,
  closed_at   timestamptz,
  pnl         numeric,
  notes       text
);

-- ---------- IA / alertas / noticias ----------
create table ai_analyses (
  id          bigint generated always as identity primary key,
  input_hash  text not null unique,
  instrument_id bigint references instruments(id),
  input       jsonb not null,
  output      text,
  model       text,
  tokens_in   int, tokens_out int,
  validation_ok boolean,
  created_at  timestamptz not null default now()
);

create table alerts_log (
  id        bigint generated always as identity primary key,
  user_id   uuid not null references auth.users(id) on delete cascade,
  alert_key text not null,
  channel   text not null check (channel in ('dashboard','sound','telegram','push','whatsapp')),
  payload   jsonb not null,
  sent_at   timestamptz not null default now(),
  unique (user_id, alert_key, channel)
);

create table news_items (
  id          bigint generated always as identity primary key,
  source      text not null,
  external_id text not null,
  published_at timestamptz not null,
  title       text not null,
  url         text,
  kind        text not null check (kind in ('fact','rumor','interpretation','calendar')),
  impact      text check (impact in ('low','medium','high')),
  instruments text[] not null default '{}',
  unique (source, external_id)
);

-- ---------- Backtesting ----------
create table backtest_runs (
  id          bigint generated always as identity primary key,
  user_id     uuid not null references auth.users(id) on delete cascade,
  config      jsonb not null,
  split       text not null check (split in ('dev','validation','oos')),
  metrics     jsonb,
  created_at  timestamptz not null default now()
);
create table backtest_trades (
  run_id      bigint not null references backtest_runs(id) on delete cascade,
  n           int not null,
  trade       jsonb not null,
  primary key (run_id, n)
);

-- ---------- Operación ----------
create table system_health (
  id          bigint generated always as identity primary key,
  component   text not null,
  status      text not null,
  detail      jsonb not null default '{}',
  at          timestamptz not null default now()
);
create table audit_log (
  id        bigint generated always as identity primary key,
  user_id   uuid,
  action    text not null,
  entity    text not null,
  before    jsonb, after jsonb,
  at        timestamptz not null default now()
);

-- ---------- RLS ----------
alter table instruments        enable row level security;
alter table user_settings      enable row level security;
alter table indicator_configs  enable row level security;
alter table strategy_configs   enable row level security;
alter table risk_limits        enable row level security;
alter table risk_daily_state   enable row level security;
alter table signals            enable row level security;
alter table signal_events      enable row level security;
alter table signal_snapshots   enable row level security;
alter table real_trades        enable row level security;
alter table ai_analyses        enable row level security;
alter table alerts_log         enable row level security;
alter table news_items         enable row level security;
alter table backtest_runs      enable row level security;
alter table backtest_trades    enable row level security;
alter table system_health      enable row level security;
alter table audit_log          enable row level security;

-- Lectura para autenticados (datos de mercado/señales compartidos, plataforma privada)
create policy read_auth on instruments      for select to authenticated using (true);
create policy read_auth on strategy_configs for select to authenticated using (true);
create policy read_auth on signals          for select to authenticated using (true);
create policy read_auth on signal_events    for select to authenticated using (true);
create policy read_auth on signal_snapshots for select to authenticated using (true);
create policy read_auth on ai_analyses      for select to authenticated using (true);
create policy read_auth on news_items       for select to authenticated using (true);
create policy read_auth on system_health    for select to authenticated using (true);

-- Propiedad del usuario
create policy own on user_settings     for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy own on indicator_configs for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy own on risk_limits       for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy own on real_trades       for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy own_read on risk_daily_state for select to authenticated using (user_id = auth.uid());
create policy own_read on alerts_log   for select to authenticated using (user_id = auth.uid());
create policy own on backtest_runs     for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy own_read on backtest_trades for select to authenticated
  using (exists (select 1 from backtest_runs r where r.id = run_id and r.user_id = auth.uid()));
-- Escrituras de señales, eventos, IA, salud y auditoría: solo service_role (bypassa RLS).
-- audit_log: sin políticas para authenticated → inaccesible desde el cliente.
