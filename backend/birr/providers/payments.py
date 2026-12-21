"""Road 1: payment gateways. One interface; the sandbox is the only one built.
telebirr or CBE Birr merchant APIs can be added behind it later."""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import uuid4


class BadSignature(Exception):
    pass


def sign(secret: str, body: bytes, now: float | None = None) -> str:
    """'t=<unix seconds>,v1=<hmac-sha256 of "t.body">'. The time is signed too, so an old call can't be replayed."""
    t = str(int(now if now is not None else time.time()))
    return f"t={t},v1=" + hmac.new(secret.encode(), t.encode() + b"." + body, hashlib.sha256).hexdigest()


def verify(secret: str, header: str | None, body: bytes, *, tolerance: int = 300, now: float | None = None) -> None:
    try:
        parts = dict(p.split("=", 1) for p in (header or "").split(","))
        t, given = int(parts["t"]), parts["v1"]
    except (ValueError, KeyError):
        raise BadSignature("missing or malformed signature") from None
    want = hmac.new(secret.encode(), str(t).encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want.encode(), given.encode()):
        raise BadSignature("signature does not match")
    if abs((now if now is not None else time.time()) - t) > tolerance:
        raise BadSignature("signature is too old")


@dataclass
class Link:
    ref: str
    url: str


@dataclass
class PaymentNotice:
    """A successful payment, as told by a webhook or by a status query. Both
    carry the same event_id, so whichever comes second is a duplicate."""
    event_id: str
    ref: str
    amount: int
    payer_name: str | None
    paid_at: datetime


class PaymentProvider(Protocol):
    name: str

    def create_link(self, amount: int, description: str) -> Link: ...
    def verify_webhook(self, headers, body: bytes) -> PaymentNotice | None:
        """Raises BadSignature. None for events that aren't a successful payment."""
    def query_status(self, ref: str) -> PaymentNotice | None: ...


class SandboxProvider:
    """A pretend gateway. Its memory is the `sandbox` schema, which nothing else reads."""

    name = "sandbox"
    header = "x-gateway-signature"

    def __init__(self, db, secret: str, public_url: str):
        self.db, self.secret, self.public_url = db, secret, public_url

    def create_link(self, amount: int, description: str) -> Link:
        ref = "sbx_" + uuid4().hex
        with self.db.tx() as c:
            c.run("insert into sandbox.transactions (provider_ref, amount, description) values (%s,%s,%s)", ref, amount, description)
        return Link(ref, f"{self.public_url}/sandbox/pay/{ref}")

    def verify_webhook(self, headers, body: bytes) -> PaymentNotice | None:
        verify(self.secret, headers.get(self.header), body)
        d = json.loads(body)
        if d.get("type") != "payment.success":
            return None
        return PaymentNotice(d["event_id"], d["ref"], int(d["amount"]), d.get("payer_name"), datetime.fromisoformat(d["paid_at"]))

    def query_status(self, ref: str) -> PaymentNotice | None:
        with self.db.tx() as c:
            r = c.one("select * from sandbox.transactions where provider_ref = %s and status = 'success'", ref)
        return PaymentNotice(r["event_id"], ref, r["amount"], r["payer_name"], r["paid_at"]) if r else None

    # ── What happens on the gateway's side ──
    def get(self, ref: str) -> dict | None:
        with self.db.tx() as c:
            return c.one("select * from sandbox.transactions where provider_ref = %s", ref)

    def pay(self, ref: str, payer_name: str | None, when: datetime) -> tuple[dict, bytes]:
        """The customer pays. Returns the signed webhook a real gateway would now send."""
        with self.db.tx() as c:
            c.run("""update sandbox.transactions set status = 'success', event_id = %s, payer_name = %s, paid_at = %s
                     where provider_ref = %s and status = 'pending'""", "evt_" + uuid4().hex, payer_name, when, ref)
        n = self.query_status(ref)
        if n is None:
            raise KeyError(ref)
        body = json.dumps({"type": "payment.success", "event_id": n.event_id, "ref": ref, "amount": n.amount,
                           "payer_name": n.payer_name, "paid_at": n.paid_at.isoformat()}).encode()
        return {self.header: sign(self.secret, body)}, body
