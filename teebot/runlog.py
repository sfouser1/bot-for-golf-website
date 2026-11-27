"""A log of every booking attempt, kept on this Mac.

Each live tee-time or buggy attempt adds one row to a CSV file in
~/.tngf-teebot/bookings-log (a folder the scheduled jobs can write to, unlike
Documents). A Claude session copies new rows to the Google Sheet:

    .venv/bin/python -m teebot.runlog pending              # rows not yet in the sheet, as JSON
    .venv/bin/python -m teebot.runlog mark --tee 5 --buggy 3   # after copying: counts from `pending`
    .venv/bin/python -m teebot.runlog add tee "Result=Cancelled" "Playing date=22-11-2026" "Slot=01:41 PM"
    .venv/bin/python -m teebot.runlog message yes|no       # did the last buggy result reach iMessage
    .venv/bin/python -m teebot.runlog groups               # the sheet's year and month row groups, as JSON

Writing a row never stops a booking: every failure here is swallowed.
"""
import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from .list_slots import IST

LOG_DIR = Path.home() / ".tngf-teebot" / "bookings-log"
STATE = "synced.json"

COLUMNS = {
    "tee": ["Attempt made at", "Playing date", "Day", "Session", "Result", "Slot", "Hole",
            "Choice obtained", "Order tried", "Seconds after opening", "Players",
            "Answer for each choice", "Slots free just after", "Reason if failed", "Made by", "Notes"],
    "buggy": ["Attempt made at", "Playing date", "Day", "Session", "Hole", "Result", "Source",
              "Buggies free at the time", "Looks made", "Reason if failed", "iMessage sent", "Notes"],
}


# The sheet's tabs: numeric id, which log feeds it, and which rows it shows.
TABS = {
    "Tee time": (437882316, "tee", lambda row: True),
    "Buggy": (2, "buggy", lambda row: True),
    "My tee times": (1001, "tee", lambda row: row.get("Made by") in ("Bot", "By hand on the site")),
    "My buggies": (1002, "buggy", lambda row: row.get("Source") not in ("", None, "On the site")),
}


LIVE_RUN = "last-live-run"   # the day of the latest real tee booking run; the weekly look reads it


def note_live_run(folder: Path = None) -> None:
    """Remember that a real booking run started today. Never raises."""
    try:
        folder = folder or LOG_DIR
        folder.mkdir(parents=True, exist_ok=True)
        (folder / LIVE_RUN).write_text(datetime.now(IST).strftime("%Y-%m-%d"))
    except OSError:
        pass


def live_run_today(folder: Path = None) -> bool:
    try:
        return ((folder or LOG_DIR) / LIVE_RUN).read_text().strip() == datetime.now(IST).strftime("%Y-%m-%d")
    except OSError:
        return False


def stamp(moment: datetime = None) -> str:
    """Year first, so a spreadsheet reads it as a date whatever its region."""
    return (moment or datetime.now(IST)).strftime("%Y-%m-%d %H:%M:%S")


def iso_date(text: str) -> str:
    """The bot's DD-MM-YYYY as YYYY-MM-DD; anything else is left alone."""
    try:
        return datetime.strptime(text, "%d-%m-%Y").strftime("%Y-%m-%d")
    except ValueError:
        return text


def day_name(date_iso: str) -> str:
    try:
        return datetime.strptime(date_iso, "%Y-%m-%d").strftime("%a")
    except ValueError:
        return ""


def read_rows(kind: str, folder: Path = None) -> list:
    path = (folder or LOG_DIR) / f"{kind}.csv"
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write_rows(kind: str, rows: list, folder: Path = None) -> None:
    folder = folder or LOG_DIR
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{kind}.csv.new"
    with tmp.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS[kind], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(folder / f"{kind}.csv")


