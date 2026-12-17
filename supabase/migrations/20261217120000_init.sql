-- Smart Rehab Glove: initial schema.
--
-- No login: each browser holds a random secret "device key" (localStorage) and
-- sends it in the `x-device-key` header. Only its SHA-256 is stored. Every
-- policy limits rows to the device whose key hash matches the request header,
-- so a browser can only see and write its own data, even with the public
-- (publishable) API key.

-- ------------------------------------------------------------------ helpers
create or replace function public.request_key_hash()
returns text
language sql
stable
set search_path = ''
as $$
  select encode(sha256(convert_to(k.key, 'UTF8')), 'hex')
  from (select nullif(current_setting('request.headers', true), '')::json ->> 'x-device-key' as key) k
  where length(k.key) >= 32
$$;

-- ------------------------------------------------------------------ tables
create table public.devices (
  id uuid primary key default gen_random_uuid(),
  key_hash text not null unique check (key_hash ~ '^[0-9a-f]{64}$'),
  label text check (char_length(label) <= 80),
  created_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now()
);
comment on table public.devices is 'One row per browser (patient device). Identified by the SHA-256 of its secret device key.';

-- security invoker: RLS on devices already limits this to the caller's own row
create or replace function public.current_device_id()
returns uuid
language sql
stable
set search_path = ''
as $$
  select d.id from public.devices d where d.key_hash = public.request_key_hash()
$$;

create table public.calibrations (
  id bigint generated always as identity primary key,
  device_id uuid not null references public.devices (id) on delete cascade,
  glove_id text check (char_length(glove_id) <= 64),
  raw_flat integer not null check (raw_flat between 0 and 65535),
  raw_bent integer not null check (raw_bent between 0 and 65535),
  created_at timestamptz not null default now(),
  check (abs(raw_flat - raw_bent) >= 1500)
);
comment on table public.calibrations is 'Flex calibrations (straight / fully bent raw ADC values). The latest one is also saved on the glove.';

create table public.sessions (
  id uuid primary key default gen_random_uuid(),
  device_id uuid not null references public.devices (id) on delete cascade,
  glove_id text check (char_length(glove_id) <= 64),
  firmware text check (char_length(firmware) <= 32),
  link text not null check (link in ('usb', 'wifi', 'demo')),
  started_at timestamptz not null default now(),
  ended_at timestamptz,
  reps integer check (reps >= 0),
  good_reps integer check (good_reps >= 0),
  best_bend smallint check (best_bend between 0 and 100),
  avg_reaction_ms integer check (avg_reaction_ms >= 0),
  touch_success_pct smallint check (touch_success_pct between 0 and 100),
  latency_ms integer,
  rtt_ms integer,
  unique (id, device_id)
);
comment on table public.sessions is 'One exercise session (one glove connection), with its summary.';

create table public.readings (
  id bigint generated always as identity primary key,
  session_id uuid not null,
  device_id uuid not null,
  t_ms bigint not null,
  bend smallint not null check (bend between 0 and 100),
  raw integer not null check (raw between 0 and 65535),
  touch boolean not null,
  exercise text not null check (exercise in ('flex', 'thumb')),
  foreign key (session_id, device_id) references public.sessions (id, device_id) on delete cascade
);
comment on table public.readings is 'Sensor stream during exercises, stored at 50 Hz. t_ms = glove clock (ms).';

create table public.rep_results (
  id bigint generated always as identity primary key,
  session_id uuid not null,
  device_id uuid not null,
  rep_index integer not null check (rep_index > 0),
  quality text not null check (quality in ('good', 'partial', 'too_fast', 'shaky')),
  confidence real,
  peak_percent smallint check (peak_percent between 0 and 100),
  target_percent smallint check (target_percent between 0 and 100),
  duration_ms integer,
  hold_ms integer,
  smoothness real,
  tremor real,
  created_at timestamptz not null default now(),
  foreign key (session_id, device_id) references public.sessions (id, device_id) on delete cascade
);
comment on table public.rep_results is 'AI result for each finger-bend repetition.';

