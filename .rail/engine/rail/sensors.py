"""Sensors: ship steps backed by a tool (rail docs sensors).

A sensor is a command and the exit codes that mean clean and violations. A violation is one line of its output,
`path:line: message`. Only a violation on a line the change adds fails the step, so old code never fails, and a
line git shows as moved is not new. A sensor with `compare` reports what a change causes on lines it does not add,
such as code the change leaves with no caller: with "base" its command also runs on the base of the change and only
what the base lacks counts, and with "tool" the tool made that comparison itself. Rail brings sensors of its own, on in every project: those of
engine/sensors/sensors.toml, and those of the language profile of each project. A `[[sensors]]` entry of the
config is the project's own. A project's sensor reads its config from the base branch's copy of .rail/sensors/, so
a ticket can't loosen the sensor of its own ship.
"""

import fnmatch
import functools
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager

from . import config as configmod, gitx, rules
from .project import PRODUCT_SPEC
from .util import could_not_run, match_any, run_shell, tail

FOLDER = ".rail/sensors"
ENGINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # RAIL_ENGINE: where Rail's own sensors live
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# path:line: message, as compilers and linters print it; a range (12-18) and a column (12:5) are read too.
LINE = re.compile(r"^(?P<path>[^\s:][^:]*):(?P<start>\d+)(?:-(?P<end>\d+))?(?::\d+)?:\s*(?P<message>\S.*)$")
MARK = re.compile(r"\bSENSOR\(\d+\):\s*\S")   # a violation the ticket's author answers for, on the line or the one above
MOVED = "\x1b[34m"
# git marks the added lines of a block it also finds removed elsewhere in the same change: blocks, not single
# lines, so a short line that happens to exist twice is still new.
COLOURS = [x for name in ("newMoved", "newMovedAlternative", "newMovedDimmed", "newMovedAlternativeDimmed")
           for x in ("-c", f"color.diff.{name}=blue")] + ["-c", "color.diff.new=green", "-c", "color.diff.old=red"]
HELP = ("Nothing was checked: the sensor's command ended with an exit code it declares neither as clean (ok_exit)"
        " nor as violations (violations_exit), so the tool crashed, or its command or config is wrong. If your change"
        " broke what the tool reads, fix that. Otherwise the sensor is the project's to repair: [[sensors]] in"
        " .rail/config.toml and the files under .rail/sensors/ are a person's to change: open a ticket for it with rail"
        " add, and do not change this ticket's work to get past the sensor.")
UNREAD = ("Nothing was checked: the sensor's command ended with the exit code it declares for violations and printed"
          " no line of the form path:line: message, so the tool failed in a way it reports with that same code (a"
          " setting it does not know, a file it could not read), or it prints its findings in another form. If your"
          " change broke what the tool reads, fix that. Otherwise the sensor is the project's to repair: [[sensors]]"
          " in .rail/config.toml and the files under .rail/sensors/ are a person's to change: open a ticket for it"
          " with rail add, and do not change this ticket's work to get past the sensor.")
# The exit code with which a sensor that runs the project's tests (`runs_tests`) says that they failed in its own
# run (engine/sensors/untested.py). That is a failure of the tests and counts as one: recorded as a step that
# could not run it spent no attempt, so a test that fails now and then sent the same brief ship after ship.
TESTS_FAILED = 3
# Not tested with a model run.
TESTS_HELP = ("The project's tests failed when this sensor ran them with coverage on, so no line was measured. The"
              " command it ran and what the tests printed are above. `verify` runs the same tests without coverage:"
              " where it passed in this ship, a test gives another result from one run to the next, or fails only"
              " while it is measured. Run the command yourself more than once and find the test. If the test, or the"
              " code it runs, is this change's, make it give the same result every time; don't add a retry, a sleep or"
              " a skip. If it is an old test that this change does not touch, it is not this ticket's to mend: open a"
              " ticket for it with rail add, naming the test and what it printed.")


def added_lines(project, ref, cwd):
    """{path: {line number: moved}} for every line the change adds, numbered as in the new file."""
    diff = gitx.git([*COLOURS, "diff", "-U0", "--color=always", "--color-moved=blocks", "--no-ext-diff",
                     *rules._diff_range(project, ref, cwd), *PRODUCT_SPEC], cwd).stdout
    found, path, at = {}, None, 0
    for raw in diff.splitlines():
        line = ANSI.sub("", raw)
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@ "):
            start = re.match(r"^@@ -\S+ \+(\d+)", line)
            at = int(start.group(1)) if start else 0
        elif line.startswith("+") and path is not None and at:
            found.setdefault(path, {})[at] = raw.startswith(MOVED)
            at += 1
    return found


