"""The Python sensor `python-untested` (rail docs sensors): the lines a change adds that the project's tests did not
run.

    python3 "$RAIL_ENGINE/sensors/untested_python.py"

It runs pytest once under coverage.py, in the project's folder, and reads coverage's JSON report. Run in a project's
folder; prints `path:line: no test ran this line`, exits 0 for none, 1 for some, and 2 when the tests failed under
coverage or the report could not be read, 127 when uv is missing.

- **Which coverage.** The project's environment need not hold coverage, and adding it there would change the
  project. So uv lays a pinned coverage over the environment for this run only (`uv run --with`), which leaves the
  lockfile and the environment as they were: the project's own environment for a uv project, the interpreter of
  its `.venv` or poetry's for the others. The pin follows the interpreter, as coverage drops old Pythons. uv fetches
  it once from the package index and takes it from its cache after that.
- **Which tests.** pytest, as each manager's `verify` runs it, whatever command a project names for its own tests:
  pytest reads the project's settings, so its `addopts`, its doctests and its test paths count. When the
  environment holds no pytest, `uv run pytest` takes the one on PATH, so that version is laid over too. pytest-cov
  is told not to start a second coverage, and pytest-xdist to run in one process, so that coverage sees each test.
- **Rail's settings, none of the project's.** coverage reads a file of Rail's alone (`--rcfile`): a project's
  `omit` or `exclude_lines` would hide lines, and its `fail_under` would end the run. A `# pragma: no cover` hides
  nothing, as a `noqa` hides nothing from the other sensors. What can't run under a test is left out: an
  `if TYPE_CHECKING:` block, a body that is only `...` (a protocol, an overload), and an `if __name__ ==
  "__main__":` block. A test that starts Python in a subprocess counts too (coverage's `patch = subprocess`).
- **One hash seed.** The tests run with `PYTHONHASHSEED=0` unless the machine sets one: a test that walks a set
  of strings runs one branch or another by the seed, and the same change would fail one time and pass the next.
- **A tool's settings.** `docs/conf.py`, `noxfile.py` and `setup.py` are read by Sphinx, nox and setuptools and
  imported by no test: their lines are not measured.
- **Lines.** coverage lists a statement at its first line; a statement that did not run is reported on each of its
  lines, so an added line inside it counts. A file of the change that no test imports is measured all the same
  (`source` is the folders of the changed files), so each of its lines is reported.
- **A project installed as a copy.** After `pip install .` the tests import the copy in the environment, not the
  files of the checkout: a change is then tested by nothing, here or in `verify`. A changed file that no test loaded
  and whose module the environment finds in another file is that case, and the sensor says it could not run and
  why, where it would have reported every changed line.
"""

import ast
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import basedpyright_check  # noqa: E402
import ruff_check  # noqa: E402
import untested  # noqa: E402
from rail.util import globmatch  # noqa: E402

# The coverage each Python takes: 7.11 dropped 3.9 and 7.7 dropped 3.8. Only the first was run here.
COVERAGE = ["coverage==7.17.5; python_version >= '3.10'", "coverage==7.10.7; python_version == '3.9'",
            "coverage==7.6.1; python_version < '3.9'"]
# A tool's own settings written as Python, which the tool reads and no test imports: Sphinx, nox, setuptools.
TOOL_FILES = ["**/docs/conf.py", "**/doc/conf.py", "**/noxfile.py", "**/setup.py"]
EXCLUDE = [
    r"if (\w+\.)?TYPE_CHECKING:",  # `typing.TYPE_CHECKING`, and under any name the module is imported as
    r"^\s*(((async )?def .*?)?\)(\s*->.*?)?:\s*)?\.\.\.\s*(#|$)",   # coverage's own, for a body of `...`
    r"^if __name__ == ['\"]__main__['\"]:",
]

