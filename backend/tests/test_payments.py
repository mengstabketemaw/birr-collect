"""Both roads into the ledger: signatures, retries, lost callbacks, matching."""

import json

from conftest import OWNER
from psycopg.types.json import Jsonb

from birr.providers.payments import sign


def remind(w, code):
    w.owner_says(f"remind {code}")


def test_pay_link_closes_the_invoice_and_thanks_the_customer(w):
    u = w.customer(lang="am")
    code = w.invoice(u, 10000)
    remind(w, code)
    assert w.pay_link(code).status_code == 200
    assert w.inv(code)["status"] == "paid"
    assert "10,000 ብር ደርሶናል" in w.to(u)[-1].text and "ተከፍሏል" in w.to(u)[-1].text


def webhook(w, ref, amount, event="evt_1", secret=None, when=None, kind="payment.success"):
    body = json.dumps({"type": kind, "event_id": event, "ref": ref, "amount": amount, "payer_name": None, "paid_at": w.app.clock.now().isoformat()}).encode()
    return w.http.post("/webhooks/gateway", content=body, headers={"content-type": "application/json", "x-gateway-signature": sign(secret or w.app.settings.gateway_webhook_secret, body, when)})


def test_gateway_webhook_is_verified_and_applied_once(w):
    u = w.customer()
    code = w.invoice(u, 100)
    remind(w, code)
    ref = w.link(code)["provider_ref"]
    assert webhook(w, ref, 10000, secret="wrong").status_code == 401
    assert webhook(w, ref, 10000, when=1_700_000_000).status_code == 401, "an old signature"
    assert w.http.post("/webhooks/gateway", content=b"{}", headers={"content-type": "application/json"}).status_code == 401
    assert webhook(w, ref, 10000, kind="payment.failed").json()["result"] == "ignored"
    assert w.inv(code)["balance"] == 10000
    assert webhook(w, ref, 10000).json()["result"] == "applied"
    assert [webhook(w, ref, 10000).json()["result"] for _ in range(3)] == ["duplicate"] * 3
    assert len(w.all("select * from allocations")) == 1
    assert webhook(w, "sbx_unknown", 10000, event="evt_2").json()["result"] == "unknown link"


def test_lost_callback_is_found_by_status_query_after_15_minutes(w):
    u = w.customer()
    code = w.invoice(u, 100)
    remind(w, code)
    ref = w.link(code)["provider_ref"]
    w.pay_link(code, callback="lost")
    w.at("2026-12-21T10:10")
    w.tick()
    assert w.inv(code)["status"] == "open"
    w.at("2026-12-21T10:16")
    assert w.tick()["links"] == 1
    assert w.inv(code)["status"] == "paid"
    # The webhook turns up after all: same event, so nothing changes.
    n = w.app.payments.query_status(ref)
    assert webhook(w, ref, n.amount, event=n.event_id).json()["result"] == "duplicate"


def test_replaced_link_stops_working(w):
    u = w.customer()
    code = w.invoice(u, 100)
    remind(w, code)
    old = w.link(code)
    w.finco(40, "Abebe Kebede", "****3245", reference=code)
    assert w.http.get(f"/pay/{old['token']}", follow_redirects=False).status_code == 410


def test_finco_needs_a_signature_and_drops_the_rest(w):
    u = w.customer()
    code = w.invoice(u, 100)
    body = b'{"record": {}}'
    r = lambda sig: w.http.post("/ingest/finco", content=body, headers={"content-type": "application/json", **({"x-birr-signature": sig} if sig else {})})  # noqa: E731
    assert r(None).status_code == 401 and r(sign("wrong", body)).status_code == 401
    assert r(sign(w.app.settings.finco_webhook_secret, body)).status_code == 400
    assert w.finco(100, "Abebe Kebede", kind="debit") == "not a credit"
    assert w.finco(100, "Abebe Kebede", kind="loan_draw") == "not a credit"
    assert w.finco(100, "Abebe Kebede", user="33333333-3333-4333-8333-333333333333") == "no business for this Finco user"
    assert w.finco(100, "Abebe Kebede", at="2026-10-01T10:00") == "too old"
    assert w.inv(code)["balance"] == 10000 and w.all("select * from payment_events") == []


