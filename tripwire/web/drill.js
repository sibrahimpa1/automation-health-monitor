/* When a person hears about a fault and what is lost by then: a port of reach() in tripwire/drill.py. tests/test_drill.py keeps the two equal. */
(function (root) {
  "use strict";
  const ms = at => Date.parse(at + "Z"), iso = t => new Date(t).toISOString().slice(0, 19);
  function reach(hit, times, at, end, rules, quiet) {
    let heard = null, where = null, sev = null;
    const [a, b] = quiet;
    for (let [t, s] of hit ? hit.alerts : []) {
      const rule = rules[s], h = +t.slice(11, 13);
      if (rule.channel === "digest" || (a > b ? h >= a || h < b : a <= h && h < b) && !rule.ignore_quiet) t = iso(ms(t.slice(0, 10) + "T00:00:00") + (h >= b ? 864e5 : 0) + b * 36e5);
      if (heard === null || t < heard) { heard = t; where = rule.channel; sev = s; }
    }
    const stop = heard && heard < end ? heard : end, lost = times.filter(([t]) => at <= t && t <= stop);
    return { heard, channel: where, severity: sev, lost: lost.length, value_cents: lost.reduce((s, x) => s + x[1], 0) };
  }
  if (typeof module !== "undefined" && module.exports) module.exports = { reach }; else root.TripwireDrill = { reach };
})(this);
