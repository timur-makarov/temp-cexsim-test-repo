#!/usr/bin/env python3
"""Rail's Rust lint (rail docs sensors): clippy with the set of cargo-clippy/lints.toml and the settings of
cargo-clippy/clippy.toml, never the project's own. One violation a line, `path:line: message (lint)`, with the
path from the folder it runs in, and exit 1 with any.

It runs clippy over the package of the folder it runs in, its tests included, and reads clippy's JSON messages
whatever cargo's exit code is. Each lint of the set is passed as `--force-warn`, which neither a `#[allow]` or
`#[expect]` in the source nor the project's `[lints]` table can lower, each lint of its `allow` as `-A`, and
`--cap-lints warn` keeps a crate's own `#![deny]` from turning a finding into a failed build. rustc's lints of the
`unused` group that warn by default are on the same way, but for `dead_code`, which is a plain warning: the
project's `[lints]` can't lower it, an attribute in the source can (clippy's `allow_attributes` reports an
`#[allow]`, the profile's rule forbids an `#[expect]`). Dead code is what the compiler sees no use of: a private
or `pub(crate)` item, and one only the tests use. A `pub` item is never dead to it, in a library or a binary.
Code that does not compile is no clean result: the errors are printed and the exit is 2, as for any failure of
cargo itself.

With --fix it runs `cargo clippy --fix` instead (fixed(), below), with the same lints as plain warnings, so a
suppression in the source still holds there. Clippy applies only the suggestions it marks machine-applicable,
and cargo puts a file back when the fixed code does not build.

usage: cargo-clippy.py [--fix] [CARGO ARGS...]
"""

import json
import os
import re
import subprocess
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "cargo-clippy")


def known():
    """({lint: default level}, {group: [lints]}) of the clippy that cargo runs here: rustup picks the toolchain
    the project names, so its lints are the ones that count."""
    text = subprocess.run(["clippy-driver", "-W", "help"], capture_output=True, text=True, check=True).stdout
    lints, groups, section = {}, {}, None
    for line in text.splitlines():
        if line.startswith("Lint checks "):
            section = lints
        elif line.startswith("Lint groups "):
            section = groups
        elif section is not None:
            m = re.match(r"\s+(\S+)\s+(\S.*)$", line)
            if not m or m.group(1) in ("name", "----"):
                continue
            name = m.group(1).replace("-", "_")
            if section is lints:
                lints.setdefault(name, m.group(2).split()[0])
            else:
                groups.setdefault(name, [x.strip().replace("-", "_") for x in m.group(2).split(",")])
    return lints, groups


def flags(fix):
    """The lint flags. The sensor names each lint with --force-warn; the fix gives the groups with -W, then the
    exceptions, since a later -A can't lower a forced one and the fix should leave alone what the source allows."""
    with open(os.path.join(SETTINGS, "lints.toml"), "rb") as f:
        sets = tomllib.load(f)
    lints, groups = known()
    allow = ["clippy::" + name for name in sets["allow"]]
    unused = [name for name in groups.get("unused", []) if lints.get(name) == "warn"]
    missing = [name for name in [*sets["groups"], *sets["on"], *allow, *sets["off"]]
               if name not in lints and name not in groups]
    if missing:
        print(f"cargo-clippy.py: this clippy has no lint {', '.join(missing)}; left out", file=sys.stderr)
    if fix:
        named = [("-W", g) for g in sets["groups"]] + [("-A", n) for n in allow] + [("-W", n) for n in sets["on"]]
    else:
        wanted = [n for g in sets["groups"] for n in groups.get(g, []) if n not in allow]
        # dead_code is not forced: the test harness allows a binary's `main`, which a test build never calls, and
        # forced, all that `main` reaches would read as dead.
        forced = list(dict.fromkeys([*wanted, *sets["on"], *(n for n in unused if n != "dead_code")]))
        # `allow` is passed too: three of its lints (type_complexity, too_many_arguments, doc_lazy_continuation)
        # warn by default, and would warn here without it.
        named = [("--force-warn", n) for n in forced] + [("-W", "dead_code")] + [("-A", n) for n in allow]
    named += [("-A", n) for n in sets["off"]]
    return [x for flag, name in named if name in lints or name in groups for x in (flag, name)]


def where(span, folder, root):
    """The span's file from `folder`, or that of the macro call it came from; None for a file outside it."""
    while span:
        path = os.path.normpath(os.path.join(root, span["file_name"]))
        if path == folder or path.startswith(folder + os.sep):
            return os.path.relpath(path, folder), span["line_start"]
        span = (span.get("expansion") or {}).get("span")
    return None


def sources(folder):
    """{path: bytes} of the package's Rust files, build output aside."""
    found = {}
    for top, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "target" and not d.startswith(".")]
        for name in files:
            if name.endswith(".rs"):
                path = os.path.join(top, name)
                with open(path, "rb") as f:
                    found[path] = f.read()
    return found


