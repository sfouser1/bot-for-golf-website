"""Book a tee slot for your group.

Without --live this is a rehearsal: it logs in, works out which slots it would
try and in what order, and stops. With --live it holds and books one slot.

When the window opens, requests for the preferred slots overlap (see race.py),
so one slow reply cannot hold up the rest. At most one slot is booked; any
other slot it managed to hold is released straight away.

Usage:
    .venv/bin/python -m teebot.book --target "06:30 AM"                 # rehearsal, next Sunday
    .venv/bin/python -m teebot.book --target "06:30 AM" --live --wait   # wait for the window, then book
"""
import argparse
import math
import os
import queue
import sys
import threading
import time
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import urljoin

import requests
from dotenv import load_dotenv

from . import runlog
from .client import BOOKING, TIMEOUT, TngfClient, TngfError
from .list_slots import IST, next_sunday
from .race import ERROR, HELD, NOT_OPEN, OTHER, SESSION, TAKEN, Race, Reply

LOGIN_LEAD = 120      # log in this many seconds before the window opens
TRY_FOR = 30          # keep trying this many seconds after the window opens
WARM_LEAD = 10        # open the connections this many seconds before the window opens
MAX_INFLIGHT = 3      # requests in flight for one slot at the same time, once the window is open
HOLD_TIMEOUT = (5, 15)  # seconds to connect, seconds to wait for the reply


def parse_time(label: str) -> datetime:
    return datetime.strptime(label.strip().upper(), "%I:%M %p")


def minutes(label: str) -> int:
    t = parse_time(label)
    return t.hour * 60 + t.minute


def order_for(name: str, usual: list, env: dict) -> list:
    """The order of times (minutes) for a booking asked for by `name`.

    Someone who wants other times first has a line TNGF_ORDER_<NAME> in .env, e.g.
    TNGF_ORDER_DHANA=06:18 AM,06:25 AM. Those times are tried first, in that order, and the
    rest of the usual order follows. Raises ValueError if there is no such line or it cannot be read.
    """
    times = (env.get(f"TNGF_ORDER_{name.strip().upper()}") or "").strip()
    if not times:
        raise ValueError(f"no TNGF_ORDER_{name.strip().upper()} line in .env")
    first = [minutes(t) for t in times.split(",") if t.strip()]
    return first + [m for m in usual if m not in first]


def players_for(name: str, env: dict) -> list:
    """The other players kept for bookings asked for by `name` (TNGF_PLAYERS_<NAME> in .env), or []."""
    line = env.get(f"TNGF_PLAYERS_{name.strip().upper()}") or ""
    return [p.strip().upper() for p in line.split(",") if p.strip()]


def pick_candidates(day: dict, session: str, target: str, earliest: str, latest: str, holes: list,
                    include_taken: bool = False) -> list:
    """Free member slots in the window, closest to the target first."""
    free = {str(h): {e["slot"] for e in entries} for h, entries in (day.get("available_slots") or {}).items()}
    out = []
    for block in (day.get("templates") or {}).get("template_details") or []:
        if block["guest_only"] or block["session_name"].lower() != session.lower():
            continue
        if block["hole_no"] not in holes:
            continue
        for label in block["slots"]:
            if not include_taken and label not in free.get(str(block["hole_no"]), set()):
                continue
            if earliest and minutes(label) < minutes(earliest):
                continue
            if latest and minutes(label) > minutes(latest):
                continue
            out.append({"hole_no": block["hole_no"], "time": label, "opens": block["booking_opening_time"],
                        "min_members": block["min_members"], "max_players": block["max_players"]})
    out.sort(key=lambda c: (abs(minutes(c["time"]) - minutes(target)), holes.index(c["hole_no"])))
    return out


