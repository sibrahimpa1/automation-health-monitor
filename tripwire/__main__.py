"""python -m tripwire demo         run the synthetic week through the monitor, print the scorecard, build site/
python -m tripwire incident INC-101   one incident: what broke, why, and the replay plan
python -m tripwire worker [--every 30]   the service's worker: due jobs, polls, connection checks, the digest"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evals import run_week, score
from .replay import plan


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tripwire")
    ap.add_argument("cmd", choices=["demo", "incident", "worker"])
    ap.add_argument("--every", type=float, default=30)
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--site", default="site/index.html")
    a = ap.parse_args(argv)
    if a.cmd == "worker":
        return worker(a.every)
    w = run_week()
    if a.cmd == "incident":
        i = next(x for x in w["incidents"] if x["id"] == a.arg)
        e = w["explanations"][i["id"]]
        print(f"{i['id']} {i['severity']} {i['title']}\n  what: {e['what']}\n  why:  {e['why']}\n  fix:  {e['fix']}  [{e['source']}]")
        for r in e["rejected"]:
            print("  rejected from the model's draft:", r)
        p = plan(i, {r["id"]: r for r in w["runs"]})
        print(f"  replay {p['replay']}, no-op {p['noop']}, dead letters {p['dead_letters']}, already sent and skipped {p['already_sent']}, notifications held {p['held_sends']}")
        return 0
    s = score(w)
    for i in w["incidents"]:
        print(f"  {i['id']} {i['severity']} {'ongoing' if i['ongoing'] else 'stopped':<8}{len(i['runs']) or len(i['missed']):>4}  {i['title']}")
    print(f"\nProblems found: {s['found']} of {s['scenarios']} ({s['silent_found']} of {s['silent']} silent). Bad runs caught: {s['bad_found']} of {s['bad_runs']}. "
          f"False alarms on healthy runs: {s['false_alarms']}. Model explanations rejected by code: {s['rejected']}. Double effects on replay: {s['double_effects']}. "
          f"Repair suggestions right: {s['repair']['right']} of {s['repair']['cases']}. Causes named right: {s['changes']['right']} of {s['changes']['cases']}. "
          f"Records touched by a replay whose fix didn't work: {s['canary']['most_touched']} at most.")
    Path("out").mkdir(exist_ok=True)
    Path("out/score.json").write_text(json.dumps(s, indent=1))
    if a.site:
        from .site import build
        print("site:", build(w, s, Path(a.site)))
    return 0 if s["found"] == s["scenarios"] and s["false_alarms"] == 0 and s["double_effects"] == 0 and s["repair"]["right"] == s["repair"]["cases"] and s["changes"]["right"] == s["changes"]["cases"] and s["canary"]["most_touched"] == 1 else 1


def worker(every: float) -> int:
    import logging
    import os
    import signal
    import threading

    from .platform.logs import setup
    from .platform.store import Store
    from .service import Service
    setup()
    svc = Service(Store(os.environ.get("TRIPWIRE_DB", "var/tripwire.db")), natives=[], demo=os.environ.get("TRIPWIRE_DEMO") == "1")
    stop = threading.Event()

    def leave(*_):          # finish the job in hand, then go
        svc.jobs.stopping = True
        stop.set()
    signal.signal(signal.SIGTERM, leave)
    signal.signal(signal.SIGINT, leave)
    wait = every
    while not stop.is_set():
        try:
            svc.work()
            wait = every
        except Exception as e:  # noqa: BLE001 - one bad pass mustn't end the monitoring
            logging.getLogger("tripwire").error("worker pass failed", extra={"ctx": {"error": f"{type(e).__name__}: {e}"}})
            wait = min(wait * 2, 600)
        stop.wait(wait)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
