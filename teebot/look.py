"""Look at the tee slots after a booking window has opened. Read-only.

Logs in, loads the slots for the playing day, notes which member slots are free
and logs out. Nothing is held or booked: this file makes no hold or confirm call.

A scheduled job runs it a few minutes after the weekly windows (see
LOOK_DAYS and buggy-schedule.sh).

Usage:
    .venv/bin/python -m teebot.look                     # the day whose window opened today
    .venv/bin/python -m teebot.look --date 01-12-2026
"""
import argparse
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

import requests
from dotenv import load_dotenv

from . import runlog
from .book import parse_time, server_clock_offset
from .client import TngfClient, TngfError
from .list_slots import IST

# Weekday of the look (Monday is 0) -> days ahead to the playing day whose window opened that day.
# Sunday for Tuesday play, Tuesday for Thursday play, Wednesday for Saturday play, Thursday for
# Sunday play. A look is skipped on any day a real booking run was started (see main).
LOOK_DAYS = {6: 2, 1: 2, 2: 3, 3: 3}
SETTLE = 5 * 60        # only count slots whose window opened at least this many seconds ago


def playing_date(today) -> str:
    """The playing day (DD-MM-YYYY) to look at on this date, or "" if it is not a look day."""
    ahead = LOOK_DAYS.get(today.weekday())
    return (today + timedelta(days=ahead)).strftime("%d-%m-%Y") if ahead else ""


def open_free_slots(day: dict, now: datetime, settle: int = SETTLE) -> list:
    """Free member slots in blocks whose booking window opened at least `settle` seconds before `now`."""
    try:
        opening_day = datetime.strptime(day.get("booking_opening_day", ""), "%d-%m-%Y")
    except ValueError:
        return []
    free = {str(h): {e["slot"] for e in entries} for h, entries in (day.get("available_slots") or {}).items()}
    out = []
    for block in (day.get("templates") or {}).get("template_details") or []:
        if block["guest_only"]:
            continue
        opens = parse_time(block["booking_opening_time"])
        opened = datetime(opening_day.year, opening_day.month, opening_day.day, opens.hour, opens.minute, tzinfo=IST)
        if (now - opened).total_seconds() < settle:
            continue
        for label in block["slots"]:
            if label in free.get(str(block["hole_no"]), set()):
                out.append({"hole_no": block["hole_no"], "time": label, "session": block["session_name"]})
    return out


def booking_run_going() -> bool:
    """True while a real booking run is going: a second login would end its session."""
    try:
        return subprocess.run(["pgrep", "-f", r"teebot\.book"], capture_output=True).returncode == 0
    except OSError:
        return False


def say(line: str) -> None:
    print(f"[{datetime.now(IST):%Y-%m-%d %H:%M:%S}] {line}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", default="", help="playing day, DD-MM-YYYY (default: the day whose window opened today)")
    args = parser.parse_args()

    date = args.date or playing_date(datetime.now(IST).date())
    if not date:
        say("Not a look day (Sunday, Tuesday, Wednesday or Thursday): nothing done.")
        return 0
    try:
        label = datetime.strptime(date, "%d-%m-%Y").strftime("%a %d-%m-%Y")
    except ValueError:
        print(f"Date must be DD-MM-YYYY, got {date!r}.", file=sys.stderr)
        return 2
    if runlog.live_run_today():
        say("A tee booking run was started today: no look, so there is only one login today.")
        return 0
    if booking_run_going():
        say("A booking run is going: skipped, so its login is not ended.")
        return 0

    load_dotenv()
    member_id = os.environ.get("TNGF_MEMBER_ID", "").strip()
    password = os.environ.get("TNGF_PASSWORD", "")
    if not member_id or not password:
        say("PROBLEM: TNGF_MEMBER_ID and TNGF_PASSWORD are not in .env.")
        return 2

    client = TngfClient()
    try:
        client.login(member_id, password)
        day = client.slots_for_date(date).get("data") or {}
        now = datetime.fromtimestamp(time.time() + server_clock_offset(client), IST)
        slots = open_free_slots(day, now)
        if not slots:
            say(f"Looked at {label}: no free member slot in a window that has been open five minutes. ")
            return 0
        by_session = {}
        for slot in slots:
            by_session.setdefault(slot["session"].lower(), []).append(f"{slot['time']} h{slot['hole_no']}")
        say(f"Looked at {label}: {len(slots)} member slots free. "
            + "; ".join(f"{name}: {', '.join(times)}" for name, times in by_session.items())
            + ". Nothing held or booked.")
        return 0
    except (TngfError, requests.RequestException, ValueError, KeyError) as err:
        say(f"PROBLEM looking at {label}: {type(err).__name__}: {err}.")
        return 1
    finally:
        client.logout()


if __name__ == "__main__":
    sys.exit(main())