def violations(output, cwd):
    """[(path, start, end, message)] from a sensor's output: every line of the form path:line: message."""
    found = []
    for raw in ANSI.sub("", output).splitlines():
        m = LINE.match(raw.strip())
        if not m:
            continue
        path = m.group("path")
        if os.path.isabs(path):
            path = os.path.relpath(path, os.path.realpath(cwd))
        path = os.path.normpath(path).replace(os.sep, "/")
        start = int(m.group("start"))
        found.append((path, start, int(m.group("end") or start), m.group("message").strip()))
    return found


def marked(cwd, path, start, end, cache):
    """The first line that holds a `SENSOR(NN): why` comment among the violation's lines and the line above the
    first, as (line number, its text), or None."""
    if path not in cache:
        try:
            with open(os.path.join(cwd, path), encoding="utf-8", errors="replace") as f:
                cache[path] = f.read().splitlines()
        except OSError:
            cache[path] = []
    lines = cache[path]
    return next(((n, lines[n - 1].strip()) for n in range(max(1, start - 1), end + 1)
                 if n <= len(lines) and MARK.search(lines[n - 1])), None)


def new(project, found, added, cwd, excused=None, tests=True):
    """The violations that fail the step: on a line the change adds that git doesn't show as moved, in a file the
    size count would count, with no SENSOR(NN) marker. Those a marker answers go into `excused`, each as (path,
    start, end, message, the marker's line number, the marker's line). Without `tests`, one in a test file fails
    nothing. With `added` None every line counts: the sensor compares (see `beyond`)."""
    kept, cache = [], {}
    for path, start, end, message in found:
        lines = {} if added is None else added.get(path) or {}
        if added is not None and not any(n in lines and not lines[n] for n in range(start, end + 1)):
            continue
        if os.path.basename(path) in rules.LOCKFILES or match_any(project.config["size"]["exclude"], path):
            continue
        if not tests and match_any(project.config["tests"]["paths"], path):
            continue
        mark = marked(cwd, path, start, end, cache)
        if mark:
            if excused is not None:
                excused.append((path, start, end, message, *mark))
            continue
        kept.append((path, start, end, message))
    return kept


def _located(sensor, output, cwd):
    """A sensor's violations, each path from the repository's root."""
    named = sensor.get("named_from", sensor.get("folder") or "") or ""
    return [(os.path.normpath(os.path.join(named, path)).replace(os.sep, "/"), start, end, message)
            for path, start, end, message in violations(output, os.path.join(cwd, named) if named else cwd)]


def at_base(project, sensor, ref, cwd, env):
    """What a comparing sensor finds on the base of the change: its command run in a scratch checkout of the merge
    base, where no setup ran. Returns ([(path, message)], ms), or (None, ms) when the command did not end with an
    exit code the sensor declares. Kept in the local cache for the base commit, so the checks of `rail work` and
    the ship that follows run it once."""
    from . import steps
    base = gitx.out(["merge-base", project.base_ref, ref or "HEAD"], cwd)
    key = hashlib.sha256("\0".join([sensor["id"], sensor["command"], sensor.get("folder") or "", base]).encode())
    cached = project.cache_read("sensor-base", key.hexdigest()[:32])
    if cached:
        return [tuple(pair) for pair in json.loads(cached)], 0
    folder = sensor.get("folder") or ""
    with steps.scratch(project, base) as path:
        there = os.path.join(path, folder) if folder else path
        if not os.path.isdir(there):
            return [], 0  # the change adds the project
        code, output, ms = run_shell(sensor["command"], there, env, configmod.timeout(project.config, "sensors"))
        if code in (sensor.get("ok_exit") or [0]):
            found = []
        elif code in (sensor.get("violations_exit") or [1]):
            found = [(p, message) for p, _, _, message in _located(sensor, output, path)]
            if not found:
                return None, ms  # as in check: the exit code of violations with nothing readable is a tool that failed
        else:
            return None, ms
    project.cache_write("sensor-base", key.hexdigest()[:32], json.dumps(found))
    return found, ms


def beyond(found, base):
    """The violations the base lacks. A violation is the same one when its file and its message are, wherever its
    line is; of several that are the same, as many as the base has are old, counted from the top of the file."""
    left = {}
    for pair in base:
        left[pair] = left.get(pair, 0) + 1
    fresh = []
    for path, start, end, message in sorted(found, key=lambda v: (v[0], v[1])):
        if left.get((path, message)):
            left[(path, message)] -= 1
        else:
            fresh.append((path, start, end, message))
    return fresh


