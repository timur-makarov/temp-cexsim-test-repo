#!/usr/bin/env python3
"""Rail's typescript-untested sensor (rail docs sensors): the lines of the TypeScript and JavaScript files a change
touches that the project's tests did not run. The tests run once, through the project's own `test` script and the
manager the profile's `tests` part uses, with coverage on:

- vitest (`vitest`, or Vite+'s `vp test`): its own coverage, `--coverage.enabled` with the lcov reporter. Where the
  project holds no coverage provider (@vitest/coverage-v8 or @vitest/coverage-istanbul), the sensor supplies
  @vitest/coverage-v8 at exactly the version of the project's vitest, as python-untested lays coverage.py over a
  project: fetched from npm's registry once per version into Rail's tools folder (RAIL_TOOLS_DIR, else ~/.local,
  under share/rail/vitest-coverage-v8), and for the run a copy of the provider beside a link to the project's own
  vitest, in a temporary folder, so that what the provider imports from vitest is the project's copy. vitest finds
  it through a link in the outermost node_modules of the path vitest is installed at, made for the run and removed
  after; that folder is where pnpm's, npm's and Bun's layouts all let vitest's own files find a package. The
  package.json, the lockfile and the tracked files are never changed. A link that a run killed before it could
  remove it is removed by the next run. Only where the registry can't be reached, or has no such version, could
  the sensor not run.
- jest and `bun test`: their own coverage, which they bring, with the lcov reporter.

The flags of vitest and jest name the changed files as what coverage covers and replace the project's exclusions
with one that matches nothing, since a project's coverage include or exclude would hide a changed file, which would
then read as loaded by no test. The flags reach the runner where the script's last command starts it; where an
earlier command does (`vitest run && tsc`), the script up to the end of that command is run instead, with the
node_modules/.bin folders on PATH as a package manager gives them, so the commands after it are left out.
- any other runner whose code runs as files in Node processes (`node --test`, mocha, tsx): NODE_V8_COVERAGE, which
  every Node process honours and writes on exit. Its block ranges are read here. A file Node ran with its types
  stripped keeps every offset, so the ranges fall on the file as written; a file Node or a loader transformed is
  read through the source map Node keeps beside the ranges. A line counts as code only where something is left on
  it once types and comments are gone, so a `type`, an `interface`, an `import type`, a comment or a lone closing
  brace is never reported.

Where the project's [[projects]] entry replaces verify, the tests are the command its `tests` names (RAIL_TESTS)
in the `test` script's place. A command that starts a script of package.json (`pnpm run test:unit`, `npm test`) is
read as that script is, and gets the flags through the manager; any other command is read as a script's text is,
and gets the flags itself.

A changed file with code that no test loads is reported at its first line. Exit 0 with no finding, 1 with some, 3
when the tests fail under coverage, 2 when the report can't be read or the provider can't be fetched, 127 when
node is missing.

usage: untested_typescript.py
"""

import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, HERE)
import untested  # noqa: E402

PROFILE = os.path.join(os.path.dirname(HERE), "profiles", "typescript", "profile.toml")
ENDS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
TYPED = (".ts", ".mts", ".cts")
# Tool settings a test never loads: vite.config.ts, eslint.config.mjs, tsup.config.ts and the like.
SETTINGS = re.compile(r"(^|/)[^/]+\.config\.[cm]?[jt]sx?$|\.d\.[cm]?ts$")
CLOSERS = set("})];,")
SHOWN = 4000  # characters of a failing test run's output that are shown


def profile():
    with open(PROFILE, "rb") as f:
        return tomllib.load(f)


def glob_re(pattern):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def tracked(path):
    return os.path.isfile(path) and subprocess.run(["git", "ls-files", "--error-unmatch", path],
                                                   capture_output=True).returncode == 0