def record(kind: str, fields: dict, folder: Path = None) -> bool:
    """Add one row. Returns False (and says so) instead of raising."""
    try:
        folder = folder or LOG_DIR
        folder.mkdir(parents=True, exist_ok=True)
        row = {name: "" for name in COLUMNS[kind]}
        row.update({k: str(v) for k, v in fields.items() if k in row and v is not None})
        row["Attempt made at"] = row["Attempt made at"] or stamp()
        row["Playing date"] = iso_date(row["Playing date"])
        row["Day"] = row["Day"] or day_name(row["Playing date"])
        path = folder / f"{kind}.csv"
        new = not path.exists()
        with path.open("a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS[kind])
            if new:
                writer.writeheader()
            writer.writerow(row)
        return True
    except Exception as err:  # the log must never break a booking
        print(f"(Bookings log not written: {err})", file=sys.stderr)
        return False


def free_summary(day: dict) -> str:
    """Free member slots for a day, e.g. 'Morning h5: 06:25 AM; Afternoon h10: 01:23 PM'."""
    free = {str(h): {e["slot"] for e in entries} for h, entries in (day.get("available_slots") or {}).items()}
    parts = []
    blocks = (day.get("templates") or {}).get("template_details") or []
    for block in sorted(blocks, key=lambda b: (b.get("session", 0), b["hole_no"])):
        if block.get("guest_only"):
            continue
        open_slots = [t for t in block["slots"] if t in free.get(str(block["hole_no"]), set())]
        if open_slots:
            parts.append(f"{block['session_name']} h{block['hole_no']}: {', '.join(open_slots)}")
    return "; ".join(parts) or "none"


def synced(folder: Path = None) -> dict:
    try:
        return json.loads(((folder or LOG_DIR) / STATE).read_text())
    except (OSError, ValueError):
        return {}


def pending(folder: Path = None) -> dict:
    done = synced(folder)
    out = {"sheet": done.get("sheet", "")}
    for kind, names in COLUMNS.items():
        rows = read_rows(kind, folder)
        start = min(int(done.get(kind, 0)), len(rows))
        out[kind] = {"total": len(rows), "already_in_sheet": start,
                     "new_rows": [[row.get(n, "") for n in names] for row in rows[start:]]}
    return out


def runs(keys: list) -> list:
    """(start, end) of each stretch of equal neighbours, end not included."""
    out, start = [], 0
    for i in range(1, len(keys) + 1):
        if i == len(keys) or keys[i] != keys[start]:
            out.append((start, i))
            start = i
    return out


OPEN_MONTHS = 2   # the latest months with rows that stay unfolded; everything else is folded


def group_requests(stamps: list, sheet_id: int) -> list:
    """Row groups for a tab whose data rows (from row 2 down) carry these timestamps, latest first.

    The first row of each year and of each month stays outside its group, so it remains
    in view as the group's title when the group is folded. Years are the outer level.
    Every group is folded except the latest OPEN_MONTHS months and the years they are in.
    The first request shows every row again, in case groups deleted just before left rows hidden.
    """
    def span(start: int, end: int) -> dict:   # data rows start+1 .. end-1; data row i is sheet row index i+1
        return {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": start + 2, "endIndex": end + 1}

    months = [t[:7] for t in stamps]
    keep_open = set(sorted(set(months), reverse=True)[:OPEN_MONTHS])
    open_years = {m[:4] for m in keep_open}
    levels = [(1, [t[:4] for t in stamps], open_years), (2, months, keep_open)]
    made = [(depth, keys[s], span(s, e)) for depth, keys, _ in levels for s, e in runs(keys) if e - s > 1]
    show_all = {"updateDimensionProperties": {
        "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 1},
        "properties": {"hiddenByUser": False}, "fields": "hiddenByUser"}}
    add = [{"addDimensionGroup": {"range": rng}} for _, _, rng in made]
    fold = [{"updateDimensionGroup": {"dimensionGroup": {"range": rng, "depth": depth, "collapsed": True},
                                      "fields": "collapsed"}}
            for depth, key, rng in sorted(made, key=lambda g: -g[0])
            if key not in levels[depth - 1][2]]
    return [show_all] + add + fold


def groups(folder: Path = None) -> dict:
    """Group requests for every tab, from the rows already copied to the sheet."""
    done = synced(folder)
    out = {}
    for title, (sheet_id, kind, shown) in TABS.items():
        rows = read_rows(kind, folder)[:int(done.get(kind, 0))]
        # The sheet is sorted by playing date, latest first, so the groups follow that column.
        stamps = sorted((r["Playing date"] for r in rows if shown(r)), reverse=True)
        requests = group_requests(stamps, sheet_id)
        if not title.startswith("My "):
            # Sort while every row is in view (a sort leaves folded rows where they are): after the
            # show-all request, before the groups. Playing date, then attempt time, latest first.
            requests.insert(1, {"sortRange": {
                "range": {"sheetId": sheet_id, "startRowIndex": 1, "startColumnIndex": 0,
                          "endColumnIndex": len(COLUMNS[kind])},
                "sortSpecs": [{"dimensionIndex": 1, "sortOrder": "DESCENDING"},
                              {"dimensionIndex": 0, "sortOrder": "DESCENDING"}]}})
        out[title] = {"sheetId": sheet_id, "rows": len(stamps), "requests": requests}
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="The bookings log and what is still to copy to the sheet.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pending", help="rows not yet copied to the Google Sheet, as JSON")
    mark = sub.add_parser("mark", help="record how many rows are now in the sheet")
    mark.add_argument("--tee", type=int)
    mark.add_argument("--buggy", type=int)
    mark.add_argument("--sheet", help="the Google Sheet's id or link")
    add = sub.add_parser("add", help='add a row by hand: add tee "Result=Cancelled" "Slot=06:04 AM"')
    add.add_argument("kind", choices=sorted(COLUMNS))
    add.add_argument("fields", nargs="+", help='"Column=value"')
    message = sub.add_parser("message", help="note whether the last buggy result was sent by iMessage")
    message.add_argument("sent", choices=["yes", "no"])
    sub.add_parser("groups", help="the sheet's year and month row groups, as JSON requests")
    args = parser.parse_args()

    if args.command == "groups":
        print(json.dumps(groups()))
    elif args.command == "pending":
        print(json.dumps(pending(), indent=1))
    elif args.command == "mark":
        state = synced()
        for key in ("tee", "buggy", "sheet"):
            if getattr(args, key) is not None:
                state[key] = getattr(args, key)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / STATE).write_text(json.dumps(state))
        print(json.dumps(state))
    elif args.command == "add":
        fields = dict(f.split("=", 1) for f in args.fields)
        unknown = [k for k in fields if k not in COLUMNS[args.kind]]
        if unknown:
            print(f"No such column: {', '.join(unknown)}. Columns: {', '.join(COLUMNS[args.kind])}",
                  file=sys.stderr)
            return 2
        return 0 if record(args.kind, fields) else 1
    elif args.command == "message":
        try:
            rows = read_rows("buggy")
            if rows:
                rows[-1]["iMessage sent"] = args.sent.capitalize()
                write_rows("buggy", rows)
        except Exception as err:
            print(f"(Bookings log not updated: {err})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
