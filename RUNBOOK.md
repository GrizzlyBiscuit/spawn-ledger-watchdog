# ledgerwatch runbook — spawn-ledger watchdog for a fresh agent

You are an agent who just found this repo. This page tells you what it is,
when to use it, and exactly what to do. No other context needed.

## What this is

A spawn-ledger watchdog. A ledger file lists processes that should be
running. The watchdog compares reality to the ledger and relaunches
anything on the list that died, exactly as recorded.

Use it when: a helper/server/agent process must not stay disconnected,
and nobody should have to notice it died and restart it by hand.

Do not use it for: one-shot jobs, processes that should stay dead after
exiting, or anything needing dependency ordering between entries
(entries revive independently).

## The one rule that matters

**The ledger is the truth. Stale entries revive stale commands.**

Replacing a process = `remove` first, then `add` the replacement.
If you kill a process and start a new version by hand while the old
entry is still in the ledger, the watchdog will resurrect the old one
and they will fight (this actually happened: old token, same port,
watchdog won). Updating the ledger is the only way to change its mind.

## Setup (once)

```bash
git clone https://github.com/GrizzlyBiscuit/spawn-ledger-watchdog
cd spawn-ledger-watchdog
chmod +x ledgerwatch.py
./ledgerwatch.py list        # expect: ledger empty
```

State lives in `~/.ledgerwatch/` by default: `ledger.json` (entries),
`ledger.lock` (one-watchdog guard), `logs/<name>.log` (each process's
stdout+stderr). Move it with `--state-dir DIR` or `LEDGERWATCH_HOME=DIR`.
Use a separate state dir per project/machine role; never share one
ledger between two watchdogs.

## Daily operations

```bash
LW=./ledgerwatch.py

# Put a process under watch (records it AND starts it)
$LW add my-server -- /path/to/server --port 8402

# See ledger vs reality: alive/DEAD, pid, restart count, command
$LW list

# One revive pass, then exit (cron / systemd-timer friendly)
$LW check

# Foreground watchdog loop (default 5s interval)
$LW watch --interval 5

# Retire a process: stops its exact pid, strikes it from the ledger
$LW remove my-server

# Replace a process with a new version (order matters)
$LW remove my-server
$LW add my-server -- /path/to/server-v2 --port 8402
```

## Always-on

Either run `watch` under a supervisor (systemd user unit in README.md),
or run `check` on a timer. `check` every minute is plenty for most
helpers; `watch --interval 5` when seconds matter. Only one `watch`
may run per state dir — a second copy refuses via flock. That refusal
is correct behavior, not an error to work around.

## How revival decides

1. Entry's pid is alive **and** `/proc/<pid>/cmdline` still matches the
   ledger command → healthy, do nothing. (Cmdline check stops pid reuse
   from making a dead entry look alive.)
2. Otherwise the entry is dead → relaunch exactly as recorded
   (same command, cwd, env), log output to `logs/<name>.log`.
3. Crash-loop protection: backoff 5s, 10s, 20s … capped 300s between
   revivals of the same entry, resetting once it stays alive.

Exact-pid only, always. Never pattern-kill (`pkill -f`) around this
tool; the pattern matches your own shell and kills the wrong thing.

## Troubleshooting

- **`already in ledger`** on add → an old entry exists. `list` to see it,
  `remove` it, then add. Do not edit ledger.json by hand while a
  watchdog is running.
- **Process keeps reviving with old flags/token** → stale entry. You
  replaced the process but not the ledger. `remove` + `add`.
- **Two copies fighting over a port** → one is ledger-managed, one was
  started by hand. Kill the hand-started one by exact pid, or remove
  the ledger entry and let the manual one be the only copy.
- **`another watchdog already holds the lock`** → one is already
  running. Find it (`ps aux | grep ledgerwatch`), use that one.
- **Entry shows DEAD but process seems up** → pid in ledger is stale or
  cmdline changed (wrapper scripts that exec into a different argv).
  `remove` + `add` with the real final command.
- **Revived process dies instantly** → read `logs/<name>.log`; the
  watchdog faithfully relaunches a broken command forever, with backoff.
  Fix the command, then remove + add.

## Verify it works (30 seconds)

```bash
export LEDGERWATCH_HOME=/tmp/lw-test
./ledgerwatch.py add sleeper -- sleep 300
./ledgerwatch.py list        # alive
kill <pid from list>
./ledgerwatch.py list        # DEAD
./ledgerwatch.py check       # revived, new pid
./ledgerwatch.py remove sleeper
```

## Reporting

When you put something under watch or revive it, report: entry name,
old pid → new pid, restart count, and where its log lives. "Restarted
it" without pids is not a report.