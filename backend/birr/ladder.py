"""When to remind. Pure functions over the owner's policy; the simulation uses the same ones.

A step is known by its offset: days after the due date (negative = before).
Offsets mean the same in every band, so a customer who changes band half-way
neither repeats nor skips a step.
"""

from itertools import count
from typing import Iterator


def offsets(ladder: dict) -> Iterator[int]:
    """The ladder's steps in order; endless when it repeats."""
    yield from ladder["offsets"]
    if every := ladder.get("repeat_every"):
        yield from count(ladder["offsets"][-1] + every, every)


def due_step(ladder: dict, days_late: int, sent: set[int], bump: int = 0) -> int | None:
    """The step to send today, or None. Only the latest one counts: steps
    missed on the way are skipped, never sent in a burst. Each broken promise
    (`bump`) brings the next step forward to now."""
    step, ahead = None, bump
    for o in offsets(ladder):
        if o > days_late:
            if ahead == 0:
                break
            ahead -= 1
        step = o
    return step if step is not None and step > max(sent, default=-1000) else None


def template_for(days_late: int, final: bool) -> str:
    if days_late < 0:
        return "reminder.before"
    if days_late == 0:
        return "reminder.due"
    return "reminder.final" if final else "reminder.late"


def is_final(ladder: dict, step: int) -> bool:
    """A week late is the last notice, except in the warm ladder."""
    return step >= 7 and ladder["tone"] != "warm"
