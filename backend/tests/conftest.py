"""Real Postgres for every test. Locally each worker starts its own throwaway
server; CI passes TEST_ADMIN_URL. The app connects as birr_app, so row-level
security is on in every test."""

import json
import os
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from itertools import count
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from birr.api import create_api
from birr.app import App
from birr.clock import ADDIS, Clock
from birr.config import Settings
from birr.db import migrate
from birr.providers.payments import sign

TODAY = date(2026, 12, 21)  # a Monday
FINCO_USER = "22222222-2222-4222-8222-222222222222"
OWNER = 9001


def when(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ADDIS)


@pytest.fixture(scope="session")
def server():
    """An admin conninfo with a migrated 'birr_template' database."""
    if url := os.environ.get("TEST_ADMIN_URL"):
        worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        yield _prepare(url, f"birr_template_{worker}")
        return
    if not shutil.which("initdb"):
        found = sorted(__import__("glob").glob("/usr/lib/postgresql/*/bin"))
        os.environ["PATH"] = f"{found[-1]}:{os.environ['PATH']}"
    home = tempfile.mkdtemp(prefix="birr-pg-")
    try:
        subprocess.run(["initdb", "-D", f"{home}/d", "-U", "postgres", "--auth=trust", "--encoding=UTF8", "--locale=C", "-N"], check=True, capture_output=True)
        subprocess.run(["pg_ctl", "-D", f"{home}/d", "-w", "-l", f"{home}/log", "-o", f"-k {home} -c listen_addresses='' -c fsync=off -c full_page_writes=off", "start"],
                       check=True, stdout=subprocess.DEVNULL)
        yield _prepare(f"host={home} user=postgres dbname=postgres", "birr_template")
    finally:
        subprocess.run(["pg_ctl", "-D", f"{home}/d", "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(home, ignore_errors=True)


def _prepare(url: str, template: str) -> tuple[str, str]:
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"drop database if exists {template} with (force)")
        c.execute(f"create database {template}")
        # Roles are shared by the whole server, so parallel workers take turns.
        c.execute("select pg_advisory_lock(8472)")
        migrate(make_conninfo(url, dbname=template))
        c.execute("alter role birr_app login password 'birr_app'")
    return url, template


@pytest.fixture
def db_url(server):
    url, template = server
    name = "t_" + uuid4().hex[:12]
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"create database {name} template {template}")
    yield make_conninfo(url, dbname=name)
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"drop database {name} with (force)")


