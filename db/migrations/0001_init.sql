-- Birr Collect v2 schema. Works on Supabase and on plain Postgres 15+.
-- Money is integer santim (1/100 birr) everywhere.
-- Every table carries business_id. The API connects as `birr_app` (no
-- BYPASSRLS) and sets app.business_id per transaction; RLS does the rest.

do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'birr_app') then
    create role birr_app nologin;
  end if;
end $$;

create schema if not exists birr;
set search_path = birr;

-- The time records are stamped with. Only a frozen clock (tests, the demo) sets app.now.
create function app_now() returns timestamptz language sql stable as
$$ select coalesce(nullif(current_setting('app.now', true), '')::timestamptz, now()) $$;

create function current_business() returns uuid language sql stable as
$$ select nullif(current_setting('app.business_id', true), '')::uuid $$;

create table businesses (
  id            uuid primary key default gen_random_uuid(),
  name          text not null,
  owner_name    text not null,
  owner_chat_id bigint unique,
  owner_link_code text not null unique default replace(gen_random_uuid()::text, '-', ''),
  owner_language text not null default 'en' check (owner_language in ('en','am')),
  finco_user_id uuid unique,               -- whose Finco rows belong to this business
  finco_enabled boolean not null default true,
  owner_state   jsonb not null default '{}',  -- e.g. {"editing": "<approval id>"}
  next_invoice_no integer not null default 1001,
  created_at    timestamptz not null default app_now()
);

create table policy (
  business_id uuid primary key references businesses on delete cascade,
  ladders jsonb not null default '{
    "low":    {"offsets": [0, 7],         "repeat_every": null, "owner_flag_at": 7, "tone": "warm"},
    "medium": {"offsets": [-2, 0, 3, 7],  "repeat_every": null, "owner_flag_at": 7, "tone": "neutral"},
    "high":   {"offsets": [-3, 0, 2],     "repeat_every": 2,    "owner_flag_at": 3, "tone": "firm"},
    "installment": {"offsets": [-1, 0, 3], "repeat_every": null, "owner_flag_at": 3, "tone": "neutral"}}',
  max_installments integer not null default 3 check (max_installments between 2 and 12),
  min_first_percent integer not null default 30 check (min_first_percent between 1 and 100),
  max_term_days integer not null default 30 check (max_term_days between 1 and 365),
  max_promise_days integer not null default 14 check (max_promise_days between 1 and 90),
  quiet_start time not null default '08:00',   -- earliest message
  quiet_end   time not null default '19:00',   -- latest message
  auto_match_score integer not null default 60,
  auto_match_lead  integer not null default 20,
  own_accounts jsonb not null default '[]'     -- [{"name": "...", "last4": "1234"}]
);

create table customers (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null references businesses on delete cascade,
  name text not null,
  contact_name text,
  phone text,
  email text,
  telegram_chat_id bigint,
  link_code text not null default substr(replace(gen_random_uuid()::text, '-', ''), 1, 16) unique,
  language text not null default 'en' check (language in ('en','am','am-latn')),
  risk_score integer not null default 50 check (risk_score between 0 and 100),
  risk_band text not null default 'medium' check (risk_band in ('low','medium','high')),
  risk_reasons jsonb not null default '["New customer"]',
  risk_updated_at timestamptz,
  opted_out boolean not null default false,
  created_at timestamptz not null default app_now(),
  unique (business_id, id)
);
create unique index customers_chat on customers (telegram_chat_id) where telegram_chat_id is not null;

create table customer_aliases (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null references businesses on delete cascade,
  customer_id uuid not null,
  kind text not null check (kind in ('name','account_last4','phone_last4')),
  value text not null,
  source text not null check (source in ('owner','payment','seed')),
  learned_from uuid,                         -- the payment that taught it; undoing that forgets it
  created_at timestamptz not null default app_now(),
  unique (customer_id, kind, value),
  foreign key (business_id, customer_id) references customers (business_id, id) on delete cascade
);

