#!/usr/bin/env python3
"""Rail's typescript-deps sensor (rail docs sensors): the dead exports and types, unused dependencies, imports of a
package no package.json declares, and import cycles that a change introduces. fallow compares the change with the
base itself (`audit --base`, gate new-only), so a finding on a line the change did not touch counts: an export
left with no importer when the change removed its last import, or the file a cycle the change closes starts from.

fallow reads Rail's settings (fallow.json) and none of the project's: with -c it loads no config file of the
project. Its cache goes outside the repository, one per repository and workspace. It needs the project's
node_modules, which `setup` installs before any sensor runs.

A member of a pnpm workspace is read with the whole workspace, from its root: from the member's folder alone, an
export that another member imports looks unused. Each project keeps the findings in its own files (the nearest
package.json above the file is its own), so the root and a member never report the same one, and the paths are
named from the workspace's root (the sensor's `relative_to`).

One violation a line, `path:line: message`, for each finding fallow marks as introduced; one it inherits from the
base is not printed. Exit 0 for none, 1 for some, 2 when fallow failed, 125 when the base shares no commit with
HEAD in this clone, 127 when fallow is not on PATH.

usage: fallow.py
"""

import hashlib
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fallow.json")
WORDS = {
    "unused_files": "no module imports this file, so its exports are dead",
    "unused_exports": "export {name} is imported nowhere",
    "unused_types": "exported type {name} is used nowhere",
    "test_only_exports": "export {name} is used only by tests",
    "unused_dependencies": "dependency {name} is imported nowhere",
    "unused_dev_dependencies": "devDependency {name} is used nowhere",
    "unused_optional_dependencies": "optionalDependency {name} is imported nowhere",
    "circular_dependencies": "import cycle: {name}",
    "unlisted_dependencies": "package {name} is imported and no package.json declares it",
}


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()


def names_members(folder):
    """A package.json with `workspaces`, as npm, Yarn and Bun read it: the folder is a workspace's root."""
    try:
        with open(os.path.join(folder, "package.json"), encoding="utf-8") as f:
            return bool(json.load(f).get("workspaces"))
    except (OSError, ValueError, AttributeError):
        return False


def workspace():
    """The folder fallow reads from: the nearest one up to the repository's root that holds pnpm-workspace.yaml
    or a package.json with `workspaces`, or this one. The engine names the findings from that folder too."""
    here = os.path.realpath(".")
    top = os.path.realpath(git("rev-parse", "--show-toplevel") or here)
    while True:
        if os.path.isfile(os.path.join(here, "pnpm-workspace.yaml")) or names_members(here):
            return here
        if here == top or os.path.dirname(here) == here:
            return os.path.realpath(".")
        here = os.path.dirname(here)


def owner(root, path):
    """The folder of the nearest package.json above a path of the workspace."""
    here = os.path.dirname(os.path.join(root, path))
    while here != root and not os.path.isfile(os.path.join(here, "package.json")) and here.startswith(root):
        here = os.path.dirname(here)
    return here


def cache(root):
    """A cache folder outside the repository, shared by the worktrees of one repository, one per workspace."""
    common = os.path.realpath(git("rev-parse", "--git-common-dir") or ".")
    prefix = os.path.relpath(root, os.path.realpath(git("rev-parse", "--show-toplevel") or "."))
    key = hashlib.sha256(f"{common}\0{prefix}".encode()).hexdigest()[:16]
    home = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(home, "rail", "fallow", key)


def own_name(root):
    try:
        with open(os.path.join(root, "package.json"), encoding="utf-8") as f:
            return json.load(f).get("name")
    except (OSError, ValueError, AttributeError):
        return None


def lines(report, root):
    """`path:line: message` for each introduced finding of a fallow audit JSON report. A member's dependency on the
    package at the workspace's root is not one: fallow reads that package's files as the root's own and credits no
    import of them to the dependency."""
    found, name = [], own_name(root)
    for kind, words in WORDS.items():
        for item in (report.get("dead_code") or {}).get(kind) or []:
            if not item.get("introduced") or (name and item.get("package_name") == name):
                continue
            if kind == "unlisted_dependencies":
                # One finding for each import of the package, where the import is.
                for place in item.get("imported_from") or []:
                    found.append(f"{place.get('path') or 'package.json'}:{place.get('line') or 1}:"
                                 f" {words.format(name=item.get('package_name') or '')} (fallow unlisted-dependencies)")
                continue
            if kind == "circular_dependencies":
                files = item.get("files") or []
                name = " -> ".join([*files, files[0]] if files else [])
                path = (item.get("edges") or [{}])[0].get("path") or (files or ["."])[0]
            else:
                name = item.get("export_name") or item.get("package_name") or ""
                path = item.get("path") or "package.json"
            found.append(f"{path}:{item.get('line') or 1}: {words.format(name=name)} (fallow {kind.replace('_', '-')})")
    return found


def main():
    base = os.environ.get("RAIL_BASE") or "HEAD"
    common.base()  # fallow stops with exit 2 on such a base; this says what it lacks, with the exit that says so
    root, here = workspace(), os.path.realpath(".")
    env = dict(os.environ, FALLOW_CACHE_DIR=cache(root))
    try:
        done = subprocess.run(["fallow", "audit", "-c", SETTINGS, "--root", root, "--base", base, "--gate", "new-only",
                               "--only", "dead-code", "--format", "json", "--quiet"],
                              capture_output=True, text=True, errors="replace", env=env, cwd=root)
    except FileNotFoundError:
        print("fallow is not on PATH")
        return 127
    try:
        report = json.loads(done.stdout)
    except ValueError:
        report = None
    if done.returncode not in (0, 1) or not isinstance(report, dict):
        sys.stdout.write(done.stdout + done.stderr)
        return 2
    found = [line for line in lines(report, root) if owner(root, line.split(":", 1)[0]) == here]
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
