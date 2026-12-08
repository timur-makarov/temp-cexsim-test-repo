"""The `rail` verbs. Every verb answers in one JSON shape with --json, or as text without it.

Exit codes: 0 when the command worked (read `owner`), 2 for a usage error, 3 when a step failed.
"""

import argparse
import json
import os
import re
import subprocess
import sys

from . import areas, gitx, guard, hooks, history, rules, steps, tools
from .project import NON_PRODUCT, PRODUCT_SPEC, Project, event, events_path, started_again, ticket_path
from .state import ISSUE, OPEN, after_errors, after_name, derive, floor, ticket_kinds
from .table import TRANSITIONS, WAIT_KINDS, adopted_line, end_with, first_match
from .table import render as render_brief
from .ticket import TIERS, Ticket, branch_name, highest, lint, rank, with_field, with_id, with_tier
from .forge import ENGINE_MARK, TRUSTED, ForgeError, RateLimited
from .hidden import strip_hidden
from .util import OUTSIDE, RailError, age, cloud, could_not_run, failures_said, machine, match_any, parse_iso, session_url, shell

VERBS = ("init", "add", "adopt", "accept", "amend", "answer", "next", "advance", "status", "context", "drop", "doctor", "ci",
         "consult", "docs", "intake", "sweep", "source", "provision", "save", "sensors", "stats", "work")
STALE_DAYS = 3


def answer(ticket=None, state=None, owner="none", action=None, code="NO_WORK", steps_=None, cwd=None, **extra):
    result = {
        "schema_version": 2, "ok": True, "ticket": ticket, "state": state, "owner": owner, "cwd": cwd,
        "action": action or {"kind": "rest", "brief": ""}, "reason": {"code": code}, "steps": steps_ or [],
    }
    result.update(extra)
    return result


LIMIT_SLEEP = 300  # a rate limit that lifts sooner than this many seconds is slept through; a longer one ends the run


def github_limit(e):
    """GitHub's rate limit is used up: a rest, not an outage and not a failure. The command stopped where the limit
    hit, no attempt is counted, and rail next goes on from the journal once the limit lifts."""
    import time

    wait = int(e.wait) + 1
    if wait < LIMIT_SLEEP:
        command = f"sleep {wait}; rail next"
        result = answer(owner="agent", code="GITHUB_LIMIT", action={"kind": "script", "brief": command, "command": command})
    else:
        back = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(time.time() + wait))
        result = answer(code="GITHUB_LIMIT", action={"kind": "rest", "brief": (
            f"GitHub's rate limit is used up until {back}. Nothing is lost: run rail next after that.")})
    result["reason"]["message"] = str(e)
    result["wait_secs"] = wait
    return result


def day_budget(project, tickets):
    """The BUDGET_DAY rest when the runs of the last 24 hours reported more than [worker] daily_usd, else None. The
    sum is over every ticket's worker and review runs, and over a dropped ticket's whole cost when it was dropped in
    that time (its journal went with its branch; the drop mark keeps the sum). It lifts by itself as runs get older."""
    import time

    limit = project.config["worker"]["daily_usd"]
    if not limit:
        return None
    now, costs = time.time(), []
    for t in tickets.values():
        found = [e for e in t.events if e.get("event") in ("worked", "step")] or [t.dropped_record or {}]
        for e in found:
            if e.get("cost_usd") and e.get("at"):
                costs.append((parse_iso(e["at"]).timestamp(), e["cost_usd"]))
    recent = sorted(c for c in costs if c[0] > now - 86400)
    total = left = sum(usd for _, usd in recent)
    if total <= limit:
        return None
    lifts = now
    for at, usd in recent:
        left -= usd
        if left <= limit:
            lifts = at + 86400
            break
    back = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(lifts))
    return answer(code="BUDGET_DAY", wait_secs=max(1, int(lifts - now) + 1), spent_usd=round(total, 2), action={
        "kind": "rest", "brief": f"The runs of the last 24 hours reported ${total:.2f}, over [worker] daily_usd"
                                 f" (${limit:g}). No ticket changed. It lifts by itself at about {back}: run rail next"
                                 " after that."})


# The agent tasks that are the contract writer's.
CONTRACT_WORK = ("TICKET_LINT", "SWEEP_TICKETS", "AFTER_DROPPED", "STUCK_CONTRACT", "STUCK_SPLIT")


def worker(f, action, code=None):
    """The model and effort an agent_task for a ticket's work names: the tier's ladder, one rung per failed attempt at
    the step the ticket is failing, capped at the last rung. Writing a contract (TICKET_LINT), filing a sweep's
    tickets (SWEEP_TICKETS), deciding on a dropped `after` (AFTER_DROPPED) and what the diagnosis of a stuck ticket
    asks of the contract (STUCK_CONTRACT, STUCK_SPLIT) name worker.contract when it is set.
    `rail work` starts [worker] command on them; a session a person drives may ignore them."""
    ladder = f.project.config["worker"]["person_ladder" if f.tier == "PERSON" else "ladder"]
    if code in CONTRACT_WORK and f.project.config["worker"]["contract"]:
        ladder = [f.project.config["worker"]["contract"]]
    if action.get("kind") == "agent_task" and ladder:
        model, _, effort = ladder[min(f.attempts.get(f.failing, 0), len(ladder) - 1)].rpartition(":")
        action.update(model=model, effort=effort)
    return action


# The brief a [guides] situation is named in: a table row, or the init task.
GUIDED = {"IMPLEMENT": "start", "STEP_FAILED": "stuck", "ANSWER_FINDINGS": "findings", "REBASING": "conflict",
          "TICKET_LINT": "contract", "SPLIT": "split", "STUCK_SPLIT": "stuck_split", "INIT_TASK": "setup"}


def guide(project, code, action, f=None):
    """The [guides] page for the brief's situation: its text (or the sections the key names) at the end of the
    brief, and the first time for a ticket a `guided` event. The engine puts the text in front of the agent rather
    than naming a page it may not open. A page or section that isn't there adds nothing, and `rail doctor` says so.
    `start` is given once per ticket, and `stuck` only once the same failure has repeated. Returns {situation,
    path}, or None."""
    from . import docs

    situation = GUIDED.get(code)
    if code == "TICKET_LINT" and f and f.ticket and (f.ticket.get("external_id") or "").startswith("coverage:"):
        situation = "setup"  # the contract of a ticket that covers a folder is a set of checks to choose
    path = project.config["guides"][situation] if situation else ""
    given = {e.get("situation") for e in f.t.events if e.get("event") == "guided"} if f else set()
    if not path or (situation == "start" and "start" in given) or (
            situation == "stuck" and f.same.get(f.failing, 0) < 2):
        return None
    text = docs.read_part(path, f.t.worktree if f and f.t.worktree else project.root)
    if not text:
        return None
    end_with(code, action, "guide", text)
    if f and situation not in given and not f.rebasing:  # mid-rebase the engine writes nothing to the ticket
        ensure_local(project, f.t)
        project.append_events(f.t, [event(f.id, "guided", situation=situation, path=path)], f"guide: {situation}")
    return {"situation": situation, "path": path}


def from_facts(f, steps_=None, code=None, **extra):
    row_code, owner, action = first_match(f)
    worker(f, action, row_code)
    if row_code not in ("STOPPED", "TOOL_MISSING") and (owner == "person" or person_next(f)):
        label_wait(f.project, f, row_code)  # the person's inbox is this label, whichever command met the wait
    named = guide(f.project, row_code, action, f)
    if named:
        extra["guide"] = named
    cwd = "." if row_code == "MERGE" else f.cwd  # the merge removes the worktree, so it runs from the project's root
    return answer(f.id, f.state, owner, action, code or row_code, steps_, cwd, tier=f.tier, **extra)


# --- finding the ticket ----------------------------------------------------------


def ticket_from_cwd(project):
    cwd = os.path.realpath(os.getcwd())
    base = os.path.realpath(os.path.join(project.root, ".claude", "worktrees"))
    if cwd.startswith(base + os.sep):
        return os.path.relpath(cwd, base).split(os.sep)[0]
    head = gitx.git(["rev-parse", "--abbrev-ref", "HEAD"], cwd, check=False).stdout.strip()
    m = re.match(r"^(\d+)-", head)
    return m.group(1) if m else None


def requested(project, args):
    """--ticket, then RAIL_TICKET, then the worktree the command runs in."""
    return getattr(args, "ticket", None) or os.environ.get("RAIL_TICKET") or ticket_from_cwd(project)


def load(project):
    """Tickets and their facts. GitHub is read again only when something can have changed there."""
    from .forge import Forge

    earlier = getattr(project, "forge", None)
    if earlier is None or earlier.stale:
        project.forge = Forge(project, earlier)
    tickets = project.tickets()
    return tickets, derive(project, tickets)


# --- moves `next` makes itself -------------------------------------------------------


def ensure_local(project, t):
    """Make the local ticket branch, and fast-forward it to the remote one when that is ahead."""
    if t.remote_branch and project.remote:
        remote_tip = gitx.rev(f"refs/remotes/{project.remote}/{t.remote_branch}", project.root)
        if not t.branch:
            t.branch = t.remote_branch
            gitx.update_ref(project.root, f"refs/heads/{t.branch}", remote_tip, None)
        else:
            local_tip = gitx.rev(f"refs/heads/{t.branch}", project.root)
            if local_tip != remote_tip and gitx.ok(["merge-base", "--is-ancestor", local_tip, remote_tip], project.root):
                if t.worktree:
                    gitx.git(["merge", "--quiet", "--ff-only", remote_tip], t.worktree)
                else:
                    gitx.update_ref(project.root, f"refs/heads/{t.branch}", remote_tip, local_tip)
    t.ref = f"refs/heads/{t.branch}"


def claim(project, t, takeover=False):
    """A claim is a commit with the `claimed` event on the ticket branch, pushed."""
    for _ in range(3):
        ensure_local(project, t)
        before = gitx.rev(t.ref, project.root)
        url = session_url()  # in a cloud session: the conversation a person can open from the ticket
        claimed = event(t.id, "claimed", session=project.session, takeover=takeover,
                        **({"session_url": url} if url else {}))
        result = project.append_events(t, [claimed], "claim" if not takeover else "take over")
        if result != "rejected":
            return True
        # The branch moved on the remote: drop the local claim and look again.
        project.sync()
        remote_tip = gitx.rev(f"refs/remotes/{project.remote}/{t.remote_branch or t.branch}", project.root)
        gitx.update_ref(project.root, t.ref, remote_tip, gitx.rev(t.ref, project.root))
        fresh = project.tickets().get(t.id)
        if not fresh or fresh.last("claimed") or remote_tip == before:
            return False
        t.__dict__.update(fresh.__dict__)
    return False


def make_ready(project, t, run, fresh=False):
    """A worktree for the ticket, with setup run in it. A fresh claim starts from the current base branch: the
    branch holds only the ticket and its journal, so the rebase is clean, and an `after` ticket's merged work is
    there from the start."""
    if not t.worktree:
        steps.make_worktree(project, t)
        base_tip = gitx.rev(project.base_ref, project.root)
        if fresh and base_tip and not gitx.ok(["merge-base", "--is-ancestor", base_tip, "HEAD"], t.worktree):
            project.note_rewrite(t.branch)
            gitx.git(["rebase", "--quiet", base_tip], t.worktree)
            if project.remote:
                project.push_branch(t.branch)
        steps.setup(project, t, run)
        if run.events:
            project.append_events(t, run.events, "setup")
        found = steps.base_checks(project, t) if fresh and run.ok else None
        if found:
            project.append_events(t, [found], "base checks")
        from . import revert
        reverted = revert.target(project, t.ticket, project.tickets()) if fresh and run.ok else None
        if reverted and reverted[1]:
            # A revert's work is the engine's where it can be: the reverse goes into the worktree's files, for the
            # ship to commit. Where it no longer applies, the brief asks an agent to undo the change by hand.
            revert.apply(project, reverted[1], t.worktree)


def contract_pr(f):
    """The title and description of a contract pull request: the ticket as it stands, for a person to approve."""
    title = f"{f.id}: [contract] {f.ticket.title}"
    adopted = f.t.last("adopted")
    holds = (f"It holds the contract and the work adopted from branch {adopted.get('branch')}, which no reviewer has"
             " seen yet: the review comes after your approval, on this same pull request" if adopted else
             "It holds only the contract: the work comes after your approval, on this same pull request")
    body = (f"The contract of ticket {f.id} ({f.tier}). Approve it with the label `rail:go`, or say \"accept {f.id}\"."
            f" To change it, comment here. To reject it, close this pull request.\n\n"
            f"**Don't merge it.** {holds}, and the `rail` check stays red until it ships.\n\n{f.ticket.text}")
    return title, body


def restart_on_base(project, f, run):
    """A pull request merged before its ticket shipped has put the branch's commits on the base branch as one
    squash, and a branch can't be rebased over its own squash. So the branch starts again from the base: the commits
    made after the merge are replayed, and nothing else. Uncommitted work in the worktree is kept."""
    t = f.t
    merged_head = f.pr["head"]["sha"] if f.pr and f.pr.get("merged_at") and f.pr.get("head") else None
    base_tip, tip = gitx.rev(project.base_ref, project.root), gitx.rev(t.ref, project.root) if t.ref else None
    if not merged_head or not tip or not base_tip or gitx.ok(["merge-base", "--is-ancestor", base_tip, tip], project.root):
        return True  # no merged pull request to start again from, or the branch is on the base already
    if not gitx.ok(["merge-base", "--is-ancestor", merged_head, tip], project.root):
        return True  # the branch isn't built on what was merged: an ordinary rebase is right for it
    project.note_rewrite(t.branch)
    if tip == merged_head:
        if t.worktree:
            moved = gitx.git(["reset", "--quiet", "--keep", base_tip], t.worktree, check=False).returncode == 0
        else:
            moved = gitx.update_ref(project.root, t.ref, base_tip, tip)
    elif t.worktree:
        moved = gitx.git(["rebase", "--quiet", "--autostash", "--onto", base_tip, merged_head], t.worktree,
                         check=False).returncode == 0
        if not moved:
            gitx.git(["rebase", "--abort"], t.worktree, check=False)
    else:
        return True  # commits made after the merge are replayed once the ticket has its worktree
    return run.record("rebase", moved, project.patch_id(t.ref) if moved else None,
                      f"onto {project.base}: its pull request was merged before the work shipped",
                      output=f"The branch {t.branch} couldn't be moved onto {project.base} after its pull request was"
                             f" merged early. Rebase it yourself in {project.rel(t.worktree) if t.worktree else 'a worktree'}"
                             f" (git rebase --onto {project.base} {merged_head[:12]}), then run: rail next")


def restart_branch(project, f, run):
    """Start the ticket's branch again from the base branch, under a new name. Either the old branch's commits hold a
    secret, and the secret scan reads every commit of a branch, so it would fail there for good; or the diagnosis of
    a stuck ticket judged that its attempts share a mistake. The new branch has one commit on the base's tip, with
    the ticket and its journal as the old branch had them; none of the work comes along, since the work is where the
    secret or the mistake is. The old branch and its pull request are closed."""
    t, q = f.t, f.restart_due
    ensure_local(project, t)
    root, old = project.root, t.branch
    old_tip, base_tip = gitx.rev(t.ref, root), gitx.rev(project.base_ref, root)
    taken = {line.rsplit("/", 1)[-1] for line in gitx.out(["for-each-ref", "--format=%(refname)"], root).splitlines()}
    name = started_again(old)
    while name in taken:
        name = started_again(name)
    # What the branch added under .rail/tickets and .rail/journal, and nothing the base has changed since.
    fork = gitx.out(["merge-base", base_tip, old_tip], root).strip()
    kept = gitx.out(["diff", "--name-only", "--diff-filter=AM", fork, old_tip, "--", *NON_PRODUCT], root).splitlines()
    blobs = gitx.read_blobs([f"{old_tip}:{path}" for path in kept], root)
    commit = gitx.commit_files(root, base_tip, {path: blobs[f"{old_tip}:{path}"] or "" for path in kept},
                               f"{t.id}: start again from {project.base}")
    gitx.update_ref(root, f"refs/heads/{name}", commit, None)
    if t.worktree:
        if gitx.dirty(t.worktree):
            # Work nobody committed stays on this machine, out of the new branch: it may hold the secret too, or the
            # mistake the attempts shared.
            gitx.git(["stash", "push", "--quiet", "--include-untracked", "-m",
                      f"rail: ticket {t.id} before its branch was started again"], t.worktree, check=False)
        gitx.git(["checkout", "--quiet", "--force", name], t.worktree)
    gitx.git(["branch", "-D", old], root, check=False)
    fact, stuck = q.get("fact") or {}, q["type"] == "stuck"
    note = (q.get("answer") or {}).get("evidence") if stuck else None
    record = event(t.id, "restarted", question=q["id"], type=q["type"], branch=old, to=name,
                   **{key: fact[key] for key in ("rule", "file") if fact.get(key)}, **({"note": note} if note else {}))
    t.branch, t.ref, t.remote_branch = name, f"refs/heads/{name}", None
    project.append_events(t, [record], f"start again from {project.base}")
    if f.pr_open:
        why = ("its attempts here kept failing, and a diagnosis judged that they share a mistake" if stuck else
               "this branch's commits hold a secret a person has rotated")
        project.forge.comment(f.pr["number"], f"Ticket {t.id} goes on, on the branch `{name}`: {why}, so the work starts"
                                              f" again from `{project.base}`.\n{ENGINE_MARK}")
        project.forge.update_pr(f.pr["number"], state="closed")
    run.steps.append({"step": "restart", "status": "ran", "result": "pass", "detail": f"{old} -> {name}"})
    return True


def ensure_pr(project, f, receipts):
    """Every wait after add has a PR to label: a contract PR at add for a PERSON ticket, and a PR at claim for
    an AUTO one."""
    from .forge import ForgeError

    forge, t = project.forge, f.t
    if not forge or not forge.ok or f.pr_open or not t.name or not gitx.rev(
            f"refs/remotes/{project.remote}/{t.name}", project.root):
        return f.pr
    if f.state == "new":
        if f.lint_errors or not f.approve_first:
            return None  # only a contract a person approves before the build has a pull request of its own
        title, body = contract_pr(f)
    elif f.state in OPEN and f.shipped:
        title, body = described(project, f)  # opened after the ship: at the claim GitHub could not be reached
    elif f.state in OPEN:
        title = f"{t.id}: {f.ticket.title}"
        body = (f"{f.ticket.sections.get('Why', '')} (ticket {t.id})\n\nNot shipped yet: the rail check stays red until"
                f" the ticket ships.")
    else:
        return None
    try:
        pr = forge.open_pr(t.name, title, body)
        receipts.append({"step": "pr", "status": "ran", "result": "pass", "detail": f"opened #{pr['number']}"})
        return pr
    except ForgeError as e:
        receipts.append({"step": "pr", "status": "unavailable", "detail": str(e)[:200]})
        return None


def described(project, f):
    """The title and description of a shipped ticket's pull request, from the ticket as its branch has it."""
    ticket = Ticket(gitx.read_blobs([f"{f.t.ref}:{ticket_path(f.id)}"], project.root)[f"{f.t.ref}:{ticket_path(f.id)}"])
    return steps.describe(project, f.t, ticket, f.tier, evidence=evidence_link(project, f))