def workspace_globs(folder):
    """The member globs of a workspace whose root is this folder: a tracked pnpm-workspace.yaml's `packages`, else
    the `workspaces` of a tracked package.json (npm, Yarn, Bun); None where the folder is no workspace's root."""
    path = os.path.join(folder, "pnpm-workspace.yaml")
    if tracked(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            return packages(f.read())
    path = os.path.join(folder, "package.json")
    if tracked(path):
        try:
            with open(path, encoding="utf-8") as f:
                globs = json.load(f).get("workspaces")
        except (OSError, ValueError, AttributeError):
            return None
        globs = globs.get("packages") if isinstance(globs, dict) else globs
        if isinstance(globs, list):
            return [g.strip().rstrip("/") for g in globs if isinstance(g, str) and g.strip()]
    return None


def members():
    """The folders, relative to here, that a workspace whose root is here or above names as its members: as the
    engine reads them, each is a project of its own (rail docs languages). A package.json below this folder that no
    workspace names belongs to this project."""
    here, root = os.path.realpath("."), top()
    folder = here
    while True:
        globs = workspace_globs(folder)
        if globs is not None:
            globs = [("!" if g.startswith("!") else "") + re.sub(r"^(\./)+", "", g.lstrip("!")) for g in globs]
            keep = [glob_re(g) for g in globs if not g.startswith("!")]
            drop = [glob_re(g[1:]) for g in globs if g.startswith("!")]
            found = set()
            for dirpath, dirnames, filenames in os.walk(here):
                dirnames[:] = [d for d in dirnames if d != "node_modules" and not d.startswith(".")]
                rel = os.path.relpath(dirpath, folder).replace(os.sep, "/")
                if dirpath != here and "package.json" in filenames and any(g.match(rel) for g in keep) \
                        and not any(g.match(rel) for g in drop):
                    found.add(os.path.relpath(dirpath, here).replace(os.sep, "/"))
            return found
        if folder == root or os.path.dirname(folder) == folder:
            return set()
        folder = os.path.dirname(folder)


def packages(text):
    """The `packages` list of a pnpm-workspace.yaml, as block (`- item`) or inline (`[a, b]`) lines."""
    items, inside = [], False
    for line in text.splitlines():
        bare = line.split(" #")[0].rstrip()
        if not bare.strip():
            continue
        if not line[:1].isspace() and not bare.startswith("-"):
            key, _, rest = bare.partition(":")
            inside = key.strip() == "packages"
            if inside and rest.strip().startswith("["):
                items += [i.strip().strip("'\"") for i in rest.strip().strip("[]").split(",") if i.strip()]
        elif inside and bare.strip().startswith("- "):
            items.append(bare.strip()[2:].strip().strip("'\""))
    return [i.rstrip("/") for i in items]


def sources(tests):
    """The changed files of the language in this project, not in a workspace member below it, that are no test, no
    declaration file and no tool's settings. A member's own run of the sensor reads its files with its tests."""
    globs, others = [glob_re(g) for g in tests], members()
    return [path for path in untested.changed(ENDS)
            if not SETTINGS.search(path) and not any(g.match(path) for g in globs)
            and not any(path.startswith(folder + "/") for folder in others)]


def top():
    found = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return os.path.realpath(found.stdout.strip()) if found.returncode == 0 else os.path.realpath(".")


def manager(managers):
    """The profile's manager of this project: the first whose lockfile is here or in a folder above, up to the
    repository's root (a workspace's root holds it for its members); with none, the first."""
    here, root = os.path.realpath("."), top()
    while True:
        for m in managers:
            if os.path.isfile(os.path.join(here, m["lockfile"])):
                return m
        if here == root or os.path.dirname(here) == here:
            return managers[0]
        here = os.path.dirname(here)


def test_command(m):
    return next(part["run"] for part in m["verify"] if part["part"] == "tests")


def with_args(m, command, args):
    """The test command with arguments for the script's last command: npm passes them on only after `--`, and pnpm
    before version 10 refuses them after `pnpm test` but passes them on after `pnpm run test`."""
    quoted = " ".join(shlex.quote(a) for a in args)
    if m["name"] == "npm":
        return f"{command} -- {quoted}"
    if m["name"] == "pnpm":
        command = re.sub(r"(^|\s)test$", r"\1run test", command)
    return f"{command} {quoted}"


# `vp test` is Vite+'s, which runs vitest with vitest's flags.
RUNNERS = {"vitest": r"(^|[\s/])(vitest|vp\s+test)(\s|$)", "jest": r"(^|[\s/])jest(\s|$)",
           "bun": r"(^|\s)bun\s+test(\s|$)"}
SEPARATORS = re.compile(r"&&|\|\||;|\|")


def runner(script):
    """('vitest', 'jest', 'bun' or 'node', and None or the part of the script to run). The runner is the one the
    script's last command starts, else 'node'. Where the script starts vitest, jest or bun test in an earlier command
    (`vitest run && tsc`), the flags would reach the last command instead: then the script up to the end of the
    runner's command is run in its place, so what comes before it still runs and what comes after does not."""
    parts, at = [], 0
    for sep in SEPARATORS.finditer(script):
        parts.append((script[at:sep.start()], sep.start()))
        at = sep.end()
    parts.append((script[at:], len(script)))
    for name, pattern in RUNNERS.items():
        if re.search(pattern, parts[-1][0]):
            return name, None
    for text, end in reversed(parts[:-1]):
        for name, pattern in RUNNERS.items():
            if re.search(pattern, text):
                return name, script[:end].rstrip()
    return "node", None


def bins():
    """PATH with each node_modules/.bin from here up to the repository's root in front, as a package manager gives
    a script it runs."""
    here, root, found = os.path.realpath("."), top(), []
    while True:
        found.append(os.path.join(here, "node_modules", ".bin"))
        if here == root or os.path.dirname(here) == here:
            break
        here = os.path.dirname(here)
    return os.pathsep.join(found + [os.environ.get("PATH", "")])


GLOB = re.compile(r"([*?\[\]{}()!+@])")


def own_files(name, files):
    """The arguments that make the runner's coverage cover the changed files whatever the project's settings say,
    which win over its config on the command line: a project's coverage include or exclude
    (collectCoverageFrom, coveragePathIgnorePatterns in jest) must not hide a changed file, which would then read as
    loaded by no test. The exclusion is replaced by one that matches nothing."""
    escaped = [GLOB.sub(r"\\\1", path) for path in files]
    if name == "vitest":
        return [*[f"--coverage.include={path}" for path in escaped], "--coverage.exclude=.rail-excludes-nothing/**"]
    if name == "jest":
        return [*[f"--collectCoverageFrom={path}" for path in escaped],
                "--coveragePathIgnorePatterns=/\\.rail-excludes-nothing/"]
    return []


def installed(package):
    """The folder of a package in a node_modules here or in a folder above, up to the repository's root. A link a
    run of this sensor made, and was killed before it could remove, is removed and is no package."""
    here, root = os.path.realpath("."), top()
    while True:
        path = os.path.join(here, "node_modules", package)
        if os.path.islink(path) and RUN_PREFIX in os.readlink(path):
            os.unlink(path)
        elif os.path.isdir(path):
            return path
        if here == root or os.path.dirname(here) == here:
            return None
        here = os.path.dirname(here)


def above(name):
    """Whether a file of this name is here or in a folder above, up to the repository's root."""
    here, root = os.path.realpath("."), top()
    while True:
        if os.path.isfile(os.path.join(here, name)):
            return True
        if here == root or os.path.dirname(here) == here:
            return False
        here = os.path.dirname(here)


# ---- vitest's coverage provider, where the project holds none

PROVIDER = "@vitest/coverage-v8"


class Unfetched(RuntimeError):
    """The provider the project lacks could not be fetched: the sensor could not run, and says why."""


RUN_PREFIX = "rail-vitest-coverage-"  # the temporary folder of one run, which the link in node_modules names


def tools_dir():
    """Where Rail keeps what it installs (rail docs languages): RAIL_TOOLS_DIR, else ~/.local."""
    return os.environ.get("RAIL_TOOLS_DIR") or os.path.join(os.path.expanduser("~"), ".local")


def provider_cache(version):
    """The folder whose node_modules holds @vitest/coverage-v8 at this version and what it depends on, but no
    vitest: fetched from npm's registry the first time, kept after. Raises RuntimeError with npm's reason when it
    can't be fetched."""
    parent = os.path.join(tools_dir(), "share", "rail", "vitest-coverage-v8")
    folder = os.path.join(parent, version)
    if os.path.isfile(os.path.join(folder, ".rail-fetched")):
        return folder
    if not shutil.which("npm"):
        raise Unfetched(f"vitest's coverage provider is not in the project, and there is no npm on PATH to fetch"
                           f" {PROVIDER}@{version} with")
    os.makedirs(parent, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".fetching-", dir=parent)
    try:
        with open(os.path.join(staging, "package.json"), "w") as f:
            f.write('{"private": true}\n')
        # --legacy-peer-deps: the provider's peer, vitest, is left out, so the run can only use the project's.
        done = subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--legacy-peer-deps",
                               "--no-package-lock", "--loglevel=error", "--fetch-retries=1", f"{PROVIDER}@{version}"],
                              cwd=staging, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
        if done.returncode != 0 or not os.path.isdir(os.path.join(staging, "node_modules", PROVIDER)):
            said = "; ".join(line.strip() for line in (done.stdout + done.stderr).splitlines()
                             if line.strip() and "A complete log" not in line and " at " not in line)[:600]
            raise Unfetched(f"vitest's coverage provider is not in the project, and {PROVIDER}@{version} could not"
                               f" be fetched from npm's registry (npm exited {done.returncode}): {said}")
        with open(os.path.join(staging, ".rail-fetched"), "w") as f:
            f.write(f"{PROVIDER}@{version}\n")
        try:
            os.rename(staging, folder)
        except OSError:  # another run fetched it first
            if not os.path.isfile(os.path.join(folder, ".rail-fetched")):
                raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return folder


