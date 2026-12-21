"""The owner's side of Telegram: buttons, edits, free text and photos."""

from datetime import date
from uuid import UUID

from . import agent, ledger, outbox, payments, plans
from .audit import Run
from .money import fmt


def on_button(app, business_id: UUID, data: str) -> str:
    """Buttons carry `<what>:<id>:<choice>`. Returns the toast to show."""
    what, _, rest = data.partition(":")
    ident, _, choice = rest.partition(":")
    run = Run("owner_button")
    try:
        with app.db.tx(business_id) as c:
            if what == "ap":
                out = decide(app, c, run, UUID(ident), choice)
            elif what == "mr":
                out = payments.answer_review(app, c, run, UUID(ident), choice)
            elif what == "mc":
                out = payments.answer_review(app, c, run, UUID(ident), "customer:" + choice)
            elif what == "un":
                out = payments.undo(app, c, run, UUID(ident))
            elif what == "dr":
                out = resume(app, c, run, UUID(ident))
            else:
                out = "Unknown button."
    except (ValueError, IndexError, ledger.LedgerError) as e:
        out = f"That didn't work: {e}"
    outbox.flush(app, business_id)
    return out


def resume(app, c, run: Run, invoice_id: UUID) -> str:
    row = c.one("""update invoices set disputed_at = null, dispute_reason = null where id = %s and disputed_at is not null
                   returning code, customer_id""", invoice_id)
    if row is None:
        return "That invoice isn't disputed."
    run.log(c, "resolve_dispute", {"code": row["code"]}, {}, customer_id=row["customer_id"], invoice_id=invoice_id)
    return f"Reminders for {row['code']} are on again."


def decide(app, c, run: Run, approval_id: UUID, choice: str) -> str:
    a = c.one("select * from approvals where id = %s for update", approval_id)
    if a is None or a["status"] != "pending":
        return "This one is already decided."
    if choice not in ("yes", "no", "edit"):
        return "Unknown choice."
    if a["kind"] == "payment_plan":
        if choice == "edit":
            c.run("update businesses set owner_state = %s where id = %s", {"editing": str(approval_id)}, c.business_id)
            outbox.to_owner(app, c, "Send the payments as amount and date, like: 3000 25/12, 7000 5/1")
            return "Waiting for your version."
        c.run("update businesses set owner_state = '{}' where id = %s", c.business_id)
        return plans.approve(app, c, run, a) if choice == "yes" else plans.decline(app, c, run, a)
    if choice == "edit":
        return "Only plans can be edited here."
    status = "approved" if choice == "yes" else "declined"
    c.run("update approvals set status = %s, decided_at = %s where id = %s", status, app.clock.now(), approval_id)
    p, out = a["payload"], "Discarded."
    invoice_id = customer_id = None
    if choice == "yes" and a["kind"] == "waiver":
        invoice_id, customer_id = UUID(p["invoice_id"]), a["customer_id"]
        ledger.adjust(c, invoice_id, p["amount"], approval_id, p.get("reason"))
        out = f"Done: {fmt(p['amount'])} birr taken off {p['code']}."
    elif choice == "yes" and a["kind"] == "invoice_draft":
        customer_id = UUID(p["customer_id"]) if p["customer_id"] else c.val(
            "insert into customers (business_id, name) values (%s,%s) returning id", c.business_id, p["customer_name"])
        inv = create_invoice(app, c, customer_id, p["amount"], date.fromisoformat(p["due"]), p.get("description"), p["source"])
        invoice_id, out = inv["id"], f"{inv['code']} is saved: {fmt(p['amount'])} birr from {p['customer_name']}."
        u = c.one("select * from customers where id = %s", customer_id)
        if not u["telegram_chat_id"] and not u["email"]:
            out += f" To reach them on Telegram, send them this link: {invite_link(app, u)}"
        outbox.to_owner(app, c, out)
    run.log(c, f"{a['kind']}_{status}", p, {"message": out}, customer_id=customer_id or a["customer_id"], invoice_id=invoice_id, approval_id=approval_id)
    return out[:190]


def invite_link(app, customer: dict) -> str:
    return f"https://t.me/{app.settings.telegram_bot_username}?start={customer['link_code']}"


def create_invoice(app, c, customer_id: UUID, amount: int, due: date, description: str | None, source: str) -> dict:
    n = c.val("update businesses set next_invoice_no = next_invoice_no + 1 where id = %s returning next_invoice_no - 1", c.business_id)
    return c.one("""insert into invoices (business_id, customer_id, code, description, amount, balance, issued_on, due_date, source)
                    values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                 c.business_id, customer_id, f"BC-{n}", description, amount, amount, app.clock.today(), due, source)


HELP = ("Send me an invoice as a photo, a PDF or a line like “Abebe Kebede 5,000 due Friday”. You can also write "
        "“remind BC-1001”, “link BC-1001”, “discount 500 on BC-1001” or “brief”.")


def on_message(app, business_id: UUID, text: str, attachment: tuple[bytes, str] | None = None) -> None:
    text = (text or "").strip()[:2000]
    with app.db.tx(business_id) as c:
        agent.record_incoming(c, None, text or "[file]", "telegram")
        editing = c.val("select owner_state->>'editing' from businesses where id = %s", business_id)
        handled = False
        if text.lower() in ("/start", "/help", "help"):
            outbox.to_owner(app, c, HELP)
            handled = True
        elif text.lower().strip("/") == "brief":
            from .tick import brief
            outbox.to_owner(app, c, brief(app, c))
            handled = True
        elif editing and not attachment:
            a = c.one("select * from approvals where id = %s and status = 'pending' for update", UUID(editing))
            if a:
                handled = True
                problem = plans.edit(app, c, Run("owner_message"), a, text)
                if problem:
                    outbox.to_owner(app, c, problem)
            if not a or not problem:
                c.run("update businesses set owner_state = '{}' where id = %s", business_id)
    if not handled:
        s, words = agent.run(app, business_id, {"type": "owner_message", "text": text, "has_attachment": bool(attachment)}, None, attachment)
        refused = "; ".join(s.state.get("refused", {}).values())
        with app.db.tx(business_id) as c:
            if refused:
                outbox.to_owner(app, c, words or f"I couldn't do that: {refused}.")
            elif not any(s.state.get(k) for k in ("drafted", "reminded", "link", "dispute")):
                outbox.to_owner(app, c, words or HELP)
    outbox.flush(app, business_id)
