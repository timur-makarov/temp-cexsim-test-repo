"""Git helpers. Everything the engine knows comes from git, so this module is the only one that runs it."""

import atexit
import os
import subprocess
import tempfile

from . import util
from .util import RailError

_ENV = {"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


class GitError(RailError):
    def __init__(self, args, result):
        detail = (result.stderr or result.stdout or "").strip()
        super().__init__(f"git {' '.join(args)} failed: {detail}", code="GIT")
        self.result = result


# One command derives a ticket's state several times, and each derivation asks git the same questions. The answers
# to questions about refs and objects are kept until something can have changed them: a git command that writes, or
# a shell command. Questions about a working tree's files (status, a diff against the files) are always asked again,
# but they change no ref or object, so the kept answers stay.
_READS = {"rev-parse", "for-each-ref", "log", "ls-tree", "merge-base", "symbolic-ref", "check-attr", "patch-id",
          "remote", "cat-file"}
_LOOKS = {"status", "diff", "ls-files", "grep", "show", "rev-list", "ls-remote"}
_answers = {}
# One `git cat-file --batch` for each folder reads the blobs; it is ended with the kept answers, so it never sees a
# repository the answers would not.
_readers = {}


def forget():
    _answers.clear()
    for reader in _readers.values():
        reader.stdin.close()
        reader.wait()
    _readers.clear()


util.AFTER_SHELL.append(forget)
atexit.register(forget)


def _reads_only(args):
    """Whether a git command only reads refs and objects, so its answer holds until the repository changes."""
    sub = args[0] if args else ""
    if sub in _READS:
        return sub != "remote" or len(args) == 1
    if sub == "config":
        return "--get" in args
    if sub == "worktree":
        return args[1:2] == ["list"]
    if sub == "diff":
        return any("..." in a for a in args)  # between two refs; without them it reads the working tree's files
    return False


def _looks_only(args):
    """Whether a git command writes nothing a kept answer depends on, though its own answer may change any time."""
    sub = args[0] if args else ""
    return sub in _LOOKS or (sub == "remote" and args[1:2] == ["get-url"])


def git(args, cwd, check=True, input=None, env=None):
    key = None
    if _reads_only(args) and not env:
        key = (tuple(args), cwd, input)
        if key in _answers:
            result = _answers[key]
            if check and result.returncode != 0:
                raise GitError(args, result)
            return result
    elif env or not _looks_only(args):
        forget()
    full_env = dict(os.environ)
    full_env.update(_ENV)
    full_env.update(env or {})
    # core.quotePath=false: git would print a non-ASCII path such as café/x as "caf\303\251/x".
    # errors="replace": a diff, a file name or a commit message may hold a byte that is not UTF-8, and no command
    # stops for it. What must tell such bytes apart reads bytes (patch_id below).
    result = subprocess.run(
        ["git", "-c", "core.quotePath=false", *args], cwd=cwd, input=input, capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=full_env,
    )
    if key is not None:
        _answers[key] = result
    if check and result.returncode != 0:
        raise GitError(args, result)
    return result


def patch_id(diff_args, cwd):
    """The patch id of what `git diff DIFF_ARGS` prints, whitespace kept: in Python and YAML it is behaviour. The diff
    reaches `git patch-id` as bytes, because decoded text gives two changes that differ only in a byte that is not
    UTF-8 the same id. "" for an empty diff."""
    key = ("patch-id", tuple(diff_args), cwd)
    kept = _reads_only(["diff", *diff_args])
    if kept and key in _answers:
        return _answers[key]
    env = {**os.environ, **_ENV}
    diff = subprocess.run(["git", "-c", "core.quotePath=false", "diff", *diff_args], cwd=cwd, capture_output=True,
                          env=env).stdout
    found = subprocess.run(["git", "patch-id", "--verbatim"], cwd=cwd, input=diff, capture_output=True,
                           env=env).stdout.split() if diff else []
    answer = found[0].decode() if found else ""
    if kept:
        _answers[key] = answer
    return answer


def out(args, cwd):
    return git(args, cwd).stdout.strip()


def ok(args, cwd):
    return git(args, cwd, check=False).returncode == 0


def refs(cwd):
    """{ref name: (object, its type)} for every ref, from one for-each-ref that the other questions share."""
    lines = out(["for-each-ref", "--format=%(objectname) %(objecttype) %(refname)"], cwd).splitlines()
    return {name: (sha, kind) for sha, kind, name in (line.split(" ", 2) for line in lines)}


def rev(ref, cwd):
    """The commit a ref names, or None."""
    if ref.startswith("refs/"):  # a full ref name: git looks for exactly this ref before any other reading of it
        sha, kind = refs(cwd).get(ref, (None, None))
        if kind == "commit":
            return sha
    result = git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd, check=False)
    return result.stdout.strip() or None


def read_blobs(specs, cwd):
    """Read many 'ref:path' blobs. Missing ones come back as None."""
    found = {}
    for spec in specs:
        key = ("cat-file", spec, cwd)
        if key not in _answers:
            _answers[key] = _read_blob(spec, cwd)
        found[spec] = _answers[key]
    return found


