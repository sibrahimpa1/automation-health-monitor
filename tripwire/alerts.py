"""Who hears about what, and when. One alert per incident; quiet hours hold anything that can wait."""
from __future__ import annotations

import json
import os
import urllib.request

from .detect import CAUSES
from .world import BY_ID, PEOPLE

DEFAULT_RULES = {"P1": {"channel": "#ops-alerts", "mention_owner": True, "ignore_quiet": True}, "P2": {"channel": "#ops-alerts", "mention_owner": False, "ignore_quiet": False},
                 "P3": {"channel": "digest", "mention_owner": False, "ignore_quiet": False}}
QUIET = (20, 7)  # 8pm to 7am


def in_quiet(hour: int, quiet=QUIET) -> bool:
    a, b = quiet
    return hour >= a or hour < b if a > b else a <= hour < b


def route(inc: dict, rules=None, quiet=QUIET) -> dict:
    r = (rules or DEFAULT_RULES)[inc["severity"]]
    hour = int(inc["first"][11:13])
    held = r["channel"] != "digest" and in_quiet(hour, quiet) and not r["ignore_quiet"]
    return {"incident": inc["id"], "channel": r["channel"], "mention": PEOPLE[BY_ID[inc["automation"]]["owner"]][0] if r["mention_owner"] else None,
            "when": "morning digest" if r["channel"] == "digest" else "held until 7am" if held else "right away"}


def slack_payload(inc: dict, explanation: dict) -> dict:
    a = BY_ID[inc["automation"]]
    n = len(inc["runs"]) or len(inc.get("missed", []))
    return {"text": f"[{inc['severity']}] {inc['title']}", "blocks": [
        {"type": "header", "text": {"type": "plain_text", "text": f"{inc['severity']} · {CAUSES[inc['cause']][0]}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*{a['name']}* · {n} {a['object']} runs affected\n{explanation['why']}\n*Next:* {explanation['fix']}"}}]}


def send(payload: dict) -> str:
    url = os.environ.get("SLACK_WEBHOOK_URL")
    if not url:
        return "dry run"
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return f"sent {r.status}"
