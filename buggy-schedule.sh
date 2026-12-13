#!/bin/bash
# Scheduled buggy bookings and the weekly tee-slot looks, run by macOS (launchd) so they survive a closed terminal or a restart.
#
#   ./buggy-schedule.sh friday                     book a Friday-afternoon buggy every week
#   ./buggy-schedule.sh watch 20-11-2026 [Session] look about hourly for a free buggy and book it
#   ./buggy-schedule.sh look                       look at the tee slots after the Sunday window (read-only)
#   ./buggy-schedule.sh skip 18-12-2026            no weekly buggy for that Friday (skip list; `skip` alone shows it)
#   ./buggy-schedule.sh unskip 18-12-2026          take a Friday off the skip list
#   ./buggy-schedule.sh status                     what is scheduled, and the last log lines
#   ./buggy-schedule.sh remove friday|watch|look   stop one of them
#   ./buggy-schedule.sh sync                       copy code changes to the scheduled copy
#   ./buggy-schedule.sh test-message               send a test iMessage from a scheduled job
#   ./buggy-schedule.sh relay                      from a terminal: send results the jobs could not
#
# macOS does not let scheduled jobs read the Documents folder, so the jobs run from a
# copy of the bot in ~/.tngf-teebot (code, .env, its own Python environment and logs).
# Run `sync` (or any install command) after changing the code or .env.
#
# Friday buggies open 7 days ahead at 06:00 AM, so the weekly job starts on Fridays at
# 05:57 and books the Friday one week later. Preferences are in the two "run-" lines below.
#
# Each job ends by sending its result as an iMessage to NOTIFY_IMESSAGE_TO in .env.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
RUN="$HOME/.tngf-teebot"
AGENTS="$HOME/Library/LaunchAgents"
DOMAIN="gui/$(id -u)"
FRIDAY=in.tngf.amy-buggy-friday
WATCH=in.tngf.amy-buggy-watch
LOOK=in.tngf.amy-tee-look

sync_copy() {
    [ "$SRC" = "$RUN" ] && return 0
    mkdir -p "$RUN/debug"
    rsync -a --delete --exclude __pycache__ "$SRC/teebot/" "$RUN/teebot/"
    cp "$SRC/.env" "$RUN/.env" && chmod 600 "$RUN/.env"
    cp "$SRC/requirements.txt" "$RUN/"
    # Replace, never overwrite: a job that is mid-run keeps reading its own old copy.
    cp "$SRC/buggy-schedule.sh" "$RUN/.buggy-schedule.new" && mv "$RUN/.buggy-schedule.new" "$RUN/buggy-schedule.sh"
    if [ ! -x "$RUN/.venv/bin/python" ]; then
        /usr/bin/python3 -m venv "$RUN/.venv"
        "$RUN/.venv/bin/pip" install --quiet -r "$RUN/requirements.txt"
    fi
}

# notify TEXT: iMessage the result to the address in .env. Never fails the job.
notify() {
    local to
    to=$(sed -n 's/^NOTIFY_IMESSAGE_TO=//p' "$RUN/.env" | tail -n 1)
    [ -n "$to" ] || { echo "No NOTIFY_IMESSAGE_TO in .env: no message sent."; return 0; }
    if osascript -e 'on run argv' \
        -e 'tell application "Messages" to send (item 1 of argv) to participant (item 2 of argv) of (1st account whose service type = iMessage)' \
        -e 'end run' "${SUBJECT:-TNGF buggy}: $1" "$to" 2>&1; then
        echo "Message sent."; sent=yes
    else
        echo "Message NOT sent (see the error above)."; sent=no
    fi
    # Note it against the run's row in the bookings log (not for test messages).
    [ "${2:-}" = "log" ] && (cd "$RUN" && .venv/bin/python -W ignore -m teebot.runlog message "$sent") || true
}

# result LOGFILE: the last status line of a job's log, without its timestamp.
result() { grep -E '\] ' "$RUN/debug/$1" | tail -n 1 | sed 's/^\[[^]]*\] //'; }