def _read_blob(spec, cwd):
    if "\n" in spec:
        return None  # the batch takes one name a line, so it can't be asked for this one
    reader = _readers.get(cwd)
    if reader is None:
        reader = _readers[cwd] = subprocess.Popen(["git", "cat-file", "--batch"], cwd=cwd, stdin=subprocess.PIPE,
                                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        reader.stdin.write(spec.encode() + b"\n")
        reader.stdin.flush()
    except BrokenPipeError:
        pass  # it has ended: the header below is empty
    header = reader.stdout.readline().decode()
    if not header:
        raise RailError(f"git cat-file --batch failed in {cwd}", code="GIT")
    if header.endswith(" missing\n") or header.endswith(" ambiguous\n"):
        return None
    size = int(header.split()[2])
    return reader.stdout.read(size + 1)[:size].decode("utf-8", errors="replace")


def commit_files(cwd, parent, files, message):
    """Make a commit on top of `parent` (or a root commit) that writes `files` ({path: text}).

    It uses a temporary index, so no checkout is touched. Returns the new commit.
    """
    fd, index = tempfile.mkstemp(prefix="rail-index-")
    os.close(fd)
    os.unlink(index)
    env = {"GIT_INDEX_FILE": index}
    try:
        if parent:
            git(["read-tree", parent], cwd, env=env)
        for path, text in files.items():
            blob = git(["hash-object", "-w", "--stdin"], cwd, input=text).stdout.strip()
            git(["update-index", "--add", "--cacheinfo", f"100644,{blob},{path}"], cwd, env=env)
        tree = git(["write-tree"], cwd, env=env).stdout.strip()
        args = ["commit-tree", tree, "-m", message] + (["-p", parent] if parent else [])
        return git(args, cwd).stdout.strip()
    finally:
        if os.path.exists(index):
            os.unlink(index)


def update_ref(cwd, ref, new, old):
    """Move a ref only if it still points at `old` (None: only if it doesn't exist). False if it moved."""
    return git(["update-ref", ref, new, old or ""], cwd, check=False).returncode == 0


def worktrees(cwd):
    """{branch name: worktree path} for every worktree with a branch checked out."""
    found, path = {}, None
    for line in out(["worktree", "list", "--porcelain"], cwd).splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line.startswith("branch refs/heads/"):
            found[line[len("branch refs/heads/"):]] = path
    return found


def rebasing(cwd):
    """{branch name: worktree path} for every worktree stopped in the middle of a rebase. Its HEAD is detached
    until the rebase ends, so `worktrees` doesn't list it; git keeps the name of the branch it is rebasing in the
    worktree's own git folder."""
    detached, path = [], None
    for line in out(["worktree", "list", "--porcelain"], cwd).splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line == "detached":
            detached.append(path)
    found = {}
    for path in detached:
        folder = git(["rev-parse", "--path-format=absolute", "--git-dir"], path, check=False).stdout.strip()
        for name in ("rebase-merge", "rebase-apply"):
            try:
                with open(os.path.join(folder, name, "head-name")) as f:
                    head = f.read().strip()
            except OSError:
                continue
            if head.startswith("refs/heads/"):
                found[head[len("refs/heads/"):]] = path
    return found


def dirty(cwd, exclude=()):
    """Uncommitted paths in a worktree, untracked files included, as git names them (-z: no quoting, so a name
    may hold a quote or an arrow). A staged rename is both of its names: the old one is a deletion."""
    spec = ["--", "."] + [f":(exclude){p}" for p in exclude]
    fields = git(["status", "--porcelain", "-z", "--untracked-files=all", *spec], cwd).stdout.split("\0")
    paths, i = [], 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:  # the name it was renamed or copied from comes next
            if i < len(fields) and fields[i]:
                paths.append(fields[i])
            i += 1
    return paths


def literal(paths):
    """Paths as pathspecs that mean exactly these files, whatever characters their names hold."""
    return [f":(literal){path}" for path in paths]


def stage(cwd, paths):
    """git add -A for these paths. Returns the ones among them a commit would now record.

    A deletion that is staged already (git rm, the old name of a git mv) is passed over: it is on disk and in the
    index no more, and git stops at a path it can't find. A file that was staged and then deleted leaves nothing
    to record at all."""
    tracked = set(git(["ls-files", "--cached", "-z", "--", *literal(paths)], cwd).stdout.split("\0"))
    left = [p for p in paths if p in tracked or os.path.lexists(os.path.join(cwd, p))]
    if left:
        git(["add", "-A", "--", *literal(left)], cwd)
    recorded = git(["diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD", "--", *literal(paths)], cwd).stdout
    return [path for path in recorded.split("\0") if path]


def push(cwd, remote, refspec, force_with_lease=None):
    """Push one refspec. Returns 'ok', 'rejected' (someone got there first) or 'unavailable'."""
    args = ["push", "--porcelain", remote, refspec]
    if force_with_lease is not None:
        args.insert(1, f"--force-with-lease={force_with_lease}")
    result = git(args, cwd, check=False)
    if result.returncode == 0:
        return "ok"
    for line in result.stdout.splitlines():
        if line.startswith("!\t"):
            return "rejected"
    return "unavailable"


def fetch(cwd, remote):
    return git(["fetch", "--quiet", "--prune", remote], cwd, check=False).returncode == 0
