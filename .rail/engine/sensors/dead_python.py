"""Python code that nothing refers to (rail docs sensors).

    python3 "$RAIL_ENGINE/sensors/dead_python.py"

vulture lists what it takes for unused, and alone it is mostly wrong: it cannot see a call through a framework, a
name in a template or a string, or an entry point a settings file names. So a finding is kept only when its name
is written nowhere else in the repository, in any tracked file: then nothing can refer to it by name. What a
decorator registers is left out, since the decorator is the caller. Unused imports and code after a return are
ruff's to report.

The sensor compares with the base (`compare = "base"`): only what a change leaves unused fails, and the message
holds no line number and no score, so it reads the same on both sides. Run in a project's folder; exits 1 with
findings.
"""

import collections
import glob
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

# A variable or an attribute nothing reads is left out: on real projects most were settings a tool reads by name
# (a docs build's conf.py) or constants that are a library's public names.
KINDS = ("function", "method", "class", "property")
FOUND = re.compile(r"^(?P<path>.+?):(?P<line>\d+): unused (?P<kind>\w+) '(?P<name>[^']+)' \(\d+% confidence")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
LARGEST = 2_000_000  # bytes: a larger file is data, and no name in it is a reference


def written():
    """How often each name is written in the repository's tracked files, the file that defines it included."""
    top = common.git("rev-parse", "--show-toplevel").strip()
    counts = collections.Counter()
    for name in common.git("-C", top, "ls-files", "-z").split("\0"):
        path = os.path.join(top, name)
        if not name or common.skipped(name) or not os.path.isfile(path) or os.path.getsize(path) > LARGEST:
            continue
        with open(path, encoding="utf-8", errors="ignore") as f:
            counts.update(WORD.findall(f.read()))
    return counts


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    # vulture matches a pattern against the whole path of a file, so each names this folder: a bare `.claude` would
    # leave out every file of a ticket's worktree, which is inside a folder of that name.
    cwd = glob.escape(os.getcwd())
    exclude = [f"{cwd}/{at}{part}*" for part in common.SKIP for at in ("", "*/")]
    # An empty settings file of Rail's own: the project's [tool.vulture] could switch the findings off.
    done = subprocess.run(["vulture", ".", "--min-confidence", "60", "--ignore-decorators", "@*",
                           "--config", os.path.join(here, "vulture.toml"),
                           "--exclude", ",".join(exclude)],
                          capture_output=True, text=True, errors="replace")
    if done.returncode not in (0, 3):  # 3: it found something; 1 and 2: a file it could not read, or its options
        print(done.stdout[-2000:] + done.stderr[-2000:], file=sys.stderr)
        return 2
    found = [m for m in map(FOUND.match, done.stdout.splitlines()) if m and m.group("kind") in KINDS]
    if not found:
        return 0
    counts = written()
    kept = [m for m in found if counts[m.group("name")] <= 1]
    for m in kept:
        print(f"{os.path.normpath(m.group('path'))}:{m.group('line')}: nothing refers to the {m.group('kind')}"
              f" '{m.group('name')}'")
    return 1 if kept else 0


if __name__ == "__main__":
    sys.exit(main())