def test_name_and_amount_match_by_themselves_once(w):
    u = w.customer("አበበ ከበደ", lang="am")
    code = w.invoice(u, 5000)
    assert w.finco(5000, "Abebe Kebede Alemu", "****8470", id="m1") == "applied"
    assert w.finco(5000, "Abebe Kebede Alemu", "****8470", id="m1") == "duplicate"
    assert w.inv(code)["status"] == "paid" and len(w.to(u)) == 1
    assert {(a["kind"], a["value"]) for a in w.all("select kind, value from customer_aliases")} == {("name", "Abebe Kebede Alemu"), ("phone_last4", "8470")}


def test_unsure_credit_asks_and_learns_the_alias(w):
    a, b = w.customer("Selam Market"), w.customer("Hana Suk")
    ia, ib = w.invoice(a, 3000), w.invoice(b, 3000)
    assert w.finco(3000, "Samuel Worku", "****1111") == "review"
    q = w.owner_inbox()[-1]
    labels = [t for row in q.buttons for t, _ in row]
    assert labels == [f"Hana Suk · {ib}", f"Selam Market · {ia}", "Someone else", "Not a customer payment"]
    assert w.to(a) == w.to(b) == []
    w.press("Hana Suk")
    assert w.inv(ib)["status"] == "paid" and w.inv(ia)["status"] == "open"
    # The same payer needs no question next time.
    again = w.invoice(b, 1700)
    assert w.finco(1700, "Samuel Worku", "****1111") == "applied" and w.inv(again)["status"] == "paid"


def test_someone_else_and_not_a_customer(w):
    a = w.customer("Selam Market")
    code = w.invoice(a, 3000)
    w.finco(1234, "Samuel Worku")
    w.press("Someone else")
    w.press("Selam Market")
    assert w.inv(code)["balance"] == 300000 - 123400
    w.finco(50, "Lottery")
    w.press("Not a customer payment")
    assert w.one("select status from payment_events order by created_at desc limit 1")["status"] == "not_customer"


def test_own_accounts_are_dropped(w):
    code = w.invoice(w.customer("Mulugeta Assefa Store"), 500)
    with w.tx() as c:
        c.run("update policy set own_accounts = %s", Jsonb([{"name": "Mulugeta Assefa", "last4": "4321"}]))
    assert w.finco(500, "Mulugeta Assefa", "****4321") == "own transfer"
    assert w.inv(code)["balance"] == 50000 and w.owner_inbox() == []


def test_payer_name_arriving_later_answers_the_question(w):
    u = w.customer("Hana Bekele")
    code = w.invoice(u, 900)
    assert w.finco(900, "Zemen Bank", id="m9") == "review"
    old = w.owner_inbox()[-1]
    assert w.finco(900, "Hana Bekele Girma", id="m9", description="Zemen Bank", op="UPDATE") == "applied"
    assert w.inv(code)["status"] == "paid"
    w.press("Hana Bekele", old)  # a tap on the outdated question does nothing
    assert len(w.all("select * from allocations")) == 1


def test_undo_reopens_forgets_the_alias_and_asks_again(w):
    a, b = w.customer("Selam Market"), w.customer("Hana Suk")
    ia, ib = w.invoice(a, 3000), w.invoice(b, 3000)
    w.finco(3000, "Samuel Worku")
    w.press("Selam Market")
    w.press("Undo")
    assert w.inv(ia)["status"] == "open" and w.all("select * from customer_aliases") == []
    w.press("Choose a customer")
    w.press("Hana Suk")
    assert w.inv(ib)["status"] == "paid" and w.inv(ia)["status"] == "open"
    assert OWNER not in [m.to for m in w.to(a)]


def test_overpayment_is_kept_as_credit_and_said_so(w):
    u = w.customer("Abebe Kebede")
    code = w.invoice(u, 1000)
    assert w.finco(1500, "Abebe Kebede", reference=code) == "applied"
    assert "500 birr is kept as credit" in w.to(u)[-1].text
