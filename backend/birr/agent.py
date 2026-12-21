"""One event, one bounded run: context → model → guard → tools → audit."""

import logging
from uuid import UUID

from . import facts, ledger, messages, nlu, outbox
from .audit import Run
from .clock import ADDIS
from .llm import Decision
from .money import fmt
from .tools import Session, declarations, execute

log = logging.getLogger("birr.agent")
MAX_CALLS = 5


def _context(app, c, event: dict, customer_id: UUID | None) -> tuple[dict, UUID | None]:
    now = app.clock.now()
    ctx: dict = {"event": {k: v for k, v in event.items() if k not in ("interaction_id", "item_id")},
                 "today": now.date().isoformat(), "weekday": f"{now:%A}", "time": f"{now:%H:%M}"}
    p = c.one("select * from policy")
    ctx["policy"] = {"max_installments": p["max_installments"], "min_first_percent": p["min_first_percent"], "max_term_days": p["max_term_days"]}
    if customer_id is None:
        ctx["customers"] = [r["name"] for r in c.q("select name from customers order by name limit 200")]
        return ctx, None
    u = c.one("select * from customers where id = %s", customer_id)
    ctx["customer"] = {"name": u["contact_name"] or u["name"], "language": u["language"], "risk_band": u["risk_band"]}
    whole = {r["id"]: r["balance"] for r in c.q("select id, balance from invoices where customer_id = %s and status = 'open'", customer_id)}
    ctx["open_items"] = [{"code": i.code, "installment": i.seq, "balance": i.balance, "invoice_balance": whole[i.invoice_id], "balance_text": f"{fmt(i.balance)} birr",
                          "due": i.due_date.isoformat(), "due_text": messages.day(i.due_date, u["language"])} for i in ledger.open_items(c, customer_id)]
    ctx["promises"] = [{"code": r["code"], "amount": f"{fmt(r['amount'])} birr", "date": r["promised_on"].isoformat()} for r in c.q(
        "select p.*, i.code from promises p join invoices i on i.id = p.invoice_id where p.customer_id = %s and p.status = 'open'", customer_id)]
    recent = c.q("""select direction, text, intent, created_at from interactions where customer_id = %s and id is distinct from %s
                    and status in ('received','sent') order by created_at desc limit 10""", customer_id, event.get("interaction_id"))
    ctx["recent"] = [{"from": "customer" if r["direction"] == "in" else "us", "text": r["text"][:500],
                      "at": f"{r['created_at'].astimezone(ADDIS):%Y-%m-%d %H:%M}"} for r in reversed(recent)]
    focus = c.one("""select i.id, i.code from interactions m join invoices i on i.id = m.invoice_id where m.customer_id = %s
                     and m.direction = 'out' and i.status = 'open' order by m.created_at desc limit 1""", customer_id)
    ctx["focus"] = focus["code"] if focus else None
    return ctx, focus["id"] if focus else None


def run(app, business_id: UUID, event: dict, customer_id: UUID | None = None, attachment: tuple[bytes, str] | None = None) -> tuple[Session, str | None]:
    """Returns the session and the model's closing words, if any."""
    s = Session(app, Run(event["type"], app.llm.version), event, customer_id)
    with app.db.tx(business_id) as c:
        ctx, s.focus = _context(app, c, event, customer_id)
    tools, turns, used, words = declarations(event["type"]), [], 0, None
    while used < MAX_CALLS:
        try:
            d: Decision = app.llm.decide(ctx, tools, turns, attachment)
        except Exception as e:
            # Quota, network, a malformed answer: the fixed wording carries on.
            log.warning("model failed: %s", type(e).__name__)
            s.state["model_failed"] = True
            with app.db.tx(business_id) as c:
                s.run.log(c, "model_error", {}, {"error": type(e).__name__}, customer_id=customer_id)
            break
        words = d.text or words
        if not d.calls:
            break
        results = []
        for call in d.calls:
            if used >= MAX_CALLS:
                results.append({"refused": "no tool calls left in this run"})
                continue
            used += 1
            with app.db.tx(business_id) as c:
                results.append(execute(s, c, call.name, call.args))
        turns.append((d, results))
    return s, words


# ── A customer wrote ────────────────────────────────────────────────────────

