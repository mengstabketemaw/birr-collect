"""Risk score, 0 (pays like clockwork) to 100. A weighted sum the owner can read."""

from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean

from psycopg.types.json import Jsonb

LATE, KEPT, BROKEN, OVERDUE, TREND = 30, 20, 20, 20, 10
MEDIUM_FROM, HIGH_FROM = 25, 55


@dataclass
class Invoice:
    amount: int
    issued: date
    due: date
    paid: date | None
    balance: int


@dataclass
class History:
    invoices: list[Invoice]
    promises: list[tuple[str, date]]  # (status, day), settled ones only


@dataclass
class Risk:
    score: int
    band: str
    reasons: list[str]


def score(h: History, today: date) -> Risk:
    since = today - timedelta(days=90)
    done = [i for i in h.invoices if i.paid and i.paid >= since]
    overdue = [i for i in h.invoices if not i.paid and i.due < today]
    if len(done) + len(overdue) + len(h.promises) < 2:
        return Risk(50, "medium", ["New customer"])
    parts: list[tuple[float, str]] = []

    lateness = [max(0, (i.paid - i.due).days) for i in done] + [(today - i.due).days for i in overdue]
    avg = mean(lateness) if lateness else 0
    parts.append((LATE * min(avg / 21, 1), f"Pays {avg:.0f} day{'s' * (round(avg) != 1)} late on average" if avg >= 1 else "Pays on time"))

    broken = sum(s == "broken" and d > today - timedelta(days=30) for s, d in h.promises)
    parts.append((BROKEN * min(broken / 2, 1), f"Broke {broken} promise{'s' * (broken != 1)} in the last 30 days"))
    if h.promises:
        full, part = (sum(s == want for s, _ in h.promises) for want in ("kept", "partly_kept"))
        partly = f", {part} in part" if part else ""
        parts.append((KEPT * (1 - (full + part / 2) / len(h.promises)),
                      f"Kept {full} of {len(h.promises)} promise{'s' * (len(h.promises) != 1)}{partly}"))

    owed = sum(i.balance for i in overdue)
    usual = _usual_balance(h.invoices, since, today)
    ratio = owed / usual if usual else 0
    parts.append((OVERDUE * min(ratio / 1.5, 1), f"Overdue amount is {ratio:.1f}× their usual balance"))

    late = [(i.paid - i.due).days for i in sorted(done, key=lambda i: i.paid)]
    slower = mean(late[-2:]) - mean(late[:-2]) if len(late) >= 4 else 0
    parts.append((TREND * min(max(slower, 0) / 10, 1), f"Paying {slower:.0f} days slower than before"))

    total = round(sum(p for p, _ in parts))
    if len(done) + len(h.promises) < 2:
        total = max(total, 50)  # nothing good is known yet: at least medium
    band = "high" if total >= HIGH_FROM else "medium" if total >= MEDIUM_FROM else "low"
    top = [text for points, text in sorted(parts, key=lambda p: -p[0]) if points >= 1][:2]
    if len(top) == 2 and all(t.startswith(("Broke", "Kept")) for t in top):
        # The same news twice: say the next thing instead, if there is one.
        rest = [text for points, text in sorted(parts, key=lambda p: -p[0]) if points >= 1 and text not in top]
        top = [next(t for t in top if t.startswith("Broke")), *rest[:1]]
    if not top:
        top = ["Pays on time"] + (["Keeps promises"] if h.promises else [])
    return Risk(total, band, top)


def _usual_balance(invoices: list[Invoice], since: date, today: date) -> float:
    """Average owed per day over the last 90 days, on days something was owed."""
    days = [since + timedelta(days=n) for n in range((today - since).days)]
    owed = [sum(i.amount for i in invoices if i.issued <= d and (i.paid is None or i.paid > d)) for d in days]
    owed = [o for o in owed if o]
    return mean(owed) if owed else 0


def load(c, customer_id) -> History:
    from .clock import ADDIS
    inv = [Invoice(r["amount"], r["issued_on"], r["due_date"], r["paid_at"].astimezone(ADDIS).date() if r["paid_at"] else None, r["balance"])
           for r in c.q("select * from invoices where customer_id = %s and status <> 'void'", customer_id)]
    pro = [(r["status"], r["promised_on"]) for r in c.q(
        "select status, promised_on from promises where customer_id = %s and status in ('kept','partly_kept','broken')", customer_id)]
    return History(inv, pro)


def refresh(app, c) -> None:
    """Nightly: rescore everyone."""
    from .audit import Run
    run = Run("tick:risk")
    for u in c.q("select id, risk_score, risk_band from customers"):
        r = score(load(c, u["id"]), app.clock.today())
        c.run("update customers set risk_score = %s, risk_band = %s, risk_reasons = %s, risk_updated_at = %s where id = %s",
              r.score, r.band, Jsonb(r.reasons), app.clock.now(), u["id"])
        if r.band != u["risk_band"]:
            run.log(c, "rescore", {"was": u["risk_band"], "score_was": u["risk_score"]},
                    {"band": r.band, "score": r.score, "reasons": r.reasons}, customer_id=u["id"])
