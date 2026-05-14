from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Tuple

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def yesterday_window(now: datetime = None) -> Tuple[date, date]:
    local_now = now or datetime.now().astimezone()
    target = local_now.date() - timedelta(days=1)
    return target, target + timedelta(days=1)


def single_day_window(target: date) -> Tuple[date, date]:
    return target, target + timedelta(days=1)


@dataclass(frozen=True)
class ScheduledWindow:
    schedule: str
    should_publish: bool
    date_from: date
    date_to: date
    issue: str


def publishing_window(schedule: str = "mwf", today: date = None) -> ScheduledWindow:
    target = today or datetime.now().astimezone().date()
    normalized = schedule.lower()
    if normalized == "mwf":
        spans = {
            0: 3,
            2: 2,
            4: 2,
        }
    elif normalized == "mf":
        spans = {
            0: 3,
            4: 4,
        }
    else:
        raise ValueError("schedule must be one of: mwf, mf")

    weekday = target.weekday()
    should_publish = weekday in spans
    span_days = spans.get(weekday, 1)
    date_from = target - timedelta(days=span_days)
    return ScheduledWindow(
        schedule=normalized,
        should_publish=should_publish,
        date_from=date_from,
        date_to=target,
        issue=target.strftime("%Y-%m-%d"),
    )


def format_imap_date(value: date) -> str:
    return "%02d-%s-%04d" % (value.day, MONTHS[value.month - 1], value.year)
