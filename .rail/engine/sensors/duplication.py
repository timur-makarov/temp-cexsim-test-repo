#!/usr/bin/env python3
"""Rail's duplication sensor (rail docs sensors): code this change adds that stands somewhere else too. One
violation a line, `path:start-end: message`, and exit 1 with any.

jscpd compares every source file of the tree, so a copy of code that was there before is found. Each pair it finds
is printed for each side that the change wrote: the whole side when more than half of its lines are lines the
change adds, and otherwise each run of added lines inside it that is as long as a copy (--min-lines) and replaced
fewer than half as many old lines, alone. jscpd joins a pasted function to the old copies around it into one pair, which is
mostly old lines; the run still names it. Two old copies fail nothing, nor does a line edited inside one of them,
nor lines rewritten in place inside both, and the engine drops code that was only moved.

usage: duplication.py [--min-tokens N] [--min-lines N]
"""

import json
import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

MIN_TOKENS, MIN_LINES = 50, 10
# Source code only: a second copy of a config block, a table of data or a page of text is no finding.
FORMATS = ("python,javascript,jsx,typescript,tsx,rust,go,java,kotlin,c,cpp,csharp,ruby,php,swift,scala,lua,dart,"
           "elixir,bash")


def option(argv, name, default):
    return argv[argv.index(name) + 1] if name in argv else str(default)


def added_runs(start, path):
    """The runs of lines the change adds to a file, each (first, last, how many old lines it replaced); None when
    every line is new."""
    found = common.hunks(start, path)
    if found is None:
        return None
    return [(first, first + count - 1, replaced) for _, replaced, first, count in found if count]


def written(mine, runs, least, lines):
    """What the change wrote of one side of a pair, as (first, last, words). The whole side when every line is new
    or more than half are; else each run of added lines inside it of `least` lines or more that replaced fewer than
    half as many old lines: a copy jscpd joined to old code around it. A line edited inside one of two old copies is
    too short a run, and a block rewritten in place inside both replaced as many lines as it adds."""
    first, last = mine["start"], mine["end"]
    size = last - first + 1
    if runs is None:
        return [(first, last, f"these {lines or size} lines are also")]
    inside = [(max(a, first), min(b, last), replaced) for a, b, replaced in runs if a <= last and b >= first]
    if 2 * sum(b - a + 1 for a, b, _ in inside) > size:
        return [(first, last, f"these {lines or size} lines are also")]
    return [(a, b, f"these {b - a + 1} added lines are part of {size} lines at {first}-{last}, also")
            for a, b, replaced in inside if b - a + 1 >= max(least, 2 * replaced + 1)]


def main(argv):
    touched = set(common.changed(common.base()))
    if not touched:
        return 0
    with tempfile.TemporaryDirectory(prefix="rail-duplication-") as tmp:
        ran = subprocess.run(
            ["jscpd", "--min-tokens", option(argv, "--min-tokens", MIN_TOKENS),
             "--min-lines", option(argv, "--min-lines", MIN_LINES), "--format", FORMATS,
             "--ignore", ",".join(f"**/{part}**" for part in common.SKIP),
             "--reporters", "json", "--output", tmp, "--silent", "--no-tips", "."],
            capture_output=True, text=True, errors="replace")
        report = os.path.join(tmp, "jscpd-report.json")
        if ran.returncode != 0 or not os.path.exists(report):
            sys.stderr.write(ran.stdout + ran.stderr)
            return 127 if ran.returncode == 127 else 2
        with open(report, encoding="utf-8") as f:
            pairs = json.load(f).get("duplicates") or []
    failed, start, runs, seen = 0, common.base(), {}, set()
    least = int(option(argv, "--min-lines", MIN_LINES))
    for pair in pairs:
        sides = [pair["firstFile"], pair["secondFile"]]
        for mine, other in (sides, sides[::-1]):
            path = os.path.normpath(mine["name"])
            if path not in touched:
                continue
            if path not in runs:
                runs[path] = added_runs(start, path)
            for first, last, words in written(mine, runs[path], least, pair.get("lines")):
                if (path, first, last) in seen:
                    continue
                seen.add((path, first, last))
                print(f"{path}:{first}-{last}: {words} at {os.path.normpath(other['name'])}:{other['start']}-"
                      f"{other['end']}")
                failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