create table approvals (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null references businesses on delete cascade,
  kind text not null check (kind in ('payment_plan','waiver','invoice_draft','call_customer')),
  customer_id uuid,
  payload jsonb not null,
  status text not null default 'pending' check (status in ('pending','approved','declined','superseded')),
  created_at timestamptz not null default app_now(),
  decided_at timestamptz,
  unique (business_id, id),
  check ((status = 'pending') = (decided_at is null)),
  foreign key (business_id, customer_id) references customers (business_id, id)
);

create table invoices (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null references businesses on delete cascade,
  customer_id uuid not null,
  code text not null check (code ~ '^BC-[0-9]+$'),
  description text,
  amount bigint not null check (amount > 0),
  issued_on date not null,
  due_date date not null,
  -- Maintained by triggers: amount - adjustments - active allocations.
  balance bigint not null check (balance >= 0 and balance <= amount),
  status text not null default 'open' check (status in ('open','paid','void')),
  paid_at timestamptz,
  disputed_at timestamptz,
  dispute_reason text,
  ladder_bump integer not null default 0,    -- +1 per broken promise
  source text not null default 'form' check (source in ('form','photo','sheet','text','seed')),
  created_at timestamptz not null default app_now(),
  unique (business_id, code),
  unique (business_id, id),
  check (status = 'void' or (status = 'paid') = (balance = 0)),
  foreign key (business_id, customer_id) references customers (business_id, id)
);
create index invoices_open on invoices (business_id, customer_id) where status = 'open';

-- Discounts and write-offs. Impossible without an owner approval.
create table invoice_adjustments (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null,
  invoice_id uuid not null,
  amount bigint not null check (amount > 0),
  approval_id uuid not null unique,
  reason text,
  created_at timestamptz not null default app_now(),
  foreign key (business_id, invoice_id) references invoices (business_id, id),
  foreign key (business_id, approval_id) references approvals (business_id, id)
);

create table payment_plans (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null,
  invoice_id uuid not null,
  approval_id uuid not null unique,         -- a plan exists only once approved
  status text not null default 'active' check (status in ('active','completed','cancelled')),
  created_at timestamptz not null default app_now(),
  unique (business_id, id),
  foreign key (business_id, invoice_id) references invoices (business_id, id),
  foreign key (business_id, approval_id) references approvals (business_id, id)
);
create unique index one_active_plan on payment_plans (invoice_id) where status = 'active';

create table installments (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null,
  plan_id uuid not null,
  invoice_id uuid not null,
  seq integer not null check (seq > 0),
  amount bigint not null check (amount >= 0),
  due_date date not null,
  balance bigint not null check (balance >= 0 and balance <= amount),
  paid_at timestamptz,
  ladder_bump integer not null default 0,
  unique (plan_id, seq),
  unique (invoice_id, id),
  foreign key (business_id, plan_id) references payment_plans (business_id, id),
  foreign key (business_id, invoice_id) references invoices (business_id, id)
);

create table promises (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null,
  customer_id uuid not null,
  invoice_id uuid not null,
  amount bigint not null check (amount > 0),
  promised_on date not null,
  status text not null default 'open' check (status in ('open','kept','partly_kept','broken','replaced')),
  paid_amount bigint not null default 0,
  created_at timestamptz not null default app_now(),
  checked_at timestamptz,
  foreign key (business_id, customer_id) references customers (business_id, id),
  foreign key (business_id, invoice_id) references invoices (business_id, id)
);
create unique index one_open_promise on promises (invoice_id) where status = 'open';

