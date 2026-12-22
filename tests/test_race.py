"""Simulated races: no network, no site. Run with
    .venv/bin/python -m unittest discover -s tests
"""
import threading
import time
import unittest

from teebot.race import ERROR, HELD, NOT_OPEN, OTHER, SESSION, TAKEN, Race, Reply

SLOTS = [{"time": t, "hole_no": 1} for t in ("06:18 AM", "06:25 AM", "06:39 AM", "06:32 AM")]


class FakeSite:
    """Answers hold requests from a script: per slot, a list of (delay, kind) in call order."""

    def __init__(self, script: dict, default=(0.01, TAKEN)) -> None:
        self.script = {k: list(v) for k, v in script.items()}
        self.default = default
        self.calls = []
        self.lock = threading.Lock()

    def hold(self, slot: dict) -> Reply:
        with self.lock:
            self.calls.append(slot["time"])
            steps = self.script.get(slot["time"], [])
            delay, kind = steps.pop(0) if steps else self.default
        time.sleep(delay)
        return Reply(kind, url=f"slot/{slot['time']}/" if kind == HELD else "")


def run(site: FakeSite, **options):
    settings = dict(stagger=0.02, early=0.0, grace=0.3, hedge_after=0.15, probe_gap=0.02, other_gap=0.05)
    settings.update(options)
    now = time.time()
    race = Race(SLOTS, site.hold, lambda line: None, open_at=now, deadline=now + 2.0, **settings)
    outcome = race.run()
    return race, outcome


class ClockSite:
    """A site whose window opens at a moment of its own: "not open" before it, then the first
    request for a slot holds it and later ones find it taken. Every answer takes `delay`."""

    def __init__(self, opens: float, delay: float, free=("06:18 AM",)) -> None:
        self.opens, self.delay, self.free = opens, delay, set(free)
        self.won_at = {}
        self.calls = []
        self.lock = threading.Lock()

    def hold(self, slot: dict) -> Reply:
        arrived = time.time()
        with self.lock:
            self.calls.append(slot["time"])
            if arrived < self.opens:
                kind = NOT_OPEN
            elif slot["time"] in self.free and slot["time"] not in self.won_at:
                self.won_at[slot["time"]] = arrived
                kind = HELD
            else:
                kind = TAKEN
        time.sleep(self.delay)
        return Reply(kind, url=f"slot/{slot['time']}/" if kind == HELD else "")


class UncertainClockTest(unittest.TestCase):
    """The run's idea of the opening moment can be a few tenths of a second out (22 Dec 2026)."""

    def race(self, site, open_at, **options):
        settings = dict(stagger=0.25, early=0.5, grace=0.3, hedge_after=1.0, probe_gap=0.03, other_gap=0.05)
        settings.update(options)
        return Race(SLOTS, site.hold, lambda line: None, open_at=open_at, deadline=open_at + 3.0, **settings)

    def test_a_request_arrives_soon_after_the_real_opening_even_when_answers_are_slow(self):
        # The window opens 0.3 s before the run expects, and each answer takes 0.1 s. Asking one
        # request at a time could arrive up to 0.1 s late; overlapping requests arrive within a gap.
        now = time.time()
        site = ClockSite(opens=now + 0.2, delay=0.1)
        outcome = self.race(site, open_at=now + 0.5).run()
        self.assertEqual(outcome.best.slot["time"], "06:18 AM")
        self.assertLess(site.won_at["06:18 AM"] - site.opens, 0.07)

    def test_requests_in_flight_while_waiting_are_limited(self):
        now = time.time()
        site = ClockSite(opens=now + 0.4, delay=0.3)
        self.race(site, open_at=now + 0.4, early=0.4, probe_gap=0.01, max_probes=4).run()
        # 0.4 s of "not open" at 0.3 s an answer, four at a time: about eight requests, not forty.
        self.assertLess(site.calls.count("06:18 AM"), 14)

    def test_next_choice_goes_at_once_when_the_first_is_taken_before_the_expected_opening(self):
        # The window is already open and the first choice is gone; the run thinks 0.5 s remain.
        now = time.time()
        site = ClockSite(opens=now - 1.0, delay=0.02, free=("06:25 AM",))
        started = time.time()
        outcome = self.race(site, open_at=now + 0.5).run()
        self.assertEqual(outcome.best.slot["time"], "06:25 AM")
        self.assertLess(time.time() - started, 0.3)   # not 0.75 s, its turn by the run's clock