def _entries(node_modules):
    """The package folders of a node_modules: NAME and @SCOPE/NAME."""
    for name in sorted(os.listdir(node_modules)):
        if name.startswith("."):
            continue
        if name.startswith("@"):
            for inner in sorted(os.listdir(os.path.join(node_modules, name))):
                yield f"{name}/{inner}"
        else:
            yield name


def _stop(signum, frame):
    raise SystemExit(128 + signum)


@contextlib.contextmanager
def supplied(vitest):
    """@vitest/coverage-v8 at the version of the project's vitest (the folder `vitest`), where vitest finds it, for
    the time of the `with`. The provider is copied into a temporary folder whose node_modules links every package
    it imports to the cache and `vitest` to the project's own, so that Node, which places a module where its real
    path is, loads the provider beside the project's vitest and never a second one. vitest finds the provider
    through a link in the outermost node_modules of vitest's real path: an ancestor of every folder its files
    resolve a package from, under pnpm's .pnpm, Bun's .bun and npm's flat layout alike."""
    real = os.path.realpath(vitest)
    with open(os.path.join(real, "package.json"), encoding="utf-8") as f:
        version = json.load(f)["version"]
    cache = os.path.join(provider_cache(version), "node_modules")
    at = real.find(os.sep + "node_modules" + os.sep)
    if at < 0:
        raise RuntimeError(f"vitest is installed at {real}, in no node_modules, so a provider can't be put beside it")
    outer = real[:at + len(os.sep + "node_modules")]
    run = tempfile.mkdtemp(prefix=RUN_PREFIX)
    scope = os.path.join(outer, "@vitest")
    link = os.path.join(scope, "coverage-v8")
    made_scope = not os.path.isdir(scope)
    signal.signal(signal.SIGTERM, _stop)
    try:
        mine = os.path.join(run, "node_modules")
        for name in _entries(cache):
            if name in (PROVIDER, "vitest"):
                continue
            os.makedirs(os.path.dirname(os.path.join(mine, name)), exist_ok=True)
            os.symlink(os.path.join(cache, name), os.path.join(mine, name))
        shutil.copytree(os.path.join(cache, PROVIDER), os.path.join(mine, PROVIDER), symlinks=True)
        os.symlink(real, os.path.join(mine, "vitest"))
        os.makedirs(scope, exist_ok=True)
        os.symlink(os.path.join(mine, PROVIDER), link)
        yield
    finally:
        if os.path.islink(link) and os.readlink(link).startswith(run):
            os.unlink(link)
        if made_scope:
            with contextlib.suppress(OSError):
                os.rmdir(scope)
        shutil.rmtree(run, ignore_errors=True)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)


