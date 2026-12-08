#!/usr/bin/env python3
"""The Go sensor `go-untested` (rail docs sensors): the lines of the Go files a change touches that no test of the
module ran. One finding a line, `path:line: no test ran this line`; exit 0 for none, 1 for some, 3 when the tests
failed or did not build with coverage on, 2 when the coverage profile could not be read, 127 when go is missing.

It runs `go test -covermode=set -coverpkg=./... -coverprofile=FILE ./...` in the module's folder. `-coverpkg=./...`
measures every package of the module in every test binary, so a function that only another package's test calls
counts as run: the question is whether a test ran the line, not whose test. It costs a build of each test binary
with all the module's packages instrumented, and the profile names a block once for each binary, which is read as
run when any of them ran it. `-race` is left out: `verify` ran the same tests with it and they passed, and it
would double the time and force the slower atomic counters. With `--tests` the script is the run of the tests
`verify` asks for (untested.serve): then it runs them as `verify` does, counted and with `-race`, and so with the
atomic counters. Where the project's [[projects]] entry replaces verify, the tests are the command its `tests`
names (RAIL_TESTS), with the same three flags handed to its `go test` through GOFLAGS; a command that names
`-coverprofile` itself, or runs `go test` more than once, leaves a profile of part of the tests.

The profile names blocks of statements, `import/path/file.go:startLine.startCol,endLine.endCol statements count`.
A line counts as run when any block that touches it ran. A block's range also holds the blank lines, comments and
closing braces between its statements: those are no code and never reported, and neither is a line that holds
only closing brackets, which the tool puts in a block or not depending on what follows it (an `if` block's `}` is,
a function's last `}` after it is not). Neither is an empty function, which has no statement to run, nor the body
of a `main` package's `func main`, which no test can call.

A line that only hands an error up is never reported: `return err`, with nothing but zero values and names
before it, as the whole body of `if err != nil {` (or of `if ...; err != nil {`). It holds no logic of its own, and
it is what Rust writes as `?` on the line of the call, which counts as run with the call. Many such checks guard a
call that cannot fail with the values it is given, and the linter refuses a dropped error, so the check can be
neither tested nor deleted. A return that wraps the error, logs, or cleans up first is code and is reported.

A file of a package the profile names no block of (a Go older than 1.22 writes none for a package with no test
file) has each code line of its functions reported. A file that the build leaves out on this machine (a build
tag, `_windows.go`) is measured by nothing here and passed over.

The files are the changed Go files of the module, less test files and generated ones (the profile's `tests` and
`generated` globs, and a `// Code generated ... DO NOT EDIT.` line) and less those of a module in a folder below.
"""

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import untested  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BLOCK = re.compile(r"^(.+):(\d+)\.\d+,(\d+)\.\d+ (\d+) (\d+)$")
GENERATED = re.compile(r"^// Code generated .* DO NOT EDIT\.$", re.M)
CLOSERS = set("})],;")
STRING = re.compile(r'"(?:\\.|[^"\\])*"|`[^`]*`|\'(?:\\.|[^\'\\])*\'')


def globs():
    """The profile's globs of test files and generated files."""
    with open(os.path.join(os.path.dirname(HERE), "profiles", "go", "profile.toml"), "rb") as f:
        profile = tomllib.load(f)
    return profile["tests"] + profile["generated"]


def matches(path, patterns):
    return any(fnmatch.fnmatch(path, g) or (g.startswith("**/") and fnmatch.fnmatch(path, g[3:]))
               for g in patterns)


def module_path():
    with open("go.mod", encoding="utf-8") as f:
        for line in f:
            words = line.split("//")[0].split()
            if len(words) == 2 and words[0] == "module":
                return words[1].strip('"`')
    raise ValueError("go.mod names no module")


def nested(path):
    """Whether the file is in a module of a folder below this one: that module is a project of its own."""
    folder = os.path.dirname(path)
    while folder:
        if os.path.isfile(os.path.join(folder, "go.mod")):
            return True
        folder = os.path.dirname(folder)
    return False


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def measured_files():
    """The changed Go files this sensor answers for."""
    patterns = globs()
    found = []
    for path in untested.changed([".go"]):
        if matches(path, patterns) or nested(path) or GENERATED.search(read(path).split("\npackage ", 1)[0]):
            continue
        found.append(path)
    return found


