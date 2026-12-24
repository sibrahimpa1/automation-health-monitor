"""Who hears about what, and when. One alert per incident; quiet hours hold anything that can wait."""
from __future__ import annotations

from .detect import CAUSES
from .world import BY_ID, PEOPLE

DEFAULT_RULES = {"P1": {"channel": "#ops-alerts", "mention_owner": True, "ignore_quiet": True}, "P2": {"channel": "#ops-alerts", "mention_owner": False, "ignore_quiet": False},
                 "P3": {"channel": "digest", "mention_owner": False, "ignore_quiet": False}}
QUIET = (20, 7)  # 8pm to 7am


def in_quiet(hour: int, quiet=QUIET) -> bool:
    a, b = quiet
    return hour >= a or hour < b if a > b else a <= hour < b


def slack_text(s) -> str:
    """Text for a Slack message. Names and errors come from the platforms, so <!channel> or a disguised link in them stays text."""
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def route(inc: dict, rules=None, quiet=QUIET, autos: dict = BY_ID) -> dict:
    r = (rules or DEFAULT_RULES)[inc["severity"]]
    hour = int(inc["first"][11:13])
    held = r["channel"] != "digest" and in_quiet(hour, quiet) and not r["ignore_quiet"]
    return {"incident": inc["id"], "channel": r["channel"], "mention": PEOPLE[autos[inc["automation"]]["owner"]][0] if r["mention_owner"] else None,
            "when": "morning digest" if r["channel"] == "digest" else "held until 7am" if held else "right away"}


def slack_payload(inc: dict, explanation: dict, autos: dict = BY_ID) -> dict:
    a = autos[inc["automation"]]
    n = len(inc["runs"]) or len(inc.get("missed", []))
    size = f"quiet for more than {a['quiet_hours']} hours" if inc["cause"] == "gone_quiet" else f"{n} {slack_text(a['object'])} runs affected"
    return {"text": f"[{inc['severity']}] {slack_text(inc['title'])}", "blocks": [
        {"type": "header", "text": {"type": "plain_text", "text": f"{inc['severity']} · {CAUSES[inc['cause']][0]}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*{slack_text(a['name'])}* · {size}\n{slack_text(explanation['why'])}\n*Next:* {slack_text(explanation['fix'])}"}}]}

