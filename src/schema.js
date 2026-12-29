// Your studio.kazi schema (version 1), then the few extra columns and tables the app needs.
// Nothing is dropped or changed; every statement is safe to run again.
export const SCHEMA = [
  `create table if not exists public.profiles (
  user_id         uuid primary key references neon_auth."user"(id) on delete cascade,
  slug            text not null unique,
  account_type    text not null default 'personal' check (account_type in ('personal', 'business')),
  brand_name      text not null check (char_length(brand_name) between 2 and 30),
  description     text not null default '' check (char_length(description) <= 260),
  whatsapp_number text check (whatsapp_number is null or whatsapp_number ~ '^[0-9]{10,15}$'),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  constraint profiles_slug_format check (slug ~ '^[a-z0-9][a-z0-9-]{1,28}[a-z0-9]$')
)`,
  `create table if not exists public.sectors (
  id          uuid primary key default gen_random_uuid(),
  owner_id    uuid not null references public.profiles(user_id) on delete cascade,
  name        text not null check (char_length(name) between 1 and 24),
  sort_order  int not null default 0,
  created_at  timestamptz not null default now(),
  unique (owner_id, name)
)`,
  `create table if not exists public.works (
  id               uuid primary key default gen_random_uuid(),
  owner_id         uuid not null references public.profiles(user_id) on delete cascade,
  sector_id        uuid references public.sectors(id) on delete set null,
  title            text not null default 'Untitled' check (char_length(title) <= 80),
  description      text not null default '' check (char_length(description) <= 300),
  kind             text not null check (kind in ('image', 'video')),
  original_key     text not null,
  display_key      text,
  thumb_key        text,
  width            int check (width is null or width > 0),
  height           int check (height is null or height > 0),
  duration_seconds int check (duration_seconds is null or duration_seconds >= 0),
  is_hidden        boolean not null default false,
  created_at       timestamptz not null default now()
)`,
  `create table if not exists public.reactions (
  work_id  uuid not null references public.works(id) on delete cascade,
  kind     text not null check (kind in ('love', 'fire', 'clap', 'wow')),
  total    bigint not null default 0 check (total >= 0),
  primary key (work_id, kind)
)`,
  `create table if not exists public.reports (
  id          uuid primary key default gen_random_uuid(),
  work_id     uuid not null references public.works(id) on delete cascade,
  reason      text not null check (char_length(reason) between 3 and 300),
  handled     boolean not null default false,
  created_at  timestamptz not null default now()
)`,
  `create index if not exists works_owner_created_idx on public.works (owner_id, created_at desc)`,
  `create index if not exists works_sector_idx        on public.works (sector_id)`,
  `create index if not exists sectors_owner_idx       on public.sectors (owner_id, sort_order)`,
  `create index if not exists reports_open_idx        on public.reports (handled, created_at desc)`,
  `alter table public.profiles add column if not exists music_key text`,
  `alter table public.profiles add column if not exists music_size bigint not null default 0`,
  `alter table public.profiles add column if not exists published boolean not null default true`,
  `alter table public.works add column if not exists mime text`,
  `alter table public.works add column if not exists size bigint not null default 0`,
  `create table if not exists public.app_sessions (
     token_hash text primary key,
     user_id uuid not null references public.profiles(user_id) on delete cascade,
     expires_at timestamptz not null
   )`,
  `create table if not exists public.app_uploads (
     id uuid primary key,
     user_id uuid not null references public.profiles(user_id) on delete cascade,
     r2_key text not null,
     r2_upload_id text not null,
     purpose text not null,
     mime text not null,
     size bigint not null,
     meta text not null default '{}',
     created_at timestamptz not null default now()
   )`,
  `create table if not exists public.app_upload_parts (
     upload_id uuid not null references public.app_uploads(id) on delete cascade,
     part_number int not null,
     etag text not null,
     primary key (upload_id, part_number)
   )`,
  `create table if not exists public.app_throttle (
     bucket text primary key,
     hits int not null,
     window_start timestamptz not null
   )`,
];
