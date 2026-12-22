"""D15's one pure rule: four weeks after the last issue, rolled to today or later."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from longbox.api.next_release import STEP_DAYS, estimate, roll_forward

TODAY = date(2026, 11, 25)


def test_four_weeks_is_the_step() -> None:
    assert STEP_DAYS == 28


def test_a_date_still_ahead_is_left_alone() -> None:
    assert roll_forward(date(2027, 3, 5), TODAY) == date(2027, 3, 5)
    # ...including one that is exactly today: today's issue is already out.
    assert roll_forward(TODAY, TODAY) == TODAY


def test_the_step_is_a_grid_and_lands_on_the_first_day_at_or_after_today() -> None:
    start = date(2026, 11, 1)
    rolled = roll_forward(start, TODAY)
    assert rolled >= TODAY
    assert (rolled - start).days % STEP_DAYS == 0
    # The first one: one step earlier is still in the past.
    assert rolled - timedelta(days=STEP_DAYS) < TODAY


def test_a_decade_old_run_lands_on_the_same_grid() -> None:
    # 4,124 days is 147 steps and a few days: the answer is the ceiling, not a loop
    # that stops early.
    rolled = roll_forward(date(2016, 5, 4), TODAY)
    assert rolled == date(2026, 12, 2)
    assert (rolled - date(2016, 5, 4)).days % STEP_DAYS == 0


def test_the_estimate_is_one_step_past_the_anchor_before_it_rolls() -> None:
    # A run that shipped last week is not due again this week.
    assert estimate(date(2026, 11, 11), TODAY) == date(2026, 12, 9)
    # A run that stopped in 2016 rolls forward from 2016-06-01.
    assert estimate(date(2016, 5, 4), TODAY) == date(2026, 12, 2)


def test_a_february_anchor_survives_the_leap_year() -> None:
    # 31 Jan + 28 days is 28 Feb in a leap year, and the grid runs from there, so the
    # whole-year step never trips over the 29th.
    assert estimate(date(2024, 1, 31), TODAY) == date(2026, 12, 2)
    # 29 Feb + 28 days is 28 March, which is still ahead of 1 March: nothing rolls.
    assert estimate(date(2024, 2, 29), date(2024, 3, 1)) == date(2024, 3, 28)


def test_nothing_to_count_from_is_none_not_today() -> None:
    assert estimate(None, TODAY) is None


def test_a_zero_step_is_refused() -> None:
    with pytest.raises(ValueError):
        roll_forward(date(2026, 1, 1), TODAY, step_days=0)
