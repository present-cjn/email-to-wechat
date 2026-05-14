import tempfile
import unittest
from datetime import date

from email_to_wechat.date_window import publishing_window
from email_to_wechat.state import StateStore


class ScheduleStateTests(unittest.TestCase):
    def test_mwf_windows(self):
        monday = publishing_window("mwf", date(2026, 5, 18))
        wednesday = publishing_window("mwf", date(2026, 5, 20))
        friday = publishing_window("mwf", date(2026, 5, 22))
        tuesday = publishing_window("mwf", date(2026, 5, 19))

        self.assertTrue(monday.should_publish)
        self.assertEqual((monday.date_from, monday.date_to), (date(2026, 5, 15), date(2026, 5, 18)))
        self.assertEqual((wednesday.date_from, wednesday.date_to), (date(2026, 5, 18), date(2026, 5, 20)))
        self.assertEqual((friday.date_from, friday.date_to), (date(2026, 5, 20), date(2026, 5, 22)))
        self.assertFalse(tuesday.should_publish)

    def test_mf_windows(self):
        friday = publishing_window("mf", date(2026, 5, 22))

        self.assertTrue(friday.should_publish)
        self.assertEqual((friday.date_from, friday.date_to), (date(2026, 5, 18), date(2026, 5, 22)))

    def test_issue_and_used_url_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state = StateStore(temp_dir + "/state.sqlite")
            self.assertFalse(state.is_issue_published("2026-05-18"))
            state.mark_issue("2026-05-18", "Title", "2026-05-15", "2026-05-18", "published", "draft")
            state.mark_used_urls("2026-05-18", ["https://example.com/a"])

            self.assertTrue(state.is_issue_published("2026-05-18"))
            self.assertTrue(state.is_used_url("https://example.com/a"))
            self.assertFalse(state.is_used_url("https://example.com/b"))

    def test_used_source_key_state_supports_cooldown(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state = StateStore(temp_dir + "/state.sqlite")
            state.mark_used_keys("2026-05-18", ["knowledge:yield_curve"])

            self.assertTrue(state.is_used_key("knowledge:yield_curve"))
            self.assertTrue(state.is_used_key("knowledge:yield_curve", cooldown_days=30))
            self.assertFalse(state.is_used_key("knowledge:other", cooldown_days=30))


if __name__ == "__main__":
    unittest.main()
