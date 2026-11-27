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

    def test_groups_leave_the_first_row_of_each_year_and_month_as_the_title(self):
        stamps = ["2026-11-24 12:00:00", "2026-11-22 12:00:00", "2026-10-28 09:00:23", "2026-08-20 09:00:20",
                  "2026-08-19 09:00:20", "2025-08-07 09:00:11", "2025-08-06 13:26:42", "2025-08-02 11:22:32",
                  "2024-12-12 09:10:26"]
        made = runlog.group_requests(stamps, 7)
        self.assertEqual(made[0]["updateDimensionProperties"]["properties"], {"hiddenByUser": False})
        spans = [(r["addDimensionGroup"]["range"]["startIndex"], r["addDimensionGroup"]["range"]["endIndex"])
                 for r in made if "addDimensionGroup" in r]
        # sheet rows 2-10; years 2026 (rows 2-6) and 2025 (rows 7-9), then months Nov 2026, Aug 2026, Aug 2025
        self.assertEqual(spans, [(2, 6), (7, 9), (2, 3), (5, 6), (7, 9)])
        folded = [(g["depth"], g["range"]["startIndex"], g["range"]["endIndex"])
                  for g in (r["updateDimensionGroup"]["dimensionGroup"] for r in made if "updateDimensionGroup" in r)]
        # open: Nov and Oct 2026 and the year 2026; folded: Aug 2026, Aug 2025, the year 2025
        self.assertEqual(folded, [(2, 5, 6), (2, 7, 9), (1, 7, 9)])
        self.assertEqual(len(runlog.group_requests(stamps[-1:], 7)), 1)

    def test_groups_cover_only_rows_already_in_the_sheet(self):
        for date in ("26-11-2026", "24-11-2026", "22-11-2026"):
            runlog.record("tee", {"Playing date": date, "Result": "Booked", "Made by": "Bot",
                                  "Attempt made at": "2026-11-20 12:00:0" + date[1]}, self.folder)
        (self.folder / runlog.STATE).write_text('{"tee": 2}')
        made = runlog.groups(self.folder)
        self.assertEqual((made["Tee time"]["rows"], made["My tee times"]["rows"], made["Buggy"]["rows"]), (2, 2, 0))
        # The two tabs that hold rows are sorted by playing date once every row is in view.
        self.assertEqual([next(iter(r)) for r in made["Tee time"]["requests"][:2]],
                         ["updateDimensionProperties", "sortRange"])
        self.assertNotIn("sortRange", [next(iter(r)) for r in made["My tee times"]["requests"]])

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
