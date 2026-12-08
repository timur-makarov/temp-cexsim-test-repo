#!/usr/bin/env python3
"""The Rust sensor `rust-untested` (rail docs sensors): the lines a change adds to a package's Rust files that the
package's tests did not run. One line each, `path:line: no test ran this line`, with the path from the package's
folder, which is where it runs; exit 0 for none, 1 for some, 3 when the tests failed with coverage on, 2 when the
build or the coverage tools failed.

rustc counts what runs itself (`-C instrument-coverage`), and the llvm-tools component of rustup reads what it
counted: llvm-profdata merges the counts the test processes wrote, llvm-cov turns them into an lcov report. The
tools must be those of the toolchain that built the tests, as the format of the counts follows LLVM's version.

Only the package's own crates are instrumented, through a wrapper of rustc that adds the flag when cargo says the
crate is the package's (CARGO_PRIMARY_PACKAGE): its dependencies are built as plain code, and RUSTFLAGS and the
project's own flags are left as they are. Cargo does not rebuild a crate for a new wrapper, so the instrumented build
must go into a target folder of its own, or `verify` would run instrumented tests: `verify`'s build is never thrown
away, and the second build is kept for the next run.

That folder is one for all the worktrees of a clone, in the git common dir (rail/cache/rust-untested, and in it a
folder by the workspace's place in the repository), so the dependencies are built once for a repository and not
once for a ticket. Outside a git repository it is `rail-untested` in the package's target folder. Two things
make one folder for several checkouts safe:
- Cargo names what it builds of a workspace's own crates the same in every checkout, and decides that a crate
  needs no rebuild from the times of its files alone. A checkout whose files are older than the last build of
  another checkout would be measured on that other checkout's code. So the folder notes which checkout built in
  it last, and when another one comes, everything cargo built from a path (the workspace's crates and the path
  dependencies) is cleaned first. The dependencies from a registry or from git stay.
- A test of a binary runs the copy cargo leaves in the folder under the binary's name, which another checkout's
  build replaces. So the build, the tests and the reading of the counts all happen under one file lock, and a
  second run of the sensor for the same repository waits for the first.

The tests are those `verify` runs for a package, `cargo test --locked -p NAME`, and must pass. Where the project's
[[projects]] entry replaces verify, they are the command its `tests` names (RAIL_TESTS), run with the same
environment: every test target of the package is still built, and only the ones that command runs count. Doc tests run and
count for nothing: rustdoc builds each one apart and keeps no binary on stable Rust, so llvm-cov cannot read what
they ran, and a line only a doc test runs is reported. A crate's binary that its integration tests run
(CARGO_BIN_EXE_*) is instrumented too and counts.

What the counts get wrong, handled here:
- A changed file the package's crates do not take in (no `mod` names it) is in no report: it is reported as one
  that no test loads. Which files a crate takes in is read from the dep-info files rustc writes beside the crate.
- A file a crate takes in that holds no code (types and constants only) is in no report either, and is clean.
- The lines of a `#[cfg(test)]` item or a `#[test]` function inside a source file are tests: nothing on them is
  reported, as for a file under tests/. A test that panics on purpose never runs the lines after the panic, and
  a helper of the tests that none calls is counted as code no test ran. A file of a module declared as tests
  (`#[cfg(test)] mod tests;`), or in its folder, is a test file.
- A line that holds only closing brackets, or only an attribute, is no code. rustc counts the `}` after a `return`
  as code that never ran, and puts what a derive macro writes on the attribute's line.
- A line counts as run when any part of it ran. A match arm on one line counts as run when its pattern was tried,
  as it is whenever a later arm is reached: only a body on lines of its own is told apart.
- An lcov report that names none of the package's files says nothing: the sensor could not run.
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import untested  # noqa: E402

# Adds the flag to the package's own crates. A build script and a procedural macro run inside the build, where
# no test runs them, and are left plain. Python and not sh: dash drops the variables whose names hold a `-`, and
# cargo passes a test the path of the crate's binary in one (CARGO_BIN_EXE_notes-cli).
WRAPPER = """#!{python} -IS
import os, sys
args = sys.argv[1:]
pairs = list(zip(args, args[1:]))
if os.environ.get("CARGO_PRIMARY_PACKAGE") and ("--crate-type", "proc-macro") not in pairs \\
        and not any(a == "--crate-name" and b.startswith("build_script_") for a, b in pairs):
    args.extend(["-C", "instrument-coverage"])
