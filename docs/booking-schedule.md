# TNGF booking schedule

Given by the user on 2026-11-19. All times are IST. The booking window for a playing day opens on the booking day at the time shown.

| Playing | Booking opens | Reminder goes out (day before booking) |
|---|---|---|
| Tue | Sun 12:00 PM | Sat |
| Thu | Tue 12:00 PM | Mon |
| Sat, morning | Wed 08:45 AM | Tue |
| Sat, afternoon | Wed 09:00 AM | Tue |
| Sun, morning | Thu 08:45 AM | Wed |
| Sun, afternoon | Thu 09:00 AM | Wed |

Notes:

- The Sunday rows match what the site showed on 2026-11-19 (morning blocks open 08:45 AM, afternoon blocks 09:00 AM). The other rows are from the user's table and have not been checked against the site.
- A holiday on a weekday follows the weekend pattern: for Christmas Day, Fri 25 Dec 2026, the site gave the morning window as Tue 22 Dec 08:45 AM, three days before (seen on 2026-12-22). For such a day pass `--assume-opens "Tue 08:45 AM"` with the right weekday; the site's own time is used once it shows one.
- `book-sunday.sh` covers Sunday morning only. The other playing days need their own date, session and times passed to `teebot.book`.

## When the site and the run disagree (added 2026-12-14)

A waiting run (`teebot.book --live --wait`) reads the slots again when it logs in two minutes before the
window, and asks only for what the site lists then.

- Day not shown at the start of the run: the run waits anyway if it knows when the window opens. It takes
  the time from the site if the site gives one; otherwise from `--assume-opens "Thu 08:45 AM"` (set in
  `book-sunday.sh`, from the table above). Without either it stops.
- Still none of the preferred slots listed two minutes before: it stops and requests nothing.
- Opening time different from what the run expected: it goes by the site. If the new time is more than
  about two and a half minutes off, it waits and logs in once more before it (at most four such moves).
- Not tried against the real site yet; `tests/test_book.py` runs these cases against a stand-in.
- What the site returns for a day that is not set up is unknown; both "no data" and "no slots" are handled.

## Weekly look (read-only)

**Stopped on 2026-12-02** at the user's request ("don't do any check ins"): they said the logins were
blocking others who use the names in the preferred list. The job is removed; do not put it back, or log
in just to look, unless they ask. What follows describes the job as it was (`./buggy-schedule.sh look` installs it again).

Asked for on 2026-11-27. A scheduled job on the Mac (`./buggy-schedule.sh look`, label `in.tngf.amy-tee-look`)
logs in five minutes after the Sunday window, loads the slots, notes which member slots are free and
logs out. It is read-only: nothing is held or booked (`teebot/look.py`). A first version held one slot
and released it; the user asked the same day for no hold at all.

| Look runs | Playing day looked at |
|---|---|
| Sun 12:05 PM | Tue |

- One look a week since 2026-11-30, when the user cut it down from four (the Tue 12:05 PM, Wed 09:05 AM
  and Thu 09:05 AM looks were dropped).

- No look on a day a real tee booking run was started (asked for on 2026-11-27): a live `teebot.book`
  run notes the day in `~/.tngf-teebot/bookings-log/last-live-run`, and the look reads it. So on such a
  day the only login is the booking run's.
- It skips itself while a booking run (`teebot.book`) is going, because the site allows one login per membership.
- A look that goes well leaves nothing behind: no log line, no saved slot file, no row in the bookings log
  (asked for on 2026-11-27). Only a look that goes wrong is written to `~/.tngf-teebot/debug/tee-look.log`
  and sent as an iMessage.
- Stop it with `./buggy-schedule.sh remove look`.

## Bookings asked for by someone else

Asked for on 2026-12-16. Dhana (Dhananjaya Das K, PM347) sometimes asks for a booking for his team; he
need not be one of the players. For such a request run `./book-sunday.sh --for dhana` (or
`teebot.book ... --for dhana`). The times on his line `TNGF_ORDER_DHANA` in `.env` are tried first, in
that order, and the rest of the usual order follows. Without `--for` the usual order is used.

On 2026-12-18 the user asked for the same per person for the players. A line `TNGF_PLAYERS_<NAME>` in
`.env` gives the other players for a booking that person asks for (the user is always included); the
run says so in its first lines. Without that line the players come from `TNGF_PLAYERS`. For Dhana the
user gave, the same day: the user, Jagannath Bharadwaj A R (PM867) and Hemant Kumar Sinha (CS060).

| Asked for by | Tried first | Then | Why |
|---|---|---|---|
| Dhana | 06:18, 06:25, 06:39, 06:32 AM | 06:04, 06:11 AM | prefers to start at 06:18 AM or later |
| Jeyavelan (Jeyavelan Thangappan, IMFN119), `--for jeyavelan` | 06:04, 06:11, 06:18, 06:25, 06:32, 06:39 AM | nothing left | the earlier the better (2026-12-18) |

Players saved per person (the user is always included):

| Asked for by | Other players |
|---|---|
| Dhana | Jagannath Bharadwaj A R (PM867), Hemant Kumar Sinha (CS060) |
| Jeyavelan | Venkoji Rao (IMFN103), Suresh Bethavandu (IMFN109); Venkoji Rao in place of Sarvesh Sanjay Kumar (IMFN146) since 2026-12-21 |
