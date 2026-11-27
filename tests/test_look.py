"""Choosing what to look at: no network, no site."""
import tempfile
import unittest
from datetime import date, datetime

from pathlib import Path

from teebot import runlog
from teebot.list_slots import IST
from teebot.look import open_free_slots, playing_date


def block(session, hole, opens, slots, guest_only=False):
    return {"session_name": session, "hole_no": hole, "booking_opening_time": opens, "slots": slots,
            "guest_only": guest_only}


DAY = {
    "booking_opening_day": "02-12-2026",
    "templates": {"template_details": [
        block("Morning", 1, "08:45 AM", ["06:04 AM", "06:11 AM"]),
        block("Afternoon", 10, "09:00 AM", ["12:17 PM", "12:24 PM"]),
        block("Morning", 1, "08:45 AM", ["07:00 AM"], guest_only=True),
    ]},
    "available_slots": {"1": [{"slot": "06:11 AM"}, {"slot": "07:00 AM"}], "10": [{"slot": "12:17 PM"}]},
}


def at(hour, minute):
    return datetime(2026, 12, 2, hour, minute, tzinfo=IST)


class Look(unittest.TestCase):
    def test_look_days(self):
        self.assertEqual(playing_date(date(2026, 11, 29)), "01-12-2026")   # Sunday -> Tuesday
        self.assertEqual(playing_date(date(2026, 12, 1)), "03-12-2026")    # Tuesday -> Thursday
        self.assertEqual(playing_date(date(2026, 12, 2)), "05-12-2026")    # Wednesday -> Saturday
        self.assertEqual(playing_date(date(2026, 12, 3)), "06-12-2026")    # Thursday -> Sunday
        self.assertEqual(playing_date(date(2026, 12, 4)), "")

    def test_only_free_member_slots_in_settled_windows(self):
        self.assertEqual(open_free_slots(DAY, at(8, 49)), [])
        self.assertEqual([s["time"] for s in open_free_slots(DAY, at(8, 51))], ["06:11 AM"])
        self.assertEqual([(s["time"], s["hole_no"]) for s in open_free_slots(DAY, at(9, 5))], [("06:11 AM", 1), ("12:17 PM", 10)])

    def test_nothing_before_the_opening_day(self):
        self.assertEqual(open_free_slots(DAY, datetime(2026, 12, 1, 23, 0, tzinfo=IST)), [])
        self.assertEqual(open_free_slots({}, at(9, 5)), [])

    def test_live_run_day_is_remembered(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(runlog.live_run_today(Path(tmp)))
            runlog.note_live_run(Path(tmp))
            self.assertTrue(runlog.live_run_today(Path(tmp)))
            (Path(tmp) / runlog.LIVE_RUN).write_text("2026-01-01")
            self.assertFalse(runlog.live_run_today(Path(tmp)))


if __name__ == "__main__":
    unittest.main()
