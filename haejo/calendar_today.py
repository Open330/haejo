"""What Calendar calls today on screen.

The day and week views put the date in a column's identifier, in every language;
the month view only titles a cell with it, in the system's. The bare weekday is
how a column was labelled when the recipe was written; macOS 27.3 adds the date
and the time to it. The recipe can only name them once the day is known, so they
are worked out when it runs and never stored with it: a stored weekday answered
"today" with Monday's events on every other day.
"""
from __future__ import annotations

import datetime

RECIPE = ("calendar_today", "com.apple.iCal")
WEEKDAYS_KO = ("월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일")
# Not strftime: its names follow the process locale.
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")


def names(day: datetime.date | None = None) -> dict:
    """The recipe's inputs for one day; the date titles as macOS 27.3 shows them."""
    day = day or datetime.date.today()
    english, korean = WEEKDAYS[day.weekday()], WEEKDAYS_KO[day.weekday()]
    return {"today_column": f"day-column-{day.isoformat()}",
            "weekday_en": english, "weekday_ko": korean,
            "today_en": f"Today, {english}, {MONTHS[day.month - 1]} {day.day}",
            "today_ko": f"오늘, {day.month}월 {day.day}일 {korean}"}
