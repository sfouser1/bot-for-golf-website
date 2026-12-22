"""Choosing which slots to ask for: no network, no site."""
import sys
import time
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from teebot import book
from teebot.book import assumed_opening, choose_slots, listed_opening, minutes
from teebot.client import TngfError
from teebot.list_slots import IST
from teebot.race import HELD, Reply


def block(hole, slots, session="Morning", guest_only=False):
    return {"session_name": session, "hole_no": hole, "booking_opening_time": "08:45 AM", "slots": slots,
            "guest_only": guest_only, "min_members": 3, "max_players": 4}


def day(free):
    return {
        "booking_opening_day": "17-12-2026",
        "templates": {"template_details": [
            block(1, ["06:04 AM", "06:11 AM", "06:18 AM"]),
            block(10, ["06:04 AM", "06:11 AM"]),
            block(1, ["06:25 AM"], guest_only=True),
        ]},
        "available_slots": free,
    }


ORDER = [minutes(t) for t in ("06:18 AM", "06:04 AM", "06:25 AM")]


def labels(slots):
    return [(s["time"], s["hole_no"]) for s in slots]


class ChooseSlots(unittest.TestCase):
    def test_keeps_the_given_order_and_skips_guest_only(self):
        free = {"1": [{"slot": "06:04 AM"}, {"slot": "06:11 AM"}, {"slot": "06:18 AM"}, {"slot": "06:25 AM"}]}
        got = choose_slots(day(free), "Morning", "", "", "", [1], ORDER)
        self.assertEqual(labels(got), [("06:18 AM", 1), ("06:04 AM", 1)])

    def test_a_slot_the_site_stops_listing_is_not_asked_for(self):
        free = {"1": [{"slot": "06:04 AM"}]}
        got = choose_slots(day(free), "Morning", "", "", "", [1], ORDER)
        self.assertEqual(labels(got), [("06:04 AM", 1)])

    def test_nothing_listed_means_nothing_to_ask_for(self):
        self.assertEqual(choose_slots(day({}), "Morning", "", "", "", [1], ORDER), [])
        self.assertEqual(choose_slots({}, "Morning", "", "", "", [1], ORDER), [])

    def test_target_tries_the_nearest_time_first(self):
        free = {"1": [{"slot": "06:04 AM"}, {"slot": "06:18 AM"}], "10": [{"slot": "06:11 AM"}]}
        got = choose_slots(day(free), "Morning", "06:15 AM", "", "", [1, 10], [])
        self.assertEqual(labels(got), [("06:18 AM", 1), ("06:11 AM", 10), ("06:04 AM", 1)])


class OrderFor(unittest.TestCase):
    USUAL = [minutes(t) for t in ("06:04 AM", "06:18 AM", "06:25 AM", "06:39 AM", "06:32 AM", "06:11 AM")]

    def test_their_times_first_then_the_rest_of_the_usual_order(self):
        env = {"TNGF_ORDER_DHANA": "06:18 AM,06:25 AM,06:39 AM,06:32 AM"}
        got = book.order_for("dhana", self.USUAL, env)
        want = ("06:18 AM", "06:25 AM", "06:39 AM", "06:32 AM", "06:04 AM", "06:11 AM")
        self.assertEqual(got, [minutes(t) for t in want])

    def test_players_kept_for_the_person_asking(self):
        env = {"TNGF_PLAYERS_DHANA": "pm347, PM867"}
        self.assertEqual(book.players_for("dhana", env), ["PM347", "PM867"])
        self.assertEqual(book.players_for("ravi", env), [])

    def test_unknown_name_is_an_error(self):
        with self.assertRaises(ValueError):
            book.order_for("ravi", self.USUAL, {})



class SiteClock(unittest.TestCase):
    def test_bounds_close_in_on_the_offset_when_samples_straddle_a_tick(self):
        # The site's clock is 0.37 s ahead; each answer is stamped 0.1 s after it was sent.
        import math
        samples = [(t, t + 0.2, math.floor(t + 0.1 + 0.37)) for t in (100.0, 100.3, 100.5, 100.62, 100.9)]
        low, high = book.clock_bounds(samples)
        self.assertLessEqual(low, 0.37)
        self.assertGreater(high, 0.37)
        self.assertLess(high - low, 0.35)

    def test_reading_finds_an_offset_of_a_fraction_of_a_second(self):
        import math
        from email.utils import formatdate

        class Http:
            def head(self, url, timeout=None):
                resp = mock.Mock()
                resp.headers = {"Date": formatdate(math.floor(time.time() + 0.37), usegmt=True)}
                return resp

        client = mock.Mock()
        client.http = Http()
        offset, margin = book.read_site_clock(client)
        self.assertAlmostEqual(offset, 0.37, delta=0.06)
        self.assertLess(margin, 0.06)


class OpeningTime(unittest.TestCase):
    def test_site_opening_time_is_read_even_when_nothing_is_free(self):
        self.assertEqual(listed_opening(day({}), "Morning", [1]), datetime(2026, 12, 17, 8, 45, tzinfo=IST))

    def test_no_opening_time_when_the_day_is_not_set_up(self):
        self.assertIsNone(listed_opening({}, "Morning", [1]))
        self.assertIsNone(listed_opening(day({}), "Afternoon", [1]))

    def test_assumed_opening_is_the_last_such_weekday_before_playing(self):
        self.assertEqual(assumed_opening("20-12-2026", "Thu 08:45 AM"), datetime(2026, 12, 17, 8, 45, tzinfo=IST))
        self.assertEqual(assumed_opening("20-12-2026", "sun 12:00 pm"), datetime(2026, 12, 13, 12, 0, tzinfo=IST))
        with self.assertRaises(ValueError):
            assumed_opening("20-12-2026", "08:45 AM")


