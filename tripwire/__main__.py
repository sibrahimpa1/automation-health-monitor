"""python -m tripwire demo         run the synthetic week through the monitor, print the scorecard, build site/
python -m tripwire incident INC-101   one incident: what broke, why, and the replay plan"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evals import run_week, score
from .replay import plan


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tripwire")
    ap.add_argument("cmd", choices=["demo", "incident"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--site", default="site/index.html")
    a = ap.parse_args(argv)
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
          f"False alarms on healthy runs: {s['false_alarms']}. Model explanations rejected by code: {s['rejected']}. Double effects on replay: {s['double_effects']}.")
    Path("out").mkdir(exist_ok=True)
    Path("out/score.json").write_text(json.dumps(s, indent=1))
    if a.site:
        from .site import build
        print("site:", build(w, s, Path(a.site)))
    return 0 if s["found"] == s["scenarios"] and s["false_alarms"] == 0 and s["double_effects"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
