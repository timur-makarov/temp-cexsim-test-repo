#!/usr/bin/env python3
"""The Python sensor `python-undeclared` (rail docs sensors): an import of a package the project does not declare.

deptry, at the version Rail's list names, run with the Python of the project's own environment, which its `setup`
made: only there can it tell which package an import belongs to (`yaml` is `pyyaml`), and which packages are
installed only because another one needs them. One finding a line, `path:line:col: CODE message`; exit 0 for none,
1 for some, 2 when deptry failed.

- DEP001: the code imports a package the project's manifest does not name. It runs on this machine only if
  something else installed the package, or not at all.
- DEP003: the package is installed only because a declared one depends on it, and goes when that one drops it.
- DEP004: the package is declared for development only, and code outside the tests imports it.

A declared package that nothing imports (DEP002) is not reported: a plugin or a command-line tool is declared and
never imported. The project's own packages are the folders and modules under its folder, `src`, and the paths its
pytest settings name.
"""

import json
import os
import subprocess
import sys
import tempfile
import tomllib

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import basedpyright_check  # noqa: E402
import common  # noqa: E402
import ruff_check  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CODES = ("DEP001", "DEP003", "DEP004")


def version():
    """The deptry of Rail's list."""
    with open(os.path.join(os.path.dirname(HERE), "tools.toml"), "rb") as f:
        return tomllib.load(f)["deptry"]["version"]


def own(start):
    """The names the project's own code is imported under."""
    pyproject = ruff_check.read_toml(os.path.join(start, "pyproject.toml"))
    pytest = ((pyproject.get("tool") or {}).get("pytest") or {}).get("ini_options") or {}
    roots = [".", "src", *[p for p in pytest.get("pythonpath") or [] if isinstance(p, str)]]
    names = set()
    for root in roots:
        folder = os.path.join(start, root)
        if not os.path.isdir(folder):
            continue
        for entry in os.scandir(folder):
            if entry.name.startswith((".", "_")) or common.skipped(entry.name + "/"):
                continue
            if entry.is_file() and entry.name.endswith(".py"):
                names.add(entry.name[:-3])
            elif entry.is_dir() and any(name.endswith(".py") for name in os.listdir(entry.path)):
                names.add(entry.name)
    return sorted(name for name in names if name.isidentifier())


def main():
    start = os.getcwd()
    if not os.path.isfile("pyproject.toml") and not os.path.isfile("requirements.txt"):
        return 0  # nothing declares a dependency here
    python = basedpyright_check.interpreter(start)
    if not python:
        print("deptry_check: the project has no environment yet (no .venv, no VIRTUAL_ENV, no poetry environment):"
              " its setup makes one", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "deptry.json")
        command = ["uv", "run", "--quiet", "--no-project", "--python", python, "--with", f"deptry=={version()}",
                   "deptry", ".", "--json-output", out, "--ignore", "DEP002"]
        for name in own(start):
            command += ["--known-first-party", name]
        try:
            ran = subprocess.run(command, capture_output=True, text=True, errors="replace")
        except FileNotFoundError:
            print("deptry_check: uv is not on PATH", file=sys.stderr)
            return 127
        if ran.returncode not in (0, 1) or not os.path.isfile(out):
            sys.stderr.write(ran.stdout + ran.stderr)
            return 2
        with open(out, encoding="utf-8") as f:
            found = json.load(f)
    rows = []
    for x in found:
        code, where = x["error"]["code"], x["location"]
        if code in CODES and where.get("line"):
            rows.append((os.path.normpath(where["file"]), where["line"], where.get("column") or 1,
                         f"{code} {x['error']['message']}"))
    for path, line, column, said in sorted(set(rows)):
        print(f"{path}:{line}:{column}: {said}")
    return 1 if rows else 0


if __name__ == "__main__":
    sys.exit(main())