@contextmanager
def base_files(project):
    """RAIL_SENSORS and RAIL_MAP for a sensor's command: the base branch's .rail/sensors/ and ARCHITECTURE.md, written
    to a folder of their own."""
    with tempfile.TemporaryDirectory(prefix="rail-sensors-") as tmp:
        folder = os.path.join(tmp, "sensors")
        os.makedirs(folder)
        names = gitx.git(["ls-tree", "-r", "--name-only", project.base_ref, "--", FOLDER], project.root,
                         check=False).stdout.splitlines()
        blobs = gitx.read_blobs([f"{project.base_ref}:{n}" for n in names] + [f"{project.base_ref}:ARCHITECTURE.md"],
                                project.root)
        for name in names:
            path = os.path.join(folder, os.path.relpath(name, FOLDER))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(blobs.get(f"{project.base_ref}:{name}") or "")
        atlas = os.path.join(tmp, "ARCHITECTURE.md")
        with open(atlas, "w", encoding="utf-8") as f:
            f.write(blobs.get(f"{project.base_ref}:ARCHITECTURE.md") or "")
        yield {"RAIL_SENSORS": folder, "RAIL_MAP": atlas}


@functools.lru_cache(maxsize=None)
def _own_file():
    import tomllib
    with open(os.path.join(ENGINE, "sensors", "sensors.toml"), "rb") as f:
        return tomllib.load(f).get("sensors") or []


def merged(own, of_profiles, off):
    """The sensors of a project: Rail's own, then those of its projects' profiles, less the ids `sensors_off`
    names and the ids the config's own entries take over; then the config's own."""
    taken = {s["id"] for s in own}
    rails = [dict(s) for s in [*_own_file(), *of_profiles]
             if s["id"] not in taken and not any(fnmatch.fnmatchcase(s["id"], glob) for glob in off)]
    return rails + list(own)


def every(project, ref=None):
    """Every sensor of the repository."""
    return list(project.config["sensors"])


def due(project, changed):
    """The sensors whose paths the change touches. A profile's sensor counts only the files of its own project: a
    file of a project in a folder below, such as go/ below a Python project at the root, is that project's alone,
    as it is for setup and verify (Layout.owners). A workspace's own file is its members', as it is there too."""
    from . import layout

    def whose(path):
        for tree in project.layouts_in_force:
            space = tree.workspace_of(path)
            if space:
                return set(tree.members(space))
        return {p["name"] for p in layout.owners_among(project.projects_in_force, path)}
    owners = {path: whose(path) for path in changed}
    return [s for s in every(project)
            if any(match_any(s.get("paths") or ["**"], p) and (not s.get("project") or s["project"] in owners[p])
                   for p in changed)]


def serving(project, changed, p):
    """The sensor whose run of the tests may stand for the `tests` part of this project's verify, or None: one of
    the project's that says `runs_tests` and is due for the change. Its command takes `--tests` (rail docs sensors)."""
    return next((s for s in due(project, changed) if s.get("runs_tests") and s.get("project") == p["name"]), None)


def untracked(project, cwd):
    """{path: {line number: False}} for the files of a worktree that git does not track yet and does not ignore: a
    change that is not committed has them, and every line of one is new."""
    found = {}
    names = gitx.git(["ls-files", "--others", "--exclude-standard", "-z", "--", *PRODUCT_SPEC], cwd, check=False).stdout
    for path in filter(None, names.split("\0")):
        try:
            with open(os.path.join(cwd, path), encoding="utf-8", errors="replace") as f:
                found[path] = {n: False for n in range(1, len(f.read().splitlines()) + 1)}
        except OSError:
            pass
    return found


def check(project, nn, ref, cwd, changed, loose=False, failed_tests=(), reports=None, watch=None):
    """`_check`, and with `watch` (steps.Watch) what each sensor's command left changed in the worktree: `changed`,
    [(sensor id, the tracked files it rewrote, the files it left behind)], and `changed_said`, the words for the
    step's detail."""
    changes = []
    found = _check(project, nn, ref, cwd, changed, loose, failed_tests, reports, watch, changes)
    if found is not None and changes:
        found["changed"] = changes
        found["changed_said"] = "; ".join(f"{name} {watch.said(tracked, left)}" for name, tracked, left in changes)
    return found


