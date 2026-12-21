"""Finco's side of the link: the trigger's SQL, run for real against stand-ins
for Supabase's auth, vault and pg_net, and delivered to the real endpoint."""

import json
from pathlib import Path

import psycopg

SQL = Path(__file__).resolve().parents[2] / "db" / "finco" / "birr_collect_webhook.sql"
USER = "22222222-2222-4222-8222-222222222222"
STANDINS = """
create schema extensions; create schema vault; create schema net;
create table vault.decrypted_secrets (name text, decrypted_secret text);
create table net.sent (n serial, url text, headers jsonb, body text);
create function net.http_post(url text, body jsonb default '{}', params jsonb default '{}', headers jsonb default '{}', timeout_milliseconds int default 1000)
  returns bigint language sql as $$ insert into net.sent (url, headers, body) values (url, headers, body::text) returning n $$;
create table public.messages (user_id uuid, id text, received_at bigint, parsed text, updated_at bigint, deleted int default 0, primary key (user_id, id));
"""


def test_trigger_signs_what_the_api_verifies(w):
    u = w.customer("ሃና በቀለ")
    code = w.invoice(u, 900)
    row = {"rule_id": "telebirr.transfer_in.bank", "source": "telebirr", "kind": "transfer_in", "amount": 90000, "fee": 0, "balance": 555, "outstanding": None, "account": "****4321",
           "counterparty": "Zemen Bank", "counterparty_account": None, "reference": "DJN2", "description": None, "target_number": None, "occurred_at": "2026-12-21T09:00:00+03:00"}
    with psycopg.connect(w.admin_url) as c:
        c.execute(STANDINS)
        c.execute(SQL.read_text().replace("00000000-0000-0000-0000-000000000000", USER))
        put = lambda id, r, user=USER: c.execute(  # noqa: E731
            "insert into public.messages values (%s,%s,1,%s,1) on conflict (user_id, id) do update set parsed = excluded.parsed", [user, id, json.dumps(r, ensure_ascii=False)])
        put("m0", row)
        assert c.execute("select count(*) from net.sent").fetchone()[0] == 0, "no secret, nothing sent, and the sync still works"
        c.execute("insert into vault.decrypted_secrets values ('birr_collect_webhook_secret', %s)", [w.app.settings.finco_webhook_secret])
        put("m1", {**row, "kind": "debit"})
        put("m2", row, "44444444-4444-4444-8444-444444444444")
        put("m3", row)
        put("m3", {**row, "counterparty": "ሃና በቀለ ግርማ", "description": "Zemen Bank"})  # the receipt was looked up
        sent = c.execute("select headers, body from net.sent order by n").fetchall()
    assert len(sent) == 2 and "4321" not in sent[0][1] and "555" not in sent[0][1]
    # pg_net delivers later, so sign times are real; the app checks them against the real clock.
    results = [w.http.post("/ingest/finco", content=b.encode(), headers=h).json()["result"] for h, b in sent]
    assert results == ["review", "applied"] and w.inv(code)["status"] == "paid"
