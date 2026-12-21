"""The scheduler's work. Safe to run as often as you like: every job notes
what it has done. Cloud Scheduler (later) or `python -m birr.tick` calls it."""

import logging
from datetime import timedelta
from uuid import UUID

from . import agent, forecast, ladder, ledger, outbox, payments, promises, risk
from .audit import Run
from .clock import in_quiet_hours
from .money import fmt

log = logging.getLogger("birr.tick")


def tick(app) -> dict:
    with app.db.tx() as c:
        ids = [next(iter(r.values())) for r in c.q("select all_businesses()")]
    out = {}
    for b in ids:
        done = {}
        for name, job in (("links", payments.check_links), ("mail", _mail), ("promises", _promises), ("risk", _risk), ("reminders", _reminders),
                          ("brief", _brief), ("sent", outbox.flush)):
            try:
                done[name] = job(app, b)
            except Exception:  # one failing job must not stop the others
                log.exception("%s failed", name)
                done[name] = "failed"
        out[str(b)] = done
    return out


def _once_a_day(c, job: str, day) -> bool:
    return bool(c.run("insert into job_runs (business_id, job, ran_on) values (%s,%s,%s) on conflict do nothing", c.business_id, job, day))


def _mail(app, b: UUID) -> int:
    """Replies by email, from addresses that belong to a customer. Everything else is left alone."""
    n = 0
    for m in app.mailer.unread():
        with app.db.tx(b) as c:
            who = c.q("select id from customers where lower(email) = %s", m.sender)
            if len(who) != 1 or not m.text or not c.run("insert into owner_flags (business_id, key) values (%s,%s) on conflict do nothing", b, f"mail:{m.id}"):
                continue
        agent.on_customer_message(app, b, who[0]["id"], m.text, "email")
        n += 1
    return n


def _promises(app, b: UUID) -> int:
    with app.db.tx(b) as c:
        return promises.check_due(app, c)


def _risk(app, b: UUID) -> bool:
    with app.db.tx(b) as c:
        if not _once_a_day(c, "risk", app.clock.today()):
            return False
        risk.refresh(app, c)
        return True


def due_reminders(app, c) -> list[dict]:
    """At most one per customer per day: the item that is most overdue."""
    today = app.clock.today()
    policy = c.one("select * from policy")
    people = {u["id"]: u for u in c.q("select * from customers")}
    paused = {r["invoice_id"] for r in c.q("select invoice_id from promises where status = 'open'")}
    invoices = {r["id"]: r for r in c.q("select id, disputed_at, ladder_bump from invoices where status = 'open'")}
    bumps = {r["id"]: r["ladder_bump"] for r in c.q("select id, ladder_bump from installments")}
    sent: dict = {}
    for r in c.q("select item_id, step from reminder_steps"):
        sent.setdefault(r["item_id"], set()).add(r["step"])
    out, taken = [], set()
    for i in ledger.open_items(c):  # oldest due first
        u, inv = people[i.customer_id], invoices[i.invoice_id]
        rules = policy["ladders"]["installment" if i.installment_id else u["risk_band"]]
        late = (today - i.due_date).days
        if inv["disputed_at"] or i.invoice_id in paused:
            continue
        flag = rules.get("owner_flag_at")
        if flag is not None and late >= flag:
            _flag(app, c, i, u, late)
        if u["opted_out"] or not (u["telegram_chat_id"] or u["email"]) or i.customer_id in taken or outbox.spoke_today(c, i.customer_id, today):
            continue
        bump = bumps[i.installment_id] if i.installment_id else inv["ladder_bump"]
        step = ladder.due_step(rules, late, sent.get(i.id, set()), bump)
        if step is not None:
            taken.add(i.customer_id)
            out.append({"item": i, "step": step, "tone": rules["tone"], "last": ladder.is_final(rules, step), "late": late})
    return out