FREE = {"1": [{"slot": "06:04 AM"}, {"slot": "06:18 AM"}]}


class FakeSite:
    """Stands in for the club site: one entry of `looks` is served per look at the slots."""

    def __init__(self, looks):
        self.looks = list(looks)
        self.logins = 0
        self.holds = []
        self.confirmed = []

    def client(self):
        site = self

        class Client:
            user = {"id": 1, "first_name": "A", "last_name": "B"}
            http = SimpleNamespace(headers={}, cookies={})

            def login(self, member_id, password):
                site.logins += 1

            def slots_for_date(self, date):
                look = site.looks.pop(0) if len(site.looks) > 1 else site.looks[0]   # the last look stays
                if isinstance(look, Exception):
                    raise look
                return {"data": look}

            def members(self):
                return [{"username": "P2", "id": 2}, {"username": "P3", "id": 3}]

            def api_headers(self):
                return {}

            def confirm_slot(self, url, player_ids):
                site.confirmed.append(url)
                return SimpleNamespace(status_code=200, text="")

            def my_bookings(self, date):
                return [{"url": url} for url in site.confirmed]

            def release_slot(self, url):
                return SimpleNamespace(status_code=200)

            def logout(self):
                return []

        return Client()

    def hold_requests(self):
        site = self

        class Holds:
            def __init__(self, client, size):
                pass

            def warm_up(self):
                return 1

            def hold(self, date, slot):
                site.holds.append(slot["time"])
                return Reply(HELD, url=f"https://site/api/teetime/slots/{len(site.holds)}/")

        return Holds


def opening(delta_seconds):
    """A day whose window opens this many seconds from now."""
    return datetime.fromtimestamp(time.time() + delta_seconds, IST)


def day_opening(moment, free=FREE):
    d = day(free)
    d["booking_opening_day"] = moment.strftime("%d-%m-%Y")
    for b in d["templates"]["template_details"]:
        b["booking_opening_time"] = moment.strftime("%I:%M %p")
    return d


class WaitingRun(unittest.TestCase):
    """main() from start to finish against a fake site. Sleeping is skipped by moving the clock."""

    def run_main(self, site, *extra):
        skipped = [0.0]
        real_time = time.time

        def sleep_until(moment_ts, offset, opens_ts=0.0):
            skipped[0] += max(0.0, moment_ts - (real_time() + skipped[0] + offset))

        argv = ["book", "--date", "20-12-2026", "--order", "06:18 AM,06:04 AM", "--holes", "1",
                "--live", "--wait", *extra]
        log = mock.Mock()
        log.free_summary.return_value = ""
        env = {"TNGF_MEMBER_ID": "p1", "TNGF_PASSWORD": "x", "TNGF_PLAYERS": "p2,p3"}
        with mock.patch.object(sys, "argv", argv), mock.patch.dict("os.environ", env), \
                mock.patch.object(book, "load_dotenv"), mock.patch.object(book, "runlog", log), \
                mock.patch.object(book, "TngfClient", site.client), \
                mock.patch.object(book, "HoldRequests", site.hold_requests()), \
                mock.patch.object(book, "server_clock_offset", return_value=0.0), \
                mock.patch.object(book, "sleep_until", sleep_until), mock.patch.object(book, "WARM_LEAD", 0), \
                mock.patch.object(book.time, "time", lambda: real_time() + skipped[0]), \
                mock.patch("builtins.print"):
            code = book.main()
        rows = [call.args[1] for call in log.record.call_args_list]
        return code, (rows[0] if rows else {})

    def test_day_not_set_up_at_first_then_listed_before_opening(self):
        with mock.patch.object(book, "assumed_opening", return_value=opening(3600)):
            site = FakeSite([TngfError("No slot data"), day_opening(opening(3600))])
            code, row = self.run_main(site, "--assume-opens", "Thu 08:45 AM")
        self.assertEqual((code, row.get("Result")), (0, "Booked"))
        self.assertEqual(site.logins, 2)
        self.assertEqual(site.holds[0], "06:18 AM")

    def test_day_not_set_up_and_no_idea_when_it_opens(self):
        site = FakeSite([TngfError("No slot data")])
        code, row = self.run_main(site)
        self.assertEqual((code, row.get("Result")), (1, "Not booked"))
        self.assertEqual(site.holds, [])

    def test_still_nothing_listed_two_minutes_before(self):
        site = FakeSite([day_opening(opening(3600), {})])
        code, row = self.run_main(site)
        self.assertEqual((code, row.get("Result")), (1, "Not booked"))
        self.assertEqual((site.logins, site.holds), (2, []))

    def test_a_slot_blocked_while_waiting_is_not_asked_for(self):
        opens = opening(3600)
        site = FakeSite([day_opening(opens), day_opening(opens, {"1": [{"slot": "06:04 AM"}]})])
        code, row = self.run_main(site)
        self.assertEqual((code, row.get("Result")), (0, "Booked"))
        self.assertEqual(set(site.holds), {"06:04 AM"})

    def test_opening_time_moved_later_waits_and_logs_in_again(self):
        site = FakeSite([day_opening(opening(3600)), day_opening(opening(3600 + 1800))])
        code, row = self.run_main(site)
        self.assertEqual((code, row.get("Result")), (0, "Booked"))
        self.assertEqual(site.logins, 3)

    def test_opening_time_moved_earlier_goes_straight_on(self):
        site = FakeSite([day_opening(opening(3600)), day_opening(opening(600))])
        code, row = self.run_main(site)
        self.assertEqual((code, row.get("Result")), (0, "Booked"))
        self.assertEqual(site.logins, 2)


if __name__ == "__main__":
    unittest.main()