def run_tests(command, env):
    done = subprocess.run(command, shell=True, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace")
    untested.ran(done.returncode, done.stdout)
    if done.returncode != 0:
        FAILED.append(untested.tests_failed(command, done.stdout, SHOWN))
        return False
    return True


FAILED = []  # the exit code for tests that failed in this run, once they have


def named_script(command, scripts):
    """The text of the package.json script that a command of the form `MANAGER [run] NAME` starts, or None. `bun
    test` is Bun's own runner and no script."""
    found = re.fullmatch(r"\s*(?:(?:pnpm|npm|yarn)\s+(?:run\s+)?|bun\s+run\s+)(\S+)\s*", command)
    return scripts.get(found.group(1)) if found else None


# ---- what a line holds once types and comments are gone

REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^")
REGEX_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "yield",
               "await", "instanceof"}


def code_mask(text):
    """For each character of JavaScript text, True where it is code: not in a comment, not blank. Strings and
    template literals are code; a regular expression is told from a division by what comes before it."""
    mask, i, n = [False] * len(text), 0, len(text)
    braces = []          # for each open `${`, the depth of `{` it opened at
    depth, last = 0, ""  # last: the last code token's final character, or a word

    def template(i):
        """Scan a template literal's text from i; returns where code resumes and whether it ended."""
        while i < n:
            c = text[i]
            if c == "\\":
                mask[i:i + 2] = [True] * len(mask[i:i + 2])
                i += 2
                continue
            mask[i] = not c.isspace()
            if c == "`":
                return i + 1, True
            if c == "$" and i + 1 < n and text[i + 1] == "{":
                mask[i + 1] = True
                return i + 2, False
            i += 1
        return i, True

    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif c in "'\"":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            for k in range(i, min(j + 1, n)):
                mask[k] = not text[k].isspace()
            i, last = j + 1, "a"
        elif c == "`":
            mask[i] = True
            i, ended = template(i + 1)
            if not ended:
                braces.append(depth)
                depth += 1
            last = "a"
        elif c == "/" and (last == "" or last in REGEX_AFTER or last in REGEX_WORDS):
            j, klass = i + 1, False
            while j < n and text[j] != "\n":
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "[":
                    klass = True
                elif text[j] == "]":
                    klass = False
                elif text[j] == "/" and not klass:
                    break
                j += 1
            j += 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            for k in range(i, min(j, n)):
                mask[k] = not text[k].isspace()
            i, last = j, "a"
        elif c.isalnum() or c in "_$":
            j = i
            while j < n and (text[j].isalnum() or text[j] in "_$"):
                j += 1
            mask[i:j] = [True] * (j - i)
            last, i = text[i:j], j
        else:
            mask[i] = True
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if braces and braces[-1] == depth:
                    braces.pop()
                    i, ended = template(i + 1)
                    if not ended:
                        braces.append(depth)
                        depth += 1
                    last = "a"
                    continue
            last = c if c not in ")]" else "a"
            i += 1
    return mask


