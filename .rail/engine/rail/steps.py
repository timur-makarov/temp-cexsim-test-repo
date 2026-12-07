"""The steps the engine runs: claim and setup, ship, the local merge and the PR description."""

import contextlib
import hashlib
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import config as configmod, counted, doclint, flakes, gitx, rules, tools
from .project import PRODUCT_SPEC, event, ticket_path
from .state import raised_tier
from .ticket import Ticket, lint, rank
from .util import (NOT_COUNTED, could_not_run, family, match_any, minutes_since, not_run_help,
                   run_shell, tail, tried_help)

# A step's status: it ran and passed or failed, or the shell could not start its command (could_not_run, a failure
# that checked nothing). A ship step that could not run counts as no attempt: twice in a row it waits for a person.
TRIED = ("ran", "could_not_run")
REVIEW_STEPS = ("review", "refuter")  # every failed run at one of these is the same failure: plain count


def signature(step, output):
    """The step and a hash of its failure's output, normalised so that the same failure gives the same signature
    across runs: what changes from run to run (numbers, hashes, paths, temp folders) and spacing are left out."""
    text = "" if step in REVIEW_STEPS else normalise(tail(output))
    return f"{step}:{hashlib.sha256(text.encode()).hexdigest()[:12]}"


def normalise(text):
    """Output with what changes from run to run (numbers, hashes, paths, temp folders) and spacing left out."""
    text = text.lower()
    text = re.sub(r"(?<![\w.~-])/[^\s:'\"(),]+", "<path>", text)  # absolute paths, temp folders among them
    text = re.sub(r"\btmp[\w.-]*", "<tmp>", text)                   # temp names: tmpab12_cd, tmp.x8Q2
    text = re.sub(r"\b(?:0x[0-9a-f]+|(?=[a-f]*\d)[0-9a-f]{7,})\b", "<hex>", text)  # commits, ids, addresses
    text = re.sub(r"\d+", "<n>", text)
    return re.sub(r"\s+", " ", text).strip()


class Run:
    """The receipt of one command: the steps it ran, their events, and the first failure."""

    def __init__(self, project, t):
        self.project, self.t = project, t
        self.steps, self.events = [], []
        self.files = {}      # journal files to commit with the events: the review runs, the advice
        self.failure = None  # (step, output)
        self.rebased = False
        self.size = None
        self.fixed = []      # the files the fix step changed and committed

    def record(self, step, passed, patch_id=None, detail=None, duration_ms=None, output="", status="ran",
               counted=True, cost_usd=None, signed=None, tokens=None, **more):
        """`signed`: the text a failure's signature is made of, where the output holds words that change from run to
        run. `tokens`: what a model run used (util.tokens_of). `more`: other fields of the step's event."""
        receipt = {"step": step, "status": status}
        if status in TRIED:
            receipt["result"] = "pass" if passed else "fail"
            fields = {"step": step, "status": status, "result": receipt["result"]}
            if patch_id is not None:
                fields["patch_id"] = patch_id
            if not counted:
                fields["counted"] = False
            if detail:
                fields["detail"] = detail
            if duration_ms is not None:
                fields["duration_ms"] = duration_ms
            if cost_usd is not None:
                fields["cost_usd"] = cost_usd
            if tokens:
                fields["tokens"] = tokens
            if not passed:
                fields["signature"] = signature(step, signed or output or detail or "")
            self.events.append(event(self.t.id, "step", **fields, **more))
        if detail:
            receipt["detail"] = detail
        # What a runner's log keeps of a step: `rail ci` writes no journal, so its receipts say what each step took,
        # how many tests ran and which sensors.
        if duration_ms is not None:
            receipt["duration_ms"] = duration_ms
        for key in ("tests", "sensors"):
            if more.get(key):
                receipt[key] = more[key]
        self.steps.append(receipt)
        if status in TRIED and not passed and not self.failure:
            self.failure = (step, output or detail or "")
        return passed

    def not_run(self, *names):
        for name in names:
            if name == "sensors" and not self.project.config["sensors"]:
                continue  # a project with no sensor has no such step
            if name == "product" and not self.project.config["surfaces"]:
                continue  # nor has a project with no surface
            if name == "dependencies" and not getattr(self, "new_dependencies", None):
                continue  # nor has a change that adds no dependency
            self.steps.append({"step": name, "status": "not_run"})

    @property
    def ok(self):
        return self.failure is None


def reach_base(project, run, ref="HEAD"):
    """Before the checks in a clone Rail did not make, a CI runner's: the base branch and the history that joins it
    to `ref`. Every check compares the change with the base, and without that history `git diff BASE...HEAD` stops,
    while a tool handed a range it cannot read may scan nothing and pass (gitleaks 8.30.1 does). A shallow clone
    lacks it, as actions/checkout makes one with any fetch-depth but 0, so it is fetched from the remote. Records the
    step `base` when it fetched or could not; returns whether the checks can run."""
    def joined():
        return gitx.ok(["merge-base", project.base_ref, ref], project.root)

    if joined():
        return True
    shallow = gitx.out(["rev-parse", "--is-shallow-repository"], project.root) == "true"
    if project.remote:
        spec = f"+refs/heads/{project.base}:refs/remotes/{project.remote}/{project.base}"
        gitx.git(["fetch", "--quiet", *(["--unshallow"] if shallow else []), project.remote, spec], project.root,
                 check=False)
        if joined():
            return run.record("base", True, None, f"fetched {project.base}" + (" and the history this shallow clone"
                                                                                " lacked" if shallow else ""))
    lacks = (f"{project.base} and the change share no commit in this clone"
             + (", which is shallow" if shallow else "")
             + (f", and fetching them from {project.remote} failed" if project.remote else ", which has no remote"))
    return run.record("base", False, None, f"could not run ({lacks})", status="could_not_run",
                      output=f"Every check compares the change with {project.base}, and {lacks}. Nothing was checked:"
                             " compared with nothing the change touches no file, and a secret scan reads no commit."
                             " Check out the whole history (fetch-depth: 0 on actions/checkout, as"
                             " .github/workflows/rail.yml has it) and let the runner fetch from the remote.")


def keep_alive(project, t):
    """Before a long command inside advance: when the ticket's last pushed event is older than claim.save_minutes,
    push one. Another session reads a ticket with no event for claim.stale_minutes as abandoned."""
    if not getattr(t, "branch", None) or not getattr(t, "events", None):
        return
    quiet = minutes_since(t.events[-1].get("at"))
    if quiet is not None and quiet >= project.config["claim"]["save_minutes"]:
        project.append_events(t, [event(t.id, "saved", via="advance", files=0)], "still at work [skip ci]")