def evidence_link(project, f):
    """The link to what the CI run of the pull request's head uploaded as `rail-evidence`, for a ticket whose last
    ship drove the product. It is looked up once the head's checks are green, which is after the upload, and kept
    in the local cache by head: the journal takes no commit between green CI and the merge."""
    from .forge import ForgeError

    sha = (f.pr or {}).get("head", {}).get("sha")
    if not project.remote or not f.pr_open or not sha or not steps.drove(f.t):
        return None
    kept = (project.cache_read("evidence-link", f.id) or "").split()
    if kept and kept[0] == sha:
        return kept[1] if len(kept) > 1 else None
    if f.ci != "green":
        return None
    try:
        url = project.forge.evidence(sha)
    except ForgeError:
        return None  # looked up again by the next command
    project.cache_write("evidence-link", f.id, f"{sha} {url}" if url else sha)
    return url


def update_pr(project, f, receipts):
    """At ship, the PR's title loses [contract] and its description becomes the ticket's."""
    from .forge import ForgeError

    if not f.pr_open or not f.shipped:
        return
    subject, body = described(project, f)
    if f.pr.get("title") == subject and f.pr.get("body") == body:
        return
    try:
        project.forge.update_pr(f.pr["number"], title=subject, body=body)
    except ForgeError as e:
        receipts.append({"step": "pr", "status": "unavailable", "detail": str(e)[:200]})


def person_comments(project, f):
    """PR comments since the ticket's last journal event: what a person said during the wait.

    Only people who can push to the repository speak for it. On a public repository anyone can comment, and a
    stranger's comment would reach the agent as the owner's words; a bot's (author_association NONE) is no person's.
    The engine's own comments carry ENGINE_MARK and are left out too."""
    if not f.pr:
        return ""
    moves = [e["at"] for e in f.t.events if e.get("event") != "saved" and e.get("at")]  # a save isn't a move
    since = moves[-1] if moves else ""
    def theirs(c):
        return (c.get("created_at", "") >= since and c.get("body") and c.get("author_association") in TRUSTED
                and ENGINE_MARK not in c["body"])

    said = [strip_hidden(c["body"])[0].strip() for c in project.forge.comments(f.pr["number"]) if theirs(c)]
    # A comment on a line of the diff, such as an answer to a "Read these" item, is the person's word too.
    for c in project.forge.line_comments(f.pr["number"]):
        text = strip_hidden(c["body"])[0].strip() if theirs(c) else ""
        if text:
            said.append(f"{c.get('path')}:{c.get('line') or c.get('original_line')}: {text}")
    return "\n".join(s for s in said if s)  # what GitHub hides in a comment, its reader didn't write for the agent


def wait_code(f):
    """The code of the wait for a person the ticket is at, or "": what the table says with a rail:go left out. A
    person's act records it, so rail stats can say which waits take the time."""
    labels, f.labels = f.labels, f.labels - {"rail:go"}
    try:
        code, owner, _ = first_match(f)
        return code if owner == "person" else ""
    finally:
        f.labels = labels


def answers_wait(f):
    """Whether a rail:go on the ticket answers a wait for a person."""
    return "rail:go" in f.labels and bool(wait_code(f))


def label_merges_nothing(project, f, receipts):
    """Whether a rail:go sits on a PERSON ticket that waits for its merge on GitHub. The merge is the person's own
    act, made with GitHub's merge button: the label merges nothing, and an event on the branch would start its
    checks again and hold the merge. So the label is taken off and the ticket is read without it."""
    if not ("rail:go" in f.labels and project.remote and f.pr_open and wait_code(f) == "MERGE_BY_PERSON"):
        return False
    try:
        project.forge.remove_label(f.pr["number"], "rail:go")
    except ForgeError:
        pass  # the next run takes it off
    f.labels = f.labels - {"rail:go"}
    receipts.append({"step": "go", "status": "not_run",
                     "detail": f"the label rail:go merges nothing on ticket {f.id}: a person merges its pull request on GitHub"})
    return True


def transition(project, f, code):
    """Make one of the moves the table leaves to `next`. False when another clone got there first."""
    t = f.t
    run = steps.Run(project, t)
    project.busy(t.id, wait=True)  # no save while the engine moves the ticket's branch or worktree
    if code == "ACCEPT_AUTO":
        ensure_local(project, t)
        project.append_events(t, [accepted_event(project, t.id, f.ticket, f.tier, "engine", "lint")], "accept")
    elif code == "CONSULT":
        from . import consult
        ensure_local(project, t)
        last = [e for e in t.events if e.get("event") == "step" and e.get("step") == f.consult_due]
        question = (f"The step '{f.consult_due}' failed {f.attempts.get(f.consult_due)} times. What is wrong, and"
                    " should the agent proceed, change its approach, or stop and ask a person?")
        consult.ask(project, f, "retry_cap", f.consult_due, question, last[-1].get("detail", "") if last else "", run)
        commit(project, f, run, "consult")
    elif code == "RESTART":
        restart_branch(project, f, run)
    elif code == "DIAGNOSE":
        # One run that did not write the change says why the ticket is stuck, before it is dropped or waits.
        from . import triage
        from .table import stuck_reason
        ensure_local(project, t)
        q = f.diagnosis
        if not q:
            record = triage.raise_stuck(f, stuck_reason(f)[0], list(f.capped))
            run.events.append(record)
            q = dict(record, answers=[], answer=None)
        # The run's worktree is put back as the branch has it afterwards: work nobody committed is kept aside.
        aside = bool(gitx.dirty(t.worktree, exclude=[".rail/journal"])) and gitx.git(
            ["stash", "push", "--quiet", "--include-untracked", "-m", f"rail: ticket {t.id} during its diagnosis"],
            t.worktree, check=False).returncode == 0
        triage.run(project, f, run, q)
        if aside:
            gitx.git(["stash", "pop", "--quiet"], t.worktree, check=False)
        commit(project, f, run, "diagnosis")
    elif code == "CLAIM":
        number = ISSUE.fullmatch((f.ticket.get("external_id") or "") if f.ticket else "")
        links = issue_after(project, load(project)[1], int(number.group(1))) if number and project.forge \
            and project.forge.ok else None
        new = [a for a in links or [] if a not in f.ticket.after]
        if new:
            # A link made on GitHub since the issue came in: the ticket waits for it, unclaimed.
            said = ", ".join(after_name(a) for a in new)
            extend_after(project, f, new, f"on GitHub, {said} blocks issue #{number.group(1)}")
            run.steps.append({"step": "after", "status": "ran", "result": "pass",
                              "detail": f"waits for {said}: GitHub links it as blocking issue #{number.group(1)}"})
            return True, run
        if not claim(project, t):
            return False, run
        make_ready(project, t, run, fresh=True)
        tickets, facts = load(project)
        ensure_pr(project, facts[t.id], run.steps)
    elif code == "CONTRACT_MERGED":
        # A person merged the contract's pull request. That is their approval: the ticket goes on, on its branch,
        # made again from the base when GitHub deleted it, and gets a new pull request at its claim.
        if not t.name:
            name = branch_name(f.ticket)
            gitx.update_ref(project.root, f"refs/heads/{name}", gitx.rev(project.base_ref, project.root), None)
            t.branch, t.ref = name, f"refs/heads/{name}"
        ensure_local(project, t)
        restart_on_base(project, f, run)
        run.events.append(accepted_event(project, t.id, f.ticket, f.tier, "person", "merge", wait="APPROVE_CONTRACT"))
        project.append_events(t, run.events, "accept: the contract was merged")
        run.events = []
        run.steps.append({"step": "contract", "status": "ran", "result": "pass",
                          "detail": "its pull request was merged before the work: taken as the approval"})
    elif code == "GO":
        # A person's rail:go: it approves a contract or an amend, or continues any other wait.
        waited = wait_code(f)
        if label_merges_nothing(project, f, run.steps):
            return True, run
        note = person_comments(project, f) or None
        ensure_local(project, t)
        if waited != "BUDGET" and (f.state == "new" or f.amend_pending):
            record = accepted_event(project, t.id, f.ticket, f.tier, "person", "label", note, wait=waited)
        else:
            record = event(t.id, "continued", via="label", **({"wait": waited} if waited else {}),
                           **({"note": note} if note else {}))
        project.append_events(t, [record], "continue")
        for label in ("rail:go", "rail:needs-you", "rail:hold"):
            project.forge.remove_label(f.pr["number"], label)
        if waited and f.in_flight and f.claimed_elsewhere and not claim(project, t, takeover=True):
            # The session that claimed it was waiting for this answer, not working. The run that reads the answer
            # goes on with the ticket: the label is gone now, so no later run would be started for it.
            return False, run
    elif code == "REBASE_AFTER":
        # A ticket this one comes after merged while this one was in flight: the work goes on on top of it, and a
        # ship done before it no longer counts, since its patch changes.
        ensure_local(project, t)
        if not t.worktree:
            make_ready(project, t, run)
        project.note_rewrite(t.branch)
        before = project.patch_id(t.ref)
        named = ", ".join(f"ticket {nn}" for nn in f.after_unbased)
        if gitx.git(["rebase", "--quiet", "--autostash", gitx.rev(project.base_ref, project.root)], t.worktree,
                    check=False).returncode:
            gitx.git(["rebase", "--abort"], t.worktree, check=False)
            run.record("rebase", False, before, f"conflict while moving onto {project.base} after {named} merged",
                       output=f"{named.capitalize()}, which ticket {t.id} comes after, has merged. Rebasing {t.branch}"
                              f" onto {project.base} conflicts: in {project.rel(t.worktree)} run git rebase"
                              f" {project.base}, resolve each file, then rail advance {t.id}.")
            commit(project, f, run, "rebase failed")
        else:
            run.record("rebase", True, project.patch_id(t.ref), f"onto {project.base}: {named} merged")
            commit(project, f, run, "rebase")
    elif code == "REBASE_BEHIND":
        # The base requires up-to-date branches: rebase the shipped PR with no agent work.
        ensure_local(project, t)
        if not t.worktree:
            make_ready(project, t, run)
        project.note_rewrite(t.branch)
        before = project.patch_id(t.ref)
        if gitx.git(["rebase", "--quiet", gitx.rev(project.base_ref, project.root)], t.worktree, check=False).returncode:
            gitx.git(["rebase", "--abort"], t.worktree, check=False)
            run.record("rebase", False, before, "conflict while bringing the PR up to date",
                       output=f"Rebasing {t.branch} conflicts. Run rail advance {t.id}, resolve the conflict, and run it again.")
            commit(project, f, run, "rebase failed")
        else:
            run.record("rebase", True, project.patch_id(t.ref), f"onto {project.base}")
            if commit(project, f, run, "rebase") == "rejected":
                # Another session rebased and pushed the same ticket first. Its copy is the pull request's; ours
                # holds nothing more than this rebase, so take theirs.
                theirs = gitx.rev(f"refs/remotes/{project.remote}/{t.branch}", project.root)
                rebased = theirs and gitx.ok(["merge-base", "--is-ancestor", gitx.rev(project.base_ref, project.root),
                                              theirs], project.root)
                if rebased and gitx.git(["reset", "--quiet", "--hard", theirs], t.worktree, check=False).returncode == 0:
                    from . import forge
                    forge.expire()  # the pull request's head moved, by their push
                    run.steps[:] = [s for s in run.steps if s["step"] not in ("push", "rebase")]
                    run.steps.append({"step": "rebase", "status": "not_run", "detail": "another session rebased it first"})
    elif code == "STUCK":
        # Dropped with a record: the dropped event, the mark, the pull request closed and the issue told why. The
        # worktree and branches go once the mark is written; until then the ticket rests (DROP_PENDING).
        from .table import stuck_reason
        reason, step, signature = stuck_reason(f)
        drop(project, f, "engine", reason, run.steps, step=step, signature=signature)
        tickets, facts = load(project)
        if not facts[t.id].drop_pending:
            steps.remove_ticket(project, facts[t.id].t)
    elif code == "RESUME":
        ensure_local(project, t)
        if f.claimed_elsewhere and not claim(project, t, takeover=True):
            return False, run
        make_ready(project, t, run)
        tickets, facts = load(project)
        ensure_pr(project, facts[t.id], run.steps)
    return True, run


def settle(project, nn, explicit):
    """Read the table for one ticket, making the moves `next` makes itself, until a row names a move to report."""
    receipts, reran_setup = [], False
    for _ in range(6):
        tickets, facts = load(project)
        f = facts[nn]
        f.explicit = explicit
        code, owner, action = first_match(f)
        if code == "STOPPED":
            return f, receipts  # a person's brake: nothing is claimed, moved or repaired
        if code == "SETUP_FAILED" and explicit and not reran_setup:
            # `next --ticket NN` runs a failed setup again, once (the SETUP_FAILED brief says so).
            run = steps.Run(project, f.t)
            steps.setup(project, f.t, run)
            project.append_events(f.t, run.events, "setup")
            receipts += run.steps
            reran_setup = True
            continue
        if code not in TRANSITIONS:
            if f.state in OPEN and f.forge and not f.pr_open and f.t.branch and not f.claimed_elsewhere and not f.rebasing:
                # Its pull request was merged or lost before the work shipped: the ticket goes on, with a new one.
                run = steps.Run(project, f.t)
                if f.contract_merged:
                    restart_on_base(project, f, run)
                    if run.events:
                        commit(project, f, run, "start again from the base")
                    receipts += run.steps
                if run.ok and ensure_pr(project, f, receipts):
                    continue
            return f, receipts
        done, run = transition(project, f, code)
        receipts += run.steps
        if not done:
            return None, receipts
    raise AssertionError(f"ticket {nn} did not settle")


def cleanup(project, tickets, facts):
    leftovers = []
    for nn, f in facts.items():
        if f.state == "dropped" and f.pr and not f.dropped_event and f.t.name:
            # A pull request closed by hand is a person's drop: it gets the same cleanup as rail drop, and the same
            # mark, so rail stats still counts it once the branch is gone.
            closed = {"by": "person", "reason": "its pull request was closed without a merge"}
            if not finish_drop(project, f, [], closed):
                continue
        if f.drop_pending and not finish_drop(project, f, []):
            continue  # still no mark: the drop keeps everything
        if f.state in ("merged", "dropped"):
            leftovers += steps.remove_ticket(project, f.t)
    return leftovers


# --- verbs ---------------------------------------------------------------------------


def requested_event(nn, ticket, via, channel, **extra):
    """Where the ticket came from, and the `## Grilling` record when someone questioned the person who asked for
    it. rail stats reads it."""
    record, _ = ticket.grilling()
    fields = {"via": via, "channel": (record or {}).get("channel") or channel, "grilled": record is not None,
              "assumed": len(ticket.open_assumptions())}
    fields.update({k: v for k, v in (record or {}).items() if k != "channel" and v not in (None, "")})
    if ticket.get("external_id"):
        fields["external_id"] = ticket.get("external_id")  # a drop mark keeps it: rail stats counts by source
    fields.update({k: v for k, v in extra.items() if v})
    return event(nn, "requested", **fields)


def with_kinds(project, text):
    """The ticket text with the tier its scope's paths set, and, when they set one, a person_reason naming every kind
    they reach, each as "kind: path" with the first path that reaches it, parts separated by "; ", unless the ticket
    has one already. Text whose front matter or tier is malformed is left to lint."""
    ticket = Ticket(text)
    if ticket.errors or ticket.tier not in TIERS:
        return text
    tier, found = floor(project, ticket.scope)
    if not found:
        return text
    if tier != ticket.tier:
        text = with_tier(text, tier)
    if not ticket.get("person_reason"):
        first = {}
        for kind, path, _ in found:
            first.setdefault(kind, path)
        text = with_field(text, "person_reason", "; ".join(f"{kind}: {path}" for kind, path in first.items()))
    return text


def create_ticket(project, text, via="add", channel="session", parent=None, key=None, approved=False, **extra):
    """Take the next ID and make the ticket's branch with the ticket file, without touching any checkout. The
    journal starts with a `requested` event; an AUTO ticket that passes lint is accepted at once, and so is a PERSON
    one a person `approved` by asking for it with a label. The branch starts from the base branch, or from `parent`
    (an adopted branch's head). Returns (id, branch, push result)."""
    base_tip = gitx.rev(project.base_ref, project.root)
    if not base_tip:
        raise RailError(f"the base branch '{project.base}' has no commits yet")
    tickets = project.tickets()

    def build(nn):
        # A kind's paths raise the tier: the ticket says so, with the kind in person_reason, and that tier freezes.
        body = with_kinds(project, with_id(text, nn))
        ticket = Ticket(body)
        files = {ticket_path(nn): body}
        events = []
        if not lint(ticket) and ticket.tier == "AUTO":
            events.append(accepted_event(project, nn, ticket, "AUTO", "engine", "lint"))
        elif not lint(ticket) and approved:
            events.append(accepted_event(project, nn, ticket, ticket.tier, "person", "label", wait="APPROVE_CONTRACT"))
        events.insert(0, requested_event(nn, ticket, via, channel, **extra))
        files[events_path(nn)] = "".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events)
        return gitx.commit_files(project.root, parent or base_tip, files, f"{nn}: add ticket: {ticket.title}")

    nn, commit = project.take_id(project.max_id(tickets) + 1, build, label=Ticket(text).title or "", key=key)
    if nn is None:
        return None, None, None  # another session took this request in a moment ago
    branch = branch_name(Ticket(with_id(text, nn)))
    if not gitx.update_ref(project.root, f"refs/heads/{branch}", commit, None):
        raise RailError(f"branch {branch} already exists")
    pushed = project.push_branch(branch) if project.remote else None
    if pushed == "ok":
        project.sync()
    return nn, branch, pushed


# The last line of `rail add`'s answer. Its move is CLAIM, and a session that filed a person's request would go on and
# build it in the same turn.
STOP_LINE = "If a person asked you for this work, stop here and tell them the ticket number: another session builds it."


def cmd_add(project, args):
    if args.file == "-":
        text = sys.stdin.read()
    else:
        with open(args.file) as f:
            text = f.read()
    text = with_kinds(project, text)
    errors = lint(Ticket(text))
    if errors:
        return answer(owner="agent", code="TICKET_LINT",
                      action={"kind": "agent_task", "brief": "Fix the ticket, then run rail add again:\n- " + "\n- ".join(errors)},
                      steps_=[{"step": "ticket-lint", "status": "ran", "result": "fail", "detail": "; ".join(errors)}])
    project.sync()
    errors = after_errors(project.tickets(), Ticket(text).after, external=Ticket(text).get("external_id") or "")
    if errors:
        return answer(owner="agent", code="TICKET_LINT",
                      action={"kind": "agent_task", "brief": "Fix the ticket, then run rail add again:\n- " + "\n- ".join(errors)},
                      steps_=[{"step": "ticket-lint", "status": "ran", "result": "fail", "detail": "; ".join(errors)}])
    from . import sources
    external = Ticket(text).get("external_id")
    if sources.owner(project, external):  # a source's ticket: one open ticket per key, and no more than max_open
        tickets, facts = load(project)
        sources.check_add(project, facts, external)
    nn, branch, pushed = create_ticket(project, text)
    tickets, facts = load(project)
    f = facts[nn]
    receipts = [{"step": "ticket-lint", "status": "ran", "result": "pass"}]
    if pushed:
        receipts.append({"step": "push", "status": "ran" if pushed == "ok" else "unavailable",
                         **({"result": "pass"} if pushed == "ok" else {})})
    if ensure_pr(project, f, receipts):
        tickets, facts = load(project)
        f = facts[nn]
    return from_facts(f, receipts, branch=branch) | {"note": STOP_LINE}