def _check(project, nn, ref, cwd, changed, loose, failed_tests, reports, watch, changes):
    """Runs the sensors the change touches and keeps what fails it. Returns None with no sensor due, else a dict:
    `passed`; `detail` and `output` when it did not; `status` ("could_not_run" when a tool did not start or crashed);
    `ms`; `excused`, what a SENSOR(NN) comment answered. Every sensor runs, whatever another did: one that checked
    nothing is named in `detail` and `output` beside the violations of the others. With `loose` the change is the
    worktree as it stands, files git does not track yet included, and `ref` is None. `failed_tests`: the projects
    whose tests failed in this run of the checks. A sensor that runs a project's tests (`runs_tests`) is left out
    for such a project and named in the step's detail: it measures what the tests ran, and tests that fail measure
    nothing. It is left out too where the project's [[projects]] entry replaces verify and names no `tests`: the
    profile's test command may run tests that the project's own verify leaves out. Where the entry names them, the
    sensor's command gets that command as RAIL_TESTS and runs it in the profile's place.
    `reports`: the folder where a sensor that ran as the `tests` part of a verify kept what it has to report."""
    sensors = due(project, changed)
    if not sensors:
        return None
    added, kept, excused, ms_all, ran, broken, left = None, [], [], 0, [], [], {}
    with base_files(project) as env:
        for sensor in sensors:
            if sensor.get("runs_tests") and sensor.get("project") in failed_tests:
                left.setdefault("the tests failed", []).append(sensor["id"])
                continue
            if sensor.get("runs_tests") and sensor.get("own_tests") == "":
                left.setdefault(f"the [[projects]] entry of {sensor['project']} names no tests", []).append(sensor["id"])
                continue
            # A profile's sensor runs in its project's folder, and names files from there.
            folder = sensor.get("folder") or ""
            there = os.path.join(cwd, folder) if folder else cwd
            if not os.path.isdir(there):
                continue  # the change removes the project
            env_all = dict(env, RAIL_TICKET=nn, RAIL_BASE=project.base_ref, RAIL_ENGINE=ENGINE,
                           **({"RAIL_KEPT": reports} if reports else {}),
                           **({"RAIL_TESTS": sensor["own_tests"]} if sensor.get("own_tests") else {}))
            code, output, ms = run_shell(sensor["command"], there, env_all, configmod.timeout(project.config, "sensors"))
            ms_all += ms
            ran.append({"id": sensor["id"], **({"folder": folder} if folder else {}), "ms": ms})
            if watch:  # a sensor that runs the project's tests runs code that may write into the worktree
                tracked, behind = watch.since()
                if tracked or behind:
                    changes.append((sensor["id"], tracked, behind))
            if code in (sensor.get("ok_exit") or [0]):
                continue
            shown = f"$ {sensor['command']}\n{tail(ANSI.sub('', output))}"
            # A sensor that checked nothing ends neither the step nor the ship: the others still run, so that one
            # ship names every sensor that could not run and every violation of those that could.
            if code is None:
                broken.append({"detail": f"{sensor['id']}: timeout", "output": shown, "ran": True})
                continue
            if sensor.get("runs_tests") and code == TESTS_FAILED:
                broken.append({"detail": f"{sensor['id']}: the tests failed with coverage on",
                               "output": f"{shown}\n\n{TESTS_HELP}", "ran": True})
                continue
            if code not in (sensor.get("violations_exit") or [1]):
                missing = could_not_run(code)
                detail = f"{sensor['id']}: {missing or f'exit {code}, which the sensor does not declare'}"
                broken.append({"detail": detail, "output": shown if missing else f"{shown}\n\n{HELP}"})
                continue
            if added is None:
                added = added_lines(project, ref, cwd)
                if loose:
                    added.update(untracked(project, cwd))
            held = []
            found = _located(sensor, output, cwd)
            if not found:
                # The exit code of violations and not one line that names a file: many tools exit 1 for a bad
                # setting or a crash too, and that must not read as clean.
                broken.append({"detail": f"{sensor['id']}: exit {code} and no line of the form path:line: message",
                               "output": f"{shown}\n\n{UNREAD}"})
                continue
            if sensor.get("compare") == "base":
                base, ms = at_base(project, sensor, ref, cwd, env_all)
                ms_all += ms
                if base is None:
                    broken.append({"detail": f"{sensor['id']}: its command failed on the base branch",
                                   "output": f"{shown}\n\n{HELP}"})
                    continue
                found = beyond(found, base)
            # A workspace's root and its member may both report a line: once is enough.
            kept += [(sensor, v) for v in new(project, found, None if sensor.get("compare") else added, cwd, held,
                                              sensor.get("tests", True))
                     if (sensor["id"], v) not in [(s["id"], seen) for s, seen in kept]]
            excused += [{"sensor": sensor["id"], "path": path, "line": start, "message": message, "marker_line": at,
                         "marker": text} for path, start, end, message, at, text in held]
    unchecked = {"detail": "; ".join(b["detail"] for b in broken), "output": "\n\n".join(b["output"] for b in broken)}
    if not kept and broken:
        # Nothing was checked by these, and the others found nothing. A sensor that ran out of time, or whose run
        # of the tests failed, counts as a failure of the change; one that could not start or crashed is the
        # machine's or the sensor's own.
        status = {} if any(b.get("ran") for b in broken) else {"status": "could_not_run"}
        return {"passed": False, **unchecked, "ms": ms_all, "ran": ran, "excused": excused, **status}
    if not kept:
        said = {"detail": "; ".join(f"left out, since {why}: {', '.join(dict.fromkeys(ids))}"
                                    for why, ids in left.items())} if left else {}
        return {"passed": True, "ms": ms_all, "ran": ran, "excused": excused, **said}
    ids = list(dict.fromkeys(sensor["id"] for sensor, _ in kept))
    lines = [f"{path}:{start}{'' if end == start else f'-{end}'}: {message}. Sensor {sensor['id']}"
             + (f": {sensor['fix']}" if sensor.get("fix") else "") for sensor, (path, start, end, message) in kept]
    compared = list(dict.fromkeys(sensor["id"] for sensor, _ in kept if sensor.get("compare")))
    where = "Each is on a line this change adds" if not compared else \
        (f"Each is on a line this change adds, or, for {', '.join(compared)}, is something this change causes on a"
         f" line it may not touch: the base branch does not have it")
    lines.append(f"{where}. Where a sensor is wrong about a line, say why in a comment of one short line, on that line"
                 f" or the one directly above it: SENSOR({nn}): the reason. The comment has to pass the project's own"
                 f" lint as any line does. A run that did not write the change judges the reason before the review, and"
                 f" a reason that does not hold comes back to you.")
    detail, output = f"{len(kept)} violations: {', '.join(ids)}", "\n".join(lines)
    if broken:  # the violations are the change's, so the step ran and failed; what could not run is said beside them
        detail, output = f"{detail}; {unchecked['detail']}", f"{output}\n\n{unchecked['output']}"
    return {"passed": False, "detail": detail, "output": output, "ms": ms_all, "ran": ran, "excused": excused}


