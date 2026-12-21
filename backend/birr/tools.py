"""The agent's ten tools, and the guard in front of them.

The guard is this file: which event may use which tool, that quoted words are
really in the customer's message, and that money, dates and terms stay inside
the owner's policy. A refused call returns {"refused": why} to the model.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID

from . import facts, ladder, ledger, links, messages, names, nlu, outbox, plans, promises
from .audit import Run
from .clock import at
from .ledger import Item
from .money import fmt
from .nlu import Part


class Refused(Exception):
    pass


# Which event may call what. apply_payment is in none: only the matcher, the
# gateway and the owner's buttons apply money, never a model.
ALLOWED = {
    "customer_message": {"classify_reply", "record_promise", "propose_payment_plan", "create_payment_link", "flag_dispute", "schedule_followup"},
    "reminder_due": {"send_reminder", "create_payment_link"},
    "owner_message": {"extract_invoice", "waive_or_discount", "send_reminder", "create_payment_link", "schedule_followup", "flag_dispute"},
}
_S = {"type": "string"}
_CODE = {"type": "string", "description": "Invoice code like BC-1042"}


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


TOOLS = {
    "classify_reply": ("Record what a customer's message means. Always first.", _schema(
        {"intent": {"type": "string", "enum": list(nlu.INTENTS)}, "language": {"type": "string", "enum": ["en", "am", "am-latn"]}}, ["intent", "language"])),
    "record_promise": ("Save a promise to pay on one day. Reminders pause until then.", _schema(
        {"invoice_code": _CODE, "date_text": {**_S, "description": "The customer's exact words for the day"},
         "amount_text": {**_S, "description": "The customer's exact words for the amount; leave out if none was named"}}, ["date_text"])),
    "propose_payment_plan": ("Draft a plan for the owner to approve. Leave parts empty if the customer gave no amounts or dates.", _schema(
        {"invoice_code": _CODE, "parts": {"type": "array", "items": _schema(
            {"amount_text": {**_S, "description": "Exact words, e.g. 'half' or 'the rest'"}, "date_text": {**_S, "description": "Exact words, e.g. 'next week'"}}, ["amount_text", "date_text"])}}, ["parts"])),
    "create_payment_link": ("Get the pay link for what is open on an invoice.", _schema({"invoice_code": _CODE}, ["invoice_code"])),
    "flag_dispute": ("Stop reminders on an invoice the customer says is wrong, and alert the owner.", _schema({"invoice_code": _CODE, "reason": _S}, ["reason"])),
    "schedule_followup": ("Put a follow-up in the owner's calendar.", _schema(
        {"invoice_code": _CODE, "date_text": {**_S, "description": "Exact words for the day"}, "note": _S}, ["date_text", "note"])),
    "send_reminder": ("Send a payment reminder. The pay link is added for you.", _schema({"invoice_code": _CODE, "text": _S}, ["invoice_code"])),
    "extract_invoice": ("Draft an invoice from the owner's words, photo or PDF, for the owner to confirm.", _schema(
        {"customer_name": _S, "amount_text": {**_S, "description": "The total, as written"}, "due_date_text": {**_S, "description": "The due date, as written"},
         "description": _S}, ["customer_name", "amount_text", "due_date_text"])),
    "waive_or_discount": ("Draft a discount or write-off for the owner to confirm.", _schema(
        {"invoice_code": _CODE, "amount_text": {**_S, "description": "The amount, as written"}, "reason": _S}, ["invoice_code", "amount_text"])),
}


def declarations(event_type: str) -> list[dict]:
    return [{"name": n, "description": d, "parameters": s} for n, (d, s) in TOOLS.items() if n in ALLOWED[event_type]]


# ── Turning quoted words into money and dates ───────────────────────────────

def _quoted(quote: str | None, message: str) -> str | None:
    if not quote or not quote.strip():
        return None
    if nlu.normalize(quote) not in nlu.normalize(message):
        raise Refused(f"{quote!r} is not in the message; copy the exact words")
    return quote


def read_promise(args: dict, message: str, balance: int, today: date) -> tuple[int | None, date | None]:
    """(amount or None when none was named, day or None when unclear)."""
    day_quote, amount_quote = _quoted(args.get("date_text"), message), _quoted(args.get("amount_text"), message)
    day = nlu.resolve_date(day_quote, today) if day_quote else None
    said = set(nlu.amounts(amount_quote or message, balance, today))
    if len(said) > 1:
        raise Refused("more than one amount was named; ask which one")
    if not said and amount_quote and nlu.normalize(amount_quote) != nlu.normalize(message):
        raise Refused(f"can't read {amount_quote!r} as an amount; ask for it in digits")
    return (said.pop() if said else None), day


def read_parts(args: dict, message: str, balance: int, today: date) -> list[Part] | None:
    """The whole message first; the model's quotes when that isn't clear."""
    if parts := nlu.split_parts(message, balance, today):
        return parts
    out: list[Part] = []
    for p in args.get("parts") or []:
        amount_q, date_q = _quoted(p.get("amount_text"), message), _quoted(p.get("date_text"), message)
        day = nlu.resolve_date(date_q, today) if date_q else None
        named = set(nlu.amounts(amount_q or "", balance, today))
        if amount_q and re.search(nlu._REST, nlu.normalize(amount_q)):
            named = {balance - sum(x.amount for x in out)}
        if day is None or len(named) != 1:
            return None
        out.append(Part(named.pop(), day))
    return out or None


# ── Handlers ────────────────────────────────────────────────────────────────

@dataclass
class Session:
    """What the handlers of one run share."""
    app: object
    run: Run
    event: dict
    customer_id: UUID | None = None
    focus: UUID | None = None                 # the invoice the customer was last written to about
    state: dict = field(default_factory=dict)  # picks the fixed reply if the model's words can't be used

    @property
    def message(self) -> str:
        return self.event.get("text") or ""


def execute(s: Session, c, name: str, args: dict) -> dict:
    """Run one call through the guard, and record it whatever happens."""
    kind = s.event["type"]
    try:
        if name not in TOOLS or name not in ALLOWED[kind]:
            raise Refused(f"{name} can't be used for a {kind}")
        if not isinstance(args, dict):
            raise Refused("arguments must be an object")
        missing = [k for k in TOOLS[name][1]["required"] if args.get(k) in (None, "") and k != "parts"]
        if missing:
            raise Refused(f"missing {', '.join(missing)}")
        with c.raw.transaction():  # a refused call leaves nothing behind
            out = globals()["_" + name](s, c, args)
    except (Refused, promises.Refused, plans.PlanRefused, ledger.LedgerError, outbox.Blocked) as e:
        out = {"refused": str(e)}
        s.state.setdefault("refused", {})[name] = str(e)
    customer, invoice = out.pop("_customer", None), out.pop("_invoice", None)
    s.run.log(c, name if name in TOOLS else "unknown_tool", args if isinstance(args, dict) else {"args": args}, out,
              customer_id=s.customer_id or customer, invoice_id=invoice, approval_id=out.get("approval_id"))
    return out


def _item(s: Session, c, code: str | None) -> Item:
    """The open item meant by a code, or the one being talked about. A customer only reaches their own."""
    items = ledger.open_items(c, s.customer_id)
    if code:
        items = [i for i in items if i.code == code.upper()]
        if not items:
            raise Refused(f"{code} is not an open invoice" + (" of this customer" if s.customer_id else ""))
    elif s.customer_id is None:
        raise Refused("which invoice?")
    if not items:
        raise Refused("nothing is owed")
    wanted = s.event.get("item_id")
    return next((i for i in items if str(i.id) == wanted), None) or next((i for i in items if i.invoice_id == s.focus), items[0])


def _classify_reply(s, c, a):
    if a["intent"] not in nlu.INTENTS:
        raise Refused(f"intent must be one of {', '.join(nlu.INTENTS)}")
    # The script decides the language, not the model.
    lang = nlu.language_of(s.message)
    s.state.update(intent=a["intent"], language=lang)
    c.run("update interactions set intent = %s, language = %s where id = %s", a["intent"], lang, s.event["interaction_id"])
    if len(s.message.split()) >= 2 or lang != "en":
        c.run("update customers set language = %s where id = %s", lang, s.customer_id)
    if a["intent"] == "says_paid":
        name = c.val("select name from customers where id = %s", s.customer_id)
        outbox.to_owner(s.app, c, f"{name} says they have paid: “{s.message[:200]}”. No matching payment has arrived yet, so nothing was marked paid.")
    return {"ok": True, "intent": a["intent"], "language": lang}


def _record_promise(s, c, a):
    item = _item(s, c, a.get("invoice_code"))
    amount, day = read_promise(a, s.message, item.balance, s.app.clock.today())
    if day is None:
        raise Refused("the day is not clear; ask for a date like 25/12")
    saved = promises.record(s.app, c, s.run, s.customer_id, amount if amount is not None else item.balance, day, item.invoice_id)
    s.state["promise"] = saved
    return {"ok": True, "promises": [{**p, "amount": fmt(p["amount"])} for p in saved], "_invoice": item.invoice_id}


def _propose_payment_plan(s, c, a):
    item = _item(s, c, a.get("invoice_code"))
    balance = c.val("select balance from invoices where id = %s", item.invoice_id)
    today = s.app.clock.today()
    parts = read_parts(a, s.message, balance, today)
    if parts is None:
        s.state["plan"] = "ask"
        raise Refused("ask the customer how much on which date, and the rest on which date")
    first, last_day = plans.limits(c, balance, today)
    s.state.update(plan="limits", first=first, last_day=last_day)
    aid = plans.propose(s.app, c, s.run, s.customer_id, item.invoice_id, parts)
    s.state["plan"] = "waiting"
    return {"ok": True, "status": "waiting for the owner; do not tell the customer it is agreed", "approval_id": aid and str(aid), "_invoice": item.invoice_id}


def _create_payment_link(s, c, a):
    item = _item(s, c, a["invoice_code"])
    url = links.for_item(s.app, c, item)
    s.state["link"] = url
    if s.event["type"] == "owner_message":
        outbox.to_owner(s.app, c, f"Pay link for {item.code} ({fmt(item.balance)} birr): {url}")
    return {"ok": True, "url": url, "amount": fmt(item.balance), "_invoice": item.invoice_id, "_customer": item.customer_id}


def _flag_dispute(s, c, a):
    item = _item(s, c, a.get("invoice_code"))
    c.run("update invoices set disputed_at = %s, dispute_reason = %s where id = %s", s.app.clock.now(), a["reason"][:500], item.invoice_id)
    who = c.val("select name from customers where id = %s", item.customer_id)
    outbox.to_owner(s.app, c, f"{who} disputes {item.code}: “{(s.message or a['reason'])[:300]}”. Reminders on it are paused.",
                    [[["Resume reminders", f"dr:{item.invoice_id}"]]])
    s.state["dispute"] = item.code
    return {"ok": True, "paused": item.code, "_invoice": item.invoice_id, "_customer": item.customer_id}


def _schedule_followup(s, c, a):
    today = s.app.clock.today()
    day = nlu.resolve_date(_quoted(a["date_text"], s.message), today)
    if day is None or not today <= day <= today + timedelta(days=60):
        raise Refused("the day is not clear or too far away")
    item = _item(s, c, a.get("invoice_code"))
    who = c.val("select name from customers where id = %s", item.customer_id)
    s.app.calendar.add(f"Birr Collect: {who}, {item.code}", at(day, 10), a["note"][:500])
    return {"ok": True, "date": day.isoformat(), "_invoice": item.invoice_id, "_customer": item.customer_id}


def _send_reminder(s, c, a):
    item = _item(s, c, a["invoice_code"])
    u = c.one("select * from customers where id = %s", item.customer_id)
    lang, late = u["language"], (s.app.clock.today() - item.due_date).days
    url = links.for_item(s.app, c, item)
    fixed = messages.text(ladder.template_for(late, bool(s.event.get("last"))), lang, name=u["contact_name"] or u["name"],
                          code=item.code, amount=item.balance, due=item.due_date)
    text, note = (a.get("text") or "").strip(), None
    f = facts.for_customer(c, item.customer_id, s.app.clock.today(), item.invoice_id)
    if text:
        bad = facts.problems(text, f)
        if item.code not in text or fmt(item.balance) not in text:
            bad.append("must name the invoice code and the exact amount")
        if bad:
            text, note = "", "model text replaced: " + "; ".join(bad)
    body = (text or fixed) + "\n" + messages.text("link", lang, url=url)
    sent = outbox.to_customer(s.app, c, item.customer_id, body, kind="reminder", invoice_id=item.invoice_id, only_invoice=item.invoice_id)
    if sent is None:
        raise Refused("the customer can't be messaged (no channel, or they said STOP)")
    s.state["reminded"] = True
    if s.event["type"] == "owner_message":
        outbox.to_owner(s.app, c, f"Reminder for {item.code} is on its way to {u['name']}.")
    return {"ok": True, "text": body, **({"note": note} if note else {}), "_invoice": item.invoice_id, "_customer": item.customer_id}


def _extract_invoice(s, c, a):
    today = s.app.clock.today()
    amount = set(nlu.amounts(a["amount_text"], 0, today)) - {0}
    due = nlu.resolve_date(a["due_date_text"], today)
    if len(amount) != 1:
        raise Refused(f"can't read one total from {a['amount_text']!r}")
    if due is None:
        raise Refused(f"can't read the due date {a['due_date_text']!r}; use day/month/year")
    name = " ".join(a["customer_name"].split())[:120]
    if not name:
        raise Refused("whose invoice is it?")
    found = [u for u in c.q("select id, name, contact_name from customers") if "exact" in (names.compare(name, u["name"]), names.compare(name, u["contact_name"]))
             or nlu.normalize(name) == nlu.normalize(u["name"])]
    known = found[0] if len(found) == 1 else None
    payload = {"customer_id": str(known["id"]) if known else None, "customer_name": known["name"] if known else name, "amount": amount.pop(),
               "due": due.isoformat(), "description": (a.get("description") or "")[:300], "source": "photo" if s.event.get("has_attachment") else "text"}
    aid = c.val("insert into approvals (business_id, kind, customer_id, payload) values (%s,'invoice_draft',%s,%s) returning id",
                c.business_id, known["id"] if known else None, payload)
    new = "" if known else " (new customer)" if not found else " (several customers have this name; a new one will be made)"
    outbox.to_owner(s.app, c, f"Invoice draft\nCustomer: {payload['customer_name']}{new}\nAmount: {fmt(payload['amount'])} birr\n"
                              f"Due: {messages.day(due, 'en')}" + (f"\nFor: {payload['description']}" if payload["description"] else ""),
                    [[["Confirm", f"ap:{aid}:yes"], ["Discard", f"ap:{aid}:no"]]], kind="approval")
    s.state["drafted"] = True
    return {"ok": True, "approval_id": str(aid), "_customer": known["id"] if known else None}


def _waive_or_discount(s, c, a):
    item = _item(s, c, a["invoice_code"])
    inv = c.one("select i.*, u.name from invoices i join customers u on u.id = i.customer_id where i.id = %s", item.invoice_id)
    amount = nlu.resolve_amount(_quoted(a["amount_text"], s.message) or "", inv["balance"], s.app.clock.today())
    if not amount or amount > inv["balance"]:
        raise Refused(f"the amount must be between 1 and {fmt(inv['balance'])} birr")
    aid = c.val("insert into approvals (business_id, kind, customer_id, payload) values (%s,'waiver',%s,%s) returning id", c.business_id, inv["customer_id"],
                {"invoice_id": str(inv["id"]), "code": inv["code"], "amount": amount, "reason": (a.get("reason") or "")[:300]})
    outbox.to_owner(s.app, c, f"Take {fmt(amount)} birr off {inv['code']} for {inv['name']}? It would then owe {fmt(inv['balance'] - amount)} birr.",
                    [[["Approve", f"ap:{aid}:yes"], ["Decline", f"ap:{aid}:no"]]], kind="approval")
    s.state["drafted"] = True
    return {"ok": True, "approval_id": str(aid), "_invoice": inv["id"], "_customer": inv["customer_id"]}