def put(now, wanted):
    """Writes back each file whose text differs between the two snapshots, as `wanted` has it."""
    for path in set(now) | set(wanted):
        if now.get(path) == wanted.get(path):
            continue
        if path in wanted:
            with open(path, "wb") as f:
                f.write(wanted[path])
        else:
            os.remove(path)


def verdict(args):
    """What the profile's `lint` part of verify says, read from its JSON messages: (whether it passes, the
    multiset of its findings as (file, lint, message)). Run with the same flags, so cargo keeps its result for
    the verify that follows."""
    done = subprocess.run(["cargo", "clippy", "--all-targets", "--locked", "--message-format=json", *args,
                           "--", "-D", "warnings"], capture_output=True, text=True, errors="replace")
    found = {}
    for line in done.stdout.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        message = record.get("message") if record.get("reason") == "compiler-message" else None
        if message and message["level"] in ("error", "warning"):
            primary = next((s["file_name"] for s in message["spans"] if s.get("is_primary")), "")
            key = (primary, (message.get("code") or {}).get("code"), message["message"])
            found[key] = found.get(key, 0) + 1
    return done.returncode == 0, found


def fixed(args, env, lint_flags):
    """cargo clippy --fix, again until it changes nothing: one round's fix can leave code that a lint of `verify`
    fixes in the next (`map(|s| s.to_string())` becomes `cloned()`, then `to_vec()`). When the result fails the
    lint part of verify for something it did not fail for before, every file goes back as it was and the exit is
    1: a fix must never cost a ship."""
    folder = os.path.realpath(os.getcwd())
    before = sources(folder)
    command = ["cargo", "clippy", "--fix", "--allow-dirty", "--allow-staged", "--all-targets", "--locked", *args,
               "--", "--cap-lints", "warn", *lint_flags]
    now = before
    for _ in range(3):
        code = subprocess.run(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                              errors="replace")
        if code.returncode != 0:
            print(code.stderr[-4000:], file=sys.stderr)
            break
        last, now = now, sources(folder)
        if now == last:
            break
    if now == before:
        return code.returncode
    passes, after = verdict(args)
    if passes:
        return code.returncode
    put(now, before)
    _, old = verdict(args)
    worse = sorted(key for key, n in after.items() if n > old.get(key, 0))
    if not worse:  # what fails was there before the fix
        put(before, now)
        return code.returncode
    print("cargo clippy --fix was undone: its result fails `cargo clippy -- -D warnings` for "
          + "; ".join(f"{path} {lint or ''} {message}".strip() for path, lint, message in worse), file=sys.stderr)
    return 1


def main():
    args = sys.argv[1:]
    fix = args[:1] == ["--fix"]
    if fix:
        args = args[1:]
    env = dict(os.environ, CLIPPY_CONF_DIR=SETTINGS)
    try:
        lint_flags = flags(fix)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"cargo-clippy.py: clippy-driver -W help failed: {e}", file=sys.stderr)
        return 127 if isinstance(e, FileNotFoundError) else 2
    if fix:
        return fixed(args, env, lint_flags)

    folder = os.path.realpath(os.getcwd())
    try:
        located = subprocess.run(["cargo", "locate-project", "--workspace", "--message-format", "plain"],
                                 capture_output=True, text=True, check=True).stdout.strip()
        with open(os.path.join(folder, "Cargo.toml"), "rb") as f:
            virtual = "package" not in tomllib.load(f)
    except FileNotFoundError as e:
        print(f"cargo-clippy.py: {e}", file=sys.stderr)
        return 127
    except (OSError, subprocess.CalledProcessError, tomllib.TOMLDecodeError) as e:
        print(f"cargo-clippy.py: no Cargo package here: {e}", file=sys.stderr)
        return 2
    root = os.path.realpath(os.path.dirname(located))
    command = ["cargo", "clippy", "--all-targets", "--locked", "--message-format=json", *args,
               "--", "--cap-lints", "warn", *lint_flags]
    done = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace")
    found, errors, finished = {}, [], None
    for line in done.stdout.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("reason") == "build-finished":
            finished = record.get("success")
        if record.get("reason") != "compiler-message":
            continue
        # A workspace's other members are linted too when this package uses them: they are theirs to report.
        home = os.path.dirname(os.path.realpath(record.get("manifest_path") or ""))
        if home != folder and not (virtual and home.startswith(folder + os.sep)):
            continue
        message = record["message"]
        if message["level"] == "error":
            errors.append(message.get("rendered") or message["message"] + "\n")
            continue
        if message["level"] != "warning":
            continue
        primary = next((s for s in message["spans"] if s.get("is_primary")), None)
        at = where(primary, folder, root)
        if at:
            code = (message.get("code") or {}).get("code") or "warning"
            found[f"{at[0]}:{at[1]}: {message['message']} ({code})"] = None  # a lib's line comes from its tests too
    if errors or finished is not True:
        print("cargo clippy did not build the package, so nothing was checked:", file=sys.stderr)
        print("".join(dict.fromkeys(errors)) or done.stderr[-4000:], file=sys.stderr)
        return 2
    for line in sorted(found, key=lambda v: (v.split(":")[0], int(v.split(":")[1]))):
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
