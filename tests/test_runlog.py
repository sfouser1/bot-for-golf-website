"""The bookings log: no network, no site, and nothing written outside a temp folder."""
import tempfile
import unittest
from pathlib import Path

from teebot import runlog
from teebot.buggy import log_row


class Rows(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_rows_keep_their_columns_and_commas(self):
        runlog.record("tee", {"Playing date": "26-11-2026", "Result": "Booked", "Slot": "06:04 AM",
                              "Order tried": "06:04 AM h1, 06:18 AM h1", "Not a column": "x"}, self.folder)
        row = runlog.read_rows("tee", self.folder)[0]
        self.assertEqual(list(row), runlog.COLUMNS["tee"])
        self.assertEqual((row["Playing date"], row["Day"]), ("2026-11-26", "Thu"))
        self.assertEqual(row["Order tried"], "06:04 AM h1, 06:18 AM h1")
        self.assertTrue(row["Attempt made at"])

    def test_pending_is_what_the_sheet_does_not_have(self):
        for result in ("Booked", "Full", "Cancelled"):
            runlog.record("buggy", {"Playing date": "27-11-2026", "Result": result}, self.folder)
        (self.folder / runlog.STATE).write_text('{"buggy": 2, "sheet": "abc"}')
        todo = runlog.pending(self.folder)
        self.assertEqual((todo["sheet"], todo["buggy"]["total"], len(todo["buggy"]["new_rows"])), ("abc", 3, 1))
        self.assertEqual(todo["buggy"]["new_rows"][0][5], "Cancelled")
        self.assertEqual(todo["tee"]["new_rows"], [])

    def test_a_folder_that_cannot_be_written_does_not_raise(self):
        blocked = self.folder / "file"
        blocked.write_text("")
        self.assertFalse(runlog.record("tee", {"Result": "Booked"}, blocked))

    def test_free_summary_leaves_out_guest_blocks_and_full_blocks(self):
        day = {"available_slots": {"1": [], "5": [{"slot": "06:25 AM"}]},
               "templates": {"template_details": [
                   {"session": 1, "session_name": "Morning", "hole_no": 1, "guest_only": False, "slots": ["06:04 AM"]},
                   {"session": 1, "session_name": "Morning", "hole_no": 5, "guest_only": False,
                    "slots": ["06:18 AM", "06:25 AM"]},
                   {"session": 1, "session_name": "Morning", "hole_no": 5, "guest_only": True, "slots": ["06:25 AM"]}]}}
        self.assertEqual(runlog.free_summary(day), "Morning h5: 06:25 AM")
        self.assertEqual(runlog.free_summary({}), "none")


class BuggyResults(unittest.TestCase):
    def test_result_lines(self):
        booked = log_row("BOOKED: buggy for Fri 27 Nov 2026, Afternoon, hole 1.", "", {"Hole": 1}, "Weekly job")
        self.assertEqual((booked["Result"], booked["Reason if failed"], booked["Source"]), ("Booked", "", "Weekly job"))
        full = log_row("FULL: no buggy is free. Use the watch command to catch a cancellation.", "", {}, "x")
        self.assertEqual(full["Result"], "Full")
        failed = log_row("NOT BOOKED.", "Refused: window not open (HTTP 400)", {}, "x")
        self.assertEqual(failed["Reason if failed"], "Last answer: window not open (HTTP 400)")
        self.assertEqual(log_row("NOT CANCELLED: still in the list", "", {}, "x")["Result"], "Not cancelled")

    def test_lines_that_are_not_results_add_no_row(self):
        self.assertIsNone(log_row("NOT OPEN YET: add --wait to wait for the window.", "", {}, "x"))
        self.assertIsNone(log_row("REHEARSAL: nothing booked.", "", {}, "x"))


if __name__ == "__main__":
    unittest.main()
