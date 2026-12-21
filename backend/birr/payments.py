"""Money coming in. Both roads end in receive(), then the matcher or the
link decides, then ledger.allocate()."""

import json
from datetime import datetime, timedelta
from uuid import UUID

from psycopg.types.json import Jsonb

from . import ledger, matcher, messages, names, outbox, promises
from .audit import Run
from .clock import ADDIS
from .money import fmt
from .providers.payments import PaymentNotice

FINCO_KINDS = ("transfer_in", "credit", "deposit")
MAX_AGE = timedelta(days=30)


class BadPayload(Exception):
    pass


# ── Road 1: the gateway ─────────────────────────────────────────────────────

def from_gateway(app, notice: PaymentNotice, *, via: str) -> str:
    """Apply a successful gateway payment once. `via` is 'webhook' or 'status_query'."""
    with app.db.tx() as c:
        business_id = c.val("select route_payment(%s, %s)", app.payments.name, notice.ref)
    if business_id is None:
        return "unknown link"
    with app.db.tx(business_id) as c:
        link = c.one("""select l.*, i.customer_id from payment_links l join invoices i on i.id = l.invoice_id
                        where provider = %s and provider_ref = %s for update of l""", app.payments.name, notice.ref)
        event_id = c.val(
            """insert into payment_events (business_id, source, external_id, amount, payer_name, reference, occurred_at, raw_fields, link_id)
               values (%s,'gateway',%s,%s,%s,%s,%s,%s,%s) on conflict (business_id, source, external_id) do nothing returning id""",
            c.business_id, notice.event_id, notice.amount, notice.payer_name, notice.ref, notice.paid_at,
            {"via": via, "provider": app.payments.name}, link["id"])
        if event_id is None:
            return "duplicate"
        c.run("update payment_links set status = 'paid' where id = %s", link["id"])
        run = Run(f"payment:gateway:{via}")
        _apply(app, c, run, event_id, link["customer_id"], link["invoice_id"], {"by": "pay link"})
    outbox.flush(app, business_id)
    return "applied"


def check_links(app, business_id: UUID) -> int:
    """Callbacks get lost: ask the provider about links opened with no answer."""
    from . import links
    with app.db.tx(business_id) as c:
        waiting = links.unanswered(app, c)
        c.run("update payment_links set last_checked_at = %s where id = any(%s)", app.clock.now(), [w["id"] for w in waiting])
    n = 0
    for w in waiting:
        if notice := app.payments.query_status(w["provider_ref"]):
            n += from_gateway(app, notice, via="status_query") == "applied"
    return n


# ── Road 2: Finco ───────────────────────────────────────────────────────────

def from_finco(app, payload: dict) -> str:
    """One row of Finco's `messages` table, already checked for its signature.

    Finco sends a row again when an online receipt adds the payer's name. If
    the credit is still an open question then, it is matched again.
    """
    try:
        row = payload["record"]
        parsed = row["parsed"]
        parsed = json.loads(parsed) if isinstance(parsed, str) else parsed
        kind, amount, message_id = parsed["kind"], parsed["amount"], str(row["id"])
        occurred = datetime.fromisoformat(parsed["occurred_at"])
        user_id = UUID(str(row["user_id"]))
        account = parsed.get("counterparty_account")
        if type(amount) is not int or not message_id or occurred.tzinfo is None:
            raise ValueError("amount, id or time")
    except (KeyError, TypeError, ValueError) as e:
        raise BadPayload(f"not a Finco message row: {e}") from None
    if kind not in FINCO_KINDS or amount <= 0 or row.get("deleted"):
        return "not a credit"
    with app.db.tx() as c:
        business_id = c.val("select route_finco(%s)", user_id)
    if business_id is None:
        return "no business for this Finco user"
    if app.clock.now() - occurred > MAX_AGE:
        return "too old"  # a phone's first sync sends its whole history

    # telebirr shows a phone number, banks an account number. Unmasked short codes are neither.
    last4 = account[-4:] if account and account.startswith("****") and account[4:].isdigit() else None
    # Only these fields are kept, whatever else is sent.
    raw = {k: parsed.get(k) for k in ("rule_id", "source", "kind", "amount", "counterparty", "counterparty_account",
                                      "reference", "description", "occurred_at")}
    reference = " ".join(filter(None, (parsed.get("reference"), parsed.get("description")))) or None
    run = Run("payment:finco")
    with app.db.tx(business_id) as c:
        event_id = c.val(
            """insert into payment_events (business_id, source, external_id, amount, payer_name, payer_account_last4, reference, occurred_at, raw_fields)
               values (%s,'finco',%s,%s,%s,%s,%s,%s,%s) on conflict (business_id, source, external_id) do nothing returning id""",
            c.business_id, message_id, amount, parsed.get("counterparty"), last4, reference, occurred, raw)
        if event_id is None:
            old = c.one("select * from payment_events where source = 'finco' and external_id = %s for update", message_id)
            learned_more = (old["status"] == "review" and old["amount"] == amount and not names.only_a_bank(parsed.get("counterparty"))
                            and parsed.get("counterparty") != old["payer_name"])
            if not learned_more:
                return "duplicate"
            event_id = old["id"]
            c.run("""update payment_events set payer_name = %s, payer_account_last4 = coalesce(%s, payer_account_last4),
                     reference = %s, raw_fields = %s, status = 'received' where id = %s""",
                  parsed["counterparty"], last4, reference, raw, event_id)
            c.run("update match_reviews set status = 'superseded', answered_at = %s where payment_event_id = %s and status = 'open'",
                  app.clock.now(), event_id)
        result = _match(app, c, run, event_id)
    outbox.flush(app, business_id)
    return result


