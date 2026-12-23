"""The whole demo on seed data, and the simulation."""

import json
from pathlib import Path

import psycopg
from conftest import TODAY, when
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from birr import simulate
from birr.api import create_api
from birr.app import App
from birr.clock import Clock
from birr.config import Settings
from birr.demo import Demo
from birr.seed import seed


def as_finco_would(sms):
    """The bridge isn't built in this test; matching.rows.json covers the real parser."""
    import re
    m = re.search(r"received ETB ([\d,.]+) from (.+?)\(2519\*\*\*\*(\d{4})\)", sms["body"])
    p = {"rule_id": "telebirr.transfer_in.person", "source": "telebirr", "kind": "transfer_in", "amount": int(m[1].replace(",", "").replace(".", "")), "counterparty": m[2],
         "counterparty_account": "****" + m[3], "reference": "X", "description": None, "occurred_at": sms["received_at"]}
    return {"id": sms["body"][-40:] + m[1] + m[2], "parsed": json.dumps(p), "deleted": 0}


def test_demo_runs_from_photo_to_paid(db_url):
    with psycopg.connect(db_url, row_factory=dict_row) as c:
        seed(c, when("2026-12-21T09:00"))
    s = Settings(database_url=make_conninfo(db_url, user="birr_app", password="birr_app"), public_url="http://test")
    app = App.build(s, Clock(when("2026-12-21T09:00")))
    lines = []
    Demo(TestClient(create_api(app)), s, parse=as_finco_would, say=lines.append).run(TODAY)
    out = "\n".join(lines)
    assert out.count("[Approve]") == 1 and "I'll remember Samuel Worku" in out
    app.db.close()


def test_owner_api_needs_the_token(w):
    paths = [r for r in w.http.get("/openapi.json").json()["paths"] if r.startswith("/api/")]
    assert len(paths) >= 10
    for p in paths:
        for method in ("get", "post", "put"):
            assert getattr(w.http, method)(p.replace("{", "").replace("}", "")).status_code in (401, 405, 422), p
    assert w.http.get("/api/dashboard", headers=w.auth).status_code == 200
    assert w.http.post("/tasks/tick").status_code == 401 and w.http.post("/webhooks/telegram", json={}).status_code == 401


def test_server_refuses_weak_secrets_outside_local():
    import pytest
    with pytest.raises(RuntimeError, match="GATEWAY_WEBHOOK_SECRET"):
        Settings(app_env="production")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        Settings(llm="gemini")


def test_simulation_runs_and_respects_stop_conditions():
    r = simulate.compare(20)
    print(r)
    assert all(0.5 < x["collected"] <= 1 for x in r.values())
    assert simulate.run(1, True) == simulate.run(1, True), "same seed, same result"


def test_no_text_of_an_sms_is_in_the_rows():
    rows = (Path(__file__).parent / "suites/matching.rows.json").read_text()
    assert "Dear Mulugeta" not in rows and "Thank you" not in rows
