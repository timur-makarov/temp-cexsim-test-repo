"""Read these: the lines of a change that need a person's eye, built from facts (rail docs review).

The pull request opens with the list, before the author's own `## Look at`: an author's framing leads a reader,
and this list has no author. Each item is a place, the reason, and where the reason comes from: the ticket's
tier, the review, an amend, a marker, or what the change can now do.
"""

import os
import re
from urllib.parse import quote

from . import gitx, rules
from .forge import ENGINE_MARK
from .project import PRODUCT_SPEC
from .util import globmatch, match_any

MARKER = re.compile(r"\b(?:SHORTCUT|SENSOR|TODO|FIXME)\(\d+\)")
# Files that say what a project depends on or runs: a change to one changes what the code can reach.
MANIFESTS = {"package.json", "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile", "Cargo.toml",
             "go.mod", "Gemfile", "pom.xml", "build.gradle", "build.gradle.kts", "composer.json", "mix.exs",
             "pubspec.yaml", "Package.swift", "Dockerfile"}
# A line that defines a test, in the four languages: Python, Go, Rust, and JavaScript or TypeScript.
TEST_DEF = re.compile(r"^\s*(?:(?:async\s+)?def\s+test\w*\s*\(|func\s+Test\w*\s*\(|#\[(?:\w+::)?test\]"
                      r"|(?:it|test)(?:\.\w+)?\s*\(\s*['\"`])")
SHOWN = 160  # characters of a claim or a line an item quotes


def lines_of(project, ref, cwd=None):
    """(added, removed): {path: [(line number, text)]} for every line the change adds, numbered as in the new file,
    and for every line it removes, numbered as in the base's file and keyed by the base's path."""
    cwd = cwd or project.root
    diff = gitx.out(["diff", "-U0", "--no-color", "--no-ext-diff", *rules._diff_range(project, ref, cwd),
                     *PRODUCT_SPEC], cwd)
    added, removed = {}, {}
    new = old = None
    at = old_at = 0
    header = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            header, new, old = True, None, None
        elif header and line.startswith("--- "):
            old = line[6:] if line.startswith("--- a/") else None
        elif header and line.startswith("+++ "):
            new = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@ "):
            header = False
            start = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)", line)
            old_at, at = (int(start.group(1)), int(start.group(2))) if start else (0, 0)
        elif header:
            continue
        elif line.startswith("+") and new is not None and at:
            added.setdefault(new, []).append((at, line[1:]))
            at += 1
        elif line.startswith("-") and old is not None and old_at:
            removed.setdefault(old, []).append((old_at, line[1:]))
            old_at += 1
    return added, removed


def numbered(project, ref, cwd=None):
    """{path: [(line number, text)]} for every line the change adds, numbered as in the new file."""
    return lines_of(project, ref, cwd)[0]


def deleted(project, ref):
    """The files the change deletes, by the base's path."""
    rows = gitx.out(["diff", "--name-status", "--no-renames", f"{project.base_ref}...{ref}", *PRODUCT_SPEC],
                    project.root)
    return {row.split("\t")[-1] for row in rows.splitlines() if row[:1] == "D"}


def ranges(numbers):
    """Line numbers as text: [3, 4, 5, 9] is "3-5, 9"."""
    out, numbers = [], sorted(set(numbers))
    for n in numbers:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def _cut(text):
    text = " ".join(str(text or "").split())
    return text if len(text) <= SHOWN else text[:SHOWN - 1].rstrip() + "…"


