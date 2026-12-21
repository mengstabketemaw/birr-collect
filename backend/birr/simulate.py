"""Collections simulation: v2's adaptive ladder against v1's fixed one.

    python -m birr.simulate [runs]

30 days, 40 customers, the real ladder and risk code. The customers are a
model, not data: the behaviour numbers in KINDS are assumptions, so this shows
how the two ladders behave under them, not what real shops will pay.
Both arms get the same customers and the same luck.
"""

import random
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import risk
from .ladder import due_step

START, DAYS, SHOPS = date(2026, 12, 1), 30, 40
LADDERS = {
    "low": {"offsets": [0, 7], "repeat_every": None}, "medium": {"offsets": [-2, 0, 3, 7], "repeat_every": None}, "high": {"offsets": [-3, 0, 2], "repeat_every": 2},
}
# share of shops, chance to pay on any day from the due day, chance to pay on a reminder,
# chance to answer a reminder with a promise, chance to keep it, usual days late
KINDS = {
    "reliable": (0.45, 0.45, 0.35, 0.10, 0.95, 0), "late": (0.30, 0.04, 0.22, 0.25, 0.75, 9),
    "promise-breaker": (0.15, 0.01, 0.12, 0.60, 0.25, 18), "disputer": (0.10, 0.10, 0.15, 0.05, 0.80, 5),
}


@dataclass
class Shop:
    kind: str
    amount: int
    due: date
    history: risk.History
    luck: list[tuple[float, float, float, float]]
    disputes: bool
    sent: set = field(default_factory=set)
    promised: date | None = None
    bump: int = 0
    paid: date | None = None
    messages: int = 0


def shops(seed: int) -> list[Shop]:
    r = random.Random(seed)
    out = []
    for _ in range(SHOPS):
        kind = r.choices(list(KINDS), [k[0] for k in KINDS.values()])[0]
        usual = KINDS[kind][5]
        past = []
        for m in range(1, 4):
            due = START - timedelta(days=28 * m - 5)
            amount = r.randrange(20, 200) * 100_00
            past.append(risk.Invoice(amount, due - timedelta(days=15), due, min(due + timedelta(days=max(0, usual + r.randint(-3, 4))), START - timedelta(days=1)), 0))
        promises = [("kept" if r.random() < KINDS[kind][4] else "broken", START - timedelta(days=r.randint(3, 60))) for _ in range(0 if kind == "reliable" else 3)]
        out.append(Shop(kind, r.randrange(20, 200) * 100_00, START + timedelta(days=r.randint(0, 14)), risk.History(past, promises),
                        [(r.random(), r.random(), r.random(), r.random()) for _ in range(DAYS)], kind == "disputer" and r.random() < 0.6))
    return out


def run(seed: int, adaptive: bool) -> dict:
    people = shops(seed)
    for d in range(DAYS):
        today = START + timedelta(days=d)
        for s in people:
            if s.paid:
                continue
            _, own, nudge, promise, keep, _ = KINDS[s.kind]
            a, b, c, e = s.luck[d]
            late = (today - s.due).days
            if s.promised:
                if today < s.promised:
                    continue
                kept = e < keep
                s.history.promises.append(("kept" if kept else "broken", today))
                s.promised = None
                if kept:
                    s.paid = today
                    continue
                s.bump += adaptive  # v1 had no broken-promise step
            if late >= 0 and a < own:
                s.paid = today
                continue
            if s.disputes and late >= 0:
                continue  # reminders stop until the owner sorts it out
            band = "medium"
            if adaptive:
                now = risk.Invoice(s.amount, s.due - timedelta(days=15), s.due, None, s.amount)
                band = risk.score(risk.History([*s.history.invoices, now], s.history.promises), today).band
            step = due_step(LADDERS[band], late, s.sent, s.bump)
            if step is None:
                continue
            s.sent.add(step)
            s.messages += 1
            if late >= 0 and b < nudge:
                s.paid = today
            elif c < promise:
                s.promised = today + timedelta(days=3)
    paid = [s for s in people if s.paid]
    owed = sum(s.amount for s in people)
    end = START + timedelta(days=DAYS)
    return {"collected": sum(s.amount for s in paid) / owed,
            # Unpaid invoices count as paid on the last day, so not paying can't look fast.
            "days_late": sum(max(0, ((s.paid or end) - s.due).days) for s in people) / len(people), "messages": sum(s.messages for s in people)}


def compare(runs: int = 200) -> dict:
    out = {}
    for name, adaptive in (("v1 fixed", False), ("v2 adaptive", True)):
        rs = [run(seed, adaptive) for seed in range(runs)]
        out[name] = {k: sum(r[k] for r in rs) / runs for k in rs[0]}
    return out


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    print(f"{SHOPS} customers, {DAYS} days, average of {n} runs (assumed behaviour, see simulate.py)")
    for name, r in compare(n).items():
        print(f"  {name:12} collected {r['collected']:.1%}   {r['days_late']:.1f} days late   {r['messages']:.0f} messages")
