"""Pay links: one per open invoice or installment, for exactly what is owed."""

from datetime import timedelta
from uuid import UUID

from .ledger import Item


def url(app, token: str) -> str:
    return f"{app.settings.public_url}/pay/{token}"


def for_item(app, c, item: Item) -> str:
    """The active link for this item, made if needed."""
    row = c.one("""select token, amount from payment_links where invoice_id = %s
                   and installment_id is not distinct from %s and status = 'active' for update""", item.invoice_id, item.installment_id)
    if row and row["amount"] == item.balance:
        return url(app, row["token"])
    c.run("""update payment_links set status = 'cancelled' where invoice_id = %s
             and installment_id is not distinct from %s and status = 'active'""", item.invoice_id, item.installment_id)
    link = app.payments.create_link(item.balance, item.code)
    token = c.val("""insert into payment_links (business_id, invoice_id, installment_id, amount, provider, provider_ref, provider_url)
                     values (%s,%s,%s,%s,%s,%s,%s) returning token""",
                  c.business_id, item.invoice_id, item.installment_id, item.balance, app.payments.name, link.ref, link.url)
    return url(app, token)


def open_link(app, business_id: UUID, token: str) -> dict | None:
    """The customer followed the link. Remember when, for the status fallback."""
    with app.db.tx(business_id) as c:
        return c.one("""update payment_links set opened_at = coalesce(opened_at, %s) where token = %s
                        returning status, provider_url""", app.clock.now(), token)


def unanswered(app, c) -> list[dict]:
    """Links opened over 15 minutes ago with no callback, not asked about in the last 15.
    Links are watched for two days, also after being replaced: the old one can still be paid."""
    now = app.clock.now()
    return c.q("""select provider_ref, id from payment_links where status <> 'paid' and provider = %s
                  and opened_at between %s and %s and coalesce(last_checked_at, '-infinity') <= %s""",
               app.payments.name, now - timedelta(days=2), now - timedelta(minutes=15), now - timedelta(minutes=15))