def cmd_adopt(project, args):
    """`rail adopt [BRANCH]` reads a branch with no ticket and hands the agent a ticket draft; it creates nothing.
    `rail adopt BRANCH FILE` runs the draft's checks on the base and on the branch, and when each is red on the
    base and green on the branch, files the ticket with the branch's commits on its own branch, claimed by this
    session. The adopted branch is left as it is."""
    from . import adopt

    project.sync()
    tickets = project.tickets()
    branch, head = adopt.resolve(project, tickets, args.branch)
    if not args.file:
        rows = adopt.files(project, head)
        changed = [p for p, _, _ in rows]
        size, _ = rules.size(project, head)
        tier, why = adopt.tier(project, changed, size)
        path = adopt.write_draft(branch, adopt.draft(project, tier, adopt.scope(project, head, changed)))
        return answer(owner="agent", code="ADOPT", branch=branch, head=head, draft=path, size=size, tier=tier,
                      files=[{"path": p, "added": a, "deleted": d} for p, a, d in rows],
                      action={"kind": "agent_task", "brief": adopt.brief(project, branch, head, rows, size, tier, why,
                                                                         path)})
    with open(args.file) as f:
        text = with_kinds(project, f.read())
    errors = lint(Ticket(text)) or after_errors(tickets, Ticket(text).after)
    if errors:
        return answer(owner="agent", code="TICKET_LINT", action={"kind": "agent_task", "brief": (
            f"Fix the ticket, then run rail adopt {branch} {args.file} again:\n- " + "\n- ".join(errors))},
                      steps_=[{"step": "ticket-lint", "status": "ran", "result": "fail", "detail": "; ".join(errors)}])
    receipts = [{"step": "ticket-lint", "status": "ran", "result": "pass"}]
    # The one gate that exists only here: the work is done already, so each check must show it.
    run = steps.Run(project, type("T", (), {"id": ""})())
    base_tip = gitx.rev(project.base_ref, project.root)
    found = adopt.gate(project, Ticket(text).checks(), base_tip, head, run)
    if found is None:
        return answer(owner="agent", code="ADOPT_SETUP_FAILED", steps_=receipts + run.steps, action={
            "kind": "agent_task", "brief": f"{run.failure[1]}\n\nNothing was created. Fix setup, then run rail adopt"
                                           f" {branch} {args.file} again."})
    refused = adopt.refusal(project, branch, *found)
    checks = [{"command": b["command"], "base": b["result"], "branch": a["result"]} for b, a in zip(*found)]
    receipts.append({"step": "adopt-checks", "status": "ran", "result": "fail" if refused else "pass",
                     "detail": f"{len(checks)} checks on {project.base} and {branch}"})
    if refused:
        return answer(owner="agent", code="ADOPT_CHECKS", steps_=receipts, checks=checks,
                      action={"kind": "agent_task", "brief": refused})

    nn, name, pushed = create_ticket(project, text, via="adopt", parent=head)
    t = project.tickets()[nn]
    project.append_events(t, [event(nn, "adopted", branch=branch, head=head[:12]),
                              event(nn, "base_checks", base=base_tip[:12], checks=found[0])], "adopt")
    claim(project, t)
    run = steps.Run(project, t)
    make_ready(project, t, run)  # not fresh: the branch keeps its commits as they are, and ship rebases them
    receipts += run.steps
    tickets, facts = load(project)
    if ensure_pr(project, facts[nn], receipts):
        tickets, facts = load(project)
    f = facts[nn]
    was = {"branch": branch, "head": head[:12]}
    said = adopted_line(nn, name, was)
    if first_match(f)[0] == "IMPLEMENT":
        command = f"rail advance {nn}"
        return answer(nn, f.state, "agent", {"kind": "script", "brief": f"{said} Next: {command}", "command": command},
                      "ADOPTED", receipts, f.cwd, tier=f.tier, branch=name, adopted=branch, checks=checks)
    result = from_facts(f, receipts, branch=name, adopted=branch, checks=checks)
    action = result["action"]
    if "facts" in action:
        action["facts"]["adopted"] = was
        action["brief"] = render_brief(result["reason"]["code"], action["facts"])
    else:
        action["brief"] = f"{said}\n\n{action['brief']}"
    return result


def stub(title, request, external_id, caused_by="", after=(), why=""):
    """An intake ticket: the request verbatim, with the contract and tier for the agent to write. `after` and `why`
    come from the engine, for the fix after a failed dev deploy."""
    # The request is quoted: a heading in it ("## Done Contract") must not become a section of the ticket.
    quoted = "\n".join(("> " + line).rstrip() for line in request.strip().splitlines())
    return "\n".join(["+++", f"title = {json.dumps(title)}", 'tier = ""', "scope_paths = []",
                      *([f"after = {json.dumps(list(after))}"] if after else []),
                      f"external_id = {json.dumps(external_id)}", f"caused_by = {json.dumps(caused_by)}", "+++", "",
                      "## Request", quoted, "", "## Why", *([why] if why else []), "", "## Done Contract", ""])


def caused_by(project, request):
    """An issue from a failed dev deploy starts with `Commit: <sha>`; the commit's Ticket: trailer caused it."""
    m = re.match(r"\s*Commit:\s*([0-9a-f]{7,40})", request)
    if not m:
        return ""
    body = gitx.git(["log", "-1", "--format=%B", m.group(1)], project.root, check=False).stdout
    ticket = re.search(r"^Ticket: (\d+)", body, re.M)
    return ticket.group(1) if ticket else ""


def intake_one(project, facts, title, request, external_id, channel, trusted=False, filed_by=None, smoke=None,
               after=()):
    """Make a ticket unless a ticket for this external id is open or merged. Returns its id, or None.

    A request that is a whole ticket (it starts with the `+++` front matter, as a grilling bot files it) becomes the
    ticket as it is, when it passes lint and comes from someone who can push to the repository: its checks run on
    the machine, so a stranger's ticket is only ever a request. Anything else becomes a stub whose contract the
    agent writes. `after`: what the ticket waits for besides what the request says, from GitHub's issue links."""
    if taken_in(facts, external_id):
        return None
    # The person who handed this over read it rendered, where an HTML comment doesn't show: what they couldn't see
    # goes into no ticket.
    request, hidden = strip_hidden(request)
    if request.lstrip().startswith("+++"):
        text = request.lstrip()
        try:
            text = with_kinds(project, with_field(text, "external_id", external_id))
            errors = lint(Ticket(text)) if trusted else ["the issue's author can't push to the repository"]
            if not errors:
                errors = after_errors(project.tickets(), Ticket(text).after, external=external_id)
            if not errors and after:
                text = with_field(text, "after", list(dict.fromkeys([*Ticket(text).after, *after])))
        except StopIteration:
            errors = ["the front matter has no closing '+++' line"]
        if not errors:
            nn, _, _ = create_ticket(project, text, via="intake", channel=channel, filed_by=filed_by, key=external_id,
                                     hidden_removed=hidden)
            return nn
        extra = {"filed_by": filed_by, "not_taken": "; ".join(errors)}  # why the ticket became a request
    else:
        extra = {"filed_by": filed_by}
    extra["hidden_removed"] = hidden
    smoke = smoke or {}
    extra.update({k: smoke[k] for k in ("smoke", "opened") if smoke.get(k)})
    text = stub(title, request, external_id, caused_by(project, request),
                list(dict.fromkeys([*smoke.get("after", ()), *after])), smoke.get("why", ""))
    nn, _, _ = create_ticket(project, text, via="intake", channel=channel, key=external_id, **extra)
    return nn


def taken_in(facts, external_id):
    """A ticket for this external id is open or merged: intake makes none."""
    return any(f.ticket and f.ticket.get("external_id") == external_id and f.state != "dropped" for f in facts.values())


def issue_after(project, facts, number):
    """`after` entries from GitHub's own issue links: github#B for each issue B that blocks issue `number` and whose
    work is not in yet, which is while B is open or a ticket made from it is neither merged nor dropped. One call.
    None when GitHub can't say."""
    try:
        blockers = project.forge.blocked_by(number)
    except ForgeError:
        return None
    found = []
    for b, state in sorted(blockers.items()):
        parts = [f for f in facts.values() if f.ticket and f.ticket.get("external_id") == f"github#{b}"]
        if state == "open" or any(f.state not in ("merged", "dropped") for f in parts):
            found.append(f"github#{b}")
    return found


def extend_after(project, f, entries, reason):
    """Add `entries` to a ticket's `after` on its branch, with an `amended` event that says why. The contract is
    unchanged, so nobody approves it: the ticket only waits longer."""
    t = f.t
    text = with_field(f.ticket.text, "after", list(dict.fromkeys([*f.ticket.after, *entries])))
    ensure_local(project, t)
    project.append_events(t, [after_amended(t.id, text, reason)], f"wait for {', '.join(entries)}",
                          files={ticket_path(t.id): text})


def after_amended(nn, text, reason):
    """The `amended` event of an `after` the engine extended: no contract changed, so nobody approves it."""
    return event(nn, "amended", contract=Ticket(text).contract_hash(), changed=["after"], added_paths=[],
                 needs_approval=False, by="engine", reason=reason)


def cover_ticket(project, folder, request):
    """The ticket that covers a folder inside no project (rail docs languages), unless one that is not dropped is
    there already. It is PERSON from the start: its work is in .rail/config.toml, which is the kind `controls`. Its
    contract is the contract writer's to write. Returns its id, or None."""
    key = f"coverage:{folder}"
    _, facts = load(project)
    if any(f.ticket and f.ticket.get("external_id") == key and f.state != "dropped" for f in facts.values()):
        return None
    quoted = "\n".join(("> " + line).rstrip() for line in request.strip().splitlines())
    text = "\n".join(["+++", f"title = {json.dumps(f'Cover {folder} with checks')}", 'tier = "PERSON"',
                      'scope_paths = [".rail/config.toml"]',
                      'person_reason = "controls: .rail/config.toml holds the checks every ticket runs"',
                      f"external_id = {json.dumps(key)}", "+++", "", "## Request", quoted, "", "## Why", "",
                      "## Done Contract", ""])
    nn, _, _ = create_ticket(project, text, via="intake", channel="engine", key=key)
    return nn


def ask_coverage(project, facts):
    """When the base branch has moved by a commit no ticket made, and it holds a folder inside no project that
    nothing was answered about: one ticket whose ship asks (rail docs languages). A ticket's own ship asks about
    what that ticket adds; this is for what arrived with no ticket. Returns its id, or None."""
    from . import triage
    base = gitx.rev(project.base_ref, project.root)
    seen = project.cache_read("coverage", "base")
    if not base or seen == base:
        return None
    project.cache_write("coverage", "base", base)
    span = f"{seen}..{base}" if seen and gitx.rev(seen, project.root) else base
    bodies = gitx.out(["log", "--first-parent", "--format=%B%x1e", span], project.root).split("\x1e")
    if seen and all(re.search(r"^Ticket: \d+", body, re.M) for body in bodies if body.strip()):
        return None  # only tickets merged: each asked at its own ship
    loose = project.layout(base).unanswered()
    covered = triage.covering(project)
    folders = [folder for folder in loose if folder not in covered]
    asking = any(f.asks_coverage and f.state not in ("merged", "dropped") for f in facts.values())
    if not folders or asking:
        return None
    text = "\n".join([
        "+++", 'title = "Ask what the folders inside no project hold"', 'tier = "AUTO"',
        'scope_paths = [".rail/journal/**"]', f'external_id = "coverage#{base[:12]}"', "+++", "",
        "## Why", f"The base branch holds tracked files inside no project, under {', '.join(folders)}, and nothing has"
                  " been answered about them, so no check reads them. They arrived with no ticket. This ticket"
                  " changes no file of the project's: its ship asks what each folder holds, records the answers, and"
                  " files a ticket for each folder that needs checks.", "",
        "## Done Contract",
        "- Check: `git diff --quiet \"$RAIL_BASE\"...HEAD -- . ':(exclude).rail'`", ""])
    nn, _, _ = create_ticket(project, text, via="coverage", channel="engine", key=f"coverage#{base[:12]}")
    return nn


SMOKE_MARK = "<!-- rail-smoke: {number} -->"   # on the brake the engine sets after a failed dev deploy
CHAIN_MARK = "<!-- rail-smoke-chain -->"       # on the comment that says the engine files no second fix


def smoke_first(project, facts, issue):
    """An issue that starts with `Commit: <sha>` reports a failed dev deploy of the ticket that commit merged. The
    change comes out first: a revert ticket, and a brake on what that ticket's scope holds until the revert merges.
    The fix ticket then does the work again, after the revert. A chain ends: when the failed change was itself the
    fix after a failed deploy, or a revert, the engine files no further fix and a person decides.
    Returns (what the fix ticket gets, or None when none is to be filed; the ids of the tickets made here)."""
    from . import revert
    from .forge import ForgeError

    number, forge = issue["number"], project.forge
    cause = facts.get(caused_by(project, issue.get("body") or ""))
    if not cause or not cause.t.merged or not cause.ticket:
        return {}, []
    made, key, sha, title = [], f"smoke#{number}", cause.t.merged, cause.ticket.title
    opened = {"smoke": True, "opened": issue.get("created_at")}
    was_revert = cause.ticket.get("kind") == "revert"
    chained = was_revert or bool((cause.t.last("requested") or {}).get("smoke"))
    if any(f.ticket and f.ticket.get("external_id") == f"github#{number}" and f.state != "dropped" for f in facts.values()):
        return {}, []  # this issue was taken in before: the fix is there, and so is whatever went with it
    rev = next((f for f in facts.values() if f.ticket and (
        f.ticket.get("external_id") == key or (f.ticket.get("kind") == "revert" and f.state != "dropped"
                                                and str(f.ticket.get("reverts")) == cause.id))), None)
    rev_id, rev_open = (rev.id, rev.state not in ("merged", "dropped")) if rev else (None, False)
    paths = revert.files(project, sha)
    if not rev and paths and not was_revert:  # reversing a revert would put the reverted change back
        why = (f"The dev smoke check failed on a deploy of commit {sha[:12]}, which merged ticket {cause.id} ({title}):"
               f" issue #{number}. This ticket takes that change out again, so that dev works while the fix is made.")
        rev_id, _, _ = create_ticket(project, revert.text(cause.id, title, sha, paths, key, why), via="intake",
                                     channel="github", key=key, opened=issue.get("created_at"))
        rev_open = bool(rev_id)
        made += [rev_id] if rev_id else []
    try:
        if rev_open and not any(stop.get("smoke") == number for stop in forge.stops()):
            forge.open_issue(
                f"Rail stopped work on what ticket {cause.id} changed: its deploy to dev failed (#{number})",
                f"The dev smoke check failed on commit {sha[:12]}, which merged ticket {cause.id} ({title}): issue"
                f" #{number}. Ticket {rev_id} reverts that change. Until it merges, no other ticket whose scope overlaps"
                f" these paths is worked on, so that nothing is built on the change that failed. Rail closes this"
                f" issue when the revert has merged or was dropped; closing it yourself lifts the brake at once.\n\n"
                f"paths: {', '.join(cause.ticket.scope or paths)}\n\n{SMOKE_MARK.format(number=number)}\n{ENGINE_MARK}",
                ["rail:stop"])
            forge.forget_stops()
        if chained and not any(CHAIN_MARK in (c.get("body") or "") for c in forge.comments(number)):
            what = (f"ticket {cause.id} is a revert, and reversing it would put back the change it took out" if was_revert
                    else f"ticket {cause.id} was itself the fix after a failed deploy, so the same work failed on dev twice")
            did = f"Ticket {rev_id} reverts the change. " if rev_id else ""
            forge.comment(number, f"{did}Rail files no fix for this one: {what}. A person decides what comes next."
                                  f" Label this issue `rail` again to have an agent try once more.\n\n{CHAIN_MARK}\n"
                                  f"{ENGINE_MARK}")
            forge.add_labels(number, ["rail:needs-you"])
            forge.remove_label(number, "rail")
            return None, made
    except ForgeError:
        return None, made  # GitHub is out of reach for a moment: the next run goes on from here, the fix included
    redo = (f"The dev smoke check failed on a deploy of commit {sha[:12]}, which merged ticket {cause.id} ({title})."
            + (f" Ticket {rev_id} takes that change out first. This ticket does ticket {cause.id}'s work again, so that"
               f" the smoke check passes." if rev_id else ""))
    return dict(opened, after=[rev_id] if rev_open else [], why=redo), made


def close_smoke_stops(project, facts):
    """The brake the engine set after a failed dev deploy lifts when its revert has merged or was dropped."""
    from .forge import ForgeError

    forge = project.forge
    if not (forge and forge.ok):
        return False
    closed = False
    for stop in forge.stops():
        if stop.get("smoke") is None:
            continue
        rev = next((f for f in facts.values() if f.ticket and f.ticket.get("external_id") == f"smoke#{stop['smoke']}"), None)
        if rev and rev.state not in ("merged", "dropped"):
            continue
        try:
            forge.close_issue(stop["number"])
            closed = True
        except ForgeError:
            pass
    if closed:
        forge.forget_stops()
    return closed


def intake_issue(project, facts, issue):
    """Take one issue in. Returns the ids of the tickets it made: the fix after a failed dev deploy comes with the
    revert that goes first."""
    from .forge import TRUSTED

    smoke, made = smoke_first(project, facts, issue)
    if smoke is None:
        return made
    if made:
        _, facts = load(project)
    key = f"github#{issue['number']}"
    if taken_in(facts, key):
        return made
    # Read once, when the issue is taken in, and once more at the ticket's claim, so a link made later still counts.
    links = issue_after(project, facts, issue["number"]) or []
    nn = intake_one(project, facts, issue["title"], issue.get("body") or "", key, "github",
                    trusted=issue.get("author_association") in TRUSTED, filed_by=(issue.get("user") or {}).get("login"),
                    smoke=smoke, after=links)
    return made + ([nn] if nn else [])