def _is_own(event: dict, own_accounts: list[dict]) -> bool:
    """Every field the owner gave must fit; an entry can be a name, four digits, or both."""
    for own in own_accounts:
        checks = []
        if own.get("name"):
            checks.append(names.compare(event["payer_name"], own["name"]) == "exact")
        if own.get("last4"):
            checks.append(event["payer_account_last4"] == own["last4"])
        if checks and all(checks):
            return True
    return False


def _match(app, c, run: Run, event_id: UUID) -> str:
    e = c.one("select * from payment_events where id = %s", event_id)
    policy = c.one("select * from policy")
    if _is_own(e, policy["own_accounts"]):
        c.run("update payment_events set status = 'own_transfer' where id = %s", event_id)
        run.log(c, "match_payment", _facts(e), {"result": "own_transfer"}, payment_event_id=event_id)
        return "own transfer"
    credit = matcher.Credit(e["amount"], e["payer_name"], e["payer_account_last4"], _last4_kind(e), e["reference"],
                            e["occurred_at"].astimezone(ADDIS).date())
    m = matcher.match(credit, load_customers(c), policy["auto_match_score"], policy["auto_match_lead"])
    shown = [{"customer_id": str(x.customer_id), "customer": x.customer, "invoice_id": str(x.invoice_id) if x.invoice_id else None,
              "code": x.code, "score": x.score, "reasons": x.reasons} for x in m.candidates[:5]]
    if m.auto:
        run.log(c, "match_payment", _facts(e), {"result": "auto", "candidates": shown}, customer_id=m.auto.customer_id, payment_event_id=event_id)
        _apply(app, c, run, event_id, m.auto.customer_id, m.auto.named_invoice, {"by": "matcher", "score": m.auto.score, "reasons": m.auto.reasons})
        return "applied"
    # A shared surname isn't worth a button; show those with some real evidence.
    shown = [s for s in shown if s["invoice_id"] and s["score"] >= matcher.AMOUNT]
    # One customer with several open invoices: let the owner pick among them.
    if len(shown) == 1:
        only = shown[0]
        for i in ledger.open_items(c, UUID(only["customer_id"])):
            if str(i.invoice_id) not in {s["invoice_id"] for s in shown}:
                shown.append({**only, "invoice_id": str(i.invoice_id), "code": i.code})
        shown = shown[:5]
    c.run("update payment_events set status = 'review' where id = %s", event_id)
    review_id = c.val("""insert into match_reviews (business_id, payment_event_id, candidates) values (%s,%s,%s) returning id""",
                      c.business_id, event_id, Jsonb(shown))
    buttons = [[[f"{s['customer']} · {s['code']}", f"mr:{review_id}:{n}"]] for n, s in enumerate(shown)]
    buttons += [[["Someone else", f"mr:{review_id}:else"], ["Not a customer payment", f"mr:{review_id}:not"]]]
    who = e["payer_name"] or "an unnamed payer"
    acct = f" (account ending {e['payer_account_last4']})" if e["payer_account_last4"] else ""
    when = e["occurred_at"].astimezone(ADDIS)
    outbox.to_owner(app, c, f"{fmt(e['amount'])} birr came in from {who}{acct} on {when:%d %b at %H:%M}. Who is it from?", buttons, kind="match_review")
    run.log(c, "match_payment", _facts(e), {"result": "ask_owner", "candidates": shown, "review_id": str(review_id)}, payment_event_id=event_id)
    return "review"