def items(project, t, ticket, tier, ledger, changed, lines=None):
    """The list, as [{path, lines, why, source, side}]: `path` is None for an item about the ticket itself, `lines`
    is empty for one about a whole file, and `side` is "RIGHT" for lines of the new file and "LEFT" for lines the
    change removes, numbered as in the base's file. `lines`: what lines_of() gave, when the caller has it."""
    from .state import raised_tier

    added, removed = lines or lines_of(project, t.ref)
    gone = deleted(project, t.ref)
    found = []

    def item(path, lines, why, source, side="RIGHT"):
        for x in found:
            if (x["path"], x["why"], x["source"], x["side"]) == (path, why, source, side):
                x["lines"] = sorted(set(x["lines"]) | set(lines))
                return
        found.append({"path": path, "lines": sorted(set(lines)), "why": why, "source": source, "side": side})

    # Why a person is there at all: what the reviewer found that a revert doesn't undo, then the paths of a kind.
    for run in ledger.doc["runs"]:
        for k in run.get("kinds") or []:
            if isinstance(k, dict):
                item(k.get("file"), [k["line"]] if k.get("line") else [],
                     f"{k.get('kind')}: {_cut(k.get('why'))}", "the reviewer")
    by_path = False
    for kind, hits, key in raised_tier(project, changed)[1]:
        by_path = True
        on = "[kinds] " + kind if key == "kinds" else key
        for path in hits:
            new = [n for n, _ in added.get(path, [])]
            old = [n for n, _ in removed.get(path, [])]
            if path in gone:
                item(path, [], f"{kind}: this file is on {on}, and the change deletes it; a revert doesn't undo a"
                               " change of that kind", "the tier", side="LEFT")
                continue
            if new or not old:
                item(path, new, f"{kind}: this file is on {on}, and a revert doesn't undo a change of that kind",
                     "the tier")
            if old:
                item(path, old, f"{kind}: lines removed from this file on {on}, and a revert doesn't undo a change of"
                                " that kind", "the tier", side="LEFT")
    if tier == "PERSON" and not by_path and (ticket.get("person_reason") or "").strip():
        item(None, [], f"the ticket is PERSON as it was written: {_cut(ticket.get('person_reason'))}", "the tier")

    # Findings the machines decided against: a person may see it differently.
    for fid, f in ledger.findings.items():
        last = ledger.last(fid)
        if last.get("outcome") != "declined":
            continue
        if f.get("severity") == "advisory":
            said = "an advisory finding the author declined"
        elif last.get("by") == "refuter":
            said = "a blocking finding the refuter dismissed"
        else:
            continue
        item(f.get("file"), [f["line"]] if f.get("line") else [], f"{fid}, {said}: {_cut(f.get('claim'))}", "the review")

    # The bar moved with no person: an amend of the Done Contract that the engine accepted.
    accepted = False
    for e in t.events:
        if e.get("event") == "accepted":
            accepted = True
        elif accepted and e.get("event") == "amended" and "done_contract" in (e.get("changed") or []) \
                and not e.get("needs_approval"):
            item(None, [], f"the Done Contract changed after it was accepted, with no person: {_cut(e.get('reason'))}",
                 "an amend")

    # Tests the change takes away: what a removed test checked, nothing checks from then on, and no check fails
    # for its absence. A test whose line the change adds again elsewhere moved, and is not listed.
    tests = project.config["tests"]["paths"]
    gone_tests = {path for path in gone if tests and match_any(tests, path)}
    for path in sorted(gone_tests):
        item(path, [], "a test file is deleted: what it checked, nothing checks from now on", "the change", side="LEFT")
    kept = {" ".join(text.split()) for lines in added.values() for _, text in lines}
    for path, lines in removed.items():
        if path in gone_tests:
            continue
        dropped = [n for n, text in lines if TEST_DEF.search(text) and " ".join(text.split()) not in kept]
        if dropped:
            item(path, dropped, "a test is removed: what it checked, nothing checks from now on", "the change",
                 side="LEFT")

    # Corners cut on purpose, and what the change can now do.
    flags = [r for r in project.config["rules"] if r.get("flag")]
    for path, lines in added.items():
        for n, text in lines:
            if MARKER.search(text):
                item(path, [n], _cut(text.strip()), "a marker")
            for rule in flags:
                if globmatch(rule.get("files", "**"), path) and not match_any(rule.get("allow", []), path) \
                        and any(word in text for word in rule.get("forbid", [])):
                    item(path, [n], f"{rule['id']}: {_cut(rule.get('why') or 'a flag rule matches this line')}",
                         "a flag rule")
    for path in changed:
        name = os.path.basename(path)
        if name in rules.LOCKFILES:
            item(path, [], "a lockfile changed: the versions the project installs", "the change")
        elif name in MANIFESTS:
            item(path, [], "a manifest changed: what the project depends on or runs", "the change")
        elif name == ".gitattributes":
            item(path, [], "it can mark files as generated, which hides them from the diff and from the size count",
                 "the change")
    return found