def code_lines(text):
    """{line number: [character indexes of its code]} for each line with code on it that is more than closing
    brackets: a lone `}` is where a block ends, not something a test runs."""
    mask, found, line, start = code_mask(text), {}, 1, 0
    for i, c in enumerate(text + "\n"):
        if c == "\n":
            kept = [k for k in range(start, i) if mask[k]]
            if any(text[k] not in CLOSERS for k in kept):
                found[line] = kept
            line, start = line + 1, i + 1
    return found


STRIP = """
const fs = require("node:fs"), m = require("node:module"), out = {};
for (const path of process.argv.slice(1)) {
  try { out[path] = m.stripTypeScriptTypes(fs.readFileSync(path, "utf8"), { mode: "strip" }); }
  catch { out[path] = null; }
}
process.stdout.write(JSON.stringify(out));
"""


def stripped(files):
    """{path: the text as Node runs it with its types stripped, offsets kept}: JavaScript as it is, and None for
    a file Node can't strip (an enum, JSX), which runs only transformed. Node's own stripper, so a type is read
    as Node reads it."""
    texts, typed = {}, [p for p in files if p.endswith(TYPED)]
    for path in files:
        if path not in typed:
            with open(path, encoding="utf-8", errors="replace") as f:
                texts[path] = None if path.endswith((".tsx", ".jsx")) else f.read()
    if typed:
        done = subprocess.run(["node", "--no-warnings", "-e", STRIP, *typed], capture_output=True, text=True)
        if done.returncode != 0:
            raise RuntimeError(f"node could not strip the types of the changed files: {done.stderr.strip()[-500:]}")
        texts.update(json.loads(done.stdout))
    return texts