def _flag(app, c, i, u, late: int) -> None:
    if c.run("insert into owner_flags (business_id, key) values (%s,%s) on conflict do nothing", c.business_id, f"late:{i.id}"):
        phone = f" ({u['phone']})" if u["phone"] else ""
        outbox.to_owner(app, c, f"{u['name']}{phone} is {late} days late with {fmt(i.balance)} birr on {i.code}. A call may help.", kind="call_request")
        Run("tick:reminders").log(c, "ask_owner_to_call", {"code": i.code, "days_late": late}, {}, customer_id=u["id"], invoice_id=i.invoice_id)


def _reminders(app, b: UUID) -> int:
    with app.db.tx(b) as c:
        p = c.one("select quiet_start, quiet_end from policy")
        if in_quiet_hours(app.clock.now(), p["quiet_start"], p["quiet_end"]):
            return 0
        due = due_reminders(app, c)
    for r in due:
        i = r["item"]
        with app.db.tx(b) as c:  # claimed first, so two ticks at once can't both send
            if not c.run("""insert into reminder_steps (business_id, item_id, step, sent_on, customer_id) values (%s,%s,%s,%s,%s)
                            on conflict do nothing""", b, i.id, r["step"], app.clock.today(), i.customer_id):
                continue
        event = {"type": "reminder_due", "code": i.code, "installment": i.seq, "days_late": r["late"], "tone": r["tone"], "last": r["last"], "item_id": str(i.id)}
        s, _ = agent.run(app, b, event, i.customer_id)
        if not s.state.get("reminded"):  # the model didn't: timing belongs to code, so it goes out anyway
            from .tools import execute
            with app.db.tx(b) as c:
                execute(s, c, "send_reminder", {"invoice_code": i.code})
    return len(due)


def brief(app, c) -> str:
    today = app.clock.today()
    since = app.clock.now() - timedelta(days=1)
    got = c.q("""select e.amount, u.name from payment_events e join customers u on u.id = e.customer_id
                 where e.status = 'applied' and e.created_at > %s order by e.occurred_at""", since)
    items = ledger.open_items(c)
    who = {u["id"]: u["name"] for u in c.q("select id, name from customers")}
    late = [i for i in items if i.due_date < today]
    lines = [f"Brief for {today:%d %b}", f"Owed to you: {fmt(sum(i.balance for i in items))} birr, {fmt(sum(i.balance for i in late))} of it overdue."]
    if got:
        lines.append(f"Came in: {fmt(sum(g['amount'] for g in got))} birr (" + ", ".join(f"{g['name']} {fmt(g['amount'])}" for g in got[:5]) + ")")
    if due := [i for i in items if i.due_date == today]:
        lines.append("Due today: " + ", ".join(f"{who[i.customer_id]} {fmt(i.balance)}" for i in due[:5]))
    if pr := c.q("""select p.amount, u.name from promises p join customers u on u.id = p.customer_id where p.status = 'open' and p.promised_on = %s""", today):
        lines.append("Promised today: " + ", ".join(f"{p['name']} {fmt(p['amount'])}" for p in pr[:5]))
    waiting = c.val("select (select count(*) from match_reviews where status = 'open') + (select count(*) from approvals where status = 'pending')")
    if waiting:
        lines.append(f"Waiting for your answer: {waiting}")
    week = forecast.compute(app, c)["weeks"][0]
    lines.append(f"Expected in the next 7 days: {fmt(week['expected'] // 100 * 100)} birr (at least {fmt(week['low'] // 100 * 100)}).")
    return "\n".join(lines)


def _brief(app, b: UUID) -> bool:
    with app.db.tx(b) as c:
        now, p = app.clock.now(), c.one("select quiet_start, quiet_end from policy")
        if in_quiet_hours(now, p["quiet_start"], p["quiet_end"]) or not _once_a_day(c, "brief", now.date()):
            return False
        outbox.to_owner(app, c, brief(app, c), kind="brief")
        return True


if __name__ == "__main__":
    import json
    from .app import App
    from .config import Settings
    print(json.dumps(tick(App.build(Settings.from_env())), indent=2))
