"""The Python sensor `python-untested` (rail docs sensors): the lines a change adds that the project's tests did not
run.

    python3 "$RAIL_ENGINE/sensors/untested_python.py"

It runs pytest once under coverage.py, in the project's folder, and reads coverage's JSON report. Run in a project's
folder; prints `path:line: no test ran this line`, exits 0 for none, 1 for some, 3 when the tests failed under
coverage, 2 when the report could not be read, 127 when uv is missing. With `--tests` it is the run of the tests
`verify` asks for (untested.serve).

- **Which coverage.** The project's environment need not hold coverage, and adding it there would change the
  project. So uv lays a pinned coverage over the environment for this run only (`uv run --with`), which leaves the
  lockfile and the environment as they were: the project's own environment for a uv project, the interpreter of
  its `.venv` or poetry's for the others. The pin follows the interpreter, as coverage drops old Pythons. uv fetches
  it once from the package index and takes it from its cache after that.
- **Which tests.** pytest, as each manager's `verify` runs it: pytest reads the project's settings, so its
  `addopts`, its doctests and its test paths count. When the environment holds no pytest, `uv run pytest` takes the
  one on PATH, so that version is laid over too. pytest-cov is told not to start a second coverage, and
  pytest-xdist to run in one process, so that coverage sees each test.
- **A project's own test command.** Where the project's [[projects]] entry replaces verify, the tests are the
  command its `tests` names (RAIL_TESTS), run as it is. Every Python that command starts loads coverage as it
  starts: a `sitecustomize` of Rail's and the folder coverage was laid into are put on `PYTHONPATH`, and
  `COVERAGE_PROCESS_START` names Rail's settings. So a command that runs pytest through uv, through a script or
  on several processes is measured, and so is one that runs unittest. A project with a `sitecustomize` of its own
  loses it for this run.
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
sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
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
# pytest starts as the project's own test command starts it: as a module (`python -m pytest`, which puts the folder
# the run starts in on the import path) where RAIL_PYTEST_FILE is not set, and else from the file it names, which
# puts nothing of the project there, as the `pytest` program does.
INSIDE = r"""
import importlib.util, json, os, subprocess, sys
rc, out, status = sys.argv[1:4]
def end(**said):
    with open(status, "w") as f:
        json.dump(said, f)
    sys.exit(0)
own = os.environ.pop("RAIL_TESTS", "")
if own:
    # The project's own test command: every Python it starts loads coverage as it starts, through a sitecustomize
    # on the import path and coverage's own switch for that (COVERAGE_PROCESS_START), from the folder coverage was
    # laid into. Nothing is written into the project's environment.
    import coverage
    hook = os.path.join(os.path.dirname(rc), "hook")
    os.makedirs(hook)
    with open(os.path.join(hook, "sitecustomize.py"), "w") as f:
        f.write("import coverage\ncoverage.process_startup()\n")
    env = dict(os.environ, COVERAGE_PROCESS_START=rc)
    env["PYTHONPATH"] = os.pathsep.join(
        [hook, os.path.dirname(os.path.dirname(coverage.__file__))] + [p for p in [env.get("PYTHONPATH")] if p])
    if importlib.util.find_spec("pytest_cov"):
        env["PYTEST_ADDOPTS"] = (env.get("PYTEST_ADDOPTS", "") + " --no-cov").strip()
    code = subprocess.call(["bash", "-o", "pipefail", "-c", own], env=env)
    if code:
        end(pytest=True, code=code)
elif importlib.util.find_spec("pytest") is None:
    end(pytest=False)
else:
    args = ["-q", "-p", "no:cacheprovider"]
    if importlib.util.find_spec("pytest_cov"):
        args.append("--no-cov")
    if importlib.util.find_spec("xdist"):
        args += ["-n", "0"]
    start = [os.environ["RAIL_PYTEST_FILE"]] if os.environ.get("RAIL_PYTEST_FILE") else ["-m", "pytest"]
    code = subprocess.call([sys.executable, "-m", "coverage", "run", "--rcfile=" + rc] + start + args)
    if code:
        end(pytest=True, code=code)
import coverage
cov = coverage.Coverage(config_file=rc)
cov.combine()
cov.save()
cov.json_report(outfile=out)
# A changed file in a folder of which nothing ran, whose module this environment finds in another file: the tests
# ran a copy. The folder the run started in is left out of the search, as the copy is what an import finds without it.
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


def settings(folder, files, patch=True):
    """Rail's coverage settings, in a file of their own. Without `patch`, coverage does not arrange for the
    subprocesses itself (it writes a .pth file into the environment for that): the run of the project's own test
    command reaches every Python through the environment's variables already."""
    dirs = sorted({os.path.dirname(os.path.abspath(path)) for path in files})
    lines = ["[run]", f"data_file = {os.path.join(folder, 'data')}", "parallel = true", "branch = false",
             *(["patch = subprocess"] if patch else []), "source =", *(f"    {d}" for d in dirs),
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


GATES = ("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", ".pytest.ini")


def own_coverage():
    """Whether the project's pytest settings start a coverage of their own (`--cov` in a settings file here or in a
    folder above). The sensor switches pytest-cov off for its run, and with it a `--cov-fail-under` the project
    set, so its run would pass where the project's own fails."""
    if "--cov" in os.environ.get("PYTEST_ADDOPTS", ""):
        return True
    for folder in ruff_check.folders():
        for name in GATES:
            try:
                with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
                    if "--cov" in f.read():
                        return True
            except OSError:
                pass
    return False


def main():
    files = sources()
    if not files:
        return 0
    if untested.serving() and own_coverage():
        return None  # the run with coverage on would not be the project's own test run: verify runs that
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
        own = untested.own_tests()
        rc = settings(tmp, files, patch=not own)
        out, status = os.path.join(tmp, "coverage.json"), os.path.join(tmp, "status.json")
        if kind != "pip":  # uv and poetry run the `pytest` program; a pip project's verify runs `python -m pytest`
            start = os.path.join(tmp, "start", "rail_pytest.py")
            os.makedirs(os.path.dirname(start))
            with open(start, "w", encoding="utf-8") as f:
                f.write("import sys\n\nimport pytest\n\nsys.exit(pytest.main())\n")
            env["RAIL_PYTEST_FILE"] = start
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
        if "code" in said:
            untested.ran(said["code"], ran.stdout + ran.stderr)
        if said.get("code"):
            return untested.tests_failed(own or ("uv run pytest -q" if kind == "uv" else "pytest -q"),
                                         ran.stdout + ran.stderr)
        if ran.returncode or said.get("code") != 0:
            print(f"Nothing was measured: coverage did not run (uv ended with {ran.returncode}).\n"
                  f"{ran.stdout[-3000:]}{ran.stderr[-3000:]}", file=sys.stderr)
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
    sys.exit(untested.serve("python-untested", main))
