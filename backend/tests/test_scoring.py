"""Ladder, risk and forecast: pure arithmetic."""

from datetime import date, timedelta

from birr import forecast, risk
from birr.ladder import due_step

T = date(2026, 12, 21)
MEDIUM = {"offsets": [-2, 0, 3, 7], "repeat_every": None, "tone": "neutral"}
HIGH = {"offsets": [-3, 0, 2], "repeat_every": 2, "tone": "firm"}


def test_ladder_steps():
    walk = lambda l, days: (lambda sent: [(d, s) for d in days if (s := due_step(l, d, sent)) is not None and not sent.add(s)])(set())  # noqa: E731, E741
    assert walk(MEDIUM, range(-5, 20)) == [(-2, -2), (0, 0), (3, 3), (7, 7)]
    assert walk(HIGH, range(-5, 9)) == [(-3, -3), (0, 0), (2, 2), (4, 4), (6, 6), (8, 8)]
    assert due_step(MEDIUM, 9, set()) == 7, "missed steps are skipped, not sent in a burst"
    assert due_step(MEDIUM, 6, {-3, 0, 2, 4}) is None and due_step(MEDIUM, 7, {-3, 0, 2, 4, 6}) == 7, "after moving from high to medium"
    assert due_step(MEDIUM, 1, {-2, 0}, bump=1) == 3 and due_step(MEDIUM, 1, {-2, 0, 3}, bump=1) is None
    assert due_step(MEDIUM, 30, {7}, bump=3) is None


def inv(birr, due_ago, paid_after=None, issued_before=15):
    due = T - timedelta(days=due_ago)
    return risk.Invoice(birr * 100, due - timedelta(days=issued_before), due, None if paid_after is None else due + timedelta(days=paid_after), 0 if paid_after is not None else birr * 100)


def test_risk_bands_and_reasons():
    assert risk.score(risk.History([], []), T) == risk.Risk(50, "medium", ["New customer"])
    good = risk.score(risk.History([inv(1000, 60, 0), inv(1000, 40, -1), inv(1000, 20, 0)], [("kept", T - timedelta(days=30))]), T)
    assert good.band == "low" and good.score <= 5 and good.reasons == ["Pays on time", "Keeps promises"]
    bad = risk.score(risk.History([inv(1000, 70, 15), inv(1000, 50, 20), inv(3000, 25)],
                                  [("broken", T - timedelta(days=5)), ("broken", T - timedelta(days=12))]), T)
    assert bad.band == "high" and "Broke 2 promises in the last 30 days" in bad.reasons
    unproven = risk.score(risk.History([inv(1000, 1), inv(1000, 1)], []), T)
    assert unproven.band == "medium", "overdue with no payments yet is never low risk"


def test_forecast_weeks():
    O = forecast.Open  # noqa: E741, N806
    chance = {"low": 1.0, "medium": 0.8, "high": 0.5}
    weeks = forecast.weekly([
        O(100_000, T + timedelta(days=5), "low", 4),                                         # day 9: week 2
        O(100_000, T, "high", 20, promised=T + timedelta(days=2), promised_amount=60_000),   # promise in week 1, the rest on day 20
        O(100_000, T - timedelta(days=40), "medium", 3),                                     # long overdue: a week from now
        O(100_000, T + timedelta(days=60), "low", 0),                                        # beyond four weeks
    ], chance, T)
    assert [w["expected"] for w in weeks] == [30_000, 180_000, 20_000, 0]
    assert [w["low"] for w in weeks] == [30_000, 100_000, 0, 0]


def test_chance_is_learned():
    c = forecast.learned_chance([("high", False)] * 10)
    assert c["high"] == 0.25 and c["low"] == 0.95


def test_kept_promises_are_counted_not_averaged():
    h = risk.History([], [("kept", T - timedelta(days=60)), ("partly_kept", T - timedelta(days=40))])
    assert "Kept 1 of 2 promises, 1 in part" in risk.score(h, T).reasons
