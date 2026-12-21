"""Expected cash for the next four weeks.

Expected pay day = due date + the customer's median delay; an open promise's
day replaces it. Each amount is weighted by how often customers of that band
do pay. Low figure = only open promises and low-risk customers.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median

WEEKS = 4
PRIOR = {"low": 0.95, "medium": 0.80, "high": 0.50}  # used until there is history, worth 10 invoices
PRIOR_WEIGHT = 10


@dataclass
class Open:
    amount: int
    due: date
    band: str
    delay: int              # the customer's median days late
    promised: date | None = None
    promised_amount: int = 0


def pay_day(o: Open, today: date) -> date:
    day = o.due + timedelta(days=o.delay)
    # Already past their usual day: no better guess than another week.
    return day if day >= today else today + timedelta(days=7)


def weekly(items: list[Open], chance: dict[str, float], today: date) -> list[dict]:
    weeks = [{"from": today + timedelta(days=7 * w), "to": today + timedelta(days=7 * w + 6), "low": 0, "expected": 0} for w in range(WEEKS)]

    def put(day: date, amount: int, band: str, safe: bool):
        w = (day - today).days // 7
        if 0 <= w < WEEKS and amount > 0:
            sure = amount * round(chance[band] * 1000) // 1000
            weeks[w]["expected"] += sure
            if safe:
                weeks[w]["low"] += sure
    for o in items:
        promised = min(o.promised_amount, o.amount) if o.promised and o.promised >= today else 0
        if promised:
            put(o.promised, promised, o.band, True)
        put(pay_day(o, today), o.amount - promised, o.band, o.band == "low")
    return weeks


def learned_chance(history: list[tuple[str, bool]]) -> dict[str, float]:
    """(band, paid within 30 days of due) for invoices old enough to know."""
    out = {}
    for band, prior in PRIOR.items():
        seen = [paid for b, paid in history if b == band]
        out[band] = (sum(seen) + prior * PRIOR_WEIGHT) / (len(seen) + PRIOR_WEIGHT)
    return out


def compute(app, c) -> dict:
    from . import ledger
    today = app.clock.today()
    paid = c.q("""select customer_id, (paid_at at time zone 'Africa/Addis_Ababa')::date - due_date as late from invoices
                  where status = 'paid' and due_date > %s::date - 365""", today)
    delays: dict = {}
    for r in paid:
        delays.setdefault(r["customer_id"], []).append(r["late"])
    everyone = max(0, round(median([r["late"] for r in paid]))) if paid else 3
    bands = {u["id"]: u["risk_band"] for u in c.q("select id, risk_band from customers")}
    history = [(r["risk_band"], r["ok"]) for r in c.q(
        """select u.risk_band, (i.status = 'paid' and (i.paid_at at time zone 'Africa/Addis_Ababa')::date <= i.due_date + 30) as ok
           from invoices i join customers u on u.id = i.customer_id
           where i.status <> 'void' and i.due_date between %s::date - 365 and %s::date - 30""", today, today)]
    proms = {p["invoice_id"]: p for p in c.q("select invoice_id, amount, promised_on from promises where status = 'open'")}
    disputed = {r["id"] for r in c.q("select id from invoices where disputed_at is not null")}
    items = []
    for i in ledger.open_items(c):
        if i.invoice_id in disputed:
            continue
        late = delays.get(i.customer_id)
        p = proms.get(i.invoice_id)
        take = min(p["amount"], i.balance) if p else 0
        if p:
            p["amount"] -= take  # spread over the installments
        items.append(Open(i.balance, i.due_date, bands[i.customer_id], round(median(late)) if late else everyone,
                          p["promised_on"] if p else None, take))
    chance = learned_chance(history)
    return {"weeks": weekly(items, chance, today), "chance": chance}