# Run in the project's interpreter with coverage laid over it, so it holds to what Python 3.8 reads. It runs the tests
# under coverage, then writes the report. argv: the settings file, the report, the file that says how it ended.
INSIDE = r"""
import importlib.util, json, subprocess, sys
rc, out, status = sys.argv[1:4]
def end(**said):
    with open(status, "w") as f:
        json.dump(said, f)
    sys.exit(0)
if importlib.util.find_spec("pytest") is None:
    end(pytest=False)
args = ["-q", "-p", "no:cacheprovider"]
if importlib.util.find_spec("pytest_cov"):
    args.append("--no-cov")
if importlib.util.find_spec("xdist"):
    args += ["-n", "0"]
code = subprocess.call([sys.executable, "-m", "coverage", "run", "--rcfile=" + rc, "-m", "pytest"] + args)
if code:
    end(pytest=True, code=code)
import coverage
cov = coverage.Coverage(config_file=rc)
cov.combine()
cov.save()
cov.json_report(outfile=out)
# A changed file in a folder of which nothing ran, whose module this environment finds in another file: the tests
# ran a copy. The folder the run started in is left out of the search, as the copy is what an import finds without it.
import os
data = cov.get_data()
ran = {os.path.dirname(os.path.realpath(name)) for name in data.measured_files() if data.lines(name)}
here = os.path.realpath(os.getcwd())
sys.path[:] = [entry for entry in sys.path if entry and os.path.realpath(entry) != here]
copies = []
for path in sys.argv[4:]:
    if os.path.dirname(os.path.realpath(path)) in ran:
        continue
    parts = path[:-3].replace(os.sep, "/").split("/")
    if parts[-1] == "__init__":
        parts.pop()
    for at in range(len(parts) - 1):
        try:
            spec = importlib.util.find_spec(".".join(parts[at:]))
        except Exception:
            spec = None
        if spec and spec.origin and os.path.isfile(spec.origin):
            if os.path.realpath(spec.origin) != os.path.realpath(path):
                copies.append([path, spec.origin])
            break
end(pytest=True, code=0, version=coverage.__version__, copies=copies)
"""


def profile():
    with open(os.path.join(os.path.dirname(HERE), "profiles", "python", "profile.toml"), "rb") as f:
        return tomllib.load(f)


def sources():
    """The changed Python files that tests could run: not a test file, not generated, not a stub, and not in a
    project of its own below this one (a member of a uv workspace), whose own tests the sensor runs there."""
    data = profile()
    away = [*data.get("tests", []), *data.get("generated", []), *TOOL_FILES]
    return [path for path in untested.changed([".py"])
            if not any(globmatch(g, path) for g in away) and not nested(path, data.get("manifests", []))]


def nested(path, manifests):
    """Whether a folder between the project's and the file's holds a manifest of the profile."""
    folder = os.path.dirname(path)
    while folder:
        if any(glob.glob(os.path.join(glob.escape(folder), name)) for name in manifests):
            return True
        folder = os.path.dirname(folder)
    return False


def manager():
    """uv, poetry or pip: the first whose lockfile is in the project's folder or one above it."""
    for folder in ruff_check.folders():
        for name, lockfile in (("uv", "uv.lock"), ("poetry", "poetry.lock")):
            if os.path.isfile(os.path.join(folder, lockfile)):
                return name
    return "pip"