def _facts(e: dict) -> dict:
    return {"amount": e["amount"], "payer": e["payer_name"], "last4": e["payer_account_last4"], "reference": e["reference"]}


def _last4_kind(e: dict) -> str | None:
    if not e["payer_account_last4"]:
        return None
    return "phone_last4" if e["raw_fields"].get("source") == "telebirr" else "account_last4"


def load_customers(c) -> list[matcher.Customer]:
    items: dict = {}
    for i in ledger.open_items(c):
        items.setdefault(i.customer_id, []).append(i)
    aliases: dict = {}
    for a in c.q("select customer_id, kind, value from customer_aliases"):
        aliases.setdefault(a["customer_id"], []).append((a["kind"], a["value"]))
    proms: dict = {}
    for p in c.q("select customer_id, invoice_id, amount, promised_on from promises where status = 'open'"):
        proms.setdefault(p["customer_id"], []).append((p["invoice_id"], p["amount"], p["promised_on"]))
    out = []
    for u in c.q("select id, name, contact_name, phone from customers order by name, id"):
        known = aliases.get(u["id"], [])
        last4s = {(k, v) for k, v in known if k != "name"}
        if u["phone"] and u["phone"][-4:].isdigit():
            last4s.add(("phone_last4", u["phone"][-4:]))
        out.append(matcher.Customer(u["id"], u["name"], [n for n in (u["name"], u["contact_name"]) if n] + [v for k, v in known if k == "name"],
                                    last4s, items.get(u["id"], []), proms.get(u["id"], [])))
    return out


# ── Applying, answering, undoing ────────────────────────────────────────────

def learn(c, event: dict, customer_id: UUID, source: str, *, learned_from: UUID) -> list[str]:
    """Remember this payer for the next time."""
    new = []
    if not names.only_a_bank(event["payer_name"]):
        new.append(("name", event["payer_name"].strip()))
    if kind := _last4_kind(event):
        new.append((kind, event["payer_account_last4"]))
    return [v for k, v in new if c.run(
        """insert into customer_aliases (business_id, customer_id, kind, value, source, learned_from) values (%s,%s,%s,%s,%s,%s)
           on conflict (customer_id, kind, value) do nothing""", c.business_id, customer_id, k, v, source, learned_from)]


def _apply(app, c, run: Run, event_id: UUID, customer_id: UUID, first_invoice: UUID | None, why: dict) -> dict:
    result = ledger.allocate(c, event_id, customer_id, first_invoice)
    e = c.one("select * from payment_events where id = %s", event_id)
    exact = any(names.compare(e["payer_name"], n) == "exact" for n in
                c.one("select array_remove(array[name, contact_name], null) as n from customers where id = %s", customer_id)["n"])
    if why["by"] == "owner" or (e["source"] == "finco" and exact):
        result["learned"] = learn(c, e, customer_id, "owner" if why["by"] == "owner" else "payment", learned_from=event_id)
    touched = [r["invoice_id"] for r in c.q("select distinct invoice_id from allocations where payment_event_id = %s and undone_at is null", event_id)]
    promises.recheck(app, c, touched)
    run.log(c, "apply_payment", {**_facts(e), **why}, result, customer_id=customer_id, payment_event_id=event_id,
            invoice_id=touched[0] if touched else None)
    _thank(app, c, run, customer_id, e, result)
    return result


def _thank(app, c, run: Run, customer_id: UUID, e: dict, result: dict) -> None:
    u = c.one("select * from customers where id = %s", customer_id)
    lang = u["language"]
    lines = [messages.text("thanks", lang, name=u["contact_name"] or u["name"], amount=e["amount"])]
    if result["paid_invoices"]:
        lines.append(messages.text("thanks.paid", lang, codes=", ".join(result["paid_invoices"])))
    if result["credit"]:
        lines.append(messages.text("thanks.credit", lang, amount=result["credit"]))

    allow = {"received": True, "amounts": [e["amount"], result["credit"]], "paid": {code: e["amount"] for code in result["paid_invoices"]}}
    msg = outbox.to_customer(app, c, customer_id, "\n".join(lines), kind="thanks", extra=allow)
    run.log(c, "thank_customer", {}, {"queued": msg is not None}, customer_id=customer_id, payment_event_id=e["id"])


