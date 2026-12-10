#!/usr/bin/env python3
"""Rail's typescript-lint sensor (rail docs sensors), and the profile's lint fix. oxlint with Rail's settings and none
of the project's: the files are named one by one, so no ignore file of the project hides one.

The rules that need types (oxlint's typeAware, run by tsgolint) read a file through the tsconfig.json that takes it
in. A file that none takes in gets a made-up program with default options, where an import the project's settings
resolve has no type, and the rules then report nonsense. So the rules that need types run on the files the
project's tsconfig takes in (tsc --listFilesOnly), and every other file, or every file of a project with no
tsconfig.json, gets the rest of the rules (oxlint-untyped.json).

The sensor prints oxlint's own lines, `path:line:column: message [Error/plugin(rule)]`, and exits 0 for none, 1 for
some, and 2 when oxlint failed: oxlint exits 1 for a bad config or a missing tsgolint too, so an exit 1 with no
finding is a failure.

With --fix FILES it applies oxlint's safe fixes (--fix, not --fix-suggestions or --fix-dangerously) to those files,
with the rules that need no types, and exits 0 unless oxlint failed.

usage: oxlint.py [--fix FILES...]
"""

import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import tsc as tscmod  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TYPED, UNTYPED = os.path.join(HERE, "oxlint.json"), os.path.join(HERE, "oxlint-untyped.json")
CODE = ("*.ts", "*.tsx", "*.mts", "*.cts", "*.js", "*.jsx", "*.mjs", "*.cjs")
FINDING = re.compile(r"^\S.*:\d+:\d+: ")
BATCH = 4000  # files on one command line


def files():
    """The code files of the project's folder that git tracks, or does not ignore, from here."""
    names = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *CODE],
                           capture_output=True, text=True, errors="replace").stdout.split("\0")
    return sorted({n for n in names if n and not common.skipped(n) and os.path.isfile(n)})


def oxlint(config, paths, *more):
    """(exit code, output) of oxlint over the paths, in batches; the worst exit code."""
    code, output = 0, ""
    for i in range(0, len(paths), BATCH):
        try:
            done = subprocess.run(["oxlint", "-c", config, "--disable-nested-config", "--no-ignore", *more,
                                   *paths[i:i + BATCH]], capture_output=True, text=True, errors="replace")
        except FileNotFoundError:
            return 127, "oxlint is not on PATH\n"
        code, output = max(code, done.returncode), output + done.stdout + done.stderr
    return code, output


def fix(paths):
    code, output = oxlint(UNTYPED, paths, "--fix", "--format", "unix")
    if code > 1 or (code == 1 and not any(FINDING.match(line) for line in output.splitlines())):
        sys.stdout.write(output)
        return 127 if code == 127 else 2
    return 0


def main(argv):
    if argv[:1] == ["--fix"]:
        return fix(argv[1:]) if argv[1:] else 0
    every = files()
    if not every:
        return 0
    typed = set()
    if os.path.isfile(tscmod.CONFIG):
        tsc = tscmod.find()
        if tsc:
            typed = tscmod.program(tsc) & set(every)
        else:
            print("typescript-lint: no tsc to list the files the tsconfig.json takes in; the rules that need types"
                  " did not run")
    found, failed = [], 0
    for config, paths in ((TYPED, sorted(typed)), (UNTYPED, [p for p in every if p not in typed])):
        if not paths:
            continue
        code, output = oxlint(config, paths, "--format", "unix")
        lines = [line for line in output.splitlines() if FINDING.match(line)]
        if code not in (0, 1) or (code == 1 and not lines):
            sys.stdout.write(output)
            failed = 127 if code == 127 else 2
        found += lines
    if failed:
        return failed
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
