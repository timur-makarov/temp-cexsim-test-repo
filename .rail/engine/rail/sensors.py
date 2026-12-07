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


def check(project, nn, ref, cwd, changed, loose=False):
    """Runs the sensors the change touches and keeps what fails it. Returns None with no sensor due, else a dict:
    `passed`; `detail` and `output` when it did not; `status` ("could_not_run" when a tool did not start or crashed);
    `ms`; `excused`, what a SENSOR(NN) comment answered. With `loose` the change is the worktree as it stands, files
    git does not track yet included, and `ref` is None."""
    sensors = due(project, changed)
    if not sensors:
        return None
    added, kept, excused, ms_all, ran = None, [], [], 0, []
    with base_files(project) as env:
        for sensor in sensors:
            # A profile's sensor runs in its project's folder, and names files from there.
            folder = sensor.get("folder") or ""
            there = os.path.join(cwd, folder) if folder else cwd
            if not os.path.isdir(there):
                continue  # the change removes the project
            env_all = dict(env, RAIL_TICKET=nn, RAIL_BASE=project.base_ref, RAIL_ENGINE=ENGINE)
            code, output, ms = run_shell(sensor["command"], there, env_all, configmod.timeout(project.config, "sensors"))
            ms_all += ms
            ran.append({"id": sensor["id"], **({"folder": folder} if folder else {}), "ms": ms})
            if code in (sensor.get("ok_exit") or [0]):
                continue
            shown = f"$ {sensor['command']}\n{tail(ANSI.sub('', output))}"
            if code is None:
                return {"passed": False, "detail": f"{sensor['id']}: timeout", "output": shown, "ms": ms_all, "ran": ran}
            if code not in (sensor.get("violations_exit") or [1]):
                missing = could_not_run(code)
                detail = f"{sensor['id']}: {missing or f'exit {code}, which the sensor does not declare'}"
                return {"passed": False, "detail": detail, "ms": ms_all, "ran": ran, "status": "could_not_run",
                        "output": shown if missing else f"{shown}\n\n{HELP}"}
            if added is None:
                added = added_lines(project, ref, cwd)
                if loose:
                    added.update(untracked(project, cwd))
            held = []
            found = _located(sensor, output, cwd)
            if not found:
                # The exit code of violations and not one line that names a file: many tools exit 1 for a bad
                # setting or a crash too, and that must not read as clean.
                return {"passed": False, "detail": f"{sensor['id']}: exit {code} and no line of the form path:line: message",
                        "ms": ms_all, "ran": ran, "status": "could_not_run", "output": f"{shown}\n\n{UNREAD}"}
            if sensor.get("compare") == "base":
                base, ms = at_base(project, sensor, ref, cwd, env_all)
                ms_all += ms
                if base is None:
                    return {"passed": False, "detail": f"{sensor['id']}: its command failed on the base branch",
                            "ms": ms_all, "ran": ran, "status": "could_not_run", "output": f"{shown}\n\n{HELP}"}
                found = beyond(found, base)
            # A workspace's root and its member may both report a line: once is enough.
            kept += [(sensor, v) for v in new(project, found, None if sensor.get("compare") else added, cwd, held,
                                              sensor.get("tests", True))
                     if (sensor["id"], v) not in [(s["id"], seen) for s, seen in kept]]
            excused += [{"sensor": sensor["id"], "path": path, "line": start, "message": message, "marker_line": at,
                         "marker": text} for path, start, end, message, at, text in held]
    if not kept:
        return {"passed": True, "ms": ms_all, "ran": ran, "excused": excused}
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
    return {"passed": False, "detail": f"{len(kept)} violations: {', '.join(ids)}", "output": "\n".join(lines),
            "ms": ms_all, "ran": ran, "excused": excused}


def step(project, nn, ref, cwd, run, patch_id, changed):
    """The `sensors` step, last at ship and in CI. Returns whether it passed."""
    found = check(project, nn, ref, cwd, changed)
    if found is None:
        run.not_run("sensors")  # no receipt at all in a project with no sensor
        return True
    # What a SENSOR(NN) comment answered is kept with the step: the triage step asks about each (rail docs triage).
    more = {"excused": found["excused"]} if found.get("excused") else {}
    # Which sensors ran and what each took: a pass says nothing else, and a runner keeps no journal but its log.
    more["sensors"] = found["ran"]
    if found.get("status"):
        more["status"] = found["status"]
    return run.record("sensors", found["passed"], patch_id, found.get("detail"), found["ms"],
                      **({"output": found["output"]} if found.get("output") else {}), **more)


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
