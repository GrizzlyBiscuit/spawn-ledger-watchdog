# ledgerwatch — spawn-ledger watchdog

A ledger file says what should be running. The watchdog compares reality
to the ledger and relaunches anything on the list that died, exactly as
recorded. Updating the ledger is the only way to change its mind.

Born from a home-lab incident: an agent gateway kept a spawn ledger of its
helper processes and faithfully resurrected a stale server (old token and
all) after a manual replacement, because the ledger still said so. That
mechanism is genuinely useful — "the server doesn't stay disconnected" —
as long as the ledger is the single source of truth and replacing a
process means striking its entry first.

## Use

```bash
./ledgerwatch.py add morty-serve -- /path/to/serve --port 8402
./ledgerwatch.py list
./ledgerwatch.py watch            # foreground loop, 5s interval
./ledgerwatch.py check            # one revive pass (cron/systemd-timer friendly)
./ledgerwatch.py remove morty-serve
```

State in `~/.ledgerwatch/` (`LEDGERWATCH_HOME` or `--state-dir` to move it):
`ledger.json`, `ledger.lock`, `logs/<name>.log`.

## Rules baked in

- **Exact-pid only.** Never pattern-kill; a pid is trusted only if
  `/proc/<pid>/cmdline` still matches the ledger entry, so pid reuse
  can't make a dead entry look alive.
- **One watchdog.** flock on the state dir; a second copy refuses to start.
- **Backoff.** A crash-looper revives at 5s, 10s, 20s … capped 300s,
  resetting once it stays alive.
- **Stale entries revive stale commands.** `add` refuses a name already
  in the ledger; `remove` first, then add the replacement.

## As a service

```ini
# ~/.config/systemd/user/ledgerwatch.service
[Unit]
Description=Spawn-ledger watchdog
[Service]
ExecStart=/path/to/ledgerwatch.py watch --interval 5
Restart=on-failure
[Install]
WantedBy=default.target
```

MIT licensed.
