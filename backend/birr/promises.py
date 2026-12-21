"""Promises to pay, and whether they were kept. Checked at 17:00 Addis on the
promised day. Dates and amounts have been worked out in code before this."""

from datetime import date, timedelta
from uuid import UUID

from . import ledger, outbox
from .audit import Run
from .clock import at
from .money import fmt

CHECK_HOUR = 17


class Refused(Exception):
    """The promise is outside the owner's policy."""


def record(app, c, run: Run, customer_id: UUID, amount: int | None, day: date, invoice_id: UUID | None = None) -> list[dict]:
    """Save a promise. An amount above one invoice is spread over the next ones, oldest first."""
    today = app.clock.today()
    policy = c.one("select * from policy")
    if day < today:
        raise Refused("the date is in the past")
    if day > today + timedelta(days=policy["max_promise_days"]):
        raise Refused(f"the date is more than {policy['max_promise_days']} days away; the owner must agree to that")
    if day == today and app.clock.now() >= at(today, CHECK_HOUR):
        raise Refused("today's 17:00 check has passed; ask for another day")
    items = ledger.open_items(c, customer_id, lock=True)
    if not items:
        raise Refused("nothing is owed")
    items.sort(key=lambda i: i.invoice_id != invoice_id)
    per_invoice: dict = {}
    for i in items:
        per_invoice.setdefault(i.invoice_id, []).append(i)
    left = amount if amount is not None else items[0].balance
    if left <= 0 or left > sum(i.balance for i in items):
        raise Refused("the amount is more than what is owed")
    saved = []
    for inv, its in per_invoice.items():
        give = min(left, sum(i.balance for i in its))
        if give <= 0:
            break
        # Moving a promise again and again is not a promise.
        moved = c.val("""select count(*) from promises where invoice_id = %s and status in ('replaced', 'broken')
                         and created_at > %s""", inv, app.clock.now() - timedelta(days=30))
        if moved >= 3:
            raise Refused("this invoice's promise was already moved or broken three times this month; the owner must agree")
        c.run("update promises set status = 'replaced', checked_at = %s where invoice_id = %s and status = 'open'", app.clock.now(), inv)
        c.run("""insert into promises (business_id, customer_id, invoice_id, amount, promised_on, created_at) values (%s,%s,%s,%s,%s,%s)""",
              c.business_id, customer_id, inv, give, day, app.clock.now())
        saved.append({"code": its[0].code, "invoice_id": str(inv), "amount": give, "date": day.isoformat()})
        left -= give
    return saved


def _paid_since(c, p: dict) -> int:
    """What came in for this invoice from the promise until 17:00 on its day."""
    return int(c.val("""select coalesce(sum(a.amount), 0) from allocations a join payment_events e on e.id = a.payment_event_id
                        where a.invoice_id = %s and a.undone_at is null and e.occurred_at >= %s and e.occurred_at <= %s""",
                     p["invoice_id"], p["created_at"] - timedelta(minutes=5), at(p["promised_on"], CHECK_HOUR)))


def _verdict(paid: int, promised: int) -> str:
    return "kept" if paid >= promised else "partly_kept" if paid > 0 else "broken"


def check_due(app, c) -> int:
    """Settle every promise whose 17:00 has passed."""
    now = app.clock.now()
    due = [p for p in c.q("""select p.*, i.code, i.status as invoice_status, i.disputed_at, u.name from promises p
                             join invoices i on i.id = p.invoice_id join customers u on u.id = p.customer_id
                             where p.status = 'open' and p.promised_on <= %s for update of p""", now.date())
           if now >= at(p["promised_on"], CHECK_HOUR)]
    run = Run("tick:promise_check")
    for p in due:
        paid = _paid_since(c, p)
        status = _verdict(paid, p["amount"])
        c.run("update promises set status = %s, paid_amount = %s, checked_at = %s where id = %s", status, paid, now, p["id"])
        run.log(c, "check_promise", {"code": p["code"], "promised": p["amount"], "date": p["promised_on"].isoformat()},
                {"paid": paid, "status": status}, customer_id=p["customer_id"], invoice_id=p["invoice_id"])
        if status == "broken" and p["invoice_status"] == "open":
            c.run("update invoices set ladder_bump = ladder_bump + 1 where id = %s", p["invoice_id"])
            c.run("""update installments set ladder_bump = ladder_bump + 1 where id = (select n.id from installments n
                     join payment_plans l on l.id = n.plan_id where l.invoice_id = %s and l.status = 'active' and n.balance > 0
                     order by n.seq limit 1)""", p["invoice_id"])
            broken = c.val("select count(*) from promises where customer_id = %s and status = 'broken' and promised_on > %s",
                           p["customer_id"], now.date() - timedelta(days=30))
            if broken >= 2:
                outbox.to_owner(app, c, f"{p['name']} broke {broken} promises in 30 days. The latest was {fmt(p['amount'])} birr "
                                        f"for {p['code']}. Please call them.", kind="call_request")
                run.log(c, "ask_owner_to_call", {"broken_30d": broken}, {}, customer_id=p["customer_id"], invoice_id=p["invoice_id"])
    return len(due)


def recheck(app, c, invoice_ids: list[UUID]) -> None:
    """A payment that arrived late, or was undone, can change a settled verdict."""
    for p in c.q("""select * from promises where invoice_id = any(%s) and status in ('kept','partly_kept','broken')
                    and promised_on > %s for update""", invoice_ids, app.clock.today() - timedelta(days=30)):
        paid = _paid_since(c, p)
        status = _verdict(paid, p["amount"])
        if status != p["status"]:
            c.run("update promises set status = %s, paid_amount = %s where id = %s", status, paid, p["id"])
            step = (status == "broken") - (p["status"] == "broken")
            c.run("update invoices set ladder_bump = greatest(0, ladder_bump + %s) where id = %s", step, p["invoice_id"])
