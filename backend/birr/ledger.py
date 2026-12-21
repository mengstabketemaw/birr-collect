"""Applying payments to what customers owe. The database keeps the balances;
this decides which open items a payment covers.

Same rule as Finco's settle.rs: items in order, each taking at most what is
still open on it. The order here is the invoice the payer named (if any), then
oldest due first. What's left stays on the event as customer credit.
"""

from dataclasses import dataclass
from datetime import date
from uuid import UUID


class LedgerError(Exception):
    pass


@dataclass
class Item:
    """Something that can be paid: an invoice, or one installment of its plan."""
    invoice_id: UUID
    installment_id: UUID | None
    customer_id: UUID
    code: str
    amount: int
    balance: int
    due_date: date
    seq: int | None = None

    @property
    def id(self) -> UUID:
        return self.installment_id or self.invoice_id


def open_items(c, customer_id: UUID | None = None, *, lock: bool = False) -> list[Item]:
    """Open invoices, with a planned invoice replaced by its installments. Oldest due first."""
    where = "and i.customer_id = %s" if customer_id else ""
    args = [customer_id] if customer_id else []
    if lock:
        c.q(f"select id from invoices i where status = 'open' {where} order by id for update", *args)
    rows = c.q(
        f"""select i.id as invoice_id, n.id as installment_id, i.customer_id, i.code, n.seq,
                   coalesce(n.amount, i.amount) as amount, coalesce(n.balance, i.balance) as balance,
                   coalesce(n.due_date, i.due_date) as due_date
            from invoices i
            left join payment_plans p on p.invoice_id = i.id and p.status = 'active'
            left join installments n on n.plan_id = p.id
            where i.status = 'open' and coalesce(n.balance, i.balance) > 0 {where}
            order by due_date, i.code, n.seq""", *args)
    return [Item(**r) for r in rows]


def share_out(amount: int, items: list[Item], first_invoice: UUID | None = None) -> tuple[list[tuple[Item, int]], int]:
    """Split a payment over items. Returns the shares and what is left over."""
    ordered = sorted(items, key=lambda i: (i.invoice_id != first_invoice, i.due_date, i.code, i.seq or 0))
    shares, left = [], amount
    for item in ordered:
        give = min(left, item.balance)
        if give > 0:
            shares.append((item, give))
            left -= give
    return shares, left


def allocate(c, event_id: UUID, customer_id: UUID, first_invoice: UUID | None = None) -> dict:
    """Give a payment event to a customer and spread it over their open items."""
    event = c.one("select * from payment_events where id = %s for update", event_id)
    if event is None:
        raise LedgerError("no such payment")
    if event["status"] == "applied" and event["customer_id"] != customer_id:
        raise LedgerError("payment already belongs to another customer")
    items = open_items(c, customer_id, lock=True)
    c.run("update payment_events set customer_id = %s, status = 'applied' where id = %s", customer_id, event_id)
    shares, left = share_out(event["amount"] - event["allocated"], items, first_invoice)
    for item, give in shares:
        c.run("""insert into allocations (business_id, payment_event_id, invoice_id, installment_id, amount)
                 values (%s,%s,%s,%s,%s)""", c.business_id, event_id, item.invoice_id, item.installment_id, give)
    touched = list(dict.fromkeys(i.invoice_id for i, _ in shares))
    _after_change(c, touched)
    paid = c.q("select id, code from invoices where id = any(%s) and status = 'paid'", touched)
    return {
        "allocations": [{"code": i.code, "installment": i.seq, "amount": g} for i, g in shares],
        "paid_invoices": [p["code"] for p in paid],
        "paid_invoice_ids": [str(p["id"]) for p in paid],
        "credit": left,
    }


def undo(c, event_id: UUID) -> dict:
    """Take a payment back off everything it paid. Invoices reopen by themselves."""
    event = c.one("select * from payment_events where id = %s for update", event_id)
    if event is None or event["status"] != "applied":
        raise LedgerError("only an applied payment can be undone")
    rows = c.q("""update allocations set undone_at = app_now() where payment_event_id = %s and undone_at is null
                  returning invoice_id, amount""", event_id)
    c.run("update payment_events set status = 'undone', customer_id = null where id = %s", event_id)
    invoices = list({r["invoice_id"] for r in rows})
    c.run("update payment_plans set status = 'active' where invoice_id = any(%s) and status = 'completed'", invoices)
    # What was learned from this payment was learned from a mistake.
    c.run("delete from customer_aliases where learned_from = %s", event_id)
    return {"customer_id": event["customer_id"], "invoice_ids": invoices, "amount": sum(r["amount"] for r in rows)}


def customer_credit(c, customer_id: UUID) -> int:
    return int(c.val("""select coalesce(sum(amount - allocated), 0) from payment_events
                        where customer_id = %s and status = 'applied'""", customer_id))


def adjust(c, invoice_id: UUID, amount: int, approval_id: UUID, reason: str | None) -> None:
    """Record an approved discount. On a planned invoice it comes off the last installments."""
    inv = c.one("select * from invoices where id = %s for update", invoice_id)
    if inv is None or inv["status"] != "open" or amount > inv["balance"]:
        raise LedgerError("the discount is more than what is still owed")
    c.run("""insert into invoice_adjustments (business_id, invoice_id, amount, approval_id, reason)
             values (%s,%s,%s,%s,%s)""", c.business_id, invoice_id, amount, approval_id, reason)
    left = amount
    for n in c.q("""select n.* from installments n join payment_plans p on p.id = n.plan_id
                    where p.invoice_id = %s and p.status = 'active' order by n.seq desc""", invoice_id):
        take = min(left, n["balance"])
        if take:
            c.run("update installments set amount = amount - %s where id = %s", take, n["id"])
            left -= take
    _after_change(c, [invoice_id])


def _after_change(c, invoice_ids: list[UUID]) -> None:
    """Close finished plans and retire links whose amount is no longer what is owed."""
    c.run("""update payment_plans p set status = 'completed' from invoices i
             where i.id = p.invoice_id and i.id = any(%s) and i.status = 'paid' and p.status = 'active'""", invoice_ids)
    c.run("""update payment_links l set status = 'cancelled'
             from invoices i left join installments n on n.invoice_id = i.id
             where l.invoice_id = i.id and l.installment_id is not distinct from n.id
               and i.id = any(%s) and l.status = 'active' and l.amount <> coalesce(n.balance, i.balance)""", invoice_ids)