def linker(project, ref):
    """A function (path, lines, side) that gives the link to those lines on GitHub: a new file's lines at the
    ticket branch's head, a removed line's at the merge base. None with no GitHub remote, as in a local squash."""
    from .forge import github_repo

    repo = github_repo(project) if project.remote else None
    if not repo:
        return None
    head = gitx.rev(ref, project.root)
    base = gitx.git(["merge-base", project.base_ref, ref], project.root, check=False).stdout.strip()

    def link(path, lines, side):
        sha = base if side == "LEFT" else head
        if not sha:
            return None
        first, last = (min(lines), max(lines)) if lines else (None, None)
        anchor = "" if not lines else f"#L{first}" if first == last else f"#L{first}-L{last}"
        return f"https://github.com/{repo}/blob/{sha}/{quote(path)}{anchor}"
    return link


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def section(project, ticket, tier, found, lines_, reviewed, link=None):
    """The `## Read these` section of a pull request's description. `lines_`: what lines_of() gave for the change.
    `link`: what linker() gave, or None for plain paths. On a PERSON ticket each item is a box to tick. An item
    about a whole file lists every line the change adds there, or removes for a deleted file."""
    lines = []
    box = "[ ] " if tier == "PERSON" else ""
    for x in found:
        if x["path"]:
            where = x["path"] + (f":{ranges(x['lines'])}" if x["lines"] else "")
            if x["side"] == "LEFT":
                where += " (removed)" if x["lines"] else " (deleted)"
            url = link(x["path"], x["lines"], x["side"]) if link else None
            where = f"[{where}]({url})" if url else where
        else:
            where = "The ticket"
        lines.append(f"- {box}{where}: {x['why']} ({x['source']})")
    if not found:
        lines.append("Nothing needs a person's eye.")
    rest = {}
    for side, by_path in zip(("RIGHT", "LEFT"), lines_):
        listed = {(x["path"], n) for x in found if x["path"] and x["side"] == side
                  for n in (x["lines"] or [n for n, _ in by_path.get(x["path"], [])])}
        rest[side] = sum(1 for path, numbered_ in by_path.items() for n, _ in numbered_ if (path, n) not in listed)
    rest_new, rest_old = rest["RIGHT"], rest["LEFT"]
    if not rest_new and not rest_old:
        lines.append("Not listed: no other line.")
        return lines
    rest = " and ".join([f"{rest_new} added"] * bool(rest_new) + [f"{rest_old} removed"] * bool(rest_old))
    verified = project.config["commands"]["verify"].strip() or any(p["verify"] for p in project.layout(project.base_ref).projects)
    ran = ["verify"] * bool(verified) + [plural(len(ticket.checks()), "check")] * bool(ticket.checks())
    looked = [f"{' and '.join(ran)} ran on the whole change"] * bool(ran) + ["the reviewer read it"] * bool(reviewed)
    said = " and ".join(looked)
    said = (said[:1].upper() + said[1:] + "; none of that shows that a test covers these lines.") if said else \
        "No check ran on them and no reviewer read them."
    lines.append(f"Not listed: {rest} line{'' if rest_new + rest_old == 1 else 's'}. {said}")
    return lines


def post(project, t, pr, found):
    """One review that comments on each item's first line, with the engine's mark: on the new file's side for a line
    the change adds, on the base's side for a line it removes. An item already there at the same path, line and side
    is left alone. Returns how many comments it posted."""
    forge = project.forge
    added, removed = lines_of(project, t.ref)
    on = {"RIGHT": {(path, n) for path, lines in added.items() for n, _ in lines},
          "LEFT": {(path, n) for path, lines in removed.items() for n, _ in lines}}
    found = [x for x in found if x["path"] and x["lines"] and (x["path"], x["lines"][0]) in on[x["side"]]]
    if not found:
        return 0
    have = {(c.get("path"), c.get("line") or c.get("original_line"), c.get("side") or "RIGHT")
            for c in forge.line_comments(pr["number"]) if ENGINE_MARK in (c.get("body") or "")}
    comments = [{"path": x["path"], "line": x["lines"][0], "side": x["side"],
                 "body": f"{x['why']} ({x['source']})\n\n{ENGINE_MARK}"}
                for x in found if (x["path"], x["lines"][0], x["side"]) not in have]
    if comments:
        forge.post_review(pr["number"], pr["head"]["sha"], comments)
    return len(comments)