create table payment_links (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null,
  invoice_id uuid not null,
  installment_id uuid,
  amount bigint not null check (amount > 0),
  provider text not null,
  provider_ref text not null,
  provider_url text not null,
  token text not null unique default replace(gen_random_uuid()::text, '-', ''),
  status text not null default 'active' check (status in ('active','paid','cancelled')),
  opened_at timestamptz,
  last_checked_at timestamptz,
  created_at timestamptz not null default app_now(),
  unique (provider, provider_ref),
  foreign key (business_id, invoice_id) references invoices (business_id, id),
  foreign key (invoice_id, installment_id) references installments (invoice_id, id)
);

create table payment_events (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null references businesses on delete cascade,
  source text not null check (source in ('gateway','finco')),
  external_id text not null,
  amount bigint not null check (amount > 0),
  payer_name text,
  payer_account_last4 text check (payer_account_last4 ~ '^[0-9]{4}$'),
  reference text,
  occurred_at timestamptz not null,
  raw_fields jsonb not null,                 -- parsed fields only, never SMS text
  link_id uuid references payment_links,
  customer_id uuid,
  status text not null default 'received'
    check (status in ('received','applied','review','not_customer','own_transfer','undone')),
  -- Maintained by trigger; the rest is customer credit.
  allocated bigint not null default 0 check (allocated >= 0 and allocated <= amount),
  created_at timestamptz not null default app_now(),
  unique (business_id, id),
  unique (business_id, source, external_id),
  check (status = 'applied' or allocated = 0),
  check (status <> 'applied' or customer_id is not null),
  foreign key (business_id, customer_id) references customers (business_id, id)
);

create table allocations (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null,
  payment_event_id uuid not null,
  invoice_id uuid not null,
  installment_id uuid,
  amount bigint not null check (amount > 0),
  created_at timestamptz not null default app_now(),
  undone_at timestamptz,
  foreign key (business_id, payment_event_id) references payment_events (business_id, id),
  foreign key (business_id, invoice_id) references invoices (business_id, id),
  foreign key (invoice_id, installment_id) references installments (invoice_id, id)
);
create unique index one_active_allocation on allocations
  (payment_event_id, invoice_id, installment_id) nulls not distinct where undone_at is null;
create index allocations_invoice on allocations (invoice_id) where undone_at is null;

create table match_reviews (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null,
  payment_event_id uuid not null,
  candidates jsonb not null,
  status text not null default 'open' check (status in ('open','answered','superseded')),
  answer jsonb,
  answered_by text,
  created_at timestamptz not null default app_now(),
  answered_at timestamptz,
  foreign key (business_id, payment_event_id) references payment_events (business_id, id)
);
create unique index one_open_review on match_reviews (payment_event_id) where status = 'open';

-- Every message in and out. Outgoing ones start 'queued' (the outbox).
create table interactions (
  id uuid primary key default gen_random_uuid(),
  business_id uuid not null references businesses on delete cascade,
  customer_id uuid,                          -- null = the owner
  direction text not null check (direction in ('in','out')),
  channel text not null check (channel in ('telegram','email')),
  text text not null,
  buttons jsonb,
  language text,
  intent text,
  kind text,                                 -- reminder, reply, thanks, plan, owner_request, ...
  invoice_id uuid,
  status text not null default 'sent' check (status in ('received','queued','sent','failed','dropped')),
  status_reason text,
  extra_facts jsonb not null default '{}',   -- figures it may contain besides the ledger's (see facts.py)
  attempts integer not null default 0,
  created_at timestamptz not null default app_now(),
  sent_at timestamptz,
  foreign key (business_id, customer_id) references customers (business_id, id)
);
create index interactions_customer on interactions (customer_id, created_at desc);
create index interactions_queue on interactions (business_id, created_at) where status = 'queued';

-- One row per ladder step per item, so a repeated tick never sends twice.
create table reminder_steps (
  business_id uuid not null references businesses on delete cascade,
  item_id uuid not null,                     -- invoice or installment
  step integer not null,                     -- days after the due date
  sent_on date not null,
  customer_id uuid not null,
  primary key (item_id, step)
);