class RaceTest(unittest.TestCase):
    def test_first_choice_wins_when_free(self):
        race, outcome = run(FakeSite({"06:18 AM": [(0.01, HELD)]}))
        self.assertEqual(outcome.best.slot["time"], "06:18 AM")
        self.assertEqual(race.drain(1), ["slot/06:18 AM/"])

    def test_slow_first_choice_does_not_block_the_others(self):
        # Thursday's failure: the first choice answers slowly; the second is free.
        site = FakeSite({"06:18 AM": [(1.0, TAKEN)] * 3, "06:25 AM": [(0.02, HELD)]})
        started = time.time()
        race, outcome = run(site)
        self.assertEqual(outcome.best.slot["time"], "06:25 AM")
        self.assertLess(time.time() - started, 0.6)

    def test_waits_briefly_for_a_better_choice_in_flight(self):
        site = FakeSite({"06:18 AM": [(0.2, HELD)], "06:25 AM": [(0.02, HELD)]}, default=(0.5, TAKEN))
        race, outcome = run(site)
        self.assertEqual(outcome.best.slot["time"], "06:18 AM")
        self.assertEqual(sorted(race.drain(1)), ["slot/06:18 AM/", "slot/06:25 AM/"])

    def test_does_not_wait_past_the_grace_time(self):
        site = FakeSite({"06:18 AM": [(1.0, HELD)] * 3, "06:25 AM": [(0.02, HELD)]}, default=(0.5, TAKEN))
        race, outcome = run(site, max_inflight=1)
        self.assertEqual(outcome.best.slot["time"], "06:25 AM")
        # The late hold on the first choice still comes back, so it can be released.
        self.assertIn("slot/06:18 AM/", race.drain(2))

    def test_window_not_open_then_opens(self):
        site = FakeSite({"06:18 AM": [(0.01, NOT_OPEN)] * 5 + [(0.01, HELD)]}, default=(0.01, NOT_OPEN))
        race, outcome = run(site)
        self.assertEqual(outcome.best.slot["time"], "06:18 AM")
        # While closed, the other choices stay quiet after their first answer.
        self.assertLessEqual(site.calls.count("06:25 AM"), 2)

    def test_all_taken(self):
        race, outcome = run(FakeSite({}))
        self.assertIsNone(outcome.best)
        self.assertEqual(outcome.reason, "all_taken")
        self.assertEqual(race.drain(1), [])

    def test_taken_reply_before_our_own_slow_success(self):
        # Our first request took the slot but answers late; the second request for the
        # same slot sees it as taken. The slot must still count as ours.
        site = FakeSite({"06:18 AM": [(0.4, HELD), (0.01, TAKEN)]}, default=(0.6, TAKEN))
        race, outcome = run(site, hedge_after=0.05)
        self.assertEqual(outcome.best.slot["time"], "06:18 AM")

    def test_session_ended_stops_the_race(self):
        race, outcome = run(FakeSite({"06:18 AM": [(0.01, SESSION)]}, default=(0.3, TAKEN)))
        self.assertEqual(outcome.reason, "session")

    def test_errors_and_odd_replies_are_retried_until_time_runs_out(self):
        site = FakeSite({}, default=(0.01, OTHER))
        now = time.time()
        race = Race(SLOTS[:1], site.hold, lambda line: None, open_at=now, deadline=now + 0.3,
                    early=0.0, other_gap=0.05)
        self.assertEqual(race.run().reason, "timeout")
        self.assertGreater(len(site.calls), 2)
        self.assertLess(len(site.calls), 10)

    def test_a_crashing_request_is_reported_not_lost(self):
        def hold(slot):
            raise RuntimeError("boom")
        now = time.time()
        lines = []
        race = Race(SLOTS[:1], hold, lines.append, open_at=now, deadline=now + 0.15, early=0.0, other_gap=0.05)
        self.assertEqual(race.run().reason, "timeout")
        self.assertTrue(any(ERROR in line and "boom" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
