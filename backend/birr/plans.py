"""Payment plans: drafted inside the owner's policy, real only once approved."""

import re
from datetime import date, timedelta
from uuid import UUID

from . import ledger, links, messages, nlu, outbox
from .audit import Run
from .money import fmt
from .nlu import Part


class PlanRefused(Exception):
    pass


def limits(c, balance: int, today: date) -> tuple[int, date]:
    """Smallest first payment (whole birr) and last allowed day."""
    p = c.one("select * from policy")
    first = min(balance, -(-balance * p["min_first_percent"] // 10000) * 100)
    return first, today + timedelta(days=p["max_term_days"])


def check(c, parts: list[Part], balance: int, today: date) -> None:
    p = c.one("select * from policy")
    first, last_day = limits(c, balance, today)
    if not 2 <= len(parts) <= p["max_installments"]:
        raise PlanRefused(f"a plan has 2 to {p['max_installments']} payments")
    _shape(parts, balance, today)
    if parts[0].amount < first:
        raise PlanRefused(f"the first payment must be at least {fmt(first)} birr")
    if parts[-1].due > last_day:
        raise PlanRefused(f"the plan must finish by {last_day}")


def _shape(parts: list[Part], balance: int, today: date) -> None:
    if sum(p.amount for p in parts) != balance or any(p.amount <= 0 for p in parts):
        raise PlanRefused(f"the payments must add up to {fmt(balance)} birr")
    if parts[0].due < today or any(a.due >= b.due for a, b in zip(parts, parts[1:])):
        raise PlanRefused("the dates must run forward from today")


def _lines(parts: list[dict]) -> str:
    return "\n".join(f"{n}) {fmt(p['amount'])} birr by {messages.day(date.fromisoformat(p['due']), 'en')}" for n, p in enumerate(parts, 1))


def _buttons(approval_id) -> list:
    return [[["Approve", f"ap:{approval_id}:yes"], ["Edit", f"ap:{approval_id}:edit"], ["Decline", f"ap:{approval_id}:no"]]]


def propose(app, c, run: Run, customer_id: UUID, invoice_id: UUID, parts: list[Part]) -> UUID:
    """Draft a plan and ask the owner. The customer sees nothing yet."""
    inv = c.one("select i.*, u.name, u.risk_band, u.risk_reasons from invoices i join customers u on u.id = i.customer_id where i.id = %s for update of i", invoice_id)
    if inv is None or inv["customer_id"] != customer_id or inv["status"] != "open":
        raise PlanRefused("not an open invoice of this customer")
    if c.one("select 1 from payment_plans where invoice_id = %s and status = 'active'", invoice_id):
        raise PlanRefused("this invoice already has a plan; the owner must change it")
    check(c, parts, inv["balance"], app.clock.today())
    c.run("""update approvals set status = 'superseded', decided_at = %s where kind = 'payment_plan' and status = 'pending'
             and payload->>'invoice_id' = %s""", app.clock.now(), str(invoice_id))
    payload = {"invoice_id": str(invoice_id), "code": inv["code"],
               "installments": [{"amount": p.amount, "due": p.due.isoformat()} for p in parts]}
    aid = c.val("insert into approvals (business_id, kind, customer_id, payload) values (%s,'payment_plan',%s,%s) returning id",
                c.business_id, customer_id, payload)
    why = "; ".join(inv["risk_reasons"][:2])
    outbox.to_owner(app, c, f"{inv['name']} asks to pay {inv['code']} ({fmt(inv['balance'])} birr) in parts:\n{_lines(payload['installments'])}\n"
                            f"Risk: {inv['risk_band']}{f' ({why})' if why else ''}", _buttons(aid), kind="approval")
    return aid


def approve(app, c, run: Run, a: dict) -> str:
    """Create the plan and send it with a link per installment. `a` is locked and pending."""
    invoice_id = UUID(a["payload"]["invoice_id"])
    parts = [Part(p["amount"], date.fromisoformat(p["due"])) for p in a["payload"]["installments"]]
    inv = c.one("select * from invoices where id = %s for update", invoice_id)
    try:
        if inv["status"] != "open":
            raise PlanRefused("the invoice is no longer open")
        _shape(parts, inv["balance"], app.clock.today())
    except PlanRefused as e:
        return f"This plan no longer fits: {e}. Tap Edit to change it, or Decline."
    c.run("update approvals set status = 'approved', decided_at = %s where id = %s", app.clock.now(), a["id"])
    plan_id = c.val("insert into payment_plans (business_id, invoice_id, approval_id) values (%s,%s,%s) returning id",
                    c.business_id, invoice_id, a["id"])
    for n, p in enumerate(parts, 1):
        c.run("insert into installments (business_id, plan_id, invoice_id, seq, amount, due_date) values (%s,%s,%s,%s,%s,%s)",
              c.business_id, plan_id, invoice_id, n, p.amount, p.due)
    # The plan replaces the single link and any promise on the whole amount.
    c.run("update payment_links set status = 'cancelled' where invoice_id = %s and installment_id is null and status = 'active'", invoice_id)
    c.run("update promises set status = 'replaced', checked_at = %s where invoice_id = %s and status = 'open'", app.clock.now(), invoice_id)
    u = c.one("select * from customers where id = %s", a["customer_id"])
    lang = u["language"]
    lines = [messages.text("plan.offer", lang, name=u["contact_name"] or u["name"], code=inv["code"])]
    for i in ledger.open_items(c, u["id"]):
        if i.invoice_id == invoice_id:
            lines += [messages.text("plan.item", lang, n=i.seq, amount=i.balance, due=i.due_date), links.for_item(app, c, i)]
    outbox.to_customer(app, c, u["id"], "\n".join(lines), kind="plan", invoice_id=invoice_id)
    run.log(c, "approve_plan", a["payload"], {"plan_id": str(plan_id)}, customer_id=u["id"], invoice_id=invoice_id, approval_id=a["id"])
    return "Approved. The customer is getting the plan with a link for each payment."


def decline(app, c, run: Run, a: dict) -> str:
    c.run("update approvals set status = 'declined', decided_at = %s where id = %s", app.clock.now(), a["id"])
    u = c.one("select * from customers where id = %s", a["customer_id"])
    msg = messages.text("plan.declined", u["language"], name=u["contact_name"] or u["name"], code=a["payload"]["code"])
    outbox.to_customer(app, c, u["id"], msg, kind="plan", invoice_id=UUID(a["payload"]["invoice_id"]))
    run.log(c, "decline_plan", a["payload"], {}, customer_id=u["id"], approval_id=a["id"], invoice_id=UUID(a["payload"]["invoice_id"]))
    return "Declined. The customer was told."


def edit(app, c, run: Run, a: dict, text: str) -> str:
    """The owner typed new terms: '3000 25/12, 7000 5/1'. The owner may go beyond policy, not beyond the balance."""
    today = app.clock.today()
    balance = c.val("select balance from invoices where id = %s", UUID(a["payload"]["invoice_id"]))
    parts = []
    for line in [x for x in re.split(r"[;\n]|,\s+(?=\S+\s)", text) if x.strip()]:
        left = balance - sum(p.amount for p in parts)
        named, day = nlu.amounts(line, balance, today), nlu.resolve_date(line, today)
        amount = named[0] if len(set(named)) == 1 else left if re.search(nlu._REST, nlu.normalize(line)) else None
        if amount is None or day is None:
            return f"I couldn't read “{line.strip()}”. Write each payment as amount and date, like: 3000 25/12, 7000 5/1"
        parts.append(Part(amount, day))
    try:
        if not parts:
            raise PlanRefused("no payments given")
        _shape(parts, balance, today)
    except PlanRefused as e:
        return f"That doesn't work: {e}. Please send the payments again."
    payload = {**a["payload"], "installments": [{"amount": p.amount, "due": p.due.isoformat()} for p in parts], "edited_by_owner": True}
    c.run("update approvals set payload = %s where id = %s", payload, a["id"])
    run.log(c, "edit_plan", {"text": text}, payload, customer_id=a["customer_id"], approval_id=a["id"])
    outbox.to_owner(app, c, f"New plan for {payload['code']}:\n{_lines(payload['installments'])}", _buttons(a["id"]), kind="approval")
    return ""