def run_command(project, cwd, nn, step, command, run, patch_id=None, label=None, again=False):
    """Run one configured command in `cwd` and record it. With `again`, a command that fails is run once more at
    once: when that passes, the step still fails, and a `flake` event and the brief say that it did both on the same
    code. A race the change brought in looks exactly like a flake, so the second run proves nothing about the change."""
    keep_alive(project, run.t)
    env = {"RAIL_TICKET": nn, "RAIL_BASE": project.base_ref}
    code, output, ms = run_shell(command, cwd, env, configmod.timeout(project.config, step))
    missing = could_not_run(code)
    status = missing or ("timeout" if code is None else f"exit {code}")
    detail = (f"{label}: {status}" if code != 0 else label) if label else status
    shown = f"$ {command}\n{tail(output)}"
    if again and code != 0 and not missing:
        keep_alive(project, run.t)
        second, _, _ = run_shell(command, cwd, env, configmod.timeout(project.config, step))
        if second == 0:
            run.events.append(event(nn, "flake", step=step, command=command, patch_id=patch_id,
                                    codes=["timeout" if code is None else code, 0]))
            shown += f"\n\n{flakes.TOLD}"
    more = {}
    if code == 0 and family(step) == "verify":
        # "It passed" is true of a run that collected no test: the runner's own count is read (rail docs languages).
        tests = counted.counts(output)
        if tests:
            more["tests"] = tests
        if counted.none_ran(tests):
            return run.record(step, False, patch_id, "no test ran", ms, output=f"{shown}\n\n{counted.none_ran(tests)}",
                              signed="no test ran", **more)
    return run.record(step, code == 0, patch_id, detail, ms, output=shown,
                      status="could_not_run" if missing else "ran", **more)


# --- claim -----------------------------------------------------------------------


