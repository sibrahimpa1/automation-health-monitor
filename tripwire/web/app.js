/* Tripwire's console. The rules are ports of the Python ones (gate.js, repair.js, report.js) and tests hold them equal;
   replay results, suspects and budgets were worked out by the Python when the page was built. */
(function () {
  "use strict";
  const icon = window.icon, $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const has = (o, k) => Object.prototype.hasOwnProperty.call(o, k), get = (o, k) => k != null && has(o, k) ? o[k] : null;
  const KEY = "tripwire-v4", A = D.automations, U = D.svc.users, INC = Object.fromEntries(D.incidents.map(i => [i.id, i])), CHG = Object.fromEntries(D.changes.map(c => [c.id, c]));
  const R = window.TripwireReport, ctx = { blocking: D.blocking, automations: A, roles: D.roles, people: D.people };
  const SLOTS = 28, SLOT = 6 * 36e5, T0 = Date.parse(D.start + "T00:00:00Z"), WEEK = SLOTS * SLOT, DAY = 864e5, DAYS = ["Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon"];
  const GITHUB = "https://github.com/sibrahimpa1/automation-health-monitor";
  const PLATFORM = { zapier: "Zapier", make: "Make", n8n: "n8n" };

  /* ---------- state ---------- */
  const blank = () => ({ status: "open", fix_verified: false, proposed_by: null, approved_by: null, failed: 0, episode: 1, handled: [], repaired: {}, discarded: {}, blocked: null, cause: null, attempts: 0, log: [], notify: false, planned: false, unlocked: false, res: null, edits: {} });
  const fresh = () => ({ user: "theo", theme: "light", t: 0, rules: JSON.parse(JSON.stringify(D.rules)), quiet: D.quiet.slice(), renew: {}, targets: {}, watch: {}, log: [], inc: Object.fromEntries(D.incidents.map(i => [i.id, blank()])) });
  let S = fresh(), filter = "open", chFilter = "all", trial = "", slot = SLOTS - 1, player = null, allRuns = false, pick = null, show = "all", tab = "cause", start = 0, drilled = ["A-04", "blank:amount_cents"];
  const running = {};       // {incident: token} for the replays this tab drives
  const stored = text => { try { const o = JSON.parse(text); return o && has(U, o.user) && D.incidents.every(i => has(o.inc, i.id)) ? o : null; } catch (e) { return null; } };
  try { S = { ...S, ...stored(localStorage.getItem(KEY)) }; } catch (e) { /* no storage: start fresh */ }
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
  const sev = s => `<span class="badge ${{ P1: "bad", P2: "warn" }[s] || ""}">${s}</span>`;
  const top = id => { const s = D.suspects[id][0]; return s && ["likely", "possible"].includes(s.verdict) ? s : null; };
  const targetOf = aid => S.targets[aid] || String(D.budgets[aid].saved), budgetOf = (aid, t) => D.budgets[aid].at[t || targetOf(aid)];

  /* ---------- small parts ---------- */
  const chip = (ic, text) => `<h2 class="chip"><span class="ico">${icon(ic)}</span>${text}</h2>`;
  const sq = (ic, cls = "") => `<span class="sq ${cls}">${icon(ic)}</span>`;
  const badge = (text, cls = "", ic = "") => `<span class="badge ${cls}">${ic ? icon(ic, "sm") : ""}${text}</span>`;
  const pill = i => failing(i) ? badge("Failing now", "bad") : isOpen(i) ? badge("To recover", "warn") : badge(label(i), S.inc[i.id].status === "resolved" ? "good" : "");
  const tone = i => failing(i) ? "bad" : isOpen(i) ? "warn" : "good";
  const seg = (attr, on, o, name) => `<div class="seg" role="group" aria-label="${name}">${Object.entries(o).map(([k, l]) => `<button data-${attr}="${k}" aria-pressed="${on === k}">${l}</button>`).join("")}</div>`;
  const head = (title, sub, right = "") => `<header class="head"><div class="grow"><h1>${title}</h1>${sub ? `<p>${sub}</p>` : ""}</div>${right}</header>`;
  const back = (href, text, right = "") => `<div class="crumb"><a class="back" href="${href}">${icon("left", "sm")}${text}</a>${right ? `<div class="end">${right}</div>` : ""}</div>`;
  const empty = (ic, title, more = "") => `<div class="empty">${sq(ic)}<b>${title}</b>${more}</div>`;
  const initials = n => n.split(" ").map(x => x[0]).join("").slice(0, 2);
  const beforeAfter = c => c.before != null || c.after != null ? `<div class="ba"><span>${esc(c.before || "nothing")}</span>${icon("go", "sm")}<span class="b">${esc(c.after || "nothing")}</span></div>` : "";

  /* ---------- toasts, undo, dialogs ---------- */
  function toast(text, undo) {
    const t = document.createElement("div"), m = document.createElement("span");
    t.className = "toast"; m.textContent = text; t.append(m);
    if (undo) { $$("#toasts .toast").forEach(x => x.remove()); const b = document.createElement("button"); b.textContent = "Undo"; b.onclick = () => { undo(); t.remove(); }; t.append(b); }
    $("#toasts").append(t);
    setTimeout(() => t.remove(), undo ? 9000 : 4000);
  }
  function change(text, fn) {
    // undo puts back only what this changed, and only while it is still as this left it: another replay may be running
    const parts = o => Object.fromEntries([...Object.entries(o.inc).map(([k, v]) => [`inc/${k}`, v]), ...["rules", "quiet", "renew", "targets", "watch", "log"].map(k => [k, o[k]])].map(([k, v]) => [k, JSON.stringify(v)]));
    const a = parts(S); fn(); const b = parts(S), hit = Object.keys(a).filter(k => a[k] !== b[k]);
    save(); render();
    toast(text, () => {
      const c = parts(S);
      if (hit.some(k => c[k] !== b[k])) return toast("It has changed since, so this can't be undone.");
      hit.forEach(k => { const id = k.split("/")[1], v = JSON.parse(a[k]); if (id) S.inc[id] = v; else S[k] = v; });
      save(); render();
    });
  }
  function ask(title, field, button, done) {
    const d = $("#dlg"); d.className = "";
    d.innerHTML = `<form method="dialog"><h2 id="dt">${esc(title)}</h2><label class="f" for="why">${esc(field)}</label><input class="field" type="text" id="why" required maxlength="200" autocomplete="off"><div class="end-row"><button type="button" class="btn" data-x>Cancel</button><button class="btn primary">${esc(button)}</button></div></form>`;
    d.setAttribute("aria-labelledby", "dt"); d.showModal(); $("#why").focus();
    $("form", d).onsubmit = e => { e.preventDefault(); const v = $("#why").value.trim(); if (!v) return; d.close(); done(v); };
  }

  /* ---------- the uptime strip ---------- */
  const at = t => (Date.parse(t.slice(0, 19).padEnd(19, ":00") + "Z") - T0) / WEEK * 100, slotOf = t => Math.min(SLOTS - 1, Math.max(0, Math.floor((Date.parse(t.slice(0, 16) + ":00Z") - T0) / SLOT)));
  const marksOf = aid => D.changes.filter(c => c.automation === aid || D.health[aid].incidents.some(id => { const s = top(id); return s && s.change === c.id; }));
  const missedIn = (i, k) => i && i.missed ? i.missed.filter(t => slotOf(t) === k).length : 0;
  function wire(aid, until = SLOTS - 1) {
    const h = D.health[aid], i = INC[h.incidents[0]], live = until === SLOTS - 1, marks = new Set(marksOf(aid).map(c => slotOf(c.at)));
    const broken = i && (live ? failing(i) : slotOf(i.last) >= until || i.ongoing), settled = i && live && !isOpen(i);
    return h.buckets.map(([ok, b], k) => {
      if (k > until) return '<i class="z"></i>';
      const bad = b + missedIn(i, k), kind = bad ? (settled ? "d" : broken ? "x" : "o") : ok ? "" : "n";
      return `<i class="${kind}${marks.has(k) ? " c" : ""}"${bad && !settled ? ` style="--p:${Math.max(30, Math.round(bad / (ok + bad) * 100))}%"` : ""}></i>`;
    }).join("");
  }
  const slotName = k => `${DAYS[Math.floor(k / 4)]} ${String(k % 4 * 6).padStart(2, "0")}:00`;
  function slotTip(aid, k) {
    const h = D.health[aid].buckets[k], miss = missedIn(INC[D.health[aid].incidents[0]], k), c = marksOf(aid).filter(x => slotOf(x.at) === k);
    return `${slotName(k)}: ${miss ? "scheduled run missed" : h[1] ? `${h[1]} of ${h[0] + h[1]} runs failed` : h[0] ? plural(h[0], "run") + ", all fine" : "no runs"}${c.length ? ". " + c.map(x => `${when(x.at)} ${x.what}`).join(". ") : ""}`;
  }
  const dayRow = `<div class="days" aria-hidden="true">${DAYS.map(d => `<span>${d}</span>`).join("")}</div>`;
  const key = o => `<div class="key">${o.map(([c, l]) => `<span><i ${c ? `style="--c:var(--${c})"` : 'class="ch"'}></i>${l}</span>`).join("")}</div>`;

  /* ---------- what comes next, for the person working ---------- */
  function stepOf(i) {
    const id = i.id, st = S.inc[id], p = planOf(id), s = st.status;
    return ["resolved", "closed"].includes(s) ? "done" : s === "open" ? "ack" : has(D.repair, id) ? "bench" : st.blocked ? "blocked" : s === "running" ? "running" : s === "stopped" ? "halted" : D.blocking.includes(i.cause) && !st.fix_verified ? "fix" : !p ? "plan" : p.risky && !st.approved_by ? "approve" : "run";
  }
  const NEXT = { ack: ["ack", "Take"], bench: ["bench", "Correct"], blocked: ["verify", "Fix"], fix: ["verify", "Fix"], plan: ["plan", "Plan"], approve: ["approve", "Approve"], run: ["run", "Replay"], halted: ["run", "Continue"], running: ["halt", "Watch"] };
  function todo() {
    const l = D.incidents.filter(isOpen).map(i => ({ i, k: stepOf(i) })).filter(({ i, k }) => !(k === "bench" ? noPerm("records.repair") : whyNot(i.id, NEXT[k][0])));
    return l.sort((a, b) => (a.k === "ack") - (b.k === "ack"));
  }

  /* ---------- overview ---------- */
  const TOTAL = Array.from({ length: SLOTS }, (_, k) => Object.keys(A).reduce(([g, b], aid) => { const [x, y] = D.health[aid].buckets[k]; return [g + x, b + y + missedIn(INC[D.health[aid].incidents[0]], k)]; }, [0, 0]));
  const atLabel = () => slot === SLOTS - 1 ? "Now" : `${DAYS[Math.floor(slot / 4)]} ${String(slot % 4 * 6 + 6).padStart(2, "0")}:00`;
  function groups() {
    const live = slot === SLOTS - 1, g = { bad: [], left: [], ok: [] };
    for (const aid of Object.keys(A)) {
      const i = INC[D.health[aid].incidents[0]], known = i && slotOf(i.first) <= slot && (live ? isOpen(i) : true);
      const on = known && (live ? failing(i) : i.ongoing || slotOf(i.last) >= slot);
      g[on ? "bad" : known ? "left" : "ok"].push([aid, known ? i : null]);
    }
    const byWeight = (x, y) => x[1].severity.localeCompare(y[1].severity) || y[1].value_cents - x[1].value_cents || count(y[1]) - count(x[1]);
    g.bad.sort(byWeight); g.left.sort(byWeight);
    return g;
  }
  const GROUP = { bad: ["Failing", "bad"], left: ["To recover", "warn"], ok: ["Healthy", "good"] };
  function rows() {
    const g = groups(), row = ([aid, i], k) => { const h = D.health[aid], bad = h.failed + (i && i.missed ? i.missed.length : 0); return `<button class="strip" data-pick="${aid}" aria-pressed="${pick === aid}"><span><b>${esc(A[aid].name)}</b><span class="sub">${i ? esc(D.causes[i.cause][0]) : `${PLATFORM[A[aid].platform]}, ${plural(h.runs, "run")}`}</span></span><span class="wire" data-wire="${aid}">${wire(aid, slot)}</span><span class="st">${badge(k === "ok" ? "Healthy" : `${bad} ${i && i.missed ? "missed" : "failed"}`, GROUP[k][1])}</span></button>`; };
    return Object.keys(GROUP).filter(k => g[k].length && (show === "all" || show === k)).map(k => g[k].map(x => row(x, k)).join("")).join("") || empty("check", { bad: "Nothing is failing", left: "Nothing to recover", ok: "Nothing is healthy" }[show]);
  }
  function chart() {
    const most = Math.max(...TOTAL.map(([a, b]) => a + b)), step = most > 80 ? 40 : 20, ceil = Math.ceil(most / step) * step;
    return `<div class="plot">${[1, .5].map(f => `<div class="grid" style="top:${100 - f * 100}%"><span>${ceil * f}</span></div>`).join("")}<div class="bars">${TOTAL.map(([g, b], k) => `<button tabindex="-1" class="${k > slot ? "off" : ""}" data-slot="${k}" data-tip="${slotName(k)}: ${b ? `${b} of ${g + b} runs failed` : `${plural(g, "run")}, all fine`}" aria-label="${slotName(k)}">${b ? `<i class="x" style="height:${b / ceil * 100}%"></i>` : ""}<i style="height:${g / ceil * 100}%"></i></button>`).join("")}</div></div>${dayRow}
      <div class="play"><button class="btn sm sq40" data-play aria-label="Play the week">${icon(player ? "pause" : "play")}</button><input class="scrub" type="range" min="0" max="${SLOTS - 1}" value="${slot}" aria-label="Point in the week" aria-valuetext="${atLabel()}"><output id="at">${atLabel()}</output></div>`;
  }
  function panel() {
    const aid = pick, i = INC[D.health[aid].incidents[0]], a = A[aid], known = i && slotOf(i.first) <= slot;
    if (!known) { const h = D.health[aid], b = budgetOf(aid); return `<section class="card hero" aria-label="Selected automation">${badge("Healthy")}<h2>${esc(a.name)}</h2><p class="muted">${PLATFORM[a.platform]}, ${esc(D.people[a.owner][0])}</p><div class="facts2"><div><b>${h.runs}</b><span>runs this week</span></div><div><b>${used(b.used)}</b><span>of the budget used</span></div></div><div class="acts"><a class="btn" href="#automation/${aid}">Open</a></div></section>`; }
    const s = top(i.id), c = s && CHG[s.change], free = !whyNot(i.id, "ack");
    return `<section class="card hero" aria-label="Selected incident">${badge(`${i.severity}, ${failing(i) ? "failing now" : isOpen(i) ? "to recover" : label(i).toLowerCase()}`)}<h2>${esc(D.causes[i.cause][0])}</h2><p class="muted">${esc(a.name)}</p>
      <div class="facts2"><div><b>${count(i)}</b><span>${i.missed ? "missed" : "failed"} runs</span></div><div><b>${i.value_cents ? money(i.value_cents) : R.span(i.first, i.ongoing ? D.now : i.last)}</b><span>${i.value_cents ? "at stake" : i.ongoing ? "so far" : "long"}</span></div></div>
      ${c ? `<p class="s13"><b>${s.verdict === "likely" ? "Probably" : "Possibly"}:</b> ${esc(c.what)}</p>` : ""}<div class="acts">${S.inc[i.id].status === "open" && free ? `<button class="btn" data-take="${i.id}">Take it</button><a class="btn ghost" href="#incident/${i.id}">Open</a>` : `<a class="btn" href="#incident/${i.id}">Open incident</a>`}</div></section>`;
  }
  function wall() {
    const open = D.incidents.filter(isOpen), bad = open.filter(failing), lost = open.reduce((s, i) => s + count(i), 0), worth = open.reduce((s, i) => s + i.value_cents, 0), free = open.filter(i => S.inc[i.id].status === "open").length, g = groups();
    if (!pick || !has(A, pick)) pick = [...g.bad, ...g.left, ...g.ok][0][0];
    const [good, failed] = TOTAL.reduce((s, x) => [s[0] + x[0], s[1] + x[1]], [0, 0]), l = todo();
    const tile = (c, l2, v, b, hot) => `<div class="tile ${hot ? "hot" : ""}"><div class="label"><span class="dot" style="--c:var(--${c})"></span>${l2}</div><div class="row"><span class="value">${v}</span>${b}</div></div>`;
    return `${head("Overview", open.length ? `${bad.length ? `${bad.length} failing now` : "Nothing failing now"}, ${plural(open.length, "incident")} open` : "Every automation is healthy")}
      <section class="card pulse"><div><div class="label">Good runs this week</div><div class="row two-l"><span class="value">${(good / (good + failed) * 100).toFixed(1)}%</span>${badge(`${failed} of ${good + failed} failed`, "bad")}</div>${chart()}</div>
        <div class="tiles">${tile("down", "Failing now", bad.length, bad.length ? badge(`${bad.filter(i => i.severity === "P1").length} P1`, "bad") : badge("Clear", "good"), bad.length)}${tile("left", "Runs to recover", lost, badge(plural(open.length, "incident")))}${tile("a1b", "At stake", money(worth), "")}${tile("muted", "Not taken", free, free ? badge("Unassigned", "warn") : badge("All taken", "good"))}</div></section>
      <div class="g g-side"><section class="card flush"><div class="card-head">${chip("rows", "Automations")}<div class="end">${seg("show", show, { all: "All", ...Object.fromEntries(Object.entries(GROUP).map(([k, v]) => [k, `${v[0]} <small>${g[k].length}</small>`])) }, "Show")}</div></div><div class="strips" id="rows">${rows()}</div><div class="pad" style="padding-top:0">${key([["up", "Fine"], ["down", "Failing"], ["left", "To recover"], ["back", "Recovered"], ["none", "No runs"], ["", "Change"]])}</div></section>
        <div class="g first stick split"><div id="panel">${panel()}</div>${l.length ? `<section class="card flush"><div class="card-head">${chip("list", "Needs you")}<span class="muted small">${l.length}</span></div><div class="list">${l.slice(0, 5).map(({ i, k }) => `<div>${sq(i.cause, tone(i))}<div class="grow"><b>${esc(D.causes[i.cause][0])}</b><span class="sub">${esc(A[i.automation].name)}</span></div><a class="btn sm" href="#${k === "bench" ? "repair" : "incident"}/${i.id}">${NEXT[k][1]}<span class="vh"> ${i.id}</span></a></div>`).join("")}</div></section>` : ""}</div></div>`;
  }
  function setSlot(k) { slot = k; $("#rows").innerHTML = rows(); $("#panel").innerHTML = panel(); $("#at").textContent = atLabel(); $$(".bars button").forEach((b, n) => b.classList.toggle("off", n > k)); const r = $(".scrub"); r.value = k; r.setAttribute("aria-valuetext", atLabel()); }
  function play() {
    if (player) { clearInterval(player); player = null; } else {
      if (slot === SLOTS - 1) setSlot(0);
      player = setInterval(() => { if (!$("#rows")) { clearInterval(player); player = null; slot = SLOTS - 1; return; } setSlot(slot + 1); if (slot === SLOTS - 1) play(); }, 260);
    }
    const b = $("[data-play]"); if (b) { b.innerHTML = icon(player ? "pause" : "play"); b.setAttribute("aria-label", player ? "Pause" : "Play the week"); }
  }

  /* ---------- incidents ---------- */
  const FILTERS = { open: ["Open", isOpen], mine: ["Mine", i => isOpen(i) && (A[i.automation].owner === S.user || S.inc[i.id].log.some(e => e.who === S.user))], silent: ["No error raised", silent], done: ["Done", i => !isOpen(i)], all: ["All", () => true] };
  const STAGES = { free: ["Not taken", i => S.inc[i.id].status === "open", "bell"], work: ["Being fixed", i => ["ack", "bench", "fix", "blocked", "plan"].includes(stepOf(i)) && S.inc[i.id].status !== "open", "wrench"], replay: ["In replay", i => ["approve", "run", "running", "halted"].includes(stepOf(i)), "reset"], done: ["Settled", i => !isOpen(i), "check"] };
  function incidents() {
    const by = has(STAGES, filter) && filter !== "done" ? STAGES[filter][1] : FILTERS[filter][1], list = D.incidents.filter(by), all = D.incidents.length;
    return `${head("Incidents", `${plural(D.incidents.filter(isOpen).length, "incident")} open`, seg("filter", filter, Object.fromEntries(Object.entries(FILTERS).map(([k, v]) => [k, `${v[0]} <small>${D.incidents.filter(v[1]).length}</small>`])), "Show"))}
      <div class="g g4">${Object.entries(STAGES).map(([k, [l, f, ic]]) => { const x = D.incidents.filter(f), v = x.reduce((s, i) => s + i.value_cents, 0); return `<button class="card tile stage" data-filter="${k}" aria-pressed="${filter === k}"><span class="label">${icon(ic, "sm")}${l}</span><span class="row"><span class="value">${x.length}</span>${v ? badge(money(v), "accent") : ""}</span><span class="bar" style="display:block;margin-top:10px"><i style="width:${x.length / all * 100}%"></i></span></button>`; }).join("")}</div>
      <section class="card flush">${list.length ? `<div class="scroll"><table class="stackt"><thead><tr><th class="w">Problem</th><th>Likely cause</th><th class="r">Runs</th><th class="r">Value</th><th>Severity</th><th>State</th></tr></thead><tbody>${list.map(i => { const s = top(i.id), c = s && CHG[s.change], who = taker(i); return `<tr class="lnk" data-go="#incident/${i.id}"><td class="full"><div class="two-l">${sq(i.cause, tone(i))}<div><a class="t" href="#incident/${i.id}">${esc(D.causes[i.cause][0])}</a><span class="sub">${esc(A[i.automation].name)}</span></div></div></td><td class="off">${c ? `${esc(c.what)}<span class="sub">${esc(c.who)}, ${when(c.at)}</span>` : '<span class="muted">No change fits</span>'}</td><td class="r off">${count(i)}</td><td class="r off">${i.value_cents ? money(i.value_cents) : ""}</td><td class="off">${sev(i.severity)}</td><td class="full">${pill(i)}<span class="sub" style="margin-top:4px">${isOpen(i) ? (S.inc[i.id].status === "open" ? "Not taken" : `${label(i)}${who ? `, ${esc(who)}` : ""}`) : esc(who)}</span></td></tr>`; }).join("")}</tbody></table></div>` : empty("check", { open: "Nothing open", mine: "Nothing of yours is open", done: "Nothing settled yet", free: "Everything is taken", work: "Nothing is being fixed", replay: "Nothing is replaying" }[filter] || "Nothing here")}</section>`;
  }

  /* ---------- one incident ---------- */
  function path(steps, i) {
    return `<ol class="flow">${steps.map((s, k) => {
      const hit = i && k === i.step, off = i && k > i.step && !silent(i), note = !i ? { send: "Can't be unsent", write: "Safe to repeat", read: "Only reads" }[s.effect] : hit ? (i.error ? i.error.http ? `Error ${i.error.http}` : "No answer" : { silent_blank: `Writes a blank ${i.field || "field"}`, silent_filter: "Stops every run", missed_schedule: "Never started", duplicate: "Already there" }[i.cause] || "Fails here") : off ? "Didn't run" : "";
      return `<li class="${hit ? "hit" : off ? "off" : ""}">${sq(s.effect)}<b>${esc(s.app)}</b><span class="s13 muted">${esc(s.action)}</span>${note ? `<br>${badge(esc(note), hit ? "bad" : s.effect === "send" && !i ? "warn" : "")}` : ""}</li>`;
    }).join("")}</ol>`;
  }
  function suspects(i) {
    const st = S.inc[i.id], l = D.suspects[i.id], sure = st.cause, off = noPerm("cause.confirm"), near = l.filter(s => ["likely", "possible"].includes(s.verdict) || (sure && sure.change === s.change)), rest = l.filter(s => !near.includes(s));
    const V = { likely: ["Likely", "accent"], possible: ["Possible", "warn"], unlikely: ["Unlikely", ""], cleared: ["Ruled out", ""] };
    const one = s => {
      const c = CHG[s.change], yes = sure && sure.change === s.change;
      return `<div class="sus ${yes ? "yes" : ""}"><div class="top">${sq(c.kind, yes ? "good" : "")}<div class="grow"><h3>${esc(c.what)}</h3><span class="sub">${esc(c.who)}, ${when(c.at)}</span></div>${yes ? badge(`Confirmed by ${esc(first(sure.by))}`, "good", "check") : badge(...V[s.verdict])}</div>${c.before != null || c.after != null ? `<div style="margin-top:12px">${beforeAfter(c)}</div>` : ""}<ul class="ev">${s.for.map(x => `<li>${icon("check", "sm")}${esc(x)}</li>`).join("")}${s.against.map(x => `<li class="no">${icon("x", "sm")}${esc(x)}</li>`).join("")}</ul>${sure ? "" : `<button class="btn sm" style="margin-top:14px" data-cause="${c.id}" ${off ? "disabled" : ""}>Confirm cause</button>`}</div>`;
    };
    return `<section class="card"><div class="card-head">${chip("changes", "What changed")}<div class="end">${sure ? `<button class="txt" data-cause="" ${off ? "disabled" : ""}>Take back</button>` : l.length ? `<button class="txt" data-cause="none" ${off ? "disabled" : ""}>None of these</button>` : ""}</div></div>${sure && sure.change === "none" ? `<p class="muted" style="margin-bottom:12px">${esc(first(sure.by))} says none of these changes caused it.</p>` : ""}${near.map(one).join("") || (l.length ? "" : '<p class="muted">No recorded change fits. The records themselves were wrong.</p>')}${rest.length ? `<details><summary>${plural(rest.length, "change")} ruled out</summary>${rest.map(one).join("")}</details>` : ""}</section>`;
  }
  const resOf = (st, run) => { const r = st.res && st.res.results.find(x => x.run === run); return r ? r.result : null; };
  function grid(i) {
    const id = i.id, st = S.inc[id], p = planOf(id) || D.plans[id][st.notify ? "notify" : "quiet"], steps = A[i.automation].steps, items = Object.fromEntries(p.items.map(x => [x.run, x]));
    const cell = (x, k) => {
      const r = resOf(st, x.run), skip = x.skip.find(q => q.step === k);
      if (x.mode === "dead_letter") return k === i.step ? badge("Refused", "bad") : "";
      if (x.mode === "noop") return k === i.step ? badge("Already there") : "";
      if (skip) return badge(skip.why === "already sent" ? "Sent before" : skip.why.startsWith("notification") ? "Held" : "Done before", skip.why.startsWith("notification") ? "warn" : "");
      if (!x.do.includes(k)) return "";
      if (r === "failed") { const n = steps.findIndex((s, m) => x.do.includes(m) && s.app === (D.stops[id][x.run] || {}).app); return k === n ? badge("Refused", "bad") : k < n ? badge("Done", "good") : ""; }
      if (r) return badge(r === "found, already there" && k === i.step ? "Found" : steps[k].effect === "send" ? "Sent" : "Done", "good");
      return badge(steps[k].effect === "read" ? "Read" : x.check_first && k === i.step ? "Check, then write" : steps[k].effect === "send" ? "Send" : "Write", "accent");
    };
    const line = run => { const x = items[run], r = resOf(st, run); return `<tr><td>${run.startsWith("R-") ? `<a href="#run/${run}">${run}</a>` : '<span class="muted">Missed</span>'}<span class="sub nw">${when(x.at)}</span></td>${steps.map((_, k) => `<td>${cell(x, k)}</td>`).join("")}<td class="nw">${{ recovered: badge("Recovered", "good", "check"), "found, already there": badge("Already there", "good", "check"), failed: badge("Stopped here", "bad", "x"), "nothing to do": badge("Nothing to do"), "needs a corrected record": badge("Needs a correction", "warn") }[r] || ""}</td></tr>`; };
    const NAMES = { first: "First", sample: "Sample", rest: "Rest" }, TIP = { first: "The record that costs least to get wrong", sample: "One from every day and every different set of steps", rest: "Everything else" };
    const parts = p.stages.length ? p.stages : [{ name: "all", runs: p.items.map(x => x.run) }];
    let hidden = 0;
    const body = parts.map(g => { const list = allRuns || g.runs.length <= 12 ? g.runs : g.runs.slice(0, 8); hidden += g.runs.length - list.length; return (NAMES[g.name] ? `<tr><th colspan="${steps.length + 2}" scope="rowgroup">${NAMES[g.name]}<span>${g.runs.length}. ${TIP[g.name]}</span></th></tr>` : "") + list.map(line).join(""); }).join("");
    return `<div class="runs scroll" tabindex="0" role="region" aria-label="Runs"><table><thead><tr><th>Run</th>${steps.map(s => `<th>${esc(s.app)}</th>`).join("")}<th>Result</th></tr></thead><tbody>${body}</tbody></table></div>${hidden ? `<div class="pad"><button class="btn sm" data-all>Show all ${p.items.length}</button></div>` : ""}`;
  }
  const progress = i => { const r = S.inc[i.id].res, p = planOf(i.id), n = r.recovered + r.already; return { n, of: p.replay, stage: { first: "First record", sample: "Sample", rest: "The rest" }[(p.stages[r.stage] || {}).name] || "Finishing" }; };
  function box(i) {
    const id = i.id, st = S.inc[id], p = planOf(id), fix = D.blocking.includes(i.cause), e = D.explanations[id], bad = has(D.repair, id), base = D.plans[id].quiet;
    const s = st.status, step = stepOf(i), done = step === "done";
    const names = [["ack", "Take"], ...(bad ? [["bench", "Correct"]] : [...(fix ? [["fix", "Fix"]] : []), ["plan", "Plan"], ...(p ? p.risky : base.risky) ? [["approve", "Approve"]] : [], ["run", "Replay"]])];
    const cur = { blocked: "run", running: "run", halted: "run" }[step] || step, pos = done ? 99 : names.findIndex(n => n[0] === cur);
    const go = (a, text, extra) => { const w = whyNot(id, a), others = w ? Object.keys(U).filter(u => { const was = S.user; S.user = u; const ok = !whyNot(id, a); S.user = was; return ok; }) : []; return `${extra || ""}<button class="btn wide" data-a="${a}" ${w ? "disabled" : ""}>${text}</button>${w ? `<p class="why">${esc(w)}</p>${others.length ? `<button class="txt" data-as="${others[others.length - 1]}">Continue as ${esc(U[others[others.length - 1]].name)}</button>` : ""}` : ""}`; };
    const note = `<label class="f" for="note">What did you change?</label><input class="field" type="text" id="note" maxlength="200" autocomplete="off">`;
    const parts = q => `<ul class="dotl">${[q.stages.map((g, k) => k ? g.runs.length : `${g.runs.length} record first`).join(", then ") || "", q.batch < 100 && `Paced: ${q.batch} every ${q.delay_s} s`, q.sends && `Sends ${plural(q.sends, "message")}`, q.already_sent && `${plural(q.already_sent, "message")} already sent, not repeated`, q.held_sends && `${plural(q.held_sends, "old notification")} held`, q.check_first && "Looks for each record before writing it"].filter(Boolean).map(x => `<li>${x}</li>`).join("")}</ul>`;
    const extraSends = D.plans[id].notify.sends > base.sends, B = {
      ack: () => `<h2>Nobody has this yet</h2>${go("ack", "Take it")}`,
      bench: () => { const left = benchRows(id).filter(x => !x.done).length; return `<h2>${plural(left, "record")} to correct</h2><p class="muted">${esc(i.app)} refused them, so replaying them as they are would fail again.</p><a class="btn wide" href="#repair/${id}">Correct records</a>`; },
      fix: () => `<h2>Fix ${esc(i.app)}</h2><p class="muted">${esc(e.fix)}</p>${go("verify", `Test ${esc(i.app)}`, note)}`,
      blocked: () => { const g = progress(i); return `<h2>${esc(st.blocked.app)} refused a record</h2><p class="muted">${esc(st.blocked.error)}</p><p class="muted">${g.n} recovered, ${st.res.waiting} not touched.</p>${go("verify", `Test ${esc(st.blocked.app)}`, note)}`; },
      plan: () => base.replay ? `<h2>Replay ${plural(base.replay, "run")}</h2>${parts(D.plans[id][st.notify ? "notify" : "quiet"])}${extraSends ? `<label class="check"><input type="checkbox" data-notify ${st.notify ? "checked" : ""}><span>Send the old notifications too</span></label>` : ""}${go("plan", "Propose replay")}` : `<h2>Nothing to replay</h2><p class="muted">${esc(i.app)} already has ${base.noop === 1 ? "the record" : `all ${base.noop} records`}.</p>${go("plan", "Resolve")}`,
      approve: () => `<h2>Needs approval</h2><p class="muted">${esc(first(st.proposed_by))} proposed replaying ${plural(p.replay, "run")}${i.value_cents ? ` worth ${money(i.value_cents)}` : ""}.</p>${parts(p)}${go("approve", "Approve")}`,
      run: () => `<h2>Ready to replay</h2>${parts(p)}${go("run", "Start replay")}`,
      running: () => { const g = progress(i); return `<h2 id="stage">${g.stage}</h2><div class="bar" role="progressbar" aria-label="Records replayed" aria-valuemin="0" aria-valuemax="${g.of}" aria-valuenow="${g.n}"><i style="width:${g.n / g.of * 100}%"></i></div><p id="prog">${g.n} of ${g.of}</p><button class="btn wide" data-a="halt" ${whyNot(id, "halt") ? "disabled" : ""}>${icon("stop", "sm")}Stop</button>`; },
      halted: () => { const g = progress(i); return `<h2>Replay stopped</h2><p class="muted">${g.n} recovered, ${st.res.waiting} not touched.</p>${go("run", "Continue replay")}`; },
      done: () => { const f = factsOf(id).impact; return `<h2>${s === "closed" ? "Closed" : "Resolved"}</h2><p class="muted">${[f.recovered && `${f.recovered} recovered`, f.already && `${f.already} already there`, f.dropped && `${f.dropped} dropped`].filter(Boolean).join(", ") || "Nothing left to do"}.</p><a class="btn wide" href="#report/${id}">Open report</a>`; } };
    return `<aside class="g first stick" aria-label="Next step"><section class="card hero act-box"><ol class="steps">${names.map((n, k) => `<li class="${k < pos ? "done" : k === pos ? "now" : ""}" ${k === pos ? 'aria-current="step"' : ""}><i>${k < pos ? icon("check", "sm") : k + 1}</i>${n[1]}</li>`).join("")}</ol>${B[step]()}</section>
      ${!done && s !== "running" ? `<button class="txt" style="justify-self:center" data-a="close" ${whyNot(id, "close") ? "disabled" : ""}>Close without replaying</button>` : ""}</aside>`;
  }
  function history(id) {
    const l = S.inc[id].log.slice().reverse();
    return `<section class="card flush">${l.length ? `<ul class="hist">${l.map(e => `<li><span class="avatar">${esc(initials(nameOf(e.who)))}</span><div><b>${esc(nameOf(e.who))}</b> ${esc(e.what)}<span class="sub">${when(e.at)}</span></div></li>`).join("")}</ul>` : empty("history", "No one has worked on it yet")}</section>`;
  }
  function incident(id) {
    const i = get(INC, id); if (!i) return missing("incident", "#incidents", "All incidents");
    const a = A[i.automation], e = D.explanations[id], k = D.incidents.indexOf(i), nb = (d, l, ic) => D.incidents[k + d] ? `<a class="btn sm sq40" href="#incident/${D.incidents[k + d].id}" aria-label="${l}">${icon(ic)}</a>` : "";
    return `${back("#incidents", "Incidents", nb(-1, "Previous incident", "left") + nb(1, "Next incident", "right"))}
      <header class="head"><span class="coin">${icon(i.cause)}</span><div class="grow"><h1>${esc(D.causes[i.cause][0])}</h1><p><a href="#automation/${i.automation}">${esc(a.name)}</a></p></div>${sev(i.severity)}${pill(i)}<a class="btn" href="#report/${id}">${icon("file")}Report</a></header>
      <section class="card fact"><div><span class="label">${i.missed ? "Missed" : "Failed"} runs</span><b>${count(i)}</b></div><div><span class="label">${i.value_cents ? "Value" : "Incident"}</span><b>${i.value_cents ? money(i.value_cents) : id}</b></div><div><span class="label">Started</span><b>${when(i.first)}</b></div><div><span class="label">${i.ongoing ? "Still failing after" : "Lasted"}</span><b>${R.span(i.first, i.ongoing ? D.now : i.last)}</b></div><div><span class="label">Owner</span><b>${esc(D.people[a.owner][0])}</b></div></section>
      <div class="g g-side"><div class="g">${seg("tab", tab, { cause: "Cause", runs: `Runs <small>${count(i)}</small>`, history: `History <small>${S.inc[id].log.length}</small>` }, "Incident")}
        ${tab === "runs" ? `<section class="card flush" id="grid">${grid(i)}</section>` : tab === "history" ? history(id) : `<section class="card"><div class="card-head">${chip("route", "Where it breaks")}${e.source === "code" ? "" : `<button class="badge good end" data-tip="A sample draft. Code checked every name and number in it against the run.">${icon("shield", "sm")}Checked</button>`}</div><p>${esc(e.why)}</p>${path(a.steps, i)}${i.error ? `<div class="err mono">${esc(i.error.message)}</div>` : ""}</section>${suspects(i)}`}</div>${box(i)}</div>`;
  }

  /* ---------- acting on an incident ---------- */
  function act(a, id = here()[1]) {
    const st = S.inc[id], i = INC[id], w = whyNot(id, a);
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
    if (a === "halt") { delete running[id]; st.status = "stopped"; log(id, `stopped the replay: ${st.res.waiting} not touched`); save(); return render(); }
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
    const id = i.id, st = S.inc[id], p = planOf(id), mine = running[id] = {}, wait = ms => new Promise(f => setTimeout(f, ms));
    $$("#toasts .toast").forEach(t => t.remove());          // an undo from before the replay would take back writes that happened
    begin(i); tab = "runs"; save(); render();
    const draw = () => { if (here()[0] !== "incident" || here()[1] !== id || !$("#prog")) return; const g = progress(i); $("#stage").textContent = g.stage; $("#prog").textContent = `${g.n} of ${g.of}`; $(".bar").setAttribute("aria-valuenow", g.n); $(".bar i").style.width = `${g.n / g.of * 100}%`; if ($("#grid")) { const x = $("#grid .scroll").scrollLeft; $("#grid").innerHTML = grid(i); $("#grid .scroll").scrollLeft = x; } };
    while (st.res.stage < p.stages.length) {
      for (const run of p.stages[st.res.stage].runs) {
        if (resOf(st, run)) continue;
        await wait(st.res.stage === 2 ? Math.max(40, Math.min(160, 2400 / p.replay)) : 380);
        if (running[id] !== mine) return;
        const no = !st.unlocked && D.stops[id][run];
        st.res.results.push({ run, result: no ? "failed" : D.outcomes[id][st.notify ? "notify" : "quiet"][run] }); tally(i);
        if (no) {
          delete running[id]; Object.assign(st, { status: "stopped", failed: 1, blocked: { ...no, run, stage: p.stages[st.res.stage].name } });
          log(id, `replay stopped at ${run}: ${no.error.replace(/\.$/, "")}. ${st.res.recovered + st.res.already} done, ${st.res.waiting} not touched`);
          save(); render(); return toast(`${no.app} refused ${run}. The replay stopped there.`);
        }
        save(); draw();
      }
      st.res.stage++; draw(); await wait(420); if (running[id] !== mine) return;
    }
    delete running[id]; finish(i); save(); render(); toast(`${id}: ${st.res.recovered + st.res.already} of ${p.replay} runs recovered.`);
  }

  /* ---------- report ---------- */
  function factsOf(id) {
    const i = INC[id], st = S.inc[id], a = A[i.automation], c = st.cause;
    return R.facts(i, st, st.res || {}, planOf(id), D.people[a.owner][0], budgetOf(i.automation), c && c.change !== "none" ? CHG[c.change] : null, c ? nameOf(c.by) : null, nameOf);
  }
  function report(id) {
    if (!get(INC, id)) return missing("incident", "#incidents", "All incidents");
    const un = s => esc(s.replace(/\\([\\`*_\[\]<>|#])/g, "$1")), out = [], m = factsOf(id).impact, share = n => n / m.runs * 100; let list = false;
    for (const l of R.render(factsOf(id)).split("\n")) {
      const li = l.startsWith("- "); if (li !== list) { out.push(li ? "<ul>" : "</ul>"); list = li; }
      if (l.startsWith("- [ ] ")) out.push(`<li class="todo">${un(l.slice(6))}</li>`); else if (li) out.push(`<li>${un(l.slice(2))}</li>`); else if (l.startsWith("## ")) out.push(`<h2>${un(l.slice(3))}</h2>`); else if (l.startsWith("# ")) out.push(`<h1>${un(l.slice(2))}</h1>`); else if (l) out.push(`<p>${un(l)}</p>`);
    }
    const got = m.recovered + m.already;
    return `${back(`#incident/${id}`, id, `<button class="btn" data-copy="${id}">${icon("copy")}Copy</button><button class="btn primary" data-save="${id}">${icon("download")}Download</button>`)}
      <div class="g g-side"><article class="card doc">${out.join("")}</article><aside class="card first stick"><div class="label">Recovered</div><div class="value">${got} of ${m.runs}</div><div class="bar" style="margin:12px 0 16px"><i style="width:${share(got)}%"></i></div><ul class="g" style="gap:10px">${[["Recovered", m.recovered, "good"], ["Already there", m.already, "good"], ["Dropped", m.dropped, ""], ["Waiting", m.waiting, "warn"]].map(([l, n, c]) => `<li style="display:flex;justify-content:space-between">${l}${badge(n, n ? c : "")}</li>`).join("")}</ul></aside></div>`;
  }

  /* ---------- correcting records ---------- */
  function benchRows(id) {
    const b = D.repair[id], st = S.inc[id];
    return b.rows.map(r => { const sug = window.TripwireRepair.suggest(r.value, b.domains), val = has(st.edits, r.run) ? st.edits[r.run] : sug && sug.kind === "fix" ? sug.value : "", fixed = get(st.repaired, r.run), drop = get(st.discarded, r.run); return { ...r, sug, val, ok: window.TripwireRepair.valid(val) && val !== r.value, done: fixed ? "fixed" : drop ? "dropped" : null, fixed, drop }; });
  }
  const benchId = () => { const id = here()[1]; return id && has(D.repair, id) ? id : Object.keys(D.repair)[0]; };
  function bench() {
    const id = benchId(), i = INC[id], l = benchRows(id), left = l.filter(x => !x.done), ready = left.filter(x => x.ok), off = noPerm("records.repair") || (isOpen(i) ? null : "This incident is settled."), open = left.length && isOpen(i);
    return `${back(`#incident/${id}`, id)}${head(open ? `${plural(left.length, "record")} to correct` : "Every record is settled", esc(off && isOpen(i) ? off : A[i.automation].name), open ? `<button class="btn primary" data-review ${ready.length && !off ? "" : "disabled"}>Review ${plural(ready.length, "correction")}</button>` : `<a class="btn primary" href="#report/${id}">Open report</a>`)}
      <section class="card flush"><div class="scroll"><table class="stackt"><thead><tr><th>Contact</th><th>${esc(i.app)} refused</th><th style="width:44%">Correction</th><th></th></tr></thead><tbody>${l.map(x => `<tr><td class="full"><div class="two-l"><span class="avatar">${esc(initials(x.name))}</span><div><b>${esc(x.name)}</b><span class="sub"><a href="#run/${x.run}">${x.run}</a>, ${when(x.at)}</span></div></div></td><td class="full mono">${x.value.trim() ? esc(x.value) : '<span class="muted">Empty</span>'}</td><td class="full">${x.fixed ? `<div class="two-l"><span class="mono">${esc(x.fixed.value)}</span>${badge("Replayed", "good", "check")}</div>` : x.drop ? `${badge("Dropped")} <span class="muted">${esc(x.drop.reason)}</span>` : `<input type="text" class="field mono ${x.val && !x.ok ? "nope" : ""}" data-edit="${x.run}" value="${esc(x.val)}" aria-label="Correction for ${esc(x.name)}" aria-describedby="w${x.run}" ${off ? "disabled" : ""} spellcheck="false" autocomplete="off"><span class="sub" style="margin-top:5px" id="w${x.run}">${why(x)}</span>`}</td><td class="r">${x.done ? "" : `<button class="btn sm" data-drop="${x.run}" ${off ? "disabled" : ""}>Drop<span class="vh"> ${esc(x.name)}</span></button>`}</td></tr>`).join("")}</tbody></table></div></section>`;
  }
  const why = x => x.val && !x.ok ? '<span class="bad-t">Not a valid address</span>' : !x.sug ? "Nothing to go on. Ask the owner, or drop it." : x.sug.kind === "likely" && x.val !== x.sug.value ? `<button class="badge accent" data-use="${x.run}" data-v="${esc(x.sug.value)}">Use ${esc(x.sug.value)}</button> ${esc(x.sug.why)}` : x.val === x.sug.value ? esc(x.sug.why[0].toUpperCase() + x.sug.why.slice(1)) : "Typed in";
  const settle = id => { if (benchRows(id).every(x => x.done)) S.inc[id].status = "resolved"; else if (S.inc[id].status === "open") S.inc[id].status = "acknowledged"; };
  function review() {
    const id = benchId(), ready = benchRows(id).filter(x => !x.done && x.ok), d = $("#dlg"); d.className = "";
    d.innerHTML = `<form method="dialog"><h2 id="dt">Replay ${plural(ready.length, "corrected record")}</h2><div class="rec">${ready.map(x => `<div class="well mono"><s class="muted">${esc(x.value)}</s><br>${esc(x.val)}</div>`).join("")}</div><div class="end-row"><button type="button" class="btn" data-x>Cancel</button><button class="btn primary">Replay</button></div></form>`;
    d.setAttribute("aria-labelledby", "dt"); d.showModal(); $(".btn.primary", d).focus();
    $("form", d).onsubmit = e => { e.preventDefault(); d.close(); $$("#toasts .toast").forEach(t => t.remove()); const st = S.inc[id]; ready.forEach(x => { st.repaired[x.run] = { value: x.val, result: "recovered" }; }); log(id, `corrected ${plural(ready.length, "record")}`); settle(id); save(); render(); toast(`${plural(ready.length, "record")} replayed.`); };
  }

  /* ---------- changes ---------- */
  function changes() {
    const blamed = {}; D.incidents.forEach(i => { const s = top(i.id), c = S.inc[i.id].cause; if (c ? c.change !== "none" : s) (blamed[c ? c.change : s.change] ||= []).push([i, !!c]); });
    const l = D.changes.filter(c => chFilter === "all" || blamed[c.id]).sort((a, b) => b.at.localeCompare(a.at)), days = [...new Set(l.map(c => c.at.slice(0, 10)))], n = Object.keys(blamed).length;
    return `${head("Changes", `${n} of ${D.changes.length} broke something`, seg("ch", chFilter, { all: `All <small>${D.changes.length}</small>`, blamed: `Broke something <small>${n}</small>` }, "Show"))}
      ${days.map(d => { const [w, n2, m] = R.day(d + "T00:00").split(" "), x = l.filter(c => c.at.startsWith(d)); return `<section class="day"><h2>${w} ${n2} ${m}<small>${plural(x.length, "change")}</small></h2><div class="card flush">${x.map(c => { const hit = blamed[c.id]; return `<div class="ev-row"><time>${c.at.slice(11, 16)}</time>${sq(c.kind, hit ? "bad" : "mute")}<div><b>${esc(c.what)}</b><span class="sub">${esc(c.who)}${c.automation ? `, <a href="#automation/${c.automation}">${esc(A[c.automation].name)}</a>` : c.app ? `, ${esc(c.app)}` : ""}</span>${beforeAfter(c)}</div><div class="blame">${(hit || []).map(([i, sure]) => `<span>${badge(sure ? "Confirmed cause" : D.suspects[i.id][0].verdict === "likely" ? "Likely cause" : "Possible cause", sure ? "bad" : "warn")}</span><a href="#incident/${i.id}">${esc(D.causes[i.cause][0])}</a>`).join("")}</div></div>`; }).join("")}</div></section>`; }).join("")}`;
  }

  /* ---------- budgets ---------- */
  const pc = t => `${+(t * 100).toPrecision(6)}%`, used = u => u < 2 ? `${R.pct(u)}%` : `${u < 10 ? u.toFixed(1) : Math.round(u)}x`;
  function spark(b) {
    const y = v => 4 + (1 - Math.max(-1, Math.min(1, v))) * 32, d = b.line.map((v, k) => `${k ? "L" : "M"}${(k / 27 * 100).toFixed(1)} ${y(v).toFixed(1)}`).join("");
    return `<div class="sp ${b.used >= 1 ? "over" : ""}"><svg viewBox="0 0 100 72" preserveAspectRatio="none" aria-hidden="true"><path class="a" d="${d}L100 72L0 72Z"/><line class="z" x1="0" x2="100" y1="36" y2="36" vector-effect="non-scaling-stroke"/><path class="l" vector-effect="non-scaling-stroke" d="${d}"/></svg>${b.alerts.map(a => `<i class="${a.kind}" style="left:${at(a.at).toFixed(1)}%" data-tip="${a.kind === "page" ? "Page" : "Ticket"} ${when(a.at)}: ${plural(a.failures, "failure")} in ${a.hours} h, ${used(a.used)} of the budget"></i>`).join("")}</div>`;
  }
  function mayTarget(aid) { return noPerm("budget.edit") || (U[S.user].role === "Lead" || A[aid].owner === S.user ? null : `Only the ops lead or ${D.people[A[aid].owner][0]} can change this target.`); }
  function budgets() {
    const l = Object.keys(A).map(aid => ({ aid, b: budgetOf(aid, trial || null) })).sort((x, y) => y.b.used - x.b.used), n = k => l.reduce((s, x) => s + x.b.alerts.filter(a => a.kind === k).length, 0);
    return `${head("Error budgets", `${l.filter(x => x.b.used >= 1).length} of ${l.length} are spent`)}
      <svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs><linearGradient id="ga" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#c026d3" stop-opacity=".28"/><stop offset="1" stop-color="#c026d3" stop-opacity="0"/></linearGradient><linearGradient id="gb" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#e11d48" stop-opacity=".22"/><stop offset="1" stop-color="#e11d48" stop-opacity="0"/></linearGradient></defs></svg>
      <section class="card totals"><span><b>${l.reduce((s, x) => s + x.b.bad, 0)}</b>failures</span><span><b>${n("page")}</b>pages</span><span><b>${n("ticket")}</b>tickets</span><div class="end two-l"><span class="muted s13" id="wl">What if every target were</span>${seg("trial", trial, { "": "As set", ...Object.fromEntries(D.targets.map(t => [t, pc(t)])) }, "What if every target were")}</div></section>
      <div class="g g3">${l.map(({ aid, b }) => { const no = mayTarget(aid), last = b.alerts[b.alerts.length - 1]; return `<section class="card bud"><header><div><h2><a href="#automation/${aid}">${esc(A[aid].name)}</a></h2><span class="sub">${b.bad} of ${b.total} runs failed</span></div>${last ? badge(`${last.kind === "page" ? "Paged" : "Ticket"} ${when(last.at).split(" ")[0]}`, last.kind === "page" ? "bad" : "warn", "bell") : badge("Quiet", "good")}</header><div><span class="value">${used(b.used)}</span> <span class="muted s13">of the budget used</span></div>${spark(b)}<footer>${trial ? `<span>Target ${pc(trial)}</span>` : `<label>Target<select class="field" data-target="${aid}" aria-label="Target for ${esc(A[aid].name)}" ${no ? `disabled title="${esc(no)}"` : ""}>${D.targets.map(t => `<option value="${t}" ${t === targetOf(aid) ? "selected" : ""}>${pc(t)}</option>`).join("")}</select></label>`}<span>Tue to Mon</span></footer></section>`; }).join("")}</div>`;
  }

  /* ---------- drills ---------- */
  const FAULT = { login: ["Login expires", "logins", "Login"], blank: ["Field goes blank", "silent_blank", "Field"], filter: ["Filter stops it", "silent_filter", "Filter"], stop: ["Stops running", "missed_schedule", "Stops"] };
  const drillKeys = (aid, f) => Object.keys(D.drills.autos[aid].faults).filter(k => k.split(":")[0] === f), field = k => k.split(":")[1].replace(/_cents$/, "").replace(/_/g, " ");
  const watched = (aid, k) => !!get(S.watch, `${aid}|${k}`);
  function drillOf(aid, k, on = watched(aid, k)) {
    const x = D.drills.autos[aid], r = x.faults[k], at = D.drills.starts[start];
    const out = { closes: !!r.watched, ...window.TripwireDrill.reach((on && r.watched || r.now)[start], x.times, at, D.now + ":00", S.rules, S.quiet) };
    return { ...out, deaf: !out.heard && out.closes && !on };       // unheard but not deaf: its alert is due after the week ends
  }
  const drillCells = () => Object.keys(A).flatMap(aid => Object.keys(D.drills.autos[aid].faults).map(k => ({ aid, k, ...drillOf(aid, k) })));
  const wait = r => { const h = (Date.parse(r.heard + "Z") - Date.parse(D.drills.starts[start] + "Z")) / 36e5; return h < 1 ? `${Math.max(1, Math.round(h * 60))} min` : h < 48 ? `${Math.round(h)} h` : `${Math.round(h / 24)} days`; };
  const worst = (aid, f) => drillKeys(aid, f).map(k => ({ k, ...drillOf(aid, k) })).sort((x, y) => y.deaf - x.deaf || (y.heard || "9").localeCompare(x.heard || "9"))[0];
  const mayLoosen = aid => noPerm("watch.edit") || (U[S.user].role === "Lead" || A[aid].owner === S.user ? null : `Only the ops lead or ${D.people[A[aid].owner][0]} can loosen a watch.`);
  function drills() {
    const all = drillCells(), deaf = all.filter(x => x.deaf), fix = all.filter(x => x.closes && !watched(x.aid, x.k)), no = noPerm("watch.edit"), at = D.drills.starts[start];
    return `${head("Fire drills", deaf.length ? `${deaf.length} of ${all.length} faults would reach nobody` : `All ${all.length} faults would reach someone`, fix.length ? `<button class="btn primary" data-watch="all" ${no ? "disabled" : ""}>${icon("shield")}Watch all ${fix.length}</button>` : badge("Everything is watched", "good", "check"))}
      <div class="when"><span class="muted s13">If it broke on</span>${seg("day", String(start >> 1), Object.fromEntries(DAYS.map((d, k) => [k, d])), "Day it breaks")}${seg("hour", String(start & 1), { 0: "02:00", 1: "10:00" }, "Time it breaks")}</div>
      <div class="g g-side"><section class="card flush drill" aria-label="Time until someone hears"><div class="dr dh"><span>Time until someone hears</span>${Object.values(FAULT).map(([l]) => `<span>${l}</span>`).join("")}</div>${Object.keys(A).map(aid => `<div class="dr"><a class="t" href="#automation/${aid}">${esc(A[aid].name)}</a>${Object.keys(FAULT).map(f => { const r = worst(aid, f); if (!r) return `<span class="none"><small>${FAULT[f][2]}</small>–</span>`; const n = drillKeys(aid, f).filter(k => drillOf(aid, k).deaf).length, m = drillKeys(aid, f).length; return `<button data-cell="${aid}|${r.k}" aria-pressed="${drilled[0] === aid && drilled[1].split(":")[0] === f}" class="${r.deaf ? "bad" : !r.heard || (Date.parse(r.heard + "Z") - Date.parse(at + "Z")) > 12 * 36e5 ? "warn" : "good"}" aria-label="${esc(A[aid].name)}, ${FAULT[f][0].toLowerCase()}: ${r.heard ? wait(r) : r.deaf ? "nobody hears" : "after the week ends"}"><small>${FAULT[f][2]}</small>${r.heard ? wait(r) : !r.deaf ? "Later" : f === "blank" && n < m ? `Nobody <em>${n} of ${m}</em>` : "Nobody"}</button>`; }).join("")}</div>`).join("")}</section>
      <aside class="first stick" id="drill">${drillPanel()}</aside></div>`;
  }
  function drillPanel() {
    const [aid, k] = drilled, f = k.split(":")[0], r = drillOf(aid, k), x = D.drills.autos[aid], on = watched(aid, k), better = r.closes ? drillOf(aid, k, !on) : null, no = on ? mayLoosen(aid) : noPerm("watch.edit");
    const at = D.drills.starts[start], pos = t => Math.max(0, Math.min(100, (Date.parse(t + "Z") - T0) / (Date.parse(D.now + ":00Z") - T0) * 100)), a = pos(at), b = r.heard ? pos(r.heard) : 100, keys = drillKeys(aid, f);
    return `<section class="card hero">${badge(FAULT[f][0], "", FAULT[f][1])}<h2>${esc(A[aid].name)}</h2>
      ${keys.length > 1 ? `<div class="picks" role="group" aria-label="Field">${keys.map(q => `<button data-cell="${aid}|${q}" aria-pressed="${q === k}">${esc(field(q))}</button>`).join("")}</div>` : ""}
      <div class="big">${r.heard ? wait(r) : r.deaf ? "Nobody hears" : "After this week"}</div><p class="muted">${r.heard ? `${r.channel === "digest" ? "In the digest" : esc(r.channel)}, ${when(r.heard)}` : `Broken since ${when(at)}`}</p>
      <div class="burn" role="img" aria-label="${r.heard ? `Broken from ${when(at)} until ${when(r.heard)}` : `Broken from ${when(at)} to the end of the week`}"><i style="left:${a}%;width:${Math.max(1.5, b - a)}%"></i>${r.heard ? `<b style="left:${Math.max(b, a + 1.5)}%"></b>` : ""}</div>
      <div class="facts2"><div><b>${r.lost}</b><span>${r.lost === 1 ? "run" : "runs"} hit${r.heard ? " by then" : ""}</span></div><div><b>${A[aid].value ? money(r.value_cents) : "–"}</b><span>at stake</span></div></div>
      ${better ? on ? `<p class="s13">${icon("check", "sm")} Watched. Before: ${better.heard ? wait(better) : `nobody, ${plural(better.lost, "run")} hit`}</p><div class="acts"><button class="btn ghost" data-watch="${aid}|${k}" ${no ? "disabled" : ""}>Stop watching</button></div>`
        : `<div class="acts"><button class="btn" data-watch="${aid}|${k}" ${no ? "disabled" : ""}>${f === "stop" ? `Alert after ${x.suggested_hours} quiet hours` : `Alert when ${esc(field(k))} is empty`}</button></div><p class="s13 then">${better.heard ? `Heard in ${wait(better)}, ${plural(better.lost, "run")} hit. ` : ""}No false alarms this week.</p>` : ""}${no && better ? `<p class="why">${esc(no)}</p>` : ""}</section>`;
  }
  function setWatch(v) {
    const list = v === "all" ? drillCells().filter(x => x.closes && !watched(x.aid, x.k)).map(x => `${x.aid}|${x.k}`) : [v], off = v !== "all" && !!get(S.watch, v), aid = v.split("|")[0], no = off ? mayLoosen(aid) : noPerm("watch.edit");
    if (no) return toast(no);
    change(off ? "Not watched any more." : v === "all" ? `${plural(list.length, "watch").replace("watchs", "watches")} on.` : "Watched from now on.", () => { list.forEach(k => { if (off) delete S.watch[k]; else S.watch[k] = true; }); log(null, off ? `stopped a watch on ${A[aid].name}` : v === "all" ? `turned on ${list.length} watches` : `turned on a watch on ${A[aid].name}`); });
  }

  /* ---------- logins ---------- */
  const NOWD = Date.parse(D.now.slice(0, 10) + "T00:00:00Z");
  function logins() {
    const rank = { failing: 0, soon: 1, later: 2, none: 3 }, SPAN = 100;
    const l = D.conns.map(c => { const exp = get(S.renew, c.app) || c.expires, left = exp ? Math.round((Date.parse(exp + "T00:00:00Z") - NOWD) / DAY) : null, bad = D.incidents.find(i => i.app === c.app && D.login_causes.includes(i.cause) && failing(i)); return { ...c, exp, left, bad, level: bad ? "failing" : left == null ? "none" : left <= 7 ? "soon" : "later" }; }).sort((x, y) => rank[x.level] - rank[y.level] || (x.left ?? 1e4) - (y.left ?? 1e4) || x.app.localeCompare(y.app));
    const n = k => l.filter(c => c.level === k).length, no = noPerm("connection.renew"), soonest = l.find(c => c.level === "soon"), rest = l.filter(c => c.level === "none"), lapse = l.filter(c => c.level !== "none");
    const T = { failing: "bad", soon: "warn", later: "", none: "mute" }, uses = c => c.used_by.map(a => `<a href="#automation/${a}">${esc(A[a].name)}</a>`).join(", ");
    const row = c => `<div class="login"><div class="two-l">${sq(c.level === "failing" ? "warn" : "logins", T[c.level])}<div><b>${esc(c.app)}</b><span class="sub">${esc(c.account)}</span></div></div><div class="lw"><div class="hz ${c.level}"><i style="width:${c.level === "failing" ? 4 : c.left == null ? 100 : Math.max(4, Math.min(100, c.left / SPAN * 100))}%"></i></div><span class="nw">${c.level === "failing" ? badge("Failing", "bad") : c.left == null ? "No end" : plural(c.left, "day")}</span><div class="used small muted">${c.bad ? `<a href="#incident/${c.bad.id}">${esc(D.causes[c.bad.cause][0])}</a>` : uses(c)}</div></div><div>${c.bad ? `<a class="btn sm" href="#incident/${c.bad.id}">Fix<span class="vh"> ${esc(c.app)}</span></a>` : c.left != null ? `<button class="btn sm" data-renew="${esc(c.app)}" ${no ? "disabled" : ""}>Renew<span class="vh"> ${esc(c.app)}</span></button>` : ""}</div></div>`;
    return `${head("Logins", no ? esc(no) : `${n("failing")} failing, ${n("soon")} lapse this week`)}
      <div class="g g-side"><div class="g"><section class="card flush"><div class="card-head">${chip("logins", "Time left")}<span class="muted small">${lapse.length}</span></div>${lapse.map(row).join("")}</section>
<section class="card flush"><div class="card-head">${chip("shield", "Don't lapse")}<span class="muted small">${rest.length}</span></div><div class="list cols2">${rest.map(c => `<div><div class="grow"><b>${esc(c.app)}</b><span class="sub">${esc(c.account)}</span></div>${badge(plural(c.used_by.length, "automation"))}</div>`).join("")}</div></section></div>
      <div class="g first stick">${soonest ? `<section class="card hero">${badge(soonest.left <= 0 ? "Lapsed" : `Lapses in ${plural(soonest.left, "day")}`, "", "clock")}<h2>${esc(soonest.app)}</h2><p class="muted">${esc(soonest.account)}</p><div class="facts2"><div><b>${soonest.runs_per_day}</b><span>runs a day stop</span></div><div><b>${money(soonest.value_per_day_cents)}</b><span>a day at stake</span></div></div><p class="s13">${uses(soonest)}</p><div class="acts"><button class="btn" data-renew="${esc(soonest.app)}" ${no ? "disabled" : ""}>Renew ${esc(soonest.app)}</button></div></section>` : `<section class="card hero">${badge("All clear", "", "check")}<h2>Nothing lapses this week</h2></section>`}
</div></div>`;
  }

  /* ---------- automation, run, settings ---------- */
  const missing = (w, href, l) => `<section class="card">${empty("find", `No such ${w}`, `<a class="btn" href="${href}">${l}</a>`)}</section>`;
  const RUN = { success: badge("Fine", "good"), error: badge("Failed", "bad"), filtered: badge("Filtered out", "warn") };
  function automation(aid) {
    const a = get(A, aid); if (!a) return missing("automation", "#wall", "Overview");
    const h = D.health[aid], incs = h.incidents.map(x => INC[x]), b = budgetOf(aid), cs = marksOf(aid).slice().reverse(), rs = [...D.recent[aid] || [], ...incs.flatMap(i => i.runs).slice(-10)].map(r => D.runs[r]).sort((x, y) => y.at.localeCompare(x.at)).slice(0, 10), i = incs.find(isOpen);
    return `${back("#wall", "Overview")}<header class="head"><span class="coin">${icon("mark")}</span><div class="grow"><h1>${esc(a.name)}</h1><p>${PLATFORM[a.platform]}</p></div>${i ? pill(i) : badge("Healthy", "good")}</header>
      <section class="card fact"><div><span class="label">Runs this week</span><b>${h.runs}</b></div><div><span class="label">Schedule</span><b>${a.schedule ? `Daily ${a.schedule}` : `About ${a.per_day} a day`}</b></div><div><span class="label">Error budget used</span><b><a href="#budgets">${used(b.used)}</a></b></div><div><span class="label">Owner</span><b>${esc(D.people[a.owner][0])}</b></div></section>
      <section class="card"><div class="card-head">${chip("mark", "This week")}<div class="end">${key([["up", "Fine"], ["down", "Failing"], ["left", "To recover"], ["back", "Recovered"], ["", "Change"]])}</div></div><div class="wire tall" data-wire="${aid}">${wire(aid)}</div>${dayRow}</section>
      <section class="card"><div class="card-head">${chip("route", "Steps")}</div>${path(a.steps)}</section>
      <div class="g g2" style="align-items:start"><div class="g"><section class="card flush"><div class="card-head">${chip("incidents", "Incidents")}</div><div class="list">${incs.map(i => `<div>${sq(i.cause, tone(i))}<div class="grow"><b>${esc(D.causes[i.cause][0])}</b><span class="sub">${plural(count(i), "run")}, ${label(i).toLowerCase()}</span></div><a class="btn sm" href="#incident/${i.id}">Open<span class="vh"> ${i.id}</span></a></div>`).join("") || '<div class="muted">None this week</div>'}</div></section><section class="card flush"><div class="card-head">${chip("changes", "Changes")}</div><div class="list">${cs.map(c => `<div>${sq(c.kind, "mute")}<div class="grow"><b>${esc(c.what)}</b><span class="sub">${esc(c.who)}, ${when(c.at)}</span></div></div>`).join("") || '<div class="muted">None this week</div>'}</div></section></div>
      <section class="card flush"><div class="card-head">${chip("rows", "Latest runs")}</div><table><tbody>${rs.map(r => `<tr class="lnk" data-go="#run/${r.id}"><td><a class="t" href="#run/${r.id}">${r.id}</a></td><td class="muted">${when(r.at)}</td><td class="r">${RUN[r.status]}</td></tr>`).join("")}</tbody></table></section></div>`;
  }
  function runView(id) {
    const r = get(D.runs, id); if (!r) return missing("run in this demo", "#wall", "Overview");
    const inc = D.incidents.find(i => i.runs.includes(id)), ST = { ok: badge("Done", "good"), error: badge("Failed", "bad"), skipped: badge("Didn't run"), filtered: badge("Filtered out", "warn") }, js = o => esc(JSON.stringify(o, null, 1)), eff = k => (A[r.automation].steps[k] || {}).effect || "write";
    return `${back(inc ? `#incident/${inc.id}` : `#automation/${r.automation}`, inc ? inc.id : esc(A[r.automation].name))}<header class="head"><span class="coin">${icon("mark")}</span><div class="grow"><h1>${id}</h1><p><a href="#automation/${r.automation}">${esc(A[r.automation].name)}</a>, ${when(r.at)}</p></div>${RUN[r.status]}</header>
      ${r.steps.map((s, k) => `<section class="card"><div class="two-l">${sq(eff(k), s.status === "error" ? "bad" : s.status === "ok" ? "" : "mute")}<div style="flex:1"><h2>${esc(s.app)}</h2><span class="sub">${esc(s.action)}</span></div>${s.ms ? `<span class="muted small nw">${s.ms} ms</span>` : ""}${ST[s.status]}</div>${s.error ? `<div class="err mono">${s.error.http ? `${s.error.http}: ` : ""}${esc(s.error.message)}</div>` : ""}<div class="g g2" style="margin-top:16px"><div><span class="small muted">In</span><pre tabindex="0">${js(s.input)}</pre></div><div><span class="small muted">Out</span><pre tabindex="0">${js(s.output)}</pre></div></div></section>`).join("")}`;
  }
  const quietAt = h => { const [a, b] = S.quiet; return a > b ? h >= a || h < b : a <= h && h < b; };
  const routeOf = i => { const r = S.rules[i.severity], held = r.channel !== "digest" && !r.ignore_quiet && quietAt(+i.first.slice(11, 13)); return { channel: r.channel, mention: r.mention_owner ? D.people[A[i.automation].owner][0] : null, when: r.channel === "digest" ? "Morning digest" : held ? `Held until ${String(S.quiet[1]).padStart(2, "0")}:00` : "Right away" }; };
  const SETTINGS = { alerts: "Alerts", sources: "Sources", admin: "Access", jobs: "Jobs", log: "Activity", proof: "Checks" }, FN = { alerts: "alerts", sources: "sources", admin: "access", jobs: "jobs", log: "activity", proof: "checks" };
  function settings(v, id) {
    return `${head("Settings", "", `<nav class="seg" aria-label="Settings">${Object.entries(SETTINGS).map(([k, l]) => `<a href="#${k}" ${k === v ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</nav>`)}${window.TripwireOps[FN[v]]({ D, S, esc, sev, chip, badge, sq, empty, initials, can, routeOf, when, clock, nameOf, sel: get(INC, id) ? id : D.incidents[0].id })}`;
  }

  /* ---------- shell ---------- */
  const VIEWS = { wall: ["Overview", "overview"], incidents: ["Incidents", "incidents"], changes: ["Changes", "changes"], drills: ["Drills", "drill"], budgets: ["Budgets", "budgets"], connections: ["Logins", "logins"] };
  const ALIAS = { settings: "alerts", logins: "connections", activity: "log", access: "admin", checks: "proof" };
  const here = () => { const [v, id] = location.hash.slice(1).split("/").map(x => { try { return decodeURIComponent(x); } catch (e) { return x; } }); return [get(ALIAS, v) || v || "wall", id]; };
  const DRAW = { wall, incidents, incident, repair: bench, changes, drills, budgets, connections: logins, automation, run: runView, report };
  function dock(v) {
    const on = has(SETTINGS, v) ? "alerts" : { incident: "incidents", repair: "incidents", report: "incidents", automation: "wall", run: "incidents" }[v] || v, n = D.incidents.filter(isOpen).length, u = U[S.user];
    $("#dock").innerHTML = `<a class="logo" href="#wall"><span class="mark">${icon("mark")}</span>Tripwire</a><button class="finder" data-find aria-label="Find">${icon("find")}<span>Find</span><kbd>/</kbd></button>
      <nav class="nav" aria-label="Main">${Object.entries(VIEWS).map(([k, [l, ic]]) => `<a href="#${k}" ${k === on ? 'aria-current="page"' : ""}><span class="ico">${icon(ic)}</span>${l}${k === "incidents" && n ? `<span class="count">${n}</span>` : ""}</a>`).join("")}</nav>
      <a class="set" href="#alerts" ${on === "alerts" ? 'aria-current="page"' : ""}><span class="ico">${icon("settings")}</span>Settings</a>
      <div class="foot"><div class="who"><span class="avatar">${esc(initials(u.name))}</span><span><b>${esc(u.name)}</b><small>${esc(u.role)}</small></span><select id="user" aria-label="Working as">${Object.entries(U).map(([k, x]) => `<option value="${k}" ${k === S.user ? "selected" : ""}>${esc(x.name)}, ${esc(x.role.toLowerCase())}</option>`).join("")}</select></div><button class="dots" data-menu aria-label="Demo" aria-expanded="false" aria-controls="menu">${icon("dots")}</button></div>`;
  }
  let lastView = null;
  function render() {
    const [v, id] = here(), draw = get(DRAW, v), a = document.activeElement, mem = a && a !== document.body ? ["id", "data-a", "data-target", "data-rule", "data-quiet", "data-filter", "data-ch", "data-trial", "data-cause", "data-renew", "data-edit", "data-show", "data-tab", "data-pick", "data-cell", "data-day", "data-hour", "data-watch"].filter(k => a.hasAttribute(k)).map(k => `[${k}="${CSS.escape(a.getAttribute(k))}"]`).join("") + (a.dataset.k ? `[data-k="${a.dataset.k}"]` : "") : "";
    const to = `${v}/${id || ""}`;
    if (lastView !== to) { allRuns = false; tab = v === "incident" && get(INC, id) && ["running", "halted", "blocked"].includes(stepOf(INC[id])) ? "runs" : "cause"; }
    document.documentElement.dataset.theme = S.theme;
    if (v !== "wall" && slot !== SLOTS - 1) slot = SLOTS - 1;
    $("#main").innerHTML = draw ? draw(id) : has(SETTINGS, v) ? settings(v, id) : missing("page", "#wall", "Overview");
    dock(v);
    const h = $("#main h1, #main .empty b"); document.title = `${h ? h.textContent : "Tripwire"} | Tripwire`;
    if (lastView !== null && lastView !== to && !(v === "alerts" && lastView.startsWith("alerts/"))) { scrollTo(0, 0); $("#main").focus({ preventScroll: true }); }
    else if (mem && document.activeElement === document.body) ($(mem) || $(".act-box .btn, .act-box input") || $("#main")).focus({ preventScroll: true });
    if (v === "alerts" && id && lastView !== to) $("#message").scrollIntoView({ block: "center" });
    $$("#main .seg").forEach(g => { const on = $("[aria-current],[aria-pressed=true]", g); if (on && g.scrollWidth > g.clientWidth) g.scrollLeft = on.offsetLeft - g.offsetLeft - (g.clientWidth - on.offsetWidth) / 2; });
    lastView = to; tip();
  }
  const PAGES = [...Object.entries(VIEWS).map(([k, [l]]) => [l, "", `#${k}`]), ...Object.entries(SETTINGS).map(([k, l]) => [l, "Settings", `#${k}`]), ...D.incidents.map(i => [D.causes[i.cause][0], i.id, `#incident/${i.id}`, A[i.automation].name]), ...Object.values(A).map(a => [a.name, PLATFORM[a.platform], `#automation/${a.id}`, a.steps.map(s => s.app).join(" ")]), ...Object.keys(D.runs).map(r => [r, "Run", `#run/${r}`])];
  function find() {
    const d = $("#dlg"); let on = 0;
    d.className = "find"; d.removeAttribute("aria-labelledby"); d.setAttribute("aria-label", "Find");
    d.innerHTML = `<div class="box">${icon("find")}<input class="field" type="text" role="combobox" aria-expanded="true" aria-controls="hits" aria-label="Find a page, incident, automation or run" placeholder="Incident, automation, app or run" autocomplete="off"></div><ul id="hits" role="listbox" aria-label="Results"></ul>`;
    const q = $("input", d), draw = () => { const w = q.value.toLowerCase().trim().split(/\s+/), l = PAGES.filter(p => (q.value.trim() || p[1] !== "Run") && w.every(x => p.join(" ").toLowerCase().includes(x))).slice(0, 12); on = Math.max(0, Math.min(on, l.length - 1)); $("#hits").innerHTML = l.map((p, k) => `<li role="option" id="h${k}" aria-selected="${k === on}" class="${k === on ? "on" : ""}"><a href="${p[2]}" tabindex="-1">${esc(p[0])}<span>${esc(p[1])}</span></a></li>`).join("") || `<li>${empty("find", "Nothing found")}</li>`; q.setAttribute("aria-activedescendant", `h${on}`); const el = $("#hits .on"); if (el) el.scrollIntoView({ block: "nearest" }); };
    q.oninput = () => { on = 0; draw(); };
    q.onkeydown = e => { if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); on += e.key === "ArrowDown" ? 1 : -1; draw(); } if (e.key === "Enter") { const a = $("#hits .on a"); if (a) { e.preventDefault(); d.close(); location.hash = a.getAttribute("href"); } } };
    $("#hits").onclick = e => { if (e.target.closest("a")) d.close(); };
    draw(); d.showModal(); q.focus();
  }
  function menu(open) {
    const m = $("#menu"), b = $("[data-menu]"); m.hidden = !open; b.setAttribute("aria-expanded", open);
    if (open) { const dark = S.theme === "dark"; m.innerHTML = `<p>A made-up company with simulated apps. Replays run faster than real ones.</p><a class="phone" href="#alerts">${icon("settings")}Settings</a><a href="${GITHUB}">${icon("code")}Code on GitHub</a><button data-theme-to="${dark ? "light" : "dark"}">${icon(dark ? "sun" : "moon")}${dark ? "Light" : "Dark"} theme</button><button data-reset>${icon("reset")}Start over</button>`; $$("a", m).find(x => x.offsetParent).focus(); }
  }
  function tip(text, x, y) {
    const t = $("#tip"); t.hidden = !text; if (!text) return;
    t.textContent = text; const w = t.offsetWidth, h = t.offsetHeight;
    t.style.left = `${Math.max(8, Math.min(innerWidth - w - 8, x - w / 2))}px`; t.style.top = `${y - h - 10 < 4 ? y + 18 : y - h - 10}px`;
  }

  document.addEventListener("click", e => {
    const t = e.target.closest("a,button,tr[data-go]"), m = $("#menu");
    if (!m.hidden && !e.target.closest("#menu,[data-menu]")) menu(false);
    if (e.target === $("#dlg")) { const r = e.target.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) e.target.close(); return; }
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
    if ("reset" in d) { const before = JSON.stringify(S), theme = S.theme; for (const k in running) delete running[k]; S = { ...fresh(), theme }; pick = null; save(); render(); menu(false); return toast("Demo started over.", () => { S = JSON.parse(before); Object.values(S.inc).forEach(st => { if (st.status === "running") st.status = "stopped"; }); save(); render(); }); }
    if (d.as) { S.user = d.as; save(); return render(); }
    if (d.slot) { if (player) play(); return setSlot(+d.slot); }
    if (d.pick) { if (innerWidth <= 1100) { const i = INC[D.health[d.pick].incidents[0]]; location.hash = i ? `#incident/${i.id}` : `#automation/${d.pick}`; return; } pick = d.pick; $$("#rows .strip").forEach(b => b.setAttribute("aria-pressed", b.dataset.pick === pick)); $("#panel").innerHTML = panel(); return; }
    if (d.take) return act("ack", d.take);
    if (d.show) { show = d.show; return render(); }
    if (d.tab) { tab = d.tab; return render(); }
    if (d.a) return act(d.a);
    if ("cause" in d) { const id = here()[1], c = d.cause; return change(c === "none" ? "Noted: none of these changes." : c ? "Cause confirmed." : "Taken back.", () => { S.inc[id].cause = c ? { change: c, by: S.user, at: now() } : null; log(id, c === "none" ? "said none of the changes caused it" : c ? `confirmed the cause: ${CHG[c].what}` : "took back the confirmed cause"); }); }
    if (d.filter) { filter = filter === d.filter && t.classList.contains("stage") ? "open" : d.filter; return render(); }
    if (d.ch) { chFilter = d.ch; return render(); }
    if (d.day) { start = +d.day * 2 + (start & 1); return render(); }
    if (d.hour) { start = (start & ~1) + +d.hour; return render(); }
    if (d.cell) { drilled = d.cell.split("|"); render(); if (innerWidth <= 1100) $("#drill").scrollIntoView({ block: "nearest" }); return; }
    if (d.watch) return setWatch(d.watch);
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
    if (e.key === "j" || e.key === "k") { const l = $$("#main .strip, #main a.t"), n = l.indexOf(document.activeElement) + (e.key === "j" ? 1 : -1); if (l.length) l[Math.max(0, Math.min(l.length - 1, n))].focus(); }
  });
  const hover = e => { const w = e.target.closest && e.target.closest("[data-wire]"), t = e.target.closest && e.target.closest("[data-tip]"); if (w) { const r = w.getBoundingClientRect(), k = Math.max(0, Math.min(SLOTS - 1, Math.floor((e.clientX - r.left) / r.width * SLOTS))); return tip(k <= slot ? slotTip(w.dataset.wire, k) : "", e.clientX, r.top); } if (t) { const r = t.getBoundingClientRect(); return tip(t.dataset.tip, r.left + r.width / 2, r.top); } tip(); };
  document.addEventListener("pointermove", hover); document.addEventListener("focusin", e => { if (e.target.closest("[data-tip]")) hover(e); else tip(); }); document.addEventListener("scroll", () => tip(), { passive: true });
  window.addEventListener("hashchange", render);
  // the same demo open in another tab: take its changes, except for a replay this tab is in the middle of
  let due = null;
  window.addEventListener("storage", e => {
    const o = e.key === KEY && stored(e.newValue); if (!o) return;
    for (const id in running) if (o.inc[id].status === "running") o.inc[id] = S.inc[id]; else delete running[id];
    S = { ...S, ...o };
    due = due || setTimeout(() => { due = null; if (!$("#dlg").open && !document.activeElement.matches("input[type=text]")) render(); }, 200);
  });
  render();
})();
