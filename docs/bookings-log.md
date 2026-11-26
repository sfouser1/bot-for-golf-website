# Bookings log

Every live booking attempt, booked or not, is kept in two places.

1. **On the Mac** (written by the bot itself, also by the unattended Friday buggy job):
   `~/.tngf-teebot/bookings-log/tee.csv` and `buggy.csv`. One row per attempt. Rehearsals add no row.
   The folder is outside Documents because macOS does not let scheduled jobs write there.
2. **Google Sheet "TNGF bookings log"**, tabs `Tee time` and `Buggy`, same columns. A Claude session copies
   new rows into it; the bot cannot reach Google by itself. The sheet's id is kept in
   `~/.tngf-teebot/bookings-log/synced.json`, with how many rows of each file are already in the sheet.

The history before 2026-11-26 was filled in from the site's own booking lists and the job logs.

## Copying new rows to the sheet (for a Claude session)

Do this after every live tee-time run ends, after any buggy book/cancel command, and whenever the user asks
for bookings or buggy status.

1. `.venv/bin/python -m teebot.runlog pending` prints the sheet id and, for `tee` and `buggy`, `total` and `new_rows`.
2. If `new_rows` is not empty, append them with the Google Sheets `append_values` tool:
   range `Tee time!A1` or `Buggy!A1`, values exactly as printed.
3. Only after the append succeeded: `.venv/bin/python -m teebot.runlog mark --tee TOTAL --buggy TOTAL`
   with the totals from step 1.
4. Mention it in one short line only when rows were added. If the Google tools are not available in the
   session, say the rows are waiting on the Mac and carry on.

## Rows the bot cannot write by itself

- A tee time cancelled through Claude (there is no cancel command; it is done with the site's cancel call):
  `.venv/bin/python -m teebot.runlog add tee "Result=Cancelled" "Playing date=DD-MM-YYYY" "Session=Morning" "Slot=06:04 AM" "Hole=1" "Made by=Bot" "Notes=Cancelled at your request."`
- A booking or cancellation the user made by hand on the site, when a bookings list shows one that the log
  does not have: add it the same way with `Made by=By hand on the site` (buggy: `Source=By hand on the site`).

Columns are listed in `teebot/runlog.py` (`COLUMNS`).
