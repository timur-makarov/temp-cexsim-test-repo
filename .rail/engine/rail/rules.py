"""Structure rules on added lines and files and the size count."""

import os
import re

from . import gitx
from .project import PRODUCT_SPEC
from .util import globmatch, match_any

LOCKFILES = {
    "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock",
    "poetry.lock", "uv.lock", "Pipfile.lock", "pdm.lock", "Cargo.lock", "go.sum", "Gemfile.lock",
    "composer.lock", "mix.lock", "pubspec.lock", "Package.resolved", "flake.lock",
}


GO_GENERATED = re.compile(r"^// Code generated .* DO NOT EDIT\.$")


def _go_generated(text):
    """Whether a Go file says it is generated: the comment Go's own tools read, on a line of its own before the
    `package` line."""
    for line in (text or "").splitlines():
        if GO_GENERATED.match(line):
            return True
        if line.startswith("package "):
            return False
    return False


def _go_texts(project, paths, ref, cwd):
    """{path: text} of the changed Go files: as the ref or the worktree has them, and a deleted one as the base does."""
    if not paths:
        return {}
    texts = {}
    if ref:
        blobs = gitx.read_blobs([f"{ref}:{p}" for p in paths], cwd)
        texts = {p: blobs.get(f"{ref}:{p}") for p in paths}
    else:
        for p in paths:
            try:
                with open(os.path.join(cwd, p), encoding="utf-8", errors="replace") as f:
                    texts[p] = f.read()
            except OSError:
                texts[p] = None
    gone = [p for p in paths if texts[p] is None]
    base = gitx.read_blobs([f"{project.base_ref}:{p}" for p in gone], cwd)
    texts.update({p: base.get(f"{project.base_ref}:{p}") for p in gone})
    return texts


def _diff_range(project, ref, cwd):
    """With no ref: from the merge base of the checkout in `cwd`, which is a ticket's worktree, not the project's
    root, whose own branch may be behind the base."""
    return [f"{project.base_ref}...{ref}"] if ref else [gitx.out(["merge-base", project.base_ref, "HEAD"], cwd)]


def added(project, ref, cwd=None):
    """{path: [added lines]} and the files the change adds. --no-color, so color.ui=always can't hide a line."""
    cwd = cwd or project.root
    diff = gitx.out(["diff", "-U0", "--no-color", "--no-ext-diff", *_diff_range(project, ref, cwd), *PRODUCT_SPEC], cwd)
    lines, path = {}, None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            if path:
                lines.setdefault(path, [])
        elif line.startswith("+") and path is not None:
            lines[path].append(line[1:])
    new_files = gitx.out(["diff", "--name-only", "--diff-filter=A", "--no-color", *_diff_range(project, ref, cwd),
                          *PRODUCT_SPEC], cwd).splitlines()
    return lines, new_files


# Characters a person reading a diff does not see, and a compiler, a shell or a model does: the controls that
# reorder text on screen, the zero-width ones, the invisible operators and the tag block, which spells ASCII nobody
# sees. A zero-width joiner or non-joiner counts only between ASCII characters or at a line's edge: inside an emoji
# sequence or a word of Persian or Hindi it is ordinary text. A tag character counts unless its line holds the black
# flag it spells a region for.
INVISIBLE_ID = "no-invisible-characters"
INVISIBLE = {"id": INVISIBLE_ID,
             "fix": "Delete the character, or write it as an escape the language has (such as \\u202e) so that a reader"
                    " sees it. Text that needs such characters as they are (a translation): add the file's path to"
                    f" `allow` of a rule with the id {INVISIBLE_ID} in .rail/config.toml."}
_ALWAYS = re.compile("[\u202a-\u202e\u2066-\u2069\u200b\u2060-\u2064\U000e0000-\U000e007f]")
_JOINERS = "\u200c\u200d"
_FLAG = "\U0001f3f4"


def invisible(text):
    """The first invisible character of a line that counts, and the line with every such character spelled out; None
    when it has none. A byte-order mark counts anywhere but at the start of a line, where a file's first line has it."""
    hits = []
    for i, ch in enumerate(text):
        if _ALWAYS.match(ch):
            if 0xE0000 <= ord(ch) <= 0xE007F and _FLAG in text:
                continue
            hits.append(i)
        elif ch == "\ufeff" and i:
            hits.append(i)
        elif ch in _JOINERS:
            before, after = text[i - 1] if i else "", text[i + 1] if i + 1 < len(text) else ""
            if (not before or before.isascii()) and (not after or after.isascii()):
                hits.append(i)
    if not hits:
        return None
    shown = "".join(f"<U+{ord(ch):04X}>" if i in set(hits) else ch for i, ch in enumerate(text))
    return f"U+{ord(text[hits[0]]):04X}", shown