def cmd_intake(project, args):
    """`rail intake github` pulls issues labelled rail; `rail intake --external-id KEY --title T --brief FILE` takes
    anything else. Both are idempotent by external_id."""
    project.sync()
    tickets, facts = load(project)
    created, skipped = [], []
    if args.source == "github":
        if not (project.forge and project.forge.ok):
            raise RailError("the forge can't be reached: rail intake github needs a GitHub remote and gh", code="UNAVAILABLE")
        for issue in project.forge.issues("rail"):
            key = f"github#{issue['number']}"
            made = intake_issue(project, facts, issue)
            created += made
            skipped += [] if made else [key]
            tickets, facts = load(project)
    elif args.source:
        raise RailError(f"unknown intake source '{args.source}'; use github, or --external-id with --title and --brief")
    else:
        if not (args.external_id and args.title and args.brief):
            raise RailError("rail intake needs github, or --external-id, --title and --brief")
        with open(args.brief) as f:
            request = f.read()
        nn = intake_one(project, facts, args.title, request, args.external_id, "tracker", trusted=True)
        (created if nn else skipped).append(nn or args.external_id)
    brief = (f"New tickets from intake: {', '.join(created)}. rail next asks for each one's contract."
             if created else "Nothing new to take in.")
    return answer(code="INTAKE", owner="agent" if created else "none",
                  action={"kind": "script" if created else "rest", "brief": brief,
                          **({"command": "rail next"} if created else {})}, created=created, skipped=skipped)


def accepted_event(project, nn, ticket, tier, by, via, note=None, wait=""):
    """An accepted event. It also keeps the scope and the Done Contract's own hash, so amend can say what changed,
    and the kinds the ticket holds (rail docs kinds). `wait` is the code of the wait a person's approval answered."""
    fields = {"by": by, "via": via, "tier": tier, "contract": ticket.contract_hash(), "done": ticket.done_hash(),
              "scope_paths": sorted(ticket.scope), "kinds": ticket_kinds(project, ticket)}
    if wait:
        fields["wait"] = wait
    if note:
        fields["note"] = note
    return event(nn, "accepted", **fields)


def cmd_accept(project, args):
    """A person's one act that continues any wait: approve a contract or an amend, or continue."""
    project.sync()
    tickets, facts = load(project)
    nn = project.find(args.ticket or requested(project, args), tickets).id
    f = facts[nn]
    note = args.note or None
    waited = wait_code(f)  # with a rail:go already on the pull request the table reads that label first: left out here
    if waited == "BUDGET":
        # Going on past the budget approves nothing else: a contract or an amend that waits still waits.
        events = [event(nn, "continued", via="accept", wait=waited, **({"note": note} if note else {}))]
    elif f.state == "new":
        if f.lint_errors:
            raise RailError(f"ticket {nn} fails ticket lint: {'; '.join(f.lint_errors)}", code="TICKET_LINT")
        events = [accepted_event(project, nn, f.ticket, f.tier, "person", "accept", note, wait=waited)]
    elif f.amend_pending:
        events = [accepted_event(project, nn, f.ticket, f.tier, "person", "accept", note, wait=waited)]
    elif waited == "MERGE_BY_PERSON" and project.remote:
        raise RailError(f"ticket {nn} waits for its merge, and a person merges it on GitHub: {f.pr['html_url'] if f.pr else 'its pull request'}",
                        code="MERGE_ON_GITHUB")
    elif f.state in OPEN and waited:
        events = [event(nn, "continued", via="accept", wait=waited, **({"note": note} if note else {}))]
    else:
        raise RailError(f"ticket {nn} is {f.state}, and nothing waits for a person", code="NOTHING_TO_ACCEPT")
    ensure_local(project, f.t)
    project.append_events(f.t, events, "accept")
    if f.pr_open:
        for label in ("rail:go", "rail:needs-you", "rail:hold"):
            if label in f.labels:
                project.forge.remove_label(f.pr["number"], label)
    if f.in_flight and f.claimed_elsewhere:
        # The session that claimed it rested at this wait, and the person answered here: this session goes on.
        claim(project, f.t, takeover=True)
    tickets, facts = load(project)
    return from_facts(facts[nn])


def cmd_answer(project, args):
    """Record how a review finding ended: fixed, declined with a reason, or parked."""
    project.sync()
    tickets, facts = load(project)
    f = facts[project.find(args.ticket, tickets).id]
    fid = args.finding.upper()
    if fid not in f.ledger.findings:
        raise RailError(f"ticket {f.id} has no finding {fid}", code="NO_FINDING")
    if args.outcome == "declined" and not args.reason:
        raise RailError("a decline needs a reason")
    by = "owner" if args.owner else "author"
    if not args.reason.strip() and by == "author":
        # An agent's decision with no reason can't be learned from: the next review run, the sweep and rail stats
        # would see only that something happened. A person's word is its own reason.
        raise RailError({
            "fixed": f"say what you changed: rail answer {f.id} {fid} fixed \"what you changed\". The next review run"
                     " reads it to check the fix.",
            "parked": f"say why this change didn't cause it: rail answer {f.id} {fid} parked \"why\". The sweep makes"
                      " a ticket from a parked finding, and the reason is where that ticket starts.",
        }[args.outcome], code="NO_REASON")
    if args.outcome in ("declined", "parked") and by == "author" and f.ledger.findings[fid].get("severity") == "blocking":
        # The author can't close a blocking finding: declining or parking it disputes it, and a fresh refuter
        # decides whether it holds and whether this change caused it.
        records = [event(f.id, "finding", id=fid, outcome="open", by="author", disputed=True, reason=args.reason or "")]
        if f.ledger.upheld_before(fid):
            # No person settles a second dispute: the refuter's verdict stands. The finding comes back to the author
            # as a failed review, which counts toward the retry cap.
            run = steps.Run(project, f.t)
            run.record("refuter", False, f.patch_id, f"{fid} upheld before: it stands",
                       output=f"refuter: {fid} was upheld before")
            records = run.events + [event(f.id, "finding", id=fid, outcome="open", by="engine", reason=(
                "a refuter upheld it before, and its verdict stands: fix it"))]
    else:
        records = [event(f.id, "finding", id=fid, outcome=args.outcome, by=by, reason=args.reason or "")]
    ensure_local(project, f.t)
    project.append_events(f.t, records, f"answer {fid}")
    tickets, facts = load(project)
    return from_facts(facts[f.id])


def first_ids(project, facts):
    """The ids of the tickets a person marked to go first: a `priority = "first"` line in the ticket, the label
    rail:first on its pull request, or that label on the issue the ticket came from. The issues are read in one
    call, and only when an unfinished ticket came from one."""
    marked = {nn for nn, f in facts.items() if f.first}
    issues = {}
    for nn, f in facts.items():
        external = (f.ticket.get("external_id") or "") if f.ticket else ""
        if nn not in marked and f.state not in ("merged", "dropped") and re.fullmatch(r"github#\d+", external):
            issues[nn] = int(external[len("github#"):])
    if issues and project.forge and project.forge.ok:
        labelled = project.forge.firsts()
        marked |= {nn for nn, number in issues.items() if number in labelled}
    return marked


def cmd_amend(project, args):
    """Change a frozen contract: the Done Contract, the scope or the tier, which only rises. A change to `after` or
    to `priority` goes the same way, and needs no approval."""
    project.sync()
    tickets, facts = load(project)
    f = facts[project.find(args.ticket or requested(project, args), tickets).id]
    t = f.t
    if f.state in ("merged", "dropped"):
        raise RailError(f"ticket {f.id} is {f.state}; follow-up work is a new ticket with caused_by")
    path = os.path.join(t.worktree, ticket_path(t.id)) if t.worktree else None
    if args.file:
        with open(args.file) as fh:
            text = fh.read()
    elif path:
        with open(path) as fh:
            text = fh.read()
    else:
        raise RailError("edit the ticket in its worktree, or pass the new ticket with --file")
    if Ticket(text).id != t.id and not Ticket(text).errors:
        text = with_id(text, t.id)  # the engine owns the id, as at add
    text = with_kinds(project, text)  # a kind's paths the new scope reaches raise the tier, as at add
    new = Ticket(text)
    errors = lint(new, expect_id=t.id) or after_errors(tickets, new.after, nn=t.id,
                                                       external=new.get("external_id") or "")
    if errors:
        return answer(t.id, f.state, "agent", {"kind": "agent_task", "brief": "Fix the ticket, then amend again:\n- "
                                                + "\n- ".join(errors)}, "TICKET_LINT", [
            {"step": "ticket-lint", "status": "ran", "result": "fail", "detail": "; ".join(errors)}], f.cwd)
    events, last = [], f.accepted
    if last:
        if rank(new.tier) < rank(last.get("tier")):
            raise RailError(f"the tier can't go below the accepted {last.get('tier')}")
        changed = [name for name, differs in (
            ("done_contract", new.done_hash() != last.get("done")),
            ("scope", sorted(new.scope) != last.get("scope_paths")),
            ("tier", rank(new.tier) > rank(last.get("tier"))),
            ("after", f.ticket is not None and sorted(new.after) != sorted(f.ticket.after)),
            ("priority", f.ticket is not None and new.get("priority", "") != f.ticket.get("priority", ""))) if differs]
        if not changed:
            raise RailError(f"the contract of ticket {t.id} matches the accepted one; there is nothing to amend",
                            code="NOTHING_TO_AMEND")
        if not (args.reason or "").strip():
            raise RailError(f"say why the contract changes: rail amend {t.id} \"why\". The journal keeps the reason:"
                            " it is how whoever reads this ticket later tells a contract that was wrong from one that"
                            " was weakened to pass.", code="NO_REASON")
        tier = new.tier
        # Where a person approved the old contract, a person approves the new one. Any other amend the engine
        # accepts, and the pull request's "Read these" names it to whoever merges.
        kinds = set(ticket_kinds(project, new)) | set(f.kinds)
        needs = "done_contract" in changed and tier != "AUTO" and bool(kinds & set(project.config["approve_contract"]))
        added_paths = [p for p in new.scope if p not in (last.get("scope_paths") or [])]
        events.append(event(t.id, "amended", contract=new.contract_hash(), changed=changed, added_paths=added_paths,
                            needs_approval=needs, **({"reason": args.reason} if args.reason else {})))
        if not needs:
            events.append(accepted_event(project, t.id, new, tier, "engine", "amend"))
    ensure_local(project, t)
    if path:
        with open(path, "w") as fh:
            fh.write(text)
        if gitx.dirty(t.worktree, exclude=[]) and gitx.git(["status", "--porcelain", "--", ticket_path(t.id)],
                                                         t.worktree).stdout.strip():
            gitx.git(["add", "--", ticket_path(t.id)], t.worktree)
            gitx.git(["commit", "--quiet", "-m", f"{t.id}: amend the contract", "--", ticket_path(t.id)], t.worktree)
    else:
        old = gitx.rev(t.ref, project.root)
        new_commit = gitx.commit_files(project.root, old, {ticket_path(t.id): text}, f"{t.id}: amend the contract")
        gitx.update_ref(project.root, t.ref, new_commit, old)
    if events:
        project.append_events(t, events, "amend")
    elif project.remote:
        project.push_branch(t.branch)
    project.sync()
    tickets, facts = load(project)
    nf, receipts = facts[t.id], []
    if nf.state == "new" and not nf.lint_errors and nf.approve_first:
        # A contract a person has yet to approve: its pull request shows the contract as it now stands. A ticket
        # from intake gets its contract pull request here, once the agent has written the contract.
        from .forge import ForgeError
        if nf.pr_open:
            title, body = contract_pr(nf)
            try:
                project.forge.update_pr(nf.pr["number"], title=title, body=body)
            except ForgeError as e:
                receipts.append({"step": "pr", "status": "unavailable", "detail": str(e)[:200]})
        elif ensure_pr(project, nf, receipts):
            tickets, facts = load(project)
            nf = facts[t.id]
    return from_facts(nf, receipts)


def cmd_sweep(project, args):
    """A sweep ticket over what merged since the last sweep: the free part, the parked findings and proposed checks,
    and one review pass over what merged without a review."""
    from . import sweep

    project.sync()
    tickets, facts = load(project)
    start, commits, merged = sweep.since_last(project)
    key = f"sweep#{start[:12]}"
    existing = next((f for f in facts.values() if f.ticket and f.ticket.get("external_id") == key
                     and f.state not in ("merged", "dropped")), None)
    if not existing:
        if not commits and not merged:
            return answer(code="NO_WORK", action={"kind": "rest", "brief": "Nothing merged since the last sweep."})
        nn, _, _ = create_ticket(project, sweep.ticket_text(start, len(commits), len(merged)), via="sweep",
                                 channel="engine")
    else:
        nn = existing.id
    f, receipts = settle(project, nn, explicit=True)
    if f is None or f.state != "implementing" or not f.worktree:
        return from_facts(f, receipts) if f else answer(nn, code="CLAIMED_ELSEWHERE")
    project.busy(nn, wait=True)
    if not f.sweep_done:
        run = steps.Run(project, f.t)
        sweep.run(project, f, run)
        commit(project, f, run, "sweep")
        receipts += run.steps
    tickets, facts = load(project)
    return from_facts(facts[nn], receipts)


def cmd_source(project, args):
    """`rail source NAME`: run the source's fetch and hand the agent a brief that files tickets from its output.
    With no name, the sources and how many of each one's tickets are open."""
    from . import docs, sources
    from .util import run_shell, tail

    project.sync()
    tickets, facts = load(project)
    if not args.name:
        rows = []
        for name in sources.names(project):
            source = sources.load(project, name)
            open_ = sum(state not in sources.ENDED for _, _, state in sources.tickets_of(facts, name))
            rows.append({"name": name, "open": open_, "max_open": source.max_open})
        text = "\n".join(f"{r['name']}: {r['open']}/{r['max_open']} open" for r in rows) or \
            f"No sources: add one as {sources.DIR}/NAME.md.\n\n" + docs.read_part("sources.md#Sources", docs.DOCS)
        return answer(code="SOURCES", sources=rows, text=text)
    source = sources.load(project, args.name)
    mine = sources.tickets_of(facts, source.name)
    room = source.max_open - sum(state not in sources.ENDED for _, _, state in mine)
    if room <= 0:
        return answer(code="SOURCE_FULL", action={"kind": "rest", "brief": (
            f"Source {source.name} has {source.max_open} open tickets, its max_open: nothing to file until one merges"
            " or is dropped. fetch did not run.")}, source=source.name)
    timeout = project.config["commands"]["timeout_secs"]
    code, output, ms = run_shell(source.fetch, project.root, {"RAIL_BASE": project.base_ref}, timeout)
    if code != 0:
        why = "timeout" if code is None else could_not_run(code) or f"exit {code}"
        step = {"step": "fetch", "status": "could_not_run" if code and could_not_run(code) else "ran",
                "result": "fail", "detail": why}
        return answer(code="SOURCE_FETCH_FAILED", steps_=[step], source=source.name, action={"kind": "rest", "brief": (
            f"The fetch of source {source.name} failed ({why}), so nothing was filed:\n$ {source.fetch}\n"
            + tail(output, 30))})
    if output.strip() in ("", "[]"):  # an empty JSON list is what `gh ... --json` prints for nothing
        # Nothing to read is nothing to file: no model run is started to find work in an empty signal.
        step = {"step": "fetch", "status": "ran", "result": "pass", "detail": "no output"}
        return answer(code="SOURCE_EMPTY", steps_=[step], source=source.name, action={"kind": "rest", "brief": (
            f"The fetch of source {source.name} printed nothing, so there is nothing to file.")})
    step = {"step": "fetch", "status": "ran", "result": "pass", "detail": f"{len(output)} characters"}
    spec = f"{project.base_ref}:.rail/tickets/TEMPLATE.md"
    template = gitx.read_blobs([spec], project.root).get(spec) or ""
    return answer(owner="agent", code="SOURCE", steps_=[step], source=source.name, room=room,
                  action={"kind": "agent_task", "brief": sources.brief(source, output, room, mine, template)})


def cmd_consult(project, args):
    """The consult pack on request: a different model's advice on one question."""
    from . import consult

    if not os.path.exists(consult.pack(project)):
        raise RailError("the consult pack isn't installed (.rail/packs/consult)", code="NO_PACK")
    project.sync()
    tickets, facts = load(project)
    f = facts[project.find(args.ticket, tickets).id]
    if f.consults >= consult.LIMIT:
        raise RailError(f"ticket {f.id} has had its {consult.LIMIT} consults", code="CONSULT_LIMIT")
    run = steps.Run(project, f.t)
    ensure_local(project, f.t)
    advice = consult.ask(project, f, "request", None, args.question, "", run)
    commit(project, f, run, "consult")
    tickets, facts = load(project)
    return from_facts(facts[f.id], run.steps, advice=advice)


def red_base_ticket(project, facts):
    """When verify fails on the base branch, one fix ticket for the base."""
    red = project.cache_read("red-base", "base")
    if not red or red != gitx.rev(project.base_ref, project.root):
        return None
    output = project.cache_read("red-base", "output") or ""
    step = project.cache_read("red-base", "step") or "verify"  # a project's own verify:NAME, or the repository's
    request = f"{step} fails on {project.base} at {red[:12]}:\n\n```\n{output}\n```"
    title = f"Make {step} pass on {project.base} again"
    if step == "product":
        request = (f"The product does not start on {project.base} at {red[:12]} ([product] start and ready in"
                   f" .rail/config.toml):\n\n```\n{output}\n```")
        title = f"Make the product start on {project.base} again"
    return intake_one(project, facts, title, request, f"red-base#{red[:12]}", "engine")


def auto_intake(project, facts):
    """Issues labelled rail come in with every `next` when GitHub can be reached, so labelling an issue is the
    whole act of handing work over. Returns the receipts of the tickets it made."""
    from .forge import ForgeError

    if not (project.forge and project.forge.ok):
        return []
    try:
        issues = project.forge.issues("rail")
    except ForgeError:
        return []
    receipts = []
    for issue in issues:
        key = f"github#{issue['number']}"
        made = intake_issue(project, facts, issue)
        for nn in made:
            receipts.append({"step": "intake", "status": "ran", "result": "pass", "detail": f"ticket {nn} from {key}"})
        if made:
            _, facts = load(project)
    return receipts


def file_reverts(project, facts):
    """The label rail:revert on a merged pull request files a ticket that reverts the ticket it merged, once: the
    label comes off when the pull request has been looked at, whatever came of it. Only someone who may triage the
    repository can set a label, so it is a person's word, and it approves the revert's contract. Returns receipts."""
    from . import revert
    from .forge import ENGINE_MARK, TRUSTED, ForgeError

    forge = project.forge
    if not (forge and forge.ok):
        return []
    receipts = []
    try:
        asked = forge.asked_reverts()
    except ForgeError:
        return []
    for pr in asked:
        number, key = pr["number"], f"revert#{pr['number']}"
        sha = pr.get("merge_commit_sha")
        target = next((f for f in facts.values() if sha and f.t.merged == sha), None) or \
            facts.get(revert.branch_ticket((pr.get("head") or {}).get("ref")))
        paths = revert.files(project, target.t.merged) if target and target.t.merged else []
        filed = next((f.id for f in facts.values()
                      if f.ticket and f.ticket.get("external_id") == key and f.state != "dropped"), None)
        try:
            if filed:
                said = None  # a second label while its revert is open or merged asks for nothing new
            elif not paths:
                said = ("Rail filed no revert: this pull request merged no ticket's change to the project's files"
                        " that the base branch still holds as one commit.")
                receipts.append({"step": "revert", "status": "not_run",
                                 "detail": f"pull request #{number} merged no ticket's change: nothing to reverse"})
            else:
                comments = revert.said_after_merge(forge.comments(number), pr.get("merged_at"), TRUSTED, ENGINE_MARK,
                                                   strip_hidden)
                text = revert.text(target.id, target.ticket.title if target.ticket else target.t.label,
                                   target.t.merged, paths, number, comments)
                nn, _, _ = create_ticket(project, text, via="revert", channel="github", key=key, approved=True)
                if nn:
                    receipts.append({"step": "revert", "status": "ran", "result": "pass",
                                     "detail": f"ticket {nn} reverts ticket {target.id}, from pull request #{number}"})
                    _, facts = load(project)
                said = f"Rail filed ticket {nn}, which reverts this pull request's change." if nn else None
            if said:
                forge.comment(number, f"{said}\n\n{ENGINE_MARK}")
            forge.remove_label(number, revert.LABEL)
        except ForgeError:
            continue  # GitHub is out of reach for a moment: the label stays, and the next run reads it again
    return receipts


