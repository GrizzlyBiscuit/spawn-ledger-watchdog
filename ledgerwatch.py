#!/usr/bin/env python3
"""ledgerwatch — spawn-ledger watchdog.

A ledger file says what should be running. The watchdog compares reality
to the ledger and relaunches anything on the list that died, exactly as
recorded. Updating the ledger is the only way to change its mind.

  ledgerwatch add NAME -- CMD [ARGS...]   record + start a process
  ledgerwatch remove NAME                 stop it and strike it from the ledger
  ledgerwatch list                        show ledger vs reality
  ledgerwatch watch [--interval 5]        run the watchdog loop (foreground)
  ledgerwatch check                       one pass: revive anything dead, exit

State lives in ~/.ledgerwatch/ (override with --state-dir or LEDGERWATCH_HOME):
  ledger.json   entries: name, cmd, cwd, env, pid, restarts, added
  ledger.lock   flock so only one watchdog runs at a time
  logs/NAME.log stdout+stderr of each managed process

Rules baked in from hard lessons:
  - exact-pid only; never pattern-kill
  - a pid is only trusted if /proc/<pid>/cmdline still matches the ledger
    (pid reuse must not make a dead entry look alive)
  - restart backoff per entry so a crash-looper cannot spin the box
  - stale ledger entries revive stale commands: `remove` before replacing
"""
import argparse, fcntl, json, os, signal, subprocess, sys, time
from pathlib import Path

def state_dir(args):
    d = Path(args.state_dir or os.environ.get("LEDGERWATCH_HOME") or Path.home() / ".ledgerwatch")
    (d / "logs").mkdir(parents=True, exist_ok=True)
    return d

def load(d):
    f = d / "ledger.json"
    return json.loads(f.read_text()) if f.exists() else {}

def save(d, ledger):
    tmp = d / "ledger.json.tmp"
    tmp.write_text(json.dumps(ledger, indent=2))
    tmp.replace(d / "ledger.json")

def pid_alive_matching(pid, cmd):
    if not pid:
        return False
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    if not raw:
        return False
    live = [p.decode(errors="replace") for p in raw.split(b"\0") if p]
    # Ledger cmd must be a prefix of the live cmdline (interpreters may
    # rewrite argv[0]); basename compare on the first element.
    if not live or os.path.basename(live[0]) != os.path.basename(cmd[0]):
        return False
    return live[1:len(cmd)] == cmd[1:] or cmd[1:] == live[1:1 + len(cmd) - 1]

def spawn(d, name, entry):
    log = open(d / "logs" / f"{name}.log", "ab")
    env = {**os.environ, **entry.get("env", {})}
    p = subprocess.Popen(entry["cmd"], cwd=entry.get("cwd") or None,
                         env=env, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    entry["pid"] = p.pid
    entry["started"] = int(time.time())
    return p.pid

def revive_pass(d, ledger, now=None):
    """One pass. Returns list of (name, action) taken."""
    now = now or time.time()
    actions = []
    for name, entry in ledger.items():
        if pid_alive_matching(entry.get("pid"), entry["cmd"]):
            entry["backoff_until"] = 0
            continue
        if now < entry.get("backoff_until", 0):
            actions.append((name, "backoff"))
            continue
        # exponential backoff: 5s, 10s, 20s ... capped 300s, reset on life
        fails = entry.get("consecutive_fails", 0)
        entry["backoff_until"] = now + min(5 * (2 ** fails), 300)
        entry["consecutive_fails"] = fails + 1
        entry["restarts"] = entry.get("restarts", 0) + 1
        pid = spawn(d, name, entry)
        actions.append((name, f"revived pid={pid}"))
    save(d, ledger)
    return actions

def cmd_add(args):
    d = state_dir(args); ledger = load(d)
    if args.name in ledger:
        print(f"{args.name}: already in ledger — remove it first (stale entries revive stale commands)")
        return 1
    entry = {"cmd": args.cmd, "cwd": args.cwd or os.getcwd(),
             "env": {}, "pid": None, "restarts": 0, "added": int(time.time())}
    ledger[args.name] = entry
    pid = spawn(d, args.name, entry)
    save(d, ledger)
    print(f"{args.name}: recorded and started pid={pid}")
    return 0

def cmd_remove(args):
    d = state_dir(args); ledger = load(d)
    entry = ledger.pop(args.name, None)
    if entry is None:
        print(f"{args.name}: not in ledger"); return 1
    if pid_alive_matching(entry.get("pid"), entry["cmd"]):
        os.kill(entry["pid"], signal.SIGTERM)
        print(f"{args.name}: stopped exact pid={entry['pid']}, struck from ledger")
    else:
        print(f"{args.name}: was not running, struck from ledger")
    save(d, ledger)
    return 0

def cmd_list(args):
    d = state_dir(args); ledger = load(d)
    if not ledger:
        print("ledger empty"); return 0
    for name, e in ledger.items():
        alive = pid_alive_matching(e.get("pid"), e["cmd"])
        print(f"{name}: {'alive' if alive else 'DEAD'} pid={e.get('pid')} "
              f"restarts={e.get('restarts', 0)} cmd={' '.join(e['cmd'])}")
    return 0

def cmd_check(args):
    d = state_dir(args); ledger = load(d)
    for name, action in revive_pass(d, ledger):
        print(f"{name}: {action}")
    return 0

def cmd_watch(args):
    d = state_dir(args)
    lock = open(d / "ledger.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another watchdog already holds the lock — refusing second copy")
        return 1
    print(f"watching {d/'ledger.json'} every {args.interval}s (ctrl-c to stop)")
    while True:
        ledger = load(d)
        for name, action in revive_pass(d, ledger):
            print(f"[{time.strftime('%H:%M:%S')}] {name}: {action}", flush=True)
        time.sleep(args.interval)

def main():
    ap = argparse.ArgumentParser(prog="ledgerwatch", description=__doc__)
    ap.add_argument("--state-dir")
    sub = ap.add_subparsers(dest="op", required=True)
    a = sub.add_parser("add"); a.add_argument("name"); a.add_argument("--cwd")
    a.add_argument("cmd", nargs=argparse.REMAINDER)
    r = sub.add_parser("remove"); r.add_argument("name")
    sub.add_parser("list"); sub.add_parser("check")
    w = sub.add_parser("watch"); w.add_argument("--interval", type=float, default=5)
    args = ap.parse_args()
    if args.op == "add":
        if args.cmd and args.cmd[0] == "--":
            args.cmd = args.cmd[1:]
        if not args.cmd:
            ap.error("add needs a command after --")
    return {"add": cmd_add, "remove": cmd_remove, "list": cmd_list,
            "check": cmd_check, "watch": cmd_watch}[args.op](args)

if __name__ == "__main__":
    sys.exit(main())
