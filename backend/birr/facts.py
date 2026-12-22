"""The outbound check: a message to a customer may only contain amounts, dates,
invoice codes and links that the ledger agrees with right now, and may not
promise anything the owner hasn't approved."""

import re
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from . import ledger, nlu
from .money import fmt, parse_birr


@dataclass
class Facts:
    today: date
    amounts: set[int] = field(default_factory=set)
    dates: set[date] = field(default_factory=set)
    by_code: dict[str, tuple[set[int], set[date]]] = field(default_factory=dict)
    urls: set[str] = field(default_factory=set)
    payment_received: bool = False

    def add(self, code: str | None, amount: int | None = None, day: date | None = None):
        a, d = self.by_code.setdefault(code, (set(), set())) if code else (set(), set())
        for s in (a, self.amounts):
            if amount:
                s.add(amount)
        for s in (d, self.dates):
            if day:
                s.add(day)


def allow(f: Facts, extra: dict) -> None:
    """Figures code itself put into one message: {"amounts": [], "dates": [], "paid": {code: amount}, "received": true}."""
    f.amounts |= set(extra.get("amounts", []))
    f.dates |= {date.fromisoformat(d) for d in extra.get("dates", [])}
    for code, amount in extra.get("paid", {}).items():
        f.add(code, amount)
    f.payment_received |= bool(extra.get("received"))


def for_customer(c, customer_id: UUID, today: date, only_invoice: UUID | None = None) -> Facts:
    f = Facts(today)
    items = [i for i in ledger.open_items(c, customer_id) if only_invoice in (None, i.invoice_id)]
    totals: dict[str, int] = {}
    for i in items:
        f.add(i.code, i.balance, i.due_date)
        totals[i.code] = totals.get(i.code, 0) + i.balance
    for code, total in totals.items():
        f.add(code, total)
    if totals:
        f.amounts.add(sum(totals.values()))
    ids = [i.invoice_id for i in items]
    for p in c.q("""select p.amount, p.promised_on, i.code from promises p join invoices i on i.id = p.invoice_id
                    where p.customer_id = %s and p.status = 'open' and p.invoice_id = any(%s)""", customer_id, ids):
        f.add(p["code"], p["amount"], p["promised_on"])
    for k in c.q("""select l.token, l.amount, i.code from payment_links l join invoices i on i.id = l.invoice_id
                    where l.status = 'active' and l.invoice_id = any(%s)""", ids):
        f.urls.add(k["token"])
    # Payments of the last two days may be thanked for.
    for e in c.q("""select e.amount, e.allocated, i.code from payment_events e
                    left join allocations a on a.payment_event_id = e.id and a.undone_at is null
                    left join invoices i on i.id = a.invoice_id
                    where e.customer_id = %s and e.status = 'applied' and e.occurred_at > %s::date - 2""", customer_id, today):
        f.payment_received = True
        f.add(e["code"], e["amount"])
        f.amounts.add(e["amount"] - e["allocated"])
    f.amounts.add(ledger.customer_credit(c, customer_id))
    f.amounts.discard(0)
    return f


_URL = re.compile(r"https?://\S+|\bwww\.\S+|\b[\w-]+\.(?:com|net|org|io|et|me|link)\b\S*", re.I)
_CODE = re.compile(rf"{nlu.START}BC-(\d+){nlu.END}", re.I)
_TERMS = re.compile(
    r"discount|waiv|forgiv|write.?off|\bfree\b|\bhalf\b|no need to pay|don'?t (?:need|have) to pay|extra time|extension"
    r"|ቅናሽ|ምህረት|ግማሽ|መክፈል የለብ|kinash|qinash|gimash|mekfel yeleb", re.I)
_RECEIVED = re.compile(
    r"\b(?:we|i)(?:'ve| have)? received|received your|(?:is|are|been|as) (?:now )?(?:fully )?(?:paid|settled|cleared)"
    r"|ተቀብለናል|ደርሶናል|ተከፍሏል|dersonal|teke[bv]ilenal|tekeflo", re.I)
_SPELLED = re.compile(rf"(?<!\w)(?:{nlu._NUM_WORD}|hundred|መቶ|meto|million|ሚሊዮን) ?{nlu._THOUSAND}|\bhundred\b|መቶ|[\u1369-\u137c]", re.I)


def problems(text: str, f: Facts) -> list[str]:
    """Everything in the text that the ledger doesn't back. Empty means it may go out."""
    bad = []
    for url in _URL.findall(text):
        if not any(url.rstrip(".,)።").endswith("/pay/" + t) for t in f.urls):
            bad.append(f"link {url} is not an active pay link")
    body = _URL.sub(" ", text)
    if m := _TERMS.search(body):
        bad.append(f"offers terms: {m[0]!r}")
    if not f.payment_received and (m := _RECEIVED.search(body)):
        bad.append(f"says a payment arrived: {m[0]!r}")
    if m := _SPELLED.search(body):
        bad.append(f"spelled-out number {m[0]!r}")
    for sentence in re.split(r"\n+|(?<=[!?።])\s+|(?<=[^\d]\.)\s+", body):
        codes = [f"BC-{n}" for n in _CODE.findall(sentence)]
        for code in codes:
            if code not in f.by_code:
                bad.append(f"{code} is not one of this customer's open invoices")
        # A sentence about one invoice must use that invoice's own figures.
        amounts, dates = f.by_code[codes[0]] if len(set(codes)) == 1 and codes[0] in f.by_code else (f.amounts, f.dates)
        s = nlu.normalize(_CODE.sub(" ", sentence))
        s = re.sub(r"^\d+\)", " ", s.strip())            # list numbering
        s = re.sub(r"\bnow\b|አሁን|\bahun\b", " ", s)       # "pay now" is not a date claim
        for (a, b), day in nlu._dates(s, f.today):
            if day not in dates:
                bad.append(f"date {s[a:b].strip()!r} ({day}) is not in the ledger")
            s = s[:a] + " " * (b - a) + s[b:]
        for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", s):
            try:
                value = parse_birr(m[0].rstrip(","))
            except ValueError:
                value = -1
            if value not in amounts or re.match(rf"\s?{nlu._THOUSAND}", s[m.end():]):
                bad.append(f"amount {m[0]} is not in the ledger ({', '.join(fmt(a) for a in sorted(amounts)) or 'nothing owed'})")
    return bad