def cmd_next(project, args):
    project.sync()
    task = init_task(project)
    if task:
        return task
    task = provision_task(project)
    if task:
        return task
    tickets, facts = load(project)
    took_in = auto_intake(project, facts)
    tools.sync_issues(project, project.tools_missing())
    asked = file_reverts(project, facts)
    took_in += asked
    if took_in:
        tickets, facts = load(project)
    # The engine's own brake lifts once its revert has merged; a ticket it held may go on in this same run.
    if close_smoke_stops(project, facts) or red_base_ticket(project, facts) or ask_coverage(project, facts):
        tickets, facts = load(project)
    leftovers = cleanup(project, tickets, facts)
    explicit = requested(project, args)
    stop = next((s for s in project.forge.stops() if not s["paths"]), None)
    stopped = None
    if stop:
        found = {"stop": stop, "wait": {"kind": WAIT_KINDS["STOPPED"], "issue": stop["url"]}}
        stopped = answer(owner="person", code="STOPPED", steps=took_in, leftovers=leftovers,
                         action={"kind": "person_wait", "brief": render_brief("STOPPED", found), "facts": found})
    # The whole repository is stopped: no ticket is looked at, but a revert, which a brake never stops. With
    # --ticket NN the ticket's own row says so.
    reverting = any(f.revert and f.state not in ("merged", "dropped") for f in facts.values())
    if stopped and not explicit and not reverting:
        return stopped
    rest = day_budget(project, tickets)
    if rest:
        return dict(rest, steps=took_in, leftovers=leftovers)
    if explicit:
        nn = project.find(explicit, tickets).id
        f, receipts = settle(project, nn, explicit=True)
        if f is None:
            return answer(nn, None, "none", {"kind": "rest", "brief": f"Another session claimed ticket {nn} first."},
                          "CLAIMED_ELSEWHERE", receipts)
        if first_match(f)[0] == "TICKET_LINT":
            note_drafting(project, f)  # asked for by number: this session writes the contract now
        return from_facts(f, took_in + receipts, leftovers=leftovers)

    tickets, facts = load(project)
    # A person's rail:go on a contract is read now, whichever ticket this run goes on with: until then the ticket
    # reads as waiting for an approval it already has.
    approved = [f for f in facts.values() if f.state == "new" and first_match(f)[0] == "GO"]
    for f in approved:
        took_in += transition(project, f, "GO")[1].steps
    if approved:
        tickets, facts = load(project)
    # A person's inbox is the label: every wait gets it now, not only when the agent runs dry.
    for f in facts.values():
        label_merges_nothing(project, f, took_in)
        code, owner, _ = first_match(f)
        # A ship whose pull request GitHub didn't let it write (a rate limit, an outage) left the old title and
        # description there, and a person's merge squashes with what the pull request says.
        update_pr(project, f, took_in)
        if code in ("STOPPED", "TOOL_MISSING"):
            continue  # the person set the brake and knows; a missing tool gets one issue of its own, not one a ticket
        if owner == "person" or person_next(f):
            label_wait(project, f, code)
        elif owner == "agent" and f.pr_open and "rail:needs-you" in f.labels:
            # The wait ended without a rail:go (the base moved under a pull request that waited for its merge, say):
            # the inbox search must not keep showing it. Only when the agent is to act: a ticket that rests may be
            # another session's, and this clone's copy of its branch may be old, so it proves nothing here.
            try:
                project.forge.remove_label(f.pr["number"], "rail:needs-you")
            except ForgeError:
                pass

    # Any ticket the agent can act on comes first: this session's own, then tickets no session holds (shipped ones,
    # which the engine moves from anywhere, and work an ended session left), then new work in ID order. Within each
    # of these, a ticket a person marked to go first comes before the others.
    mine = [f for f in facts.values() if f.state in OPEN and not f.claimed_elsewhere]
    free = [f for f in facts.values() if f.state in OPEN and f.claimed_elsewhere and not f.held]
    # Another session's ticket that waited for a person, and has its answer: that session rested at the wait, and
    # the label is removed once read, so the run that reads it goes on.
    answered = [f for f in facts.values() if f.state in OPEN and f.held and answers_wait(f)]
    fresh = [f for f in facts.values() if f.state in ("new", "accepted")]
    first = first_ids(project, facts)
    for candidate in [f for group in (mine, free, answered, fresh) for f in sorted(group, key=lambda f: f.id not in first)]:
        if first_match(candidate)[1] != "agent":
            continue
        f, receipts = settle(project, candidate.id, explicit=False)
        if f is not None and first_match(f)[1] == "agent":
            if first_match(f)[0] == "TICKET_LINT" and not note_drafting(project, f):
                continue  # another session noted it first: it writes this contract
            return from_facts(f, took_in + receipts, leftovers=leftovers)

    if stopped:
        return stopped  # the reverts that went on have nothing for an agent now
    tickets, facts = load(project)
    waits, held, ci, resting = [], [], [], []
    for f in facts.values():
        code, owner, action = first_match(f)
        if owner == "none" and f.state in ("new", "accepted") + OPEN and code != "CLAIMED_ELSEWHERE":
            resting.append(f"- {f.id}: {action['brief']}")  # so a runner offered none of them knows why
        if owner == "person":
            waits.append({"ticket": f.id, "needs": code, "kind": WAIT_KINDS[code], "brief": action["brief"],
                          **({"pr": f.pr["html_url"]} if f.pr else {}), "wait": action["facts"]["wait"]})
        elif f.held:  # also with a rail:go on it that answers no wait: the session at work reads it
            held.append({"ticket": f.id, "quiet_minutes": f.quiet_minutes,
                         **({"session": f.claimed["session_url"]} if f.claimed.get("session_url") else {})})
        elif code == "CI_WAIT" and f.pushed:
            ci.append(f)
    extra = {"waits": waits, "held": held, "leftovers": leftovers}
    if ci:
        run_id = ci_run(project, ci[0])
        if run_id:
            command = f"gh run watch {run_id} --interval 30 --exit-status; rail next"
            return answer(ci[0].id, ci[0].state, "agent", {"kind": "script", "brief": command, "command": command},
                          "CI_WAIT", took_in, **extra)
    # A push GitHub does not show on the pull request yet is looked at again in a moment, like a run not yet started.
    unseen = [f for f in facts.values() if f.push_unseen and not f.held and first_match(f)[0] == "CI_WAIT"]
    if ci or unseen:
        fresh_push = [f for f in ci + unseen if f.forge and f.quiet_minutes < CI_START_MINUTES]
        if fresh_push:
            # Pushed a moment ago and GitHub shows no run yet. Answering "only a person can act" here ends the runner
            # with its own ticket about to go green and nobody left to merge or label it.
            command = "sleep 20; rail next"
            return answer(fresh_push[0].id, fresh_push[0].state, "agent",
                          {"kind": "script", "brief": command, "command": command}, "CI_WAIT", took_in, **extra)
    others = ("\nNothing for an agent on these now:\n" + "\n".join(resting)) if resting else ""
    if waits and all(w["needs"] == "TOOL_MISSING" for w in waits):
        # One thing is missing, however many tickets wait for it: say it once.
        gone = project.tools_missing()
        found = {"tickets": [w["ticket"] for w in waits], "tools_missing": gone, "machine": tools.machine(),
                 "resting": resting, "wait": {"kind": WAIT_KINDS["TOOL_MISSING"],
                                              "set": sorted({name for names in gone.values() for name in names})}}
        return answer(owner="person", code="TOOL_MISSING", steps_=took_in, **extra,
                      action={"kind": "person_wait", "brief": render_brief("TOOL_MISSING", found), "facts": found})
    if waits:
        found = {"waits": waits, "resting": resting}
        return answer(owner="person", code="WAITING_PERSON", steps_=took_in, **extra,
                      action={"kind": "person_wait", "brief": render_brief("WAITING_PERSON", found), "facts": found})
    from . import sweep
    is_due, _, commits, merged = sweep.due(project)
    if is_due and not held:
        return answer(owner="agent", code="SWEEP", action={"kind": "script", "brief": "rail sweep", "command": "rail sweep"},
                      steps_=took_in, **extra, unreviewed=len(commits), merged=len(merged))
    if ci:
        # CI is running and there is no run to watch (another CI system, or the run hasn't started yet).
        return answer(ci[0].id, ci[0].state, "none", first_match(ci[0])[2], "CI_WAIT", took_in, **extra)
    brief = "No ticket to work on. New work starts with: rail add <ticket file>" + others
    if held:
        limit = project.config["claim"]["stale_minutes"]
        brief += ("\nOther sessions are at work on: " + ", ".join(
            f"{h['ticket']} (quiet {h['quiet_minutes']} min)" for h in held)
            + f". A ticket quiet for {limit} min is resumed by the next rail next; rail next --ticket NN takes one now.")
    return answer(code="NO_WORK", action={"kind": "rest", "brief": brief}, steps_=took_in, **extra)


CI_START_MINUTES = 3  # how long after a push GitHub may take to show its run


def note_drafting(project, f):
    """Note on the ticket's branch that this session writes its contract. The push decides between two sessions
    that look at once: False when another session's note got there first."""
    if not project.remote or any(e.get("event") == "drafting" and e.get("session") == project.session for e in f.t.events):
        return True
    ensure_local(project, f.t)
    if project.append_events(f.t, [event(f.id, "drafting", session=project.session)], "write the contract") != "rejected":
        return True
    project.sync()
    remote_tip = gitx.rev(f"refs/remotes/{project.remote}/{f.t.remote_branch or f.t.branch}", project.root)
    gitx.update_ref(project.root, f.t.ref, remote_tip, gitx.rev(f.t.ref, project.root))
    return False


def person_next(f):
    """A PERSON ticket that shipped and only waits for CI: the person's merge is all that is left. It is labelled
    now, because the session that shipped it may be gone when CI ends and nothing starts a run then."""
    return f.state == "in-ci" and not f.auto and f.pr_open and f.pushed and not f.behind


def show_read_these(project, f):
    """Put each "Read these" item on its line of the pull request, as a review comment, once per patch. Nothing
    marks an AUTO ticket for a person to read afterwards: the list stays in its description and squash message, for
    whoever chooses to look."""
    from . import readthese
    from .forge import ForgeError

    if not f.pr_open or project.cache_read("read-these", f.id) == f.patch_id:
        return
    found = readthese.items(project, f.t, f.ticket, f.tier, f.ledger, project.changed_files(f.t.ref))
    try:
        readthese.post(project, f.t, f.pr, found)
        project.cache_write("read-these", f.id, f.patch_id)
    except ForgeError:
        pass  # the list is in the description either way


def label_wait(project, f, code):
    """The inbox is one saved search, is:open label:rail:needs-you: label each wait's PR. The engine only ever sets
    and removes this label. It never reads it as a person's word: that is rail:hold."""
    from .forge import ForgeError

    if code == "MERGE_BY_PERSON" or person_next(f):
        show_read_these(project, f)  # the person is about to read the change
    if f.pr_open and "rail:needs-you" not in f.labels:
        try:
            project.forge.add_labels(f.pr["number"], ["rail:needs-you"])
        except ForgeError:
            pass


def ci_run(project, f):
    """The Actions run on the ticket's PR head, for `gh run watch`."""
    from .forge import ForgeError

    try:
        runs = project.forge.call("GET", f"actions/runs?head_sha={f.pr['head']['sha']}&per_page=5") or {}
    except ForgeError:
        return None
    found = runs.get("workflow_runs") or []
    return found[0]["id"] if found else None


def commit_work(project, f, run, message=None):
    """`advance` commits the agent's in-scope changes with the NN: prefix. Changes outside scope fail."""
    t = f.t
    changes = gitx.dirty(t.worktree, exclude=[".rail/journal"])
    if not changes:
        return True
    product = [c for c in changes if c != ticket_path(t.id)]  # another ticket's file is not this ticket's to change
    from .triage import IGNORED  # in every ticket's scope: its lines raise a question of their own
    outside = [c for c in product if not match_any(f.ticket.scope, c) and c != IGNORED]
    if outside:
        run.record("scope", False, f.patch_id, f"outside scope: {', '.join(outside)}",
                   output=f"These changes are outside scope_paths ({', '.join(f.ticket.scope)}):\n" + "\n".join(outside)
                          + "\nUndo them, or move them to another ticket. Nothing was committed.")
        return False
    gitx.git(["add", "-A", "--", ".", ":(exclude).rail/journal"], t.worktree)
    gitx.git(["commit", "--quiet", "-m", message or f"{t.id}: {f.ticket.title}"], t.worktree)
    return True


def rows_just_verified(project, f):
    """How many ASSUMED rows the ticket's branch closed, when that is all it has done so far: the rows were open on
    the branch and none is now, the branch changes no file of the product, the next answer is the build brief, and
    `advance` has not answered it in a ship's place before (a `verified` event). 0 otherwise."""
    if f.open_assumptions or first_match(f)[0] != "IMPLEMENT" or project.changed_files(f.t.ref) \
            or any(e.get("event") == "verified" for e in f.t.events):
        return 0
    path = ticket_path(f.id)
    commits = gitx.out(["log", "--format=%H", f.t.ref, "--", path], project.root).split()
    texts = gitx.read_blobs([f"{sha}:{path}" for sha in commits], project.root)
    return max((len(Ticket(text).open_assumptions()) for text in texts.values() if text), default=0)


def commit(project, f, run, message):
    """Commit a run's events and journal files to the ticket branch, and push."""
    t = f.t
    pushed = None
    if run.events or run.files:
        pushed = project.append_events(t, run.events, message, files=run.files)
        run.events, run.files, run.rebased = [], {}, False
    elif project.remote:
        pushed = project.push_branch(t.branch)
    if pushed == "rejected":
        # Say it: a push the remote refuses leaves the pull request on its old commit, and the next answer would
        # otherwise read as if this command had done nothing.
        run.steps.append({"step": "push", "status": "ran", "result": "fail",
                          "detail": f"{project.remote} refused the push of {t.branch}: its copy has commits this one"
                                    f" lacks, so the pull request still shows the old commit. Compare the two (git log"
                                    f" {t.branch}...{project.remote}/{t.branch}); if you can't bring them together,"
                                    " this is for a person"})
    return pushed


def after_failure(project, nn, run):
    """At the retry budget, consult advises once before the agent's last attempt."""
    from . import consult

    tickets, facts = load(project)
    f = facts[nn]
    if not f.consult_due:
        return None
    step, output = run.failure if run.failure else (f.consult_due, "")
    question = (f"The step '{f.consult_due}' failed {f.attempts.get(f.consult_due)} times. What is wrong, and should the"
                " agent proceed, change its approach, or stop and ask a person?")
    advice = consult.ask(project, f, "retry_cap", f.consult_due, question, output, run)
    commit(project, f, run, "consult")
    return advice


def review_stage(project, f, run):
    """One review action: the refuter for a disputed finding, or the run of the role the patch still needs."""
    from . import review

    disputed = f.ledger.disputed()
    if disputed:
        return review.run(project, f, "refuter", run, disputed=disputed[0])
    role = f.ledger.needed_run(f.patch_id)
    return review.run(project, f, role, run) if role else None


def merge_stage(project, f, run):
    """Squash-merge with no remote. When the base moved since ship, rebase and ship again first."""
    base_tip = gitx.rev(project.base_ref, project.root)
    if not gitx.ok(["merge-base", "--is-ancestor", base_tip, f.t.ref], project.root):
        steps.ship(project, f, run)
        commit(project, f, run, "ship" if run.ok else "ship failed")
        if not run.ok:
            return None
        tickets, facts = load(project)
        f = facts[f.id]
        if first_match(f)[0] != "MERGE":
            return None
    return steps.merge_local(project, f, run)


def forge_merge(project, f, receipts):
    """An AUTO ticket, once CI is green: the async merge endpoint, the head pinned with sha. The request
    is noted in the local cache, not the journal, because a journal commit would move the head CI just passed."""
    import time

    pr = f.pr
    ticket = Ticket(gitx.read_blobs([f"{f.t.ref}:{ticket_path(f.id)}"], project.root)[f"{f.t.ref}:{ticket_path(f.id)}"])
    subject, body = steps.describe(project, f.t, ticket, f.tier, evidence=evidence_link(project, f))
    show_read_these(project, f)
    requested, why = project.forge.merge(pr["number"], pr["head"]["sha"], f"{subject} (#{pr['number']})", body)
    if requested:
        project.cache_write("merge", f.id, f"{pr['head']['sha']} {int(time.time())}")
        receipts.append({"step": "merge", "status": "ran", "result": "pass", "detail": f"requested for #{pr['number']}"})
        project.sync()
        tickets, facts = load(project)
        nf = facts[f.id]
        leftovers = steps.remove_ticket(project, nf.t) if nf.state == "merged" else []
        tickets, facts = load(project)
        return from_facts(facts[f.id], receipts, leftovers=leftovers)
    receipts.append({"step": "merge", "status": "ran", "result": "fail", "detail": why[:300]})
    tickets, facts = load(project)
    nf = facts[f.id]
    if nf.state != "merge-ready":
        return from_facts(nf, receipts)  # a conflict or a red check: back to implementing
    return answer(f.id, nf.state, "person", {"kind": "person_wait", "brief": f"GitHub refused the merge of PR #{pr['number']}:"
                  f" {why}. A person looks, then continues: rail accept {f.id}"}, "MERGE_FAILED", receipts, nf.cwd,
                  tier=nf.tier)