os.execv(args[0], args)
"""
TEST_ATTRIBUTE = re.compile(r"#\[\s*(?:test\s*\]|cfg\s*\((.*)\)\s*\])")


def failed(message, code=2):
    print(f"untested_rust.py: {message}", file=sys.stderr)
    return code


def run(command, **kw):
    return subprocess.run(command, capture_output=True, text=True, errors="replace", check=False, **kw)


def shared(root, fallback):
    """The folder of the instrumented build of the workspace at `root`: in the clone's git common dir, by the
    workspace's place in the repository, or `fallback` outside a git repository."""
    common = run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=root)
    top = run(["git", "rev-parse", "--show-toplevel"], cwd=root)
    if common.returncode != 0 or top.returncode != 0 or not common.stdout.strip():
        return fallback
    place = os.path.relpath(os.path.realpath(root), os.path.realpath(top.stdout.strip()))
    name = "@" + ("" if place == "." else place.replace(os.sep, "@"))
    return os.path.join(common.stdout.strip(), "rail", "cache", "rust-untested", name)


@contextlib.contextmanager
def alone(target):
    """Holds the folder's lock: a file lock, so it goes when the process ends, however it ends."""
    import fcntl

    with open(os.path.join(target, "rail.lock"), "w", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def taken_over(target, root, env):
    """Makes the folder this checkout's, under the lock: cleans what cargo built there from a path when another
    checkout built last, and notes this one. Returns an error text, or None."""
    note = os.path.join(target, "rail-checkout")
    try:
        with open(note, encoding="utf-8") as f:
            last = f.read().strip()
    except OSError:
        last = ""
    here = os.path.realpath(root)
    if last == here:
        return None
    if last:
        meta = run(["cargo", "metadata", "--locked", "--format-version", "1"], cwd=root)
        try:
            names = sorted({p["name"] for p in json.loads(meta.stdout)["packages"] if not p.get("source")})
        except (ValueError, KeyError):
            return f"cargo metadata failed: {meta.stderr[-2000:]}"
        cleaned = run(["cargo", "clean", "--locked", *[x for n in names for x in ("-p", n)]], cwd=root, env=env)
        if cleaned.returncode != 0:
            return f"cargo clean failed in {target}:\n{cleaned.stderr[-2000:]}"
    with open(note, "w", encoding="utf-8") as f:  # before the build: a build that is cut short is this checkout's
        f.write(here + "\n")
    return None


def candidates(files):
    """The changed Rust files that are the package's code: not its tests and benches (the profile's `tests`), not
    a build script or an example, which no test runs, and not a file of a package below this one."""
    found = []
    for path in files:
        parts = path.split("/")
        if "tests" in parts[:-1] or "benches" in parts[:-1] or parts[0] == "examples" or path == "build.rs":
            continue
        if any(os.path.isfile(os.path.join(*parts[:i], "Cargo.toml")) for i in range(1, len(parts))):
            continue
        found.append(path)
    return found


def llvm_tools():
    """The paths of llvm-profdata and llvm-cov of the toolchain that builds here, or None."""
    sysroot = run(["rustc", "--print", "sysroot"]).stdout.strip()
    host = re.search(r"^host: (\S+)", run(["rustc", "-vV"]).stdout, re.MULTILINE)
    if not sysroot or not host:
        return None
    folder = os.path.join(sysroot, "lib", "rustlib", host.group(1), "bin")
    tools = [os.path.join(folder, name) for name in ("llvm-profdata", "llvm-cov")]
    return tools if all(os.access(t, os.X_OK) for t in tools) else None


def strip_code(text, literal=" "):
    """The text with comments, strings and character literals blanked out, line breaks kept: braces in them must
    not count. `literal` is what each character of a string or a character literal becomes."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            out.append(" " * (end - i))
            i = end
        elif text.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif text.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif m := re.compile(r'b?r(#*)"').match(text, i):
            if i and (text[i - 1].isalnum() or text[i - 1] == "_"):
                out.append(c)
                i += 1
                continue
            end = text.find('"' + m.group(1), m.end())
            end = n if end < 0 else end + 1 + len(m.group(1))
            out.append(re.sub(r"[^\n]", literal, text[i:end]))
            i = end
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(re.sub(r"[^\n]", literal, text[i:j + 1]))
            i = j + 1
        elif c == "'" and (m := re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|.)|[^\\'\n])'").match(text, i)):
            out.append(literal * (m.end() - i))  # a char literal; a lifetime has no closing quote
            i = m.end()
        else:
            out.append(c)
            i += 1
    return "".join(out)


def test_items(code):
    """(start, end) of each item of the stripped code that is marked `#[test]` or `#[cfg(...)]` with `test` and no
    `not(`: from the attribute to the item's closing brace, or to its `;`."""
    found = []
    for m in TEST_ATTRIBUTE.finditer(code):
        predicate = m.group(1)
        if predicate is not None and (not re.search(r"\btest\b", predicate) or "not(" in predicate.replace(" ", "")):
            continue
        i, depth = m.end(), 0
        while i < len(code):
            c = code[i]
            if c == "[" and code[i - 1] == "#":  # another attribute on the same item
                close = code.find("]", i)
                i = close if close >= 0 else i
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
            elif c == ";" and depth == 0:
                break
            i += 1
        found.append((m.start(), i))
    return found


def test_lines(text):
    """The numbers of the lines of the file's test items."""
    code = strip_code(text)
    return {n for start, end in test_items(code)
            for n in range(code.count("\n", 0, start) + 1, code.count("\n", 0, end) + 2)}


def not_code(text):
    """The numbers of the lines that hold only closing brackets, or only an attribute. rustc counts the `}` after a
    `return` as code that never ran, and puts what a derive macro writes on the attribute's line; no test can be
    written for either, and every line of code of a block that did not run is reported on its own. A line that
    holds a string is code: one string of a table, on a line of its own, is all commas once it is blanked."""
    found = set()
    for n, line in enumerate(strip_code(text, literal="s").splitlines(), 1):
        line = line.strip()
        if line and (not line.strip("})];,") or re.fullmatch(r"#!?\[.*\]", line)):
            found.add(n)
    return found


def test_files(path, text, roots):
    """The paths of the files and folders of the modules that `path` declares as tests (`#[cfg(test)] mod tests;`),
    relative to the same folder as `path`. `roots` are the crates' root files, whose modules sit beside them."""
    code = strip_code(text)
    folder, name = os.path.split(path)
    if path not in roots and name not in ("mod.rs", "lib.rs", "main.rs"):
        folder = os.path.join(folder, name[:-3])
    found = []
    for start, end in test_items(code):
        for m in re.finditer(r"\bmod\s+(?:r#)?(\w+)\s*;", code[start:end + 1]):
            found += [os.path.join(folder, m.group(1) + ".rs"), os.path.join(folder, m.group(1)) + os.sep]
    return found


def dep_sources(artifact, root):
    """The source files rustc read for a crate, from the dep-info file beside what it built, as real paths."""
    found = set()
    for name in artifact.get("filenames") or []:
        stem, ext = os.path.splitext(name)
        if ext not in ("", ".rlib", ".rmeta", ".so", ".dylib", ".a", ".exe", ".dll"):
            continue
        folder, base = os.path.split(stem)
        for dep in {os.path.join(folder, base + ".d"),
                    os.path.join(folder, base[3:] + ".d") if base.startswith("lib") else ""}:
            if not dep or not os.path.isfile(dep):
                continue
            with open(dep, encoding="utf-8", errors="replace") as f:
                for line in f:
                    head, sep, rest = line.partition(": ")
                    if not sep or not head.endswith(".d"):
                        continue
                    for path in re.split(r"(?<!\\) ", rest.strip()):
                        path = path.replace("\\ ", " ")
                        if path.endswith(".rs"):
                            found.add(os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path)))
    return found


