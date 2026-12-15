"""A bare end date in an analytics filter covers that whole day (JAP PAG-05, 14 December 2026).

LEGATUS asked for the conversations "created on 14 December 2026" with --start-date 2026-12-14
--end-date 2026-12-14; the routes read the end as midnight at the start of the 14th, found none and
LEGATUS reported that there really were none. The activity analysis already read it as the whole day.
"""
import unittest
from datetime import datetime

from fastapi import HTTPException

from creator_interface import analytics_router as routes
from lamb.services.activity_analysis import period


class DateRange(unittest.TestCase):
    def test_a_bare_end_date_covers_the_whole_day(self):
        start, end = routes._date_range("2026-12-14", "2026-12-14")
        self.assertEqual(start, datetime(2026, 12, 14))
        self.assertEqual(end, datetime(2026, 12, 14, 23, 59, 59, 999999))
        stamp = datetime(2026, 12, 14, 11, 45, 57)
        self.assertTrue(start <= stamp <= end)

    def test_an_end_with_a_time_is_kept_as_given(self):
        _, end = routes._date_range(None, "2026-12-14T10:00:00")
        self.assertEqual(end, datetime(2026, 12, 14, 10, 0))
        _, end = routes._date_range(None, "2026-12-14T10:00:00Z")
        self.assertEqual(end.replace(tzinfo=None), datetime(2026, 12, 14, 10, 0))

    def test_no_bounds_and_bad_input(self):
        self.assertEqual(routes._date_range(None, None), (None, None))
        with self.assertRaises(HTTPException) as caught:
            routes._date_range("14/12/2026", None)
        self.assertEqual(caught.exception.status_code, 400)

    def test_the_same_day_as_the_activity_analysis(self):
        _, end = routes._date_range("2026-12-14", "2026-12-14")
        _, analysis_end = period("2026-12-14", "2026-12-14")
        self.assertEqual(end, analysis_end.replace(tzinfo=None))

    def test_every_dated_route_uses_it(self):
        import inspect
        for endpoint in (routes.list_assistant_chats, routes.export_assistant_chats,
                         routes.get_assistant_stats, routes.get_assistant_timeline):
            with self.subTest(endpoint=endpoint.__name__):
                source = inspect.getsource(endpoint)
                self.assertIn("_date_range(start_date, end_date)", source)
                self.assertNotIn("end_dt = datetime.fromisoformat", source)


if __name__ == "__main__":
    unittest.main()
