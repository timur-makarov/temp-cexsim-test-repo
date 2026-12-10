"""State derivation. State is derived from git and the journal, never stored."""

import hashlib
import os
import re

from . import gitx
from .project import NON_PRODUCT, ticket_path
from .ticket import KINDS, TIERS, Ticket, highest, lint
from .util import family, globs_overlap, match_any, minutes_since

OPEN = ("implementing", "reviewing", "in-ci", "merge-ready")  # claimed and not finished
ISSUE = re.compile(r"github#(\d+)")  # an `after` entry that names a GitHub issue: the ticket waits for its work
SHIP_STEPS = ("rebase", "ticket-lint", "assumptions", "scope", "change", "rules", "migration", "size", "doc-lint",
              "dependencies", "verify", "checks", "sensors", "product")


# The events that end a round of step events, whatever comes next: what changes the counts, or closes a ship.
ROUND_ENDS = ("continued", "accepted", "amended", "restarted", "consulted", "shipped")


def round_of(i, e):
    """What tells the round of the step event `e`, the `i`th of the journal, from the round before it: the ship it
    is a step of; for a triage run after the ship, the patch it asks about; and for any other step, itself."""
    if e.get("ship"):
        return "ship", e["ship"]
    return ("triage", e.get("patch_id")) if e.get("step") == "triage" else ("step", i)


def joined(signatures):
    """One signature for all the failures of a round: the same failures give the same one in whatever order they
    ran, and a round with one failure more or one fewer gives another."""
    return hashlib.sha256("\n".join(sorted(signatures)).encode()).hexdigest()[:12]


def kind_paths(config):
    """(kind, globs, key) for each place the config names paths of a kind, in the order of KINDS: `[kinds]`, and the
    two older keys, `migration_paths` for `data-loss` and `person_paths` for `controls`."""
    found = []
    for kind in KINDS:
        if config["kinds"].get(kind):
            found.append((kind, config["kinds"][kind], "kinds"))
        if kind == "data-loss":
            found.append((kind, config["migration_paths"], "migration_paths"))
        if kind == "controls":
            found.append((kind, config["person_paths"], "person_paths"))
    return found


def floor(project, scope):
    """The tier the paths of a scope set, and each kind they reach as (kind, path, key): the path is a tracked file
    both match, or else the scope glob. Matched at add and amend."""
    if not hasattr(project, "_tracked"):
        listing = gitx.git(["ls-tree", "-r", "--name-only", project.base_ref], project.root, check=False)
        project._tracked, project._floors = listing.stdout.splitlines(), {}
    # Kept for the command: most tickets of a project share a few scopes, and each answer costs a match of every
    # tracked file. The kinds' paths are part of the key, because a profile's globs join them while a command runs.
    paths = kind_paths(project.config)
    key = (tuple(scope), repr(paths), repr(getattr(project, "origins", {})))
    if key not in project._floors:
        project._floors[key] = _floor(project, scope, paths)
    return project._floors[key]


def _floor(project, scope, paths):
    inside = [f for f in project._tracked if match_any(scope, f)]
    origins = getattr(project, "origins", {})

    def could(s, g):
        # A glob a profile brought is its own glob under one project's path (api/** and **/alembic/versions/** give
        # api/**/alembic/versions/**), and the text of that would match every scope under the path: the scope is
        # held against the two parts instead.
        if g in origins:
            path, glob = origins[g]
            return globs_overlap(s, path) and globs_overlap(s, glob)
        return globs_overlap(s, g)

    def hit(globs):
        path = next((f for f in inside if match_any(globs, f)), None)
        return path or next((s for s in scope for g in globs if could(s, g)), None)

    found = [(kind, path, key) for kind, globs, key in paths if (path := hit(globs))]
    return ("PERSON" if found else "AUTO"), found


def raised_tier(project, files):
    """The tier the changed files need, and each kind they hold as (kind, [files], key). Used at ship."""
    found = []
    for kind, globs, key in kind_paths(project.config):
        hits = [f for f in files if match_any(globs, f)]
        if hits:
            found.append((kind, hits, key))
    return ("PERSON" if found else "AUTO"), found


def ticket_kinds(project, ticket):
    """The kinds a ticket holds as filed: those its person_reason names, in order, and those its scope's paths reach."""
    return list(dict.fromkeys(ticket.kinds + [k for k, _, _ in floor(project, ticket.scope)[1]]))


