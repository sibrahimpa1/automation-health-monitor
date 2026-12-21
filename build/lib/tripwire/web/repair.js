/* Tripwire repair bench rules: a port of tripwire/repair.py valid() and suggest(). tests/test_parity.py keeps them equal. */
(function (root) {
  "use strict";
  const EMAIL = /^[a-z0-9_%+-]+(\.[a-z0-9_%+-]+)*@([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$/;
  const MIN_SEEN = 5;
  const valid = v => EMAIL.test(String(v == null ? "" : v).toLowerCase()) && String(v).length <= 254;
  function distance(a, b) {
    const d = [];
    for (let i = 0; i <= a.length; i++) { d.push([]); for (let j = 0; j <= b.length; j++) d[i].push(i * j === 0 ? i + j : 0); }
    for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++) {
      d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] !== b[j - 1] ? 1 : 0));
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1);
    }
    return d[a.length][b.length];
  }
  function suggest(value, domains) {
    const raw = String(value == null ? "" : value), whys = [];
    let kind = "fix", v = raw.replace(/\s+/g, "");
    if (v !== raw) whys.push("spaces removed");
    if (v.includes("@@")) { v = v.replace(/@+/g, "@"); whys.push("doubled @ removed"); }
    if ((v.match(/@/g) || []).length !== 1) return null;
    let [local, dom] = v.split("@");
    if (dom.includes(",")) { dom = dom.replace(/,/g, "."); whys.push("comma in the domain is a dot"); }
    const known = Object.keys(domains).filter(d => domains[d] >= MIN_SEEN).sort();
    if (!known.includes(dom.toLowerCase())) {
      const ending = known.filter(d => d.startsWith(dom.toLowerCase() + "."));
      const near = valid(local + "@" + dom) && (domains[dom.toLowerCase()] || 0) < 2 ? known.filter(d => dom.length >= 5 && distance(dom.toLowerCase(), d) === 1) : [];
      if (ending.length === 1) { dom = ending[0]; kind = "likely"; whys.push(`ending added: ${domains[dom]} healthy records use ${dom}`); }
      else if (near.length === 1) { whys.push(`${dom} is one letter off ${near[0]}, used by ${domains[near[0]]} healthy records`); dom = near[0]; kind = "likely"; }
    }
    const out = local + "@" + dom;
    if (out === raw || !valid(out)) return null;
    return { value: out, kind, why: whys.join("; ") };
  }
  const api = { valid, suggest, distance };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.TripwireRepair = api;
})(this);
