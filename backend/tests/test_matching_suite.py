"""Recorded SMS → Finco's parser → signed webhook → matcher, against seeded
invoices. The bar: no credit is ever applied to the wrong customer."""

import json
from pathlib import Path

import pytest
from conftest import FINCO_USER
from psycopg.types.json import Jsonb

from birr.providers.payments import sign

HERE = Path(__file__).parent / "suites"
SUITE = json.loads((HERE / "matching.json").read_text())
ROWS = json.loads((HERE / "matching.rows.json").read_text())


def seed(w):
    with w.tx() as c:
        c.run("update policy set own_accounts = %s", Jsonb(SUITE["own_accounts"]))
    for u in SUITE["customers"]:
        cid = w.customer(u["name"], contact_name=u["contact"], phone=u["phone"])
        codes = [w.invoice(cid, birr, due) for birr, due in u["invoices"]]
        with w.tx() as c:
            for kind, value in u.get("known", []):
                c.run("insert into customer_aliases (business_id, customer_id, kind, value, source) values (%s,%s,%s,%s,'owner')", w.b, cid, kind, value)
            if p := u.get("promise"):
                c.run("insert into promises (business_id, customer_id, invoice_id, amount, promised_on) select business_id, customer_id, id, %s, %s from invoices where code = %s", p[0] * 100, p[1], codes[0])


@pytest.mark.parametrize("n", range(len(SUITE["cases"])), ids=[c["name"] for c in SUITE["cases"]])
def test_credit(w, n):
    case, parsed = SUITE["cases"][n], ROWS[n]
    assert parsed["outcome"] == "parsed"
    seed(w)
    body = json.dumps({"type": "INSERT", "table": "messages", "record": {"user_id": FINCO_USER, **parsed["row"]}}).encode()
    r = w.http.post("/ingest/finco", content=body, headers={"x-birr-signature": sign(w.app.settings.finco_webhook_secret, body)}).json()["result"]
    got = {"applied": "auto", "review": "ask", "own transfer": "own", "not a credit": "dropped"}[r]
    credited = w.all("select distinct u.name from payment_events e join customers u on u.id = e.customer_id where e.status = 'applied'")
    if got == "auto":
        assert [x["name"] for x in credited] == [case["truth"]], "WRONG AUTOMATIC MATCH"
    else:
        assert credited == []
    assert got == case["expect"]
    if got == "ask" and case["truth"]:
        assert any(case["truth"] in label for row in w.owner_inbox()[-1].buttons for label, _ in row), "the right answer must be one tap away"


def test_invoice_code_in_the_reference_is_decisive(w):
    seed(w)
    # No Ethiopian bank SMS shows the payer's note today, so this one isn't a recorded message.
    assert w.finco(3000, "Samuel Worku", "****1111", description="for BC-1007") == "applied"
    assert w.one("select i.code from allocations a join invoices i on i.id = a.invoice_id")["code"] == "BC-1007"
    assert w.finco(100, "Samuel Worku", description="BC-1001 BC-1002") == "review", "two customers' codes"


def test_few_questions():
    ours = [c for c in SUITE["cases"] if c["truth"]]
    asked = sum(c["expect"] == "ask" for c in ours)
    print(f"{asked} of {len(ours)} customer credits need the owner")
    assert asked / len(ours) <= 0.35
