/* The incident report: a port of tripwire/report.py md() to render(). tests/test_parity.py keeps the two identical. */
(function (root) {
  "use strict";
  const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"], MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const md = s => String(s).replace(/\s+/g, " ").replace(/([\\`*_\[\]<>|#])/g, "\\$1").trim();
  const time = at => Date.parse(at.slice(0, 16) + ":00Z");
  const day = at => { const d = new Date(time(at)); return `${DAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${at.slice(11, 16)}`; };
  function span(a, b) {
    const t = Math.floor((time(b) - time(a)) / 60000), d = Math.floor(t / 1440), h = Math.floor(t % 1440 / 60), m = t % 60;
    return [d ? `${d} d` : "", h ? `${h} h` : "", m && !d ? `${m} min` : ""].filter(Boolean).join(" ") || "0 min";
  }
  const runs = n => `${n} run${n === 1 ? "" : "s"}`, pct = x => Math.floor(x * 100 + .5);
  const money = c => "$" + String(Math.floor(c / 100 + .5)).replace(/\B(?=(\d{3})+$)/g, ",");
  function followups(f) {
    const i = f.impact, out = [];
    if (!f.cause && !f.one_off) out.push("Find the cause: no change is confirmed.");
    if (i.waiting) out.push(`Recover the ${runs(i.waiting)} still waiting.`);
    if (i.dropped) out.push(`Check the ${runs(i.dropped)} dropped without a replay with the owner.`);
    if (i.held) out.push(`Decide whether to send the ${i.held} notification${i.held === 1 ? "" : "s"} that were held.`);
    if (f.silent) out.push("Add a check on the output: these runs reported no error.");
    if (f.budget.used >= 1) out.push(`The error budget is spent (${pct(f.budget.used)}% of the week's). Hold other changes to this automation.`);
    return out;
  }
  function render(f) {
    const i = f.impact, one = i.runs === 1;
    const unit = f.missed ? (one ? "scheduled run didn't start" : "scheduled runs didn't start") : one ? "run was affected" : "runs were affected";
    const L = [`# ${f.id}: ${md(f.title)}`, "", `${f.severity}, ${f.status}. Owner: ${md(f.owner)}.`, "", "## Impact", "",
      `- ${i.runs} ${unit}, from ${day(f.first)} to ${day(f.last)}.` + (i.value_cents ? ` Value: ${money(i.value_cents)}.` : "")];
    const done = [[i.recovered, "recovered"], [i.already, "had gone through already"], [i.dropped, "dropped"], [i.waiting, "waiting"]].filter(x => x[0]);
    L.push("- " + (done.map(([n, w]) => `${n} ${w}`).join(", ") || "Nothing to recover") + ".");
    L.push(`- Error budget at a ${+(f.budget.target * 100).toPrecision(6)}% target: ${pct(f.budget.used)}% used this week.`);
    L.push("", "## Cause", "");
    if (f.cause) {
      const c = f.cause;
      L.push(`${md(c.what)} (${md(c.who)}, ${day(c.at)}). Confirmed by ${md(c.by)}.`);
      if (c.before != null || c.after != null) L.push("", `- Before: ${md(c.before || "nothing")}`, `- After: ${md(c.after || "nothing")}`);
    } else L.push(!f.no_cause ? (f.one_off ? "The records themselves were wrong." : "Not confirmed.") : `None of the recorded changes, according to ${md(f.no_cause)}.`);
    if (f.error) L.push("", `The app answered: ${md(f.error)}`);
    const line = f.timeline.map((e, k) => [e, k]).sort((a, b) => a[0].at.slice(0, 16) < b[0].at.slice(0, 16) ? -1 : a[0].at.slice(0, 16) > b[0].at.slice(0, 16) ? 1 : a[1] - b[1]);
    L.push("", "## Timeline", "", ...line.map(([e]) => `- ${day(e.at)}: ${md(e.what)}` + (e.who ? ` (${md(e.who)})` : "")));
    if (f.acked || f.ended) {
      L.push("", "## Response", "");
      if (f.acked) L.push(`- First failure to someone on it: ${span(f.first, f.acked)}`);
      if (f.ended) L.push(`- First failure to ${f.status}: ${span(f.first, f.ended)}`);
    }
    const todo = followups(f);
    if (todo.length) L.push("", "## Follow-up", "", ...todo.map(t => `- [ ] ${t}`));
    return L.join("\n") + "\n";
  }
  const api = { render, day, span, money, pct };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.TripwireReport = api;
})(this);