def main():
    files = candidates(untested.changed([".rs"]))
    if not files:
        return 0
    if not shutil.which("cargo"):
        return failed("cargo is not on this machine", 127)
    tools = llvm_tools()
    if not tools:
        return failed("the llvm-tools component of this toolchain is missing: rustup component add llvm-tools", 127)

    here = os.path.realpath(".")
    meta = run(["cargo", "metadata", "--no-deps", "--locked", "--format-version", "1"])
    try:
        meta = json.loads(meta.stdout)
    except ValueError:
        return failed(f"cargo metadata failed: {meta.stderr[-2000:]}")
    package = next((p for p in meta["packages"]
                    if os.path.realpath(os.path.dirname(p["manifest_path"])) == here), None)
    if package is None:
        return failed("no Cargo package in this folder")
    root = meta["workspace_root"]
    if untested.serving() and os.path.realpath(root) == here and \
            meta.get("workspace_default_members", meta["workspace_members"]) != [package["id"]]:
        return None  # `cargo test` at a workspace's root tests more packages than this one: verify runs that
    target = shared(root, os.path.join(meta["target_directory"], "rail-untested"))
    os.makedirs(target, exist_ok=True)
    with alone(target):
        return measured(files, package, root, target, here, tools)


def measured(files, package, root, target, here, tools):
    """The sensor's work in the folder of the instrumented build, which the caller holds alone."""
    profdata, llvm_cov = tools
    wrapper, text = os.path.join(target, "rustc-wrapper.py"), WRAPPER.format(python=sys.executable)
    try:
        with open(wrapper, encoding="utf-8") as f:
            same = f.read() == text
    except OSError:
        same = False
    if not same:  # rewritten only when it differs, should a cargo ever fingerprint the wrapper
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(wrapper, 0o755)

    counts = tempfile.mkdtemp(prefix="rail-untested-")
    try:
        env = dict(os.environ, RUSTC_WRAPPER=wrapper, CARGO_TARGET_DIR=target,
                   LLVM_PROFILE_FILE=os.path.join(counts, "%p-%m.profraw"))
        env.pop("RUSTC_WORKSPACE_WRAPPER", None)
        wrong = taken_over(target, root, env)
        if wrong:
            return failed(wrong)
        spec = ["--locked", "-p", f"{package['name']}@{package['version']}"]
        built = run(["cargo", "test", "--no-run", "--message-format=json-render-diagnostics", *spec], env=env)
        if built.returncode != 0:
            untested.ran(built.returncode, built.stdout + built.stderr)
            return failed(f"the tests did not build with coverage on:\n{built.stderr[-4000:]}")
        objects, compiled = [], set()
        for line in built.stdout.splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("reason") != "compiler-artifact" or record.get("package_id") != package["id"]:
                continue
            compiled |= dep_sources(record, root)
            if record.get("executable"):
                objects.append(record["executable"])
        if not objects:
            return failed("cargo built no test of this package")
        command = untested.own_tests()
        if command:
            # The project's own test command, in the same environment: cargo then builds and runs the instrumented
            # tests it names, and the test binaries it leaves out write no counts.
            code, printed = untested.shell(command, env)
        else:
            command = "cargo test " + " ".join(spec)
            tested = run(["cargo", "test", *spec], env=env)
            code, printed = tested.returncode, tested.stdout + tested.stderr
        untested.ran(code, printed)
        if code != 0:
            return untested.tests_failed(command, printed)
        raw = [os.path.join(counts, n) for n in os.listdir(counts) if n.endswith(".profraw")]
        if not raw:
            return failed("the tests ran and wrote no coverage counts")
        merged = os.path.join(counts, "all.profdata")
        done = run([profdata, "merge", "-sparse", "-o", merged, *raw])
        if done.returncode != 0:
            return failed(f"llvm-profdata merge failed:\n{done.stderr[-2000:]}")
        objects = list(dict.fromkeys(objects))
        command = [llvm_cov, "export", "-format=lcov", f"-instr-profile={merged}", objects[0]]
        command += [x for o in objects[1:] for x in ("-object", o)]
        done = run(command)
        if done.returncode != 0:
            return failed(f"llvm-cov export failed:\n{done.stderr[-2000:]}")
    finally:
        shutil.rmtree(counts, ignore_errors=True)

    hits = untested.lcov(done.stdout, root)
    mine = {os.path.relpath(p, here) for p in compiled if p.startswith(here + os.sep)}
    roots = {os.path.relpath(os.path.realpath(t["src_path"]), here) for t in package["targets"]}
    tests = []
    for path in mine:
        with open(path, encoding="utf-8", errors="replace") as f:
            tests += test_files(path, f.read(), roots)
    files = [path for path in files if not any(path == t or path.startswith(t) for t in tests)]
    if not mine & set(hits):
        return failed(f"the coverage report names none of the package's files; it names"
                      f" {', '.join(sorted(hits)[:5]) or 'no file'}")
    if not files:
        return 0
    for path in files:
        if path in mine:
            hits.setdefault(path, {})  # taken in, and no line of code in it
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            for n in test_lines(text) | not_code(text):
                hits[path].pop(n, None)
    return untested.report(hits, files, unmeasured=[p for p in files if p not in mine])


if __name__ == "__main__":
    sys.exit(untested.serve("rust-untested", main))
