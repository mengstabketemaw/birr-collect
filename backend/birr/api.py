"""The HTTP service."""

import hmac
import html
import json
import logging
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import forecast, ledger, links, owner, payments, telegram
from . import tick as ticks
from .app import App
from .audit import Run
from .config import Settings
from .providers.payments import BadSignature, verify

log = logging.getLogger("birr.api")


def same(a: str | None, b: str) -> bool:
    return hmac.compare_digest((a or "").encode(), b.encode())


async def raw_body(request: Request) -> bytes:
    """The exact bytes that were signed, before anything parses them."""
    return await request.body()


RawBody = Annotated[bytes, Depends(raw_body)]


class InvoiceIn(BaseModel):
    customer_id: UUID | None = None
    customer_name: str | None = Field(None, max_length=120)
    amount: int = Field(gt=0, le=10**13, strict=True, description="santim")
    due_date: date
    description: str | None = Field(None, max_length=300)


class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    contact_name: str | None = None
    phone: str | None = Field(None, pattern=r"^\+?\d{9,15}$")
    email: str | None = Field(None, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    language: str = Field("en", pattern="^(en|am|am-latn)$")


class OwnAccount(BaseModel):
    name: str | None = Field(None, max_length=120)
    last4: str | None = Field(None, pattern=r"^\d{4}$")


class PolicyIn(BaseModel):
    max_installments: int = Field(ge=2, le=12)
    min_first_percent: int = Field(ge=1, le=100)
    max_term_days: int = Field(ge=1, le=365)
    max_promise_days: int = Field(ge=1, le=90)
    own_accounts: list[OwnAccount]
    finco_enabled: bool


def create_api(app: App | None = None) -> FastAPI:
    app = app or App.build(Settings.from_env())
    s = app.settings
    api = FastAPI(title="Birr Collect", docs_url="/docs" if s.local else None, openapi_url="/openapi.json" if s.local else None)
    api.state.app = app
    api.add_middleware(CORSMiddleware, allow_origins=[s.web_url], allow_methods=["GET", "POST", "PUT"], allow_headers=["authorization", "content-type"])

    @api.get("/healthz")
    def healthz():
        with app.db.tx() as c:
            c.val("select 1")
        return {"ok": True, "llm": s.llm, "messenger": s.messenger, "payments": s.payment_provider}

    # ── Calls from outside. Each is verified before its body is read. ──

    @api.post("/webhooks/gateway")
    def gateway(request: Request, body: RawBody):
        try:
            notice = app.payments.verify_webhook(request.headers, body)
        except BadSignature as e:
            log.warning("gateway webhook dropped: %s", e)
            raise HTTPException(401, "bad signature") from None
        except (KeyError, ValueError):
            raise HTTPException(400, "malformed event") from None
        return {"result": payments.from_gateway(app, notice, via="webhook") if notice else "ignored"}

    @api.post("/ingest/finco")
    def finco(request: Request, body: RawBody):
        try:
            verify(s.finco_webhook_secret, request.headers.get("x-birr-signature"), body)
        except BadSignature as e:
            log.warning("finco webhook dropped: %s", e)
            raise HTTPException(401, "bad signature") from None
        try:
            return {"result": payments.from_finco(app, json.loads(body))}
        except (payments.BadPayload, json.JSONDecodeError) as e:
            raise HTTPException(400, str(e)) from None

    @api.post("/webhooks/telegram")
    def telegram_hook(update: dict, x_telegram_bot_api_secret_token: Annotated[str | None, Header()] = None):
        if not same(x_telegram_bot_api_secret_token, s.telegram_webhook_secret):
            raise HTTPException(401, "bad secret")
        return {"result": telegram.handle(app, update)}

    @api.post("/tasks/tick")
    def tick(x_tasks_secret: Annotated[str | None, Header()] = None):
        if not same(x_tasks_secret, s.tasks_secret):
            raise HTTPException(401, "bad secret")
        return ticks.tick(app)

    # ── Pay links ──

    @api.get("/pay/{token}")
    def pay(token: str):
        with app.db.tx() as c:
            business = c.val("select route_pay_token(%s)", token)
        link = links.open_link(app, business, token) if business else None
        if link is None:
            raise HTTPException(404, "no such link")
        if link["status"] == "paid":
            return HTMLResponse(page("Already paid", "<p>This payment has been received. Thank you!</p>"))
        if link["status"] == "cancelled":
            return HTMLResponse(page("Link no longer valid", "<p>The amount has changed. Please use the newest link, or write to us for one.</p>"), 410)
        return RedirectResponse(link["provider_url"], 303)

    if s.payment_provider == "sandbox" and s.app_env != "production":
        _sandbox(api, app)
    _owner_api(api, app)
    if s.local and s.messenger == "fake":
        from .dev import dev_routes
        dev_routes(api, app)
    return api


def page(title: str, body: str) -> str:
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>{title}</title>"
            "<style>body{font:16px/1.5 system-ui;max-width:26rem;margin:12vh auto;padding:0 1.25rem;color:#1c2430}"
            "button{font:inherit;padding:.7rem 1rem;width:100%;margin:.35rem 0;border-radius:.5rem;border:1px solid #1f6f54;background:#1f6f54;color:#fff;cursor:pointer}"
            "button.plain{background:#fff;color:#1f6f54}.amt{font-size:2rem;font-weight:650;margin:.25rem 0}small{color:#5b6675}</style>"
            f"<h1 style='font-size:1.15rem'>{title}</h1>{body}")