def choose_slots(day: dict, session: str, target: str, earliest: str, latest: str, holes: list,
                 order: list, holes_first: bool = False, include_taken: bool = False) -> list:
    """The slots to try, in the order to try them. `order` is a list of minutes, or empty."""
    candidates = pick_candidates(day, session, target or "12:00 PM", earliest, latest, holes, include_taken)
    if order:
        candidates = [c for c in candidates if minutes(c["time"]) in order]
        if holes_first:
            candidates.sort(key=lambda c: (holes.index(c["hole_no"]), order.index(minutes(c["time"]))))
        else:
            candidates.sort(key=lambda c: (order.index(minutes(c["time"])), holes.index(c["hole_no"])))
    return candidates


def opening_moment(day: dict, candidates: list) -> datetime:
    opens = parse_time(candidates[0]["opens"])
    d = datetime.strptime(day["booking_opening_day"], "%d-%m-%Y")
    return datetime(d.year, d.month, d.day, opens.hour, opens.minute, tzinfo=IST)


def listed_opening(day: dict, session: str, holes: list) -> Optional[datetime]:
    """When the site says this session opens, even if none of its slots is free. None if it does not say."""
    for block in (day.get("templates") or {}).get("template_details") or []:
        try:
            if block["guest_only"] or block["session_name"].lower() != session.lower():
                continue
            if block["hole_no"] not in holes:
                continue
            return opening_moment(day, [{"opens": block["booking_opening_time"]}])
        except (KeyError, ValueError, TypeError, AttributeError):
            return None
    return None


WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def assumed_opening(date_ddmmyyyy: str, rule: str) -> datetime:
    """`rule` is like "Thu 08:45 AM": that time on the last such weekday before the playing date."""
    name, _, clock = rule.strip().partition(" ")
    weekday = WEEKDAYS.index(name.strip().lower()[:3])
    opens = parse_time(clock)
    playing = datetime.strptime(date_ddmmyyyy, "%d-%m-%Y")
    d = playing - timedelta(days=(playing.weekday() - weekday) % 7 or 7)
    return datetime(d.year, d.month, d.day, opens.hour, opens.minute, tzinfo=IST)


def clock_bounds(samples: list) -> tuple:
    """The range the site-clock offset must lie in, from (sent, answered, site_second) samples.

    The site stamped each answer at some moment between `sent` and `answered` (this computer's
    clock), and its clock then read `site_second` and a fraction. So every sample says:
    site_second - answered <= offset < site_second + 1 - sent. Samples that fall just before
    and just after the site's clock ticks over to a new second pin the offset down.
    """
    low = max(second - answered for sent, answered, second in samples)
    high = min(second + 1 - sent for sent, answered, second in samples)
    return low, high


CLOCK_SPREAD = 8    # samples taken at different points within a second
CLOCK_AIMED = 6     # further samples aimed at the moment the site's second ticks over


