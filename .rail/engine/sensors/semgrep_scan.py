"""Semgrep with Semgrep's own rules, on the files a change touches (rail docs sensors).

    python3 "$RAIL_ENGINE/sensors/semgrep_scan.py" python          # the folders of rules to read, by name
    python3 "$RAIL_ENGINE/sensors/semgrep_scan.py" python --all    # every tracked file, for a person who adopts a tree

The rules are not Rail's and are in no repository: Rail's list of tools names their repository and one commit of it,
and a machine fetches that when it is set up (rail docs languages). Without them there is nothing to check with,
and the sensor says so as a tool that is missing. Only the files the change adds or edits are read: a rule looks
at one file at a time, and only a finding on a line the change adds counts, so the rest of the tree would be
read for nothing. Semgrep is told to send no usage data, to look for no newer version, and to take no notice of a
`nosemgrep` comment. It prints `path:line: rule: message` and exits 1 when there is a finding.

Of the fetched rules only those of a `security` folder are read, and none of an `audit` folder below it or whose
own metadata says `subcategory: audit`: an audit rule marks a place to look at, not a fault, and the rules of
correctness, best practice, maintainability and portability are taste a linter of the profile already holds or a
project may not share. Over 1,330 past commits of eight projects the whole set failed 71, and these rules 1 (rail
docs sensors). A project's own folder of rules is read whole.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

sys.dont_write_bytecode = True  # no __pycache__ beside Rail's scripts: they are files of the project's repository
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

NAME = "semgrep-rules"
# Rules of a `security` folder that are left out all the same, by the id a finding prints.
# use-defusedcsv reports every use of the csv module and asks for a package in its place: a ticket whose scope has
# no manifest cannot give that, and a worker that was held to it imported the package without declaring it.
LEFT_OUT = {"python.lang.security.use-defusedcsv"}
FILES = 400  # the files one run of semgrep is given: a command line has a longest length
# The files a folder's rules read. Semgrep takes many seconds to load a folder of rules before it looks at a file,
# so a change with no such file does not start it.
READS = {"python": (".py", ".pyi"), "typescript": (".ts", ".tsx", ".mts", ".cts"),
         "javascript": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), "go": (".go",),
         "rust": (".rs",)}


def rules():
    """The folder the rules are in: the one the list's `env` variable names, or the fetched one (toolbox.folder)."""
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools.toml"), "rb") as f:
        entry = tomllib.load(f)[NAME]
    named = os.environ.get(entry.get("env") or "")
    if named:
        return named, True
    tools = os.environ.get("RAIL_TOOLS_DIR") or os.path.join(os.path.expanduser("~"), ".local")
    folder = os.path.join(tools, "share", "rail", NAME, entry["commit"])
    return (folder if os.path.isfile(os.path.join(folder, ".rail-fetched")) else None), False


# `subcategory: audit` in a rule's metadata, as a word, in a list in brackets, or as an item of a block list.
AUDIT = re.compile(r"""(?m)^[ \t]*subcategory:[ \t]*(?:["']?audit\b|\[[^\]\n]*\baudit\b"""
                   r"""|\n(?:[ \t]*-.*\n)*?[ \t]*-[ \t]*["']?audit\b)""")


def audit(path):
    """Whether a rule's own metadata calls it an audit rule, wherever its file stands."""
    with open(path, encoding="utf-8") as f:
        return AUDIT.search(f.read()) is not None


def chosen(root, name, into):
    """Copy the rule files of one folder of the fetched rules that are read (see the top of this file) into the
    folder `into`, under the paths they have, and return how many. Semgrep takes a folder of rules three times as
    fast as the same files named one by one, and a rule's id is its path."""
    count = 0
    for folder, _, files in os.walk(os.path.join(root, name)):
        parts = os.path.relpath(folder, root).split(os.sep)
        if "security" not in parts or "audit" in parts:
            continue
        for file in sorted(files):
            stem, end = os.path.splitext(file)
            # NAME.test.yaml is a rule's test, and no rule
            if end in (".yaml", ".yml") and not stem.endswith(".test") and ".".join([*parts, stem]) not in LEFT_OUT \
                    and not audit(os.path.join(folder, file)):
                os.makedirs(os.path.join(into, *parts), exist_ok=True)
                shutil.copyfile(os.path.join(folder, file), os.path.join(into, *parts, file))
                count += 1
    return count


def main(args):
    folders = [name for name in args if name != "--all"]
    root, own = rules()
    if root is None:
        print("Semgrep's rules are not on this machine. `rail provision` fetches them, as does the next claim or"
              " ship; the machine must reach the rules' repository once.", file=sys.stderr)
        return 127  # a tool that is missing: nothing was checked, and the brief says to install it
    ends = tuple(end for name in folders for end in READS.get(name, ()))
    if "--all" in args:
        names = [name for name in common.git("ls-files", "-z").split("\0")
                 if name and not common.skipped(name) and os.path.isfile(name)]
    else:
        names = common.changed(common.base())
    files = [name for name in names if not ends or name.endswith(ends)]
    if not files:
        return 0
    if own:
        return scan(folders, files, [path for path in (os.path.join(root, name) for name in folders)
                                     if os.path.isdir(path)])
    with tempfile.TemporaryDirectory(prefix="rail-semgrep-") as into:
        read = [os.path.join(into, name) for name in folders if chosen(root, name, into)]
        return scan(folders, files, read)


def scan(folders, files, configs):
    if not configs:
        return 0
    env = dict(os.environ, SEMGREP_SEND_METRICS="off", SEMGREP_ENABLE_VERSION_CHECK="0")
    found = 0
    for at in range(0, len(files), FILES):
        command = ["semgrep", "scan", "--metrics=off", "--disable-version-check", "--disable-nosem", "--json",
                   "--quiet", "--no-git-ignore", *[x for config in configs for x in ("--config", config)],
                   *files[at:at + FILES]]
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", env=env)
        try:
            results = json.loads(done.stdout)["results"]
        except (ValueError, KeyError):
            results = None
        if results is None or done.returncode not in (0, 1):
            print(done.stderr[-2000:] or done.stdout[-2000:], file=sys.stderr)
            return done.returncode if done.returncode not in (0, 1) else 2
        for result in results:
            # A rule's id is the path of its file, dots for slashes: what comes before the folder's name is where
            # this machine keeps the rules, which nobody needs to read.
            rule = result["check_id"]
            for name in folders:
                if f".{name}." in f".{rule}":
                    rule = name + "." + f".{rule}".split(f".{name}.", 1)[1]
                    break
            message = " ".join(result["extra"]["message"].split())
            start, end = result["start"]["line"], result["end"]["line"]
            where = f"{start}-{end}" if end > start else f"{start}"
            print(f"{result['path']}:{where}: {rule}: {message}")
            found += 1
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
