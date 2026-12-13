"""Change the players on a tee time that is already booked.

Usage:
    .venv/bin/python -m teebot.players --date 15-12-2026                       # show the booking
    .venv/bin/python -m teebot.players --date 15-12-2026 --remove IMFN109      # rehearse a change
    .venv/bin/python -m teebot.players --date 15-12-2026 --remove IMFN109 --add PM954 --live

The whole player list is sent in one request (the same call that confirms a booking, with
the new list), so the slot never passes through a state with fewer players than the final
list. The final list must have 3 or 4 members and must keep you in it.

Proven on 2026-12-13 on a booked four-ball: one player removed, then added back. The site
answers HTTP 200 to such a change (202 when a held slot is first confirmed).
"""
import argparse
import json
import os
import sys

from dotenv import load_dotenv

from .client import TngfClient, TngfError
from .group import ENV_FILE, booking_run_active

MIN_PLAYERS, MAX_PLAYERS = 3, 4


def label(player: dict) -> str:
    name = f"{player.get('first_name', '')} {player.get('last_name', '')}".strip()
    return f"{name} ({player.get('username', '?')})"


def names(players: list) -> str:
    return ", ".join(label(p) for p in players)


def main() -> int:
    parser = argparse.ArgumentParser(description="Change the players on a booked tee time.")
    parser.add_argument("--date", required=True, help="playing date, DD-MM-YYYY")
    parser.add_argument("--time", help='tee time such as "06:11 AM", if you have more than one booking that day')
    parser.add_argument("--remove", nargs="*", default=[], metavar="ID", help="membership IDs to take off")
    parser.add_argument("--add", nargs="*", default=[], metavar="ID", help="membership IDs to put on")
    parser.add_argument("--live", action="store_true", help="really change it (default: rehearse)")
    args = parser.parse_args()
    remove = [x.strip().upper() for x in args.remove]
    add = [x.strip().upper() for x in args.add]

    load_dotenv(ENV_FILE)
    me = os.environ.get("TNGF_MEMBER_ID", "").strip().upper()
    password = os.environ.get("TNGF_PASSWORD", "")
    if not me or not password:
        print("Fill in TNGF_MEMBER_ID and TNGF_PASSWORD in .env first.", file=sys.stderr)
        return 2
    if booking_run_active():
        print("A booking run is going. Logging in now would end its session; try again after it.",
              file=sys.stderr)
        return 1

    client = TngfClient()
    try:
        client.login(me, password)
        bookings = client.my_bookings(args.date)
        if args.time:
            bookings = [b for b in bookings if b.get("time", "").upper() == args.time.strip().upper()]
        if len(bookings) != 1:
            found = ", ".join(b.get("time", "?") for b in bookings) or "none"
            print(f"Stopped: need exactly one booking on {args.date}; found {found}.", file=sys.stderr)
            return 1
        booking = bookings[0]
        current = booking.get("players", [])
        print(f"Booking: {args.date}, {booking.get('time')}, hole {booking.get('hole_no')}")
        print(f"Players now: {names(current)}")
        if not remove and not add:
            return 0

        if booking.get("guests"):
            print("Stopped: this booking has guests; changing it is not supported.", file=sys.stderr)
            return 1
        on_slot = {str(p.get("username", "")).upper() for p in current}
        problems = [f"{x} is not on the booking" for x in remove if x not in on_slot]
        problems += [f"{x} is already on the booking" for x in add if x in on_slot and x not in remove]
        if me in remove:
            problems.append("you cannot take yourself off")
        new_players = [p for p in current if str(p.get("username", "")).upper() not in remove]
        if add:
            by_username = {str(m.get("username", "")).upper(): m for m in client.members()}
            for x in add:
                if x not in by_username:
                    problems.append(f"{x} is not in the member list")
                elif x not in {str(p.get("username", "")).upper() for p in new_players}:
                    new_players.append(by_username[x])
        if not MIN_PLAYERS <= len(new_players) <= MAX_PLAYERS:
            problems.append(f"the new list has {len(new_players)} players; it must have "
                            f"{MIN_PLAYERS} to {MAX_PLAYERS}")
        if problems:
            print("Stopped: " + "; ".join(problems) + ".", file=sys.stderr)
            return 1

        print(f"Players after: {names(new_players)}")
        if not args.live:
            print("\nRehearsal only: nothing was changed. Add --live to change it.")
            return 0

        resp = client.confirm_slot(booking["url"], [p["id"] for p in new_players])
        # The reply body carries the players' contact details: print the status only.
        print(f"Site answered HTTP {resp.status_code}.")
        if resp.status_code >= 400:
            print(f"Its message: {resp.text[:300]}")
        after = [b for b in client.my_bookings(args.date) if b.get("url") == booking["url"]]
        if not after:
            print("WARNING: the booking is no longer in your booking list. Check the club site now.")
            return 1
        got = after[0].get("players", [])
        print(f"Players on the site now: {names(got)}")
        want = sorted(p["id"] for p in new_players)
        if sorted(p.get("id") for p in got) == want:
            print("CHANGED: the booking has the new players.")
            return 0
        print("NOT CHANGED: the site still shows a different list.")
        return 1
    except TngfError as err:
        print(f"Stopped: {err}", file=sys.stderr)
        return 1
    except (KeyError, json.JSONDecodeError) as err:
        print(f"Stopped: unexpected data from the site ({err!r}).", file=sys.stderr)
        return 1
    finally:
        closed = client.logout()
        if closed:
            print("Logged out: " + ", ".join(closed))


if __name__ == "__main__":
    sys.exit(main())
