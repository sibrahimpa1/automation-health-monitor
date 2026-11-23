/* Port of desk.gate: who may do what next. tests/test_parity.py keeps the two identical. */
(function (root) {
  function gate(state, inc, plan, user, ctx) {
    const s = state.status, needsFix = ctx.blocking.includes(inc.cause), closed = s === "resolved" || s === "closed";
    const owner = ctx.automations[inc.automation].owner, canApprove = ctx.roles[user] === "lead" || owner === user;
    const o = {};
    o.ack = closed ? "Already resolved." : s !== "open" ? "Already acknowledged." : null;
    o.verify = closed ? "Already resolved." : !needsFix ? "Not needed for this cause." : state.fix_verified ? "Already verified." : null;
    o.plan = closed ? "Already resolved." : needsFix && !state.fix_verified ? "Fix and test the cause first." : s === "replayed" ? "Already replayed." : null;
    if (closed || s === "replayed") o.approve = "Nothing to approve.";
    else if (!plan) o.approve = "Propose a replay plan first.";
    else if (state.approved_by) o.approve = "Already approved.";
    else if (!plan.risky) o.approve = "This plan is low risk and needs no approval.";
    else if (state.proposed_by === user) o.approve = "You proposed this plan, so someone else has to approve it.";
    else if (!canApprove) o.approve = `Needs ${ctx.people.ines[0]} or the automation's owner, ${ctx.people[owner][0]}.`;
    else o.approve = null;
    if (closed || (s === "replayed" && !state.failed)) o.run = "Already replayed.";
    else if (!plan) o.run = "Propose a replay plan first.";
    else if (plan.risky && !state.approved_by) o.run = "This plan needs approval first.";
    else o.run = null;
    o.close = closed ? "Already closed." : null;
    return o;
  }
  if (typeof module !== "undefined") module.exports = { gate }; else root.gate = gate;
})(typeof window !== "undefined" ? window : globalThis);
