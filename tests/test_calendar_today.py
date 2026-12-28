"""Today's events from Calendar's day, week and month views, for the day it runs."""
import datetime
import unittest
from unittest import mock

from haejo import calendar_today, library
from haejo.flow import Flow, replay

VIEWS = ('day', 'week', 'month', 'weekday')
DAY = datetime.date(2026, 12, 30)   # a Wednesday: not the weekday once stored


def tree(korean, view, today_events=(), present=True):
    """As read from macOS 27.3 (2026-12-28) in both languages. `weekday` is the
    week as it was before that: no date in a column's name or identifier."""
    out = ['0 Window  Title: "캘린더", Identifier: "CALMainWindow" [focused]',
           f'    1 Group  LabelsV1: Description: "캘린더 영역", Value: "December, 2026", '
           f'Identifier: "{"week" if view == "weekday" else view}-container"']
    n = 2
    for day in ([] if view == 'year' else [30] if view == 'day' and present else [29] if view == 'day'
                else range(28, 31 if present else 30)):
        date = datetime.date(2026, 12, day)
        week = ('월요일', '화요일', '수요일')[day - 28] if korean else ('Monday', 'Tuesday', 'Wednesday')[day - 28]
        if view == 'month':
            title = f'12월 {day}일 {week}' if korean else f'{week}, December {day}'
            if date == DAY:
                title = ('오늘, ' if korean else 'Today, ') + title
            out.append(f'        {n} List  LabelsV1: Title: "{title}", Secondary Actions: ShowMenu')
        elif view == 'weekday':
            out.append(f'        {n} List  Description: {week}')
        else:
            title = f'{week}, 12월 {day}일' if korean else f'{week}, December {day}'
            if date == DAY:
                title += ', 현재: 오전 6:59' if korean else ', Now 6:59 AM'
            out.append(f'        {n} List  LabelsV1: Description: "{title}", '
                       f'Identifier: "day-column-{date}", Secondary Actions: ShowMenu')
        n += 1
        for event in (today_events if date == DAY else ('어제 회의',)):
            role = 'Button' if view == 'month' else 'StaticText'
            out.append(f'          {n} {role}  Description: {event}, Secondary Actions: ShowMenu')
            n += 1
            if view in ('day', 'week'):   # its visible text, which must not be read twice
                out += [f'            {n} StaticText  Value: {event} 시작',
                        f'              {n + 1} StaticText  Value: {event}']
                n += 2
                if '하루 종일' in event:
                    out.append(f'              {n} Image  Description: Holiday')
                    n += 1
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

    def test_every_view_in_both_languages_read_only_today(self):
        for korean in (True, False):
            for view in VIEWS:
                for events in (('점심. 정오', '치과. 오후 3시'), ('새해. 하루 종일', '치과. 오후 3시'),
                               tuple(f'일정 {n}. 오후' for n in range(20)), ()):
                    with self.subTest(korean=korean, view=view, events=events):
                        result, app = self.run_on(tree(korean, view, events))
                        self.assertTrue(result.ok, result.log)
                        self.assertEqual(list(events), list(result.log[-1]['captured']['오늘 일정']))
                        self.assertEqual([], [name for name in app.calls if name not in ('menu', 'read')])

    def test_a_view_without_today_is_not_a_free_day(self):
        for view in (*VIEWS, 'year'):
            with self.subTest(view=view):
                result, _ = self.run_on(tree(True, view, present=False))
                self.assertFalse(result.ok)

    def test_a_stored_copy_does_not_keep_the_day_it_was_stored(self):
        with mock.patch.object(calendar_today.datetime, 'date', wraps=datetime.date) as date:
            date.today.return_value = datetime.date(2026, 12, 28)
            stored = library.calendar_today().to_json()
        result, _ = self.run_on(tree(True, 'week', ('점심. 정오',)), Flow.from_json(stored))
        self.assertEqual(['점심. 정오'], list(result.log[-1]['captured']['오늘 일정']))

    def test_an_older_copy_with_a_stored_monday_is_filled_in_too(self):
        old = library.calendar_today()
        old.params.update(weekday_en='Monday', weekday_ko='월요일')
        result, _ = self.run_on(tree(True, 'weekday', ('점심. 정오',)), old)
        self.assertEqual(['점심. 정오'], list(result.log[-1]['captured']['오늘 일정']))

    def test_names_are_the_ones_macos_showed(self):
        self.assertEqual({'today_column': 'day-column-2026-12-28', 'weekday_en': 'Monday', 'weekday_ko': '월요일',
                          'today_en': 'Today, Monday, December 28', 'today_ko': '오늘, 12월 28일 월요일'},
                         calendar_today.names(datetime.date(2026, 12, 28)))


if __name__ == '__main__':
    unittest.main()