def cmd_advance(project, args):
    """Run the step the ticket's state calls for: ship, then the review runs it needs, or the merge."""
    project.sync()
    tickets, facts = load(project)
    key = requested(project, args)
    if not key:
        mine = [f for f in facts.values() if f.state in OPEN and f.claimed and not f.claimed_elsewhere]
        if len(mine) != 1:
            raise RailError("which ticket? Run it in the ticket's worktree, or pass --ticket NN")
        key = mine[0].id
    nn = project.find(key, tickets).id
    project.busy(nn, wait=True)  # held to the end of the command: no save while it ships and reviews
    from . import work
    work.flush(project, nn)  # a worker run's event that a rebase held back
    receipts, first = [], True
    for _ in range(12):
        tickets, facts = load(project)
        f = facts[nn]
        f.explicit = True
        code, owner, _ = first_match(f)
        if code in ("REBASING", "STOPPED", "DIAGNOSE", "STUCK_CONTRACT", "STUCK_SPLIT"):
            # Nothing to ship while the rebase is open (the brief says how to end it), while a person's brake is on, or
            # while a ticket at its retry cap waits for its diagnosis or for what the diagnosis asks of the contract.
            return from_facts(f, receipts)
        mine = bool(f.worktree) and not f.claimed_elsewhere
        run = steps.Run(project, f.t)
        if f.state == "implementing" and mine and owner == "agent":
            stage = "ship"
            if commit_work(project, f, run):
                tickets, facts = load(project)
                f = facts[nn]
                rows = rows_just_verified(project, f)
                if rows:
                    # The work before the build is done and the build has not begun: a ship now would run the
                    # ticket's `Check:` lines on no change, fail them and count an attempt that nobody made. The
                    # answer is the build brief. The event makes it once per ticket: a run that gets the build
                    # brief and builds nothing is an attempt, as on any ticket.
                    # Not tested with a model run: the step's detail, and that a runner goes on from this answer.
                    run.events.append(event(nn, "verified", rows=rows))
                    commit(project, f, run, "assumptions verified")
                    receipts.append({"step": "assumptions", "status": "ran", "result": "pass",
                                     "detail": f"{rows} verified; nothing is built yet, so no ship ran"})
                    break
                steps.ship(project, f, run)
            steps.stamp(run)  # a change outside scope fails this ship before its checks run
        elif code == "TRIAGE" and mine:
            stage = "triage"
            from . import triage
            triage.run(project, f, run)
        elif code == "REVIEW" and mine:
            stage = "review"
            review_stage(project, f, run)
        elif code == "MERGE" and first and project.remote and f.pr_open:
            return forge_merge(project, f, receipts)
        elif code == "MERGE" and first and f.worktree and not project.remote:
            # A shipped ticket is anyone's to merge: with no remote, every session shares this clone and its worktrees.
            merged = merge_stage(project, f, run)
            receipts += run.steps
            if not merged:
                if run.failure and run.failure[0] == "merge":
                    return answer(nn, f.state, "person", {"kind": "person_wait", "brief": run.failure[1]}, "MERGE_FAILED",
                                  receipts, f.cwd, tier=f.tier)
                break
            tickets, facts = load(project)
            leftovers = steps.remove_ticket(project, facts[nn].t)
            tickets, facts = load(project)
            return from_facts(facts[nn], receipts, leftovers=leftovers, merge_commit=merged)
        else:
            if first and f.state == "in-ci" and not f.forge:
                receipts.append({"step": "ci", "status": "unavailable", "detail": "GitHub can't be reached, so CI and"
                                                                                  " the merge wait"})
            break
        first = False
        # A review run that timed out or gave invalid output: the reviewer's fault, so not counted.
        no_verdict = bool(run.failure) and run.failure[0] in (*steps.REVIEW_STEPS, "triage") and any(
            e.get("event") == "step" and e.get("counted") is False for e in run.events)
        if stage == "ship" and run.failure:
            # The answer below shows the failure's output, and the journal keeps only its detail: the next brief for
            # the same failure (rail next, rail work) reads the output here.
            failed = [x for x in run.failures if x.get("event")]
            project.cache_write("failure", nn, json.dumps({
                "patch_id": failed[-1]["event"].get("patch_id") if failed else None,
                "outputs": {x["event"].get("signature") or "": x["output"] for x in failed},
                "output": run.failure[1] if len(run.failures) == 1 else failures_said(run.failures)}))
        commit(project, f, run, stage if run.ok else f"{stage} failed")
        receipts += run.steps
        if no_verdict:
            continue  # a review run that timed out or gave invalid output is started once more; two in a row wait for a person
        if run.failure:
            if stage == "triage" and run.failures[-1]["status"] == "ran":
                tickets, facts = load(project)
                if first_match(facts[nn])[0] == "TRIAGE":
                    continue  # every open question about the patch is answered before the change goes back
            advice = after_failure(project, nn, run)
            receipts += [s for s in run.steps if s["step"] == "consult"]
            tickets, facts = load(project)
            nf = facts[nn]
            if stage == "ship":
                brief = steps.ship_failed_brief(nf.t, run)
                if advice:
                    brief += f"\n\n{advice}"
                code_, owner_, action_ = first_match(nf)
                if owner_ == "person" or code_ in ("STUCK", "DIAGNOSE"):  # a person's wait, or the cap: rail next
                    return from_facts(nf, receipts)
                action = worker(nf, {"kind": "agent_task", "brief": brief})
                # A rebase that stopped on a conflict has its own page; any other failure gets one once it repeats.
                named = guide(project, "REBASING" if run.failure and run.failure[0] == "rebase" else "STEP_FAILED",
                              action, nf)
                return answer(nn, nf.state, "agent", action, "STEP_FAILED", receipts, nf.cwd, tier=nf.tier,
                              **({"guide": named} if named else {}))
            update_pr(project, nf, receipts)
            result = from_facts(nf, receipts)
            if advice:
                end_with(result["reason"]["code"], result["action"], "consult", advice)
            return result
        tickets, facts = load(project)
        if first_match(facts[nn])[0] not in ("TRIAGE", "REVIEW"):
            break
    tickets, facts = load(project)
    update_pr(project, facts[nn], receipts)
    return from_facts(facts[nn], receipts)


def cmd_status(project, args):
    project.sync()
    tickets, facts = load(project)
    rows, leftovers = [], []
    first = first_ids(project, facts)
    for nn, f in facts.items():
        t = f.t
        code, owner, action = first_match(f)
        last = t.events[-1]["at"] if t.events else ""
        note = ""
        if owner == "person":
            note = f"waiting: {code.lower().replace('_', ' ')}"
        elif f.held:
            note = f"another session's work, quiet {f.quiet_minutes} min"
        elif f.in_flight and f.claimed_elsewhere:
            note = "left by an ended session: rail next resumes it"
        elif f.in_flight and f.claimed and not t.worktree:
            note = f"no worktree here: rail next --ticket {nn} makes one"
        elif f.state in OPEN and last and age(last).endswith("d") and int(age(last)[:-1]) >= STALE_DAYS:
            note = f"STALE: no event for {age(last)[:-1]} days"
        elif f.state in ("new", "accepted") and code in ("WAITING_AFTER", "SCOPE_OVERLAP"):
            note = action["brief"]
        if f.pr and not note:
            note = f"PR #{f.pr['number']}"
        marked = nn in first and f.state not in ("merged", "dropped")
        if marked:
            note = "; ".join(part for part in ("goes first", note) if part)
        rows.append({"ticket": nn, "title": t.ticket.title if t.ticket else t.label, "state": f.state, "owner": owner,
                     "tier": f.tier, "last_event": age(last), "branch": t.name, "note": note,
                     **({"first": True} if marked else {}),
                     **({"pr": f.pr["html_url"]} if f.pr else {})})
        if f.state in ("merged", "dropped"):
            if t.worktree:
                leftovers.append({"kind": "worktree", "ref": project.rel(t.worktree), "reason": f"ticket {nn} {f.state}"})
            if t.branch:
                leftovers.append({"kind": "branch", "ref": t.branch, "reason": f"ticket {nn} {f.state}"})
            if t.remote_branch:
                leftovers.append({"kind": "remote branch", "ref": t.remote_branch, "reason": f"ticket {nn} {f.state}"})
    for branch in project.orphans:
        leftovers.append({"kind": "branch", "ref": branch, "reason": "no ticket; left for you"})
    return answer(code="STATUS", tickets=rows, leftovers=leftovers,
                  **({"stops": project.forge.stops()} if project.forge.stops() else {}))


def cmd_stats(project, args):
    """What the journals of merged tickets say: tickets by tier, failed steps, and the reviewer's cost and hit rate."""
    from . import stats

    project.sync()
    tickets, facts = load(project)
    found = stats.collect(project, tickets, args.since, states={nn: f.state for nn, f in facts.items()})
    return answer(code="STATS", stats=found, text=stats.render(found))


def cmd_context(project, args):
    key = args.ticket or requested(project, args)
    if key:
        tickets = project.tickets()
        t = project.find(key, tickets)
        scope = t.ticket.scope if t.ticket else []
        found = areas.context(project, t.ref or project.base_ref, scope)
        # The projects the ticket's scope reaches, each with the commands its ship runs (rail docs languages).
        mine = [{"name": p["name"], "paths": p["paths"], "uses": p["uses"], "setup": p["setup"], "verify": p["verify"]}
                for p in steps.in_scope(project, t.ref or project.base_ref, scope)] if scope else []
        return answer(t.id, code="CONTEXT", history=history.of(project, scope, skip=t.id), projects=mine, **found)
    return answer(code="CONTEXT", **areas.context(project, project.base_ref))


def cmd_sensors(project, args):
    """The sensors on the change as the ticket's worktree has it now, files git does not track yet included: what
    the `sensors` step of the next ship would find. It records nothing, so it is no attempt: the ship's own run is
    the one that counts."""
    from . import sensors
    t = project.find(args.ticket or requested(project, args), project.tickets())
    if not t.worktree:
        raise RailError(f"ticket {t.id} has no worktree on this machine: rail next --ticket {t.id} makes one",
                        code="NO_WORKTREE")
    base = gitx.out(["merge-base", project.base_ref, "HEAD"], t.worktree)
    changed = sorted(set(gitx.out(["diff", "--name-only", base, *PRODUCT_SPEC], t.worktree).splitlines())
                     | set(sensors.untracked(project, t.worktree)))
    project.use_trees(t.ref)  # a project the change adds has its profile's sensor, as in its ship
    steps.install_tools(project, t.ref, steps.Run(project, t))
    # A sensor is to change nothing in the worktree: a tracked file one rewrites is put back. A file one leaves
    # behind stays here, where the worktree holds work that is not committed yet; the ship removes it.
    watch = steps.Watch(t.worktree, remove=False)
    try:
        found = sensors.check(project, t.id, None, t.worktree, changed, loose=True, watch=watch)
    finally:
        watch.put_back()
    if found is None:
        return answer(t.id, owner="agent", code="SENSORS", cwd=t.worktree, steps_=[{"step": "sensors", "status": "not_run"}],
                      action={"kind": "rest", "brief": "No sensor runs on the files this change touches so far."})
    detail = "; ".join(filter(None, [found.get("detail"), found.get("changed_said")]))
    receipt = {"step": "sensors", "status": found.get("status") or "ran", "result": "pass" if found["passed"] else "fail",
               **({"detail": detail} if detail else {})}
    # Not tested with a model run: the briefs of this command. No worker in a model run has run it.
    if found["passed"]:
        brief = "The sensors find nothing on the lines this change adds so far. The ship runs them again."
        return answer(t.id, owner="agent", code="SENSORS", cwd=t.worktree, steps_=[receipt],
                      action={"kind": "rest", "brief": brief})
    brief = (f"{found['output']}\n\nThis run recorded nothing and is no attempt. Mend each line, run rail sensors"
             f" {t.id} again, and ship when it finds nothing.")
    return answer(t.id, owner="agent", code="SENSORS", cwd=t.worktree, steps_=[receipt],
                  action={"kind": "agent_task", "brief": brief})


def cmd_drop(project, args):
    project.sync()
    tickets, facts = load(project)
    f = facts[project.find(args.ticket or requested(project, args), tickets).id]
    if f.state == "merged":
        raise RailError(f"ticket {f.id} is merged; follow-up work is a new ticket with caused_by", code="MERGED")
    if args.by == "agent" and f.state != "dropped" and not (args.reason or "").strip():
        raise RailError(f"say why the ticket ends: rail drop {f.id} --reason \"why\". The reason is kept in the drop's"
                        " mark, which is all that is left of a dropped ticket once its branch is gone. A person who"
                        f" drops it needs none: rail drop {f.id} --by person", code="NO_REASON")
    # The tickets that replace one that was split. Where the split ticket came from an issue, each of them names
    # that issue from here on, so the issue stays open until the last of them merges (its pull request closes it).
    external = (f.ticket.get("external_id") or "") if f.ticket else ""
    external = external if external.startswith("github#") else ""
    parts = [facts[project.find(key, tickets).id] for key in (args.replaced_by or "").split(",") if key.strip()]
    for other in parts:
        if other.id == f.id or other.state == "dropped" or not other.ticket:
            raise RailError(f"ticket {other.id} can't replace ticket {f.id}: name tickets that are filed and not dropped",
                            code="BAD_REPLACEMENT")
        if external and other.ticket.get("external_id") not in ("", None, external):
            raise RailError(f"ticket {other.id} can't replace ticket {f.id}, which came from issue"
                            f" #{external.split('#', 1)[1]}: it names {other.ticket.get('external_id')} already",
                            code="BAD_REPLACEMENT")
    for other in parts:
        if external and not other.ticket.get("external_id") and other.t.name and other.state != "merged":
            ensure_local(project, other.t)
            ref = f"{other.t.ref}:{ticket_path(other.id)}"
            text = gitx.read_blobs([ref], project.root)[ref]
            project.append_events(other.t, [], f"part of the issue of ticket {f.id}",
                                  files={ticket_path(other.id): with_field(text, "external_id", external)})
    replaced = [other.id for other in parts]
    receipts, leftovers = [], []
    if drop(project, f, args.by, args.reason or "", receipts, replaced_by=replaced):
        tickets, facts = load(project)
        leftovers = steps.remove_ticket(project, facts[f.id].t)
    tickets, facts = load(project)
    return from_facts(facts[f.id], receipts, leftovers=leftovers)


def drop(project, f, by, reason, receipts, **record):
    """End a ticket without merging it: a `dropped` event in its journal, then the mark on the counter branch, then
    the pull request closed and the issue released. Removing the worktree and branches is the caller's, and only
    once this returns True: the mark is the record that outlives the branch, so nothing goes before it is written.
    `record` (the step and signature the engine stopped at, the tickets that replace a split one) goes into the event
    and the mark, and so does the answer of the diagnosis the ticket got at its retry cap, when it got one."""
    from . import triage
    found = triage.diagnosed(f.diagnosis)
    if found:
        record.setdefault("diagnosis", found["answer"])
    if f.state != "dropped" and f.t.name:
        ensure_local(project, f.t)
        project.append_events(f.t, [event(f.id, "dropped", by=by, reason=reason,
                                          **{k: v for k, v in record.items() if v})], "drop")
    if f.state != "dropped" or f.drop_pending:
        return finish_drop(project, f, receipts)
    close_and_release(project, f, reason, receipts)  # dropped already, such as a pull request closed by hand
    return True


def finish_drop(project, f, receipts, closed=None):
    """Write the drop's mark; when it is written, close the pull request and release the issue. The mark keeps the
    ticket's `requested` event, as rail stats reads it, with `dropped`: who dropped it, why, for the engine's drop
    at the retry cap the step and the failure's signature, and for a PERSON ticket its tier and kinds. `closed`
    stands for the `dropped` event of a ticket whose pull request a person closed by hand. False when the mark can't
    be written (offline, or a push refused other than by a race): the ticket then keeps everything and rests as
    DROP_PENDING."""
    kept = next((e for e in f.t.events if e.get("event") == "requested"), None)
    last = f.t.last("dropped") or closed or {}
    dropped = {k: last[k] for k in ("by", "reason", "step", "signature", "diagnosis", "replaced_by", "at") if last.get(k)}
    if closed and not dropped.get("at"):
        dropped["at"] = event(f.id, "dropped")["at"]
    if not f.auto:
        dropped.update(tier=f.tier, kinds=f.kinds)
    cost = round(sum(e.get("cost_usd") or 0 for e in f.t.events if e.get("event") in ("worked", "step", "consulted")), 4)
    if cost:
        dropped["cost_usd"] = cost  # the journal goes with the branch: this is all that is left of what it cost
    note = dict(kept or {}, dropped=dropped) if kept or dropped else None
    if not project.mark_dropped(f.id, json.dumps(note, separators=(",", ":")) if note else ""):
        receipts.append({"step": "drop-mark", "status": "unavailable",
                         "detail": "the counter branch can't be pushed: the ticket keeps its worktree, branches and"
                                   " pull request until a later rail next writes the mark"})
        return False
    close_and_release(project, f, last.get("reason", ""), receipts, last.get("replaced_by") or ())
    return True


def close_and_release(project, f, reason, receipts, replaced_by=()):
    if f.pr_open:
        project.forge.update_pr(f.pr["number"], state="closed")
        receipts.append({"step": "close-pr", "status": "ran", "result": "pass", "detail": f"closed #{f.pr['number']}"})
    elif project.remote and not (project.forge and project.forge.ok):
        receipts.append({"step": "close-pr", "status": "unavailable", "detail": "the forge can't be reached"})
    release_issue(project, f, reason, replaced_by)


def release_issue(project, f, reason="", replaced_by=()):
    """A dropped ticket from an issue: take the rail label off the issue and say so, so intake doesn't make the
    ticket again. Labelling the issue again is how to retry. A ticket that was split keeps its issue as it is: the
    tickets that replace it name the issue, and the last of them to merge closes it."""
    from .forge import ForgeError

    external = (f.ticket.get("external_id", "") if f.ticket else "") or ""
    if not external.startswith("github#") or not (project.forge and project.forge.ok):
        return
    number = external.split("#", 1)[1]
    try:
        if replaced_by:
            why = f" Reason: {reason}." if reason else ""
            project.forge.comment(number, f"Ticket {f.id} was split into ticket {', '.join(replaced_by)}.{why} This issue"
                                          f" stays open until the last of them merges.\n{ENGINE_MARK}")
            return
        issue = project.forge.call("GET", f"issues/{number}")
        if "rail" in {l["name"] for l in issue.get("labels", [])}:
            project.forge.remove_label(number, "rail")
            link = f.pr["html_url"] if f.pr else f"branch {f.t.name}"
            why = f" Reason: {reason}." if reason else ""
            project.forge.comment(number, f"Ticket {f.id} was dropped ({link}).{why} Label this issue `rail` again to"
                                          f" retry.\n{ENGINE_MARK}")
    except ForgeError:
        pass


def cmd_init(args):
    from . import init

    root, receipts = init.init(os.getcwd(), args.skills)
    project = Project(root)
    repo = None
    if project.remote:
        from . import forge
        repo = forge.github_repo(project)
        if repo:
            try:
                created = forge.create_labels(repo)
                receipts.append({"step": "labels", "status": "ran", "result": "pass",
                                 "detail": f"created {', '.join(created)}" if created else f"all {len(forge.LABELS)} exist"})
            except forge.ForgeError as e:
                receipts.append({"step": "labels", "status": "unavailable", "detail": str(e)})
    brief = ("Rail is installed. Next: rail next, which returns the init task: the project's commands, ## Areas,"
             " [kinds] and rules. You set them up and the person confirms by merging one pull request.")
    return answer(code="INITIALISED", owner="agent", action={"kind": "script", "brief": brief, "command": "rail next"},
                  steps_=receipts, root=root)


