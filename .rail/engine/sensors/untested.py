"""What the `LANGUAGE-untested` sensors share (rail docs sensors): the lines of the files a change touches that the
project's tests did not run. A language's script runs the tests with coverage on, reads what the tool wrote into
{file: {line: hits}}, and hands that to `report`. The engine keeps the findings that are on lines the change adds.

A line counts as run when any part of it ran. A line the tool does not list is no code (a comment, a blank line,
a declaration) and is never reported.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

SAID = "no test ran this line"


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
