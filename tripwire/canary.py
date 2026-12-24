"""The order a replay goes in: one record first, then one of each kind, then the rest. The first failure
stops it, so a fix that didn't work costs one record and not the whole batch."""
from __future__ import annotations

SAMPLE_MAX = 8


def _amount(run):
    return run["steps"][0]["input"].get("amount_cents", 0) if run else 0


def stages(items: list, runs: dict) -> list:
    """[{name, runs}]. The first record is the one that costs least to get wrong: fewest messages, then
    lowest value. The sample takes the cheapest record of every day and every different set of steps, because
    those are what make one record pass and the next one fail."""
    active = [x for x in items if x["mode"] in ("resume", "backfill")]
    if not active:
        return []

    def cost(x):
        return len(x["sends"]), _amount(runs.get(x["run"])), x["at"], x["run"]

    def kind(x):
        return x["at"][:10], tuple(x["do"]), tuple(s["step"] for s in x["skip"])
    first = min(active, key=cost)
    kinds, sample = {kind(first)}, []
    for x in sorted(active, key=cost):
        if kind(x) not in kinds and len(sample) < SAMPLE_MAX:
            kinds.add(kind(x))
            sample.append(x)
    taken = {first["run"], *(x["run"] for x in sample)}
    rest = [x for x in sorted(active, key=lambda x: (x["at"], x["run"])) if x["run"] not in taken]
    out = [{"name": "first", "runs": [first["run"]]}, {"name": "sample", "runs": [x["run"] for x in sample]}, {"name": "rest", "runs": [x["run"] for x in rest]}]
    return [s for s in out if s["runs"]]