# plist LABEL LOGFILE EXTRA_XML ARG...   (the job runs: buggy-schedule.sh ARG...)
plist() {
    local label=$1 logfile=$2 extra=$3; shift 3
    local args=""
    for a in "$@"; do args="$args<string>$a</string>"; done
    cat > "$AGENTS/$label.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$label</string>
<key>ProgramArguments</key><array><string>/bin/bash</string><string>$RUN/buggy-schedule.sh</string>$args</array>
<key>WorkingDirectory</key><string>$RUN</string>
<key>StandardOutPath</key><string>$RUN/debug/$logfile</string>
<key>StandardErrorPath</key><string>$RUN/debug/$logfile</string>
$extra
</dict></plist>
EOF
    launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$AGENTS/$label.plist"
}

case "${1:-}" in
sync)
    sync_copy; echo "Scheduled copy updated in $RUN" ;;
friday)
    sync_copy
    plist "$FRIDAY" buggy-friday.log \
        "<key>StartCalendarInterval</key><dict><key>Weekday</key><integer>5</integer><key>Hour</key><integer>5</integer><key>Minute</key><integer>57</integer></dict>" \
        run-friday
    echo "Scheduled: every Friday 05:57 AM, book a buggy for the Friday after (Afternoon, hole 1)." ;;
watch)
    [ -n "${2:-}" ] || { echo "Give the date: ./buggy-schedule.sh watch DD-MM-YYYY [Session]"; exit 2; }
    sync_copy
    : > "$RUN/debug/buggy-watch.log"
    plist "$WATCH" buggy-watch.log "<key>RunAtLoad</key><true/>" run-watch "$2" "${3:-Afternoon}"
    echo "Watching started for $2 ${3:-Afternoon}. Log: $RUN/debug/buggy-watch.log" ;;
look)
    # Five minutes after the Sunday window (Tuesday play): one look a week, cut down from four on
    # 2026-11-30. The look skips itself on a day a real booking run was started. The day is also in
    # teebot/look.py.
    sync_copy
    at() { echo "<dict><key>Weekday</key><integer>$1</integer><key>Hour</key><integer>$2</integer><key>Minute</key><integer>5</integer></dict>"; }
    plist "$LOOK" tee-look.log "<key>StartCalendarInterval</key><array>$(at 0 12)</array>" run-look
    echo "Scheduled: Sun 12:05 PM: log in and look at the tee slots; nothing is held or booked." ;;
remove)
    case "${2:-}" in friday) label=$FRIDAY ;; watch) label=$WATCH ;; look) label=$LOOK ;; *) echo "remove friday|watch|look"; exit 2 ;; esac
    launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
    rm -f "$AGENTS/$label.plist"
    echo "Removed $label." ;;
skip|unskip)
    # Playing Fridays the weekly job must leave alone, one DD-MM-YYYY per line. The job reads this
    # before it logs in, so a skipped week makes no login at all.
    mkdir -p "$RUN"; touch "$RUN/buggy-skip-dates"
    if [ -n "${2:-}" ]; then
        [[ "$2" =~ ^[0-9]{2}-[0-9]{2}-[0-9]{4}$ ]] || { echo "Give the playing date as DD-MM-YYYY."; exit 2; }
        grep -vxF "$2" "$RUN/buggy-skip-dates" > "$RUN/.buggy-skip.new" || true
        [ "$1" = skip ] && echo "$2" >> "$RUN/.buggy-skip.new"
        mv "$RUN/.buggy-skip.new" "$RUN/buggy-skip-dates"
    fi
    echo "Fridays the weekly buggy job will skip:"; sed 's/^/  /' "$RUN/buggy-skip-dates"
    [ -s "$RUN/buggy-skip-dates" ] || echo "  (none)" ;;