class Facts:
    """Everything the first-match table reads about one ticket."""

    def __init__(self, project, t):
        self.project, self.t, self.id = project, t, t.id
        self.ticket = t.ticket
        self.explicit = False
        self.lint_errors = lint(t.ticket, expect_id=t.id) if t.ticket else ["the ticket file is missing"]
        self.accepted = t.last("accepted")
        # The newest claim, the remote's journal included: after a takeover this clone's own branch doesn't have it.
        claims = [e for e in list(t.events) + list(t.remote_events) if e.get("event") == "claimed"]
        self.claimed = sorted(claims, key=lambda e: e.get("at", ""))[-1] if claims else None  # of equal times, the later
        # A drop is an event in the journal, and a mark in the counter branch for when the journal's branch is gone.
        self.dropped_event = t.last("dropped") or ({"event": "dropped"} if t.dropped_mark else None)
        # Dropped in its journal, with no mark on the counter branch yet: the drop keeps the ticket's worktree, branches
        # and pull request until the mark is written, so a drop never leaves no record at all.
        self.drop_pending = bool(t.last("dropped")) and not t.dropped_mark
        self.contract_merged = False
        self.patch_id = None
        self.recorded_tier = None
        self.dirty = []
        self.shipped = None
        self.last_fail = None
        self.last_fails = []     # every failed step of the round the last failure is in
        self.machine_stuck = None
        self.split = None
        self.setup_failed = None
        self.after_open = []
        self.after_dropped = []
        self.after_unbased = []  # tickets in `after` that merged after this one's branch left the base
        self.open_tickets = []   # for the contract writer: the other tickets not merged or dropped
        self.overlaps = []
        self.open_assumptions = []
        self.open_questions = []
        from .review import Ledger, load_doc
        self.ledger = Ledger(t.events, load_doc(t.review_text, t.id))
        self._budgets(project, t.events)
        # The forge's side: the ticket's PR, its labels, CI on its head, and a merge the engine requested.
        forge = getattr(project, "forge", None)
        self.forge = forge if forge is not None and forge.ok else None
        self.ci, self.ci_failing, self.conflict, self.behind, self.pushed = None, [], False, False, None
        self.push_unseen = False  # the branch is on the remote, and the pull request does not show its head yet
        self.merge_note = project.cache_read("merge", t.id)
        self.red_base = None
        self.sweep = bool(self.ticket) and (self.ticket.get("external_id") or "").startswith("sweep#")
        # The ticket the engine files to ask about the folders inside no project: its ship is all there is to it.
        self.asks_coverage = bool(self.ticket) and (self.ticket.get("external_id") or "").startswith("coverage#")
        # A sweep is done once its review run is stored, or once its harvest step passed when nothing needed one.
        harvest = [e for e in t.events if e.get("event") == "step" and e.get("step") == "harvest"
                   and e.get("result") == "pass"]
        self.sweep_done = bool(harvest) or any(r.get("role") == "sweep" for r in self.ledger.doc["runs"])
        self.sweep_empty = bool(harvest) and harvest[-1].get("detail") == "nothing to file"

        author = self.ticket.tier if self.ticket and self.ticket.tier in TIERS else "AUTO"
        # What the change's own files need, whatever the journal says: the `tier_raised` event is written on the
        # ticket's branch, and a branch that lost it must not merge as AUTO here while the check on GitHub, which
        # reads the files, says PERSON.
        held = raised_tier(project, project.changed_files(t.ref)) if t.ref and not t.merged else ("AUTO", [])
        if self.accepted:
            raises = [e.get("to") for e in t.events if e.get("event") == "tier_raised"]
            # What the journal holds, which the ship compares with what the files need to record a raise once.
            self.recorded_tier = highest(self.accepted.get("tier"), author, *raises)
            self.tier = highest(self.recorded_tier, held[0])
        elif self.ticket and not self.lint_errors:
            self.tier = highest(author, floor(project, self.ticket.scope)[0])
        else:
            self.tier = author
        self.auto = self.tier == "AUTO"  # the engine merges it; a person merges a PERSON ticket
        # A person approves the contract before the build only for a kind the project names in approve_contract.
        self.kinds = list(dict.fromkeys(
            (ticket_kinds(project, self.ticket) if self.ticket and not self.ticket.errors else [])
            + list((self.accepted or {}).get("kinds") or [])
            + [k for e in t.events if e.get("event") == "tier_raised" for k in (e.get("kinds") or [e.get("kind")]) if k]
            + [k for k, _, _ in held[1]]))
        self.approve_first = not self.auto and any(k in project.config["approve_contract"] for k in self.kinds)
        # A pull request is opened at the claim, or at add for a PERSON ticket's contract: only then is one that the
        # list of the newest pull requests lacks worth a call of its own.
        self.pr = self.forge.pr(t.name, expected=bool(claims) or self.approve_first) if self.forge and t.name else None
        if self.forge and not t.name and t.on_base:
            # Its branch is gone. Only a merged pull request from that branch shows the ticket reached the base
            # branch by its own pull request, and not inside another ticket's merge.
            self.pr = self.forge.merged_from(t.id)
        self.labels = self.forge.labels(self.pr) if self.pr else set()
        # A person's mark that rail next takes this ticket before the others: the line in the ticket, or the label on
        # its pull request. The label on the issue a ticket came from is read where the order is made (cli.first_ids).
        self.first = (bool(self.ticket) and self.ticket.get("priority") == "first") or "rail:first" in self.labels
        self.stopped = self._stop()
        self.tools_missing = project.tools_missing()
        self.revert = self._revert(project)
        self._needs_review = None
        # A triage answer that holds the ticket for a person, and after the person's act the engine's part of it.
        from .triage import waiting
        held, where = waiting(t.events)
        self.triage_wait = held if where == "wait" else None
        self.restart_due = held if where == "restart" else None
        self._diagnosis(project)
        self.state = self._state()

    def _revert(self, project):
        """For a revert ticket with a worktree, what its brief says: the reverted ticket and its squash commit, whether
        the worktree holds exactly the reverse of that change, whether the reverse still applies to the base, and
        whether verify has failed on it."""
        from . import revert
        # Only a revert ticket reads the other tickets: asking for them first made every command read every ticket
        # once for each ticket it derived.
        if not self.ticket or self.ticket.get("kind") != "revert":
            return None
        found = revert.target(project, self.ticket, project.tickets())
        if not found:
            return None
        nn, sha = found
        tree = self.t.worktree if self.t.worktree and os.path.isdir(self.t.worktree) else None
        if not sha or not tree:
            return {"ticket": nn, "sha": sha, "exact": False, "applies": False, "failed": False}
        base = gitx.git(["merge-base", project.base_ref, "HEAD"], tree, check=False).stdout.strip()
        wanted = revert.exact(project, sha)
        return {"ticket": nn, "sha": sha, "exact": revert.in_worktree(project, tree) == wanted,
                "applies": bool(base) and revert.applies(project, sha, base), "base": base,
                "failed": revert.failed_verify(self.t.events, wanted)}

    def _stop(self):
        """The rail:stop issue that stops this ticket, or None: one with no paths stops every ticket, one with paths
        those whose scope can name a path the issue names. A revert ticket is never stopped: a brake can't block its
        own way out."""
        if self.ticket and self.ticket.get("kind") == "revert":
            return None
        scope = self.ticket.scope if self.ticket else []
        for stop in (self.forge.stops() if self.forge else []):
            if not stop["paths"] or any(globs_overlap(a, b) for a in scope for b in stop["paths"]):
                return stop
        return None

    def _diagnosis(self, project):
        """The one diagnosis a ticket gets at its retry cap (rail docs retries). `diagnose_due`: the cap is reached and
        the question has no answer yet; two runs that gave none count as `cannot-tell`. `diagnosed`: its answer, while
        what the answer leads to is still to do, which is until something gives the ticket a fresh budget. A ticket
        that reaches the cap again after that is handled as one with no diagnosis."""
        from . import triage
        q = self.diagnosis = triage.diagnosis(self.t.events)
        answer = q["answer"] if q else None
        self.diagnose_due = bool(self.capped) and bool(triage.command(project)[0]) and not answer and not (
            q and q["runs_without_answer"] >= triage.STUCK_RUNS)
        self.diagnosed = (answer["answer"] if answer and self.capped and answer["at_index"] > self.fresh_at
                          and triage.diagnosed(q) else None)
        if self.diagnosed in ("approach", "waits-for") and not self.restart_due:
            # The branch starts again from the base, with no person: at once for a shared mistake, and for a ticket
            # that needs another one first once that one has merged (the table holds it until then).
            self.restart_due = q
        if self.diagnosed == "machine" and not self.machine_stuck:
            step = self.capped[0]
            last = [e for e in self.t.events if e.get("event") == "step" and e.get("step") == step
                    and e.get("result") == "fail"]
            self.machine_stuck = (last[-1] if last else {"step": step}, self.attempts.get(step, 0))

    def _budgets(self, project, events):
        """Retry budgets and the waits derived from the journal (rail docs retries). The unit is a round: the step
        events one run of checks wrote, which is every step of one ship, or the triage runs that answer one patch's
        open questions, or one step event of any other kind. A round with a failure that counts is one attempt,
        however many of its steps failed, counted at the first of them. A ticket is stuck when a round fails the same
        way retry.budget times in a row; whatever the failures, retry.cap attempts at one step since it last passed
        are stuck too."""
        budget, cap = project.config["retry"]["budget"], project.config["retry"]["cap"]
        attempts, same, seen, consulted, since, failing = {}, {}, {}, {}, 0, None
        faults = {}      # step: [what failed, times in a row the same way, times in a row] for the machine's failures
        held = []        # the step events of the round being read
        row = [None]     # the step the last failed ship was counted at: the next ship repeats it or starts a new row

        def close():
            """The round is read to its end: count it."""
            nonlocal failing
            by_step = {}
            for e in held:
                by_step.setdefault(e.get("step"), []).append(e)
            for step, found in by_step.items():
                # The machine's failure, not the change's: a program the shell could not start, or a declared tool
                # out of reach. It spends no attempt; the same one twice in a row waits for a person.
                machine = [e for e in found if e.get("result") != "pass" and e.get("counted") is False
                           and family(step) in SHIP_STEPS and (e.get("status") == "could_not_run" or e.get("tools_down"))]
                failed = any(e.get("result") != "pass" and e.get("counted", True) for e in found)
                if machine:
                    what = [sorted(e["tools_down"]) if e.get("tools_down") else e.get("signature") or e.get("detail")
                            for e in machine]
                    was = faults.get(step) or [None, 0, 0]
                    faults[step] = [what, was[1] + 1 if was[0] == what else 1, was[2] + 1, machine[-1]]
                elif failed:
                    faults.pop(step, None)
                # A step with several events in a round, such as `checks` with one for each Check: line, passed
                # only when none of them failed: a line that passes beside one that fails is no pass of the step.
                if not failed and found[-1].get("result") == "pass":
                    attempts[step] = same[step] = 0
                    seen.pop(step, None)
                    consulted.pop(step, None)
                    if not machine:
                        faults.pop(step, None)
            counted = [e for e in held if e.get("result") != "pass" and e.get("counted", True)]
            if counted:
                # One attempt, at the first step that failed. It is the same failure again when the round before it
                # at that step had the same failures, all of them: a round that lost one of them is progress. Ships
                # share one row, so a ship that failed elsewhere in between ends it.
                step, sig = counted[0].get("step"), joined(e.get("signature") or "" for e in counted)
                shipped = bool(counted[0].get("ship")) and step != "triage"
                repeat = attempts.get(step) and seen.get(step) == sig and (not shipped or row[0] == step)
                same[step] = same.get(step, 0) + 1 if repeat else 1
                attempts[step] = attempts.get(step, 0) + 1
                seen[step] = sig
                if shipped:
                    row[0] = step
                if step in consulted:
                    consulted[step] += 1
                failing = step
            held.clear()

        accepted_at = amended_at = shipped_at = continued_at = -1
        fresh = -1       # where the budget and cap last started again: a person's act, or a diagnosis's remedy
        remedy = None    # the answer of the diagnosis of a stuck ticket, until what it leads to is done
        self.amend_reason = ""
        spent = {}  # what the ticket's runs reported they cost since a person last acted, by what ran
        current = None
        for i, e in enumerate(events):
            kind = e.get("event")
            if e.get("cost_usd") and kind in ("worked", "step", "consulted"):
                what = (f"worker {e.get('model') or '(model not reported)'}" if kind == "worked"
                        else "consult" if kind == "consulted" else e.get("step") or "?")
                spent[what] = spent.get(what, 0.0) + e["cost_usd"]
            if kind == "step" and e.get("status") in ("ran", "could_not_run"):
                if round_of(i, e) != current:
                    close()
                    current = round_of(i, e)
                held.append(e)
                continue
            if kind in ROUND_ENDS:
                close()
                current = None
            if kind == "answered" and e.get("type") == "stuck" and e.get("evidence_ok") is not False:
                remedy = e.get("answer")
            if (kind == "amended" and remedy == "contract") or (kind == "restarted" and e.get("type") == "stuck"):
                # What the diagnosis of a stuck ticket led to is done, the amended contract or the branch started
                # again: a fresh budget and a fresh cap, with no person. What the runs cost still counts.
                attempts, same, seen, consulted, remedy, fresh = {}, {}, {}, {}, None, i
                faults.clear()
            if kind == "continued" or (kind == "accepted" and e.get("by") == "person"):
                # A person's act gives a fresh budget and a fresh cap, whether it continues a wait or approves.
                attempts, same, seen, consulted, since = {}, {}, {}, {}, i
                fresh = i
                spent = {}
                faults.clear()
                if kind == "accepted":
                    accepted_at = i
                elif e.get("wait") != "BUDGET":  # going on past the budget is no approval of the merge
                    continued_at = i
            elif kind == "consulted" and e.get("trigger") == "retry_cap":
                consulted[e.get("step")] = 0  # the failures since consult advised
            elif kind == "accepted":
                accepted_at = i
            elif kind == "amended" and e.get("needs_approval"):
                amended_at = i
                self.amend_reason = e.get("reason", "")
            elif kind == "shipped":
                shipped_at = i
        close()
        self.fresh_at = fresh
        self.consults = sum(1 for e in events if e.get("event") == "consulted")
        pack = os.path.join(project.root, ".rail", "packs", "consult", "bin", "consult")
        can_consult = os.path.exists(pack) and self.consults < 3
        self.attempts, self.same = attempts, same
        # (the failed step's event, times in a row), or None. The cap bounds failures that each look new.
        self.machine_stuck = next(((x[3], x[2]) for x in faults.values() if x[1] >= 2 or x[2] >= cap), None)
        self.failing = failing if attempts.get(failing) else None  # the step the ticket is failing now, if any
        # Why each step waits for a person: the cap, the attempt after consult, or the budget with
        # no consult to ask.
        self.capped_why = {}
        for s, n in attempts.items():
            if n >= cap:
                self.capped_why[s] = "cap"
            elif consulted.get(s):
                self.capped_why[s] = "consulted"
            elif s not in consulted and same[s] >= budget and not can_consult:
                self.capped_why[s] = "same"
        self.capped = list(self.capped_why)
        self.advised = [s for s, n in consulted.items() if n == 0]  # consult advised, and no attempt followed yet
        self.consult_due = next((s for s, n in same.items() if n >= budget and s not in consulted and can_consult
                                 and s not in self.capped_why), None)
        runs = [e for e in events[since:] if e.get("event") == "step"
                and e.get("step") in ("review", "refuter", "triage")]
        # Two review or triage runs in a row with no verdict, timed out or with invalid output: neither counts
        # against the author. `stuck_run` names the step of the last one.
        self.stuck_review = len(runs) >= 2 and all(e.get("counted") is False for e in runs[-2:])
        self.stuck_run = runs[-1].get("step") if self.stuck_review else None
        self.spent_by = {what: round(usd, 4) for what, usd in spent.items()}
        self.spent = round(sum(spent.values()), 4)
        limit = project.config["worker"]["ticket_usd"]
        self.over_budget = bool(limit) and self.spent > limit
        self.amend_pending = amended_at > accepted_at
        self.merge_approved = continued_at > shipped_at >= 0
        # A person's note from `accept` goes into the agent's briefs until the next ship.
        notes = [(i, e) for i, e in enumerate(events) if e.get("note") and (
            e.get("event") == "continued" or (e.get("event") == "accepted" and e.get("by") == "person"))]
        self.person_note = notes[-1][1]["note"] if notes and notes[-1][0] > shipped_at else None

    @property
    def worktree(self):
        return self.t.worktree

    @property
    def rebasing(self):
        """The ticket's worktree is stopped in the middle of a rebase: only the agent there can end it."""
        return bool(self.t.rebasing)

    @property
    def cwd(self):
        return self.project.rel(self.t.worktree) if self.t.worktree else None

    @property
    def claimed_elsewhere(self):
        return bool(self.claimed) and self.claimed.get("session") != self.project.session

    @property
    def in_flight(self):
        """An agent is, or should be, at work on it. A shipped ticket waiting for CI or a merge has no work in
        flight: the engine moves it, from any session."""
        return self.state in ("implementing", "reviewing")

    @property
    def quiet_minutes(self):
        """Minutes since the last journal event the work on the ticket wrote: every engine move writes one and
        pushes it, and a session at work saves at least every claim.save_minutes. A person's answer is no such
        sign: the session that records a rail:go may be another one than the session that holds the claim."""
        times = [e.get("at", "") for e in list(self.t.events) + list(self.t.remote_events) if e.get("at") and not (
            e.get("event") == "continued" or (e.get("event") == "accepted" and e.get("by") == "person"))]
        return minutes_since(max(times)) if times else None

    @property
    def drafted_elsewhere(self):
        """Another session is writing this ticket's contract: it noted so less than claim.stale_minutes ago."""
        notes = sorted((e for e in list(self.t.events) + list(self.t.remote_events) if e.get("event") == "drafting"),
                       key=lambda e: e.get("at", ""))  # the remote's too: this clone's branch may be behind
        if self.state != "new" or not notes or notes[-1].get("session") == self.project.session:
            return False
        return minutes_since(notes[-1].get("at", "")) < self.project.config["claim"]["stale_minutes"]

    @property
    def taken_from_me(self):
        """Another session took this ticket over while this session's worktree for it is still here."""
        mine = any(e.get("event") == "claimed" and e.get("session") == self.project.session for e in self.t.events)
        return bool(self.worktree) and mine and self.claimed_elsewhere

    @property
    def held(self):
        """Another session's work in flight. Its claim holds while the ticket keeps moving: after
        claim.stale_minutes with no event, the session is taken to have ended (a cloud VM is reclaimed, a runner
        stops), and the next session to look resumes the ticket."""
        if not (self.claimed_elsewhere and self.in_flight):
            return False
        quiet = self.quiet_minutes
        return quiet is None or quiet < self.project.config["claim"]["stale_minutes"]

    @property
    def needs_review(self):
        from .review import needs_review
        if self._needs_review is None:
            self._needs_review = needs_review(self.project, self.tier, self.project.changed_files(self.t.ref))
        return self._needs_review

    @property
    def pr_open(self):
        return bool(self.pr) and self.pr.get("state") == "open"

    def _state(self):
        t, project = self.t, self.project
        # GitHub's list of pull requests carries merged_at, and no merged flag.
        merged_at = (self.pr or {}).get("merged_at") or ("9" if (self.pr or {}).get("merged") else None)
        ships = [e.get("at", "") for e in t.events if e.get("event") == "shipped"]
        if t.merged or (merged_at and ships and merged_at >= max(ships)):
            return "merged"
        # The ticket's own pull request was merged before the ticket shipped. The engine merges only what has
        # shipped, so a person merged the contract: that is their approval, and the work is still to do. A ticket
        # file that is on the base branch with no such pull request proves nothing: it may have come in with
        # another ticket's merge.
        self.contract_merged = not self.dropped_event and bool(merged_at)
        if self.dropped_event or (not t.name and not self.contract_merged):
            return "dropped"  # a dropped event, or the ID is all that is left: its branch is gone
        if self.pr and self.pr.get("state") == "closed" and not merged_at:
            return "dropped"  # the PR was closed without a merge
        if not self.accepted:
            return "new"
        if not self.claimed:
            return "accepted"

        self.patch_id = project.patch_id(t.ref)
        self.open_assumptions = self.ticket.open_assumptions()
        if self.worktree:
            self.dirty = gitx.dirty(self.worktree, exclude=[NON_PRODUCT[1]])
            copy = os.path.join(self.worktree, ticket_path(t.id))
            if os.path.exists(copy):  # the agent marks rows VERIFIED here before advance commits them
                with open(copy) as f:
                    self.open_assumptions = Ticket(f.read()).open_assumptions()
        steps = [e for e in t.events if e.get("event") == "step"]
        setups = [e for e in steps if family(e.get("step")) == "setup"]
        if setups and setups[-1].get("result") == "fail":
            self.setup_failed = setups[-1]
        # The last word on the current patch: a shipped event, a split offered, a ship step that failed, or a triage
        # answer that stops the change (a triage run with no answer is not the change's failure).
        # A branch the engine started again from the base has nothing of the old one's work: what was said of a patch
        # there says nothing of this one, even where the two are the same, such as no change at all.
        again = max((i for i, e in enumerate(t.events) if e.get("event") == "restarted"), default=-1)
        # While a question about the patch is still open, an answer that stops the change is no verdict yet: every
        # open question is answered before the change goes back, so that one brief holds every answer.
        from .triage import open_questions
        asking = bool(open_questions(t.events, self.patch_id))
        verdicts = [e for e in t.events[again + 1:] if e.get("patch_id") == self.patch_id and (
            e.get("event") in ("shipped", "split_offered") or (e.get("event") == "step" and e.get("result") == "fail"
                                                              and (family(e.get("step")) in SHIP_STEPS
                                                                   or (_stops(e) and not asking))))]
        if verdicts and verdicts[-1].get("event") == "shipped":
            self.shipped = verdicts[-1]
        elif verdicts and verdicts[-1].get("event") == "split_offered":
            self.split = verdicts[-1]
        elif verdicts:
            self.last_fail = verdicts[-1]
            # Every failure of the round the last one is in: the steps of the same ship that failed, or, after a
            # ship that passed, the triage answers that stopped the patch.
            tail = verdicts[max((i for i, e in enumerate(verdicts) if e.get("event") != "step"), default=-1) + 1:]
            mark = self.last_fail.get("ship")
            self.last_fails = [e for e in tail if (e.get("ship") == mark if mark else not e.get("ship"))]
        red = project.cache_read("red-base", "base")
        fixing = (self.ticket.get("external_id") or "").startswith("red-base#")
        if red and not fixing and red == gitx.rev(project.base_ref, project.root):
            self.red_base = red
        if self.dirty or not self.shipped:
            return "implementing"
        if self.pr_open:
            # The engine reads CI only once the ticket has shipped this patch, and only on the head it pushed.
            self.pr = self.forge.full(self.pr)
            tip = gitx.rev(t.ref, project.root)
            self.pushed = self.pr["head"]["sha"] == tip
            # GitHub shows a push on the pull request a moment after it took it: the branch is on the remote all the
            # same, and nothing is left to push.
            self.push_unseen = bool(not self.pushed and project.remote and t.branch and gitx.rev(
                f"refs/remotes/{project.remote}/{t.branch}", project.root) == tip)
            self.conflict = self.pr.get("mergeable_state") == "dirty"
            # GitHub takes a while to see a push: a branch that already holds the base's tip is not behind, whatever
            # the pull request still says. Without this the engine rebases it again and again in one command.
            self.behind = (self.pr.get("mergeable_state") == "behind" and not gitx.ok(
                ["merge-base", "--is-ancestor", gitx.rev(project.base_ref, project.root), tip], project.root))
            if self.pushed:
                self.ci, self.ci_failing = self.forge.checks(tip)
            if self.conflict or self.ci == "red":
                return "implementing"  # a red required check or a conflict with base returns the ticket
        # A question the engine raised about this patch comes before any review of it.
        from .triage import open_questions
        self.open_questions = open_questions(t.events, self.patch_id)
        if self.open_questions:
            return "reviewing"
        if self.needs_review and not self.ledger.complete(self.patch_id):
            return "reviewing"
        if project.remote and (self.behind or not (self.pr_open and self.pushed and self.ci == "green")):
            return "in-ci"  # also green and behind its base: GitHub refuses that merge, so it is rebased first
        return "merge-ready"


