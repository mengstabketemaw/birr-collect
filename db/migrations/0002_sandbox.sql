-- The sandbox gateway's own memory: what a real provider would keep on its
-- side. The ledger never reads this table; only SandboxProvider does.
create schema if not exists sandbox;
create table sandbox.transactions (
  provider_ref text primary key,
  amount bigint not null check (amount > 0),
  description text,
  status text not null default 'pending' check (status in ('pending','success','failed')),
  event_id text unique,
  payer_name text,
  paid_at timestamptz,
  created_at timestamptz not null default now()
);
grant usage on schema sandbox to birr_app;
grant select, insert, update on sandbox.transactions to birr_app;
