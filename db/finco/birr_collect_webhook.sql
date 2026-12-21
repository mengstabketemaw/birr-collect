-- Run in FINCO's Supabase project (SQL Editor), not in Birr Collect's.
-- Sends each parsed credit to Birr Collect as it syncs. Supabase's own
-- "Database Webhooks" can't sign a body, so this trigger does it itself.
--
-- Before running:
--   1. Dashboard → Integrations: enable pg_net (and Vault, on by default).
--   2. Store the shared secret, the same value as FINCO_WEBHOOK_SECRET:
--        select vault.create_secret('<secret>', 'birr_collect_webhook_secret');
--   3. Put your Birr Collect address in the url below, and your Finco user id
--      (Authentication → Users) in `only_user`.
-- To switch it off:  drop trigger birr_collect_credit on public.messages;

create extension if not exists pgcrypto with schema extensions;

create or replace function public.birr_collect_credit() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  url       constant text := 'https://YOUR-BIRR-COLLECT/ingest/finco';
  only_user constant uuid := '00000000-0000-0000-0000-000000000000';
  secret text;
  body   jsonb;
  t      text := floor(extract(epoch from clock_timestamp()))::bigint::text;
begin
  -- Only money coming in ever leaves this database.
  if new.user_id <> only_user or new.deleted <> 0
     or (new.parsed::jsonb ->> 'kind') not in ('transfer_in', 'credit', 'deposit') then
    return null;
  end if;
  -- Balances and your own account number stay here too.
  body := jsonb_build_object('type', tg_op, 'table', 'messages', 'record', jsonb_build_object(
    'user_id', new.user_id, 'id', new.id, 'deleted', new.deleted,
    'parsed', (new.parsed::jsonb) - 'balance' - 'account' - 'outstanding' - 'fee'));
  select decrypted_secret into secret from vault.decrypted_secrets where name = 'birr_collect_webhook_secret';
  if secret is null then
    return null;
  end if;
  -- pg_net sends body::text, so that exact text is what gets signed.
  perform net.http_post(
    url := url, body := body, timeout_milliseconds := 5000,
    headers := jsonb_build_object('Content-Type', 'application/json', 'X-Birr-Signature',
      't=' || t || ',v1=' || encode(extensions.hmac(convert_to(t || '.' || body::text, 'UTF8'), convert_to(secret, 'UTF8'), 'sha256'), 'hex')));
  return null;
exception when others then
  -- Finco's sync must never fail because of Birr Collect.
  raise warning 'birr_collect_credit: %', sqlerrm;
  return null;
end $$;

-- UPDATE too: Finco adds the payer's name after looking up the online receipt.
drop trigger if exists birr_collect_credit on public.messages;
create trigger birr_collect_credit after insert or update of parsed on public.messages
  for each row execute function public.birr_collect_credit();