create table public.thumb_results (
  id bigint generated always as identity primary key,
  session_id uuid not null,
  device_id uuid not null,
  trial integer not null check (trial > 0),
  success boolean not null,
  reaction_ms integer check (reaction_ms between 0 and 10000),
  hold_ms integer check (hold_ms >= 0),
  approx boolean not null default false,
  created_at timestamptz not null default now(),
  foreign key (session_id, device_id) references public.sessions (id, device_id) on delete cascade
);
comment on table public.thumb_results is 'Thumb-touch reaction test trials. approx = timed with the browser clock (glove ack lost).';

-- ------------------------------------------------------------------ indexes
create index calibrations_device_created_idx on public.calibrations (device_id, created_at desc);
create index sessions_device_started_idx on public.sessions (device_id, started_at desc);
create index readings_session_t_idx on public.readings (session_id, t_ms);
create index readings_session_device_idx on public.readings (session_id, device_id);
create index readings_device_idx on public.readings (device_id);
create index rep_results_session_device_idx on public.rep_results (session_id, device_id);
create index rep_results_device_idx on public.rep_results (device_id);
create index thumb_results_session_device_idx on public.thumb_results (session_id, device_id);
create index thumb_results_device_idx on public.thumb_results (device_id);

-- ------------------------------------------------------------------ row level security
alter table public.devices enable row level security;
alter table public.calibrations enable row level security;
alter table public.sessions enable row level security;
alter table public.readings enable row level security;
alter table public.rep_results enable row level security;
alter table public.thumb_results enable row level security;

create policy "own device: read" on public.devices for select to anon, authenticated
  using (key_hash = (select public.request_key_hash()));
create policy "own device: register" on public.devices for insert to anon, authenticated
  with check (key_hash = (select public.request_key_hash()));
create policy "own device: update" on public.devices for update to anon, authenticated
  using (key_hash = (select public.request_key_hash()))
  with check (key_hash = (select public.request_key_hash()));

create policy "own rows: read" on public.calibrations for select to anon, authenticated
  using (device_id = (select public.current_device_id()));
create policy "own rows: insert" on public.calibrations for insert to anon, authenticated
  with check (device_id = (select public.current_device_id()));

create policy "own rows: read" on public.sessions for select to anon, authenticated
  using (device_id = (select public.current_device_id()));
create policy "own rows: insert" on public.sessions for insert to anon, authenticated
  with check (device_id = (select public.current_device_id()));
create policy "own rows: update" on public.sessions for update to anon, authenticated
  using (device_id = (select public.current_device_id()))
  with check (device_id = (select public.current_device_id()));

create policy "own rows: read" on public.readings for select to anon, authenticated
  using (device_id = (select public.current_device_id()));
create policy "own rows: insert" on public.readings for insert to anon, authenticated
  with check (device_id = (select public.current_device_id()));

create policy "own rows: read" on public.rep_results for select to anon, authenticated
  using (device_id = (select public.current_device_id()));
create policy "own rows: insert" on public.rep_results for insert to anon, authenticated
  with check (device_id = (select public.current_device_id()));

create policy "own rows: read" on public.thumb_results for select to anon, authenticated
  using (device_id = (select public.current_device_id()));
create policy "own rows: insert" on public.thumb_results for insert to anon, authenticated
  with check (device_id = (select public.current_device_id()));

-- Least privilege: the API roles get only what the app uses (no delete, no truncate).
revoke all on public.devices, public.calibrations, public.sessions, public.readings,
  public.rep_results, public.thumb_results from anon, authenticated;
grant select, insert on public.devices, public.calibrations, public.sessions, public.readings,
  public.rep_results, public.thumb_results to anon, authenticated;
grant update (last_seen_at, label) on public.devices to anon, authenticated;
grant update (ended_at, reps, good_reps, best_bend, avg_reaction_ms, touch_success_pct, latency_ms, rtt_ms)
  on public.sessions to anon, authenticated;
revoke execute on function public.request_key_hash(), public.current_device_id() from public;
grant execute on function public.request_key_hash(), public.current_device_id() to anon, authenticated;