def make_worktree(project, t):
    """Check the ticket branch out in .claude/worktrees/NN and copy the files .worktreeinclude lists."""
    path = project.worktree_path(t.id)
    gitx.git(["worktree", "prune"], project.root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    gitx.git(["worktree", "add", "--quiet", path, t.branch], project.root)
    t.worktree = path
    copy_includes(project, path)


def copy_includes(project, path):
    """Copy the local files .worktreeinclude lists (such as .env) into a worktree."""
    include = os.path.join(project.root, ".worktreeinclude")
    if os.path.exists(include):
        with open(include) as f:
            patterns = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        for pattern in patterns:
            for src in Path(project.root).glob(pattern):
                if src.is_file():
                    dest = os.path.join(path, os.path.relpath(src, project.root))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy2(src, dest)


def reached(project, ref, files):
    """The projects of the branch a change of these files reaches, a project before the projects that use it (rail
    docs languages). They are derived now, from the base branch's tree and from the branch's."""
    from . import layout
    branch = project.layout(ref)
    base = project.layout(project.base_ref) if gitx.rev(project.base_ref, project.root) else branch
    return [branch.by_name[name] for name in layout.reach(branch, base, files)]


def in_scope(project, ref, scope):
    """The projects a ticket's scope_paths reach: those the files of the branch that the scope names reach."""
    return reached(project, ref, [p for p in project.layout(ref).tree.files if match_any(scope, p)])


def folder_of(cwd, p):
    """Where a project's commands run: its folder, or the repository's root for one an entry declares."""
    return os.path.join(cwd, p["folder"]) if p["folder"] else cwd


def _set_up(cwd):
    """(the file that says which projects were set up in this checkout, what it holds): {project: its setup
    command}. It is in the checkout's own git folder, so it goes when the worktree does."""
    import json
    path = os.path.join(gitx.out(["rev-parse", "--absolute-git-dir"], cwd), "rail-setup.json")
    try:
        with open(path) as f:
            return path, json.load(f)
    except (OSError, ValueError):
        return path, {}


def setup_projects(project, nn, cwd, projects, run):
    """`setup` for each of these projects that this checkout has not set up yet, each its own step `setup:NAME` in
    the project's folder. False when one failed."""
    import json
    path, done = _set_up(cwd)
    for p in projects:
        if not p["setup"] or done.get(p["name"]) == p["setup"]:
            continue
        if not run_command(project, folder_of(cwd, p), nn, f"setup:{p['name']}", p["setup"], run):
            return False
        done[p["name"]] = p["setup"]
        with open(path, "w") as f:
            json.dump(done, f)
    return True


def install_tools(project, ref, run):
    """Before commands run on a tree: install each listed tool they name and this machine lacks (rail docs
    languages). It is a receipt and no step of the ticket's: a tool that could not be installed shows as the check
    that could not run for the lack of it. Returns whether nothing is missing now."""
    from . import toolbox
    began = time.monotonic()
    try:
        done, failed = toolbox.ensure(project, ref, project.config["commands"]["timeout_secs"])
    except Exception as e:  # a list that can't be read, a tree that can't be derived: the checks say what is missing
        done, failed = [], [("the tools", str(e))]
    if done:
        run.steps.append({"step": "tools", "status": "ran", "result": "pass",
                          "detail": f"installed {toolbox.versioned(done)} into {toolbox.bin_dir()}",
                          "duration_ms": int((time.monotonic() - began) * 1000)})
    if failed:
        run.steps.append({"step": "tools", "status": "unavailable",
                          "detail": "; ".join(f"{name}: {tail(output, 3)}" for name, output in failed)})
    return not failed


FIX_FILES = 200  # the files one run of a fix command is given: a command line has a longest length


def fixed_said(files):
    """What a brief says of the files the fix step changed."""
    return (f"Rail's fix step ran the formatter and the safe fixes on the files you changed, and committed what they"
            f" changed: {', '.join(files)}. Read a file again before you edit it.")


def fix(project, t, run, message):
    """Before the checks: each fix step of the projects that own the files a change touches (rail docs languages),
    in the project's folder, on those of the files that still exist and match the step's `files`. A step with no
    {files} in it runs as it is. What the steps changed in a file of the change is committed as a commit of its own;
    what they changed anywhere else is put back, so a fix never widens a change. A step that fails changes nothing
    here: the checks that follow say what is wrong. Returns the files committed. A project this checkout has not set
    up is set up first, and a setup that fails is the run's failure."""
    import fnmatch
    import posixpath
    import shlex
    from . import sensors
    ref, wt = t.ref, t.worktree
    changed = [path for path in project.changed_files(ref) if os.path.isfile(os.path.join(wt, path))]
    tree = project.layout(ref)
    todo = []
    for p in tree.projects:
        mine = [path for path in changed if p["fix"] and p in tree.owners(path)]
        steps_ = [(step, [path for path in mine
                          if any(fnmatch.fnmatchcase(posixpath.basename(path), glob) for glob in step["files"])])
                  for step in p["fix"]]
        if any(files for _, files in steps_):
            todo.append((p, [(step, files) for step, files in steps_ if files]))
    if not todo:
        return []
    before = set(gitx.dirty(wt, exclude=[".rail/journal"]))
    env = {"RAIL_TICKET": t.id, "RAIL_BASE": project.base_ref, "RAIL_ENGINE": sensors.ENGINE}
    odd = []
    for p, steps_ in todo:
        if not setup_projects(project, t.id, wt, [p], run):
            break
        for step, files in steps_:
            here = [posixpath.relpath(path, p["folder"] or ".") for path in files]
            groups = [here[i:i + FIX_FILES] for i in range(0, len(here), FIX_FILES)] if "{files}" in step["run"] \
                else [[]]
            for group in groups:
                command = step["run"].replace("{files}", " ".join(shlex.quote(path) for path in group))
                code, output, _ = run_shell(command, folder_of(wt, p), env, configmod.timeout(project.config, "fix"))
                if code != 0:
                    said = "ran out of time" if code is None else f"exited {code}: {tail(output, 3)}"
                    odd.append(f"{step['run'].split(' {files}')[0]} in {p['name']} {said}")
    after = [path for path in gitx.dirty(wt, exclude=[".rail/journal"]) if path not in before]
    stray = [path for path in after if path not in changed]
    if stray:  # a formatter that takes a whole package, or a fix that reached a file the change did not touch
        tracked = set(gitx.git(["ls-files", "--cached", "-z", "--", *gitx.literal(stray)], wt).stdout.split("\0"))
        if tracked & set(stray):
            gitx.git(["checkout", "--quiet", "HEAD", "--", *gitx.literal(sorted(tracked & set(stray)))], wt)
        for path in set(stray) - tracked:
            try:
                os.remove(os.path.join(wt, path))
            except OSError:
                pass
    kept = gitx.stage(wt, [path for path in after if path in changed])
    if kept:
        gitx.git(["commit", "--quiet", "-m", message, "--", *gitx.literal(kept)], wt)
    if kept or odd:
        run.steps.append({"step": "fix", "status": "ran", "result": "pass", "detail": "; ".join(
            ([f"changed and committed {', '.join(kept)}"] if kept else []) + odd)})
    return kept


def setup(project, t, run, cwd=None):
    """At a claim: setup for the projects the ticket's scope reaches, then [commands] setup, which holds what
    belongs to the whole repository. A project the change first reaches at ship is set up then."""
    wt = cwd or t.worktree
    install_tools(project, t.ref, run)
    scope = t.ticket.scope if getattr(t, "ticket", None) else []
    if not setup_projects(project, t.id, wt, in_scope(project, t.ref, scope) if scope else [], run):
        return False
    command = project.config["commands"]["setup"]
    if not command:
        if not any(family(s["step"]) == "setup" for s in run.steps):
            run.not_run("setup")
        return True
    return run_command(project, wt, t.id, "setup", command, run)


def base_checks(project, t):
    """Run each Check: line once in a freshly claimed ticket's worktree, which is still the base branch, and return
    the base_checks event: per check, red, green, could_not_run or timed_out. A check already green on the base
    can't show that the work was done. It is a recorded fact, never a gate: no step, no attempt, no state. None when
    it is switched off, already recorded, the ticket has no checks yet, or something went wrong."""
    commands = t.ticket.checks() if t.ticket else []
    if not commands or not project.config["commands"]["base_checks"] or t.last("base_checks"):
        return None
    head = gitx.rev(t.ref, project.root)
    try:
        return event(t.id, "base_checks", base=gitx.rev(project.base_ref, project.root)[:12],
                     checks=run_checks(project, commands, t.worktree, t.id))
    except Exception:
        return None  # a fact the engine couldn't gather; the claim goes on without it
    finally:
        # Checks may write files: the worktree goes back to what it was, as after a review.
        gitx.git(["reset", "--quiet", "--hard", head], t.worktree, check=False)
        gitx.git(["clean", "-fdq"], t.worktree, check=False)


def run_checks(project, commands, cwd, nn):
    """Run each check once in `cwd`: per check, red, green, could_not_run or timed_out."""
    timeout = project.config["commands"]["timeout_secs"]
    results = []
    for command in commands:
        code, _, _ = run_shell(command, cwd, {"RAIL_TICKET": nn, "RAIL_BASE": project.base_ref}, timeout)
        result = "timed_out" if code is None else "could_not_run" if could_not_run(code) else "green" if code == 0 else "red"
        results.append({"command": command, "result": result})
    return results


def test_changes(project, ref):
    """What the change does to files matching [tests] paths, and to REVIEW.md files, which are what checks it:
    [(status, the path the base has it under or None, the path the change has it under or None)], with status M
    (edited), A (new), D (deleted) or R (renamed). `git diff --name-only` lists only a renamed file's new path, so
    this reads the status rows. [] when nothing of the kind changed."""
    globs = project.config["tests"]["paths"]
    rows = gitx.out(["diff", "--name-status", "-M", f"{project.base_ref}...{ref}", *PRODUCT_SPEC], project.root)
    found = []
    for row in rows.splitlines():
        status, *paths = row.split("\t")
        kind = {"T": "M", "C": "A"}.get(status[:1], status[:1])
        old, new = (None if kind == "A" else paths[0]), (None if kind == "D" else paths[-1])
        if any(path and (match_any(globs, path) or os.path.basename(path) == "REVIEW.md") for path in (old, new)):
            found.append((kind, old, new))
    return found


def base_test_files(project, ref):
    """The test files the base has that the change edits, deletes or renames, by the path the base has them under:
    the files whose base version still says what the code did before the change. A file the change adds is the
    author's own and is left out. A renamed file counts under its old path, wherever it went."""
    globs = project.config["tests"]["paths"]
    return [old for kind, old, _ in test_changes(project, ref) if old and match_any(globs, old)] if globs else []


@contextlib.contextmanager
def swapped(env):
    """The environment of commands that run in a worktree where some files were swapped for another commit's.
    Python keeps a compiled file for as long as its source has the same size and the same second of change, so a
    file swapped for one of the same size within a second would run as the other: `a - b` as `a + b`. These runs
    keep their compiled files in a folder of their own, and leave none behind for the runs that follow."""
    with tempfile.TemporaryDirectory(prefix="rail-swapped-") as held:
        yield dict(env, PYTHONPYCACHEPREFIX=held)


def base_tests(project, t, ticket, ref, patch_id):
    """Run verify and each Check: line once more with the base's version of the test files the change edits, and
    return the base_tests event: per command, green, red, could_not_run or timed_out, with the output's tail of a red
    one. The Check: lines are frozen at acceptance, and the test files they run are not: a command that passed with
    the edited tests and fails with the old ones is a fact the triage step asks about (rail docs triage). It runs
    after a ship's steps have passed, once for a patch, and fails no step by itself. None when [tests] paths is
    empty, the change edits no test file of the base, the patch already has its event, or something went wrong."""
    if any(e.get("event") == "base_tests" and e.get("patch_id") == patch_id for e in t.events):
        return None
    files = base_test_files(project, ref)
    if not files:
        return None
    keep_alive(project, t)  # it may commit an event: before the head the worktree is put back to is read
    wt, env = t.worktree, {"RAIL_TICKET": t.id, "RAIL_BASE": project.base_ref}
    head, base = gitx.rev(ref, project.root), gitx.rev(project.base_ref, project.root)
    verify = project.config["commands"]["verify"]
    limit = configmod.timeout(project.config, "verify")
    commands = [(f"verify:{p['name']}", p["verify"], limit, folder_of(wt, p))
                for p in reached(project, ref, project.changed_files(ref)) if p["verify"]] \
        + ([("verify", verify, limit, wt)] if verify else []) \
        + [("checks", command, project.config["commands"]["timeout_secs"], wt) for command in ticket.checks()]
    try:
        gitx.git(["checkout", "--quiet", base, "--", *files], wt)
        results = []
        with swapped(env) as apart:
            for step, command, timeout, where in commands:
                code, output, _ = run_shell(command, where, apart, timeout)
                result = "timed_out" if code is None else "could_not_run" if could_not_run(code) else \
                    "green" if code == 0 else "red"
                results.append({"step": step, "command": command, "result": result,
                                **({"output": tail(output, 40)} if result == "red" else {})})
        return event(t.id, "base_tests", patch_id=patch_id, base=base[:12], files=files, commands=results)
    except Exception:
        return None  # a fact the engine couldn't gather: the ship goes on without it
    finally:
        # The worktree goes back to the change, as after base_checks: ignored files such as installed dependencies stay.
        gitx.git(["reset", "--quiet", "--hard", head], wt, check=False)
        gitx.git(["clean", "-fdq"], wt, check=False)


def new_test_files(project, ref):
    """What the new_tests fact works on: (the files matching [tests] paths that the change adds or edits, the status
    rows of the other files it touches). A rename counts as a file taken away and a file added."""
    globs = project.config["tests"]["paths"]
    rows = gitx.out(["diff", "--name-status", "--no-renames", f"{project.base_ref}...{ref}", *PRODUCT_SPEC], project.root)
    tests, others = [], []
    for row in rows.splitlines():
        status, path = row.split("\t")[0][:1], row.split("\t")[-1]
        if globs and match_any(globs, path):
            if status != "D":
                tests.append(path)
        elif os.path.basename(path) != "REVIEW.md":
            others.append((status, path))
    return tests, others


def new_tests(project, t, ticket, ref, patch_id):
    """Run each Check: line and verify once more with the change's tests and the base's version of every other file
    the change touches, and return the new_tests event: per command, green, red, could_not_run or timed_out. A test
    the change adds shows that the work was done only when it fails without the work: when every command passes on
    the base's code, the triage step is asked (rail docs triage). The Check: lines run first and the run ends at the
    first command that does not pass, since one is enough. It runs after a ship's steps have passed, once for a
    patch, and fails no step by itself. None when the change adds or edits no file under [tests] paths, touches
    nothing else, is a revert, already has its event, or something went wrong."""
    if any(e.get("event") == "new_tests" and e.get("patch_id") == patch_id for e in t.events):
        return None
    if ticket.get("kind") == "revert":
        return None  # its change is another ticket's change taken out again, tests included
    tests, others = new_test_files(project, ref)
    if not tests or not others:
        return None
    keep_alive(project, t)  # it may commit an event: before the head the worktree is put back to is read
    wt, env = t.worktree, {"RAIL_TICKET": t.id, "RAIL_BASE": project.base_ref}
    head, base = gitx.rev(ref, project.root), gitx.rev(project.base_ref, project.root)
    verify = project.config["commands"]["verify"]
    limit = configmod.timeout(project.config, "verify")
    commands = [("checks", command, project.config["commands"]["timeout_secs"], wt) for command in ticket.checks()] \
        + [(f"verify:{p['name']}", p["verify"], limit, folder_of(wt, p))
           for p in reached(project, ref, project.changed_files(ref)) if p["verify"]] \
        + ([("verify", verify, limit, wt)] if verify else [])
    if not commands:
        return None
    try:
        had = [path for status, path in others if status != "A"]
        for at in range(0, len(had), 200):
            gitx.git(["checkout", "--quiet", base, "--", *had[at:at + 200]], wt)
        for status, path in others:
            if status == "A" and os.path.lexists(os.path.join(wt, path)):
                os.remove(os.path.join(wt, path))
        results = []
        with swapped(env) as apart:
            for step, command, timeout, where in commands:
                if not os.path.isdir(where):
                    continue  # a project the change adds: the base has no such folder
                code, output, _ = run_shell(command, where, apart, timeout)
                result = "timed_out" if code is None else "could_not_run" if could_not_run(code) else \
                    "green" if code == 0 else "red"
                results.append({"step": step, "command": command, "result": result,
                                **({"output": tail(output, 15)} if result == "red" else {})})
                if result != "green":
                    break
        return event(t.id, "new_tests", patch_id=patch_id, base=base[:12], tests=tests,
                     put_back=[path for _, path in others], commands=results)
    except Exception:
        return None  # a fact the engine couldn't gather: the ship goes on without it
    finally:
        gitx.git(["reset", "--quiet", "--hard", head], wt, check=False)
        gitx.git(["clean", "-fdq"], wt, check=False)


def base_counts(project, t, ref, patch_id, run):
    """Count the base branch's tests on this machine, and return the base_counts event: for each verify step of this
    ship that ran fewer tests than the base branch's journal last recorded for it, or that the journal holds no count
    of (a project's first tickets), what the same command runs on the base branch's code here, in a scratch worktree
    after the project's setup. The journal's count may come from another machine, which has a service or a tool this
    one lacks; the count taken here is a fact about the change (rail docs triage). It runs once for a patch, and
    only for such a step, since it costs a setup and a test run. None when there is no such step, the patch
    already has its event, or something went wrong."""
    if any(e.get("event") == "base_counts" and e.get("patch_id") == patch_id for e in t.events):
        return None
    fell = {}
    for e in run.events:
        if e.get("event") == "step" and e.get("result") == "pass" and isinstance(e.get("tests"), dict):
            before = counted.on_base(project, e["step"])
            if not before or e["tests"]["ran"] < before["ran"]:
                fell[e["step"]] = before
    if not fell:
        return None
    keep_alive(project, t)
    base = gitx.rev(project.base_ref, project.root)
    layout = project.layout(project.base_ref)
    try:
        here, set_up = {}, set()
        with scratch(project, base) as path:
            env = {"RAIL_TICKET": "", "RAIL_BASE": project.base_ref}
            for step in fell:
                setup, verify, folder = project.config["commands"]["setup"], project.config["commands"]["verify"], ""
                if step != "verify":
                    p = layout.by_name.get(step.split(":", 1)[1])
                    if not p or not p["verify"]:
                        continue  # a project the base does not have
                    setup, verify, folder = p["setup"], p["verify"], p["folder"] or ""
                where = os.path.join(path, folder) if folder else path
                if setup and (setup, where) not in set_up:
                    set_up.add((setup, where))
                    run_shell(setup, where, env, configmod.timeout(project.config, "setup"))
                code, output, _ = run_shell(verify, where, env, configmod.timeout(project.config, "verify"))
                tests = counted.counts(output) if code == 0 else None
                if tests:
                    here[step] = tests
        return event(t.id, "base_counts", patch_id=patch_id, base=base[:12], steps=here,
                     journal={step: {"ran": b["ran"], "skipped": b["skipped"], "ticket": b["ticket"]}
                              for step, b in fell.items() if b})
    except Exception:
        return None  # a fact the engine couldn't gather: the ship goes on without it


@contextlib.contextmanager
def scratch(project, commit):
    """A throwaway worktree at `commit`, detached, with the files .worktreeinclude lists. Removed afterwards."""
    path = tempfile.mkdtemp(prefix="rail-scratch-")
    gitx.git(["worktree", "add", "--quiet", "--detach", path, commit], project.root)
    try:
        copy_includes(project, path)
        yield path
    finally:
        gitx.git(["worktree", "remove", "--force", path], project.root, check=False)
        shutil.rmtree(path, ignore_errors=True)


# --- ship and CI -------------------------------------------------------------------

CHECKS = ["ticket-lint", "assumptions", "scope", "rules", "migration", "size", "doc-lint", "dependencies", "verify",
          "checks", "sensors", "product"]


def _stop(run, step):
    run.not_run(*CHECKS[CHECKS.index(step) + 1:])
    return None


def check(project, nn, ticket, ref, cwd, tier, run, patch_id, accepted=None, offer=False, again=False, drive=True):
    """The checks ship and CI share, in order, stopping at the first failure.

    Returns the tier the change needs (it may rise), or None when a check failed or, with `offer`, when an AUTO change
    over [size] cap is offered a split (a split_offered event, and no failure). Without `drive` the product is not
    started: the checks end after the sensors.
    """
    # The dependencies the change adds to a manifest are looked up before verify, which may install them (rail docs
    # kinds). A revert puts back what its ticket took out, which was there before. CI has looked them up already,
    # before its setup.
    from . import newdeps
    looked_up = getattr(run, "looked_up", False)
    if not looked_up:
        run.new_dependencies = newdeps.added(project, ref) if project.config["dependencies"]["lookup"] \
            and ticket.get("kind") != "revert" else []

    errors = lint(ticket, expect_id=nn)
    if accepted and not errors:
        # The contract and tier freeze at acceptance: only `rail amend` changes them.
        if ticket.contract_hash() != accepted.get("contract"):
            errors.append(f"the contract (Done Contract and scope_paths) differs from the accepted one; change it with"
                          f" rail amend {nn} \"why\"")
        if rank(ticket.tier) < rank(accepted.get("tier")):
            errors.append(f"the tier is {ticket.tier}, below the accepted {accepted.get('tier')}; tiers only go up")
    if not run.record("ticket-lint", not errors, patch_id, "; ".join(errors) or None, output="\n".join(errors)):
        return _stop(run, "ticket-lint")

    open_rows = ticket.open_assumptions()
    if not run.record("assumptions", not open_rows, patch_id, f"{len(open_rows)} open" if open_rows else None,
                      output="Open ASSUMED rows:\n" + "\n".join(f"- {r}" for r in open_rows)):
        return _stop(run, "assumptions")

    changed = project.changed_files(ref)
    # A line in .gitleaksignore answers the secret scan's false finding in any ticket, and raises a question of its
    # own (rail docs triage), so the file is in every ticket's scope.
    from .triage import IGNORED
    outside = [p for p in changed + project.other_tickets(ref, nn) if not match_any(ticket.scope, p) and p != IGNORED]
    if not run.record("scope", not outside, patch_id, f"outside scope: {', '.join(outside)}" if outside else None,
                      output=f"These files are outside scope_paths ({', '.join(ticket.scope)}):\n" + "\n".join(outside)):
        return _stop(run, "scope")

    broken = rules.violations(project, ref, cwd)
    if not project.config["rules"] and not broken:   # the built-in rule runs with no rule in the config
        run.not_run("rules")
    elif not run.record("rules", not broken, patch_id,
                      f"{len(broken)} broken: {broken[0][0]['id']}" if broken else None,
                      output="\n".join(f"{path} {what}. Rule {rule['id']}: {rule.get('fix', '')}"
                                       for rule, path, what in broken)):
        return _stop(run, "rules")

    needed, kinds = raised_tier(project, changed)
    if rank(needed) > rank(tier):
        kind, hits, key = kinds[0]
        run.events.append(event(nn, "tier_raised", **{"from": tier, "to": needed, "reason": key, "kind": kind,
                                                     "detail": ", ".join(hits[:5])}))
        tier = needed

    migrations = [p for p in changed if match_any(project.config["migration_paths"], p)]
    if migrations:
        missing = [k for k in ("reversibility", "rollback") if not ticket.get(k)]
        if not run.record("migration", not missing, patch_id, f"missing {', '.join(missing)}" if missing else None,
                          output=f"This ticket changes migrations ({', '.join(migrations)}). Set {' and '.join(missing)}"
                                 " in the front matter: expand then contract, write the down step, test the rollback."):
            return _stop(run, "migration")

    count, _ = rules.size(project, ref, cwd)
    cap = project.config["size"]["cap"] if tier == "AUTO" else None  # a PERSON change has no cap: a person reads it
    run.record("size", True, patch_id, f"size {count}/{cap}" if cap else f"size {count}")
    run.size = count
    if cap is not None and count > cap and offer:
        # Once per ticket: the agent may split the change, because a reviewer checks a small change better. No step
        # failed, so it spends no attempt. Size raises no tier: a large change is reverted like a small one.
        run.events.append(event(nn, "split_offered", patch_id=patch_id, size=count, cap=cap))
        return _stop(run, "size")

    if gitx.read_blobs([f"{ref}:ARCHITECTURE.md"], project.root).get(f"{ref}:ARCHITECTURE.md") is None:
        run.not_run("doc-lint")
    else:
        problems = doclint.lint(project, ref)
        if not run.record("doc-lint", not problems, patch_id, f"{len(problems)} problems" if problems else None,
                          output="ARCHITECTURE.md:\n" + "\n".join(f"- {p}" for p in problems)):
            return _stop(run, "doc-lint")

    if run.new_dependencies and not looked_up and not newdeps.step(project, run, patch_id, run.new_dependencies):
        return _stop(run, "dependencies")

    if not verify(project, nn, ref, cwd, changed, run, patch_id, again):
        return _stop(run, "verify")

    if ticket.get("kind") == "revert":
        # No Check: lines: the change is compared with the reverse of the reverted ticket's change.
        from . import revert
        passed, detail, output = revert.check(project, run.t, project.tickets(), patch_id, ref)
        if not run.record("checks", passed, patch_id, detail, output=output):
            return _stop(run, "checks")
    for command in ticket.checks():
        if not run_command(project, cwd, nn, "checks", command, run, patch_id, label=command, again=again):
            return _stop(run, "checks")
    # After verify and the Done Contract, so that they speak first.
    from . import product, sensors
    if not sensors.step(project, nn, ref, cwd, run, patch_id, changed):
        return _stop(run, "sensors")
    # Last: starting the product and driving it is the dearest check, so everything cheaper has passed.
    if drive and not product.step(project, nn, ref, cwd, run, patch_id, changed):
        return None
    return tier


def verify(project, nn, ref, cwd, changed, run, patch_id=None, again=False):
    """Each project the change reaches runs its own verify, in its folder, as a step of its own (`verify:NAME`),
    after its setup where this checkout has not set it up. Then [commands] verify, which holds what belongs to the
    whole repository. False at the first that fails; what was left is recorded as not run."""
    whole = project.config["commands"]["verify"]
    mine = reached(project, ref, changed)
    for n, p in enumerate(mine):
        rest = [f"verify:{q['name']}" for q in mine[n + 1:] if q["verify"]] + (["verify"] if whole else [])
        if not setup_projects(project, nn, cwd, [p], run):
            run.not_run(*([f"verify:{p['name']}"] if p["verify"] else []), *rest)
            return False
        if p["verify"] and not run_command(project, folder_of(cwd, p), nn, f"verify:{p['name']}", p["verify"], run,
                                           patch_id, again=again):
            run.not_run(*rest)
            return False
    if whole:
        return run_command(project, cwd, nn, "verify", whole, run, patch_id, again=again)
    if not any(p["verify"] for p in mine):
        run.not_run("verify")
    return True


def base_fails_verify(project, step="verify"):
    """Run the verify that failed once more on the base branch, in a scratch worktree: [commands] verify, or the
    verify of the project a step `verify:NAME` names, as the base has that project. Returns its output when it
    fails there too. A project the base does not have cannot fail there."""
    setup, verify, folder = project.config["commands"]["setup"], project.config["commands"]["verify"], ""
    if step != "verify":
        p = project.layout(project.base_ref).by_name.get(step.split(":", 1)[1])
        if not p or not p["verify"]:
            return None
        setup, verify, folder = p["setup"], p["verify"], p["folder"] or ""
    with scratch(project, gitx.rev(project.base_ref, project.root)) as path:
        where = os.path.join(path, folder) if folder else path
        env = {"RAIL_TICKET": "", "RAIL_BASE": project.base_ref}
        if setup:
            run_shell(setup, where, env, configmod.timeout(project.config, "setup"))
        code, output, _ = run_shell(verify, where, env, configmod.timeout(project.config, "verify"))
        # verify that can't start on the base proves nothing about the base: the ticket's own failure stands
        if code == 0 and counted.none_ran(counted.counts(output)):
            return f"{tail(output)}\n\n{counted.none_ran(counted.counts(output))}"  # no test runs there either
        if code is None or code == 0 or could_not_run(code):  # None: it timed out, which proves nothing either
            return None
        return tail(output) or f"verify exits {code} on the base branch and prints nothing."


def stamp(run, start=0):
    """Mark the events from `start` on as one ship's, with the same `ship` id: the pull request's evidence is the
    steps of the last ship, and a failed ship followed by a passing one writes nothing else between them."""
    mark = next((e["ship"] for e in run.events[start:] if e.get("ship")), None)
    if mark is None:
        # The ticket's ships are numbered 1, 2, ... in its journal, so a ticket run again from the same events writes
        # the same journal.
        earlier = {e["ship"] for e in [*run.t.events, *run.events[:start]] if e.get("ship")}
        mark = str(len(earlier) + 1)
    for e in run.events[start:]:
        e.setdefault("ship", mark)


def ship(project, f, run):
    """Rebase onto a moved base, run the checks, and add a shipped event when all pass. Every event the ship
    writes carries the same `ship` id."""
    start = len(run.events)
    try:
        return _ship(project, f, run)
    finally:
        stamp(run, start)


def _ship(project, f, run):
    t, ref = f.t, f.t.ref
    wt = t.worktree
    base_tip = gitx.rev(project.base_ref, project.root)
    remote_tip = gitx.rev(f"refs/remotes/{project.remote}/{t.branch}", project.root) if project.remote else None
    if remote_tip and not gitx.ok(["merge-base", "--is-ancestor", remote_tip, "HEAD"], wt):
        # The agent rebased by hand after a conflict: the push needs the lease the engine notes for its own rebase.
        project.note_rewrite(t.branch)
    if base_tip and not gitx.ok(["merge-base", "--is-ancestor", base_tip, "HEAD"], wt):
        before = project.patch_id(ref)
        project.note_rewrite(t.branch)
        result = gitx.git(["rebase", "--quiet", base_tip], wt, check=False)
        if result.returncode != 0:
            conflicts = gitx.out(["diff", "--name-only", "--diff-filter=U"], wt).splitlines()
            gitx.git(["rebase", "--abort"], wt, check=False)
            run.record("rebase", False, before, f"conflict in {', '.join(conflicts) or 'the branch'}",
                       output=f"Rebasing {t.branch} onto {project.base} conflicts in: {', '.join(conflicts)}.\n"
                              f"Rebase it yourself in {project.rel(wt)} (git rebase {project.base}), resolve the"
                              f" conflict, then run: rail advance {t.id}")
            run.not_run(*CHECKS)
            return run
        run.rebased = True
        run.record("rebase", True, project.patch_id(ref), f"onto {project.base}")

    project.use_trees(ref)  # a manifest the change adds is a project in its own ship, with its profile's rules and paths
    install_tools(project, ref, run)  # and its tools are installed before its checks run
    run.fixed = fix(project, t, run, f"{t.id}: formatter and safe fixes")
    if run.failure:  # the setup of a project the fix reached
        run.not_run(*CHECKS)
        return run
    patch_id = project.patch_id(ref)
    text = gitx.read_blobs([f"{ref}:{ticket_path(t.id)}"], project.root)[f"{ref}:{ticket_path(t.id)}"]
    tier = check(project, t.id, Ticket(text or ""), ref, wt, f.recorded_tier or f.tier, run, patch_id, accepted=f.accepted,
                 offer=not t.last("split_offered"), again=True)
    last = run.events[-1] if run.events and run.events[-1].get("event") == "step" else {}
    if tier is None and run.failure and last.get("result") == "fail":
        # A failure that may be the machine's costs no attempt; the second in a row waits for a person (TOOL_DOWN).
        if last.get("status") == "could_not_run":
            last["counted"] = False  # the shell could not start the command: nothing was checked
        elif family(run.failure[0]) in ("verify", "checks", "sensors", "product"):
            down = tools.down(project)
            if down:  # a declared tool is out of reach: the check may have failed for that alone
                last["counted"], last["tools_down"] = False, down
                run.failure = (run.failure[0], f"{run.failure[1]}\n\nA tool the project declares is out of reach"
                                               f" ({tools.down_said(down)}). {tools.DOWN_HELP}")
    failed = run.failure[0] if run.failure else ""
    on_base = family(failed) == "verify" or (failed == "product" and last.get("detail") != "stop failed")
    if tier is None and on_base and last.get("status") != "could_not_run" and not last.get("tools_down"):
        # A red base spends no budget: two tickets that each pass can break main together. A verify that could
        # not start is the machine's lack, not the base's: it is never taken for a red base. A product that does
        # not start is held against the base in the same way; a surface's failed check is the ticket's own.
        if failed == "product":
            from . import product
            red = product.base_fails(project)
        else:
            red = base_fails_verify(project, failed)
        if red:
            run.events[-1]["counted"] = False
            run.events[-1]["detail"] = "red base"
            [s for s in run.steps if s["step"] == failed][-1]["detail"] = "red base"
            project.cache_write("red-base", "base", gitx.rev(project.base_ref, project.root))
            project.cache_write("red-base", "output", red)
            project.cache_write("red-base", "step", failed)
            what = "the product does not start on the base branch either" if failed == "product" else \
                f"{failed} fails on the base branch too"
            run.failure = (failed, f"{what}, so this attempt doesn't count. rail next"
                                   " opens one ticket that fixes the base; this ticket's ship waits until it merges.")
    if tier is None:
        return run
    # Every check passed and no file changed: the checks passed before the ticket too, so there is nothing to ship
    # or merge.
    # A sweep ticket is the one exception: it merges to move the sweep's marker. So is the ticket that asks about
    # the folders inside no project, whose ship is the asking.
    if not project.changed_files(ref) and not (f.ticket.get("external_id") or "").startswith(("sweep#", "coverage#")):
        run.record("change", False, patch_id, "no file changed",
                   output=f"Ticket {t.id} changes no file, so there is nothing to ship. If the work is already on the"
                          f" base branch, say so and close the ticket: rail drop {t.id} --reason \"already done:"
                          f" where\". If it is not, make the change, then run: rail advance {t.id}")
        return run
    # Every check passed: the facts of this patch that raise a question for the triage step. An answer that stopped
    # this same patch still stands, and fails the step again.
    from . import triage
    old = base_tests(project, t, Ticket(text or ""), ref, patch_id)
    # Old tests that fail on the new code raise `old-test`, and `fewer-tests` is then not asked: no count is taken.
    lost = any(c.get("result") == "red"
               for c in (old or triage.base_tests_of(t.events, patch_id) or {}).get("commands") or [])
    for held in (old, new_tests(project, t, Ticket(text or ""), ref, patch_id),
                 None if lost else base_counts(project, t, ref, patch_id, run)):
        if held:
            run.events.append(held)
    if not triage.raise_at_ship(project, f, run, ref, patch_id):
        return run
    head = gitx.rev(ref, project.root)
    run.events.append(event(t.id, "shipped", patch_id=patch_id, head=head[:12], tier=tier, size=run.size))
    return run


def precheck(project, f):
    """The ship's checks on a ticket's committed work, for `rail work`, which runs them after its worker stops. It
    leaves out the rebase, the split offer, the second run that names a flake, the product and the triage, and it
    writes no event, so it is no attempt: the ship's own run is the one that counts. The fix step runs first, as in
    a ship, and its commit may be pushed by a save before the ship: [skip ci]. Returns (the step that failed or None,
    its output, why the failure is not the worker's to mend or None, the files the fix step changed, the failed
    step's detail)."""
    t, ref = f.t, f.t.ref
    run = Run(project, t)
    project.use_trees(ref)
    install_tools(project, ref, run)
    fixed = fix(project, t, run, f"{t.id}: formatter and safe fixes [skip ci]")
    if not run.failure:
        text = gitx.read_blobs([f"{ref}:{ticket_path(t.id)}"], project.root)[f"{ref}:{ticket_path(t.id)}"]
        check(project, t.id, Ticket(text or ""), ref, t.worktree, f.tier, run, project.patch_id(ref),
              accepted=f.accepted, drive=False)
    if not run.failure:
        return None, "", None, fixed, ""
    step, output = run.failure
    failed = [s for s in run.steps if s.get("result") == "fail"][-1]
    detail = failed.get("detail") or ""
    # What a ship does not count as an attempt is not the worker's to mend either.
    if failed["status"] == "could_not_run":
        return step, output, "the machine could not start it", fixed, detail
    if family(step) in ("verify", "checks", "sensors"):
        down = tools.down(project)
        if down:
            return step, output, f"a tool the project declares is out of reach ({tools.down_said(down)})", fixed, detail
    if family(step) == "verify" and base_fails_verify(project, step):
        return step, output, "it fails on the base branch too", fixed, detail
    return step, output, None, fixed, detail


def ship_failed_brief(t, run):
    step, output = run.failure
    unrun = [s for s in run.steps if s.get("status") == "could_not_run"]
    if unrun:
        from . import sensors
        said = sensors.HELP in output or sensors.UNREAD in output  # a sensor that crashed says so itself
        told = "" if said else f"\n\n{not_run_help(unrun[-1].get('detail'))}"
        return (f"Ship of ticket {t.id} could not run '{step}'.\n{output}{told} Then run: rail advance {t.id}\n"
                f"{NOT_COUNTED}")
    if any(e.get("tools_down") for e in run.events):
        return f"Ship of ticket {t.id} failed at '{step}'.\n{output}\n\nThen run: rail advance {t.id}"
    tried = tried_help(step, ticket_path(t.id))
    fixed = run.fixed
    return (f"Ship of ticket {t.id} failed at '{step}'.\n{output}\n\nFix it in the worktree, then run: rail advance {t.id}"
            + (f"\n{tried}" if tried else "") + (f"\n{fixed_said(fixed)}" if fixed else ""))


# --- merge -------------------------------------------------------------------------


def assisted_by(events):
    """Who wrote the change, from the ticket's `worked` events, in the Linux kernel's form `AGENT:MODEL`: the program
    the worker command ran and each model that answered in its run (the model asked for, when the run named none),
    once each, in the order they first worked. Work a session did outside `rail work` leaves no event, so no line."""
    found = []
    for e in events:
        if e.get("event") != "worked":
            continue
        agent = e.get("agent") or "agent"
        for model in e.get("served") or [e.get("model") or ""]:
            who = f"{agent}:{model}" if model else agent
            if who not in found:
                found.append(who)
    return found


def last_ship(t):
    """The events of the ticket's last passing ship, newest first: its `shipped` event and the steps and tier raises
    with the same `ship` id. [] before the first."""
    shipped = next((e for e in reversed(t.events) if e.get("event") == "shipped"), None)
    if not shipped:
        return []
    mark = shipped.get("ship")
    return [shipped] + [e for e in reversed(t.events) if mark and e is not shipped and e.get("ship") == mark
                        and e.get("event") in ("step", "tier_raised")]


def earlier_ships(t):
    """(how many ships ran before the ticket's last passing one, {step: how many times it failed in them})."""
    mark = next((e.get("ship") for e in reversed(t.events) if e.get("event") == "shipped"), None)
    ships, failed = set(), {}
    for e in t.events:
        if e.get("event") != "step" or not e.get("ship") or e.get("ship") == mark:
            continue
        ships.add(e["ship"])
        if e.get("result") == "fail":
            name = f"check: {e.get('detail')}" if e.get("step") == "checks" else e.get("step")
            failed[name] = failed.get(name, 0) + 1
    return len(ships), failed


def times(n):
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def person_alert(project, ticket, ledger, changed):
    """The box a PERSON ticket's description opens with: a person merges, and the kinds of what a revert doesn't undo
    that the ticket names, its changed paths reach, and the reviewer found."""
    reviewer = [k.get("kind") for run in ledger.doc["runs"] for k in run.get("kinds") or []
                if isinstance(k, dict) and k.get("kind")]
    kinds = list(dict.fromkeys([*ticket.kinds, *(k for k, _, _ in raised_tier(project, changed)[1]), *reviewer]))
    named = ": " + ", ".join(f"`{k}`" for k in kinds) if kinds else ""
    return ["> [!WARNING]", f"> A person merges this change. It does what a revert doesn't undo{named}. Tick each item"
                            " under Read these as you read it.", ""]


def evidence_section(t, rows, review_rows):
    """The `## Evidence` section: a line that says what passed and what earlier ships failed at, the rows a person
    reads (the review, and any step with more to say than a pass), and every step of the last ship folded away."""
    from .readthese import plural
    plain = [r for r in rows if r.endswith("| ran, pass |")]
    if not rows:
        said = "No step of a ship is recorded."
    elif len(plain) == len(rows):
        said = ("The one step of the last ship passed." if len(rows) == 1
                else f"All {len(rows)} steps of the last ship passed.")
    else:
        more = len(rows) - len(plain)
        said = (f"{plural(len(rows), 'step')} ran in the last ship; "
                + ("the one with more to say than a pass is below." if more == 1
                   else f"the {more} with more to say than a pass are below."))
    before, failed = earlier_ships(t)
    if rows and not before:
        said += " It was the ticket's first ship."
    elif before and failed:
        said += (f" Before it, {plural(before, 'ship')} ran, failing at "
                 + ", ".join(f"{step} ({times(n)})" for step, n in failed.items()) + ".")
    elif before:
        said += f" Before it, {plural(before, 'ship')} ran and passed."
    shown = review_rows + [r for r in rows if r not in plain]
    out = ["## Evidence", said, ""]
    if shown:
        out += ["| Step | Status |", "|---|---|", *shown, ""]
    if rows:
        out += ["<details><summary>Every step of the last ship</summary>", "", "| Step | Status |", "|---|---|", *rows,
                "", "</details>", ""]
    return out


def drove(t):
    """Whether the ticket's last ship drove a surface of the product (rail docs product): then CI drives it too, and
    the run uploads what it saw."""
    return any(e.get("event") == "step" and (e.get("step") or "").startswith("product:") for e in last_ship(t))


def describe(project, t, ticket, tier, evidence=None):
    """The PR title and description. Locally they are the squash commit's subject and body. `evidence`: the link to
    the files the CI run of the pull request's head uploaded, once it is known."""
    title = ticket.title.strip()
    subject = f"{t.id}: {title[:1].lower()}{title[1:]}"
    run_events = last_ship(t)
    rows = []
    for e in reversed(run_events):
        if e.get("event") != "step":
            continue
        name = f"check: {e.get('detail')}" if e.get("step") == "checks" else e.get("step")
        said = "could not run" if e.get("status") == "could_not_run" else f"{e.get('status')}, {e.get('result')}"
        if (e.get("step") or "").startswith("product:") and e.get("detail"):
            said += f": {e['detail']}"  # what the surface's driving check left as evidence
        rows.append(f"| {name} | {said} |")
    from . import readthese
    from .review import Ledger, load_doc, needs_review
    ledger = Ledger(t.events, load_doc(t.review_text, t.id))
    changed = project.changed_files(t.ref)
    reviewed = needs_review(project, tier, changed)
    review_rows = []
    if not reviewed:
        # The table says what didn't run, and why: a reader must not take a missing row for a review.
        why = "every changed file is in [review] skip_paths" if changed else "no product file changed"
        review_rows.append(f"| review | not needed: {why} |")
    if ledger.runs("review"):
        own = [fid for fid, x in ledger.findings.items() if x.get("role") == "review"]
        open_ = [fid for fid in own if ledger.outcome(fid) == "open"]
        said = (readthese.plural(len(own), "finding") + ", " + ("all answered" if not open_ else f"{len(open_)} open")) \
            if own else "no findings"
        models = sorted({r["model"] for r in ledger.runs("review") if r.get("model")})
        by = f" by {', '.join(models)}" if models else ""
        review_rows.append(f"| review | ran, {readthese.plural(len(ledger.runs('review')), 'run')}{by}, {said} |")
    lockfiles = [p for p in changed if os.path.basename(p) in rules.LOCKFILES]
    looked = next((e.get("dependencies") or [] for e in reversed(run_events)
                   if e.get("event") == "step" and e.get("step") == "dependencies" and e.get("result") == "pass"), [])
    migrations = "No migrations." if not ticket.get("reversibility") else (
        f"Migrations: {ticket.get('reversibility')}; rollback: {ticket.get('rollback')}.")
    risk = (f"{tier}. Touches {', '.join(ticket.scope)}. {migrations} "
            f"Changed lockfiles: {', '.join(lockfiles) or 'none'}.")
    if looked:
        from . import newdeps
        risk += "\n\nNew dependencies, as the public record of the registries has them:\n" + "\n".join(
            f"- {newdeps.said(x)}" for x in looked)
    risk += "".join(f"\n\nThe reviewer found what a revert doesn't undo: {said}" for said in ledger.asked_for_person())
    advisory = [ledger.describe(fid, with_answer=False) for fid in ledger.open_advisory()]
    external = ticket.get("external_id", "") or ""
    lines = readthese.lines_of(project, t.ref)
    listed = readthese.items(project, t, ticket, tier, ledger, changed, lines=lines)
    look_at = (ticket.sections.get("Look at") or "").strip()
    body = [
        *(person_alert(project, ticket, ledger, changed) if tier == "PERSON" else []),
        # First, and built from facts: the author's own "Look at" below frames the change as its author sees it.
        "## Read these", *readthese.section(project, ticket, tier, listed, lines, reviewed,
                                            link=readthese.linker(project, t.ref)), "",
        "## Why", ticket.sections.get("Why", ""), "",
        *(["## Look at", look_at, ""] if look_at else []),
        *evidence_section(t, rows, review_rows),
        *([f"What the driving checks saw in CI, screenshots and traces among it: [rail-evidence]({evidence})", ""]
          if evidence else []),
        *(["Advisory findings left open, for the sweep:", *[f"- {line}" for line in advisory], ""] if advisory else []),
        "## Risk", risk, "",
        # Trailers. The sweep reads Review: to find what merged with no reviewer.
        f"Ticket: {t.id}", f"Tier: {tier}",
        "Review: " + ("reviewer" if reviewed else "none"),
        *[f"Assisted-by: {who}" for who in assisted_by(t.events)],
    ]
    from . import revert
    reverted = revert.target(project, ticket, project.tickets())
    if reverted and reverted[1]:
        body.append(f"Reverts: {reverted[1]}")  # rail stats reads it: a squash has neither of git's revert wordings
    if external.startswith("github#"):
        # A ticket narrowed to the first part of its request leaves the issue open for the rest, and so does one of
        # several tickets for the same issue while another of them is still open (the parts of a split ticket).
        others = [x for x in project.tickets().values() if x.id != t.id and x.ticket and x.ticket.get("external_id") == external
                  and not x.merged and not x.dropped_mark and not x.last("dropped")]
        word = "Part of" if ticket.sections.get("Split") or others else "Closes"
        body.append(f"{word} #{external.split('#', 1)[1]}")
    if external.startswith("smoke#"):
        body.append(f"Part of #{external.split('#', 1)[1]}")  # the fix after this revert closes the issue
    if external.startswith("sweep#"):
        body.append(f"Sweep: since {external.split('#', 1)[1]}")  # where the next sweep starts
    sessions = [e["session_url"] for e in t.events if e.get("event") == "claimed" and e.get("session_url")]
    if sessions:
        body.append(f"Claude-Session: {sessions[-1]}")  # the cloud session that worked it, for a person to open
    return subject, "\n".join(body)


def merge_local(project, f, run):
    """Squash-merge a shipped ticket into the base branch, with no remote."""
    t = f.t
    base_ref = f"refs/heads/{project.base}"
    base_tip = gitx.rev(base_ref, project.root)
    ticket = Ticket(gitx.read_blobs([f"{t.ref}:{ticket_path(t.id)}"], project.root)[f"{t.ref}:{ticket_path(t.id)}"])
    subject, body = describe(project, t, ticket, f.tier)
    tree = gitx.out(["rev-parse", f"{t.ref}^{{tree}}"], project.root)
    commit = gitx.out(["commit-tree", tree, "-p", base_tip, "-m", subject, "-m", body], project.root)
    base_wt = gitx.worktrees(project.root).get(project.base)
    if base_wt:
        result = gitx.git(["merge", "--quiet", "--ff-only", commit], base_wt, check=False)
        moved = result.returncode == 0
        why = (result.stderr or result.stdout).strip()
    else:
        moved = gitx.update_ref(project.root, base_ref, commit, base_tip)
        why = f"{project.base} moved during the merge"
    detail = f"squash {commit[:12]} onto {project.base}" if moved else why
    run.record("merge", moved, f.patch_id, detail if moved else f"not merged: {why}", output=why)
    return commit if moved else None


def remove_ticket(project, t):
    """Remove a finished ticket's worktree and branches. Returns the leftovers it couldn't remove."""
    leftovers = []
    if t.worktree:
        changes = gitx.dirty(t.worktree)
        if changes:
            leftovers.append({"kind": "worktree", "ref": project.rel(t.worktree),
                              "reason": f"uncommitted changes ({len(changes)} files); left for you"})
        elif gitx.git(["worktree", "remove", "--force", t.worktree], project.root, check=False).returncode == 0:
            t.worktree = None
        else:
            leftovers.append({"kind": "worktree", "ref": project.rel(t.worktree), "reason": "git refused to remove it"})
    if t.branch and not t.worktree:
        if gitx.git(["branch", "-D", t.branch], project.root, check=False).returncode == 0:
            t.branch = None
        else:
            leftovers.append({"kind": "branch", "ref": t.branch, "reason": "git refused to delete it"})
    # A remote branch stays: a cloud session's git access can't delete one, and GitHub's "automatically delete head
    # branches" does it (rail doctor checks that setting).
    return leftovers