status)
    [ -s "$RUN/buggy-skip-dates" ] && echo "Weekly buggy job skips: $(tr '\n' ' ' < "$RUN/buggy-skip-dates")"
    for label in "$FRIDAY" "$WATCH" "$LOOK"; do
        if launchctl print "$DOMAIN/$label" >/dev/null 2>&1; then
            echo "$label: scheduled ($(launchctl print "$DOMAIN/$label" | grep -m1 'state =' | xargs))"
        else
            echo "$label: not scheduled"
        fi
    done
    for f in buggy-friday.log buggy-watch.log tee-look.log; do
        [ -s "$RUN/debug/$f" ] && { echo "--- $f (last lines)"; tail -n 8 "$RUN/debug/$f"; }
    done
    exit 0 ;;

# ---- what the scheduled jobs run (from the copy in ~/.tngf-teebot) ----
run-friday)
    cd "$RUN"
    target=$(date -v+7d +%d-%m-%Y)
    if grep -qxF "$target" "$RUN/buggy-skip-dates" 2>/dev/null; then
        echo "[$(date '+%a %d %b %H:%M:%S')] Skipped: no buggy wanted for $(date -v+7d '+%a %d %b %Y') (skip list). No login made."
        notify "$(result buggy-friday.log)"
        exit 0
    fi
    caffeinate -i -w $$ &
    TEEBOT_SOURCE="Weekly job" .venv/bin/python -u -W ignore -m teebot.buggy book --date friday --session Afternoon --hole 1 --live --wait || true
    notify "$(result buggy-friday.log)" log ;;
run-look)
    cd "$RUN"
    caffeinate -i -w $$ &
    # Nothing is kept from a look that went well (asked for on 2026-11-27). Only a look that went
    # wrong is written to debug/tee-look.log and sent as a message.
    out=$(.venv/bin/python -u -W ignore -m teebot.look 2>&1) || { echo "$out"; SUBJECT="TNGF tee look" notify "$(result tee-look.log)"; }
    rm -f debug/slots_*.json ;;
run-watch)
    cd "$RUN"
    caffeinate -i -w $$ &
    .venv/bin/python -u -W ignore -m teebot.buggy watch --date "$2" --session "$3" --hole 1 --live || true
    rm -f "$AGENTS/$WATCH.plist"   # one-off: do not start again at the next login
    notify "$(result buggy-watch.log)" log ;;
test-message)
    sync_copy
    : > "$RUN/debug/buggy-test.log"
    plist in.tngf.amy-buggy-test buggy-test.log "<key>RunAtLoad</key><true/>" run-test
    echo "Waiting for the result (up to 2.5 minutes if macOS is asking for permission on screen)..."
    for _ in $(seq 1 30); do [ -s "$RUN/debug/buggy-test.log" ] && break; sleep 5; done
    cat "$RUN/debug/buggy-test.log"
    launchctl bootout "$DOMAIN/in.tngf.amy-buggy-test" 2>/dev/null || true
    rm -f "$AGENTS/in.tngf.amy-buggy-test.plist" ;;
relay)
    # Until macOS lets scheduled jobs use Messages (a one-time Allow on the Mac's screen),
    # their sends time out. Run this from a terminal, which is allowed: it sends any result
    # a scheduled job failed to send. Stops when the terminal app quits or the Mac restarts.
    seen() { cat "$RUN"/debug/buggy-friday.log "$RUN"/debug/buggy-watch.log 2>/dev/null | grep -c 'Message NOT sent' || true; }
    count=$(seen)
    while sleep 60; do
        for f in buggy-friday.log buggy-watch.log; do
            [ -f "$RUN/debug/$f" ] || continue
            if [ "$(tail -n 1 "$RUN/debug/$f")" = "Message NOT sent (see the error above)." ] && [ "$(seen)" -gt "$count" ]; then
                notify "$(result "$f")" log
            fi
        done
        count=$(seen)
    done ;;
run-test)
    notify "test message sent by a scheduled job. Booking results will arrive like this." ;;
*)
    sed -n '2,12p' "$0"; exit 2 ;;
esac