def init_task(project):
    """The first `rail next` returns the init task until the project's config is on the base branch."""
    if gitx.read_blobs([f"{project.base_ref}:.rail/config.toml"], project.root).get(f"{project.base_ref}:.rail/config.toml"):
        return None
    from .init import found_line
    found = {"base": project.base, "depth": project.config["map"]["depth"],
             "tools": tools.found_line(project.root), "projects": found_line(project.layout().projects)}
    action = {"kind": "agent_task", "brief": render_brief("INIT_TASK", found), "facts": found}
    named = guide(project, "INIT_TASK", action)  # no ticket, so no event
    return answer(owner="agent", code="INIT_TASK", action=action, cwd=".", **({"guide": named} if named else {}))


# --- the worker ------------------------------------------------------------------------------


def cmd_work(project, args):
    """One attempt at a ticket's agent work: [worker] command runs the brief `next` gives for the ticket, and a
    `worked` event records the run. For any answer that isn't a ticket's agent work it runs nothing and returns the
    answer. It ships nothing: the runner runs rail advance NN after it."""
    from . import work

    project.sync()
    key = requested(project, args)
    if not key:
        raise RailError("which ticket? Run rail work NN")
    nn = project.find(key, project.tickets()).id
    work.flush(project, nn)
    rest = day_budget(project, project.tickets())
    if rest:
        return rest  # no worker starts while the day's spend is over its cap
    f, receipts = settle(project, nn, explicit=False)
    if f is None:
        return answer(nn, None, "none", {"kind": "rest", "brief": f"Another session claimed ticket {nn} first."},
                      "CLAIMED_ELSEWHERE", receipts)
    result = from_facts(f, receipts)
    code = result["reason"]["code"]
    if code not in work.CODES or result["owner"] != "agent" or not project.config["worker"]["command"]:
        return result
    if code == "TICKET_LINT" and not note_drafting(project, f):
        tickets, facts = load(project)  # another session noted it first: it writes this contract
        return from_facts(facts[nn], receipts)

    def save():
        # The worker runs git in the same worktree at the same time, and a save holds the worktree's index.lock for
        # its add and commit: a git command of the worker's that started then would fail. So a save waits while the
        # worker holds the lock, and reads with GIT_OPTIONAL_LOCKS=0, as git status otherwise takes it to refresh.
        tree = f.t.worktree if f.t.worktree and os.path.isdir(f.t.worktree) else None
        lock = tree and gitx.git(["rev-parse", "--path-format=absolute", "--git-path", "index.lock"], tree,
                                 check=False).stdout.strip()
        if lock and os.path.exists(lock):
            return
        before = os.environ.get("GIT_OPTIONAL_LOCKS")
        os.environ["GIT_OPTIONAL_LOCKS"] = "0"
        try:
            project.sync()
            save_all(project, "work", only=nn)  # the runner's session's saves: a rebase under way is left alone
        except Exception:
            pass  # the worker goes on; the next save tries again
        finally:
            if before is None:
                os.environ.pop("GIT_OPTIONAL_LOCKS", None)
            else:
                os.environ["GIT_OPTIONAL_LOCKS"] = before

    # After work a ship comes next for, the engine runs the ship's checks itself and the same worker goes on with
    # what failed, up to [worker] mend_rounds times. In model runs no worker ran the checks before it stopped, and
    # every failure then cost an attempt and a fresh session one rung up.
    import time
    began, limit = time.monotonic(), project.config["worker"]["timeout_minutes"]
    rounds = project.config["worker"]["mend_rounds"] if code in work.SHIPS else 0
    mends, first, checked = None, None, None
    while True:
        worked, reply = work.run(project, f, result, save, limit - (time.monotonic() - began) / 60, mends)
        try:
            checked = prechecked(project, nn) if rounds and worked["end"] == "done" else None
            if checked:
                failed = checked[3]
                worked["checked"] = ", ".join(dict.fromkeys(x["step"] for x in failed)) or "pass"
                if any(x.get("detail") for x in failed):
                    # which sensor, part or check: the step's name does not say
                    worked["checked_detail"] = "; ".join(x["detail"] for x in failed if x.get("detail"))
        finally:
            work.record(project, nn, worked)  # whatever the checks did, the run and its cost are recorded
        detail = ", ".join(x for x in (worked["end"], f"{worked['turns']} turns" if "turns" in worked else "",
                                       f"${worked['cost_usd']:.2f}" if "cost_usd" in worked else "",
                                       f"{worked['minutes']} min") if x)
        receipts.append({"step": "worker", "status": "ran", "result": "pass" if worked["end"] == "done" else "fail",
                         "detail": detail})
        tickets, facts = load(project)
        mended = sum(1 for s in receipts if s["step"] == "worker") - 1
        if not checked or not checked[0] or mended >= rounds or day_budget(project, tickets) \
                or first_match(facts[nn])[1] != "agent" or limit - (time.monotonic() - began) / 60 < 1:
            break  # nothing to mend, or not the worker's to mend, or the rounds, a budget or the wall clock ends it
        mends, f = ", ".join(dict.fromkeys(x["step"] for x in checked[0])), facts[nn]
        first = first or mends
        result = dict(result, action=dict(result["action"], brief=work.mend_brief(nn, checked[0], checked[2])))
    if checked:
        names = list(dict.fromkeys(x["step"] for x in checked[3]))
        step, why = ", ".join(names), checked[1]
        said = [f"{step} {'fails' if len(names) == 1 else 'fail'}" if step else "",
                f"not the worker's to mend: {why}" if why else "",
                f"after {mended} more {'run' if mended == 1 else 'runs'} of the worker" if mended else "",
                f"{first} failed first" if first and not step else ""]
        receipts.append({"step": "precheck", "status": "ran", "result": "fail" if step else "pass",
                         **({"detail": ", ".join(x for x in said if x)} if any(said) else {})})
    nf = facts[nn]
    command = f"rail advance {nn}"
    return answer(nn, nf.state, "agent", {"kind": "script", "brief": command, "command": command}, "WORKED", receipts,
                  nf.cwd or ".", tier=nf.tier, worked=worked, reply=reply)


def prechecked(project, nn):
    """After a worker's run, when `rail advance` would ship the ticket now: commit the work as advance does and run
    the ship's checks on it (steps.precheck). Returns what steps.precheck does: (the failures that are the worker's
    to mend, why none of the failures is or None, the files the fix step changed, every failure), or None when
    advance would not ship."""
    tickets, facts = load(project)
    f = facts[nn]
    code, owner, _ = first_match(f)
    if not (f.state == "implementing" and f.worktree and not f.claimed_elsewhere and owner == "agent") or f.rebasing \
            or code in ("REBASING", "STOPPED", "DIAGNOSE", "STUCK_CONTRACT", "STUCK_SPLIT"):
        return None
    project.busy(nn, wait=True)  # no save while the checks run
    try:
        run = steps.Run(project, f.t)
        # [skip ci]: this commit may be pushed by a save before the ship, and the check that counts is the ship's.
        if not commit_work(project, f, run, f"{nn}: save work in progress [skip ci]"):
            return run.failures, None, [], run.failures
        tickets, facts = load(project)
        return steps.precheck(project, facts[nn])
    finally:
        project.release(nn)


# --- saving work in flight ---------------------------------------------------------------


def save_work(project, f, via):
    """Commit a ticket's in-scope changes as they are and push them, with a `saved` event. Nothing is checked: the
    point is that a machine that goes away takes at most a few minutes of work with it, and that other sessions see
    the ticket is alive. A save runs before the project's checks, its secret scan included, so a file whose name says
    it holds secrets is left for the ship, where that scan runs first. Returns (paths saved, paths left because they
    are outside scope, paths left for the ship, the push's result), or None when there was nothing to save and the
    ticket moved a moment ago."""
    t = f.t
    changes = gitx.dirty(t.worktree, exclude=[".rail/journal"])
    from .triage import IGNORED
    inside = [c for c in changes if c in (ticket_path(t.id), IGNORED) or match_any(f.ticket.scope, c)]
    secret = [c for c in inside if guard.holds_secrets(c)]
    inside = [c for c in inside if c not in secret]
    outside = [c for c in changes if c not in inside and c not in secret]
    quiet = f.quiet_minutes
    if not inside and (f.shipped or (quiet is not None and quiet < project.config["claim"]["save_minutes"])):
        # Nothing to save. Once the work has shipped, the commit the ship pushed has to stay the pull request's
        # head until the work changes: its check is the one that counts, and a [skip ci] commit never gets one.
        return None
    if inside:
        # [skip ci]: GitHub starts no workflow for it. The check that counts runs on the commit a ship pushes.
        recorded = gitx.stage(t.worktree, inside)
        if recorded:
            gitx.git(["commit", "--quiet", "-m", f"{t.id}: save work in progress [skip ci]", "--",
                      *gitx.literal(recorded)], t.worktree)
    pushed = project.append_events(t, [event(t.id, "saved", via=via, files=len(inside))], "save [skip ci]")
    return inside, outside, secret, pushed


def save_all(project, via, only=None):
    """Save every ticket this session has in flight. Returns (receipts, briefs for the agent)."""
    tickets, facts = load(project)
    receipts, notes = [], []
    for f in facts.values():
        if only and f.id != only:
            continue
        if f.rebasing:
            if only:
                notes.append(f"Ticket {f.id}: a rebase is under way in its worktree, so nothing was saved. A commit"
                             " made now would be lost when the rebase ends.")
            continue
        if not (f.in_flight and f.claimed and f.worktree and f.ticket):
            if only:
                notes.append(f"Ticket {f.id} is {f.state}: there is no work in flight to save here.")
            continue
        if f.claimed_elsewhere:
            if f.taken_from_me or only:
                notes.append(first_match(f)[2]["brief"])
            continue
        hold = project.busy(f.id)
        if hold is None:
            # Another rail command is at work in this ticket's worktree, such as advance inside a review: what is
            # there now may be the reviewer's scratch files. That command pushes when it is done.
            if only:
                notes.append(f"Ticket {f.id}: another rail command is at work on it, so nothing was saved now.")
            continue
        saved = save_work(project, f, via)
        project.release(f.id)
        if saved is None:
            continue
        inside, outside, secret, pushed = saved
        detail = f"ticket {f.id}: {len(inside)} files" + ("" if pushed == "ok" or not project.remote else f", push {pushed}")
        receipts.append({"step": "save", "status": "ran", "result": "pass", "detail": detail})
        if outside:
            notes.append(f"Ticket {f.id}: not saved, because they are outside scope_paths: {', '.join(outside)}")
        if secret:
            notes.append(f"Ticket {f.id}: not saved, because their names say they hold secrets: {', '.join(secret)}."
                         " A save is pushed before the project's checks run. If they belong in the repository, rail"
                         " advance commits them after verify; if not, add them to .gitignore.")
        if pushed == "rejected":
            notes.append(f"Ticket {f.id}: the push was refused, so its branch moved on the remote. Run rail next.")
    return receipts, notes


def cmd_save(project, args):
    """Commit and push the work in flight as it is, with no checks: `rail save`, or `rail save NN` for one ticket.
    The hooks run it at the end of each turn and every few minutes; an agent runs it where no hook does."""
    project.sync()
    only = None
    key = getattr(args, "ticket", None)
    if key:
        only = project.find(key, project.tickets()).id
    receipts, notes = save_all(project, "save", only)
    brief = "\n".join(notes) or ("Saved." if receipts else "Nothing to save.")
    return answer(code="SAVED", action={"kind": "rest", "brief": brief}, steps_=receipts)


# --- provisioning: the machine carries the tools --------------------------------------


MACHINE_SETUP = "machine-2"  # raise it when what provision writes onto a cloud machine changes
# The Bash tool's own default is 2 minutes a call and its ceiling 10: the runner's one Bash call that runs rail work
# would be cut. The repository's settings set these, and the machine's get the same for a session that doesn't load
# the repository's.
BASH_TIMEOUTS = {"BASH_DEFAULT_TIMEOUT_MS": "1800000", "BASH_MAX_TIMEOUT_MS": "7200000"}


def bin_dir():
    """Where provision links rail on a cloud machine. RAIL_BIN_DIR moves it, for tests."""
    return os.environ.get("RAIL_BIN_DIR") or "/usr/local/bin"


def _provision_marker(project):
    """One file per project on this machine: what provision last did here. It lives in the home folder, so an
    environment's snapshot keeps it and a fresh VM starts without it."""
    import hashlib
    name = hashlib.sha256(project.root.encode()).hexdigest()[:16]
    return os.path.join(os.path.expanduser("~"), ".cache", "rail", "provisioned", name)


def _provision_wanted(project):
    """The hash of what provision does on this kind of machine: the project's command, and in a cloud session
    Rail's own part (the link and the machine's hooks)."""
    import hashlib
    command = project.config["commands"]["provision"]
    machine = MACHINE_SETUP if _sets_up_machine(project) else ""
    if not command and not machine:
        return None  # nothing to do here
    return hashlib.sha256(f"{command}\n{machine}".encode()).hexdigest()


def _sets_up_machine(project):
    """Whether provision does Rail's own part here: only on a cloud machine, and only when the engine in the
    project's own checkout sets up the same thing as this one. The link and the hooks call the project's engine,
    and a ticket that changes the engine runs its own copy: hooks an older engine doesn't know would fail on every
    tool call."""
    if not cloud():
        return False
    try:
        with open(os.path.join(project.root, ".rail", "engine", "rail", "cli.py")) as f:
            theirs = re.search(r'^MACHINE_SETUP = "([^"]*)"', f.read(), re.M)
    except OSError:
        return False
    return bool(theirs) and theirs.group(1) == MACHINE_SETUP


def provisioned(project):
    wanted = _provision_wanted(project)
    if wanted is None:
        return True
    path = _provision_marker(project)
    if not os.path.exists(path):
        return False
    with open(path) as f:
        return f.read().strip() == wanted


def install_machine(project, run):
    """On a cloud machine: link rail onto PATH, and write Rail's hooks and the Bash tool's two timeouts into the
    machine's own Claude Code settings. Claude Code loads a repository's settings only in a session that starts
    with that one repository; the machine's settings load in every session, so the guard and the saves also work
    above several repositories and in a project's threads, and a Bash call there may run as long as a worker run.
    Where the repository's hooks do run, these step aside. A timeout the machine's settings already set stays; one
    they lack takes the value the repository's settings give it, or Rail's own."""
    launcher = os.path.join(project.root, ".rail", "bin", "rail")
    link = os.path.join(bin_dir(), "rail")
    try:
        if os.path.realpath(link) != os.path.realpath(launcher):
            if os.path.lexists(link):
                os.remove(link)
            os.symlink(launcher, link)
        linked = True
    except OSError:
        linked = False
    command = link if linked else launcher
    pulse = ('[ -n "$(find "$HOME/.cache/rail/pulse/${CLAUDE_CODE_SESSION_ID:-any}" -mmin -10 2>/dev/null)" ]'
             f" || {command} hook pulse --machine")
    wanted = [("SessionStart", None, f"{command} hook session-start --machine"),
              ("PreToolUse", "Bash", f"{command} hook guard --machine"),
              ("PostToolUse", None, pulse),
              ("Stop", None, f"{command} hook stop --machine")]
    path = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
    try:
        with open(path) as f:
            settings = json.load(f)
    except OSError:
        settings = {}
    except ValueError:
        return run.record("machine", False, None, "the machine's ~/.claude/settings.json isn't valid JSON",
                          output=f"{path} isn't valid JSON, so Rail's hooks weren't written into it.")
    added = []
    for name, matcher, hook_command in wanted:
        mark = hook_command[hook_command.index("hook "):]  # such as "hook guard --machine"
        entries = settings.setdefault("hooks", {}).setdefault(name, [])
        if any(mark in json.dumps(entry) for entry in entries):
            continue
        entries.append({**({"matcher": matcher} if matcher else {}), "hooks": [{"type": "command", "command": hook_command}]})
        added.append(name)
    try:
        with open(os.path.join(project.root, ".claude", "settings.json")) as f:
            theirs = json.load(f).get("env") or {}
    except (OSError, ValueError, AttributeError):
        theirs = {}
    env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
    timeouts = {name: str(theirs.get(name) or value) for name, value in BASH_TIMEOUTS.items() if name not in env}
    if timeouts:
        settings["env"] = {**env, **timeouts}
    if added or timeouts:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(settings, f, indent=2)
            f.write("\n")
    detail = ("rail linked into " + bin_dir() if linked else "rail not linked (no write access to " + bin_dir() + ")")
    return run.record("machine", True, None, detail + (
        "; hooks and the Bash tool's timeouts written to ~/.claude/settings.json" if added or timeouts
        else "; the machine's hooks and the Bash tool's timeouts are there already"))


def run_provision(project, run):
    """What a machine gets: in a cloud session Rail's own part; then [commands] provision as root, and each listed
    tool the repository's commands name and the machine lacks. Notes that it ran. Returns whether it passed."""
    import shlex

    passed = install_machine(project, run) if _sets_up_machine(project) else True
    command = project.config["commands"]["provision"]
    if passed and command:
        as_root = command
        if os.geteuid() != 0 and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
            # a CI runner isn't root, and its sudo asks no password. The command runs as every other does (pipefail)
            as_root = "sudo -n -E " + " ".join(shlex.quote(word) for word in shell(command))
        code, output, ms = steps.run_shell(as_root, project.root, {"RAIL_BASE": project.base_ref},
                                           project.config["commands"]["timeout_secs"])
        missing = could_not_run(code)
        passed = run.record("provision", code == 0, None, missing or ("timeout" if code is None else f"exit {code}"),
                            ms, output=f"$ {command}\n{steps.tail(output)}", status="could_not_run" if missing else "ran")
    if passed and not steps.install_tools(project, None, run):
        # The listed tools come after the project's own line, which may install the toolchain one of them needs.
        receipt = run.steps[-1]
        passed = run.record("tools", False, None, receipt["detail"], output=receipt["detail"], status="could_not_run")
        run.steps.remove(receipt)
    if passed and _provision_wanted(project):
        path = _provision_marker(project)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(_provision_wanted(project) + "\n")
    return passed


def provision_task(project):
    """In a cloud session, `next` waits for the project's own provision command: the checks need what it installs.
    Rail's own part, the link and the machine's hooks, is the environment's setup script's to do. A session may be
    refused the change to its own settings, and work must not wait for that."""
    if not project.config["commands"]["provision"] or provisioned(project):
        return None
    from . import docs

    brief = ("rail provision\nIt installs what this project's checks need ([commands] provision). If this session"
             " refuses it, the environment's setup script runs it before a session starts.\n\n"
             + docs.read_part("cloud.md#Set up, once", docs.DOCS))
    return answer(owner="agent", code="PROVISION", cwd=".",
                  action={"kind": "script", "brief": brief, "command": "rail provision"})