def code_lines(text):
    """For each line (from 1), the characters of it that are code: what is outside comments, with a string's
    characters kept (a line inside a raw string is code)."""
    lines, current, state, i = [], [], None, 0
    while i < len(text):
        c = text[i]
        if c == "\n":
            lines.append("".join(current))
            current = []
            if state == "line":
                state = None
            i += 1
            continue
        if state == "line":
            pass
        elif state == "block":
            if text.startswith("*/", i):
                state = None
                i += 2
                continue
        elif state in ('"', "'"):
            current.append(c)
            if c == "\\":
                if i + 1 < len(text) and text[i + 1] != "\n":
                    current.append(text[i + 1])
                i += 2
                continue
            if c == state:
                state = None
        elif state == "`":
            current.append(c)
            if c == "`":
                state = None
        elif text.startswith("//", i):
            state = "line"
        elif text.startswith("/*", i):
            state = "block"
            i += 2
            continue
        else:
            current.append(c)
            if c in "\"'`":
                state = c
        i += 1
    lines.append("".join(current))
    return lines


def is_code(line):
    """A line that holds more than blanks and closing brackets."""
    return bool(set(line.strip()) - CLOSERS - {" ", "\t"})


def functions(code):
    """[(name, whether it is a method, first line, last line)] of the file's top-level functions with a body, from
    gofmt's layout: the declaration starts its line, and the body ends where its braces close."""
    found, at = [], 0
    while at < len(code):
        start = re.match(r"func\b\s*(\([^)]*\)\s*)?(\w+)?", code[at])
        if not start:
            at += 1
            continue
        depth, opened, end = 0, False, at
        while end < len(code):
            bare = STRING.sub("", code[end])
            depth += bare.count("{") - bare.count("}")
            opened = opened or "{" in bare
            if opened and depth <= 0:
                break
            if end > at and not opened and re.match(r"(func|type|var|const|import)\b", code[end]):
                end = None
                break
            end += 1
        if end is None or end >= len(code):
            at += 1
            continue
        if end > at or not STRING.sub("", code[at]).rstrip().endswith("{}"):
            found.append((start.group(2) or "", start.group(1) is not None, at + 1, end + 1))
        at = end + 1
    return found


def main_lines(code):
    """The lines of `func main` in a file of package main."""
    if not any(re.match(r"package\s+main\b", line) for line in code):
        return set()
    return {n for name, method, first, last in functions(code) if name == "main" and not method
            for n in range(first, last + 1)}


def profile(text, module):
    """{path from the module's folder: {line: run}} from a coverage profile, each line of each block."""
    found = {}
    rows = text.splitlines()
    if not rows or not rows[0].startswith("mode: "):
        raise ValueError("the profile does not start with a mode line")
    prefix = module + "/"
    for row in rows[1:]:
        if not row.strip():
            continue
        m = BLOCK.match(row)
        if not m:
            raise ValueError(f"a line of the profile reads {row!r}")
        name, first, last, statements, count = m.group(1), *(int(m.group(n)) for n in range(2, 6))
        if not statements:
            continue  # an empty function: nothing in it to run
        if os.path.isabs(name):
            path = os.path.relpath(name, os.path.realpath("."))
        elif name.startswith(prefix):
            path = name[len(prefix):]
        else:
            continue  # a package of another module
        lines = found.setdefault(path, {})
        for n in range(first, last + 1):
            lines[n] = lines.get(n, False) or count > 0
    return found


def compiled():
    """The folders of the module's packages, each with the files the build takes on this machine."""
    listed = subprocess.run(["go", "list", "-e", "-f", '{{.Dir}}\t{{join .GoFiles " "}} {{join .CgoFiles " "}}',
                             "./..."], capture_output=True, text=True, errors="replace")
    if listed.returncode != 0:
        raise ValueError(f"go list failed: {listed.stderr[-2000:]}")
    here = os.path.realpath(".")
    found = {}
    for row in listed.stdout.splitlines():
        folder, _, names = row.partition("\t")
        folder = os.path.relpath(os.path.realpath(folder), here)
        found[folder if folder != "." else ""] = set(names.split())
    return found


