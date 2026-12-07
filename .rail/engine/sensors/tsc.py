#!/usr/bin/env python3
"""Rail's typescript-types sensor (rail docs sensors): tsc with `strict` and sixteen options more, over the project's
own tsconfig.json. The options are passed on the command line, which wins over the file, so a change can't loosen
them. One violation a line, `path:line: message (TSnnnn)`, and exit 1 with any.

The tsc is the project's own, from a node_modules/.bin in the project's folder or a folder above it inside the
repository (a member of a workspace), so the project is checked with the TypeScript it compiles with; with none,
the tsc on PATH, as the profile's `types` part finds one. An option that tsc's version does not know is left out
and named in the output. With no tsconfig.json the sensor checks nothing: type checking is off in such a project.

A tsconfig.json that only lists `references` (a solution) has each referenced config checked in its place.

Exit 0 for no violation, 1 for some, 2 when tsc failed in another way, 127 when there is no tsc.

usage: tsc.py
"""

import json
import os
import re
import shutil
import subprocess
import sys

CONFIG = "tsconfig.json"
OPTIONS = [
    ["--strict"], ["--noUncheckedIndexedAccess"], ["--exactOptionalPropertyTypes"], ["--noImplicitOverride"],
    ["--noPropertyAccessFromIndexSignature"], ["--noFallthroughCasesInSwitch"], ["--noImplicitReturns"],
    ["--noUnusedLocals"], ["--noUnusedParameters"], ["--verbatimModuleSyntax"], ["--isolatedModules"],
    ["--erasableSyntaxOnly"], ["--noUncheckedSideEffectImports"], ["--allowUnreachableCode", "false"],
    ["--allowUnusedLabels", "false"], ["--moduleDetection", "force"], ["--forceConsistentCasingInFileNames"],
]
UNKNOWN = re.compile(r"error TS5023: Unknown compiler option '(--[\w-]+)'")
LOCATED = re.compile(r"^(?P<path>.+?)\((?P<line>\d+),\d+\): error (?P<code>TS\d+): (?P<message>.*)$")
BARE = re.compile(r"^error (?P<code>TS\d+): (?P<message>.*)$")
NO_INPUTS = "TS18003"  # the config takes in no file: nothing to check


def top():
    found = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return os.path.realpath(found.stdout.strip()) if found.returncode == 0 else None


def find():
    """The project's tsc: node_modules/.bin/tsc here or in a folder above, up to the repository's root; else the
    one on PATH; else None."""
    here, root = os.path.realpath("."), top()
    while True:
        path = os.path.join(here, "node_modules", ".bin", "tsc")
        if os.access(path, os.X_OK):
            return path
        if here == root or os.path.dirname(here) == here:
            break
        here = os.path.dirname(here)
    return shutil.which("tsc")


def jsonc(text):
    """A tsconfig's JSON, which may hold comments and trailing commas."""
    out, i, quote = [], 0, None
    while i < len(text):
        c = text[i]
        if quote:
            out.append(c)
            if c == "\\":
                out.append(text[i + 1:i + 2])
                i += 1
            elif c == quote:
                quote = None
        elif c == '"':
            quote = c
            out.append(c)
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                break
            continue
        elif text.startswith("/*", i):
            i = text.find("*/", i + 2) + 1
            if i <= 0:
                break
        else:
            out.append(c)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def configs(path=CONFIG, seen=None):
    """The configs to check: this one, or, for one that takes in no file of its own and lists references, each
    referenced config, followed through."""
    seen = set() if seen is None else seen
    if os.path.isdir(path):
        path = os.path.join(path, CONFIG)
    path = os.path.normpath(path)
    if path in seen or not os.path.isfile(path):
        return []
    seen.add(path)
    try:
        with open(path, encoding="utf-8") as f:
            data = jsonc(f.read())
    except (OSError, ValueError):
        return [path]  # tsc says what is wrong with it
    references = [r.get("path") for r in data.get("references") or [] if isinstance(r, dict) and r.get("path")]
    if references and data.get("files") == [] and not data.get("include"):
        folder = os.path.dirname(path)
        return [found for ref in references for found in configs(os.path.join(folder, ref), seen)]
    return [path]


def run(tsc, args):
    done = subprocess.run([tsc, *args], capture_output=True, text=True, errors="replace")
    return done.returncode, done.stdout + done.stderr


def program(tsc):
    """The files of the project's folder that its tsconfig takes in, from here: what tsc type-checks with the
    project's settings. Empty with no tsconfig.json."""
    found = set()
    here = os.path.realpath(".")
    for config in configs():
        _, output = run(tsc, ["-p", config, "--listFilesOnly"])
        for line in output.splitlines():
            path = os.path.realpath(line.strip()) if os.path.isabs(line.strip()) else None
            if path and path.startswith(here + os.sep) and "/node_modules/" not in path:
                found.add(os.path.relpath(path, here))
    return found


def check(tsc, config):
    """(the violations, the options left out, the output when tsc failed) for one config."""
    options, left_out = [list(o) for o in OPTIONS], []
    while True:
        _, output = run(tsc, ["-p", config, "--noEmit", "--pretty", "false", *[w for o in options for w in o]])
        unknown = set(UNKNOWN.findall(output))
        if not unknown or not any(o[0] in unknown for o in options):
            break
        left_out += sorted(unknown)
        options = [o for o in options if o[0] not in unknown]
    found, failed, last = [], [], None
    for line in output.splitlines():
        located, bare = LOCATED.match(line), BARE.match(line)
        if located:
            last = [located["path"], located["line"], located["message"], located["code"]]
            found.append(last)
        elif bare:
            last = None
            if bare["code"] != NO_INPUTS and not UNKNOWN.search(line):
                failed.append(line)
        elif last and line.startswith("  ") and len(last[2]) < 400:
            last[2] += " " + line.strip()  # the rest of a message that spans lines
    return found, left_out, failed


def main():
    if not os.path.isfile(CONFIG):
        return 0
    tsc = find()
    if not tsc:
        print("typescript-types: no tsc in the project's node_modules nor on PATH")
        return 127
    violations, left_out, failed = [], [], []
    for config in configs():
        found, left, bad = check(tsc, config)
        violations += found
        left_out += [o for o in left if o not in left_out]
        failed += bad
    if left_out:
        _, version = run(tsc, ["--version"])
        print(f"typescript-types: {version.strip()} does not know {', '.join(left_out)}, so it is left out")
    if failed:
        print("\n".join(failed))
        return 2
    seen = set()
    for path, line, message, code in violations:
        if (path, line, message) not in seen:
            seen.add((path, line, message))
            print(f"{path}:{line}: {message} ({code})")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