def step(project, nn, ref, cwd, run, patch_id, changed):
    """The `sensors` step, last at ship and in CI. Returns whether it passed."""
    found = check(project, nn, ref, cwd, changed, failed_tests=run.tests_failed, reports=run.kept, watch=run.watch)
    if found is None:
        run.not_run("sensors")  # no receipt at all in a project with no sensor
        return True
    # What a SENSOR(NN) comment answered is kept with the step: the triage step asks about each (rail docs triage).
    more = {"excused": found["excused"]} if found.get("excused") else {}
    # Which sensors ran and what each took: a pass says nothing else, and a runner keeps no journal but its log.
    more["sensors"] = found["ran"]
    if found.get("status"):
        more["status"] = found["status"]
    # The files a sensor's command left changed in the worktree: kept with the event, and named in the receipt.
    for key, at in (("rewrote", 1), ("left_behind", 2)):
        paths = sorted({path for change in found.get("changed") or [] for path in change[at]})
        if paths:
            more[key] = paths
    passed = run.record("sensors", found["passed"], patch_id, found.get("detail"), found["ms"],
                        **({"output": found["output"]} if found.get("output") else {}), **more)
    if found.get("changed"):
        run.steps[-1]["detail"] = "; ".join(filter(None, [run.steps[-1].get("detail"), found["changed_said"]]))
    return passed


def markers(project, ref, cwd=None):
    """The SENSOR(NN) markers a change adds, as 'path: line text', for the reviewer."""
    return [f"{path}: {line.strip()}" for path, lines in rules.added(project, ref, cwd)[0].items()
            for line in lines if MARK.search(line)]


def tools(project):
    """{sensor id: the program its command starts with} for rail doctor."""
    found = {}
    for sensor in project.config["sensors"]:
        words = [w for w in re.split(r"\s+", sensor["command"].strip()) if w and "=" not in w.split("/")[0]]
        if sensor.get("tools"):
            found[sensor["id"]] = sensor["tools"][0]  # one of Rail's own names what its script starts
        elif words:
            found[sensor["id"]] = words[0].strip("\"'")
    return found
