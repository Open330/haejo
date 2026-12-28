"""Today's events from Calendar's week and month views, for the day it runs."""
import datetime
import unittest
from unittest import mock

from haejo import calendar_today, library
from haejo.flow import Flow, replay

DAY = datetime.date(2026, 12, 30)   # a Wednesday: not the weekday once stored


def tree(korean, month, today_events=(), present=True):
    """As read from macOS 27.3 (2026-12-28); the week as the recipe has always read it."""
    out = ['0 Window  Title: "캘린더", Identifier: "CALMainWindow" [focused]']
    out.append('    1 Group  Description: 월별 캘린더 영역, Value: 2026년 12월, Identifier: month-container' if month
               else '    1 Group  Description: week, Identifier: week-container')
    n = 2
    for day in range(28, 31 if present else 30):
        date = datetime.date(2026, 12, day)
        week = ('월요일', '화요일', '수요일')[day - 28] if korean else ('Monday', 'Tuesday', 'Wednesday')[day - 28]
        if month:
            title = f'12월 {day}일 {week}' if korean else f'{week}, December {day}'
            if date == DAY:
                title = ('오늘, ' if korean else 'Today, ') + title
            out.append(f'        {n} List  Title: {title}, Secondary Actions: ShowMenu')
        else:
            out.append(f'        {n} List  Description: {week}')
        n += 1
        for event in (today_events if date == DAY else ('어제 회의',)):
            role = 'Button' if month else 'StaticText'
            out.append(f'          {n} {role}  Description: {event}, Secondary Actions: ShowMenu')
            n += 1
    if month:
        out.append(f'      {n} Button  Title: 오늘, Identifier: today-button')
    return '\n'.join(out)


class Calendar:
    capabilities = frozenset()

    def __init__(self, shown):
        self.shown, self.calls = shown, []

    def observe(self, *_a, **_k):
        return {'type': 'observation', 'obs_id': 'o', 'tree': self.shown}

    def wait_until(self, _target, met, **_k):
        return self.observe() if met(self.shown) else {'type': 'error', 'error': 'timeout'}

    def act(self, _obs, _target, action, **_k):
        self.calls.append(action['name'])
        return {'type': 'acted'}


class CalendarTodayTests(unittest.TestCase):
    def run_on(self, shown, flow=None):
        with mock.patch.object(calendar_today.datetime, 'date', wraps=datetime.date) as date:
            date.today.return_value = DAY
            app = Calendar(shown)
            return replay(app, (flow or library.calendar_today()).bind()), app

    def test_both_views_in_both_languages_read_only_today(self):
        for korean in (True, False):
            for month in (True, False):
                for events in (('점심. 정오', '치과. 오후 3시'), ()):
                    with self.subTest(korean=korean, month=month, events=events):
                        result, app = self.run_on(tree(korean, month, events))
                        self.assertTrue(result.ok, result.log)
                        self.assertEqual(list(events), list(result.log[-1]['captured']['오늘 일정']))
                        self.assertEqual([], [name for name in app.calls if name not in ('menu', 'read')])

    def test_a_view_without_today_is_not_a_free_day(self):
        for month in (True, False):
            with self.subTest(month=month):
                result, _ = self.run_on(tree(True, month, present=False))
                self.assertFalse(result.ok)

    def test_a_stored_copy_does_not_keep_the_day_it_was_stored(self):
        with mock.patch.object(calendar_today.datetime, 'date', wraps=datetime.date) as date:
            date.today.return_value = datetime.date(2026, 12, 28)
            stored = library.calendar_today().to_json()
        result, _ = self.run_on(tree(True, False, ('점심. 정오',)), Flow.from_json(stored))
        self.assertEqual(['점심. 정오'], list(result.log[-1]['captured']['오늘 일정']))

    def test_an_older_copy_with_a_stored_monday_is_filled_in_too(self):
        old = library.calendar_today()
        old.params.update(weekday_en='Monday', weekday_ko='월요일')
        result, _ = self.run_on(tree(True, False, ('점심. 정오',)), old)
        self.assertEqual(['점심. 정오'], list(result.log[-1]['captured']['오늘 일정']))

    def test_names_are_the_ones_macos_showed(self):
        self.assertEqual({'weekday_en': 'Monday', 'weekday_ko': '월요일',
                          'today_en': 'Today, Monday, December 28', 'today_ko': '오늘, 12월 28일 월요일'},
                         calendar_today.names(datetime.date(2026, 12, 28)))


if __name__ == '__main__':
    unittest.main()
