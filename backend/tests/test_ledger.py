"""The money rules, and that the database itself holds them."""

from datetime import date

import psycopg
import pytest

from birr import ledger
from birr.clock import ADDIS, at


def pay(w, cid, birr, first=None):
    with w.tx() as c:
        e = c.val("insert into payment_events (business_id, source, external_id, amount, occurred_at, raw_fields) values (%s,'finco',gen_random_uuid()::text,%s,%s,'{}') returning id",
                  w.b, birr * 100, w.app.clock.now())
        return e, ledger.allocate(c, e, cid, first)


def test_oldest_first_and_leftover_becomes_credit(w):
    u = w.customer()
    new, old = w.invoice(u, 1000, "2026-12-30"), w.invoice(u, 500, "2026-12-10")
    _, r = pay(w, u, 700)
    assert [(a["code"], a["amount"]) for a in r["allocations"]] == [(old, 50000), (new, 20000)]
    assert w.inv(old)["status"] == "paid" and w.inv(new)["balance"] == 80000
    _, r = pay(w, u, 1000)
    assert r["credit"] == 20000 and r["paid_invoices"] == [new]
    with w.tx() as c:
        assert ledger.customer_credit(c, u) == 20000


def test_named_invoice_goes_first(w):
    u = w.customer()
    new, old = w.invoice(u, 1000, "2026-12-30"), w.invoice(u, 500, "2026-12-10")
    _, r = pay(w, u, 1200, w.inv(new)["id"])
    assert [(a["code"], a["amount"]) for a in r["allocations"]] == [(new, 100000), (old, 20000)]


def test_undo_reopens_everything_and_happens_once(w):
    u = w.customer()
    a, b = w.invoice(u, 500, "2026-12-10"), w.invoice(u, 1000)
    e, _ = pay(w, u, 900)
    with w.tx() as c:
        ledger.undo(c, e)
    assert w.inv(a)["balance"] == 50000 and w.inv(b)["balance"] == 100000 and w.inv(a)["status"] == "open"
    with pytest.raises(ledger.LedgerError), w.tx() as c:
        ledger.undo(c, e)


@pytest.mark.parametrize("sql", [
    "insert into allocations (business_id, payment_event_id, invoice_id, amount) select business_id, id, (select id from invoices limit 1), 1 from payment_events",  # more than the payment
    "delete from allocations",
    "update allocations set amount = 1",
    "update invoices set amount = 100",  # below what was already paid
    "update payment_events set amount = 1",
    "update agent_actions set tool = 'x'",
    "delete from agent_actions",
    "insert into payment_plans (business_id, invoice_id, approval_id) select business_id, id, gen_random_uuid() from invoices",
    "insert into customers (business_id, name) values (gen_random_uuid(), 'other tenant')",
])
def test_database_refuses(w, sql):
    u = w.customer()
    w.invoice(u, 500)
    pay(w, u, 400)
    with pytest.raises(psycopg.Error), w.tx() as c:
        c.run(sql)


def test_balance_cannot_be_written_by_hand(w):
    code = w.invoice(w.customer(), 500)
    with w.tx() as c:
        c.run("update invoices set balance = 0, status = 'paid'")
    assert (w.inv(code)["balance"], w.inv(code)["status"]) == (50000, "open")


def test_a_plan_cannot_exist_without_the_owners_yes(w):
    u = w.customer()
    w.invoice(u, 500)
    with pytest.raises(psycopg.Error, match="approved proposal"), w.tx() as c:
        a = c.val("insert into approvals (business_id, kind, customer_id, payload) values (%s,'payment_plan',%s,'{}') returning id", w.b, u)
        c.run("insert into payment_plans (business_id, invoice_id, approval_id) select business_id, id, %s from invoices", a)


def test_other_businesses_are_invisible(w):
    w.invoice(w.customer(), 500)
    from uuid import uuid4
    with w.app.db.tx(uuid4()) as c:
        assert c.q("select * from invoices") == [] and c.q("select * from customers") == []
    with w.app.db.tx() as c:
        assert c.q("select * from invoices") == []


def test_records_follow_a_frozen_clock_in_order(w):
    w.app.clock.set(at(date(2027, 1, 5), 11))
    with w.tx() as c:
        first = c.val("select app_now()")
    with w.tx() as c:
        second = c.val("select app_now()")
    assert first < second
    assert first.astimezone(ADDIS).date() == date(2027, 1, 5)
    w.app.clock.set(None)
    with w.tx() as c:
        assert c.val("select app_now() = now()")
