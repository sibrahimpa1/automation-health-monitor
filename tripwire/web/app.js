/* Tripwire: the on-call view of a company's Zaps, Make scenarios and n8n workflows. Workflow mirrors desk.py; gate() is tested against it. */
(function () {
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const KEY = "tripwire-v1", INC = Object.fromEntries(D.incidents.map(i => [i.id, i])), A = D.automations, USERS = Object.keys(D.people);
  const ctx = { blocking: D.blocking, automations: A, roles: D.roles, people: D.people };
  const VIEWS = [["wall", "Wall"], ["incidents", "Incidents"], ["connections", "Connections"], ["alerts", "Alerts"], ["log", "Log"], ["proof", "Proof"], ["sources", "Sources"], ["admin", "Admin"]];
  const fresh = () => ({ user: "theo", coach: true, conn: {}, outage: false, rules: JSON.parse(JSON.stringify(D.rules)), quiet: D.quiet.slice(), inc: Object.fromEntries(D.incidents.map(i => [i.id, { status: "open", fix_verified: false, proposed_by: null, approved_by: null, failed: 0, notify: false, planned: false, done: {}, log: [] }])) });
  let S = fresh(), filter = "open", running = new Set(), palIdx = 0;
  try { const raw = localStorage.getItem(KEY); if (raw) { const o = JSON.parse(raw); if (D.incidents.every(i => o.inc[i.id])) S = o; } } catch (e) { }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) { } };
  const money = c => "$" + Math.round((c || 0) / 100).toLocaleString("en-US");
  const when = s => { const d = new Date(s.slice(0, 16) + ":00Z"); return d.toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" }) + " " + s.slice(11, 16); };
  const firstName = u => D.people[u][0].split(" ")[0];
  const count = i => i.runs.length || (i.missed || []).length;
  const planOf = id => { const s = S.inc[id]; return s.planned ? D.plans[id][s.notify ? "notify" : "quiet"] : null; };
  const gateOf = id => window.gate(S.inc[id], INC[id], planOf(id), S.user, ctx);
  const isOpen = id => !["resolved", "closed"].includes(S.inc[id].status);
  const open = () => D.incidents.filter(i => isOpen(i.id));
  const brokenApp = i => D.blocking.includes(i.cause) && i.ongoing && !S.inc[i.id].fix_verified && !S.conn[i.app];
  const isSilent = i => D.silent.includes(i.cause);
  function toast(m, bad) { const t = document.createElement("div"); t.className = "toast" + (bad ? " bad" : ""); t.textContent = m; $("#toasts").append(t); setTimeout(() => t.remove(), bad ? 4600 : 2800); }
  function log(id, what) { S.inc[id].log.push({ who: S.user, what, at: new Date().toISOString().slice(11, 16) }); }
  const stLabel = { open: "Open", acknowledged: "Acknowledged", planned: "Plan proposed", approved: "Approved", replayed: "Replayed", resolved: "Resolved", closed: "Closed" };
  const stTag = id => { const s = S.inc[id].status; return `<span class="tag ${s === "open" ? "on" : ["resolved", "closed"].includes(s) ? "done" : "work"}">${stLabel[s]}</span>`; };
  const autoState = aid => { const incs = D.health[aid].incidents.filter(isOpen).map(x => INC[x]); return incs.some(i => i.ongoing && i.severity !== "P3") ? "down" : incs.length ? "degraded" : "healthy"; };

  /* ---------- wall ---------- */
  function cells(aid) {
    const h = D.health[aid], fixed = new Set(D.health[aid].incidents.filter(x => !isOpen(x)));
    const max = Math.max(1, ...h.buckets.map(b => b[0] + b[1]));
    const days = ["Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon"], slots = ["00–06", "06–12", "12–18", "18–24"];
    return `<div class="cells">${h.buckets.map(([ok, bad], k) => {
      const tot = ok + bad, allFixed = h.incidents.length && h.incidents.every(x => fixed.has(x));
      const col = !tot ? "" : bad ? (allFixed ? "var(--cy)" : "var(--bad)") : "var(--ok)";
      const op = !tot ? 1 : bad ? Math.max(.55, bad / tot) : .22 + .6 * ok / max;
      return `<i style="${col ? `background:${col};opacity:${op.toFixed(2)}` : ""}" data-tip="${days[Math.floor(k / 4)]} ${slots[k % 4]}: ${ok} ok${bad ? `, ${bad} failed` : ""}"></i>`;
    }).join("")}</div>`;
  }
  function incRow(i) {
    return `<a class="inc" href="#incident/${i.id}"><span class="sev ${i.severity}">${i.severity}</span><span class="t">${esc(D.causes[i.cause][0])}</span><span>${isSilent(i) ? '<span class="tag silent">SILENT</span> ' : ""}${stTag(i.id)}</span><span class="s">${esc(A[i.automation].name)} · ${count(i)} ${i.cause === "missed_schedule" ? "missed" : "runs"}${i.value_cents ? " · " + money(i.value_cents) : ""}${i.ongoing ? " · ongoing" : ""}</span></a>`;
  }
  function wall() {
    const o = open(), down = Object.keys(A).filter(a => autoState(a) === "down").length, lost = o.reduce((n, i) => n + (i.cause === "duplicate" ? 0 : count(i)), 0), value = o.reduce((n, i) => n + (i.cause === "duplicate" ? 0 : i.value_cents), 0), silent = o.filter(isSilent).length;
    const headline = !o.length ? "All clear. Every failed run is recovered." : down ? `${down} automation${down > 1 ? "s are" : " is"} broken right now${silent ? `, ${silent} without a single error` : ""}.` : "Nothing is down, but some runs still need recovering.";
    const order = Object.keys(A).sort((x, y) => ({ down: 0, degraded: 1, healthy: 2 }[autoState(x)] - { down: 0, degraded: 1, healthy: 2 }[autoState(y)]) || x.localeCompare(y));
    return (S.coach ? `<div class="coach"><span><b>Start here:</b> open a <a href="#incident/${D.incidents.find(i => i.cause === "partial_send").id}">failure after an email went out</a>, plan the replay, and see why nobody gets that email twice. Press <kbd class="m">⌘K</kbd> to jump anywhere.</span><button class="btn" data-coach>Got it</button></div>` : "") +
      `<div class="hero"><div><h1>${esc(headline)}</h1><p>Every Zap, Make scenario and n8n workflow at Brightwell Agency, last 7 days. Each cell is six hours.</p></div><div class="tally"><div><b class="${down ? "bad" : "ok"}">${down}</b><span>down</span></div><div><b>${o.length}</b><span>open incidents</span></div><div><b class="${lost ? "warn" : "ok"}">${lost}</b><span>runs to recover</span></div><div><b>${money(value)}</b><span>value at risk</span></div></div></div>
      <div class="wall"><section class="panel" aria-label="Automations"><div class="days"><div></div><div>AUTOMATION</div><div>${["TUE", "WED", "THU", "FRI", "SAT", "SUN", "MON"].map(d => `<span>${d}</span>`).join("")}</div><div class="r hs">RUNS</div><div class="r">FAILED</div></div>
      ${order.map(a => { const h = D.health[a], st = autoState(a); return `<a class="strip" href="#automation/${a}"><span class="lamp ${st}" title="${st}"></span><span class="nm">${esc(A[a].name)}<small>${A[a].platform} · ${esc(firstName(A[a].owner))}</small></span>${cells(a)}<span class="m small r dim hs">${h.runs}</span><span class="m small r ${h.failed && st !== "healthy" ? "bad" : "mute"}">${h.failed || "–"}</span></a>`; }).join("")}</section>
      <section class="panel"><div class="ph"><span>Needs you</span><a href="#incidents">all ${D.incidents.length}</a></div>${o.slice(0, 8).map(incRow).join("") || '<div class="empty">Nothing open.</div>'}</section></div>`;
  }

  /* ---------- incidents ---------- */
  function incidents() {
    const list = D.incidents.filter(i => filter === "all" || (filter === "open" ? isOpen(i.id) : filter === "silent" ? isSilent(i) : filter === "mine" ? isOpen(i.id) && A[i.automation].owner === S.user : !isOpen(i.id)));
    const chip = (k, l) => `<button class="chip ${filter === k ? "on" : ""}" data-filter="${k}">${l}</button>`;
    return `<div class="hero"><div><h1>Incidents</h1><p>${D.score.runs.toLocaleString("en-US")} runs this week, grouped by automation, step and cause. <span class="mute">J / K to move, Enter to open.</span></p></div></div><div class="tools">${chip("open", "Open")}${chip("mine", "My automations")}${chip("silent", "Silent")}${chip("done", "Resolved")}${chip("all", "All")}</div>
    <section class="panel"><table class="t"><thead><tr><th>Sev</th><th>Problem</th><th class="hide-s">Automation</th><th class="hide-s">Owner</th><th class="r">Runs</th><th class="r hide-s">Value</th><th class="hide-s">Since</th><th>State</th></tr></thead><tbody>
    ${list.map(i => `<tr class="go" data-go="incident/${i.id}" tabindex="0"><td><span class="sev ${i.severity}">${i.severity}</span></td><td><b>${esc(D.causes[i.cause][0])}</b> ${isSilent(i) ? '<span class="tag silent">SILENT</span>' : ""}<div class="small mute m">${i.id} · step ${i.step + 1} ${esc(i.app)}</div></td><td class="hide-s">${esc(A[i.automation].name)}</td><td class="hide-s">${esc(firstName(A[i.automation].owner))}</td><td class="r m">${count(i)}</td><td class="r m hide-s">${i.value_cents ? money(i.value_cents) : "–"}</td><td class="m small hide-s">${when(i.first)}${i.ongoing ? ' <span class="bad">●</span>' : ""}</td><td>${stTag(i.id)}</td></tr>`).join("") || '<tr><td colspan="8" class="empty">Nothing here.</td></tr>'}</tbody></table></section>`;
  }

  /* ---------- one incident ---------- */
  function trace(i) {
    const steps = A[i.automation].steps, sil = isSilent(i);
    return `<div class="trace">${steps.map((s, k) => {
      const hit = k === i.step, cls = hit ? (sil ? "sil" : "fail") : k > i.step && !["silent_blank"].includes(i.cause) ? "after" : "";
      const lab = hit ? (i.error ? `${i.error.http || "timeout"} error` : i.cause === "silent_blank" ? `blank: ${i.field}` : i.cause === "missed_schedule" ? "never started" : "stops every run") : k > i.step && cls ? "didn't run" : s.effect === "send" ? "sent" : "ok";
      return `${k ? '<span class="arrow">→</span>' : ""}<div class="node ${cls}"><span class="n">STEP ${k + 1}${s.effect === "send" ? " · SENDS" : ""}</span><b>${esc(s.app)}</b><span>${esc(s.action)}</span><em>${esc(lab)}</em></div>`;
    }).join("")}</div>`;
  }
  function cellFor(item, k, inc, st) {
    const done = st.done[item.run], step = A[inc.automation].steps[k];
    const sk = item.skip.find(x => x.step === k);
    if (item.mode === "dead_letter") return k === inc.step ? '<span class="c dead">fix</span>' : '<span class="c"></span>';
    if (item.mode === "noop") return '<span class="c">has</span>';
    if (sk) return sk.why === "already sent" ? '<span class="c sent">sent</span>' : sk.why.startsWith("notification") ? '<span class="c held">held</span>' : '<span class="c">done</span>';
    if (item.do.includes(k)) {
      if (step.effect === "read") return '<span class="c">read</span>';
      if (done === "failed") return '<span class="c fail">fail</span>';
      if (done) return `<span class="c done">${done === "found, already there" && k === inc.step ? "found" : "✓"}</span>`;
      if (item.check_first && k === inc.step) return '<span class="c do">check</span>';
      return item.sends.includes(k) ? '<span class="c send">send</span>' : '<span class="c do">run</span>';
    }
    return '<span class="c"></span>';
  }
  function matrix(i, p) {
    const st = S.inc[i.id], steps = A[i.automation].steps;
    return `<div class="sums"><div><b>${p.replay}</b><span>to replay</span></div><div><b class="${p.sends ? "warn" : ""}">${p.sends}</b><span>messages it will send</span></div><div><b>${p.already_sent}</b><span>already sent, skipped</span></div><div><b>${p.held_sends}</b><span>notifications held</span></div><div><b>${p.dead_letters + p.noop}</b><span>${p.dead_letters ? "need a fixed record" : "nothing to do"}</span></div></div>
    <div class="matrix"><table><thead><tr><th>Run</th>${steps.map((s, k) => `<th title="${esc(s.action)}">${k + 1} ${esc(s.app.split(" ")[0])}</th>`).join("")}<th class="hide-s">Result</th></tr></thead><tbody>${p.items.map(x => `<tr class="${x.run.startsWith("R-") ? "rw" : ""}" ${x.run.startsWith("R-") ? `data-go="run/${x.run}"` : ""}><td>${esc(x.run.replace("backfill:", ""))} <span class="mute">${when(x.at).slice(0, 3)}</span></td>${steps.map((_, k) => `<td>${cellFor(x, k, i, st)}</td>`).join("")}<td class="small hide-s ${st.done[x.run] === "failed" ? "bad" : "ok"}">${esc(st.done[x.run] || "")}</td></tr>`).join("")}</tbody></table></div>
    <div class="legend"><span><i class="c do"></i>will run</span><span><i class="c send"></i>will send</span><span><i class="c sent"></i>already sent, skipped</span><span><i class="c held"></i>notification held</span><span><i class="c"></i>already done</span><span><i class="c done"></i>recovered</span>${p.batch < 20 ? `<span class="warn">paced: ${p.batch} every ${p.delay_s}s</span>` : ""}</div>`;
  }
  const denied = w => w ? `<div class="deny">${esc(w)}</div>` : "";
  function runbook(i) {
    const id = i.id, st = S.inc[id], g = gateOf(id), p = planOf(id), needsFix = D.blocking.includes(i.cause), s = st.status, busy = running.has(id);
    const rank = { open: 0, acknowledged: 1, planned: 2, approved: 3, replayed: 4, resolved: 5, closed: 5 }[s];
    const fixDone = !needsFix || st.fix_verified;
    const stage = rank === 0 ? "ack" : !fixDone ? "fix" : rank <= 1 ? "plan" : p && p.risky && !st.approved_by ? "approve" : (rank < 4 || st.failed) ? "run" : rank === 4 ? "close" : "end";
    const li = (key, n, title, body, isDone) => `<li data-n="${n}" class="${stage === key ? "now" : isDone ? "done" : ""}"><b>${title}</b>${stage === key ? body : ""}</li>`;
    return `<section class="panel sticky"><div class="ph"><span>Runbook</span>${stTag(id)}</div><ol class="book">
    ${li("ack", 1, "Acknowledge", `<p>Tell the team someone has this.</p><button class="btn go" data-a="ack">Acknowledge</button>`, rank > 0)}
    ${needsFix ? li("fix", 2, "Fix the cause and test it", `<p>${esc(D.explanations[id].fix)}</p><input class="field" id="fixnote" placeholder="What did you change?" aria-label="What did you change?"><button class="btn go" data-a="verify">Run connection test</button>`, st.fix_verified) : ""}
    ${li("plan", needsFix ? 3 : 2, "Plan the replay", `<p>Each run gets its own plan. Steps that already happened are skipped.</p><label class="chk"><input type="checkbox" id="notify" ${st.notify ? "checked" : ""}><span>Also send the notifications these runs never sent. Off by default: they're old news.</span></label><button class="btn go" data-a="plan" ${g.plan ? "disabled" : ""}>Propose plan</button>${denied(g.plan)}`, rank >= 2)}
    ${p && !p.risky ? "" : li("approve", needsFix ? 4 : 3, "Get it approved", `<p>${p && p.sends ? `This plan sends ${p.sends} message${p.sends > 1 ? "s" : ""}.` : "High-value or large replay."} Proposed by ${esc(st.proposed_by ? firstName(st.proposed_by) : "")}.</p><button class="btn go" data-a="approve" ${g.approve ? "disabled" : ""}>Approve plan</button>${denied(g.approve)}`, !!st.approved_by)}
    ${li("run", needsFix ? 5 : 4, st.failed ? "Retry the failed runs" : "Replay", `<p>${p ? (p.replay ? `${p.replay} runs, ${p.batch} at a time. Each write carries an idempotency key.` : "Nothing to replay.") : ""}</p><label class="chk"><input type="checkbox" id="outage" ${S.outage ? "checked" : ""}><span>Simulate ${esc(i.app)} going down mid-replay</span></label><button class="btn go" data-a="run" ${g.run || busy ? "disabled" : ""}>${busy ? "Replaying…" : st.failed ? "Retry" : "Start replay"}</button>${denied(g.run)}`, rank >= 4 && !st.failed)}
    ${li("close", needsFix ? 6 : 5, "Close it out", `<p>${p && p.dead_letters ? `${p.dead_letters} records need correcting at the source.` : "Anything left to note?"}</p><input class="field" id="closenote" placeholder="Why is this done?" aria-label="Why is this done?"><button class="btn" data-a="close">Close incident</button>`, rank === 5)}
    </ol>${stage !== "close" && !["resolved", "closed"].includes(s) ? `<div style="padding:0 12px 10px"><button class="chip" data-a="dismiss">Close without replay…</button></div>` : ""}<div class="ph" style="border-top:1px solid var(--line2)"><span>History</span></div><div class="log">${st.log.map(e => `<div><span class="mute">${esc(e.at)}</span> <b>${esc(firstName(e.who))}</b> ${esc(e.what)}</div>`).join("") || '<span class="mute">Nobody has touched this yet.</span>'}</div></section>`;
  }
  function incident(id) {
    const i = INC[id]; if (!i) return `<div class="empty">No such incident.</div>`;
    const e = D.explanations[id], st = S.inc[id], p = planOf(id) || null, preview = p || D.plans[id][st.notify ? "notify" : "quiet"], l = D.incidents, k = l.indexOf(i);
    return `<div class="crumb"><a href="#incidents">Incidents</a> / ${id} ${k > 0 ? `· <a href="#incident/${l[k - 1].id}">← prev</a>` : ""} ${k < l.length - 1 ? `· <a href="#incident/${l[k + 1].id}">next →</a>` : ""}</div>
    <div class="ihead"><span class="sev ${i.severity}">${i.severity}</span><h1>${esc(i.title)}</h1>${isSilent(i) ? '<span class="tag silent">SILENT: no error raised</span>' : ""}${i.ongoing && isOpen(id) ? '<span class="tag on">ONGOING</span>' : ""}</div>
    <div class="facts"><span><b>${count(i)}</b> ${i.cause === "missed_schedule" ? "missed runs" : esc(A[i.automation].object) + " runs"}</span>${i.value_cents ? `<span><b>${money(i.value_cents)}</b> affected</span>` : ""}<span>since <b>${when(i.first)}</b></span><span>last <b>${when(i.last)}</b></span><span>${esc(A[i.automation].platform)} · owner <b>${esc(D.people[A[i.automation].owner][0])}</b></span><span>alert: ${esc(D.routes[id].channel)}, ${esc(D.routes[id].when)}</span></div>
    <div class="layout"><div class="stack"><section class="panel"><div class="ph"><span>Where it broke</span><a href="#automation/${i.automation}">automation</a></div>${trace(i)}</section>
    <section class="panel"><div class="ph"><span>What happened</span><span class="tag ${e.source === "code" ? "" : "work"}">${e.source === "code" ? "written by code" : "model, checked"}</span></div><dl class="pb why" style="margin:0"><dt>What</dt><dd>${esc(e.what)}</dd><dt>Why</dt><dd>${esc(e.why)}</dd><dt>Fix</dt><dd>${esc(e.fix)}</dd>${i.error ? `<div class="errline">${i.error.http ? `HTTP ${i.error.http}: ` : ""}${esc(i.error.message)}</div>` : ""}${e.rejected.length ? `<div class="reject"><b>The model's draft was rejected:</b> it ${esc(e.rejected.join("; "))}.</div>` : ""}</dl></section>
    <section class="panel"><div class="ph"><span>${p ? "Replay plan" : "Replay preview"}</span><span class="mute">${p ? "" : "not proposed yet"}</span></div>${matrix(i, preview)}</section></div>${runbook(i)}</div>`;
  }
  async function act(a) {
    const id = location.hash.split("/")[1], st = S.inc[id], i = INC[id], g = gateOf(id);
    if (a === "dismiss") return openClose(id);
    if (a !== "close" && g[a]) return toast(g[a], true);
    if (a === "ack") { st.status = "acknowledged"; log(id, "acknowledged"); }
    if (a === "verify") {
      const note = $("#fixnote").value.trim(); if (!note) return toast("Say what you changed.", true);
      S.conn[i.app] = true; st.fix_verified = true; if (st.status === "open") st.status = "acknowledged"; log(id, `fix verified: ${note}`); toast(`${i.app} passed the connection test.`);
    }
    if (a === "plan") { st.notify = $("#notify").checked; st.planned = true; st.status = "planned"; st.proposed_by = S.user; st.approved_by = null; const p = planOf(id); log(id, `proposed a replay of ${p.replay} runs${st.notify ? " with notifications" : ""}`); }
    if (a === "approve") { st.status = "approved"; st.approved_by = S.user; log(id, "approved the plan"); toast("Plan approved."); }
    if (a === "close") { const r = $("#closenote").value.trim(); if (!r) return toast("Say why you're closing it.", true); st.status = "closed"; log(id, `closed: ${r}`); toast(`${id} closed.`); }
    if (a === "run") return replay(id);
    save(); render();
  }
  function openClose(id) {
    $("#palette").innerHTML = `<div class="bg"><form class="box" style="padding:14px"><b>Close ${id} without replaying</b><p class="small dim">The failed runs stay unrecovered. Say why.</p><input class="field" style="border:1px solid var(--line);padding:6px 8px;font:13px var(--sans)" id="dismissnote" placeholder="Reason"><div style="display:flex;gap:6px;justify-content:flex-end;margin-top:6px"><button type="button" class="btn" data-pal-close>Cancel</button><button class="btn go">Close incident</button></div></form></div>`;
    $("#dismissnote").focus();
    $("#palette form").onsubmit = e => { e.preventDefault(); const r = $("#dismissnote").value.trim(); if (!r) return toast("Say why you're closing it.", true); S.inc[id].status = "closed"; log(id, `closed without replay: ${r}`); $("#palette").innerHTML = ""; save(); render(); };
  }
  async function replay(id) {
    const st = S.inc[id], p = planOf(id), res = D.outcomes[id][st.notify ? "notify" : "quiet"], outage = S.outage;
    S.outage = false; running.add(id); render();
    const cut = outage ? Math.ceil(p.items.length / 2) : Infinity;
    for (let k = 0; k < p.items.length; k++) {
      const run = p.items[k].run; if (st.done[run] && st.done[run] !== "failed") continue;
      st.done[run] = k >= cut ? "failed" : res[k].result;
      if (location.hash.endsWith(id)) { render(); await new Promise(r => setTimeout(r, Math.min(70, 900 / p.items.length))); }
    }
    running.delete(id);
    const v = Object.values(st.done), rec = v.filter(x => x === "recovered").length, al = v.filter(x => x === "found, already there").length, fail = v.filter(x => x === "failed").length, dead = v.filter(x => x === "needs a corrected record").length;
    st.failed = fail; st.status = !fail && !dead ? "resolved" : "replayed";
    log(id, `replayed: ${rec} recovered, ${al} already there, ${fail} failed, ${dead} need a corrected record`);
    toast(fail ? `${fail} runs failed. Retry when ${INC[id].app} is back; finished runs won't repeat.` : `Replay finished: ${rec} recovered.`, !!fail);
    save(); render();
  }

  /* ---------- automation and run ---------- */
  function automation(aid) {
    const a = A[aid]; if (!a) return `<div class="empty">No such automation.</div>`;
    const h = D.health[aid], incs = h.incidents.map(x => INC[x]), failed = incs.flatMap(i => i.runs).slice(-12).reverse(), rows = [...D.recent[aid] || [], ...failed].map(r => D.runs[r]).sort((x, y) => y.at.localeCompare(x.at)).slice(0, 16);
    return `<div class="crumb"><a href="#wall">Wall</a> / ${aid}</div><div class="ihead"><span class="lamp ${autoState(aid)}"></span><h1>${esc(a.name)}</h1><span class="tag">${a.platform}</span></div><div class="facts"><span>owner <b>${esc(D.people[a.owner][0])}</b></span><span><b>${h.runs}</b> runs this week</span><span><b>${a.schedule ? "daily " + a.schedule : "~" + a.per_day + " a day"}</b></span></div>
    <div class="stack"><section class="panel"><div class="ph"><span>Steps</span></div><div class="trace">${a.steps.map((s, k) => `${k ? '<span class="arrow">→</span>' : ""}<div class="node"><span class="n">STEP ${k + 1}</span><b>${esc(s.app)}</b><span>${esc(s.action)}</span><em style="color:${s.effect === "send" ? "var(--warn)" : s.effect === "write" ? "var(--cy)" : "var(--mute)"}">${s.effect === "send" ? "can't be unsent" : s.effect === "write" ? "safe to repeat" : "read only"}</em></div>`).join("")}</div></section>
    <section class="panel pb">${cells(aid)}</section><div class="two"><section class="panel"><div class="ph"><span>Incidents</span></div>${incs.map(incRow).join("") || '<div class="empty">None this week.</div>'}</section>
    <section class="panel"><div class="ph"><span>Recent runs</span></div><table class="t"><tbody>${rows.map(r => `<tr class="go" data-go="run/${r.id}"><td class="m small">${r.id}</td><td class="m small">${when(r.at)}</td><td><span class="tag ${r.status === "success" ? "done" : r.status === "error" ? "on" : "silent"}">${r.status}</span></td></tr>`).join("")}</tbody></table></section></div></div>`;
  }
  function runView(id) {
    const r = D.runs[id]; if (!r) return `<div class="empty">This run isn't in the demo's sample.</div>`;
    const inc = D.incidents.find(i => i.runs.includes(id));
    return `<div class="crumb"><a href="#automation/${r.automation}">${esc(A[r.automation].name)}</a> / ${id}${inc ? ` · <a href="#incident/${inc.id}">${inc.id}</a>` : ""}</div><div class="ihead"><h1>${id}</h1><span class="tag ${r.status === "success" ? "done" : r.status === "error" ? "on" : "silent"}">${r.status}</span></div><div class="facts"><span>${when(r.at)}</span><span>trigger <b>${esc(r.trigger)}</b></span><span>${r.platform}</span></div>
    <div class="stack">${r.steps.map((s, k) => `<section class="panel"><div class="ph"><span>Step ${k + 1} · ${esc(s.app)} · ${esc(s.action)}</span><span class="tag ${s.status === "ok" ? "done" : s.status === "error" ? "on" : ""}">${s.status}${s.ms ? " · " + s.ms + "ms" : ""}</span></div><div class="pb">${s.error ? `<div class="errline" style="margin:0 0 6px">${s.error.http ? "HTTP " + s.error.http + ": " : ""}${esc(s.error.message)}</div>` : ""}<div class="two"><div><span class="small mute">Input</span><pre>${esc(JSON.stringify(s.input, null, 1))}</pre></div><div><span class="small mute">Output</span><pre>${esc(JSON.stringify(s.output, null, 1))}</pre></div></div></div></section>`).join("")}</div>`;
  }

  /* ---------- connections, alerts, log, proof ---------- */
  function connections() {
    const apps = {};
    for (const a of Object.values(A)) for (const s of a.steps) (apps[s.app] = apps[s.app] || new Set()).add(a.id);
    const rows = Object.keys(apps).sort().map(app => { const bad = D.incidents.filter(i => i.app === app && brokenApp(i)); return { app, used: [...apps[app]], bad }; }).sort((x, y) => y.bad.length - x.bad.length || x.app.localeCompare(y.app));
    return `<div class="hero"><div><h1>Connections</h1><p>The accounts your automations log in with. Expired logins are the most common reason a Zap stops. In production this tests each one on a schedule.</p></div></div><section class="panel"><table class="t"><thead><tr><th>App</th><th>Status</th><th class="hide-s">Used by</th><th></th></tr></thead><tbody>${rows.map(r => `<tr><td><b>${esc(r.app)}</b></td><td>${r.bad.length ? `<span class="tag on">Needs attention</span> <span class="small dim">${esc(D.causes[r.bad[0].cause][0])}</span>` : '<span class="tag done">Healthy</span>'}</td><td class="small dim hide-s">${r.used.map(a => `<a href="#automation/${a}">${a}</a>`).join(" ")}</td><td class="r">${r.bad.length ? `<a class="small" href="#incident/${r.bad[0].id}">Fix in ${r.bad[0].id}</a>` : ""}</td></tr>`).join("")}</tbody></table></section>`;
  }
  const inQuiet = h => { const [a, b] = S.quiet; return a > b ? h >= a || h < b : a <= h && h < b; };
  const routeOf = i => { const r = S.rules[i.severity], held = r.channel !== "digest" && inQuiet(+i.first.slice(11, 13)) && !r.ignore_quiet; return { channel: r.channel, mention: r.mention_owner ? D.people[A[i.automation].owner][0] : null, when: r.channel === "digest" ? "morning digest" : held ? `held until ${S.quiet[1]}:00` : "right away" }; };
  function alerts() {
    const sel = location.hash.split("/")[1] || D.incidents[0].id, s = D.slack[sel].blocks;
    return `<div class="hero"><div><h1>Alerts</h1><p>One alert per incident, not one per failed run. Quiet hours hold anything that can wait. Change a rule and the routing below updates.</p></div></div><div class="two"><div class="stack"><section class="panel"><div class="ph"><span>Rules</span></div><table class="t"><thead><tr><th>Severity</th><th>Where</th><th>Tag owner</th><th>Ignore quiet hours</th></tr></thead><tbody>${["P1", "P2", "P3"].map(k => { const r = S.rules[k]; return `<tr><td><span class="sev ${k}">${k}</span></td><td><select data-rule="${k}" data-k="channel" aria-label="${k} channel">${["#ops-alerts", "#on-call", "digest"].map(c => `<option ${c === r.channel ? "selected" : ""}>${c}</option>`).join("")}</select></td><td><input type="checkbox" data-rule="${k}" data-k="mention_owner" ${r.mention_owner ? "checked" : ""} aria-label="${k} tag owner"></td><td><input type="checkbox" data-rule="${k}" data-k="ignore_quiet" ${r.ignore_quiet ? "checked" : ""} aria-label="${k} ignore quiet hours"></td></tr>`; }).join("")}</tbody></table><div class="pb small">Quiet hours from <select data-quiet="0">${[18, 19, 20, 21, 22].map(h => `<option ${h === S.quiet[0] ? "selected" : ""}>${h}</option>`).join("")}</select> to <select data-quiet="1">${[6, 7, 8, 9].map(h => `<option ${h === S.quiet[1] ? "selected" : ""}>${h}</option>`).join("")}</select></div></section>
    <section class="panel"><div class="ph"><span>Slack preview · dry run</span><span class="mute">${sel}</span></div><div class="pb"><div class="slack"><b>${esc(s[0].text.text)}</b>\n${esc(s[1].text.text.replace(/\*/g, ""))}</div></div></section></div>
    <section class="panel"><div class="ph"><span>This week's alerts</span></div><table class="t"><tbody>${D.incidents.map(i => { const r = routeOf(i); return `<tr class="go" data-go="alerts/${i.id}"><td><span class="sev ${i.severity}">${i.severity}</span></td><td>${esc(A[i.automation].name)}<div class="small mute">${esc(D.causes[i.cause][0])}</div></td><td class="m small">${esc(r.channel)}${r.mention ? `<div class="mute">@${esc(r.mention.split(" ")[0])}</div>` : ""}</td><td class="small dim">${esc(r.when)}</td></tr>`; }).join("")}</tbody></table></section></div>`;
  }
  function logView() {
    const rows = D.incidents.flatMap(i => S.inc[i.id].log.map(e => ({ ...e, id: i.id }))).reverse();
    return `<div class="hero"><div><h1>Log</h1><p>Every human action on an incident: who, what and why.</p></div></div><section class="panel">${rows.length ? `<table class="t"><thead><tr><th>Time</th><th>Who</th><th>Incident</th><th>Action</th></tr></thead><tbody>${rows.map(e => `<tr class="go" data-go="incident/${e.id}"><td class="m small">${esc(e.at)}</td><td>${esc(D.people[e.who][0])}</td><td class="m small">${e.id}</td><td>${esc(e.what)}</td></tr>`).join("")}</tbody></table>` : `<div class="empty">Nothing yet. <a href="#incident/${D.incidents[0].id}">Pick up the first incident</a>.</div>`}</section>`;
  }
  function proof() {
    const s = D.score;
    return `<div class="hero"><div><h1>Proof</h1><p>The synthetic week has known faults. Every build replays it and scores what the monitor found against them.</p></div></div><div class="figs"><div><b>${s.found}/${s.scenarios}</b><span>planted problems found</span></div><div><b>${s.silent_found}/${s.silent}</b><span>silent failures found</span></div><div><b>${s.bad_found}/${s.bad_runs}</b><span>bad runs caught</span></div><div><b>${s.false_alarms}</b><span>false alarms in ${s.healthy_runs} healthy runs</span></div><div><b>${s.double_effects}</b><span>actions done twice when every replay is run twice</span></div></div>
    <section class="panel"><table class="t"><thead><tr><th>Planted fault</th><th>Automation</th><th class="r">Bad runs</th><th class="r">Matched</th><th class="r">Extra</th><th>Found as</th></tr></thead><tbody>${s.rows.map(r => `<tr class="go" data-go="incident/${r.incident}"><td><b>${esc(D.causes[r.cause][0])}</b> ${r.silent ? '<span class="tag silent">SILENT</span>' : ""}</td><td class="dim">${esc(A[r.automation].name)}</td><td class="r m">${r.true_runs || "3 days"}</td><td class="r m">${r.true_runs ? r.matched : "3 days"}</td><td class="r m">${r.extra}</td><td class="m small ok">✓ ${r.incident}</td></tr>`).join("")}</tbody></table></section><p class="small dim">The model explained ${s.explanations} incidents. Code rejected ${s.rejected} of those explanations for naming a wrong step, app or field, and wrote them itself: ${s.rejected_ids.map(x => `<a href="#incident/${x}">${x}</a>`).join(", ")}.</p>`;
  }

  /* ---------- shell ---------- */
  function dock(v) {
    const n = open().length;
    $("#dock").innerHTML = `<span class="brand">TRIPWIRE</span>${VIEWS.map(([k, l], i) => `<a href="#${k}" class="${v === k || (v === "incident" && k === "incidents") || ((v === "automation" || v === "run") && k === "wall") ? "on" : ""}"><kbd>${i + 1}</kbd>${l}${k === "incidents" && n ? ` <span class="bad">${n}</span>` : ""}</a>`).join("")}<span class="sp"></span><button data-pal>⌘K search</button><select id="who" aria-label="Working as">${USERS.map(u => `<option value="${u}" ${u === S.user ? "selected" : ""}>${esc(D.people[u][0])} · ${esc(D.people[u][1])}</option>`).join("")}</select><button data-theme title="Light or dark">◐</button><button data-reset title="Reset the demo">reset</button>`;
  }
  let last = "";
  function render() {
    const h = decodeURIComponent(location.hash.slice(1) || "wall"), [v, arg] = h.split("/");
    const keep = last === h ? [window.scrollY, ($(".matrix") || {}).scrollTop || 0] : null;
    const note = $("#fixnote") ? $("#fixnote").value : "", cl = $("#closenote") ? $("#closenote").value : "";
    $("#main").innerHTML = ({ wall, incidents, connections, alerts, log: logView, proof, sources: () => TripwireOps.sources(D), admin: () => TripwireOps.admin(D), incident: () => incident(arg), automation: () => automation(arg), run: () => runView(arg) }[v] || wall)();
    dock(v);
    if ($("#fixnote") && last === h) $("#fixnote").value = note;
    if ($("#closenote") && last === h) $("#closenote").value = cl;
    if (keep) { window.scrollTo(0, keep[0]); if ($(".matrix")) $(".matrix").scrollTop = keep[1]; } else window.scrollTo(0, 0);
    last = h; $("#tip").style.display = "none"; document.title = v === "incident" ? `${arg} · Tripwire` : "Tripwire: automation monitor";
  }
  function paletteItems(q) {
    const items = [...VIEWS.map(([k, l]) => ({ h: k, t: l, s: "view" })), ...D.incidents.map(i => ({ h: "incident/" + i.id, t: `${D.causes[i.cause][0]}: ${A[i.automation].name}`, s: i.id })), ...Object.values(A).map(a => ({ h: "automation/" + a.id, t: a.name, s: a.platform }))];
    q = q.toLowerCase(); return items.filter(x => (x.t + " " + x.s).toLowerCase().includes(q)).slice(0, 12);
  }
  function palette() {
    $("#palette").innerHTML = `<div class="bg"><div class="box"><input id="palq" placeholder="Jump to an incident, automation or view" aria-label="Search"><div class="res"></div></div></div>`;
    palIdx = 0; const draw = () => { const r = paletteItems($("#palq").value); palIdx = Math.min(palIdx, Math.max(0, r.length - 1)); $("#palette .res").innerHTML = r.map((x, k) => `<a href="#${x.h}" class="${k === palIdx ? "sel" : ""}">${esc(x.t)}<span>${esc(x.s)}</span></a>`).join("") || '<div class="empty">No matches.</div>'; };
    const q = $("#palq"); q.oninput = () => { palIdx = 0; draw(); }; q.onkeydown = e => { const r = paletteItems(q.value); if (e.key === "ArrowDown") { e.preventDefault(); palIdx = Math.min(palIdx + 1, r.length - 1); draw(); } if (e.key === "ArrowUp") { e.preventDefault(); palIdx = Math.max(palIdx - 1, 0); draw(); } if (e.key === "Enter" && r[palIdx]) { location.hash = r[palIdx].h; $("#palette").innerHTML = ""; } };
    draw(); q.focus();
  }
  document.addEventListener("click", e => {
    const t = e.target;
    if (t.closest("#palette .res a")) { $("#palette").innerHTML = ""; return; }
    if (t.matches && t.matches("#palette .bg") || t.closest("[data-pal-close]")) { $("#palette").innerHTML = ""; return; }
    const b = t.closest("button");
    if (b) {
      if (b.dataset.a) act(b.dataset.a);
      else if (b.dataset.filter) { filter = b.dataset.filter; render(); }
      else if ("coach" in b.dataset) { S.coach = false; save(); render(); }
      else if ("pal" in b.dataset) palette();
      else if ("theme" in b.dataset) { const r = document.documentElement; r.dataset.theme = r.dataset.theme === "dark" ? "light" : "dark"; try { localStorage.setItem("tripwire-theme", r.dataset.theme); } catch (x) { } }
      else if ("reset" in b.dataset) { S = fresh(); try { localStorage.removeItem(KEY); } catch (x) { } location.hash = "wall"; render(); toast("Demo reset."); }
      return;
    }
    const row = t.closest("[data-go]"); if (row && !t.closest("input,select,a")) location.hash = row.dataset.go;
  });
  document.addEventListener("change", e => {
    const t = e.target;
    if (t.id === "who") { S.user = t.value; save(); render(); toast(`Working as ${D.people[S.user][0]}.`); }
    if (t.id === "outage") { S.outage = t.checked; save(); }
    if (t.id === "notify") { const id = location.hash.split("/")[1]; S.inc[id].notify = t.checked; save(); render(); }
    if (t.dataset.rule) { S.rules[t.dataset.rule][t.dataset.k] = t.type === "checkbox" ? t.checked : t.value; save(); render(); }
    if (t.dataset.quiet) { S.quiet[+t.dataset.quiet] = +t.value; save(); render(); }
  });
  document.addEventListener("mouseover", e => { const el = e.target.closest && e.target.closest("[data-tip]"), tip = $("#tip"); if (!el) { tip.style.display = "none"; return; } tip.textContent = el.dataset.tip; tip.style.display = "block"; const r = el.getBoundingClientRect(); tip.style.left = Math.min(r.left, innerWidth - 230) + "px"; tip.style.top = (r.top - 28) + "px"; });
  document.addEventListener("keydown", e => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("#palette").innerHTML ? ($("#palette").innerHTML = "") : palette(); return; }
    if (e.key === "Escape") { $("#palette").innerHTML = ""; return; }
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || e.metaKey || e.ctrlKey) return;
    if (/^[1-8]$/.test(e.key)) { location.hash = VIEWS[+e.key - 1][0]; return; }
    const rows = $$("tr.go[tabindex]");
    if ((e.key === "j" || e.key === "k") && rows.length) { const i = rows.indexOf(document.activeElement), n = rows[Math.max(0, Math.min(rows.length - 1, i + (e.key === "j" ? 1 : -1)))]; n.focus(); }
    if ((e.key === "j" || e.key === "k") && location.hash.startsWith("#incident/")) { const k = D.incidents.findIndex(i => i.id === location.hash.split("/")[1]), n = D.incidents[k + (e.key === "j" ? 1 : -1)]; if (n) location.hash = "incident/" + n.id; }
    if (e.key === "Enter" && e.target.dataset && e.target.dataset.go) location.hash = e.target.dataset.go;
  });
  try { const t = localStorage.getItem("tripwire-theme"); if (t) document.documentElement.dataset.theme = t; } catch (e) { }
  window.addEventListener("hashchange", render);
  render();
})();
