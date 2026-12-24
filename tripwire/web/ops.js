/* Settings: alert rules, sources, access, jobs, activity and checks. What it shows comes from the Python service's own run. */
(function () {
  "use strict";
  const table = (head, rows, cls = "") => `<div class="scroll"><table class="${cls}"><thead><tr>${head.map(h => h.startsWith(">") ? `<th class="r">${h.slice(1)}</th>` : `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
  const NAME = { zapier: "Zapier", make: "Make", n8n: "n8n" };
  const PERM = { "incident.ack": "Acknowledge an incident", "fix.verify": "Verify a fix", "replay.propose": "Propose a replay", "replay.approve": "Approve a replay", "replay.run": "Run or stop a replay", "incident.close": "Close an incident", "cause.confirm": "Confirm a cause", "change.record": "Record a change", "budget.edit": "Change a target", "records.repair": "Correct records", "connection.renew": "Renew a login", "automation.review": "Review an automation", "monitor.run": "Run the monitor", "errors.manage": "Retry failed jobs", "settings.edit": "Change settings", "keys.manage": "Manage API keys", "export": "Export", "admin.read": "See settings and activity", "read": "See incidents" };
  const JOB = { "connection.warn": "Warn about a login", "webhook.deliver": "Send a webhook", "connections.check": "Test every login", "alert.send": "Send an alert", "alert.escalate": "Page if nobody answers", "platform.poll": "Look for missed runs", "run.ingest": "Read a run" };
  const SET = { quiet_start: "Quiet hours start", quiet_end: "Quiet hours end", escalate_minutes: "Page after, minutes", poll_minutes: "Poll every, minutes", check_minutes: "Test logins every, minutes", warn_days: "Warn before expiry, days", window_days: "Keep runs, days", max_attempts: "Tries per job", canary_wait_seconds: "Wait after the first record, seconds", rate_limit_per_minute: "API requests a minute", webhook_url: "Outgoing webhook", zapier_secret: "Zapier secret", make_secret: "Make secret", n8n_secret: "n8n secret", changes_secret: "Change log secret", webhook_secret: "Outgoing webhook secret" };

  function alerts({ D, S, esc, sev, can, routeOf, sel }) {
    const off = can("settings.edit") ? "" : "disabled", hour = (k, l) => `<label class="f" for="${k}">${l}</label><select id="${k}" data-quiet="${k === "q0" ? 0 : 1}" ${off}>${Array.from({ length: 24 }, (_, h) => `<option value="${h}" ${S.quiet[k === "q0" ? 0 : 1] === h ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`).join("")}</select>`;
    const box = (k, f, l) => `<input type="checkbox" data-rule="${k}" data-k="${f}" aria-label="${k}: ${l}" ${S.rules[k][f] ? "checked" : ""} ${off}>`;
    const b = D.slack[sel].blocks;
    return `<section class="sec"><h2>Rules</h2>${off ? '<p class="why">Only the ops lead can change these.</p>' : ""}${table(["Severity", "Where", "Mention owner", "Ignore quiet hours"], ["P1", "P2", "P3"].map(k => `<tr><td>${sev(k)}</td><td><select data-rule="${k}" data-k="channel" aria-label="${k}: where" ${off}>${["#ops-alerts", "#automation-log", "digest"].map(c => `<option ${S.rules[k].channel === c ? "selected" : ""}>${c}</option>`).join("")}</select></td><td>${box(k, "mention_owner", "mention owner")}</td><td>${box(k, "ignore_quiet", "ignore quiet hours")}</td></tr>`), "mid")}
      <div class="quiet"><div>${hour("q0", "Quiet from")}</div><div>${hour("q1", "Until")}</div></div></section>
      <section class="sec"><h2>This week with these rules</h2>${table(["", "Incident", "Where", "When"], D.incidents.map(i => { const r = routeOf(i); return `<tr class="lnk" ${sel === i.id ? 'aria-current="true"' : ""}><td>${sev(i.severity)}</td><td><a class="t" href="#alerts/${i.id}">${esc(D.causes[i.cause][0])}</a><span class="sub">${esc(D.automations[i.automation].name)}</span></td><td>${esc(r.channel)}${r.mention ? `<span class="sub">@${esc(r.mention.split(" ")[0])}</span>` : ""}</td><td>${esc(r.when)}</td></tr>`; }))}</section>
      <section class="sec" id="message"><h2>Message for ${sel}</h2><div class="slack"><b>${esc(b[0].text.text)}</b>${esc(b[1].text.text.replace(/\*/g, ""))}</div></section>`;
  }

  function sources({ D, esc }) {
    const V = D.svc, w = V.webhooks;
    return `<section class="sec"><h2>This week</h2>${table(["Platform", ">By webhook", ">Found by polling", "Polls"], Object.keys(NAME).map(p => { const r = V.runs_by_platform[p] || { webhook: 0, poll: 0 }, q = V.polls.find(x => x.platform === p); return `<tr><td><b>${NAME[p]}</b></td><td class="r">${r.webhook}</td><td class="r">${r.poll}</td><td class="mono">${q ? esc(q.endpoint) : '<span class="mute">No run history to poll</span>'}</td></tr>`; }))}
      <p class="why">${w.received} deliveries accepted, ${w.duplicate} sent twice and stored once, ${V.refused} refused for a bad signature, ${V.malformed} unreadable.</p></section>
      <section class="sec"><h2>A failed run as it arrives</h2>${Object.keys(NAME).map(p => `<details><summary>${NAME[p]}</summary><pre tabindex="0">${esc(JSON.stringify(V.samples[p], null, 1))}</pre></details>`).join("")}</section>
      <section class="sec"><h2>Integrations</h2>${table(["Name", "Mode", "Needs"], V.integrations.map(i => `<tr><td><b>${esc(i.name)}</b></td><td>${i.mode === "mock" ? "Simulated" : esc(i.mode)}</td><td class="mono mute">${esc(i.env.join(" "))}</td></tr>`))}</section>`;
  }

  function access({ D, esc, clock }) {
    const V = D.svc, R = V.roles;
    return `<section class="sec"><h2>Roles</h2>${table(["", ...R.roles.map(esc)], Object.keys(R.actions).map(p => `<tr><td>${esc(PERM[p] || p)}</td>${R.actions[p].map(x => `<td>${x ? "Yes" : '<span class="mute">No</span>'}</td>`).join("")}</tr>`))}<p class="why">Nobody approves a replay they proposed. Owners approve, and set targets, only for their own automations.</p></section>
      <section class="sec"><h2>API keys</h2>${table(["Person", "Used for", "Created", "State"], V.keys.map(k => `<tr><td><b>${esc((V.users[k.user_id] || {}).name || k.user_id)}</b></td><td>${esc(k.label)}</td><td>${clock(k.created_at)}</td><td>${k.revoked_at ? "Revoked" : "Active"}</td></tr>`))}</section>
      <section class="sec"><h2>Service settings</h2>${table(["Setting", "Value", "Allowed"], Object.keys(V.settings).filter(k => k !== "rules").map(k => `<tr><td>${esc(SET[k] || k)}</td><td class="mono">${esc(V.settings[k].value)}</td><td class="mute">${esc(V.settings[k].allowed)}</td></tr>`))}</section>`;
  }

  function jobs({ D, esc, clock }) {
    const V = D.svc, c = V.job_counts;
    const rows = V.jobs.slice().sort((a, b) => (b.status === "dead") - (a.status === "dead") || (b.status === "queued") - (a.status === "queued") || b.id - a.id);
    return `<section class="sec"><div class="nums"><span><b>${c.done || 0}</b>done</span><span><b>${c.queued || 0}</b>waiting</span><span><b>${V.retried}</b>recovered on a retry</span><span><b class="${c.dead ? "bad" : ""}">${c.dead || 0}</b>failed</span></div></section>
      <section class="sec"><h2>Latest</h2>${table(["Job", "For", "State", ">Tries", "When"], rows.map(j => { const p = j.payload || {}; return `<tr><td>${esc(JOB[j.kind] || j.kind)}${j.last_error && j.status === "dead" ? `<span class="sub">${esc(j.last_error)}</span>` : ""}</td><td>${p.incident ? `<a href="#incident/${esc(p.incident)}">${esc(p.incident)}</a>` : esc(p.app || NAME[p.platform] || (V.events[p.event] ? V.events[p.event] : ""))}</td><td class="${j.status === "dead" ? "bad" : ""}">${{ dead: "Failed", queued: "Waiting", done: "Done", retry: "Retrying", dropped: "Dropped" }[j.status] || esc(j.status)}</td><td class="r">${j.attempts}</td><td class="nw">${clock(j.finished_at || j.run_after)}</td></tr>`; }))}</section>`;
  }

  function activity({ D, S, esc, when, clock, nameOf }) {
    const mine = D.incidents.flatMap(i => S.inc[i.id].log.map(e => ({ at: e.at, who: nameOf(e.who), id: i.id, what: e.what }))).concat(S.log.map(e => ({ ...e, who: nameOf(e.who) }))).sort((a, b) => a.at < b.at ? 1 : a.at > b.at ? -1 : 0);
    const cap = s => s[0].toUpperCase() + s.slice(1);
    return `<section class="sec"><h2>People</h2>${mine.length ? table(["When", "Who", "What", "Incident"], mine.map(e => `<tr><td class="nw">${when(e.at)}</td><td class="nw">${esc(e.who)}</td><td>${esc(cap(e.what))}</td><td>${e.id ? `<a href="#incident/${e.id}">${e.id}</a>` : ""}</td></tr>`)) : `<div class="empty"><b>Nothing yet</b>What people do to incidents shows up here.</div>`}</section>
      <section class="sec"><h2>System</h2>${table(["When", "What", "For"], D.svc.audit.map(a => `<tr><td class="nw">${clock(a.at)}</td><td class="mono">${esc(a.action)}</td><td class="mono mute">${esc(a.target || "")}</td></tr>`))}</section>`;
  }

  function checks({ D, esc }) {
    const s = D.score, row = (l, got, of, bad) => `<tr><td>${l}</td><td class="r"><b class="${bad ? "bad" : ""}">${got}</b>${of == null ? "" : ` of ${of}`}</td></tr>`;
    return `<section class="sec"><h2>Known faults, found again on every build</h2>${table(["Check", ">Result"], [row("Problems found", s.found, s.scenarios, s.found < s.scenarios), row("Failed runs caught", s.bad_found, s.bad_runs, s.bad_found < s.bad_runs), row("False alarms on healthy runs", s.false_alarms, null, s.false_alarms), row("Cause named right", s.changes.right, s.changes.cases, s.changes.right < s.changes.cases), row("Innocent changes blamed", s.changes.wrongly_blamed, null, s.changes.wrongly_blamed), row("Double writes after a replay", s.double_effects, null, s.double_effects), row("Most records touched when the fix didn't work", s.canary.most_touched, null, s.canary.most_touched > 1), row("Corrections suggested right", s.repair.right, s.repair.cases, s.repair.right < s.repair.cases)])}</section>
      <section class="sec"><h2>Sample drafts refused</h2>${s.rejected_ids.map(id => `<div class="sus"><h3><a href="#incident/${id}">${id}</a></h3><ul class="ev">${[...new Set(D.explanations[id].rejected)].map(r => `<li class="no">It ${esc(r)}</li>`).join("")}</ul></div>`).join("")}</section>`;
  }
  window.TripwireOps = { alerts, sources, access, jobs, activity, checks };
})();
