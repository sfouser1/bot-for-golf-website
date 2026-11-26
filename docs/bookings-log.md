# Bookings log

Every live booking attempt, booked or not, is kept in two places.

1. **On the Mac** (written by the bot itself, also by the unattended Friday buggy job):
   `~/.tngf-teebot/bookings-log/tee.csv` and `buggy.csv`. One row per attempt. Rehearsals add no row.
   The folder is outside Documents because macOS does not let scheduled jobs write there.
2. **Google Sheet "TNGF bookings log"**, tabs `Tee time` and `Buggy`, same columns. A Claude session copies
   new rows into it; the bot cannot reach Google by itself. The sheet's id is kept in
   `~/.tngf-teebot/bookings-log/synced.json`, with how many rows of each file are already in the sheet.

The sheet also has two tabs that fill themselves from a formula in cell A2: `My tee times` (rows where
`Made by` is `Bot` or `By hand on the site`) and `My buggies` (every row except `Source` = `On the site`).
Never write rows to those two tabs; add rows only to `Tee time` and `Buggy`. They sort themselves latest first.

The history before 2026-11-26 was filled in from the site's own booking lists and the job logs.

## Copying new rows to the sheet (for a Claude session)

Do this after every live tee-time run ends, after any buggy book/cancel command, and whenever the user asks
for bookings or buggy status.

1. `.venv/bin/python -m teebot.runlog pending` prints the sheet id and, for `tee` and `buggy`, `total` and `new_rows`.
2. If `new_rows` is not empty, append them with the Google Sheets `append_values` tool:
   range `Tee time!A1` or `Buggy!A1`, values exactly as printed.
   Then put the tab back in latest-first order (asked for on 2026-11-26) with `update_spreadsheet`:
   `{"sortRange": {"range": {"sheetId": ID, "startRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": N},
   "sortSpecs": [{"dimensionIndex": 0, "sortOrder": "DESCENDING"}]}}`, where ID and N are
   437882316 and 16 for `Tee time`, 2 and 12 for `Buggy`.
   Do not insert rows under the header instead: that moves the ranges the month shading and the
   `My ...` tabs rely on. The files on the Mac stay oldest first; only the sheet is reversed.
   Each tab shades alternate months (a conditional format on rows 2 down); it needs no upkeep.
   A sheet that cannot be updated never holds up a booking: the bot and the scheduled jobs write only to
   the files on the Mac, and the rows wait there until a later session copies them.
3. Only after the append succeeded: `.venv/bin/python -m teebot.runlog mark --tee TOTAL --buggy TOTAL`
   with the totals from step 1.
4. When rows were added, rebuild the folding groups (asked for on 2026-11-26). Each tab folds by
   year and, inside a year, by month; the latest row of a year or month stays in view as its title. The
   groups are fixed row positions, so they are wrong once rows move, on the `My ...` tabs too.
   - `get_spreadsheet` with `fields: ["sheets.properties.title", "sheets.rowGroups"]`.
   - One `update_spreadsheet` call: a `deleteDimensionGroup` for every group listed, the depth 2 ones
     first, each with the `range` exactly as read; then every request printed by
     `.venv/bin/python -m teebot.runlog groups` (run it after step 3; it works from the rows marked as
     copied). Those requests also fold every group except the latest two months that have rows and the
     year(s) they are in (`OPEN_MONTHS` in `teebot/runlog.py`), so whatever the user had opened by hand
     closes again.
5. Mention it in one short line only when rows were added. If the Google tools are not available in the
   session, say the rows are waiting on the Mac and carry on.

## Rows the bot cannot write by itself

- A tee time cancelled through Claude (there is no cancel command; it is done with the site's cancel call):
  `.venv/bin/python -m teebot.runlog add tee "Result=Cancelled" "Playing date=DD-MM-YYYY" "Session=Morning" "Slot=06:04 AM" "Hole=1" "Made by=Bot" "Notes=Cancelled at your request."`
- A booking or cancellation the user made by hand on the site, when a bookings list shows one that the log
  does not have: add it the same way with `Made by=By hand on the site` (buggy: `Source=By hand on the site`).

Columns are listed in `teebot/runlog.py` (`COLUMNS`).
