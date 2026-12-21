"""Sending messages. A customer message is written to `interactions` as
'queued' together with the change that caused it, then sent. It waits there
through quiet hours, and is checked against the ledger again before it goes."""

from uuid import UUID

from psycopg.types.json import Jsonb

from . import facts
from .clock import in_quiet_hours


class Blocked(Exception):
    """The text disagrees with the ledger."""


def to_customer(app, c, customer_id: UUID, text: str, *, kind: str, invoice_id: UUID | None = None,
                only_invoice: UUID | None = None, extra: dict | None = None) -> UUID | None:
    """Queue a message after checking it. Returns None if the customer can't or won't be messaged."""
    cust = c.one("select * from customers where id = %s", customer_id)
    channel = "telegram" if cust["telegram_chat_id"] else "email" if cust["email"] else None
    if channel is None or (cust["opted_out"] and kind != "stopped"):
        return None
    f = facts.for_customer(c, customer_id, app.clock.today(), only_invoice)
    facts.allow(f, extra or {})
    if bad := facts.problems(text, f):
        raise Blocked("; ".join(bad))
    return c.val("""insert into interactions (business_id, customer_id, direction, channel, text, language, kind, invoice_id, status, extra_facts)
                    values (%s,%s,'out',%s,%s,%s,%s,%s,'queued',%s) returning id""",
                 c.business_id, customer_id, channel, text, cust["language"], kind, invoice_id, extra or {})


def to_owner(app, c, text: str, buttons: list | None = None, *, kind: str = "owner_notice", customer_id: UUID | None = None) -> None:
    c.run("""insert into interactions (business_id, customer_id, direction, channel, text, buttons, kind, status)
             values (%s, null, 'out', 'telegram', %s, %s, %s, 'queued')""", c.business_id, text, Jsonb(buttons) if buttons else None, kind)


# A reply to STOP is the one message sent at any hour, and unchecked: it has no figures.
_ANY_TIME = {"stopped"}


def flush(app, business_id: UUID) -> int:
    """Send what may be sent now. Each message is its own transaction."""
    sent = 0
    with app.db.tx(business_id) as c:
        ids = [r["id"] for r in c.q("select id from interactions where status = 'queued' order by created_at, id")]
    for i in ids:
        with app.db.tx(business_id) as c:
            sent += _send_one(app, c, i)
    return sent


def _send_one(app, c, interaction_id: UUID) -> bool:
    m = c.one("""select m.*, u.telegram_chat_id, u.email, u.opted_out, b.owner_chat_id, b.name as business
                 from interactions m join businesses b on b.id = m.business_id
                 left join customers u on u.id = m.customer_id
                 where m.id = %s and m.status = 'queued' for update of m skip locked""", interaction_id)
    if m is None:
        return False

    def close(status: str, reason: str | None = None) -> bool:
        c.run("update interactions set status = %s, status_reason = %s, sent_at = %s where id = %s",
              status, reason, app.clock.now() if status == "sent" else None, m["id"])
        return status == "sent"

    if m["customer_id"]:
        p = c.one("select quiet_start, quiet_end from policy")
        if m["kind"] not in _ANY_TIME:
            if m["opted_out"]:
                return close("dropped", "customer said STOP")
            if in_quiet_hours(app.clock.now(), p["quiet_start"], p["quiet_end"]):
                return False
            f = facts.for_customer(c, m["customer_id"], app.clock.today())
            facts.allow(f, m["extra_facts"])
            if bad := facts.problems(m["text"], f):
                return close("dropped", "out of date: " + "; ".join(bad))
        target = m["telegram_chat_id"] if m["channel"] == "telegram" else m["email"]
    else:
        target = m["owner_chat_id"]
    if not target:
        return close("dropped", "nowhere to send it")
    try:
        if m["channel"] == "telegram":
            app.messenger.send(target, m["text"], m["buttons"])
        else:
            app.mailer.send(target, f"{m['business']}: your invoice", m["text"])
    except Exception as e:  # network or provider trouble: try again on later ticks, then give up
        attempts = m["attempts"] + 1
        c.run("update interactions set attempts = %s, status = %s, status_reason = %s where id = %s",
              attempts, "failed" if attempts >= 5 else "queued", str(e)[:300], m["id"])
        return False
    return close("sent")


def spoke_today(c, customer_id: UUID, today) -> bool:
    """One reminder a day per customer is enough."""
    return bool(c.one("select 1 from reminder_steps where customer_id = %s and sent_on = %s", customer_id, today))


__all__ = ["Blocked", "to_customer", "to_owner", "flush", "spoke_today"]
