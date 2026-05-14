from datetime import date, datetime, timedelta
from typing import Tuple

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def yesterday_window(now: datetime = None) -> Tuple[date, date]:
    local_now = now or datetime.now().astimezone()
    target = local_now.date() - timedelta(days=1)
    return target, target + timedelta(days=1)


def single_day_window(target: date) -> Tuple[date, date]:
    return target, target + timedelta(days=1)


def format_imap_date(value: date) -> str:
    return "%02d-%s-%04d" % (value.day, MONTHS[value.month - 1], value.year)