def read_site_clock(client: TngfClient, sleep=time.sleep) -> tuple:
    """(offset, margin): seconds to add to this computer's clock to match the site's, and how
    far off that may be. Good to about half the time one request takes (about 0.15 s)."""
    samples = []

    def sample() -> None:
        sent = time.time()
        resp = client.http.head(BOOKING, timeout=TIMEOUT)
        samples.append((sent, time.time(), parsedate_to_datetime(resp.headers["Date"]).timestamp()))

    for _ in range(CLOCK_SPREAD):
        sample()
        sleep(0.11)
    for _ in range(CLOCK_AIMED):
        low, high = clock_bounds(samples)
        if high - low < 0.05:
            break
        middle = (low + high) / 2
        trips = sorted(answered - sent for sent, answered, _ in samples)
        half_trip = trips[len(trips) // 2] / 2
        # Send so that the site stamps the answer just as its clock, by our best guess, ticks over.
        tick = math.ceil(time.time() + middle + half_trip + 0.05) - middle
        sleep(max(0.0, tick - half_trip - time.time()))
        sample()
    low, high = clock_bounds(samples)
    if high <= low:   # the samples disagree (a clock was reset meanwhile): go by the last one alone
        low, high = clock_bounds(samples[-1:])
    return (low + high) / 2, (high - low) / 2


def server_clock_offset(client: TngfClient, precise: bool = False) -> float:
    """Seconds to add to this computer's clock to match the site's clock.

    The site gives its time in whole seconds. One reading is good to about a second, which is
    enough to decide how long to wait. `precise` takes about fourteen readings, for the moment
    the window opens: on 2026-12-22 a single reading was 0.4 s slow and cost the first choice.
    """
    if precise:
        offset, margin = read_site_clock(client)
        print(f"Site clock read to within {margin:.2f} s.")
        return offset
    before = time.time()
    resp = client.http.head(BOOKING, timeout=TIMEOUT)
    after = time.time()
    server = parsedate_to_datetime(resp.headers["Date"]).timestamp()
    return server + 0.5 - (before + after) / 2


def sleep_until(moment_ts: float, offset: float, opens_ts: float = 0.0) -> None:
    """Sleep until a moment on the site's clock. With `opens_ts`, say every ten minutes how long is left."""
    said = None
    while True:
        now = time.time() + offset
        remaining = moment_ts - now
        if remaining <= 0:
            return
        if opens_ts:
            tens = int((opens_ts - now) // 600)
            if said is not None and tens < said:
                stamp = datetime.fromtimestamp(now, IST).strftime("%H:%M")
                print(f"[{stamp}] Still waiting: about {(tens + 1) * 10} minutes until the window opens.")
            said = tens
        time.sleep(min(remaining, 30) if remaining > 1 else remaining)


class HoldRequests:
    """Sends hold requests from several threads, each on its own open connection."""

    def __init__(self, client: TngfClient, size: int) -> None:
        self.client = client
        self.headers = client.api_headers()
        self.idle = queue.Queue()
        for _ in range(size):
            self.idle.put(self._connection())

    def _connection(self) -> requests.Session:
        http = requests.Session()
        http.headers.update(self.client.http.headers)
        http.cookies.update(self.client.http.cookies)
        return http

    def warm_up(self) -> int:
        """Connect now, so the first real request does not pay for the handshake."""
        connections = []
        while not self.idle.empty():
            connections.append(self.idle.get())
        ready = []

        def connect(http: requests.Session) -> None:
            try:
                http.head(BOOKING, timeout=TIMEOUT)
                ready.append(http)
            except requests.RequestException:
                pass

        threads = [threading.Thread(target=connect, args=(http,), daemon=True) for http in connections]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(TIMEOUT)
        for http in connections:
            self.idle.put(http)
        return len(ready)

    def hold(self, date_ddmmyyyy: str, slot: dict) -> Reply:
        try:
            http = self.idle.get_nowait()
        except queue.Empty:
            http = self._connection()
        try:
            resp = http.post(
                urljoin(BOOKING, "api/teetime/slots/"),
                json={"date": date_ddmmyyyy, "hole_no": slot["hole_no"], "time": slot["time"], "status": "Blocked"},
                headers=self.headers, timeout=HOLD_TIMEOUT,
            )
        except requests.RequestException as err:
            return Reply(ERROR, detail=type(err).__name__)
        self.idle.put(http)
        try:
            body = resp.json()
        except ValueError:
            body = {}
        message = str(body.get("message", "")) if isinstance(body, dict) else ""
        if resp.status_code in (200, 201) and isinstance(body, dict) and body.get("url"):
            return Reply(HELD, url=body["url"])
        if resp.status_code in (401, 403):
            return Reply(SESSION, detail=f"HTTP {resp.status_code}")
        if message in ("Blocked", "Booked"):
            return Reply(TAKEN, detail=message)
        if "not open" in message.lower():
            return Reply(NOT_OPEN)
        return Reply(OTHER, detail=f"HTTP {resp.status_code} {resp.text[:160]!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", default=next_sunday(), help="DD-MM-YYYY (default: next Sunday)")
    parser.add_argument("--session", default="Morning", choices=["Morning", "Afternoon"])
    parser.add_argument("--target", default="", help='preferred tee time, e.g. "06:30 AM"; nearest slots are tried first')
    parser.add_argument("--order", default="", help='exact times to try, in order, e.g. "06:18 AM,06:25 AM"; '
                                                    "only these times are tried")
    parser.add_argument("--for", dest="asked_by", default="",
                        help="who asked for the booking, e.g. dhana: the times in TNGF_ORDER_<NAME> in .env "
                             "are tried first, then the rest of --order")
    parser.add_argument("--earliest", default="", help='do not book before this, e.g. "06:04 AM"')
    parser.add_argument("--latest", default="", help='do not book after this, e.g. "07:15 AM"')
    parser.add_argument("--holes", default="1,10", help="starting holes in order of preference")
    parser.add_argument("--holes-first", action="store_true",
                        help="with --order: try every time on the first hole before any time on the next hole")
    parser.add_argument("--wait", action="store_true", help="if the window is not open yet, wait for it")
    parser.add_argument("--assume-opens", default="",
                        help='when the site does not show the day yet, wait as if the window opens then, '
                             'e.g. "Thu 08:45 AM" (the last Thursday before the playing date); the site\'s '
                             "own opening time is used as soon as it shows one")
    parser.add_argument("--live", action="store_true", help="really hold and book (default is a rehearsal)")
    parser.add_argument("--include-taken", action="store_true",
                        help="also try slots the site lists as taken, in case one has been released")
    parser.add_argument("--stagger", type=float, default=0.25,
                        help="seconds between starting on one choice and the next (default 0.25)")
    parser.add_argument("--grace", type=float, default=1.0,
                        help="after a hold, seconds to wait for a better choice still in flight (default 1)")
    args = parser.parse_args()
    holes = [int(h) for h in args.holes.split(",")]
    order = [minutes(t) for t in args.order.split(",") if t.strip()]
    if bool(order) == bool(args.target):
        parser.error("give either --target or --order")
    for label in filter(None, [args.target, args.earliest, args.latest]):
        parse_time(label)
    if args.assume_opens:
        try:
            assumed_opening(args.date, args.assume_opens)
        except ValueError:
            parser.error('--assume-opens must look like "Thu 08:45 AM"')

    load_dotenv()
    member_id = os.environ.get("TNGF_MEMBER_ID", "").strip()
    password = os.environ.get("TNGF_PASSWORD", "")
    partners = [p.strip().upper() for p in os.environ.get("TNGF_PLAYERS", "").split(",") if p.strip()]
    if not member_id or not password:
        print("Fill in TNGF_MEMBER_ID and TNGF_PASSWORD in .env first.", file=sys.stderr)
        return 2
    if args.asked_by:
        if not order:
            parser.error("--for needs --order")
        try:
            order = order_for(args.asked_by, order, os.environ)
        except ValueError as err:
            print(f"Cannot use --for {args.asked_by}: {err}.", file=sys.stderr)
            return 2
        print(f"Asked for by {args.asked_by}: that order of times first, then the usual ones.")
        theirs = players_for(args.asked_by, os.environ)
        if theirs:
            partners = theirs
            print(f"Players kept for {args.asked_by}: {', '.join(partners)}.")

    # One row in the bookings log for every live attempt, whatever its result.
    attempt = None
    if args.live:
        runlog.note_live_run()   # the weekly look stays away for the rest of today
        attempt = {"Playing date": args.date, "Session": args.session, "Made by": "Bot",
                   "Players": ", ".join([member_id.upper()] + partners)}

    def note(**fields) -> None:
        if attempt is not None:
            attempt.update(fields)

    client = TngfClient()
    try:
        client.login(member_id, password)
        def choose(day: dict) -> list:
            return choose_slots(day, args.session, args.target, args.earliest, args.latest, holes, order,
                                args.holes_first, args.include_taken)

        def show_order(lead: str) -> None:
            print(lead + ", ".join(f"{c['time']} hole {c['hole_no']}" for c in candidates[:12])
                  + (" ..." if len(candidates) > 12 else ""))
            note(**{"Order tried": ", ".join(f"{c['time']} h{c['hole_no']}" for c in candidates[:12])})

        def players_fit() -> bool:
            need, most = candidates[0]["min_members"], candidates[0]["max_players"]
            if need <= len(player_ids) <= most:
                return True
            print(f"These slots need {need} to {most} members; "
                  f"you have {len(player_ids)}. Check TNGF_PLAYERS in .env.", file=sys.stderr)
            note(Result="Not booked", **{"Reason if failed": f"wrong number of players ({len(player_ids)})"})
            return False

        # The day may not be set up on the site yet. That is not a reason to give up
        # if we know when the window opens: the slots are read again before it does.
        try:
            day = client.slots_for_date(args.date).get("data") or {}
            nothing = "no free member slots matched the preferences"
        except TngfError as err:
            day, nothing = {}, f"the site showed no slots for the day ({err})"
        candidates = choose(day)

        by_username = {str(m.get("username", "")).upper(): m for m in client.members()}
        missing = [p for p in partners if p not in by_username]
        if missing:
            print(f"Not in the member list: {', '.join(missing)}", file=sys.stderr)
            note(Result="Not booked", **{"Reason if failed": f"not in the member list: {', '.join(missing)}"})
            return 1
        player_ids = [client.user["id"]] + [by_username[p]["id"] for p in partners]
        note(Players=", ".join(
            f"{m.get('first_name', '')} {m.get('last_name', '')}".strip() + f" ({code})"
            for code, m in [(member_id.upper(), client.user)] + [(p, by_username[p]) for p in partners]))
        if candidates and not players_fit():
            return 1

        assumed = False
        if candidates:
            opens_at = opening_moment(day, candidates)
        else:
            opens_at = listed_opening(day, args.session, holes)
            if opens_at is None and args.assume_opens:
                opens_at, assumed = assumed_opening(args.date, args.assume_opens), True
        offset = server_clock_offset(client)
        now = datetime.fromtimestamp(time.time() + offset, IST)

        def far_off() -> bool:
            """True while there is time to log in again and read the slots before the window opens."""
            return opens_at.timestamp() - (time.time() + offset) > LOGIN_LEAD + 30

        if not candidates and (opens_at is None or not far_off()):
            print(f"Nothing to ask for: {nothing}.", file=sys.stderr)
            note(Result="Not booked", **{"Reason if failed": nothing,
                                         "Slots free just after": runlog.free_summary(day)})
            return 1

        print(f"Date {args.date}, {args.session.lower()} session, {len(player_ids)} players "
              f"({member_id.upper()}, {', '.join(partners)}).")
        print(f"Window opens {opens_at:%a %d %b %Y %I:%M %p} IST"
              + (" (assumed; the site does not say yet)" if assumed else "")
              + f"; site time is now {now:%a %d %b %I:%M:%S %p}.")
        if candidates:
            show_order("Order of attempts: ")
        else:
            print(f"Nothing to ask for yet: {nothing}. "
                  "A live run waits and reads the slots again two minutes before the window opens.")

        if not args.live:
            print("\nRehearsal only: nothing was held or booked. Add --live to book.")
            return 0

        if now < opens_at:
            if not args.wait:
                print("\nThe window is not open yet. Add --wait to wait for it.", file=sys.stderr)
                return 1
            moves = 0
            while far_off():
                open_ts = opens_at.timestamp()
                print(f"Waiting; will log in again {LOGIN_LEAD} seconds before the window opens.")
                sleep_until(open_ts - LOGIN_LEAD, offset, open_ts)
                print("Two minutes to go: logging in again.")
                client = TngfClient()
                client.login(member_id, password)
                offset = server_clock_offset(client)
                # The first look at the slots may be hours old. Ask only for what the
                # site lists now, and go by the opening time it gives now.
                day = client.slots_for_date(args.date).get("data") or {}
                fresh = choose(day)
                if not fresh:
                    print("The site lists none of the preferred slots as free. Nothing was requested.",
                          file=sys.stderr)
                    note(Result="Not booked",
                         **{"Reason if failed": "none of the preferred slots was listed two minutes before opening",
                            "Slots free just after": runlog.free_summary(day)})
                    return 1
                if fresh != candidates:
                    gone = [f"{c['time']} hole {c['hole_no']}" for c in candidates if c not in fresh]
                    print("The slot list has changed since the first look"
                          + (f" (no longer listed: {', '.join(gone)})" if gone else "") + ".")
                    candidates = fresh
                    show_order("Order of attempts now: ")
                    if not players_fit():
                        return 1
                listed = opening_moment(day, candidates)
                if listed != opens_at:
                    moves += 1
                    print(f"The site gives the opening time as {listed:%a %d %b %Y %I:%M %p} IST, "
                          f"not {opens_at:%a %d %b %I:%M %p}. Going by the site.")
                    opens_at, assumed = listed, False
                    if moves > 3 and far_off():
                        print("The opening time keeps changing. Nothing was requested; start the run again.",
                              file=sys.stderr)
                        note(Result="Not booked", **{"Reason if failed": "the opening time kept changing"})
                        return 1
            if not candidates:   # the wait ended without a new look at the slots
                print(f"Nothing to ask for: {nothing}.", file=sys.stderr)
                note(Result="Not booked", **{"Reason if failed": nothing})
                return 1
            if opens_at.timestamp() - (time.time() + offset) > WARM_LEAD + 15:
                offset = server_clock_offset(client, precise=True)
            print("Logged in and ready. Waiting for the window to open...")
            sleep_until(opens_at.timestamp() - WARM_LEAD, offset)

        print_lock = threading.Lock()

        def log(line: str) -> None:
            stamp = datetime.fromtimestamp(time.time() + offset, IST).strftime("%H:%M:%S.%f")[:-3]
            with print_lock:
                print(f"[{stamp}] {line}")

        slots = list(candidates)
        logins_left = 1
        held_at = {}

        def hold(slot: dict) -> Reply:
            reply = requests_out.hold(args.date, slot)
            if reply.kind == HELD:
                held_at.setdefault((slot["time"], slot["hole_no"]), time.time())
            return reply

        while True:
            requests_out = HoldRequests(client, min(len(slots) * 2, 12))
            log(f"{requests_out.warm_up()} connections open.")
            # Times below are on this computer's clock; the site's clock is `offset` ahead.
            open_local = max(opens_at.timestamp() - offset, time.time())
            race = Race(slots, hold, log,
                        open_at=open_local, deadline=open_local + TRY_FOR,
                        stagger=args.stagger, grace=args.grace, max_inflight=MAX_INFLIGHT)
            outcome = race.run()
            if outcome.reason != "session":
                break
            # A login anywhere else (browser or another run) ends this session.
            race.drain(HOLD_TIMEOUT[1] + HOLD_TIMEOUT[0])
            if logins_left == 0:
                print("Session ended again. Something else is logging in with this membership. Stopping.",
                      file=sys.stderr)
                note(Result="Not booked",
                     **{"Reason if failed": "the session ended twice: something else logged in with this membership"})
                return 1
            logins_left -= 1
            log("Session ended; logging in again.")
            client = TngfClient()
            client.login(member_id, password)
            slots = [state.slot for state in outcome.states if not state.lost]
            if not slots:
                break

        note(**{"Answer for each choice": ", ".join(
            f"{state.slot['time']} " + ("held" if state.urls else "taken" if state.taken_seen else "no answer needed")
            for state in outcome.states)})
        booked = None
        refused = False
        if outcome.best:
            slot, url = outcome.best.slot, outcome.best.urls[0]
            won = held_at.get((slot["time"], slot["hole_no"]))
            note(Slot=slot["time"], Hole=slot["hole_no"],
                 **{"Choice obtained": f"{candidates.index(slot) + 1} of {len(candidates)}",
                    "Seconds after opening": f"{won - open_local:.2f}" if won else ""})
            log(f"Holding {slot['time']} hole {slot['hole_no']}. Confirming...")
            done = client.confirm_slot(url, player_ids)
            if done.status_code in (200, 202):
                # The site answers 200 with the slot. Check our booking list before
                # claiming it, and never release a slot the site accepted.
                booked = url
                slot_id = url.rstrip("/").split("/")[-1]
                try:
                    listed = any(str(b.get("url", "")).rstrip("/").split("/")[-1] == slot_id
                                 for b in client.my_bookings(args.date))
                except TngfError:
                    listed = False
                if listed:
                    print(f"BOOKED: {args.date} {slot['time']}, hole {slot['hole_no']}.")
                    note(Result="Booked")
                else:
                    note(Result="Unconfirmed", **{"Reason if failed": "the site accepted the booking but it "
                                                  "was not in the booking list; slot not released"})
                    print(f"The site accepted the booking for {slot['time']} hole {slot['hole_no']} "
                          f"(HTTP {done.status_code}) but it is not in the booking list yet. "
                          "Check the site; the slot was NOT released.", file=sys.stderr)
            else:
                refused = True
                print(f"Confirm was refused (HTTP {done.status_code}): {done.text[:300]}", file=sys.stderr)
                note(Result="Not booked", Slot="", Hole="",
                     **{"Reason if failed": f"held {slot['time']} but the confirm was refused "
                                            f"(HTTP {done.status_code})"})

        # Give back everything else we are holding, including holds that answer late.
        for url in race.drain(HOLD_TIMEOUT[1] + HOLD_TIMEOUT[0]):
            if url != booked:
                released = client.release_slot(url)
                log(f"Released a held slot we are not using (HTTP {released.status_code}).")
        if any(state.inflight for state in outcome.states):
            print("Some requests never answered. If one of them held a slot, the site frees it "
                  "by itself when the hold times out.", file=sys.stderr)

        if attempt is not None:
            try:   # what is left on the day, for the log
                note(**{"Slots free just after": runlog.free_summary(
                    client.slots_for_date(args.date).get("data") or {})})
            except (TngfError, requests.RequestException, ValueError, KeyError):
                pass
        if booked:
            return 0
        if refused:
            print("Stopping so nothing is retried blindly.", file=sys.stderr)
            return 1
        reasons = {"all_taken": "all preferred slots were taken.", "timeout": "ran out of time.",
                   "session": "the session ended and no slot was left to try."}
        print("Did not get a slot: " + reasons.get(outcome.reason, outcome.reason), file=sys.stderr)
        note(Result="Not booked", **{"Reason if failed": reasons.get(outcome.reason, outcome.reason)})
        return 1
    except TngfError as err:
        print(f"Stopped: {err}", file=sys.stderr)
        note(Result="Not booked", **{"Reason if failed": f"stopped: {err}"})
        return 1
    finally:
        if attempt is not None:
            crashed = sys.exc_info()[0]
            if not attempt.get("Result") and crashed and crashed is not SystemExit:
                note(Result="Not booked", **{"Reason if failed": f"the run stopped early ({crashed.__name__})"})
            if attempt.get("Result"):
                runlog.record("tee", attempt)
        closed = client.logout()
        if closed:
            print("Logged out: " + ", ".join(closed))


if __name__ == "__main__":
    sys.exit(main())
