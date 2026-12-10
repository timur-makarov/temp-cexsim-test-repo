"""What the `LANGUAGE-untested` sensors share (rail docs sensors): the lines of the files a change touches that the
project's tests did not run. A language's script runs the tests with coverage on, reads what the tool wrote into
{file: {line: hits}}, and hands that to `report`. The engine keeps the findings that are on lines the change adds.

A line counts as run when any part of it ran. A line the tool does not list is no code (a comment, a blank line,
a declaration) and is never reported.

A language's script ends with `serve`, so that one run of the tests can serve the project's verify and the sensor.
"""

import contextlib
import hashlib
import io
import json
import os
import sys

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

SAID = "no test ran this line"
# The exit code of a sensor whose own run of the tests failed. The engine reads it as a failure of the tests, which
# counts and has a brief of its own (rail/sensors.py), not as a sensor that could not run.
TESTS_FAILED = 3


def own_tests():
    """The project's own test command, or None. A [[projects]] entry that replaces verify names it with `tests`,
    and the engine hands it on as RAIL_TESTS: the sensor then runs that command with coverage on in place of the
    profile's test command, which may run tests the project's verify leaves out (rail docs sensors)."""
    return (os.environ.get("RAIL_TESTS") or "").strip() or None


def shell(command, env):
    """Run the project's own test command as the engine runs every command: through bash, where a failure anywhere
    in a pipe fails it. Returns (exit code, what it printed)."""
    import subprocess
    done = subprocess.run(["bash", "-o", "pipefail", "-c", command], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", check=False)
    return done.returncode, done.stdout


def tests_failed(command, printed, shown=4000):
    """What a language's script says, and returns, when its own run of the tests failed."""
    print(f"The tests failed with coverage on, so nothing was measured. They ran as: {command}\n{printed[-shown:]}",
          file=sys.stderr)
    return TESTS_FAILED


def lcov(text, root="."):
    """{path relative to the folder the sensor runs in: {line: hits}} from an lcov report. `root` is the folder the
    report's relative paths start from."""
    here = os.path.realpath(".")
    found, lines = {}, None
    for row in text.splitlines():
        if row.startswith("SF:"):
            path = row[3:].strip()
            path = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
            lines = found.setdefault(os.path.relpath(path, here), {})
        elif row.startswith("DA:") and lines is not None:
            number, _, hits = row[3:].partition(",")
            try:
                n, h = int(number), int(hits.split(",")[0])
            except ValueError:
                continue
            lines[n] = max(lines.get(n, 0), h)
        elif row.startswith("end_of_record"):
            lines = None
    return found


def report(hits, files, unmeasured=None):
    """Print `path:line: no test ran this line` for each line of `files` that the tests did not run, and return the
    exit code: 1 with a finding, 0 with none, 2 when the report names none of the files and so says nothing of them.

    `hits` is {path: {line: hits}}. `files` are the changed files the tool could have measured (the caller leaves
    test files and files of another language out). `unmeasured` are files of `files` that the tool lists only when
    a test loads them: each that `hits` lacks is reported at its first line, since no test ran any of it.
    """
    if not files:
        return 0
    seen = [path for path in files if path in hits]
    lacking = [path for path in (unmeasured or []) if path not in hits]
    if not seen and not lacking:
        # A report whose paths start from another folder matches nothing, and would read as every line run.
        print(f"The coverage report names none of the changed files ({', '.join(files[:5])}); it names"
              f" {', '.join(sorted(hits)[:5]) or 'no file'}.", file=sys.stderr)
        return 2
    found = 0
    for path in sorted(lacking):
        print(f"{path}:1: no test loads this file")
        found += 1
    for path in sorted(seen):
        for line in sorted(n for n, h in hits[path].items() if h == 0):
            print(f"{path}:{line}: {SAID}")
            found += 1
    return 1 if found else 0


def changed(ends):
    """The files the change adds or edits whose names end in one of `ends`."""
    return [name for name in common.changed(common.base()) if name.endswith(tuple(ends))]


# ---- one run of the tests for the `tests` part of verify and for the sensor (rail docs sensors)
#
# With `--tests` a language's script runs as the `tests` part of the project's verify, before the part's own command:
# it runs the tests once with coverage on. When they pass, it prints what the test runner printed, keeps what the
# sensor would report of that run in the folder $RAIL_KEPT names, and exits 0: the part has passed, and the sensor's
# own step prints what was kept and runs no test. The engine makes that folder for one run of the checks. Any other
# exit says that this run does not stand for the part's own command, which the engine then runs: the tests failed,
# there was nothing to measure, or the run with coverage on would not be the project's own test run.

SERVED = {"on": False, "ran": None}


def serving():
    """Whether this run is the `tests` part of verify (`--tests`)."""
    return SERVED["on"]


def ran(code, printed):
    """A language's script says how its run of the tests ended and what the runner printed."""
    SERVED["ran"] = (code, printed)


def _kept(name):
    folder = os.environ.get("RAIL_KEPT")
    if not folder or not os.path.isdir(folder):
        return None
    here = hashlib.sha256(os.path.realpath(".").encode()).hexdigest()[:16]
    return os.path.join(folder, f"{name}-{here}.json")


def serve(name, main):
    """Run a language's `main` as the sensor `name`, or with `--tests` as the `tests` part of verify. Returns the
    exit code."""
    path = _kept(name)
    if "--tests" not in sys.argv[1:]:
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                found = json.load(f)
            sys.stdout.write(found["out"])
            sys.stderr.write(found["err"])
            return found["code"]
        return main()
    if not path:
        print("--tests needs RAIL_KEPT, a folder to keep the sensor's report in", file=sys.stderr)
        return 2
    SERVED["on"] = True
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main()
    except SystemExit:
        code = None  # the sensor could not start, and its own step says why
    if code is None or SERVED["ran"] is None:
        print("not measured in this run: the project's own test command decides", file=sys.stderr)
        return 3
    tests, printed = SERVED["ran"]
    sys.stdout.write(printed)
    if tests != 0:
        return 1
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"code": code, "out": out.getvalue(), "err": err.getvalue()}, f)
    return 0
