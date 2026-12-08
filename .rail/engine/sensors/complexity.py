#!/usr/bin/env python3
"""Rail's complexity sensor (rail docs sensors): a function this change takes over the cap of cyclomatic
complexity, or one that was over it already and that the change makes much worse. One violation a line,
`path:start-end: message`, and exit 1 with any.

lizard counts the branches of each function of the files the change touches, in the text they have now and in the
text they had at the start of the change. A function over the cap is reported when it is new, when it was at or
under the cap before, or when the change adds `--grow` or more to it. One that was over the cap and gets a branch
or two more is not: on past commits of eight open-source projects, that alone failed up to one merged change in
ten, most of them bug fixes (tests/past_commits.py).

usage: complexity.py [--cap N] [--grow N]
"""

import csv
import io
import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

CAP, GROW = 25, 5
# The languages lizard reads, by file ending.
ENDINGS = (".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".rs", ".go", ".java", ".kt", ".kts",
           ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".scala", ".lua")


def counted(paths, cwd):
    """{path: [(function, complexity, start, end)]} as lizard counts the files, in the order they stand in."""
    if not paths:
        return {}
    ran = subprocess.run(["lizard", "--csv", *paths], cwd=cwd, capture_output=True, text=True, errors="replace")
    if ran.returncode not in (0, 1):  # 1: lizard's own warning threshold, which this sensor does not use
        sys.stderr.write(ran.stderr)
        sys.exit(2 if ran.returncode != 127 else 127)
    found = {}
    for row in csv.reader(io.StringIO(ran.stdout)):
        if len(row) < 11 or not row[1].isdigit():
            continue
        found.setdefault(os.path.normpath(row[6]), []).append((row[7], int(row[1]), int(row[9]), int(row[10])))
    return found


def main(argv):
    cap = int(argv[argv.index("--cap") + 1]) if "--cap" in argv else CAP
    grow = int(argv[argv.index("--grow") + 1]) if "--grow" in argv else GROW
    start = common.base()
    paths = [p for p in common.changed(start) if p.endswith(ENDINGS)]
    now = counted(paths, ".")
    over = {path: [f for f in functions if f[1] > cap] for path, functions in now.items()}
    over = {path: functions for path, functions in over.items() if functions}
    if not over:
        return 0
    with tempfile.TemporaryDirectory(prefix="rail-complexity-") as tmp:
        old = []
        for path in over:
            text = common.before(start, path)
            if text is not None:
                os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
                with open(os.path.join(tmp, path), "wb") as f:
                    f.write(text)
                old.append(path)
        was = counted(old, tmp)
    failed = 0
    for path, functions in sorted(over.items()):
        hunks = common.hunks(start, path)
        for name, complexity, first, last in functions:
            before = earlier(was.get(os.path.normpath(path), []), hunks, name, first, last)
            if before is not None and before > cap and complexity - before < grow:
                continue
            grew = f"it was {before} before this change" if before is not None else "the function is new"
            print(f"{path}:{first}-{last}: function {name} has a cyclomatic complexity of {complexity}, over the cap"
                  f" of {cap} ({grew})")
            failed += 1
    return 1 if failed else 0


def earlier(old, hunks, name, first, last):
    """The complexity the function had at the start of the change, or None for a new one. A name is no key: a file
    may hold twenty methods called `parse`. The function before is the one that held the lines this one kept: the
    smallest function of the old text around the first of its lines that the change did not add, of the same name
    where one is."""
    if hunks is None:
        return None
    for n in range(first, last + 1):
        was = common.line_before(hunks, n)
        if was is None:
            continue
        around = sorted((f for f in old if f[2] <= was <= f[3]), key=lambda f: (f[0] != name, f[3] - f[2]))
        return around[0][1] if around else None
    return None


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
