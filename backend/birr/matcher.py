"""Which customer sent this money? Pure scoring, no database.

    invoice code in the reference   100   decisive
    payer account/phone seen before  40   strong
    payer name or learned alias      40   strong (exact spelling, either script)
    name a letter or two off         25
    amount equals something owed     25   medium
    within 3 days of a promise        5   only orders the candidates

A credit is applied by itself only at `auto_score` with a lead of `auto_lead`
over the next customer, so an amount alone, a name alone, or two customers who
fit alike always go to the owner. A wrong match costs more than a question.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from . import names
from .ledger import Item

CODE, ACCOUNT, NAME, CLOSE_NAME, AMOUNT, PROMISE = 100, 40, 40, 25, 25, 5
ACCOUNT_CONTRADICTED = 20  # the last four digits fit, but the name is somebody else's
_CODE = re.compile(r"(?<![A-Za-z0-9])BC[\s-]?(\d{3,})(?![A-Za-z0-9])", re.I)


@dataclass
class Credit:
    amount: int
    payer_name: str | None
    last4: str | None
    last4_kind: str | None  # phone_last4 | account_last4
    reference: str | None
    day: date


@dataclass
class Customer:
    id: UUID
    name: str
    names: list[str]                       # its own names and learned aliases
    last4s: set[tuple[str, str]]           # (kind, digits)
    items: list[Item]
    promises: list[tuple[UUID, int, date]] = field(default_factory=list)  # invoice, amount, day


@dataclass
class Candidate:
    customer_id: UUID
    customer: str
    score: int
    reasons: list[str]
    invoice_id: UUID | None                # the invoice that fits best
    code: str | None
    named_invoice: UUID | None = None      # set when the payer wrote its code


@dataclass
class Match:
    candidates: list[Candidate]            # one per customer, best first
    auto: Candidate | None


def codes_in(text: str | None) -> set[str]:
    return {f"BC-{int(n)}" for n in _CODE.findall(text or "")}


def match(credit: Credit, customers: list[Customer], auto_score: int, auto_lead: int) -> Match:
    codes = codes_in(credit.reference)
    payer = None if names.only_a_bank(credit.payer_name) else credit.payer_name
    found = [s for cust in customers if (s := _score(credit, cust, codes, payer))]
    found.sort(key=lambda x: (-x.score, x.customer))
    best = found[0] if found else None
    lead = best.score - (found[1].score if len(found) > 1 else 0) if best else 0
    ok = best and best.invoice_id and best.score >= auto_score and lead >= auto_lead
    return Match(found, best if ok else None)


def _score(credit: Credit, cust: Customer, codes: set[str], payer: str | None) -> Candidate | None:
    score, reasons, named = 0, [], None
    for item in cust.items:
        if item.code in codes:
            score, named = CODE, item
            reasons.append(f"reference names {item.code}")
            break
    how = {names.compare(payer, n) for n in cust.names} if payer else set()
    if "exact" in how:
        score += NAME
        reasons.append("payer name matches")
    elif "close" in how:
        score += CLOSE_NAME
        reasons.append("payer name is similar")
    if credit.last4 and (credit.last4_kind, credit.last4) in cust.last4s:
        contradicted = payer and not how & {"exact", "close"}
        score += ACCOUNT_CONTRADICTED if contradicted else ACCOUNT
        reasons.append(f"account ending {credit.last4} seen before")

    best = named
    fits = [i for i in cust.items if i.balance == credit.amount]
    promised = [p for p in cust.promises if p[1] == credit.amount]
    if fits:
        score += AMOUNT
        best = best or fits[0]
        reasons.append(f"amount equals what is open on {fits[0].code}")
    elif promised:
        score += AMOUNT
        best = best or next((i for i in cust.items if i.invoice_id == promised[0][0]), None)
        reasons.append("amount equals a promise")
    elif len(cust.items) > 1 and sum(i.balance for i in cust.items) == credit.amount:
        score += AMOUNT
        reasons.append("amount equals everything they owe")
    if score and any(abs((credit.day - d).days) <= 3 for _, _, d in cust.promises):
        score += PROMISE
        reasons.append("close to a promised day")
    if not score:
        return None
    best = best or (cust.items[0] if cust.items else None)
    return Candidate(cust.id, cust.name, score, reasons, best.invoice_id if best else None, best.code if best else None,
                     named.invoice_id if named else None)