def answer_review(app, c, run: Run, review_id: UUID, choice: str, answered_by: str = "owner") -> str:
    """The owner tapped a button. Returns what to tell them."""
    r = c.one("select * from match_reviews where id = %s for update", review_id)
    if r is None or r["status"] != "open":
        return "This one is already answered."
    if choice == "else":
        rows = c.q("select id, name from customers order by exists (select 1 from invoices i where i.customer_id = customers.id and i.status = 'open') desc, name limit 30")
        buttons = [[[x["name"], f"mc:{review_id}:{str(x['id'])[:13]}"]] for x in rows] + [[["Not a customer payment", f"mr:{review_id}:not"]]]
        outbox.to_owner(app, c, "Which customer paid?", buttons, kind="match_review")
        return "Pick the customer below."
    event = c.one("select * from payment_events where id = %s for update", r["payment_event_id"])

    def close(answer: dict):
        c.run("update match_reviews set status = 'answered', answer = %s, answered_by = %s, answered_at = %s where id = %s",
              answer, answered_by, app.clock.now(), review_id)
    if choice == "not":
        close({"choice": "not_customer"})
        c.run("update payment_events set status = 'not_customer' where id = %s", event["id"])
        run.log(c, "review_answer", {"choice": "not_customer"}, {}, payment_event_id=event["id"])
        return "OK, left out of your customer payments."
    if choice.startswith("customer:"):
        prefix = choice.removeprefix("customer:")
        found = c.q("select id, name from customers where id::text like %s", prefix + "%") if len(prefix) >= 13 else []
        if len(found) != 1:
            return "I can't find that customer any more."
        customer_id, invoice_id, label = found[0]["id"], None, found[0]["name"]
    else:
        pick = r["candidates"][int(choice)]
        customer_id, invoice_id, label = UUID(pick["customer_id"]), UUID(pick["invoice_id"]), f"{pick['customer']} · {pick['code']}"
    close({"choice": label, "customer_id": str(customer_id)})
    result = _apply(app, c, run, event["id"], customer_id, invoice_id, {"by": "owner", "review_id": str(review_id)})
    done = ", ".join(f"{fmt(a['amount'])} to {a['code']}" for a in result["allocations"]) or "no open invoice"
    extra = f"; {fmt(result['credit'])} kept as credit" if result["credit"] else ""
    learned = f" I'll remember {' and '.join(result['learned'])}." if result.get("learned") else ""
    outbox.to_owner(app, c, f"Applied to {label}: {done}{extra}.{learned}", [[["Undo", f"un:{event['id']}"]]])
    return "Done."


def undo(app, c, run: Run, event_id: UUID) -> str:
    """One tap: the invoices reopen, reminders resume by themselves, and the owner is asked again."""
    try:
        r = ledger.undo(c, event_id)
    except ledger.LedgerError:
        return "That payment is not applied to anything."
    c.run("""update interactions set status = 'dropped', status_reason = 'payment undone'
             where customer_id = %s and kind = 'thanks' and status = 'queued'""", r["customer_id"])
    promises.recheck(app, c, r["invoice_ids"])
    run.log(c, "undo_payment", {"amount": r["amount"]}, {"reopened": [str(i) for i in r["invoice_ids"]]},
            customer_id=r["customer_id"], payment_event_id=event_id)
    c.run("update payment_events set status = 'review' where id = %s", event_id)
    review_id = c.val("insert into match_reviews (business_id, payment_event_id, candidates) values (%s,%s,'[]') returning id", c.business_id, event_id)
    outbox.to_owner(app, c, f"Undone: {fmt(r['amount'])} birr is no longer applied. Who was it from?",
                    [[["Choose a customer", f"mr:{review_id}:else"], ["Not a customer payment", f"mr:{review_id}:not"]]], kind="match_review")
    return "Undone."


__all__ = ["from_gateway", "from_finco", "check_links", "answer_review", "undo", "learn", "load_customers", "BadPayload"]