create table owner_flags (                   -- "call them" notices already raised
  business_id uuid not null references businesses on delete cascade,
  key text not null,
  created_at timestamptz not null default app_now(),
  primary key (business_id, key)
);

create table job_runs (
  business_id uuid not null references businesses on delete cascade,
  job text not null,
  ran_on date not null,
  primary key (business_id, job, ran_on)
);

create table telegram_updates (
  update_id bigint primary key,
  received_at timestamptz not null default app_now()
);

create table agent_actions (
  id bigint generated always as identity primary key,
  business_id uuid not null references businesses on delete cascade,
  run_id uuid not null,
  customer_id uuid,
  invoice_id uuid,
  payment_event_id uuid,
  event text not null,
  prompt_version text not null,              -- 'code' when no model was involved
  tool text not null,
  input jsonb not null,
  output jsonb not null,
  approval_id uuid,
  created_at timestamptz not null default app_now()
);
create index agent_actions_customer on agent_actions (customer_id, id desc);

create function append_only() returns trigger language plpgsql as
$$ begin raise exception 'agent_actions is append-only'; end $$;
create trigger agent_actions_append_only before update or delete on agent_actions
  for each row execute function append_only();
create trigger agent_actions_no_truncate before truncate on agent_actions
  for each statement execute function append_only();

-- ── Balances ────────────────────────────────────────────────────────────────
-- A balance can't be set by hand: any insert or update recomputes it from the
-- ledger, and the CHECK constraints reject a result below zero.

create function invoice_balance() returns trigger language plpgsql set search_path = birr as $$
begin
  new.balance := new.amount
    - coalesce((select sum(amount) from invoice_adjustments where invoice_id = new.id), 0)
    - coalesce((select sum(amount) from allocations where invoice_id = new.id and undone_at is null), 0);
  if new.status <> 'void' then
    new.status := case when new.balance = 0 then 'paid' else 'open' end;
  end if;
  if new.balance = 0 then new.paid_at := coalesce(new.paid_at, app_now()); else new.paid_at := null; end if;
  return new;
end $$;
create trigger invoice_balance before insert or update on invoices
  for each row execute function invoice_balance();

create function installment_balance() returns trigger language plpgsql set search_path = birr as $$
begin
  new.balance := new.amount
    - coalesce((select sum(amount) from allocations where installment_id = new.id and undone_at is null), 0);
  if new.balance = 0 then new.paid_at := coalesce(new.paid_at, app_now()); else new.paid_at := null; end if;
  return new;
end $$;
create trigger installment_balance before insert or update on installments
  for each row execute function installment_balance();

create function event_allocated() returns trigger language plpgsql set search_path = birr as $$
begin
  new.allocated := coalesce((select sum(amount) from allocations
                             where payment_event_id = new.id and undone_at is null), 0);
  return new;
end $$;
create trigger event_allocated before insert or update on payment_events
  for each row execute function event_allocated();

create function touch_ledger() returns trigger language plpgsql set search_path = birr as $$
begin
  -- paid_at is the payment's own time, not the time we heard of it.
  update invoices i set paid_at = (select max(e.occurred_at) from allocations a
      join payment_events e on e.id = a.payment_event_id
      where a.invoice_id = i.id and a.undone_at is null)
    where i.id = new.invoice_id;
  update installments i set paid_at = (select max(e.occurred_at) from allocations a
      join payment_events e on e.id = a.payment_event_id
      where a.installment_id = i.id and a.undone_at is null)
    where i.id = new.installment_id;
  update payment_events set status = status where id = new.payment_event_id;
  return null;
end $$;
create trigger allocations_touch after insert or update on allocations
  for each row execute function touch_ledger();