def cmd_provision(project, args):
    """Get the machine ready for the work: install each tool Rail lists that the repository's commands name and the
    machine lacks, with no root, into the tools folder; run [commands] provision as root, once per machine; and in a
    cloud session link rail and write the machine's hooks."""
    from . import toolbox

    run = steps.Run(project, type("T", (), {"id": ""})())
    lacking = toolbox.missing(project)
    if _provision_wanted(project) is None and not lacking:
        other = ("" if not cloud() or _sets_up_machine(project) else
                 " The link and the machine's hooks call the engine in the project's own checkout, and that one isn't"
                 " this one, so this copy leaves them alone: run provision from the project's own once it has this engine.")
        return answer(code="NO_WORK", action={"kind": "rest", "brief": "Every tool the repository's commands name is"
                                              " on this machine, and no provision command is set ([commands]"
                                              " provision in .rail/config.toml)." + other})
    if provisioned(project) and not lacking and not args.force:
        return answer(code="PROVISIONED", action={"kind": "rest", "brief": "This machine is provisioned already;"
                                                                           " rail provision --force runs it again."})
    passed = run_provision(project, run)
    brief = ("Provisioned. Next: rail next" if passed else
             f"Provisioning failed at '{run.failure[0]}':\n{run.failure[1]}\n\nFix [commands] provision in"
             " .rail/config.toml (a PERSON ticket), or the machine, then run: rail provision")
    return answer(owner="agent", code="PROVISIONED" if passed else "PROVISION_FAILED", steps_=run.steps, cwd=".",
                  action={"kind": "script" if passed else "agent_task", "brief": brief,
                          **({"command": "rail next"} if passed else {})})


def cmd_docs(args):
    from . import docs

    if not args.topic:
        return answer(code="DOCS", action={"kind": "rest", "brief": ""}, topic=None, text=docs.index())
    text = docs.page(args.topic, parser())
    if text is None:
        raise RailError(f"no docs topic '{args.topic}'; topics: {', '.join(docs.topics())}", code="NO_TOPIC")
    return answer(code="DOCS", action={"kind": "rest", "brief": ""}, topic=args.topic, text=text)


def cmd_doctor(project, args):
    from . import doctor

    found = doctor.checks(project)
    if getattr(args, "product", False):
        from . import product
        found += product.try_base(project)
    missing = [f"- {line[0]}: {line[2]}" for line in found if line[1] is False and doctor.kind_of(line) != "ticket"]
    # A piece the machine can build is no wait for a person: it is a ticket.
    buildable = [f"- {line[0]}: {line[2]}" for line in found if doctor.kind_of(line) == "ticket"]
    brief = "Everything Rail needs is in place." if not missing else "Fix these:\n" + "\n".join(missing)
    if buildable:
        brief += "\nThe machine can build these, each as one ticket (rail add):\n" + "\n".join(buildable)
    return answer(code="DOCTOR", action={"kind": "rest" if not missing else "person_wait", "brief": brief},
                  owner="none" if not missing else "person", steps_=doctor.as_steps(found))


def ci_setup(project, nn, head, changed, run):
    """On a CI runner: setup for the projects the pull request's diff reaches, then [commands] setup. The set is
    worked out from the diff against the base, as a ship works it out, so the one check `rail` runs what the ship
    ran. False when a setup failed."""
    project.use_trees(head)
    if not steps.setup_projects(project, nn, project.root, steps.reached(project, head, changed), run):
        return False
    command = project.config["commands"]["setup"]
    return not command or steps.run_command(project, project.root, nn, "setup", command, run)


def ci_lookup(project, run, head, patch_id, revert=False):
    """On a CI runner: the dependencies the pull request adds are looked up before setup, which installs them (rail
    docs kinds). A ship looks them up before verify, and its setup ran at the claim, on the base branch's manifests.
    False when the record refuses one or could not be read."""
    from . import newdeps
    run.new_dependencies = newdeps.added(project, head) if project.config["dependencies"]["lookup"] and not revert else []
    run.looked_up = True  # steps.check does not ask again
    return not run.new_dependencies or newdeps.step(project, run, patch_id, run.new_dependencies)


def ci_failed(project, run):
    """What `rail ci` says of a run that failed: every failure with its output, each under its own step."""
    if len(run.failures) == 1:
        return f"Failed at '{run.failure[0]}':\n{run.failure[1]}{tools.ci_note(project)}"
    return (f"{len(run.failures)} checks failed. Each is below, under the step that failed.\n\n"
            f"{failures_said(run.failures)}{tools.ci_note(project)}")


def cmd_ci(project, args):
    """The `rail` check: the ship checks again, on the PR head. It writes nothing."""
    from .state import raised_tier

    head = "HEAD"
    branch = os.environ.get("RAIL_BRANCH") or gitx.git(["rev-parse", "--abbrev-ref", "HEAD"], project.root).stdout.strip()
    m = re.match(r"^(\d+)-", branch)
    nn = m.group(1) if m else None
    text = gitx.read_blobs([f"{head}:{ticket_path(nn)}"], project.root).get(f"{head}:{ticket_path(nn)}") if nn else None
    run = steps.Run(project, type("T", (), {"id": nn or ""})())
    if not steps.reach_base(project, run, head):
        return answer(nn, code="CI_FAIL", steps_=run.steps,
                      action={"kind": "rest", "brief": f"Could not run '{run.failure[0]}':\n{run.failure[1]}"})
    changed = project.changed_files(head)
    from . import toolbox
    wanted = project.config["commands"]["provision"] and not provisioned(project)
    if wanted or toolbox.missing(project):
        # The runner is made for this run, like a cloud VM: it gets the same tools before any check needs them.
        if not run_provision(project, run):
            return answer(nn, code="CI_FAIL", action={"kind": "rest", "brief": f"Failed at 'provision':\n{run.failure[1]}"},
                          steps_=run.steps)
    if text is None:
        # A PR with no ticket: the rail init PR, Dependabot, a person's own PR.
        tier, _ = raised_tier(project, changed)
        if ci_lookup(project, run, head, project.patch_id(head)) and ci_setup(project, "", head, changed, run):
            steps.verify(project, "", head, project.root, changed, run, serve=False)
        brief = f"No ticket on branch {branch}. Its paths would make it {tier}."
        if not run.ok:  # the run's log is all a person has of this failure: no ticket's journal records it
            brief += f"\n{ci_failed(project, run)}"
        return answer(code="CI_NO_TICKET", action={"kind": "rest", "brief": brief}, steps_=run.steps, tier=tier)

    from .project import parse_events
    events = parse_events(gitx.read_blobs([f"{head}:{events_path(nn)}"], project.root).get(f"{head}:{events_path(nn)}"))
    patch_id = project.patch_id(head)
    shipped = [e for e in events if e.get("event") == "shipped" and e.get("patch_id") == patch_id]
    if not run.record("shipped", bool(shipped), patch_id, None if shipped else "not shipped yet",
                      output="The ticket hasn't shipped this patch: run rail advance in its worktree."):
        return answer(nn, code="CI_FAIL", action={"kind": "rest", "brief": "not shipped yet"}, steps_=run.steps)
    if not ci_lookup(project, run, head, patch_id, Ticket(text).get("kind") == "revert"):
        return answer(nn, code="CI_FAIL", steps_=run.steps, action={
            "kind": "rest", "brief": f"Failed at 'dependencies':\n{run.failure[1]}{tools.ci_note(project)}"})
    ci_setup(project, nn, head, changed, run)
    # A reviewer may have raised the tier after this ship.
    tier = highest(shipped[-1].get("tier", "AUTO"), *[e.get("to") for e in events if e.get("event") == "tier_raised"])
    accepted = [e for e in events if e.get("event") == "accepted"]
    if run.ok:
        needed = steps.check(project, nn, Ticket(text), head, project.root, tier, run, patch_id,
                             accepted=accepted[-1] if accepted else None)
        if needed is not None and rank(needed) > rank(tier):
            run.record("tier", False, patch_id, f"the change needs {needed}, and it shipped as {tier}")
    if run.ok:
        # A question the engine raised about this patch: open, or answered with what stops the change.
        from . import triage
        waiting = [q["id"] for q in triage.open_questions(events, patch_id)]
        stops = [q["id"] for q in triage.stopped(events, patch_id)]
        if waiting or stops:
            run.record("triage", False, patch_id, f"open: {', '.join(waiting)}" if waiting else f"stopped: {', '.join(stops)}",
                       output="A question the engine raised about this patch has no answer yet: run rail advance in the"
                              " ticket's worktree." if waiting else
                              "A triage answer stopped this patch; the ticket's next brief says what to do.")
    from .review import Ledger, load_doc, needs_review
    if run.ok and needs_review(project, tier, changed):
        from .project import review_path
        doc = load_doc(gitx.read_blobs([f"{head}:{review_path(nn)}"], project.root).get(f"{head}:{review_path(nn)}"), nn)
        complete = Ledger(events, doc).complete(patch_id)
        run.record("review", complete, patch_id, None if complete else "no complete review for this patch",
                   output="A review bound to this patch, with every finding answered, is missing.")
    code = "CI_PASS" if run.ok else "CI_FAIL"
    brief = "Every check passed." if run.ok else ci_failed(project, run)
    return answer(nn, code=code, action={"kind": "rest", "brief": brief}, steps_=run.steps, tier=tier)


# --- output ----------------------------------------------------------------------------


def render(result):
    if not result.get("ok"):
        return f"rail: {result['reason'].get('message')}"
    if "text" in result:
        return result["text"].rstrip("\n")
    if "tickets" in result:
        lines = [f"STOPPED by issue #{s['number']} ({s['title']})" + (f": {', '.join(s['paths'])}" if s["paths"] else "")
                 for s in result.get("stops", [])]
        lines += [f"{'TICKET':<7} {'STATE':<13} {'OWNER':<6} {'TIER':<7} {'LAST':<5} NOTE"]
        for r in result["tickets"]:
            lines.append(f"{r['ticket']:<7} {r['state']:<13} {r['owner']:<6} {r['tier']:<7} {r['last_event']:<5} {r['note']}")
        for i, l in enumerate(result.get("leftovers", [])):
            lines.append(f"{'leftovers:' if i == 0 else '':<11}{l['kind']} {l['ref']} ({l['reason']})")
        return "\n".join(lines)
    if "digest" in result:
        lines = ["## Areas"] + [f"- {a['area']} ({', '.join(a['paths'])}): {a['holds']}" for a in result["areas"]]
        if not result["architecture"]:
            lines.append("(no ARCHITECTURE.md yet)")
        return "\n".join(lines + ["", "## Directories", result["digest"]])
    head = " · ".join(str(x) for x in (
        f"ticket {result['ticket']}" if result.get("ticket") else None, result.get("state"),
        f"owner {result['owner']}", result["reason"]["code"]) if x)
    lines = [head]
    if result.get("cwd"):
        lines.append(f"cwd: {result['cwd']}")
    if result["action"].get("model"):
        lines.append(f"model: {result['action']['model']}, effort {result['action']['effort']}")
    for s in result.get("steps", []):
        said = [s["detail"]] if s.get("detail") else []
        if s.get("tests"):
            said.append(f"{s['tests'].get('ran')} tests ran, {s['tests'].get('skipped', 0)} skipped")
        if s.get("sensors"):
            said.append(f"{len(s['sensors'])} ran: " + ", ".join(
                f"{x['id']}{'@' + x['folder'] if x.get('folder') else ''} {x['ms'] / 1000:.1f} s" for x in s["sensors"]))
        if s.get("duration_ms") is not None:
            said.append(f"{s['duration_ms'] / 1000:.1f} s")
        lines.append(f"  {s['step']}: {s['status']}" + (f", {s['result']}" if s.get("result") else "")
                     + (f" ({'; '.join(said)})" if said else ""))
    if result["action"].get("brief"):
        lines += ["", result["action"]["brief"]]
    for i, l in enumerate(result.get("leftovers") or []):
        lines.append(f"{'' if i else chr(10)}leftover: {l['kind']} {l['ref']} ({l['reason']})")
    if result.get("note"):
        lines += ["", result["note"]]
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise RailError(message)


def parser():
    # allow_abbrev=False: `--own` must not pass for `--owner`, which the guard asks a person about.
    p = _Parser(prog="rail", description="Keeps coding agents on the rail: what is legal next, and what counts as done.",
                allow_abbrev=False)
    sub = p.add_subparsers(dest="verb", required=True, parser_class=_Parser)

    def verb(name, help_, ticket=True):
        v = sub.add_parser(name, help=help_, allow_abbrev=False)
        v.add_argument("--json", action="store_true", help="answer in JSON")
        if ticket:
            v.add_argument("ticket", nargs="?", help="ticket ID or external id")
            v.add_argument("--ticket", dest="ticket_opt", help="ticket ID or external id")
        return v

    add = verb("add", "create a ticket from a ticket file", ticket=False)
    add.add_argument("file", help="the ticket file, or - for stdin")
    adopt_ = verb("adopt", "put work already on a branch with no ticket onto the rail: with no FILE, a ticket draft"
                           " for it; with FILE, check it and file the ticket", ticket=False)
    adopt_.add_argument("branch", nargs="?", help="the branch; the current one when left out")
    adopt_.add_argument("file", nargs="?", help="the ticket draft, written from the first step's brief")
    accept = verb("accept", "approve a ticket's contract")
    accept.add_argument("note", nargs="?", help="a note for the agent's next brief")
    verb("next", "the next legal move")
    verb("advance", "run the step the ticket's state calls for: ship, or merge")
    verb("status", "every ticket and its state", ticket=False)
    verb("context", "the ## Areas rows that match a ticket, and a directory digest")
    drop = verb("drop", "end a ticket without merging it")
    drop.add_argument("--reason", default="")
    drop.add_argument("--by", choices=("agent", "person"), default="agent")
    drop.add_argument("--replaced-by", default="", metavar="NN,NN",
                      help="the tickets that replace a ticket that was split; its issue stays open until the last merges")
    answer_ = verb("answer", "record how a review finding ended", ticket=False)
    answer_.add_argument("ticket", help="ticket ID")
    answer_.add_argument("finding", help="the finding's id, such as F2")
    answer_.add_argument("outcome", choices=("fixed", "declined", "parked"))
    answer_.add_argument("reason", nargs="?", default="", help="what changed, or why")
    answer_.add_argument("--owner", action="store_true", help="the project's owner decides (a person)")
    amend = verb("amend", "change a ticket's frozen contract: Done Contract, scope or tier")
    amend.add_argument("reason", nargs="?", default="", help="why the contract changes")
    amend.add_argument("--file", help="the new ticket file, when the ticket has no worktree here")
    consult_ = verb("consult", "ask the consult pack for advice on one question", ticket=False)
    consult_.add_argument("ticket", help="ticket ID")
    consult_.add_argument("question")
    docs_ = verb("docs", "the framework's docs; with no topic, the list of topics", ticket=False)
    docs_.add_argument("topic", nargs="?")
    intake = verb("intake", "take in work from GitHub issues labelled rail, or from any tracker", ticket=False)
    intake.add_argument("source", nargs="?", help="github")
    intake.add_argument("--external-id")
    intake.add_argument("--title")
    intake.add_argument("--brief", help="a file with the request, verbatim")
    verb("sweep", "review what merged without a review, gather the findings reviewers parked and the checks they"
                  " proposed, and turn them into tickets", ticket=False)
    source = verb("source", "run a source's fetch and file tickets from what it finds; with no name, list the sources",
                  ticket=False)
    source.add_argument("name", nargs="?", help="the source, .rail/sources/NAME.md")
    verb("save", "commit and push the work in flight as it is, with no checks")
    verb("sensors", "run the sensors on the change as the worktree has it now, before a ship; it records nothing")
    verb("work", "run [worker] command on a ticket's agent task and record the run, then run the ship's checks and let"
                 " the same worker go on with what failed; it ships nothing: run rail advance NN after it")
    stats_ = verb("stats", "what the merged tickets' journals say: tickets by tier, failed steps, and the reviewer's"
                           " cost and hit rate", ticket=False)
    stats_.add_argument("--since", help="count only tickets merged on or after this date, as YYYY-MM-DD")
    provision = verb("provision", "install the tools the checks need on this machine; in a cloud session and in CI"
                     " also run [commands] provision", ticket=False)
    provision.add_argument("--force", action="store_true", help="run it again on a machine that has it")
    init_ = verb("init", "set this project up for Rail", ticket=False)
    init_.add_argument("--skills", action="append", metavar="DIR",
                       help="a folder for the SKILL.md files, from the repository root; repeat it for several. The"
                            " default is [init] skill_dirs")
    doctor_ = verb("doctor", "check the setup and print what's missing", ticket=False)
    doctor_.add_argument("--product", action="store_true",
                         help="also start the product on the base branch, drive each surface once, and stop it")
    verb("ci", "the rail check: the ship checks again on a pull request's head", ticket=False)
    hook = sub.add_parser("hook")  # internal: Claude Code hooks call it; not a verb
    hook.add_argument("name", choices=sorted(hooks.HOOKS))
    hook.add_argument("--machine", action="store_true")  # from the machine's settings, not the repository's
    return p


def run_pack(argv):
    """`rail NAME ...` runs a pack's bin/NAME. None when NAME isn't an installed pack."""
    if not argv or argv[0] in VERBS or argv[0].startswith("-") or argv[0] == "hook":
        return None
    try:
        root = Project(os.getcwd()).root
    except RailError:
        return None
    command = os.path.join(root, ".rail", "packs", argv[0], "bin", argv[0])
    if not os.path.exists(command):
        return None
    return subprocess.run([command, *argv[1:]], env=dict(os.environ, RAIL_ROOT=root)).returncode


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    as_json = "--json" in argv
    code = run_pack(argv)
    if code is not None:
        return code
    try:
        args = parser().parse_args(argv)
        if getattr(args, "ticket_opt", None):
            args.ticket = args.ticket_opt
        if args.verb == "hook":
            return hooks.run(args.name, args.machine)
        if machine() is None and args.verb != "docs":
            raise RailError(OUTSIDE, code="NOT_CLOUD")
        if os.environ.get("RAIL_WORKER") and args.verb in ("advance", "next", "work", "save"):
            from .work import refusal
            raise RailError(refusal(args.verb), code="WORKER_RUN")
        if args.verb == "init":
            result = cmd_init(args)
        elif args.verb == "docs":
            result = cmd_docs(args)
        else:
            try:
                here = os.getcwd()
            except FileNotFoundError:
                # A merge removes the ticket's worktree, and a shell that stood in it has no folder any more.
                raise RailError("the folder this shell is in no longer exists (a merge removes the ticket's worktree);"
                                " cd to the project's root and run the command again", code="NO_FOLDER") from None
            result = globals()[f"cmd_{args.verb}"](Project(here), args)
        code = 3 if any(s.get("result") == "fail" for s in result.get("steps", [])) else 0
    except RailError as e:
        result = {"schema_version": 2, "ok": False, "reason": {"code": e.code, "message": str(e)}}
        code = 2
    except RateLimited as e:
        result, code = github_limit(e), 0
    finally:
        _keep_calls()
    try:
        print(json.dumps(result, indent=2) if as_json else render(result), flush=True)
    except BrokenPipeError:
        # The reader closed the pipe (`rail docs NAME | head`): what it wanted, it has. Python would complain once
        # more when it closes its output, so the output goes nowhere from here.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return code


def _keep_calls():
    """The GitHub calls this command made after its last event stay in the clone's cache for the next event."""
    from . import forge
    try:
        forge.keep_calls(os.getcwd())
    except OSError:
        pass  # the folder is gone, or the cache can't be written: a count is not worth a failed command
