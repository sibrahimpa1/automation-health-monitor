"""The repair bench: bad records get a suggested correction, a person decides, and each one is replayed once.

A suggestion is a rule in code, never a model's guess. "fix" rules undo a formatting slip that has one
answer (a doubled @, a space, a comma for a dot). "likely" rules lean on the domains this automation's
healthy records use (a missing ending, a one-letter typo), so a person has to tick them. An address with
nothing to go on gets no suggestion. web/repair.js is a port of suggest() and valid(); a test keeps them equal.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter

from .replay import plan_run

EMAIL = re.compile(r"^[a-z0-9_%+-]+(\.[a-z0-9_%+-]+)*@([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}\Z")
MIN_SEEN = 5  # a domain counts as known once this many healthy records use it


def valid(value) -> bool:
    return len(str(value)) <= 254 and bool(EMAIL.match(str(value or "").lower()))


def distance(a: str, b: str) -> int:
    """Edits between two words, counting a swap of neighbours as one."""
    d = [[i + j if i * j == 0 else 0 for j in range(len(b) + 1)] for i in range(len(a) + 1)]
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def suggest(value: str, domains: dict) -> dict | None:
    """{value, kind: fix|likely, why} or None. `domains` is {domain: healthy records using it}."""
    raw, whys, kind = str(value or ""), [], "fix"
    v = re.sub(r"\s+", "", raw)
    if v != raw:
        whys.append("spaces removed")
    if "@@" in v:
        v = re.sub(r"@+", "@", v)
        whys.append("doubled @ removed")
    if v.count("@") != 1:
        return None
    local, dom = v.split("@")
    if "," in dom:
        dom = dom.replace(",", ".")
        whys.append("comma in the domain is a dot")
    known = sorted(d for d, n in domains.items() if n >= MIN_SEEN)
    if dom.lower() not in known:
        ending = [d for d in known if d.startswith(dom.lower() + ".")]
        near = [d for d in known if len(dom) >= 5 and distance(dom.lower(), d) == 1] if valid(local + "@" + dom) and domains.get(dom.lower(), 0) < 2 else []
        if len(ending) == 1:
            dom, kind = ending[0], "likely"
            whys.append(f"ending added: {domains[dom]} healthy records use {dom}")
        elif len(near) == 1:
            whys.append(f"{dom} is one letter off {near[0]}, used by {domains[near[0]]} healthy records")
            dom, kind = near[0], "likely"
    out = local + "@" + dom
    if out == raw or not valid(out):
        return None
    return {"value": out, "kind": kind, "why": "; ".join(whys)}


def known_domains(runs: list, automation: str) -> dict:
    """Domains in this automation's healthy records, which is all the bench learns from."""
    c = Counter()
    for r in runs:
        if r["automation"] == automation and r["status"] == "success":
            e = r["steps"][0]["input"].get("email", "")
            if valid(e):
                c[e.lower().split("@")[1]] += 1
    return dict(sorted(c.items()))


def rows(inc: dict, by_id: dict, domains: dict, state: dict) -> list:
    out = []
    for rid in inc["runs"]:
        step = by_id[rid]["steps"][inc["step"]]
        value = step["input"].get("email", "")
        out.append({"run": rid, "at": by_id[rid]["at"], "name": step["input"].get("name", ""), "field": "email", "value": value,
                    "error": (step["error"] or {}).get("message"), "suggestion": suggest(value, domains),
                    "repaired": state["repaired"].get(rid), "discarded": state["discarded"].get(rid)})
    return out


def token(iid: str, edits: dict) -> str:
    return "rep_" + hashlib.sha256(json.dumps([iid, sorted(edits.items())]).encode()).hexdigest()[:16]


def problems(edits: dict, bench: list) -> dict:
    """{run: why it can't be applied}. Nothing is applied while any edit has a problem."""
    by, out = {r["run"]: r for r in bench}, {}
    for run, value in edits.items():
        if run not in by:
            out[run] = "This run isn't waiting for a correction."
        elif by[run]["repaired"] or by[run]["discarded"]:
            out[run] = "Already settled."
        elif not valid(value):
            out[run] = f"{value or 'An empty value'} isn't a valid email address."
        elif value == by[run]["value"]:
            out[run] = "Same as the value the app rejected."
    return out


def one_plan(inc: dict, run: dict) -> dict:
    """The replay plan for one corrected record: from the step that rejected it, notifications held."""
    return {"items": [plan_run({**inc, "cause": "repaired"}, run)]}