class World:
    """A business with fakes around it, and short ways to make things happen."""

    def __init__(self, admin_url: str):
        self.admin_url = admin_url
        s = Settings(database_url=make_conninfo(admin_url, user="birr_app", password="birr_app"), public_url="http://test")
        self.app = App.build(s, Clock(when("2026-12-21T10:00")))
        self.http = TestClient(create_api(self.app))
        self.auth = {"Authorization": f"Bearer {s.owner_api_token}"}
        self._ids, self._chats = count(1), count(2001)
        with psycopg.connect(admin_url) as c:
            self.b = c.execute("insert into birr.businesses (name, owner_name, owner_chat_id, finco_user_id) values ('Supply', 'Mulugeta Assefa', %s, %s) returning id",
                               [OWNER, FINCO_USER]).fetchone()[0]
            c.execute("insert into birr.policy (business_id) values (%s)", [self.b])

    # ── data ──
    def tx(self):
        return self.app.db.tx(self.b)

    def customer(self, name="Abebe Kebede", lang="en", chat=True, **extra) -> UUID:
        with self.tx() as c:
            cid = c.val("insert into customers (business_id, name, language, telegram_chat_id) values (%s,%s,%s,%s) returning id",
                        self.b, name, lang, next(self._chats) if chat else None)
            for k, v in extra.items():
                c.run(f"update customers set {k} = %s where id = %s", v, cid)
        return cid

    def invoice(self, cid, birr, due="2026-12-21", issued="2026-12-01") -> str:
        from birr.owner import create_invoice
        with self.tx() as c:
            inv = create_invoice(self.app, c, cid, round(birr * 100), date.fromisoformat(due), None, "seed")
            c.run("update invoices set issued_on = %s where id = %s", date.fromisoformat(issued), inv["id"])
        return inv["code"]

    def one(self, sql, *a):
        with self.tx() as c:
            return c.one(sql, *a)

    def all(self, sql, *a):
        with self.tx() as c:
            return c.q(sql, *a)

    def inv(self, code):
        return self.one("select * from invoices where code = %s", code)

    # ── time ──
    def at(self, text: str):
        self.app.clock.set(when(text))

    def tick(self):
        from birr.tick import tick
        out = tick(self.app)[str(self.b)]
        assert "failed" not in out.values(), out
        return out

    # ── Telegram ──
    def chat(self, cid) -> int:
        return self.one("select telegram_chat_id from customers where id = %s", cid)["telegram_chat_id"]

    def _update(self, u):
        r = self.http.post("/webhooks/telegram", json={"update_id": next(self._ids), **u},
                           headers={"x-telegram-bot-api-secret-token": self.app.settings.telegram_webhook_secret})
        assert r.status_code == 200, r.text
        return r.json()["result"]

    def says(self, cid, text):
        """A customer writes; returns what they get back."""
        n = len(self.app.messenger.sent)
        chat = self.chat(cid)
        self._update({"message": {"chat": {"id": chat, "type": "private"}, "text": text}})
        return [m.text for m in self.app.messenger.sent[n:] if m.to == str(chat)]

    def owner_says(self, text, **extra):
        n = len(self.app.messenger.sent)
        self._update({"message": {"chat": {"id": OWNER, "type": "private"}, "text": text, **extra}})
        return self.app.messenger.sent[n:]

    def to(self, chat) -> list:
        return [m for m in self.app.messenger.sent if m.to == str(chat if not isinstance(chat, UUID) else self.chat(chat))]

    def owner_inbox(self):
        return self.to(OWNER)

    def press(self, label, message=None):
        """The owner taps the button with this label on their newest message that has it."""
        for m in ([message] if message else reversed(self.owner_inbox())):
            for row in m.buttons or []:
                for text, data in row:
                    if label in text:
                        self._update({"callback_query": {"id": "q", "data": data, "message": {"chat": {"id": OWNER}}}})
                        return
        raise AssertionError(f"no button {label!r}")

    # ── money ──
    def finco(self, birr, name=None, account=None, *, id=None, source="telebirr", kind="transfer_in", at=None, reference="DJ87GGGGG1", description=None, user=FINCO_USER, op="INSERT"):
        parsed = {"rule_id": f"{source}.{kind}", "source": source, "kind": kind, "amount": round(birr * 100), "fee": 0, "balance": 1, "outstanding": None,
                  "counterparty": name, "counterparty_account": account, "account": None, "reference": reference, "target_number": None,
                  "description": description, "occurred_at": (when(at) if at else self.app.clock.now()).isoformat()}
        body = json.dumps({"type": op, "table": "messages", "record": {"user_id": user, "id": id or uuid4().hex, "received_at": 1, "parsed": json.dumps(parsed), "updated_at": 1, "deleted": 0}}).encode()
        r = self.http.post("/ingest/finco", content=body, headers={"content-type": "application/json", "x-birr-signature": sign(self.app.settings.finco_webhook_secret, body)})
        assert r.status_code == 200, r.text
        return r.json()["result"]

    def link(self, code) -> dict:
        return self.one("select l.* from payment_links l join invoices i on i.id = l.invoice_id where i.code = %s and l.status = 'active' order by l.created_at desc limit 1", code)

    def pay_link(self, code, callback="yes"):
        link = self.link(code)
        self.http.get(f"/pay/{link['token']}", follow_redirects=False)
        return self.http.post(f"/sandbox/pay/{link['provider_ref']}", data={"callback": callback})


@pytest.fixture
def w(db_url):
    world = World(db_url)
    yield world
    world.app.db.close()