def _stops(e):
    """A `triage` step that failed because the answer stops the change."""
    return e.get("step") == "triage" and e.get("status") == "ran" and e.get("counted", True)


def after_name(entry):
    """How a brief names an `after` entry: ticket 12, or issue #12."""
    m = ISSUE.fullmatch(entry)
    return f"issue #{m.group(1)}" if m else f"ticket {entry}"


def after_errors(tickets, after, nn=None, external=""):
    """What is wrong with a ticket's `after`: an entry that names no ticket, and an order that comes back round to
    the ticket. `tickets` is project.tickets(); `nn` the ticket's own id, None for one not filed yet, which no other
    ticket can name. An entry github#N names an issue: GitHub said it exists, so it is not looked up, and it stands
    for the tickets made from that issue."""
    errors = []
    for a in after:
        if ISSUE.fullmatch(a):
            if a == external:
                errors.append(f"after names {a}, the issue this ticket comes from")
        elif not a.isdigit():
            errors.append(f"after names '{a}': write a ticket's id, such as \"12\", or github#N for a GitHub issue")
        elif a not in tickets:
            errors.append(f"after names ticket {a}, and there is no ticket {a}")
    if not nn or errors:
        return errors
    by_issue = {}
    for k, t in tickets.items():
        ext = (t.ticket.get("external_id") or "") if t.ticket and not t.ticket.errors else ""
        if ISSUE.fullmatch(ext):
            by_issue.setdefault(ext, []).append(k)

    def waits_for(k, own):
        names = own if k == nn else (tickets[k].ticket.after if k in tickets and tickets[k].ticket
                                     and not tickets[k].ticket.errors else [])
        found = []
        for a in names:
            found += by_issue.get(a, []) if ISSUE.fullmatch(a) else [a]
        return found

    # A walk from the ticket along `after`: reaching the ticket again is a circle, which no merge would ever end.
    seen, path = set(), []

    def walk(k):
        for nxt in waits_for(k, after):
            if nxt == nn:
                return [*path, k, nn]
            if nxt in seen:
                continue
            seen.add(nxt)
            path.append(k)
            found = walk(nxt)
            path.pop()
            if found:
                return found
        return None

    circle = walk(nn)
    if circle:
        errors.append("after makes a circle that no merge ends: " + ", ".join(
            f"ticket {a} waits for ticket {b}" for a, b in zip(circle, circle[1:])))
    return errors


