# SPDX-License-Identifier: AGPL-3.0-only
"""When a schedule is due: time zones, the two days a year the clocks change, sleep, and the end of a rule."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from pados.schedules.rules import RuleInvalid, due_now, make_rule, next_after, read_rule, upcoming


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[arg-type]


def test_every_day_keeps_its_wall_clock_time_over_both_clock_changes() -> None:
    rule = make_rule("DAILY", "08:00", "America/New_York")
    spring = upcoming(rule, next_after(rule, utc(2027, 3, 12, 20)), 3)  # the clocks change on the 14th
    assert spring == [utc(2027, 3, 13, 13), utc(2027, 3, 14, 12), utc(2027, 3, 15, 12)]
    autumn = upcoming(rule, next_after(rule, utc(2027, 11, 5, 20)), 3)  # and back on the 7th
    assert autumn == [utc(2027, 11, 6, 12), utc(2027, 11, 7, 13), utc(2027, 11, 8, 13)]


def test_a_time_the_clocks_jump_over_runs_once_and_a_time_that_comes_twice_runs_once() -> None:
    gap = make_rule("DAILY", "02:30", "America/New_York")
    assert upcoming(gap, next_after(gap, utc(2027, 3, 13, 12)), 2) == [utc(2027, 3, 14, 7, 30), utc(2027, 3, 15, 6, 30)]
    twice = make_rule("DAILY", "01:30", "America/New_York")
    assert upcoming(twice, next_after(twice, utc(2027, 11, 6, 12)), 2) == [utc(2027, 11, 7, 5, 30), utc(2027, 11, 8, 6, 30)]


def test_a_week_rule_uses_the_weekday_of_its_own_time_zone() -> None:
    rule = make_rule("WEEKLY", "07:00", "Asia/Taipei", weekdays=[0, 3])  # Monday in Taipei begins on Sunday in UTC
    assert upcoming(rule, next_after(rule, utc(2026, 12, 25)), 3) == [
        utc(2026, 12, 27, 23), utc(2026, 12, 30, 23), utc(2027, 1, 3, 23)]


def test_once_and_the_last_day() -> None:
    once = make_rule("ONCE", "09:15", "Asia/Taipei", on=date(2027, 1, 5))
    assert next_after(once, utc(2027, 1, 1)) == utc(2027, 1, 5, 1, 15)
    assert next_after(once, utc(2027, 1, 5, 1, 15)) is None
    daily = make_rule("DAILY", "09:00", "Asia/Taipei", ends_on=date(2027, 1, 2))
    assert upcoming(daily, next_after(daily, utc(2027, 1, 1)), 9) == [utc(2027, 1, 1, 1), utc(2027, 1, 2, 1)]


def test_after_a_sleep_only_the_last_missed_time_is_due_and_the_others_are_counted() -> None:
    rule = make_rule("DAILY", "08:00", "Asia/Taipei")
    first = utc(2027, 1, 1, 0)
    late = due_now(rule, first, utc(2027, 1, 4, 5))
    assert (late.latest, late.missed, late.late, late.following) == (utc(2027, 1, 4, 0), 3, True, utc(2027, 1, 5, 0))
    on_time = due_now(rule, first, first + timedelta(seconds=30))
    assert (on_time.latest, on_time.missed, on_time.late) == (first, 0, False)
    ages = due_now(rule, first, utc(2060, 1, 1))
    assert ages.following is not None and ages.following > utc(2060, 1, 1)


@pytest.mark.parametrize(("values", "code"), [
    (("DAILY", "24:00", "UTC"), "SCHEDULE_TIME_INVALID"), (("HOURLY", "08:00", "UTC"), "SCHEDULE_TIME_INVALID"),
    (("WEEKLY", "08:00", "UTC"), "SCHEDULE_TIME_INVALID"), (("ONCE", "08:00", "UTC"), "SCHEDULE_TIME_INVALID"),
    (("DAILY", "08:00", "Mars/Base"), "SCHEDULE_TIME_ZONE_UNKNOWN"),
    (("DAILY", "08:00", "../../etc/passwd"), "SCHEDULE_TIME_ZONE_UNKNOWN"),
    (("DAILY", "08:00", "America"), "SCHEDULE_TIME_ZONE_UNKNOWN"),
    (("DAILY", "08:00", ""), "SCHEDULE_TIME_ZONE_UNKNOWN")])
def test_a_wrong_rule_is_refused_with_a_code(values: tuple[Any, ...], code: str) -> None:
    with pytest.raises(RuleInvalid) as raised:
        make_rule(*values)
    assert raised.value.code == code


def test_a_stored_rule_is_the_same_rule() -> None:
    rule = make_rule("WEEKLY", "06:05", "Europe/Berlin", weekdays=[6, 1, 1], ends_on=date(2027, 5, 1))
    assert read_rule(rule.view(), rule.ends_on) == rule