def on_customer_message(app, business_id: UUID, customer_id: UUID, text: str, channel: str = "telegram", interaction_id: UUID | None = None) -> None:
    text = text.strip()[:2000]
    with app.db.tx(business_id) as c:
        if interaction_id is None:
            interaction_id = record_incoming(c, customer_id, text, channel)
        code = Run("customer_message")
        u = c.one("select * from customers where id = %s for update", customer_id)
        name = u["contact_name"] or u["name"]
        if nlu.is_stop(text):
            c.run("update customers set opted_out = true where id = %s", customer_id)
            c.run("update interactions set intent = 'stop' where id = %s", interaction_id)
            outbox.to_customer(app, c, customer_id, messages.text("stopped", u["language"]), kind="stopped")
            outbox.to_owner(app, c, f"{u['name']} asked for no more messages. Reminders to them are off.")
            code.log(c, "stop_messages", {"text": text}, {"opted_out": True}, customer_id=customer_id)
        elif u["opted_out"]:
            if nlu.is_start(text):
                c.run("update customers set opted_out = false where id = %s", customer_id)
                code.log(c, "start_messages", {"text": text}, {"opted_out": False}, customer_id=customer_id)
            else:
                outbox.to_owner(app, c, f"{u['name']} (messages are off) wrote: “{text[:500]}”")
        done = nlu.is_stop(text) or u["opted_out"]
    if not done:
        s, words = run(app, business_id, {"type": "customer_message", "text": text, "interaction_id": interaction_id}, customer_id)
        with app.db.tx(business_id) as c:
            _reply(app, c, s, words, name)
    outbox.flush(app, business_id)


def record_incoming(c, customer_id: UUID | None, text: str, channel: str) -> UUID:
    return c.val("""insert into interactions (business_id, customer_id, direction, channel, text, status, kind)
                    values (%s,%s,'in',%s,%s,'received',%s) returning id""", c.business_id, customer_id, channel, text, "message")


def _reply(app, c, s: Session, words: str | None, name: str) -> None:
    lang = s.state.get("language") or nlu.language_of(s.message)
    if s.state.get("model_failed") and "intent" not in s.state:
        outbox.to_owner(app, c, f"I couldn't read a message from {name}: “{s.message[:300]}”. Please answer them yourself.")
        return
    note = None
    fixed, allow = _fixed_reply(app, c, s, lang, name)
    # Where the wording carries the meaning (a plan isn't agreed yet, a
    # payment isn't confirmed), a refused or pending step uses the fixed text.
    if words and not s.state.get("plan") == "waiting":
        f = facts.for_customer(c, s.customer_id, app.clock.today())
        facts.allow(f, allow)
        bad = facts.problems(words, f)
        if nlu.language_of(words) != lang:
            bad.append(f"written in {nlu.language_of(words)}, not {lang}")
        if not bad:
            fixed = words
        else:
            note = "model text replaced: " + "; ".join(bad)
    sent = outbox.to_customer(app, c, s.customer_id, fixed, kind="reply", extra=allow)
    s.run.log(c, "reply", {"model_text": words}, {"text": fixed, "queued": sent is not None, **({"note": note} if note else {})}, customer_id=s.customer_id)


def _fixed_reply(app, c, s: Session, lang: str, name: str):
    st = s.state
    t = lambda key, **v: messages.text(key, lang, name=name, **v)  # noqa: E731
    nothing: dict = {}
    items = ledger.open_items(c, s.customer_id)
    if st.get("promise"):
        from datetime import date
        lines = [t("reply.promise", code=p["code"], amount=p["amount"], due=date.fromisoformat(p["date"])) for p in st["promise"]]
        return "\n".join(lines), nothing
    if st.get("dispute"):
        return t("reply.dispute", code=st["dispute"]), nothing
    if st.get("plan") == "waiting":
        return t("reply.plan_wait"), nothing
    if st.get("plan") == "limits":
        return t("reply.plan_limits", amount=st["first"], due=st["last_day"]), {"amounts": [st["first"]], "dates": [st["last_day"].isoformat()]}
    intent = st.get("intent")
    if not items:
        return t("reply.nothing_owed"), nothing
    if st.get("plan") == "ask" or intent == "plan_request":
        return t("reply.plan_ask"), nothing
    if intent == "promise":
        return t("reply.ask_date"), nothing
    if intent == "says_paid":
        return t("reply.says_paid"), nothing
    if intent == "question":
        from . import links
        lines = [t("reply.owed", total=sum(i.balance for i in items))]
        for i in items[:5]:
            lines += [t("reply.item", code=i.code, amount=i.balance, due=i.due_date), links.for_item(app, c, i)]
        return "\n".join(lines), nothing
    return t("reply.other"), nothing