create function allocation_guard() returns trigger language plpgsql as $$
begin
  if tg_op = 'DELETE' then raise exception 'allocations are undone, never deleted'; end if;
  if (new.payment_event_id, new.invoice_id, new.installment_id, new.amount, new.created_at)
     is distinct from (old.payment_event_id, old.invoice_id, old.installment_id, old.amount, old.created_at)
     or old.undone_at is not null then
    raise exception 'an allocation can only be undone, once';
  end if;
  return new;
end $$;
create trigger allocation_guard before update or delete on allocations
  for each row execute function allocation_guard();

create function touch_adjustment() returns trigger language plpgsql set search_path = birr as $$
begin
  if not exists (select 1 from approvals where id = new.approval_id and kind = 'waiver' and status = 'approved') then
    raise exception 'an adjustment needs an approved waiver';
  end if;
  update invoices set description = description where id = new.invoice_id;
  return null;
end $$;
create trigger adjustments_touch after insert on invoice_adjustments
  for each row execute function touch_adjustment();

create function plan_needs_approval() returns trigger language plpgsql set search_path = birr as $$
begin
  if not exists (select 1 from approvals where id = new.approval_id and kind = 'payment_plan' and status = 'approved') then
    raise exception 'a plan needs an approved proposal';
  end if;
  return new;
end $$;
create trigger plan_needs_approval before insert on payment_plans
  for each row execute function plan_needs_approval();

-- ── Row-level security ──────────────────────────────────────────────────────
do $$
declare t text; col text;
begin
  for t in select tablename from pg_tables where schemaname = 'birr' and tablename <> 'telegram_updates' loop
    col := case when t = 'businesses' then 'id' else 'business_id' end;
    execute format('alter table birr.%I enable row level security', t);
    execute format('create policy tenant on birr.%I to birr_app using (%I = birr.current_business())
                    with check (%I = birr.current_business())', t, col, col);
  end loop;
end $$;
alter table telegram_updates enable row level security;
create policy app on telegram_updates to birr_app using (true) with check (true);

grant usage on schema birr to birr_app;
grant select, insert, update on all tables in schema birr to birr_app;
grant usage on all sequences in schema birr to birr_app;
revoke update on agent_actions from birr_app;
grant delete on customer_aliases, owner_flags to birr_app;

-- Finding which business an incoming call belongs to, before one is set.
-- Each answers one narrow question, so the app role can't list other tenants' data.
create function route_finco(uid uuid) returns uuid language sql stable security definer set search_path = birr as
$$ select id from businesses where finco_user_id = uid and finco_enabled $$;
create function route_owner_chat(chat bigint) returns uuid language sql stable security definer set search_path = birr as
$$ select id from businesses where owner_chat_id = chat $$;
create function route_owner_code(code text) returns uuid language sql stable security definer set search_path = birr as
$$ select id from businesses where owner_link_code = code $$;
create function route_customer_chat(chat bigint) returns table (business_id uuid, customer_id uuid)
language sql stable security definer set search_path = birr as
$$ select business_id, id from customers where telegram_chat_id = chat $$;
create function route_link_code(code text) returns table (business_id uuid, customer_id uuid)
language sql stable security definer set search_path = birr as
$$ select business_id, id from customers where link_code = code $$;
create function route_payment(p text, ref text) returns uuid language sql stable security definer set search_path = birr as
$$ select business_id from payment_links where provider = p and provider_ref = ref $$;
create function route_pay_token(t text) returns uuid language sql stable security definer set search_path = birr as
$$ select business_id from payment_links where token = t $$;
create function all_businesses() returns setof uuid language sql stable security definer set search_path = birr as
$$ select id from businesses order by created_at $$;
do $$
declare f text;
begin
  for f in select p.oid::regprocedure::text from pg_proc p join pg_namespace n on n.oid = p.pronamespace
           where n.nspname = 'birr' and (p.proname like 'route\_%' or p.proname = 'all_businesses') loop
    execute format('revoke execute on function %s from public', f);
    execute format('grant execute on function %s to birr_app', f);
  end loop;
end $$;
