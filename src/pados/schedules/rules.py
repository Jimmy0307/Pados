# SPDX-License-Identifier: AGPL-3.0-only
"""When a time rule is due. Pure: the caller gives the moment.

A rule is a wall-clock time in a named time zone, so 08:00 stays 08:00 when the clocks change:

* a time the clocks jump over (02:30 on the spring day) runs at the moment the old offset gives, 03:30 on the new clock;
* a time that comes twice (01:30 on the autumn day) runs once, the first time.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

# A computer that slept, a restart, a busy server: up to here a time still counts as on time.
ON_TIME = timedelta(minutes=10)
COUNT_MAX = 5000  # of missed times that are counted one by one (13 years of days)
_WEEK = 8


class RuleInvalid(ValueError):
    """``code`` is closed."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Repeat(StrEnum):
    ONCE = "ONCE"
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"


@dataclass(frozen=True)
class TimeRule:
    repeat: Repeat
    at: time
    zone: ZoneInfo
    weekdays: tuple[int, ...] = ()  # WEEKLY: 0 is Monday
    on: date | None = None  # ONCE
    ends_on: date | None = None  # the last day, in the time zone of the rule

    def view(self) -> dict[str, Any]:
        """As stored; ``ends_on`` has its own column."""
        return {"repeat": self.repeat.value, "at": self.at.strftime("%H:%M"), "zone": self.zone.key,
                "weekdays": list(self.weekdays), "on": self.on.isoformat() if self.on else None}


def zone_of(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):  # not found, a path, or a folder of the time zone data
        raise RuleInvalid("SCHEDULE_TIME_ZONE_UNKNOWN") from None


def make_rule(repeat: str, at: str, zone: str, *, weekdays: Sequence[int] = (), on: date | None = None,
              ends_on: date | None = None) -> TimeRule:
    try:
        kind, moment = Repeat(repeat), datetime.strptime(at, "%H:%M").time()
    except ValueError:
        raise RuleInvalid("SCHEDULE_TIME_INVALID") from None
    days = tuple(sorted(set(weekdays)))
    if (kind is Repeat.WEEKLY) != bool(days) or not set(days) <= set(range(7)) or (kind is Repeat.ONCE) != (on is not None):
        raise RuleInvalid("SCHEDULE_TIME_INVALID")
    return TimeRule(kind, moment, zone_of(zone), days, on, ends_on)


def read_rule(stored: Mapping[str, Any], ends_on: date | None) -> TimeRule:
    on = stored.get("on")
    return make_rule(str(stored["repeat"]), str(stored["at"]), str(stored["zone"]), weekdays=stored["weekdays"],
                     on=date.fromisoformat(on) if on else None, ends_on=ends_on)


def moment_of(rule: TimeRule, day: date) -> datetime:
    """The rule's time on one day of its time zone. ``fold=0``: the first of two, or the old offset in a gap."""
    return datetime.combine(day, rule.at, tzinfo=rule.zone).astimezone(UTC)


def _runs_on(rule: TimeRule, day: date) -> bool:
    if rule.ends_on is not None and day > rule.ends_on:
        return False
    return rule.repeat is Repeat.DAILY or (rule.repeat is Repeat.WEEKLY and day.weekday() in rule.weekdays)


def next_after(rule: TimeRule, after: datetime) -> datetime | None:
    """The first moment of the rule later than ``after``; None when there is none left."""
    if rule.repeat is Repeat.ONCE:
        assert rule.on is not None
        found = moment_of(rule, rule.on)
        ended = rule.ends_on is not None and rule.on > rule.ends_on
        return found if found > after and not ended else None
    first = after.astimezone(rule.zone).date() - timedelta(days=1)
    for offset in range(_WEEK + 2):
        try:
            day = first + timedelta(days=offset)
            if _runs_on(rule, day) and (found := moment_of(rule, day)) > after:
                return found
        except OverflowError:
            return None
    return None


def upcoming(rule: TimeRule, first: datetime | None, count: int) -> list[datetime]:
    found: list[datetime] = []
    while first is not None and len(found) < count:
        found.append(first)
        first = next_after(rule, first)
    return found


@dataclass(frozen=True)
class Due:
    """``latest``: the last moment that has come. ``missed``: the moments before it that nobody acted on."""

    latest: datetime
    missed: int
    late: bool
    following: datetime | None


def due_now(rule: TimeRule, first: datetime, now: datetime) -> Due:
    """``first`` is the stored next moment and is not after ``now``."""
    latest, missed = first, 0
    following = next_after(rule, latest)
    while following is not None and following <= now and missed < COUNT_MAX:
        latest, missed, following = following, missed + 1, next_after(rule, following)
    if following is not None and following <= now:  # more than anyone counts: go on from now
        following = next_after(rule, now)
    return Due(latest, missed, now - latest > ON_TIME, following)
