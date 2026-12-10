#!/usr/bin/env python3
"""The Python sensor `python-types` (rail docs sensors): basedpyright with Rail's settings, basedpyright.json beside
this file, over the project's Python files, with the imports resolved from the project's own environment. One
finding a line, `path:line:col: message (rule)`; exit 0 for none, 1 for some, 2 when basedpyright failed.

The settings go into a config file in a folder of its own outside the project, so no commit can pick it up, and
basedpyright reads that file alone (-p): the project's pyrightconfig.json, its [tool.basedpyright] and its
baseline loosen nothing. Of the project's own settings only those that say where its code and stubs are are taken
over (extraPaths, stubPath, the roots and paths of executionEnvironments), as they are paths and loosen no rule.
The Python version is the lowest the project declares, as for ruff (ruff_check.py), and not that of the
environment's interpreter: code that imports what 3.12 added fails on the 3.11 the project says it runs on.

The files are those git tracks or would track, less Rail's and the agent's, and less the folders of the members of
a uv workspace at the project's folder: each member is a project of its own, checked in its own folder.

basedpyright has no setting that makes it ignore a `# pyright:` comment: one can turn a rule off for a line or a
file, or lower a file's mode. So each such comment but `# pyright: strict` is reported as a finding of its own.
"""

import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import ruff_check  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
COMMENT = re.compile(r"#\s*pyright\s*:\s*(?!strict\s*(?:#|$))(\S.*)")
SHOWN = ("error", "warning")


def interpreter(start):
    """The Python of the project's environment: a `.venv` in its folder or above it (uv, pip, and poetry with its
    venv in the project), the one `VIRTUAL_ENV` names, or poetry's. None leaves basedpyright to find one."""
    for folder in ruff_check.folders():
        found = os.path.join(folder, ".venv", "bin", "python")
        if os.path.isfile(found):
            return found
    if os.environ.get("VIRTUAL_ENV"):
        return os.path.join(os.environ["VIRTUAL_ENV"], "bin", "python")
    if shutil.which("poetry") and any(os.path.isfile(os.path.join(f, "poetry.lock")) for f in ruff_check.folders()):
        ran = subprocess.run(["poetry", "env", "info", "--executable"], cwd=start, capture_output=True, text=True)
        if ran.returncode == 0 and ran.stdout.strip():
            return ran.stdout.strip()
    return None


def own_settings(start):
    """The project's own basedpyright settings: pyrightconfig.json, else [tool.basedpyright] or [tool.pyright]."""
    path = os.path.join(start, "pyrightconfig.json")
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                # The file may hold // comments, which json does not read.
                return json.loads(re.sub(r"^\s*//.*$", "", f.read(), flags=re.M))
        except (OSError, ValueError):
            return {}
    tool = ruff_check.read_toml(os.path.join(start, "pyproject.toml")).get("tool") or {}
    return tool.get("basedpyright") or tool.get("pyright") or {}


def paths(start, own):
    """The settings that say where the code is: extraPaths, stubPath and executionEnvironments, made absolute."""
    def absolute(items):
        return [os.path.normpath(os.path.join(start, p)) for p in items if isinstance(p, str)]

    # With no paths of its own, basedpyright looks in `src` too.
    src = ["src"] if os.path.isdir(os.path.join(start, "src")) else []
    extra = absolute(own.get("extraPaths") or []) or absolute(src)
    found = {"extraPaths": extra}
    if isinstance(own.get("stubPath"), str):
        found["stubPath"] = absolute([own["stubPath"]])[0]
    environments = []
    for env in own.get("executionEnvironments") or []:
        if isinstance(env, dict) and isinstance(env.get("root"), str):
            environments.append({"root": absolute([env["root"]])[0],
                                 "extraPaths": absolute(env.get("extraPaths") or []) or extra})
    # The project's folder last: a file in no root of the project's own resolves its imports from there.
    found["executionEnvironments"] = [*environments, {"root": start, "extraPaths": extra}]
    return found


def members(start):
    """The folders of the members of a uv workspace whose root is the project's folder, relative to it."""
    tool = ruff_check.read_toml(os.path.join(start, "pyproject.toml")).get("tool") or {}
    space = (tool.get("uv") or {}).get("workspace") or {}
    include, exclude = space.get("members") or [], space.get("exclude") or []
    if not include:
        return []
    found = []
    for folder, names, files in os.walk(start):
        names[:] = [n for n in names if not n.startswith(".") and n not in ("node_modules", "__pycache__")]
        rel = os.path.relpath(folder, start).replace(os.sep, "/")
        if rel != "." and "pyproject.toml" in files and any(fnmatch.fnmatchcase(rel, g) for g in include) \
                and not any(fnmatch.fnmatchcase(rel, g) for g in exclude):
            found.append(rel)
    return found


def sources(start):
    """The project's Python files, relative to its folder."""
    names = common.git("ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "*.py", "*.pyi")
    names = names.split("\0")
    away = members(start)
    return sorted({n for n in names if n and not common.skipped(n) and os.path.isfile(n)
                   and not any(n.startswith(m + "/") for m in away)})


def comments(files):
    """`path:line:col: message` for each `# pyright:` comment that can loosen the check."""
    found = []
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            m = COMMENT.search(line)
            if m:
                found.append(f"{path}:{n}:{m.start() + 1}: a `# pyright: {m.group(1).strip()}` comment turns the"
                             " type check down here, and basedpyright can't be told to ignore it (pyright-comment)")
    return found


def main():
    start = os.path.realpath(os.getcwd())
    files = sources(start)
    if not files:
        return 0
    with open(os.path.join(HERE, "basedpyright.json"), encoding="utf-8") as f:
        settings = json.load(f)
    settings |= paths(start, own_settings(start))
    settings["include"] = [os.path.join(start, n) for n in files]
    target = ruff_check.declared()
    if target:
        settings["pythonVersion"] = f"{target[2]}.{target[3:]}"
    python = interpreter(start)
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}  # it would print annotations, not JSON
    with tempfile.TemporaryDirectory(prefix="rail-basedpyright-") as tmp:
        config = os.path.join(tmp, "pyrightconfig.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump(settings, f)
        command = ["basedpyright", "-p", config, "--outputjson", *(["--pythonpath", python] if python else [])]
        try:
            ran = subprocess.run(command, cwd=start, capture_output=True, text=True, errors="replace", env=env)
        except OSError as error:
            sys.stderr.write(f"basedpyright: {error}\n")
            return 127
    try:
        report = json.loads(ran.stdout)
    except ValueError:
        report = None
    if ran.returncode not in (0, 1) or not isinstance(report, dict):
        sys.stderr.write(ran.stdout[-4000:] + ran.stderr[-4000:])
        return 2
    found = []
    for item in report.get("generalDiagnostics") or []:
        if item.get("severity") not in SHOWN or not item.get("file"):
            continue
        at = (item.get("range") or {}).get("start") or {}
        message = "; ".join(part.strip() for part in str(item.get("message", "")).splitlines() if part.strip())
        rule = f" ({item['rule']})" if item.get("rule") else ""
        path = os.path.relpath(item["file"], start)
        found.append(f"{path}:{int(at.get('line', 0)) + 1}:{int(at.get('character', 0)) + 1}: {message}{rule}")
    found += comments(files)
    if found:
        print("\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
