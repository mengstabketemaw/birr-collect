"""Scores a reply reader against the labelled suite. Used by CI (fake reader)
and by `python -m birr.reply_suite` (whichever model .env selects)."""

import json
from datetime import date
from pathlib import Path

SUITE = Path(__file__).resolve().parents[1] / "tests" / "suites" / "replies.json"


def load() -> tuple[date, int, list[dict]]:
    data = json.loads(SUITE.read_text())
    return date.fromisoformat(data["today"]), data["balance"], data["replies"]


def mistakes(expected: dict, got: dict) -> list[str]:
    """`got` is the reading after code has resolved the dates and amounts."""
    wrong = []
    if got["intent"] != expected["intent"]:
        wrong.append(f"intent {got['intent']} (want {expected['intent']})")
    if got.get("language") != expected["lang"]:
        wrong.append(f"language {got.get('language')} (want {expected['lang']})")
    if expected["intent"] == "promise":
        want = (expected["date"], expected["amount"])
        have = (got["date"].isoformat() if got.get("date") else None, got.get("amount"))
        if want != have:
            wrong.append(f"promise {have} (want {want})")
    if "parts" in expected:
        have = [[p.amount, p.due.isoformat()] for p in got["parts"]] if got.get("parts") else None
        if have != expected["parts"]:
            wrong.append(f"parts {have} (want {expected['parts']})")
    return wrong


def run(read) -> list[tuple[str, list[str]]]:
    today, balance, replies = load()
    return [(r["text"], mistakes(r, read(r["text"], balance, today))) for r in replies]


def main() -> int:
    from .config import Settings
    from .llm import make_llm, reader_for
    s = Settings.from_env()
    results = run(reader_for(make_llm(s)))
    for text, wrong in results:
        if wrong:
            print(f"✗ {text}\n    " + "; ".join(wrong))
    good = sum(not w for _, w in results)
    print(f"{good}/{len(results)} replies read exactly right with llm={s.llm}")
    return 0 if good == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