def _after_state(project, facts, by_issue, f, entry):
    """Where an `after` entry stands: merged (its work is in), dropped, or open. An issue's work is in once each of
    its tickets merged or was dropped and one merged, or, with no ticket, once the issue is closed. With GitHub out
    of reach an issue with no ticket stays open."""
    if not ISSUE.fullmatch(entry):
        other = facts.get(entry)
        return other.state if other and other.state in ("merged", "dropped") else "open"
    own = (f.ticket.get("external_id") or "") if f.ticket else ""
    parts = [o for o in by_issue.get(entry, []) if o.id != f.id and entry != own]
    if parts:
        if any(o.state not in ("merged", "dropped") for o in parts):
            return "open"
        return "merged" if any(o.state == "merged" for o in parts) else "dropped"
    forge = getattr(project, "forge", None)
    state = forge.issue_state(int(ISSUE.fullmatch(entry).group(1))) if forge is not None and forge.ok else None
    return "merged" if state == "closed" else "open"


def _merged_ids(facts, by_issue, entry):
    return [o.id for o in (by_issue.get(entry, []) if ISSUE.fullmatch(entry) else [facts.get(entry)])
            if o is not None and o.state == "merged"]


def derive(project, tickets):
    """Facts for every ticket, with the cross-ticket facts: `after`, scope overlap, and the open tickets a contract
    writer is shown. `after` holds a ticket in flight too: an amend or a diagnosis can name a ticket that has not
    merged yet, and the work then waits for it."""
    facts = {nn: Facts(project, t) for nn, t in tickets.items()}
    # In flight until it merges: a ticket in review or CI still conflicts with one that starts on the same paths.
    implementing = [f for f in facts.values() if f.state in OPEN]
    by_issue = {}
    for f in facts.values():
        ext = (f.ticket.get("external_id") or "") if f.ticket else ""
        if ISSUE.fullmatch(ext):
            by_issue.setdefault(ext, []).append(f)
    for f in facts.values():
        if f.state == "new" and f.lint_errors:
            f.open_tickets = [o for o in facts.values() if o.id != f.id and o.ticket
                              and o.state not in ("merged", "dropped")]
        if f.state not in ("accepted", *OPEN) or not f.ticket:
            continue
        states = {a: _after_state(project, facts, by_issue, f, a) for a in f.ticket.after}
        f.after_open = [a for a, s in states.items() if s != "merged"]
        f.after_dropped = [a for a, s in states.items() if s == "dropped"]
        if f.state == "accepted":
            f.overlaps = [o.id for o in implementing if o.ticket and any(
                globs_overlap(a, b) for a in f.ticket.scope for b in o.ticket.scope)]
        elif not f.after_open and f.t.ref:
            # A ticket it comes after merged once this one's branch had left the base: the work goes on on top of it.
            tip = gitx.rev(f.t.ref, project.root)
            f.after_unbased = [nn for a, s in states.items() if s == "merged" for nn in _merged_ids(facts, by_issue, a)
                               if facts[nn].t.merged and tip and not gitx.ok(
                                   ["merge-base", "--is-ancestor", facts[nn].t.merged, tip], project.root)]
    return facts