# ---- NODE_V8_COVERAGE

def counts(functions, size):
    """The count V8 gives each UTF-16 unit of a script: the innermost range that holds it wins."""
    ranges = sorted((r["startOffset"], -r["endOffset"], r["count"]) for f in functions for r in f["ranges"])
    painted = [0] * size
    for start, end, count in ranges:
        end = min(-end, size)
        if start < end:
            painted[start:end] = [count] * (end - start)
    return painted


def units(text):
    """The UTF-16 offset of each character, as V8 counts them."""
    offsets, at = [], 0
    for c in text:
        offsets.append(at)
        at += 2 if ord(c) > 0xFFFF else 1
    return offsets, at


B64 = {c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")}


def segments(mappings):
    """Each generated line's segments of a source map, as (column, source, original line), 0-based."""
    lines, source, orig = [], 0, 0
    for row in mappings.split(";"):
        found, column = [], 0
        for seg in filter(None, row.split(",")):
            values, value, shift = [], 0, 0
            for c in seg:
                digit = B64[c]
                value += (digit & 31) << shift
                if digit & 32:
                    shift += 5
                else:
                    values.append(-(value >> 1) if value & 1 else value >> 1)
                    value, shift = 0, 0
            column += values[0]
            if len(values) >= 4:
                source += values[1]
                orig += values[2]
                found.append((column, source, orig))
        lines.append(found)
    return lines


def mapped(url, functions, cached, here):
    """{path: {line: hits}} for a script Node ran transformed, through its source map: an original line is listed
    when generated code maps to it, and run when any of that code ran."""
    data, lengths = cached["data"], cached["lineLengths"]
    painted = counts(functions, sum(lengths) + len(lengths))
    root = data.get("sourceRoot") or ""
    names = []
    for source in data.get("sources") or []:
        full = urllib.parse.urljoin(url, root + source) if root or not source.startswith("file:") else source
        path = urllib.request.url2pathname(urllib.parse.urlparse(full).path) if full.startswith("file:") else None
        names.append(os.path.relpath(os.path.realpath(path), here) if path else None)
    found, at = {}, 0
    for row, length in zip(segments(data["mappings"]), lengths):
        for k, (column, source, orig) in enumerate(row):
            name = names[source] if source < len(names) else None
            if name is None:
                continue
            end = row[k + 1][0] if k + 1 < len(row) else length
            span = painted[at + column:at + max(end, column + 1)]
            lines = found.setdefault(name, {})
            lines[orig + 1] = max(lines.get(orig + 1, 0), max(span, default=0))
        at += length + 1
    return found


def v8(command, env, files, texts):
    """{path: {line: hits}} for `files` from a run of the tests with NODE_V8_COVERAGE."""
    here = os.path.realpath(".")
    with tempfile.TemporaryDirectory(prefix="rail-v8-") as folder:
        if not run_tests(command, dict(env, NODE_V8_COVERAGE=folder)):
            return None
        reports = []
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                reports.append(json.load(f))
    wanted = {os.path.realpath(p): p for p in files}
    hits, ours, lines_of = {}, False, {}
    for report in reports:
        cache = report.get("source-map-cache") or {}
        for script in report.get("result") or []:
            url = script.get("url") or ""
            if not url.startswith("file:"):
                continue
            path = os.path.realpath(urllib.request.url2pathname(urllib.parse.urlparse(url).path))
            if not path.startswith(here + os.sep) or "/node_modules/" in path:
                continue
            ours = True
            if url in cache:
                for name, lines in mapped(url, script["functions"], cache[url], here).items():
                    if name in files:
                        merged = hits.setdefault(name, {})
                        for n, h in lines.items():
                            merged[n] = max(merged.get(n, 0), h)
                continue
            name = wanted.get(path)
            if name is None:
                continue
            text = texts.get(name)
            if text is None:
                raise RuntimeError(f"Node ran {name} transformed and kept no source map of it, so its ranges can't be"
                                   " placed on its lines")
            offsets, size = units(text)
            top_range = script["functions"][0]["ranges"][0] if script["functions"] else {"endOffset": size}
            # Node's stripper ends the text it runs with a line that names the file; the offsets before it hold.
            if top_range["endOffset"] not in (size, size + len(f"\n\n//# sourceURL={url}")):
                raise RuntimeError(f"Node ran {name} as {top_range['endOffset']} characters, not the {size} it holds,"
                                   " and kept no source map of it, so its ranges can't be placed on its lines")
            painted = counts(script["functions"], size)
            if name not in lines_of:
                lines_of[name] = code_lines(text)
            merged = hits.setdefault(name, {})
            for n, kept in lines_of[name].items():
                merged[n] = max(merged.get(n, 0), max(painted[offsets[k]] for k in kept))
    if not ours:
        print(f"`{command}` ran no file of the project in a Node process that wrote coverage: the tests run in"
              " another runtime (deno), or a runner this sensor does not read.", file=sys.stderr)
        return None
    return hits


# ---- a runner's own coverage

def lcov_run(m, command, env, script, name, folder, files, direct=False):
    """{path: {line: hits}} from the runner's lcov report, or None when the run failed. Raises RuntimeError when
    vitest has no coverage provider and none can be fetched. `direct`: `command` is the runner's own command line,
    which takes the flags as they are."""
    provided = contextlib.nullcontext()
    if name == "vitest":
        args = ["--coverage.enabled=true", "--coverage.reporter=lcov", f"--coverage.reportsDirectory={folder}",
                "--coverage.clean=true", *[f"--coverage.thresholds.{k}=0"
                                           for k in ("lines", "functions", "branches", "statements")]]
        # The provider's check comes first: a link an earlier run left is removed there.
        if not (installed(PROVIDER) or installed("@vitest/coverage-istanbul")):
            vitest = installed("vitest")
            if vitest:
                provided = supplied(vitest)
                args.append("--coverage.provider=v8")  # a config that names istanbul has no istanbul to load
            elif not above(".pnp.cjs"):
                print("vitest runs this project's tests, and it is not installed in a node_modules here or above:"
                      " the project's setup has not run.", file=sys.stderr)
                return None
            # Yarn's Plug'n'Play keeps no node_modules: vitest finds the project's own provider, if it holds one,
            # through Yarn's loader, and none can be lent to it.
    elif name == "jest":
        args = ["--coverage", "--coverageReporters=lcov", f"--coverageDirectory={folder}", "--coverageThreshold={}"]
    else:
        args = ["--coverage", "--coverage-reporter=lcov", f"--coverage-dir={folder}"]
    args += own_files(name, files)
    run = f"{command} {' '.join(shlex.quote(a) for a in args)}" if direct else with_args(m, command, args)
    with provided:
        if not run_tests(run, env):
            return None
    try:
        with open(os.path.join(folder, "lcov.info"), encoding="utf-8") as f:
            hits = untested.lcov(f.read(), ".")
    except OSError as e:
        print(f"{name} wrote no lcov report ({e}): the test script `{script}` may not pass the coverage flags on.",
              file=sys.stderr)
        return None
    # A report whose paths start from another folder names no file here, and every changed file would read as
    # loaded by no test.
    if not any(os.path.isfile(path) and not path.startswith("..") for path in hits):
        print(f"{name}'s lcov report names no file of this folder: {', '.join(sorted(hits)[:5]) or 'none'}.",
              file=sys.stderr)
        return None
    return hits


GATES = ("vitest.config.", "vite.config.", "vitest.workspace.", "jest.config.", "package.json", "bunfig.toml")


def own_gate():
    """Whether the project may fail its tests by a coverage threshold of its own: a file that holds a runner's
    settings, here or in a folder above up to the repository's root, says `threshold` (vitest's
    `coverage.thresholds`, jest's `coverageThreshold`, bun's `coverageThreshold`). The sensor's flags set every
    threshold to nothing, so its run would pass where the project's own fails."""
    here, root = os.path.realpath("."), top()
    while True:
        for name in os.listdir(here):
            if name.startswith(GATES) and os.path.isfile(os.path.join(here, name)):
                try:
                    with open(os.path.join(here, name), encoding="utf-8", errors="replace") as f:
                        if "hreshold" in f.read():
                            return True
                except OSError:
                    pass
        if here == root or os.path.dirname(here) == here:
            return False
        here = os.path.dirname(here)


def main():
    data = profile()
    files = sources(data["tests"])
    if not files:
        return 0
    try:
        with open("package.json", encoding="utf-8") as f:
            scripts = json.load(f).get("scripts") or {}
    except (OSError, ValueError) as e:
        print(f"package.json could not be read: {e}", file=sys.stderr)
        return 2
    # The project's own test command, where its [[projects]] entry names one: a script of package.json it starts is
    # read as the `test` script is, and any other command is the text to read and to run.
    own = untested.own_tests()
    script = (named_script(own, scripts) or own) if own else scripts.get("test")
    direct = bool(own) and script == own
    if not script:
        print("package.json has no `test` script, so there are no tests to measure.", file=sys.stderr)
        return 2
    if not shutil.which("node"):
        print("no node on PATH", file=sys.stderr)
        return 127
    m = manager(data["managers"])
    command, env = own or test_command(m), dict(os.environ)
    name, part = runner(script)
    if untested.serving() and (part or (name != "node" and own_gate())):
        return None  # the run with coverage on would not be the project's own test run: verify runs that
    if part:
        command, env, direct = part, dict(env, PATH=bins()), True
    elif direct:
        env = dict(env, PATH=bins())
    try:
        texts = stripped(files)
        if name == "node":
            hits = v8(command, env, files, texts)
        else:
            with tempfile.TemporaryDirectory(prefix="rail-lcov-") as folder:
                hits = lcov_run(m, command, env, script, name, folder, files, direct=direct)
    except Unfetched as e:
        print(e, file=sys.stderr)
        return 2
    except (RuntimeError, ValueError, KeyError, OSError) as e:
        print(f"The coverage could not be read: {e}", file=sys.stderr)
        return 2
    if hits is None:
        return FAILED[0] if FAILED else 2
    # A tool or a source map lists a closing brace or a comment where it put code out for it: such a line is no
    # line a test runs.
    for path in files:
        if path in hits:
            with open(path, encoding="utf-8", errors="replace") as f:
                written = code_lines(f.read())
            hits[path] = {n: h for n, h in hits[path].items() if n in written}
    # A file with nothing left to run once its types are gone (types only) is loaded by no test, and rightly.
    measured = [p for p in files if texts.get(p) is None or code_lines(texts[p])]
    return untested.report(hits, measured, measured)


if __name__ == "__main__":
    sys.exit(untested.serve("typescript-untested", main))
