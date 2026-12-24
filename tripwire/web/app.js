/* Tripwire's console. The rules are ports of the Python ones (gate.js, repair.js, report.js) and tests hold them equal;
   replay results, suspects and budgets were worked out by the Python when the page was built. */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k), get = (o, k) => k != null && has(o, k) ? o[k] : null;
  const KEY = "tripwire-v4", A = D.automations, U = D.svc.users, INC = Object.fromEntries(D.incidents.map(i => [i.id, i])), CHG = Object.fromEntries(D.changes.map(c => [c.id, c]));
  const R = window.TripwireReport, ctx = { blocking: D.blocking, automations: A, roles: D.roles, people: D.people };
  const SLOTS = 28, SLOT = 6 * 36e5, T0 = Date.parse(D.start + "T00:00:00Z"), WEEK = SLOTS * SLOT, DAY = 864e5, DAYS = ["Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon"];
  const GITHUB = "https://github.com/sibrahimpa1/automation-health-monitor";
  const PLATFORM = { zapier: "Zapier", make: "Make", n8n: "n8n" };

  /* ---------- state ---------- */
  const blank = () => ({ status: "open", fix_verified: false, proposed_by: null, approved_by: null, failed: 0, episode: 1, handled: [], repaired: {}, discarded: {}, blocked: null, cause: null, attempts: 0, log: [], notify: false, planned: false, unlocked: false, res: null, edits: {} });
  const fresh = () => ({ user: "theo", theme: "light", t: 0, rules: JSON.parse(JSON.stringify(D.rules)), quiet: D.quiet.slice(), renew: {}, targets: {}, log: [], inc: Object.fromEntries(D.incidents.map(i => [i.id, blank()])) });
  let S = fresh(), filter = "open", chFilter = "all", trial = "", slot = SLOTS - 1, player = null, running = null, allRuns = false;
  try {
    const o = JSON.parse(localStorage.getItem(KEY));
    if (o && has(U, o.user) && D.incidents.every(i => has(o.inc, i.id))) S = { ...S, ...o };
  } catch (e) { /* no storage, or an old shape: start fresh */ }
  Object.values(S.inc).forEach(st => { if (st.status === "running") st.status = "stopped"; });      // the page was closed in the middle
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) { /* private window */ } };

  const money = R.money, when = at => R.day(at).replace(/ \d+ \w+ /, " "), plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const clock = s => when(new Date(s * 1000).toISOString());
  const now = () => new Date(Date.parse(D.now + ":00Z") + S.t * 6e4).toISOString().slice(0, 16);
  const first = u => U[u].name.split(" ")[0], nameOf = u => has(U, u) ? U[u].name : "Tripwire";
  const count = i => i.runs.length || (i.missed || []).length, isOpen = i => !["resolved", "closed"].includes(S.inc[i.id].status);
  const failing = i => i.ongoing && isOpen(i) && !S.inc[i.id].fix_verified, silent = i => D.silent.includes(i.cause);
  const planOf = id => S.inc[id].planned ? D.plans[id][S.inc[id].notify ? "notify" : "quiet"] : null;
  const gateOf = id => window.gate(S.inc[id], INC[id], planOf(id), S.user, ctx);
  const can = p => D.svc.roles.actions[p][D.svc.roles.roles.indexOf(U[S.user].role)];
  const PERM = { ack: "incident.ack", verify: "fix.verify", plan: "replay.propose", approve: "replay.approve", run: "replay.run", halt: "replay.run", close: "incident.close" };
  const WHO = { Lead: "The ops lead", Owner: "An automation's owner", Specialist: "A specialist", Viewer: "A viewer" };
  const noPerm = p => can(p) ? null : `${WHO[U[S.user].role]} can't do this.`;
  const whyNot = (id, a) => gateOf(id)[a] || noPerm(PERM[a]);
  const log = (id, what) => { S.t += 2; const e = { who: S.user, what, at: now() }; if (id) S.inc[id].log.push(e); else S.log.push(e); };
  const LABEL = { open: "Open", acknowledged: "Taken", planned: "Needs approval", approved: "Approved", running: "Replaying", stopped: "Replay stopped", replayed: "Replayed", resolved: "Resolved", closed: "Closed" };
  const label = i => { const st = S.inc[i.id], p = planOf(i.id); return st.status === "planned" && p && !p.risky ? "Ready to replay" : LABEL[st.status]; };
  const taker = i => { const e = S.inc[i.id].log.find(x => x.who !== "system"); return e ? first(e.who) : ""; };
  const sev = s => `<span class="${s === "P1" ? "" : "mute"}"><b>${s}</b></span>`;
  const top = id => { const s = D.suspects[id][0]; return s && ["likely", "possible"].includes(s.verdict) ? s : null; };
  const targetOf = aid => S.targets[aid] || String(D.budgets[aid].saved), budgetOf = (aid, t) => D.budgets[aid].at[t || targetOf(aid)];

  /* ---------- toasts, undo, dialogs ---------- */
  function toast(text, undo) {
    const t = document.createElement("div"), m = document.createElement("span");
    t.className = "toast"; m.textContent = text; t.append(m);
    if (undo) { $$("#toasts .toast").forEach(x => x.remove()); const b = document.createElement("button"); b.textContent = "Undo"; b.onclick = () => { undo(); t.remove(); }; t.append(b); }
    $("#toasts").append(t);
    setTimeout(() => t.remove(), undo ? 9000 : 4000);
  }
  function change(text, fn) {
    const before = JSON.stringify(S);
    fn(); save(); render();
    toast(text, () => { S = JSON.parse(before); save(); render(); });
  }
  function ask(title, field, button, done) {
    const d = $("#dlg"); d.className = "";
    d.innerHTML = `<form method="dialog"><h2 id="dt">${esc(title)}</h2><label class="f" for="why">${esc(field)}</label><input type="text" id="why" required maxlength="200" autocomplete="off"><div class="end"><button type="button" class="btn" data-x>Cancel</button><button class="btn go">${esc(button)}</button></div></form>`;
    d.setAttribute("aria-labelledby", "dt"); d.showModal(); $("#why").focus();
    $("form", d).onsubmit = e => { e.preventDefault(); const v = $("#why").value.trim(); if (!v) return; d.close(); done(v); };
  }

  /* ---------- the wire ---------- */
  const at = t => (Date.parse(t.slice(0, 19).padEnd(19, ":00") + "Z") - T0) / WEEK * 100, slotOf = t => Math.min(SLOTS - 1, Math.max(0, Math.floor((Date.parse(t.slice(0, 16) + ":00Z") - T0) / SLOT)));
  const marksOf = aid => D.changes.filter(c => c.automation === aid || D.health[aid].incidents.some(id => { const s = top(id); return s && s.change === c.id; }));
  function wire(aid, until = SLOTS - 1) {
    const h = D.health[aid], i = INC[h.incidents[0]], w = 100 / SLOTS, live = until === SLOTS - 1, seg = [];
    const missed = i && i.missed ? i.missed.map(slotOf) : [], broken = i && (live ? failing(i) : slotOf(i.last) >= until || i.ongoing), settled = i && live && !isOpen(i);
    for (let k = 0; k <= until; k++) {
      const [ok, b] = h.buckets[k], bad = b + (missed.includes(k) ? 1 : 0), kind = bad ? (settled ? "d" : broken ? "x" : "o") : ok || A[aid].schedule ? "l" : "n", tall = bad && kind !== "d" ? Math.round(6 + 10 * bad / (ok + bad)) : 0;
      const last = seg[seg.length - 1];
      if (last && last.kind === kind && last.tall === tall) last.n++; else seg.push({ kind, tall, k, n: 1 });
    }
    const m = marksOf(aid).filter(c => slotOf(c.at) <= until).map(c => `<i class="c" style="left:${at(c.at).toFixed(2)}%"></i>`).join("");
    return seg.map(s => `<i class="${s.kind}" style="left:${(s.k * w).toFixed(2)}%;width:${(s.n * w).toFixed(2)}%${s.tall ? `;height:${s.tall}px` : ""}"></i>`).join("") + m;
  }
  function slotTip(aid, k) {
    const a = T0 + k * SLOT, h = D.health[aid].buckets[k], i = INC[D.health[aid].incidents[0]], miss = i && i.missed ? i.missed.filter(t => slotOf(t) === k).length : 0;
    const hr = String(new Date(a).getUTCHours()).padStart(2, "0"), c = marksOf(aid).filter(x => slotOf(x.at) === k);
    return `${DAYS[Math.floor(k / 4)]} ${hr}:00: ${miss ? "scheduled run missed" : h[1] ? `${h[1]} of ${h[0] + h[1]} runs failed` : h[0] ? plural(h[0], "run") + ", all fine" : "no runs"}${c.length ? ". " + c.map(x => `${when(x.at)} ${x.what}`).join(". ") : ""}`;
  }

  /* ---------- wall ---------- */
  function rows() {
    const live = slot === SLOTS - 1, g = { bad: [], left: [], ok: [] };
    for (const aid of Object.keys(A)) {
      const i = INC[D.health[aid].incidents[0]], known = i && slotOf(i.first) <= slot && (live ? isOpen(i) : true);
      const on = known && (live ? failing(i) : i.ongoing || slotOf(i.last) >= slot);
      g[on ? "bad" : known ? "left" : "ok"].push([aid, known ? i : null]);
    }
    const byWeight = (x, y) => x[1].severity.localeCompare(y[1].severity) || y[1].value_cents - x[1].value_cents || count(y[1]) - count(x[1]);
    g.bad.sort(byWeight); g.left.sort(byWeight);
    const row = ([aid, i], cls) => `<div class="row ${cls}"><a class="name" href="#automation/${aid}">${esc(A[aid].name)}</a><div class="wire" data-wire="${aid}">${wire(aid, slot)}</div><div class="prob-c">${i ? `<a class="prob" href="#incident/${i.id}"><b>${esc(D.causes[i.cause][0])}</b><span>${live ? `${plural(count(i), "run")}${i.value_cents ? `, ${money(i.value_cents)}` : ""}` : `since ${when(i.first)}`}</span></a>` : ""}</div><div class="who s dim">${i && live ? (S.inc[i.id].status === "open" ? "Not taken" : `${esc(taker(i))}<br>${label(i)}`) : ""}</div></div>`;
    const group = (t, l, cls) => l.length ? `<h2 class="group">${t} <span class="mute">${l.length}</span></h2>${l.map(x => row(x, cls)).join("")}` : "";
    return group("Failing now", g.bad, "down") + group("Stopped, runs to recover", g.left, "left") + group("Healthy", g.ok, "");
  }
  const atLabel = () => slot === SLOTS - 1 ? "Now" : `${DAYS[Math.floor(slot / 4)]} ${String(slot % 4 * 6 + 6).padStart(2, "0")}:00`;
  function wall() {
    const open = D.incidents.filter(isOpen), bad = open.filter(failing), lost = open.reduce((s, i) => s + count(i), 0), worth = open.reduce((s, i) => s + i.value_cents, 0);
    return `<header class="top"><h1>${bad.length ? `${bad.length} failing now` : open.length ? "Nothing failing now" : "All healthy"}</h1><div class="nums"><span><b>${lost}</b>runs to recover</span>${worth ? `<span>worth <b>${money(worth)}</b></span>` : ""}<span><b>${open.filter(i => S.inc[i.id].status === "open").length}</b>not taken</span></div></header>
      <div class="board"><div class="axis"><div class="play"><button class="icon" data-play aria-label="Play the week">${player ? ICON.pause : ICON.play}</button><span id="at">${atLabel()}</span></div><div class="days" aria-hidden="true">${DAYS.map(d => `<span>${d}</span>`).join("")}</div><span class="none"></span><span class="none"></span>
        <input class="scrub" type="range" min="0" max="${SLOTS - 1}" value="${slot}" aria-label="Point in the week" aria-valuetext="${atLabel()}"></div><div id="rows">${rows()}</div></div>
      <div class="key" aria-label="Key"><span><i class="wire"><i class="l"></i></i>fine</span><span><i class="wire"><i class="x" style="height:14px"></i></i>failing now</span><span><i class="wire"><i class="o" style="height:14px"></i></i>failed, not recovered</span><span><i class="wire"><i class="d"></i></i>recovered</span><span><i class="wire"><i class="c"></i></i>change</span><span><i class="wire"><i class="n"></i></i>no runs</span></div>`;
  }
  function setSlot(k) { slot = k; $("#rows").innerHTML = rows(); $("#at").textContent = atLabel(); const r = $(".scrub"); r.value = k; r.setAttribute("aria-valuetext", atLabel()); }
  function play() {
    if (player) { clearInterval(player); player = null; } else {
      if (slot === SLOTS - 1) setSlot(0);
      player = setInterval(() => { if (!$("#rows")) { clearInterval(player); player = null; slot = SLOTS - 1; return; } setSlot(slot + 1); if (slot === SLOTS - 1) play(); }, 260);
    }
    const b = $("[data-play]"); if (b) { b.innerHTML = player ? ICON.pause : ICON.play; b.setAttribute("aria-label", player ? "Pause" : "Play the week"); }
  }

  /* ---------- incidents ---------- */
  const FILTERS = { open: ["Open", isOpen], mine: ["Mine", i => isOpen(i) && (A[i.automation].owner === S.user || S.inc[i.id].log.some(e => e.who === S.user))], silent: ["No error raised", silent], done: ["Done", i => !isOpen(i)], all: ["All", () => true] };
  const seg = (attr, on, o) => `<div class="seg">${Object.entries(o).map(([k, l]) => `<button data-${attr}="${k}" aria-pressed="${on === k}">${l}</button>`).join("")}</div>`;
  function incidents() {
    const list = D.incidents.filter(FILTERS[filter][1]);
    return `<header class="top"><h1 class="vh">Incidents</h1>${seg("filter", filter, Object.fromEntries(Object.entries(FILTERS).map(([k, v]) => [k, `${v[0]} <span class="mute">${D.incidents.filter(v[1]).length}</span>`])))}</header>
      ${list.length ? `<div class="scroll"><table class="stackt"><thead><tr><th></th><th>Problem</th><th>Likely cause</th><th class="r">Runs</th><th class="r hide-s">Value</th><th class="hide">Since</th><th>State</th></tr></thead><tbody>${list.map(i => { const s = top(i.id), c = s && CHG[s.change], who = taker(i); return `<tr class="lnk" data-go="#incident/${i.id}"><td class="hide-s">${sev(i.severity)}</td><td><a class="t" href="#incident/${i.id}">${esc(D.causes[i.cause][0])}</a><span class="sub">${esc(A[i.automation].name)}</span></td><td>${c ? `${esc(c.what)}<span class="sub">${esc(c.who)}, ${when(c.at)}</span>` : '<span class="mute">No change fits</span>'}</td><td class="r hide-s">${count(i)}</td><td class="r hide-s">${i.value_cents ? money(i.value_cents) : ""}</td><td class="nw hide">${when(i.first)}</td><td>${failing(i) ? '<b class="bad">Failing</b>' : isOpen(i) ? "Stopped" : `<span class="ok">${label(i)}</span>`}<span class="sub">${isOpen(i) ? (S.inc[i.id].status === "open" ? "Not taken" : `${label(i)}${who ? `, ${esc(who)}` : ""}`) : esc(who)}</span></td></tr>`; }).join("")}</tbody></table></div>` : `<div class="empty"><b>${{ open: "Nothing open", mine: "Nothing of yours is open", done: "Nothing done yet" }[filter] || "Nothing here"}</b></div>`}`;
  }

  /* ---------- one incident ---------- */
  const MARK = { sent: "sent", done: "done", held: "held" };
  function path(steps, i) {
    return `<ol class="path">${steps.map((s, k) => {
      const hit = i && k === i.step, off = i && k > i.step && !silent(i), note = !i ? { send: "Can't be unsent", write: "Safe to repeat", read: "Only reads" }[s.effect] : hit ? (i.error ? i.error.http ? `Error ${i.error.http}` : "No answer" : { silent_blank: `Writes a blank ${i.field || "field"}`, silent_filter: "Stops every run", missed_schedule: "Never started", duplicate: "Already there" }[i.cause] || "Fails here") : off ? "Didn't run" : "";
      return `<li class="${hit ? "hit" : off ? "off" : ""}"><b>${esc(s.app)}</b><span>${esc(s.action)}</span>${note ? (hit ? `<em>${esc(note)}</em>` : `<span>${esc(note)}</span>`) : ""}</li>`;
    }).join("")}</ol>`;
  }
  function suspects(i) {
    const st = S.inc[i.id], l = D.suspects[i.id], sure = st.cause, off = noPerm("cause.confirm"), near = l.filter(s => ["likely", "possible"].includes(s.verdict) || (sure && sure.change === s.change)), rest = l.filter(s => !near.includes(s));
    const V = { likely: "Likely", possible: "Possible", unlikely: "Unlikely", cleared: "Ruled out" };
    const one = s => {
      const c = CHG[s.change], yes = sure && sure.change === s.change;
      return `<div class="sus ${yes ? "yes" : ""}"><h3>${esc(c.what)}<small>${yes ? `Confirmed by ${esc(first(sure.by))}` : V[s.verdict]}</small></h3><p class="s dim">${esc(c.who)}, ${when(c.at)}${c.before != null || c.after != null ? `. <span class="ba"><s>${esc(c.before || "nothing")}</s> → ${esc(c.after || "nothing")}</span>` : ""}</p><ul class="ev">${s.for.map(x => `<li>${esc(x)}</li>`).join("")}${s.against.map(x => `<li class="no">${esc(x)}</li>`).join("")}</ul>${sure ? "" : `<div class="act"><button class="btn" data-cause="${c.id}" ${off ? "disabled" : ""}>Confirm cause</button></div>`}</div>`;
    };
    return `<section class="sec"><div class="hd"><h2>What changed</h2>${sure ? `<button class="txt s" data-cause="" ${off ? "disabled" : ""}>Take back</button>` : l.length ? `<button class="txt s" data-cause="none" ${off ? "disabled" : ""}>None of these</button>` : ""}</div>${sure && sure.change === "none" ? `<p class="dim">${esc(first(sure.by))} says none of these changes caused it.</p>` : ""}${near.map(one).join("") || (l.length ? "" : '<p class="dim">No recorded change fits. The records themselves were wrong.</p>')}${rest.length ? `<details><summary>${plural(rest.length, "change")} ruled out</summary>${rest.map(one).join("")}</details>` : ""}</section>`;
  }
  const resOf = (st, run) => { const r = st.res && st.res.results.find(x => x.run === run); return r ? r.result : null; };
  function grid(i) {
    const id = i.id, st = S.inc[id], p = planOf(id) || D.plans[id][st.notify ? "notify" : "quiet"], steps = A[i.automation].steps, items = Object.fromEntries(p.items.map(x => [x.run, x]));
    const cell = (x, k) => {
      const r = resOf(st, x.run), skip = x.skip.find(q => q.step === k);
      if (x.mode === "dead_letter") return k === i.step ? '<span class="st fail">Refused</span>' : "";
      if (x.mode === "noop") return k === i.step ? '<span class="st was">Already there</span>' : "";
      if (skip) return `<span class="st ${skip.why.startsWith("notification") ? "held" : "was"}">${skip.why === "already sent" ? "Sent before" : skip.why.startsWith("notification") ? "Held" : "Done before"}</span>`;
      if (!x.do.includes(k)) return "";
      if (r === "failed") { const n = steps.findIndex((s, m) => x.do.includes(m) && s.app === (D.stops[id][x.run] || {}).app); return k === n ? '<span class="st fail">Refused</span>' : k < n ? '<span class="st done">Done</span>' : ""; }
      if (r) return `<span class="st done">${r === "found, already there" && k === i.step ? "Found" : steps[k].effect === "send" ? "Sent" : "Done"}</span>`;
      return `<span class="st go">${steps[k].effect === "read" ? "Read" : x.check_first && k === i.step ? "Check, then write" : steps[k].effect === "send" ? "Send" : "Write"}</span>`;
    };
    const line = run => { const x = items[run], r = resOf(st, run); return `<tr><td>${run.startsWith("R-") ? `<a href="#run/${run}">${run}</a>` : `<span class="dim">Missed</span>`}</td><td class="dim">${when(x.at)}</td>${steps.map((_, k) => `<td>${cell(x, k)}</td>`).join("")}<td>${{ recovered: '<span class="ok">Recovered</span>', "found, already there": '<span class="ok">Already there</span>', failed: '<span class="bad">Stopped here</span>', "nothing to do": "Nothing to do", "needs a corrected record": "Needs a correction" }[r] || ""}</td></tr>`; };
    const NAMES = { first: "First", sample: "Sample", rest: "Rest" }, TIP = { first: "The record that costs least to get wrong", sample: "One from every day and every different set of steps", rest: "Everything else" };
    const groups = p.stages.length ? p.stages : [{ name: "all", runs: p.items.map(x => x.run) }];
    let hidden = 0;
    const body = groups.map(g => { const show = allRuns || g.runs.length <= 12 ? g.runs : g.runs.slice(0, 8); hidden += g.runs.length - show.length; return (NAMES[g.name] ? `<tr><th colspan="${steps.length + 3}" scope="rowgroup">${NAMES[g.name]}<span>${g.runs.length}${TIP[g.name] ? `. ${TIP[g.name]}` : ""}</span></th></tr>` : "") + show.map(line).join(""); }).join("");
    return `<div class="grid scroll" tabindex="0" role="region" aria-label="Runs"><table><thead><tr><th>Run</th><th>Failed</th>${steps.map(s => `<th>${esc(s.app)}</th>`).join("")}<th>Result</th></tr></thead><tbody>${body}</tbody></table></div>${hidden ? `<button class="txt" data-all>Show all ${p.items.length}</button>` : ""}`;
  }
  const progress = i => { const r = S.inc[i.id].res, p = planOf(i.id), n = r.recovered + r.already; return { n, of: p.replay, stage: { first: "First record", sample: "Sample", rest: "The rest" }[(p.stages[r.stage] || {}).name] || "Finishing" }; };
  function box(i) {
    const id = i.id, st = S.inc[id], p = planOf(id), fix = D.blocking.includes(i.cause), e = D.explanations[id], bad = has(D.repair, id), base = D.plans[id].quiet;
    const s = st.status, done = ["resolved", "closed"].includes(s);
    const key = done ? "done" : s === "open" ? "ack" : bad ? "bench" : st.blocked ? "blocked" : s === "running" ? "running" : s === "stopped" ? "halted" : fix && !st.fix_verified ? "fix" : !p ? "plan" : p.risky && !st.approved_by ? "approve" : "run";
    const names = [["ack", "Take"], ...(bad ? [["bench", "Correct"]] : [...(fix ? [["fix", "Fix"]] : []), ["plan", "Plan"], ...(p ? p.risky : base.risky) ? [["approve", "Approve"]] : [], ["run", "Replay"]])];
    const cur = { blocked: "run", running: "run", halted: "run" }[key] || key, pos = done ? 99 : names.findIndex(n => n[0] === cur);
    const go = (a, text, extra) => { const w = whyNot(id, a), others = w ? Object.keys(U).filter(u => { const was = S.user; S.user = u; const ok = !whyNot(id, a); S.user = was; return ok; }) : []; return `${extra || ""}<button class="btn go" data-a="${a}" ${w ? "disabled" : ""}>${text}</button>${w ? `<p class="why">${esc(w)}</p>${others.length ? `<button class="txt" data-as="${others[others.length - 1]}">Continue as ${esc(U[others[others.length - 1]].name)}</button>` : ""}` : ""}`; };
    const note = `<label class="f" for="note">What did you change?</label><input type="text" id="note" maxlength="200" autocomplete="off">`;
    const parts = q => [q.stages.map((g, k) => k ? g.runs.length : `${g.runs.length} record first`).join(", then ") || "", q.batch < 100 && `Paced: ${q.batch} every ${q.delay_s} s`, q.sends && `Sends ${plural(q.sends, "message")}`, q.already_sent && `${plural(q.already_sent, "message")} already sent, not repeated`, q.held_sends && `${plural(q.held_sends, "old notification")} held`, q.check_first && "Looks for each record before writing it"].filter(Boolean).map(x => `<li>${x}</li>`).join("");
    const extraSends = D.plans[id].notify.sends > base.sends, B = {
      ack: () => `<h2>Nobody has this yet</h2>${go("ack", "Take it")}`,
      bench: () => { const left = benchRows(id).filter(x => !x.done).length; return `<h2>${plural(left, "record")} to correct</h2><p>${esc(i.app)} refused them, so replaying them as they are would fail again.</p><a class="btn go" href="#repair/${id}">Correct records</a>`; },
      fix: () => `<h2>Fix ${esc(i.app)}</h2><p>${esc(e.fix)}</p>${go("verify", `Test ${esc(i.app)}`, note)}`,
      blocked: () => { const g = progress(i); return `<h2>Stopped: ${esc(st.blocked.app)} refused a record</h2><p>${esc(st.blocked.error)}</p><p>${g.n} recovered, ${st.res.waiting} not touched.</p>${go("verify", `Test ${esc(st.blocked.app)}`, note)}`; },
      plan: () => base.replay ? `<h2>Replay ${plural(base.replay, "run")}</h2><ul class="s dim">${parts(D.plans[id][st.notify ? "notify" : "quiet"])}</ul>${extraSends ? `<label class="check" style="margin-top:12px"><input type="checkbox" data-notify ${st.notify ? "checked" : ""}><span>Send the old notifications too</span></label>` : ""}${go("plan", "Propose replay")}` : `<h2>Nothing to replay</h2><p>${esc(i.app)} already has ${base.noop === 1 ? "the record" : `all ${base.noop} records`}.</p>${go("plan", "Resolve")}`,
      approve: () => `<h2>Needs approval</h2><p>${esc(first(st.proposed_by))} proposed replaying ${plural(p.replay, "run")}${i.value_cents ? ` worth ${money(i.value_cents)}` : ""}.</p><ul class="s dim">${parts(p)}</ul>${go("approve", "Approve")}`,
      run: () => `<h2>Ready to replay</h2><ul class="s dim">${parts(p)}</ul>${go("run", "Start replay")}`,
      running: () => { const g = progress(i); return `<h2 id="stage">${g.stage}</h2><div class="bar" role="progressbar" aria-label="Records replayed" aria-valuemin="0" aria-valuemax="${g.of}" aria-valuenow="${g.n}"><i style="width:${g.n / g.of * 100}%"></i></div><p id="prog">${g.n} of ${g.of}</p><button class="btn" data-a="halt" ${whyNot(id, "halt") ? "disabled" : ""}>Stop</button>`; },
      halted: () => { const g = progress(i); return `<h2>Replay stopped</h2><p>${g.n} recovered, ${st.res.waiting} not touched.</p>${go("run", "Continue replay")}`; },
      done: () => { const f = factsOf(id).impact; return `<h2>${s === "closed" ? "Closed" : "Resolved"}</h2><p>${[f.recovered && `${f.recovered} recovered`, f.already && `${f.already} already there`, f.dropped && `${f.dropped} dropped`].filter(Boolean).join(", ") || "Nothing left to do"}.</p><a class="btn go" href="#report/${id}">Open report</a>`; } };
    return `<aside class="side" aria-label="Next step"><div class="act-box"><ol class="steps">${names.map((n, k) => `<li class="${k < pos ? "done" : k === pos ? "now" : ""}" ${k === pos ? 'aria-current="step"' : ""}>${n[1]}</li>`).join("")}</ol>${B[key]()}</div>
      ${!done && s !== "running" ? `<p style="margin-top:12px"><button class="txt" data-a="close" ${whyNot(id, "close") ? "disabled" : ""}>Close without replaying</button></p>` : ""}
      <div class="hist"><h2 style="margin-bottom:8px">History</h2><ul>${st.log.slice().reverse().map(l => `<li><b>${esc(nameOf(l.who))}</b> ${esc(l.what)}<br><span class="mute">${when(l.at)}</span></li>`).join("") || '<li>No one has worked on it yet.</li>'}</ul></div></aside>`;
  }
  function incident(id) {
    const i = get(INC, id); if (!i) return missing("incident", "#incidents", "All incidents");
    const a = A[i.automation], e = D.explanations[id], k = D.incidents.indexOf(i), nb = (d, l, ic) => D.incidents[k + d] ? `<a class="icon" href="#incident/${D.incidents[k + d].id}" aria-label="${l}">${ic}</a>` : "";
    return `<div class="crumb"><a href="#incidents">Incidents</a>${nb(-1, "Previous incident", ICON.left)}${nb(1, "Next incident", ICON.right)}</div>
      <header class="head"><h1>${esc(D.causes[i.cause][0])}</h1><p class="sub"><a href="#automation/${i.automation}">${esc(a.name)}</a></p></header>
      <div class="facts"><span><b>${id}</b></span><span>${sev(i.severity)}</span>${failing(i) ? '<span class="bad"><b class="bad">Failing now</b></span>' : ""}<span><b>${count(i)}</b> ${i.missed ? "missed" : "failed"} runs</span>${i.value_cents ? `<span><b>${money(i.value_cents)}</b></span>` : ""}<span>${when(i.first)} to ${i.ongoing ? "now" : when(i.last)}</span><span>Owner <b>${esc(D.people[a.owner][0])}</b></span><a href="#report/${id}">Report</a></div>
      <div class="two"><div><section class="sec"><h2>Where it breaks</h2><p class="dim">${esc(e.why)} ${e.source === "code" ? "" : '<button class="txt s" data-tip="A sample draft. Code checked every name and number in it against the run.">Checked</button>'}</p>${path(a.steps, i)}${i.error ? `<div class="err mono">${esc(i.error.message)}</div>` : silent(i) ? '<p class="why">No app reported an error.</p>' : ""}</section>
      ${suspects(i)}<section class="sec"><h2>Runs</h2><div id="grid">${grid(i)}</div></section></div>${box(i)}</div>`;
  }

  /* ---------- acting on an incident ---------- */
  function act(a) {
    const id = here()[1], st = S.inc[id], i = INC[id], w = whyNot(id, a);
    if (w) return toast(w);
    if (a === "ack") return change(`You have ${id}.`, () => { st.status = "acknowledged"; log(id, "acknowledged"); });
    if (a === "close") return ask(`Close ${id}`, "Why?", "Close incident", v => change(`${id} closed.`, () => { st.status = "closed"; log(id, `closed: ${v}`); }));
    if (a === "verify") {
      const note = $("#note").value.trim(), app = (st.blocked || i).app;
      if (!note) { $("#note").focus(); return toast("Say what you changed."); }
      return change(`${app} passed the test.`, () => { if (st.blocked) { st.blocked = null; st.failed = 0; st.unlocked = true; } else st.fix_verified = true; if (st.status === "open") st.status = "acknowledged"; log(id, `fix verified in ${app}: ${note}`); });
    }
    if (a === "plan") {
      const p = D.plans[id][st.notify ? "notify" : "quiet"], propose = () => { st.planned = true; st.status = "planned"; st.proposed_by = S.user; st.approved_by = null; log(id, `proposed a replay of ${plural(p.replay, "run")}${st.notify ? " with notifications" : ""}`); };
      if (p.replay) return change(p.risky ? "Replay proposed. It needs someone else's approval." : "Replay proposed. It needs no approval.", propose);
      return change(`${id} resolved.`, () => { propose(); begin(i); finish(i); });
    }
    if (a === "approve") return change("Approved.", () => { st.status = "approved"; st.approved_by = S.user; log(id, "approved the plan"); });
    if (a === "halt") { running = null; st.status = "stopped"; log(id, `stopped the replay: ${st.res.waiting} not touched`); save(); return render(); }
    if (a === "run") return replay(i);
  }
  function tally(i) {
    const st = S.inc[i.id], r = st.res, n = k => r.results.filter(x => x.result === k).length;
    r.recovered = n("recovered"); r.already = n("found, already there"); r.failed = n("failed"); r.dead = n("needs a corrected record");
    r.waiting = planOf(i.id).replay - r.recovered - r.already - r.failed;
  }
  function begin(i) {
    const st = S.inc[i.id], again = st.status === "stopped", p = planOf(i.id);
    if (!again) st.res = { stage: 0, results: p.items.filter(x => !["resume", "backfill"].includes(x.mode)).map(x => ({ run: x.run, result: D.outcomes[i.id].quiet[x.run] })) };
    st.res.results = st.res.results.filter(x => x.result !== "failed");
    st.status = "running"; st.failed = 0; st.attempts++; log(i.id, again ? "went on with the replay" : "started the replay"); tally(i);
  }
  function finish(i) {
    const st = S.inc[i.id], r = st.res;
    st.status = r.dead ? "replayed" : "resolved";
    log(i.id, `replayed: ${r.recovered} recovered${r.already ? `, ${r.already} already there` : ""}`);
  }
  async function replay(i) {
    const id = i.id, st = S.inc[id], p = planOf(id), mine = running = {}, wait = ms => new Promise(f => setTimeout(f, ms));
    $$("#toasts .toast").forEach(t => t.remove());          // an undo from before the replay would take back writes that happened
    begin(i); save(); render();
    const show = () => { if (here()[0] !== "incident" || here()[1] !== id || !$("#prog")) return; const g = progress(i); $("#stage").textContent = g.stage; $("#prog").textContent = `${g.n} of ${g.of}`; $(".bar").setAttribute("aria-valuenow", g.n); $(".bar i").style.width = `${g.n / g.of * 100}%`; const x = $("#grid .scroll").scrollLeft; $("#grid").innerHTML = grid(i); $("#grid .scroll").scrollLeft = x; };
    while (st.res.stage < p.stages.length) {
      for (const run of p.stages[st.res.stage].runs) {
        if (resOf(st, run)) continue;
        await wait(st.res.stage === 2 ? Math.max(40, Math.min(160, 2400 / p.replay)) : 380);
        if (running !== mine) return;
        const no = !st.unlocked && D.stops[id][run];
        st.res.results.push({ run, result: no ? "failed" : D.outcomes[id][st.notify ? "notify" : "quiet"][run] }); tally(i);
        if (no) {
          running = null; Object.assign(st, { status: "stopped", failed: 1, blocked: { ...no, run, stage: p.stages[st.res.stage].name } });
          log(id, `replay stopped at ${run}: ${no.error.replace(/\.$/, "")}. ${st.res.recovered + st.res.already} done, ${st.res.waiting} not touched`);
          save(); render(); return toast(`${no.app} refused ${run}. The replay stopped there.`);
        }
        save(); show();
      }
      st.res.stage++; show(); await wait(420); if (running !== mine) return;
    }
    running = null; finish(i); save(); render(); toast(`${id}: ${st.res.recovered + st.res.already} of ${p.replay} runs recovered.`);
  }

  /* ---------- report ---------- */
  function factsOf(id) {
    const i = INC[id], st = S.inc[id], a = A[i.automation], c = st.cause;
    return R.facts(i, st, st.res || {}, planOf(id), D.people[a.owner][0], budgetOf(i.automation), c && c.change !== "none" ? CHG[c.change] : null, c ? nameOf(c.by) : null, nameOf);
  }
  function report(id) {
    if (!get(INC, id)) return missing("incident", "#incidents", "All incidents");
    const un = s => esc(s.replace(/\\([\\`*_\[\]<>|#])/g, "$1")), out = []; let list = false;
    for (const l of R.render(factsOf(id)).split("\n")) {
      const li = l.startsWith("- "); if (li !== list) { out.push(li ? "<ul>" : "</ul>"); list = li; }
      if (l.startsWith("- [ ] ")) out.push(`<li class="todo">${un(l.slice(6))}</li>`); else if (li) out.push(`<li>${un(l.slice(2))}</li>`); else if (l.startsWith("## ")) out.push(`<h2>${un(l.slice(3))}</h2>`); else if (l.startsWith("# ")) out.push(`<h1>${un(l.slice(2))}</h1>`); else if (l) out.push(`<p>${un(l)}</p>`);
    }
    return `<div class="crumb"><a href="#incident/${id}">${id}</a><button class="btn" data-copy="${id}">Copy</button> <button class="btn" data-save="${id}">Download</button></div><article class="doc" style="margin-top:20px">${out.join("")}</article>`;
  }

  /* ---------- correcting records ---------- */
  function benchRows(id) {
    const b = D.repair[id], st = S.inc[id];
    return b.rows.map(r => { const sug = window.TripwireRepair.suggest(r.value, b.domains), val = has(st.edits, r.run) ? st.edits[r.run] : sug && sug.kind === "fix" ? sug.value : "", fixed = get(st.repaired, r.run), drop = get(st.discarded, r.run); return { ...r, sug, val, ok: window.TripwireRepair.valid(val) && val !== r.value, done: fixed ? "fixed" : drop ? "dropped" : null, fixed, drop }; });
  }
  const benchId = () => { const id = here()[1]; return id && has(D.repair, id) ? id : Object.keys(D.repair)[0]; };
  function bench() {
    const id = benchId(), i = INC[id], l = benchRows(id), left = l.filter(x => !x.done), ready = left.filter(x => x.ok), off = noPerm("records.repair") || (isOpen(i) ? null : "This incident is settled.");
    return `<div class="crumb"><a href="#incident/${id}">${id}</a></div><header class="top"><div class="head"><h1>${left.length && isOpen(i) ? `${plural(left.length, "record")} to correct` : "Every record is settled"}</h1><p class="sub">${esc(A[i.automation].name)}</p></div>${left.length && isOpen(i) ? `<button class="btn go" data-review ${ready.length && !off ? "" : "disabled"}>Review ${plural(ready.length, "correction")}</button>` : `<a class="btn go" href="#report/${id}">Open report</a>`}</header>${off && isOpen(i) ? `<p class="why" style="margin-bottom:12px">${esc(off)}</p>` : ""}
      <div class="scroll"><table class="stackt"><thead><tr><th>Contact</th><th>${esc(i.app)} refused</th><th style="width:44%">Correction</th><th></th></tr></thead><tbody>${l.map(x => `<tr><td><b>${esc(x.name)}</b><span class="sub"><a href="#run/${x.run}">${x.run}</a>, ${when(x.at)}</span></td><td class="mono">${x.value.trim() ? esc(x.value) : '<span class="mute">Empty</span>'}</td><td>${x.fixed ? `<span class="mono">${esc(x.fixed.value)}</span><span class="sub ok">Replayed</span>` : x.drop ? `<span class="dim">Dropped: ${esc(x.drop.reason)}</span>` : `<input type="text" class="fix mono ${x.val && !x.ok ? "nope" : ""}" data-edit="${x.run}" value="${esc(x.val)}" aria-label="Correction for ${esc(x.name)}" aria-describedby="w${x.run}" ${off ? "disabled" : ""} spellcheck="false" autocomplete="off"><span class="sub" id="w${x.run}">${why(x)}</span>`}</td><td class="r">${x.done ? "" : `<button class="txt" data-drop="${x.run}" ${off ? "disabled" : ""}>Drop</button>`}</td></tr>`).join("")}</tbody></table></div>`;
  }
  const why = x => x.val && !x.ok ? '<span class="bad">Not a valid address</span>' : !x.sug ? "Nothing to go on. Ask the owner, or drop it." : x.sug.kind === "likely" && x.val !== x.sug.value ? `<button class="txt s" data-use="${x.run}" data-v="${esc(x.sug.value)}">Use ${esc(x.sug.value)}</button> ${esc(x.sug.why)}` : x.val === x.sug.value ? esc(x.sug.why[0].toUpperCase() + x.sug.why.slice(1)) : "Typed in";
  const settle = id => { if (benchRows(id).every(x => x.done)) S.inc[id].status = "resolved"; else if (S.inc[id].status === "open") S.inc[id].status = "acknowledged"; };
  function review() {
    const id = benchId(), ready = benchRows(id).filter(x => !x.done && x.ok), d = $("#dlg"); d.className = "";
    d.innerHTML = `<form method="dialog"><h2 id="dt">Replay ${plural(ready.length, "corrected record")}</h2><table><tbody>${ready.map(x => `<tr><td class="mono"><s class="mute">${esc(x.value)}</s><br>${esc(x.val)}</td></tr>`).join("")}</tbody></table><div class="end"><button type="button" class="btn" data-x>Cancel</button><button class="btn go">Replay</button></div></form>`;
    d.setAttribute("aria-labelledby", "dt"); d.showModal(); $(".btn.go", d).focus();
    $("form", d).onsubmit = e => { e.preventDefault(); d.close(); $$("#toasts .toast").forEach(t => t.remove()); const st = S.inc[id]; ready.forEach(x => { st.repaired[x.run] = { value: x.val, result: "recovered" }; }); log(id, `corrected ${plural(ready.length, "record")}`); settle(id); save(); render(); toast(`${plural(ready.length, "record")} replayed.`); };
  }

  /* ---------- changes ---------- */
  function changes() {
    const blamed = {}; D.incidents.forEach(i => { const s = top(i.id), c = S.inc[i.id].cause; if (c ? c.change !== "none" : s) (blamed[c ? c.change : s.change] ||= []).push([i, !!c]); });
    const l = D.changes.filter(c => chFilter === "all" || blamed[c.id]).sort((a, b) => b.at.localeCompare(a.at)), days = [...new Set(l.map(c => c.at.slice(0, 10)))];
    return `<header class="top"><h1 class="vh">Changes</h1>${seg("ch", chFilter, { all: `All <span class="mute">${D.changes.length}</span>`, blamed: `Broke something <span class="mute">${Object.keys(blamed).length}</span>` })}</header>${days.map(d => `<section class="sec"><h2>${R.day(d + "T00:00").slice(0, -6)}</h2><table class="stackt ch"><tbody>${l.filter(c => c.at.startsWith(d)).map(c => `<tr><td class="nw dim">${c.at.slice(11, 16)}</td><td><b>${esc(c.what)}</b><span class="sub">${esc(c.who)}${c.automation ? `, <a href="#automation/${c.automation}">${esc(A[c.automation].name)}</a>` : c.app ? `, ${esc(c.app)}` : ""}</span></td><td class="s dim">${c.before != null || c.after != null ? `<s class="mute">${esc(c.before || "nothing")}</s> → ${esc(c.after || "nothing")}` : ""}</td><td class="iw">${(blamed[c.id] || []).map(([i, sure]) => `<a href="#incident/${i.id}">${esc(D.causes[i.cause][0])}</a><span class="sub">${sure ? "Confirmed cause" : D.suspects[i.id][0].verdict === "likely" ? "Likely cause" : "Possible cause"}</span>`).join("")}</td></tr>`).join("")}</tbody></table></section>`).join("")}`;
  }

  /* ---------- budgets ---------- */
  const pc = t => `${+(t * 100).toPrecision(6)}%`, used = u => u < 2 ? `${R.pct(u)}%` : `${u < 10 ? u.toFixed(1) : Math.round(u)}x`;
  function spark(b) {
    const y = v => 4 + (1 - Math.max(-1, Math.min(1, v))) * 16, d = b.line.map((v, k) => `${k ? "L" : "M"}${(k / 27 * 100).toFixed(1)} ${y(v).toFixed(1)}`).join("");
    return `<div class="sp"><svg class="spark" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><line class="z" x1="0" x2="100" y1="20" y2="20" vector-effect="non-scaling-stroke"/><path class="${b.firing ? "over" : ""}" d="${d}"/></svg>${b.alerts.map(a => `<i class="${a.kind}" style="left:${at(a.at).toFixed(1)}%" data-tip="${a.kind === "page" ? "Page" : "Ticket"} ${when(a.at)}: ${plural(a.failures, "failure")} in ${a.hours} h, ${used(a.used)} of the budget"></i>`).join("")}</div>`;
  }
  function mayTarget(aid) { return noPerm("budget.edit") || (U[S.user].role === "Lead" || A[aid].owner === S.user ? null : `Only the ops lead or ${D.people[A[aid].owner][0]} can change this target.`); }
  function budgets() {
    const l = Object.keys(A).map(aid => ({ aid, b: budgetOf(aid, trial || null) })).sort((x, y) => y.b.used - x.b.used), n = k => l.reduce((s, x) => s + x.b.alerts.filter(a => a.kind === k).length, 0);
    return `<header class="top"><h1 class="vh">Error budgets</h1><div class="nums"><span><b>${l.reduce((s, x) => s + x.b.bad, 0)}</b>failures</span><span><b>${n("page")}</b>pages</span><span><b>${n("ticket")}</b>tickets</span></div></header>
      <div class="bulk" style="margin-bottom:12px"><span class="dim" id="wl">What if every target were</span><div role="group" aria-labelledby="wl">${seg("trial", trial, { "": "As set", ...Object.fromEntries(D.targets.map(t => [t, pc(t)])) })}</div></div>
      <div class="scroll"><table class="stackt mid"><thead><tr><th>Automation</th><th style="width:36%">Budget left this week</th><th class="r">Used</th><th>Alert</th><th>Target</th></tr></thead><tbody>${l.map(({ aid, b }) => { const no = mayTarget(aid), last = b.alerts[b.alerts.length - 1]; return `<tr><td><a href="#automation/${aid}">${esc(A[aid].name)}</a><span class="sub">${b.bad} of ${b.total} runs failed</span></td><td>${spark(b)}</td><td class="r nw"><b class="${b.firing ? "bad" : ""}">${used(b.used)}</b></td><td class="nw">${last ? `${last.kind === "page" ? "Paged" : "Ticket"} ${when(last.at)}` : '<span class="mute">Never</span>'}</td><td>${trial ? pc(trial) : `<select data-target="${aid}" aria-label="Target for ${esc(A[aid].name)}" ${no ? `disabled data-tip="${esc(no)}"` : ""}>${D.targets.map(t => `<option value="${t}" ${t === targetOf(aid) ? "selected" : ""}>${pc(t)}</option>`).join("")}</select>`}</td></tr>`; }).join("")}</tbody></table></div>
      <div class="key"><span><i class="tri"></i>page</span><span><i class="tri t"></i>ticket</span><span><i class="dash"></i>budget gone</span></div>`;
  }

  /* ---------- logins ---------- */
  const NOWD = Date.parse(D.now.slice(0, 10) + "T00:00:00Z");
  function logins() {
    const rank = { failing: 0, soon: 1, later: 2, none: 3 }, SPAN = 100;
    const l = D.conns.map(c => { const exp = get(S.renew, c.app) || c.expires, left = exp ? Math.round((Date.parse(exp + "T00:00:00Z") - NOWD) / DAY) : null, bad = D.incidents.find(i => i.app === c.app && D.login_causes.includes(i.cause) && failing(i)); return { ...c, exp, left, bad, level: bad ? "failing" : left == null ? "none" : left <= 7 ? "soon" : "later" }; }).sort((x, y) => rank[x.level] - rank[y.level] || (x.left ?? 1e4) - (y.left ?? 1e4) || x.app.localeCompare(y.app));
    const n = k => l.filter(c => c.level === k).length, no = noPerm("connection.renew");
    const soonest = l.find(c => c.level === "soon");
    const row = c => `<div class="login"><div><b>${esc(c.app)}</b><div class="s mute">${esc(c.account)}</div></div><div class="lw ${c.level}">${c.level === "failing" ? '<u style="left:0"></u><span class="bad" style="left:0">Failing now</span>' : c.left == null ? '<i style="width:100%"></i>' : `<i style="width:${Math.min(80, c.left / SPAN * 80)}%"></i><u style="left:${Math.min(80, c.left / SPAN * 80)}%"></u><span style="left:${Math.min(80, c.left / SPAN * 80)}%">${plural(c.left, "day")}</span>`}</div><div class="st2 s dim">${c.bad ? `<a href="#incident/${c.bad.id}">${esc(D.causes[c.bad.cause][0])}</a>` : `${c.level === "none" ? "Runs" : "Would stop"} ${c.used_by.map(a => `<a href="#automation/${a}">${esc(A[a].name)}</a>`).join(", ")}`}</div><div class="go2 r">${c.bad ? `<a class="btn" href="#incident/${c.bad.id}">Fix</a>` : c.left != null ? `<button class="btn ${c === soonest ? "go" : ""}" data-renew="${esc(c.app)}" ${no ? "disabled" : ""}>Renew<span class="vh"> ${esc(c.app)}</span></button>` : ""}</div></div>`;
    const rest = l.filter(c => c.level === "none");
    return `<header class="top"><h1 class="vh">Logins</h1><div class="nums"><span><b class="${n("failing") ? "bad" : ""}">${n("failing")}</b>failing</span><span><b>${n("soon")}</b>lapse this week</span><span><b>${n("later")}</b>later</span></div></header>${no ? `<p class="why" style="margin-bottom:12px">${esc(no)}</p>` : ""}${l.filter(c => c.level !== "none").map(row).join("")}<details><summary>${rest.length} that don't lapse</summary>${rest.map(row).join("")}</details>`;
  }

  /* ---------- automation, run, settings ---------- */
  const missing = (w, href, l) => `<div class="empty"><b>No such ${w}</b><a href="${href}">${l}</a></div>`;
  const RUN = { success: "Fine", error: '<span class="bad">Failed</span>', filtered: "Filtered out" };
  function automation(aid) {
    const a = get(A, aid); if (!a) return missing("automation", "#wall", "Back to the wall");
    const h = D.health[aid], incs = h.incidents.map(x => INC[x]), b = budgetOf(aid), cs = marksOf(aid).slice().reverse(), rs = [...D.recent[aid] || [], ...incs.flatMap(i => i.runs).slice(-10)].map(r => D.runs[r]).sort((x, y) => y.at.localeCompare(x.at)).slice(0, 14);
    return `<div class="crumb"><a href="#wall">Wall</a></div><header class="head"><h1>${esc(a.name)}</h1></header><div class="facts"><span>${PLATFORM[a.platform]}</span><span>Owner <b>${esc(D.people[a.owner][0])}</b></span><span><b>${h.runs}</b> runs this week</span><span>${a.schedule ? `Daily at <b>${a.schedule}</b>` : `About <b>${a.per_day}</b> a day`}</span><span><a href="#budgets">Error budget</a> <b>${used(b.used)}</b> used</span></div>
      <section class="sec"><div class="wire" data-wire="${aid}">${wire(aid)}</div><div class="axis" style="display:block"><div class="days" aria-hidden="true">${DAYS.map(d => `<span>${d}</span>`).join("")}</div></div></section><section class="sec"><h2>Steps</h2>${path(a.steps)}</section>
      <div class="cols"><div><section class="sec"><h2>Incidents</h2><ul class="plain">${incs.map(i => `<li><a href="#incident/${i.id}">${esc(D.causes[i.cause][0])}</a><span class="sub">${plural(count(i), "run")}, ${label(i).toLowerCase()}</span></li>`).join("") || '<li class="dim">None this week</li>'}</ul></section><section class="sec"><h2>Changes</h2><ul class="plain">${cs.map(c => `<li>${esc(c.what)}<span class="sub">${esc(c.who)}, ${when(c.at)}</span></li>`).join("") || '<li class="dim">None this week</li>'}</ul></section></div>
      <section class="sec"><h2>Latest runs</h2><table><tbody>${rs.map(r => `<tr class="lnk" data-go="#run/${r.id}"><td><a class="t" href="#run/${r.id}">${r.id}</a></td><td class="dim">${when(r.at)}</td><td>${RUN[r.status]}</td></tr>`).join("")}</tbody></table></section></div>`;
  }
  function runView(id) {
    const r = get(D.runs, id); if (!r) return missing("run in this demo", "#wall", "Back to the wall");
    const inc = D.incidents.find(i => i.runs.includes(id)), ST = { ok: "Done", error: '<span class="bad">Failed</span>', skipped: "Didn't run", filtered: "Filtered out" }, js = o => esc(JSON.stringify(o, null, 1));
    return `<div class="crumb"><a href="${inc ? `#incident/${inc.id}` : `#automation/${r.automation}`}">${inc ? inc.id : esc(A[r.automation].name)}</a></div><header class="head"><h1>${id}</h1><p class="sub"><a href="#automation/${r.automation}">${esc(A[r.automation].name)}</a></p></header><div class="facts"><span>${when(r.at)}</span><span>${RUN[r.status]}</span><span class="mono">${esc(r.trigger)}</span></div>${r.steps.map((s, k) => `<section class="sec"><div class="hd"><h2>${k + 1}. ${esc(s.app)} <span class="dim" style="font-weight:400">${esc(s.action)}</span></h2><span class="s nw">${ST[s.status]}${s.ms ? ` <span class="mute">${s.ms} ms</span>` : ""}</span></div>${s.error ? `<div class="err mono">${s.error.http ? `${s.error.http}: ` : ""}${esc(s.error.message)}</div>` : ""}<div class="cols"><div><span class="s mute">In</span><pre tabindex="0">${js(s.input)}</pre></div><div><span class="s mute">Out</span><pre tabindex="0">${js(s.output)}</pre></div></div></section>`).join("")}`;
  }
  const quietAt = h => { const [a, b] = S.quiet; return a > b ? h >= a || h < b : a <= h && h < b; };
  const routeOf = i => { const r = S.rules[i.severity], held = r.channel !== "digest" && !r.ignore_quiet && quietAt(+i.first.slice(11, 13)); return { channel: r.channel, mention: r.mention_owner ? D.people[A[i.automation].owner][0] : null, when: r.channel === "digest" ? "Morning digest" : held ? `Held until ${String(S.quiet[1]).padStart(2, "0")}:00` : "Right away" }; };
  const SETTINGS = { alerts: "Alerts", sources: "Sources", admin: "Access", jobs: "Jobs", log: "Activity", proof: "Checks" }, FN = { alerts: "alerts", sources: "sources", admin: "access", jobs: "jobs", log: "activity", proof: "checks" };
  function settings(v, id) {
    return `<h1 class="vh">Settings</h1><div class="set"><nav aria-label="Settings">${Object.entries(SETTINGS).map(([k, l]) => `<a href="#${k}" ${k === v ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</nav><div>${window.TripwireOps[FN[v]]({ D, S, esc, sev, can, routeOf, when, clock, nameOf, sel: get(INC, id) ? id : D.incidents[0].id })}</div></div>`;
  }

  /* ---------- shell ---------- */
  const svg = d => `<svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">${d}</svg>`;
  const ICON = { play: svg('<path d="M5 3l10 6-10 6z" fill="currentColor" stroke="none"/>'), pause: svg('<path d="M6 3v12M12 3v12"/>'), left: svg('<path d="M11 4L6 9l5 5"/>'), right: svg('<path d="M7 4l5 5-5 5"/>'), find: svg('<circle cx="8" cy="8" r="5"/><path d="M12 12l4 4"/>'), mark: '<svg width="26" height="18" viewBox="0 0 26 18" fill="none" stroke="currentColor" stroke-width="3" aria-hidden="true"><path d="M0 11h8l4-9 4 9h10"/></svg>' };
  const VIEWS = { wall: "Wall", incidents: "Incidents", changes: "Changes", budgets: "Budgets", connections: "Logins", alerts: "Settings" };
  const ALIAS = { settings: "alerts", logins: "connections", activity: "log", access: "admin", checks: "proof" };
  const here = () => { const [v, id] = location.hash.slice(1).split("/").map(x => { try { return decodeURIComponent(x); } catch (e) { return x; } }); return [get(ALIAS, v) || v || "wall", id]; };
  const DRAW = { wall, incidents, incident, repair: bench, changes, budgets, connections: logins, automation, run: runView, report };
  function dock(v) {
    const on = has(SETTINGS, v) ? "alerts" : { incident: "incidents", repair: "incidents", report: "incidents", automation: "wall", run: "incidents" }[v] || v, n = D.incidents.filter(isOpen).length;
    $("#dock").innerHTML = `<div class="bar1"><a class="brand" href="#wall">${ICON.mark}<span>Tripwire</span></a><div class="side"><button class="icon find" data-find aria-label="Find">${ICON.find}</button><select id="user" aria-label="Working as">${Object.entries(U).map(([u, x]) => `<option value="${u}" ${u === S.user ? "selected" : ""}>${esc(x.name)}, ${esc(x.role.toLowerCase())}</option>`).join("")}</select><button class="txt s" data-menu aria-expanded="false" aria-controls="menu">Demo data</button></div></div><nav aria-label="Main">${Object.entries(VIEWS).map(([k, l]) => `<a class="to" href="#${k}" ${k === on ? 'aria-current="page"' : ""}>${l}${k === "incidents" && n ? `<small>${n}</small>` : ""}</a>`).join("")}</nav>`;
  }
  let lastView = null;
  function render() {
    const [v, id] = here(), draw = get(DRAW, v), a = document.activeElement, mem = a && a !== document.body ? ["id", "data-a", "data-target", "data-rule", "data-quiet", "data-filter", "data-ch", "data-trial", "data-cause", "data-renew", "data-edit"].filter(k => a.hasAttribute(k)).map(k => `[${k}="${CSS.escape(a.getAttribute(k))}"]`).join("") + (a.dataset.k ? `[data-k="${a.dataset.k}"]` : "") : "";
    document.documentElement.dataset.theme = S.theme;
    if (v !== "wall" && slot !== SLOTS - 1) slot = SLOTS - 1;
    $("#main").innerHTML = draw ? draw(id) : has(SETTINGS, v) ? settings(v, id) : missing("page", "#wall", "Back to the wall");
    dock(v);
    const h = $("#main h1"); document.title = `${h ? h.textContent : "Tripwire"} | Tripwire`;
    const to = `${v}/${id || ""}`;
    if (lastView !== null && lastView !== to && !(v === "alerts" && lastView.startsWith("alerts/"))) { scrollTo(0, 0); $("#main").focus({ preventScroll: true }); }
    else if (mem && document.activeElement === document.body) ($(mem) || $(".act-box .btn, .act-box input") || $("#main")).focus({ preventScroll: true });
    if (v === "alerts" && id && lastView !== to) $("#message").scrollIntoView({ block: "center" });
    if (lastView !== to) allRuns = false;
    lastView = to; tip();
  }
  const PAGES = [...Object.entries(VIEWS).filter(([k]) => k !== "alerts").map(([k, l]) => [l, "", `#${k}`]), ...Object.entries(SETTINGS).map(([k, l]) => [l, "Settings", `#${k}`]), ...D.incidents.map(i => [D.causes[i.cause][0], i.id, `#incident/${i.id}`, A[i.automation].name]), ...Object.values(A).map(a => [a.name, PLATFORM[a.platform], `#automation/${a.id}`, a.steps.map(s => s.app).join(" ")]), ...Object.keys(D.runs).map(r => [r, "Run", `#run/${r}`])];
  function find() {
    const d = $("#dlg"); let on = 0;
    d.className = "find"; d.removeAttribute("aria-labelledby"); d.setAttribute("aria-label", "Find");
    d.innerHTML = `<input type="text" role="combobox" aria-expanded="true" aria-controls="hits" aria-label="Find a page, incident, automation or run" placeholder="Incident, automation, app or run" autocomplete="off"><ul id="hits" role="listbox"></ul>`;
    const q = $("input", d), draw = () => { const w = q.value.toLowerCase().trim().split(/\s+/), l = PAGES.filter(p => (q.value.trim() || p[1] !== "Run") && w.every(x => p.join(" ").toLowerCase().includes(x))).slice(0, 12); on = Math.max(0, Math.min(on, l.length - 1)); $("#hits").innerHTML = l.map((p, k) => `<li role="option" id="h${k}" aria-selected="${k === on}" class="${k === on ? "on" : ""}"><a href="${p[2]}" tabindex="-1">${esc(p[0])}<span>${esc(p[1])}</span></a></li>`).join("") || '<li class="dim" style="padding:12px">Nothing found</li>'; q.setAttribute("aria-activedescendant", `h${on}`); const el = $("#hits .on"); if (el) el.scrollIntoView({ block: "nearest" }); };
    q.oninput = () => { on = 0; draw(); };
    q.onkeydown = e => { if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); on += e.key === "ArrowDown" ? 1 : -1; draw(); } if (e.key === "Enter") { const a = $("#hits .on a"); if (a) { e.preventDefault(); d.close(); location.hash = a.getAttribute("href"); } } };
    $("#hits").onclick = () => d.close();
    draw(); d.showModal(); q.focus();
  }
  function menu(open) {
    const m = $("#menu"), b = $("[data-menu]"); m.hidden = !open; b.setAttribute("aria-expanded", open);
    if (open) { m.innerHTML = `<p class="s dim">A made-up company with simulated apps. Replays run faster than real ones.</p><ul><li><a class="txt" href="${GITHUB}">Code on GitHub</a></li><li><button class="txt" data-theme-to="${S.theme === "dark" ? "light" : "dark"}">${S.theme === "dark" ? "Light" : "Dark"} theme</button></li><li><button class="txt" data-reset>Start over</button></li></ul>`; $("a", m).focus(); }
  }
  function tip(text, x, y) {
    const t = $("#tip"); t.hidden = !text; if (!text) return;
    t.textContent = text; const w = t.offsetWidth, h = t.offsetHeight;
    t.style.left = `${Math.max(8, Math.min(innerWidth - w - 8, x - w / 2))}px`; t.style.top = `${y - h - 10 < 4 ? y + 18 : y - h - 10}px`;
  }

  document.addEventListener("click", e => {
    const t = e.target.closest("a,button,tr[data-go]"), m = $("#menu");
    if (!m.hidden && !e.target.closest("#menu,[data-menu]")) menu(false);
    const w = !t && e.target.closest(".row [data-wire]");
    if (w) { location.hash = ($(".prob", w.parentNode) || $(".name", w.parentNode)).getAttribute("href"); return; }
    if (!t) return;
    const d = t.dataset;
    if ("skip" in d) { e.preventDefault(); return $("#main").focus(); }
    if (t.tagName === "TR") { location.hash = d.go; return; }
    if (t.tagName === "A") return;
    if ("x" in d) return $("#dlg").close();
    if ("play" in d) return play();
    if ("find" in d) return find();
    if ("menu" in d) return menu(m.hidden);
    if (d.themeTo) { S.theme = d.themeTo; save(); render(); return menu(false); }
    if ("reset" in d) { const before = JSON.stringify(S), theme = S.theme; running = null; S = { ...fresh(), theme }; save(); render(); menu(false); return toast("Demo started over.", () => { S = JSON.parse(before); Object.values(S.inc).forEach(st => { if (st.status === "running") st.status = "stopped"; }); save(); render(); }); }
    if (d.as) { S.user = d.as; save(); return render(); }
    if (d.a) return act(d.a);
    if ("cause" in d) { const id = here()[1], c = d.cause; return change(c === "none" ? "Noted: none of these changes." : c ? "Cause confirmed." : "Taken back.", () => { S.inc[id].cause = c ? { change: c, by: S.user, at: now() } : null; log(id, c === "none" ? "said none of the changes caused it" : c ? `confirmed the cause: ${CHG[c].what}` : "took back the confirmed cause"); }); }
    if (d.filter) { filter = d.filter; return render(); }
    if (d.ch) { chFilter = d.ch; return render(); }
    if ("trial" in d) { trial = d.trial; return render(); }
    if ("all" in d) { allRuns = true; $("#grid").innerHTML = grid(INC[here()[1]]); return $("#grid .scroll").focus(); }
    if (d.copy) { const md = R.render(factsOf(d.copy)); return (navigator.clipboard ? navigator.clipboard.writeText(md) : Promise.reject()).then(() => toast("Report copied as Markdown."), () => toast("The browser blocked copying. Download it instead.")); }
    if (d.save) { const a = document.createElement("a"), u = URL.createObjectURL(new Blob([R.render(factsOf(d.save))], { type: "text/markdown" })); a.href = u; a.download = `${d.save}.md`; a.click(); return setTimeout(() => URL.revokeObjectURL(u), 1000); }
    if ("review" in d) return review();
    if (d.use) { S.inc[benchId()].edits[d.use] = d.v; save(); return render(); }
    if (d.drop) { const id = benchId(); return ask("Drop this record", "Why can it be dropped?", "Drop record", v => change("Record dropped.", () => { S.inc[id].discarded[d.drop] = { by: S.user, reason: v }; log(id, `dropped ${d.drop}: ${v}`); settle(id); })); }
    if (d.renew) return change(`${d.renew} renewed for 180 days.`, () => { S.renew[d.renew] = new Date(NOWD + 180 * DAY).toISOString().slice(0, 10); log(null, `renewed the ${d.renew} login`); });
  });
  document.addEventListener("change", e => {
    const t = e.target, d = t.dataset;
    if (t.id === "user") { S.user = t.value; save(); return render(); }
    if ("notify" in d) { S.inc[here()[1]].notify = t.checked; save(); return render(); }
    if (d.target) { const no = mayTarget(d.target); if (no) return toast(no); const v = t.value; return change(`${A[d.target].name}: target is ${pc(v)}.`, () => { S.targets[d.target] = v; log(null, `set the target of ${A[d.target].name} to ${pc(v)}`); }); }
    if ((d.rule || d.quiet) && can("settings.edit")) return change("Rule changed.", () => { if (d.rule) S.rules[d.rule][d.k] = t.type === "checkbox" ? t.checked : t.value; else S.quiet[+d.quiet] = +t.value; log(null, "changed the alert rules"); });
  });
  document.addEventListener("input", e => {
    const t = e.target;
    if (t.classList.contains("scrub")) { if (player) play(); return setSlot(+t.value); }
    if (t.dataset.edit) { const id = benchId(); S.inc[id].edits[t.dataset.edit] = t.value; save(); const l = benchRows(id), x = l.find(r => r.run === t.dataset.edit), n = l.filter(r => !r.done && r.ok).length, b = $("[data-review]"); t.classList.toggle("nope", !!x.val && !x.ok); $(`#w${x.run}`).innerHTML = why(x); b.textContent = `Review ${plural(n, "correction")}`; b.disabled = !n; }
  });
  document.addEventListener("keydown", e => {
    const typing = e.target.closest("input,select,textarea,dialog");
    if (e.key === "Escape" && !$("#menu").hidden) { menu(false); return $("[data-menu]").focus(); }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (!$("#dlg").open) find(); return; }
    if (e.key === "Enter" && e.target.id === "note") { e.preventDefault(); return act("verify"); }
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "/") { e.preventDefault(); return find(); }
    if (e.key === " " && here()[0] === "wall" && !e.target.closest("button,a")) { e.preventDefault(); return play(); }
    if (e.key === "j" || e.key === "k") { const l = $$("#main .prob, #main a.t"), n = l.indexOf(document.activeElement) + (e.key === "j" ? 1 : -1); if (l.length) l[Math.max(0, Math.min(l.length - 1, n))].focus(); }
  });
  const hover = e => { const w = e.target.closest && e.target.closest("[data-wire]"), t = e.target.closest && e.target.closest("[data-tip]"); if (w) { const r = w.getBoundingClientRect(), k = Math.max(0, Math.min(SLOTS - 1, Math.floor((e.clientX - r.left) / r.width * SLOTS))); return tip(k <= slot ? slotTip(w.dataset.wire, k) : "", e.clientX, r.top); } if (t) { const r = t.getBoundingClientRect(); return tip(t.dataset.tip, r.left + r.width / 2, r.top); } tip(); };
  document.addEventListener("pointermove", hover); document.addEventListener("focusin", e => { if (e.target.closest("[data-tip]")) hover(e); else tip(); }); document.addEventListener("scroll", () => tip(), { passive: true });
  window.addEventListener("hashchange", render);
  render();
})();