# A result that is no logic: a literal, a name, or an empty composite (Note{}, pkg.Type{}).
PLAIN = r"(?:nil|true|false|-?\d+(?:\.\d+)?|\"\"|``|\w+(?:\.\w+)*(?:\{\})?)"
HANDS_UP = re.compile(rf"return\s+(?:{PLAIN}\s*,\s*)*err")
ERR_CHECK = re.compile(r"(?:\}\s*else\s+)?if\s+(?:.+;\s*)?err\s*!=\s*nil\s*\{")


def handed_up(code):
    """The lines that only hand an error up: a `return ..., err` that is the whole body of an `if err != nil {`."""
    found = set()
    for n in range(1, len(code) - 1):
        if HANDS_UP.fullmatch(code[n].strip()) and ERR_CHECK.fullmatch(code[n - 1].strip()) \
                and code[n + 1].strip().startswith("}"):
            found.add(n + 1)
    return found


def hits(files, blocks):
    """{path: {line: hits}} for the changed files, each a code line of them that a block or a function holds."""
    found, build = {}, None
    for path in files:
        code = code_lines(read(path))
        lines = blocks.get(path)
        if lines is None:
            build = compiled() if build is None else build
            folder = os.path.dirname(path)
            if os.path.basename(path) not in build.get(folder, set()):
                continue  # left out of the build here
            if any(os.path.dirname(other) == folder for other in blocks):
                continue  # its package was measured, and this file holds no statement
            lines = {n: False for _, _, first, last in functions(code) for n in range(first, last + 1)}
        skip = main_lines(code) | handed_up(code)
        found[path] = {n: int(run) for n, run in lines.items()
                       if n <= len(code) and n not in skip and is_code(code[n - 1])}
    return found


def main():
    files = measured_files()
    if not files:
        return 0
    if shutil.which("go") is None:
        print("untested_go.py: go is not on PATH", file=sys.stderr)
        return 127
    try:
        module = module_path()
    except (OSError, ValueError) as e:
        print(f"untested_go.py: no Go module here: {e}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="rail-cover-") as scratch:
        out = os.path.join(scratch, "cover.out")
        if untested.serving():
            # The tests as verify runs them: counted, and with the race detector, which needs the atomic counters.
            ran = subprocess.run([sys.executable, os.path.join(HERE, "go_tests.py"), "-race", "-covermode=atomic",
                                  "-coverpkg=./...", f"-coverprofile={out}", "./..."],
                                 capture_output=True, text=True, errors="replace")
            untested.ran(ran.returncode, ran.stdout + ran.stderr)
            command, code, printed = "go test -race ./...", ran.returncode, ran.stdout + ran.stderr
        elif untested.own_tests():
            # The project's own test command. The go command reads the flags of GOFLAGS as if they were written
            # before the command's own, so its one `go test` measures as the line below does; the atomic counters
            # hold with `-race` and without it. A flag's value cannot hold a space there.
            command = untested.own_tests()
            if " " in out:
                print(f"untested_go.py: the temporary folder's path holds a space ({out}), which GOFLAGS cannot"
                      " carry", file=sys.stderr)
                return 2
            flags = " ".join(filter(None, [os.environ.get("GOFLAGS"), "-covermode=atomic", "-coverpkg=./...",
                                           f"-coverprofile={out}"]))
            code, printed = untested.shell(command, dict(os.environ, GOFLAGS=flags))
        else:
            command = "go test ./..."
            ran = subprocess.run(["go", "test", "-covermode=set", "-coverpkg=./...", f"-coverprofile={out}", "./..."],
                                 capture_output=True, text=True, errors="replace")
            code, printed = ran.returncode, ran.stdout + ran.stderr
        if code != 0:
            return untested.tests_failed(command, printed)
        try:
            blocks = profile(read(out), module)
        except (OSError, ValueError) as e:
            print(f"untested_go.py: the coverage profile could not be read: {e}", file=sys.stderr)
            return 2
    try:
        found = hits(files, blocks)
    except ValueError as e:
        print(f"untested_go.py: {e}", file=sys.stderr)
        return 2
    return untested.report(found, sorted(found))


if __name__ == "__main__":
    sys.exit(untested.serve("go-untested", main))
