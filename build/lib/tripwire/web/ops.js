/* Tripwire: where runs come from (Zapier, Make, n8n; webhooks and polling) and the admin view (jobs,
   alerts and escalations, roles, integrations, audit). Built from the Python service run in
   tripwire/service.py (demo_run); nothing here is simulated in the browser. */
(function () {
  "use strict";
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const pre = o => `<pre class="code">${esc(typeof o === "string" ? o : JSON.stringify(o, null, 1))}</pre>`;
  const T = { done: "done", sent: "done", resolved: "done", "not needed": "done", received: "done", paged: "on", dead: "on", dropped: "on", denied: "on", duplicate: "work", queued: "work", retry: "silent", running: "work" };
  const tag = s => `<span class="tag ${T[s] || ""}">${esc(s)}</span>`;
  const NAME = { zapier: "Zapier", make: "Make", n8n: "n8n" };

  function sources(D) {
    const S = D.svc, by = S.runs_by_platform;
    const cards = ["zapier", "make", "n8n"].map(p => {
      const poll = S.polls.find(x => x.platform === p), r = by[p] || { webhook: 0, poll: 0 };
      return `<section class="panel"><div class="ph"><span>${NAME[p]}</span><span class="m">${r.webhook + r.poll} runs</span></div><div class="pb">
        <div class="src2"><div><b class="m">${r.webhook}</b><span>by webhook</span></div><div><b class="m ${r.poll ? "warn" : ""}">${r.poll}</b><span>backfilled by poll</span></div></div>
        <p class="small dim">${esc(S.how[p])}</p>
        <div class="m small"><span class="mute">webhook</span> POST /webhooks/${p}<br><span class="mute">poll&nbsp;&nbsp;&nbsp;</span> ${poll ? esc(poll.endpoint) : '<span class="mute">no run-history API</span>'}</div>
        ${poll && poll.backfilled.length ? `<div class="gap">Webhook outage: ${poll.backfilled.length} executions never arrived. The poll listed ${poll.listed} and stored the ${poll.backfilled.length} it hadn't seen: <span class="m">${esc(poll.backfilled.join(" "))}</span></div>` : ""}
        ${pre(S.samples[p])}</div></section>`;
    }).join("");
    const w = S.webhooks;
    return `<div class="hero"><div><h1>Sources</h1><p>Runs arrive from Zapier, Make and n8n in their own shapes and become one run shape before detection. Every webhook is checked before it is read: an HMAC-SHA256 over a timestamp and the body, refused if it is more than five minutes old; each delivery is a job keyed by platform and run id, so a retried delivery is stored once. Make and n8n keep an execution history with an API, so a poll fills any gap the webhooks left.</p></div>
      <div class="tally"><div><b>${w.received || 0}</b><span>deliveries</span></div><div><b class="warn">${w.duplicate || 0}</b><span>retried, stored once</span></div><div><b class="bad">${S.refused}</b><span>bad signature</span></div><div><b class="bad">${S.malformed}</b><span>not a run</span></div></div></div>
      <div class="three">${cards}</div>`;
  }

  function admin(D) {
    const S = D.svc;
    const jobs = S.jobs.map(j => { const p = j.payload, f = p.incident || p.platform || ""; return `<tr><td class="m">${j.id}</td><td class="m">${esc(j.kind)}</td><td>${tag(j.status)}</td><td class="m r">${j.attempts}</td><td class="m small dim">${esc(f)}</td><td class="small dim">${esc(j.last_error || "")}</td></tr>`; }).join("");
    const al = S.alerts.map(a => { const e = S.escalations.find(x => x.incident === a.incident); return `<tr><td><span class="sev ${a.severity}">${a.severity}</span></td><td><a href="#incident/${a.incident}">${a.incident}</a> <span class="small dim">${esc(a.title)}</span></td><td class="m small">${esc(a.channel)}${a.mention ? ` <span class="mute">@${esc(a.mention.split(" ")[0])}</span>` : ""}</td><td class="m small">${esc(a.sent.replace("T", " "))}</td><td>${e ? tag(e._status) : '<span class="mute small">—</span>'}</td></tr>`; }).join("");
    const aud = S.audit.map(a => `<tr><td><b>${esc(a.actor)}</b> <span class="small mute">${esc(a.role || "")}</span></td><td class="m small ${a.action === "denied" || /refused|dead|escalated/.test(a.action) ? "bad" : ""}">${esc(a.action)}</td><td class="m small dim">${esc(a.target || "")}</td><td class="small dim">${esc(a.detail && Object.keys(a.detail).length ? JSON.stringify(a.detail) : "")}</td></tr>`).join("");
    const mx = Object.keys(S.roles.actions).map(p => `<tr><td class="m small">${esc(p)}</td>${S.roles.actions[p].map(x => `<td class="mc">${x ? '<span class="ok">●</span>' : '<span class="mute">·</span>'}</td>`).join("")}</tr>`).join("");
    const integ = S.integrations.map(i => `<tr><td><b>${esc(i.name)}</b></td><td><span class="tag work">${esc(i.mode)}</span></td><td class="m r">${i.calls}</td><td class="m small mute">${esc(i.env.join(" "))}</td></tr>`).join("");
    const sets = Object.keys(S.settings).filter(k => k !== "rules").map(k => `<tr><td class="m small">${esc(k)}</td><td class="m small">${esc(S.settings[k].value)}</td><td class="small mute">${esc(S.settings[k].allowed)}</td></tr>`).join("");
    const keys = S.keys.map(k => `<tr><td><b>${esc(k.user_id)}</b></td><td class="m small">${esc(k.id)}</td><td class="small dim">${esc(k.label)}</td><td>${k.revoked_at ? '<span class="tag on">revoked</span>' : '<span class="tag done">active</span>'}</td></tr>`).join("");
    const hooks = S.deliveries.slice(0, 14).map(d => `<tr><td class="m small">${esc(d.event)}</td><td class="m small dim">${esc(d.ref)}</td><td class="m small">${esc(d.at.replace("T", " "))}</td></tr>`).join("");
    const back = S.incidents.filter(i => i.episode > 1).map(i => `<div class="reopen"><span class="sev ${i.severity}">${i.severity}</span><b>${esc(i.id)}</b> came back, episode ${i.episode}: <span class="dim">${esc(i.title)}</span><div class="small mute">${esc((i.log.find(l => /came back/.test(l.what)) || {}).what || "")}</div></div>`).join("");
    const found = S.discovered.map(a => `<div class="disc"><b>${esc(a.name)}</b> <span class="tag">${esc(a.platform)}</span> <span class="tag ${a.reviewed ? "done" : "silent"}">${a.reviewed ? "reviewed" : "to review"}</span><div class="small dim">first seen ${esc(a.first_seen.replace("T", " "))} · owner ${esc(a.owner)} · ${a.steps.map(x => `${esc(x.app)} <span class="mute">${esc(x.effect)}</span>`).join(" → ")}</div><div class="small mute">Until someone reviews which steps send, every replay of it needs approval.</div></div>`).join("");
    const dg = S.digests[0];
    const logs = S.logs.map(l => { const r = {}; Object.keys(l).forEach(k => { if (!["level", "logger", "msg"].includes(k)) r[k] = l[k]; }); return `<div class="logl"><b class="${l.level === "WARNING" ? "warn" : ""}">${esc(l.level)}</b> ${esc(l.logger)} ${esc(l.msg)} <span>${esc(JSON.stringify(r))}</span></div>`; }).join("");
    const c = S.job_counts, denied = S.audit.filter(a => a.action === "denied").length, paged = S.escalations.filter(e => e._status === "paged").length;
    return `<div class="hero"><div><h1>Admin</h1><p>Every delivery, poll, alert, escalation and replay is a background job with an idempotency key. Failures retry with backoff; a job that can't succeed waits in the error queue for the ops lead. Every action, and every refusal, is in a hash-chained audit log.</p></div>
      <div class="tally"><div><b>${c.done || 0}</b><span>jobs done</span></div><div><b class="warn">${S.retried}</b><span>recovered on retry</span></div><div><b class="bad">${c.dropped || 0}</b><span>dropped from errors</span></div><div><b class="bad">${paged}</b><span>escalated, paged</span></div><div><b class="bad">${denied}</b><span>refused by role</span></div><div><b class="${S.audit_ok.ok ? "ok" : "bad"}">${S.audit_ok.ok ? "intact" : "broken"}</b><span>audit chain</span></div></div></div>
      <div class="two"><div class="stack"><section class="panel"><div class="ph"><span>Alerts and escalations</span><span class="mute">P1 right away; P2 held until 7:00; P3 in the digest</span></div><table class="t"><thead><tr><th></th><th>Incident</th><th>Where</th><th>Sent</th><th>Escalation</th></tr></thead><tbody>${al}</tbody></table></section>
      <section class="panel"><div class="ph"><span>Jobs</span><span class="mute">latest, delivery jobs folded</span></div><table class="t"><thead><tr><th>#</th><th>Kind</th><th>Status</th><th class="r">Tries</th><th>For</th><th>Last error</th></tr></thead><tbody>${jobs}</tbody></table></section></div>
      <div class="stack"><section class="panel"><div class="ph"><span>Who may do what</span></div><table class="t"><thead><tr><th>Permission</th>${S.roles.roles.map(r => `<th class="mc">${esc(r)}</th>`).join("")}</tr></thead><tbody>${mx}</tbody></table><div class="pb small dim">Approving a replay also needs the ops lead or that automation's owner, and never the person who proposed it.</div></section>
      <section class="panel"><div class="ph"><span>Integrations</span></div><table class="t"><tbody>${integ}</tbody></table></section>
      <section class="panel"><div class="ph"><span>Settings</span><span class="mute">checked against these ranges</span></div><table class="t"><tbody>${sets}</tbody></table></section>
      <section class="panel"><div class="ph"><span>API keys</span><span class="mute">stored hashed, shown once</span></div><table class="t"><tbody>${keys}</tbody></table></section></div></div>
      <div class="three" style="margin-top:14px"><section class="panel"><div class="ph"><span>Came back</span><span class="mute">settled, then failed again</span></div><div class="pb">${back || '<span class="mute small">Nothing came back.</span>'}</div></section>
      <section class="panel"><div class="ph"><span>Discovered automations</span></div><div class="pb">${found || '<span class="mute small">None.</span>'}</div></section>
      <section class="panel"><div class="ph"><span>Outgoing webhooks</span><span class="mute">signed t=…,v1=…</span></div><table class="t"><tbody>${hooks}</tbody></table></section></div>
      ${dg ? `<section class="panel" style="margin-top:14px"><div class="ph"><span>Morning digest</span><span class="m mute">${esc(dg.at.replace("T", " "))} · #ops-alerts</span></div><div class="pb"><div class="slack">${esc(dg.text.replace(/\*/g, ""))}</div></div></section>` : ""}
      <section class="panel" style="margin-top:14px"><div class="ph"><span>Audit trail</span></div><table class="t"><thead><tr><th>Who</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead><tbody>${aud}</tbody></table></section>
      <section class="panel" style="margin-top:14px"><div class="ph"><span>Structured logs</span></div><div class="pb" style="max-height:320px;overflow:auto">${logs}</div></section>`;
  }

  window.TripwireOps = { sources, admin };
})();
