"""What Rail's own sensors share: the files a change touches, and the text a file had before it."""

import os
import subprocess
import sys

# Folders that hold code the project did not write, and Rail's own files, which are tracked in the project.
SKIP = ("node_modules/", "vendor/", "target/", ".venv/", "dist/", "build/", ".rail/", ".claude/", ".git/")


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, errors="replace").stdout


# The exit of a check that checked nothing (rail docs retries).
CANNOT_CHECK = 125


def base():
    """The commit the change started from: where this checkout left the base branch. A base that shares no commit
    with HEAD in this clone (an unknown ref, a shallow clone without it) ends the sensor with 125: compared with
    nothing, the change would touch no file and every sensor would pass."""
    ref = os.environ.get("RAIL_BASE") or "HEAD"
    found = git("merge-base", ref, "HEAD").strip()
    if not found:
        print(f"{ref} and HEAD share no commit in this clone (an unknown base, or a shallow clone without it),"
              " so no file of the change can be found")
        sys.exit(CANNOT_CHECK)
    return found


def changed(start):
    """The files the change adds or edits, relative to the folder the sensor runs in, as the worktree has them now:
    commits, edits that are not committed, and files git does not track yet."""
    names = git("diff", "--name-only", "--relative", "--diff-filter=AMR", "-z", start).split("\0")
    names += git("ls-files", "--others", "--exclude-standard", "-z").split("\0")
    return sorted({name for name in names if name and not skipped(name) and os.path.isfile(name)})


def skipped(path):
    return any(("/" + path).find("/" + part) >= 0 for part in SKIP)


def before(start, path):
    """The file's text at the start of the change, or None when the change adds the file."""
    prefix = git("rev-parse", "--show-prefix").strip()
    shown = subprocess.run(["git", "show", f"{start}:{prefix}{path}"], capture_output=True)
    return shown.stdout if shown.returncode == 0 else None


def hunks(start, path):
    """The change's hunks in a file, each (old first line, old lines, new first line, new lines); None for a file
    the change adds."""
    if before(start, path) is None:
        return None
    found = []
    for line in git("diff", "-U0", "--no-color", "--no-ext-diff", start, "--", path).splitlines():
        if line.startswith("@@ "):
            old, new = line.split(" ")[1:3]
            a, _, b = old[1:].partition(",")
            c, _, d = new[1:].partition(",")
            found.append((int(a), int(b or 1), int(c), int(d or 1)))
    return found


def added(start, path):
    """The numbers of the lines the change adds to a file, or None when every line is new."""
    found = hunks(start, path)
    if found is None:
        return None
    return {n for _, _, first, count in found for n in range(first, first + count)}


def line_before(found, n):
    """The number a line of the file had at the start of the change, or None for a line the change adds."""
    shift = 0
    for _, old_count, first, count in found:
        if count == 0:
            if n > first:
                shift += old_count
        elif n >= first + count:
            shift += old_count - count
        elif n >= first:
            return None
    return n + shift