def _invisible(project, lines):
    """The built-in rule's findings. A rule of the same id in the config names the paths it leaves alone."""
    allow = [glob for rule in project.config["rules"] if rule.get("id") == INVISIBLE_ID for glob in rule.get("allow", [])]
    found = []
    for path, added_lines in lines.items():
        if match_any(allow, path):
            continue
        for text in added_lines:
            hit = invisible(text)
            if hit:
                found.append((INVISIBLE, path, f"adds the invisible character {hit[0]}: {hit[1].strip()[:120]}"))
    return found


def violations(project, ref, cwd=None):
    """[(rule, path, what)] for every structure rule an added line or file breaks. Old code never fails."""
    lines, new_files = added(project, ref, cwd)
    found = _invisible(project, lines)
    for rule in project.config["rules"]:
        if rule.get("flag") or rule.get("id") == INVISIBLE_ID:
            continue  # a flag rule fails nothing: its matches go on the pull request's "Read these" list
        files, allow = rule.get("files", "**"), rule.get("allow", [])
        within = rule.get("within")  # a language profile's rule: the paths of the projects of that language
        for path, added_lines in lines.items():
            if not globmatch(files, path) or match_any(allow, path) or (within and not match_any(within, path)):
                continue
            for text in added_lines:
                hit = next((word for word in rule.get("forbid", []) if word in text), None)
                if hit:
                    found.append((rule, path, f"adds '{hit}': {text.strip()[:120]}"))
        if rule.get("only_in"):
            for path in new_files:
                if (globmatch(files, path) and not match_any(allow, path) and not globmatch(rule["only_in"], path)
                        and not (within and not match_any(within, path))):
                    found.append((rule, path, f"is a new file outside {rule['only_in']}"))
    return found


def size(project, ref=None, cwd=None):
    """Changed lines, added plus deleted. Renames count only their edits and binary files count
    zero; files marked linguist-generated or -diff, lockfiles, [size] exclude and Go files that carry the
    generated-code comment before their `package` line are left out.

    With no ref, it counts the worktree in `cwd` against the merge base, uncommitted changes included.
    Returns (count, excluded paths).
    """
    cwd = cwd or project.root
    numstat = gitx.git(["diff", "--numstat", "-M", "-z", "--no-color", *_diff_range(project, ref, cwd), *PRODUCT_SPEC],
                       cwd).stdout
    tokens, entries, i = numstat.split("\0"), [], 0
    while i < len(tokens):
        if not tokens[i]:
            i += 1
            continue
        added_n, deleted_n, path = tokens[i].split("\t", 2)
        if path == "":  # a rename: the old and new paths follow
            path = tokens[i + 2]
            i += 3
        else:
            i += 1
        entries.append((path, int(added_n) if added_n.isdigit() else 0, int(deleted_n) if deleted_n.isdigit() else 0))
    if not entries:
        return 0, []
    attrs = gitx.git(["check-attr", "-z", "--stdin", "linguist-generated", "diff"], cwd,
                     input="\0".join(p for p, _, _ in entries) + "\0").stdout.split("\0")
    generated = set()
    for j in range(0, len(attrs) - 2, 3):
        path, attr, value = attrs[j], attrs[j + 1], attrs[j + 2]
        if (attr == "linguist-generated" and value in ("set", "true")) or (attr == "diff" and value == "unset"):
            generated.add(path)
    total, excluded, kept = 0, [], []
    for path, added_n, deleted_n in entries:
        if path in generated or os.path.basename(path) in LOCKFILES or match_any(project.config["size"]["exclude"], path):
            excluded.append(path)
        else:
            kept.append((path, added_n + deleted_n))
    go = _go_texts(project, [path for path, _ in kept if path.endswith(".go")], ref, cwd)
    for path, lines in kept:
        if _go_generated(go.get(path)):
            excluded.append(path)
        else:
            total += lines
    return total, excluded