def settings(folder, files):
    """Rail's coverage settings, in a file of their own."""
    dirs = sorted({os.path.dirname(os.path.abspath(path)) for path in files})
    lines = ["[run]", f"data_file = {os.path.join(folder, 'data')}", "parallel = true", "branch = false",
             "patch = subprocess", "source =", *(f"    {d}" for d in dirs),
             "[report]", "ignore_errors = true", "exclude_lines =", *(f"    {e}" for e in EXCLUDE),
             "include =", *(f"    {os.path.abspath(path)}" for path in files)]
    path = os.path.join(folder, "coveragerc")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def spans(path):
    """{first line of a statement: its lines}, for each statement over several lines. A compound statement's lines
    are those of its header; comment and blank lines are left out."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        tree = ast.parse(text)
    except (OSError, SyntaxError, ValueError):
        return {}
    rows = text.splitlines()
    found = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        last = node.end_lineno or node.lineno
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.stmt):
            last = min(last, max(node.lineno, body[0].lineno - 1))
        if last > node.lineno:
            found[node.lineno] = [n for n in range(node.lineno, last + 1)
                                  if n <= len(rows) and rows[n - 1].strip() and not rows[n - 1].strip().startswith("#")]
    return found


def has_code(path):
    """Whether a file holds a statement beyond its docstring: one that holds none has no line to run."""
    try:
        with open(path, encoding="utf-8") as f:
            body = ast.parse(f.read()).body
    except (OSError, SyntaxError, ValueError):
        return False
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    return bool(body)


def read(report):
    """{path relative to the project's folder: {line: hits}} from coverage's JSON report."""
    here = os.path.realpath(".")
    hits = {}
    for name, entry in report["files"].items():
        path = os.path.relpath(os.path.realpath(os.path.join(here, name)), here)
        lines = {n: 1 for n in entry["executed_lines"]}
        missing = set(entry["missing_lines"])
        wide = spans(path) if missing else {}
        for n in missing:
            for m in wide.get(n, [n]):
                lines.setdefault(m, 0)
        hits[path] = lines
    return hits


def pytest_on_path():
    """`pytest==VERSION` for the pytest on PATH, which `uv run pytest` takes when the environment holds none."""
    if not shutil.which("pytest"):
        return None
    ran = subprocess.run(["pytest", "--version"], capture_output=True, text=True, errors="replace")
    words = (ran.stdout + ran.stderr).split()
    return f"pytest=={words[1]}" if len(words) > 1 and words[0] == "pytest" else None


def ended(status):
    """What the run inside said of how it ended; {} when it wrote nothing."""
    try:
        with open(status, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def main():
    files = sources()
    if not files:
        return 0
    if not shutil.which("uv"):
        print("uv is not on PATH; it lays coverage over the project's environment (rail provision installs it).",
              file=sys.stderr)
        return 127
    kind = manager()
    if kind == "uv":
        base = ["uv", "run", "--frozen"]
    else:
        python = basedpyright_check.interpreter(os.getcwd())
        if not python:
            print(f"No environment of the project was found: the {kind} project's setup makes one.", file=sys.stderr)
            return 2
        base = ["uv", "run", "--no-project", "--python", python]
    for spec in COVERAGE:
        base += ["--with", spec]
    # The project's own settings for coverage and pytest-cov are not read.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COVERAGE_", "COV_CORE_"))}
    env.pop("VIRTUAL_ENV", None)  # uv warns when it differs from the project's environment
    # A test that walks a set of strings runs one branch or another by the hash seed: with a seed of the run's own,
    # the same change would fail one time and pass the next.
    env.setdefault("PYTHONHASHSEED", "0")
    with tempfile.TemporaryDirectory(prefix="rail-untested-") as tmp:
        rc, out, status = settings(tmp, files), os.path.join(tmp, "coverage.json"), os.path.join(tmp, "status.json")
        command = [*base, "python", "-c", INSIDE, rc, out, status, *files]
        ran = subprocess.run(command, capture_output=True, text=True, errors="replace", env=env)
        said = ended(status)
        if said.get("pytest") is False:
            extra = pytest_on_path()
            if not extra:
                print("pytest is neither in the project's environment nor on PATH.", file=sys.stderr)
                return 2
            ran = subprocess.run([*base[:3], "--with", extra, *command[3:]], capture_output=True, text=True,
                                 errors="replace", env=env)
            said = ended(status)
        if ran.returncode or said.get("code") != 0:
            why = (f"the tests failed under coverage (pytest ended with {said['code']})" if said.get("code")
                   else f"coverage did not run (uv ended with {ran.returncode})")
            print(f"Nothing was measured: {why}.\n{ran.stdout[-3000:]}{ran.stderr[-3000:]}", file=sys.stderr)
            return 2
        if said.get("copies"):
            path, origin = said["copies"][0]
            print(f"Nothing was measured: the tests import the project from a copy in its environment, not from this"
                  f" checkout ({path} is loaded from {origin}). A change is then tested by nothing, in this sensor"
                  " or in verify. Install the project so that its environment points at the checkout: an editable"
                  " install (`pip install -e .`, `uv pip install -e .`), which the project's `setup` command should"
                  " make.", file=sys.stderr)
            return 2
        try:
            with open(out, encoding="utf-8") as f:
                hits = read(json.load(f))
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"coverage's report could not be read: {error}", file=sys.stderr)
            return 2
    # A file coverage lists none of was not parsed by it; one with code in it is reported whole.
    return untested.report(hits, files, unmeasured=[path for path in files if path not in hits and has_code(path)])


if __name__ == "__main__":
    sys.exit(main())
