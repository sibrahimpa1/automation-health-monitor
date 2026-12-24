"""The console is one file that can't call out, and every script in it is on its own allow list."""
import base64
import hashlib
import json
import re

from tripwire.evals import run_week, score
from tripwire.site import build


def test_the_page_is_self_contained_and_only_runs_its_own_scripts(tmp_path):
    w = run_week()
    html = build(w, score(w), tmp_path / "i.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "default-src 'none'" in csp and "unsafe-eval" not in csp and len(scripts) == html.count("<script")
    for s in scripts:
        assert "'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" in csp
    assert not re.search(r"/\*__[A-Z]+__\*/", html) and "__CSP__" not in html
    data = json.loads(re.match(r"const D=(.*);$", scripts[0], re.S).group(1))
    assert "</" not in scripts[0] and not any("cause" in c for c in data["changes"])          # the answers aren't shipped with the questions
    drills = data["drills"]["autos"]
    assert all(len(f["now"]) == len(data["drills"]["starts"]) for a in drills.values() for f in a["faults"].values())
    assert all((f["watched"] is None) == (k not in a["blind"]) for a in drills.values() for k, f in a["faults"].items())     # every blind spot can be closed
    assert all(s["app"] == "Xero" for s in data["stops"]["INC-108"].values())