def _sandbox(api: FastAPI, app: App):
    from .money import fmt

    @api.get("/sandbox/pay/{ref}", response_class=HTMLResponse)
    def sandbox_page(ref: str):
        t = app.payments.get(ref)
        if t is None:
            raise HTTPException(404)
        if t["status"] == "success":
            return page("Paid", "<p>Payment complete. You can close this page.</p>")
        return page("Sandbox gateway", f"<small>Pretend payment, no real money</small><p class=amt>{fmt(t['amount'])} birr</p><p>{html.escape(t['description'] or '')}</p>"
                    "<form method=post><button name=callback value=yes>Pay</button>"
                    "<button class=plain name=callback value=lost>Pay, but lose the callback</button></form>")

    @api.post("/sandbox/pay/{ref}", response_class=HTMLResponse)
    async def sandbox_pay(ref: str, request: Request):
        from starlette.concurrency import run_in_threadpool
        form = await request.form()

        def go():
            headers, body = app.payments.pay(ref, None, app.clock.now())
            if form.get("callback") != "lost":
                payments.from_gateway(app, app.payments.verify_webhook(headers, body), via="webhook")
        try:
            await run_in_threadpool(go)
        except KeyError:
            raise HTTPException(404) from None
        return page("Paid", "<p>Payment complete. You can close this page.</p>")


def _owner_api(api: FastAPI, app: App):
    s = app.settings

    def business(authorization: Annotated[str | None, Header()] = None) -> UUID:
        """One owner per deployment for now: the token stands for the first business."""
        if not same((authorization or "").removeprefix("Bearer "), s.owner_api_token):
            raise HTTPException(401, "sign in")
        with app.db.tx() as c:
            b = c.val("select all_businesses() limit 1")
        if b is None:
            raise HTTPException(404, "no business yet; run python -m birr.seed")
        return b
    Business = Annotated[UUID, Depends(business)]

    @api.get("/api/dashboard")
    def dashboard(b: Business):
        today = app.clock.today()
        with app.db.tx(b) as c:
            items = ledger.open_items(c)
            aging = {"not_due": 0, "0-7": 0, "8-30": 0, "30+": 0}
            for i in items:
                late = (today - i.due_date).days
                aging["not_due" if late <= 0 else "0-7" if late <= 7 else "8-30" if late <= 30 else "30+"] += i.balance
            live = c.one(
                """select
                  (select coalesce(sum(amount),0)::bigint from payment_events where status = 'applied' and occurred_at > %(now)s - interval '7 days') as collected_7d,
                  (select round(avg((paid_at at time zone 'Africa/Addis_Ababa')::date - issued_on), 1)::float from invoices where status = 'paid' and paid_at > %(now)s - interval '90 days') as days_to_pay,
                  (select avg(((paid_at at time zone 'Africa/Addis_Ababa')::date <= due_date + 7 and status = 'paid')::int)::float from invoices
                     where status <> 'void' and due_date between %(today)s::date - 97 and %(today)s::date - 7) as paid_within_7d,
                  (select avg((status = 'kept')::int)::float from promises where status in ('kept','partly_kept','broken') and promised_on > %(today)s::date - 90) as promises_kept,
                  (select count(*) from match_reviews where created_at > %(now)s - interval '7 days' and candidates <> '[]') as questions_7d""".replace("%(now)s", "%s").replace("%(today)s", "%s"),
                app.clock.now(), app.clock.now(), today, today, today, app.clock.now())
            risk = c.q("""select u.id, u.name, u.risk_score, u.risk_band, u.risk_reasons, coalesce(sum(i.balance),0)::bigint as owed,
                            coalesce(sum(i.balance) filter (where i.due_date < %s),0)::bigint as overdue
                          from customers u left join invoices i on i.customer_id = u.id and i.status = 'open'
                          group by u.id order by u.risk_score desc, u.name""", today)
            fc = forecast.compute(app, c)
            proms = c.q("""select p.amount, p.promised_on, i.code, u.name from promises p join invoices i on i.id = p.invoice_id
                           join customers u on u.id = p.customer_id where p.status = 'open' order by p.promised_on""")
            biz = c.one("select name from businesses where id = %s", b)
        return {"business": biz["name"], "today": today, "outstanding": sum(i.balance for i in items), "aging": aging, "metrics": live,
                "risk": risk, "forecast": fc["weeks"], "promises": proms}

    @api.get("/api/invoices")
    def invoices(b: Business):
        with app.db.tx(b) as c:
            rows = c.q("""select i.id, i.code, i.amount, i.balance, i.due_date, i.issued_on, i.status, i.paid_at, i.description, i.source, i.disputed_at,
                            i.dispute_reason, u.id as customer_id, u.name as customer,
                            (select p.promised_on from promises p where p.invoice_id = i.id and p.status = 'open') as promised_on
                          from invoices i join customers u on u.id = i.customer_id order by (i.status = 'open') desc, i.due_date, i.code""")
            parts: dict = {}
            for n in c.q("""select n.invoice_id, n.seq, n.amount, n.balance, n.due_date from installments n join payment_plans p on p.id = n.plan_id
                            where p.status <> 'cancelled' order by n.seq"""):
                parts.setdefault(n.pop("invoice_id"), []).append(n)
        return [{**r, "installments": parts.get(r["id"], [])} for r in rows]

    @api.post("/api/invoices", status_code=201)
    def add_invoice(b: Business, x: InvoiceIn):
        with app.db.tx(b) as c:
            cid = x.customer_id
            if cid is None:
                if not (x.customer_name or "").strip():
                    raise HTTPException(422, "customer_id or customer_name is needed")
                cid = c.val("insert into customers (business_id, name) values (%s,%s) returning id", b, x.customer_name.strip())
            elif not c.one("select 1 from customers where id = %s", cid):
                raise HTTPException(404, "no such customer")
            inv = owner.create_invoice(app, c, cid, x.amount, x.due_date, x.description, "form")
            Run("owner_web").log(c, "create_invoice", {"amount": x.amount, "due": x.due_date.isoformat()}, {"code": inv["code"]}, customer_id=cid, invoice_id=inv["id"])
        return inv

    @api.get("/api/customers")
    def customers(b: Business):
        with app.db.tx(b) as c:
            rows = c.q("""select id, name, contact_name, phone, email, language, risk_score, risk_band, risk_reasons, opted_out,
                            telegram_chat_id is not null as on_telegram, link_code from customers order by name""")
        return [{**r, "invite": owner.invite_link(app, r)} for r in rows]

    @api.post("/api/customers", status_code=201)
    def add_customer(b: Business, x: CustomerIn):
        with app.db.tx(b) as c:
            return c.one("insert into customers (business_id, name, contact_name, phone, email, language) values (%s,%s,%s,%s,%s,%s) returning id, name",
                         b, x.name, x.contact_name, x.phone, x.email, x.language)

    @api.get("/api/customers/{cid}")
    def customer(b: Business, cid: UUID):
        with app.db.tx(b) as c:
            u = c.one("""select id, name, contact_name, phone, email, language, risk_score, risk_band, risk_reasons, opted_out,
                           telegram_chat_id is not null as on_telegram from customers where id = %s""", cid)
            if u is None:
                raise HTTPException(404)
            u["credit"] = ledger.customer_credit(c, cid)
            u["aliases"] = c.q("select kind, value, source from customer_aliases where customer_id = %s order by created_at", cid)
            u["timeline"] = c.q("""select a.id, a.run_id, a.event, a.prompt_version, a.tool, a.input, a.output, a.approval_id, a.created_at, a.payment_event_id, i.code,
                                     (a.tool = 'apply_payment' and e.status = 'applied' and e.customer_id = a.customer_id and a.id =
                                       (select max(id) from agent_actions x where x.payment_event_id = a.payment_event_id and x.tool = 'apply_payment')) as can_undo
                                   from agent_actions a left join invoices i on i.id = a.invoice_id left join payment_events e on e.id = a.payment_event_id
                                   where a.customer_id = %s order by a.id desc limit 200""", cid)
            u["messages"] = c.q("""select id, direction, channel, text, intent, kind, status, status_reason, created_at from interactions
                                   where customer_id = %s order by created_at desc limit 100""", cid)
        return u

    @api.get("/api/audit")
    def audit(b: Business, limit: int = 100):
        with app.db.tx(b) as c:
            return c.q("""select a.id, a.run_id, a.event, a.prompt_version, a.tool, a.input, a.output, a.approval_id, a.created_at, u.name as customer, u.id as customer_id, i.code
                          from agent_actions a left join customers u on u.id = a.customer_id left join invoices i on i.id = a.invoice_id
                          order by a.id desc limit %s""", max(1, min(limit, 500)))

    @api.get("/api/inbox")
    def inbox(b: Business):
        """What waits for the owner."""
        with app.db.tx(b) as c:
            return {"approvals": c.q("""select a.id, a.kind, a.payload, a.created_at, u.name as customer from approvals a left join customers u on u.id = a.customer_id
                                        where a.status = 'pending' order by a.created_at"""),
                    "reviews": c.q("""select r.id, r.candidates, r.created_at, e.amount, e.payer_name, e.payer_account_last4, e.reference, e.occurred_at
                                      from match_reviews r join payment_events e on e.id = r.payment_event_id where r.status = 'open' order by r.created_at""")}

    # The same code as the Telegram buttons, so both places behave alike.
    @api.post("/api/approvals/{aid}/{choice}")
    def approval(b: Business, aid: UUID, choice: str):
        if choice not in ("yes", "no"):
            raise HTTPException(422)
        return {"message": owner.on_button(app, b, f"ap:{aid}:{choice}")}

    @api.post("/api/reviews/{rid}/{choice}")
    def review(b: Business, rid: UUID, choice: str):
        if not (choice.isdigit() or choice == "not" or choice.startswith("customer:")):
            raise HTTPException(422)
        data = f"mc:{rid}:{choice.removeprefix('customer:')}" if choice.startswith("customer:") else f"mr:{rid}:{choice}"
        return {"message": owner.on_button(app, b, data)}

    @api.post("/api/payments/{eid}/undo")
    def undo(b: Business, eid: UUID):
        return {"message": owner.on_button(app, b, f"un:{eid}")}

    @api.post("/api/invoices/{iid}/resume")
    def resume(b: Business, iid: UUID):
        return {"message": owner.on_button(app, b, f"dr:{iid}")}

    @api.get("/api/policy")
    def get_policy(b: Business):
        with app.db.tx(b) as c:
            return c.one("""select p.max_installments, p.min_first_percent, p.max_term_days, p.max_promise_days, p.own_accounts, p.ladders,
                              p.quiet_start, p.quiet_end, b.finco_enabled from policy p join businesses b on b.id = p.business_id""")

    @api.put("/api/policy")
    def put_policy(b: Business, x: PolicyIn):
        own = [a.model_dump(exclude_none=True) for a in x.own_accounts if a.name or a.last4]
        with app.db.tx(b) as c:
            c.run("update policy set max_installments = %s, min_first_percent = %s, max_term_days = %s, max_promise_days = %s, own_accounts = %s",
                  x.max_installments, x.min_first_percent, x.max_term_days, x.max_promise_days, Jsonb(own))
            c.run("update businesses set finco_enabled = %s where id = %s", x.finco_enabled, b)
            Run("owner_web").log(c, "change_policy", x.model_dump(), {})
        return {"ok": True}

