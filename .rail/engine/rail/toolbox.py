"""The tools Rail's own commands name, and how each gets onto a machine (rail docs languages).

`.rail/engine/tools.toml` lists every tool a language profile's commands, the secret scan or a built-in sensor
names, each pinned to the version Rail's tests ran and with one way to install it, with no root, into a folder of
the person's own. A set of rules a tool reads is in the list too, as a repository fetched at one commit. What a repository needs is worked out from its projects each time it is asked: nothing about it is
written into the config, so a language added later needs no line anywhere.
"""

import functools
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

from .util import run_shell, tail, tools_dir, with_tools

FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools.toml")
KINDS = ("file", "uv", "npm", "go", "rustup", "git")
# What an install needs first: another tool of the list, or a toolchain, which Rail does not install.
VIA = {"uv": "uv", "npm": "npm", "go": "go", "rustup": "rustup", "file": "curl", "git": "git"}
TOOLCHAINS = {"npm": "Node", "node": "Node", "go": "Go", "cargo": "Rust", "rustup": "Rust (rustup)",
              "python3": "Python", "curl": "curl", "git": "git"}
FETCHED = ".rail-fetched"  # in a folder Rail fetched whole: a fetch that was cut short leaves none


@functools.lru_cache(maxsize=None)
def catalog(path=None):
    import tomllib
    with open(path or os.environ.get("RAIL_TOOLS_FILE") or FILE, "rb") as f:
        return tomllib.load(f)


def bin_dir():
    return os.path.join(tools_dir(), "bin")


def machine():
    """The kind of machine, as a release archive is named for: linux-x86_64 or linux-aarch64."""
    return f"{sys.platform}-{platform.machine()}"


def which(name):
    return shutil.which(name, path=with_tools(dict(os.environ))["PATH"])


def folder(name):
    """Where a repository of the list is kept: the folder its `env` variable names, which a person sets to use a
    copy of their own, or else a folder under the tools folder named after the commit, so a new pin is a new
    folder. It is in no repository's worktree, so no ticket can commit it."""
    entry = catalog()[name]
    return os.environ.get(entry.get("env") or "") or os.path.join(tools_dir(), "share", "rail", name, entry["commit"])


def present(name):
    """Whether the tool is on this machine as the list pins it: a program of that name that reports the list's
    version. One of another version, a person's own or an earlier pin's, is installed over in the tools folder,
    which comes first on PATH."""
    entry = catalog().get(name) or {}
    if "git" in entry:
        return bool(os.environ.get(entry.get("env") or "")) or os.path.isfile(os.path.join(folder(name), FETCHED))
    if entry.get("probe"):
        return subprocess.run(["bash", "-c", entry["probe"]], env=with_tools(dict(os.environ)), capture_output=True,
                              stdin=subprocess.DEVNULL).returncode == 0
    path = which(name)
    return bool(path) and pinned(name, path)


def pinned(name, path):
    """Whether the program at `path` is the version the list pins: what `NAME --version` prints names it, or, for a
    program Go built, `go version -m` names its module's version. A package manager the list marks `any_version`
    is the project's to choose, so any version counts. A program that answered is not asked again until it
    changes on disk: the answer is kept beside the tools."""
    entry = catalog().get(name) or {}
    version = entry.get("version")
    if not version or entry.get("any_version"):
        return True
    real = os.path.realpath(path)
    try:
        stat = os.stat(real)
    except OSError:
        return False
    key = f"{real} {stat.st_mtime_ns} {stat.st_size} {version}"
    mark = os.path.join(tools_dir(), "share", "rail", "versions", name)
    try:
        with open(mark) as f:
            if f.read().strip() == key:
                return True
    except OSError:
        pass
    command, want = (["go", "version", "-m", real], f"v{version}") if kind(name) == "go" else ([path, "--version"], version)
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
                              env=with_tools(dict(os.environ)))
    except (OSError, subprocess.TimeoutExpired):
        return False
    if not re.search(rf"(?<![\d.]){re.escape(want)}(?![\d.])", done.stdout + done.stderr):
        return False
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    with open(mark, "w") as f:
        f.write(key + "\n")
    return True


def _named(text):
    """The tools of the list a command line names as words of their own."""
    return {name for name in catalog() if re.search(rf"(?<![\w./-]){re.escape(name)}(?![\w-])", text or "")}


def needed(project, ref=None):
    """The listed tools this repository's commands name, each after the one its install needs: those of every
    project of the tree (the root checkout's, or a commit's), of [commands] setup and verify, and of the sensors."""
    from . import sensors
    found = set()
    for p in project.layout(ref).projects:
        found |= {part["tool"] for part in p["parts"]} | {p["manager"]} | _named(p["setup"]) | _named(p["verify"])
        found |= {step["tool"] for step in p["fix"]} | {name for step in p["fix"] for name in _named(step["run"])}
    for command in (project.config["commands"]["setup"], project.config["commands"]["verify"]):
        found |= _named(command)
    for sensor in sensors.every(project, ref):
        found |= set(sensor.get("tools") or ()) or _named(sensor["command"])
    found = {name for name in found if name in catalog()}
    for name in list(found):
        via = VIA[kind(name)]
        if via in catalog():
            found.add(via)
    return sorted(found, key=lambda name: (VIA[kind(name)] in catalog(), name))  # uv before what uv installs


def kind(name):
    return next(k for k in KINDS if k in catalog()[name])


def missing(project, ref=None):
    return [name for name in needed(project, ref) if not present(name)]


# What a project's commands start besides the listed tools, and what a person installs to have it.
TOOLCHAIN_OF = {"go": "Go", "cargo": "Rust (rustup)", "npm": "Node", "npx": "Node", "node": "Node",
                "pip": "Python", "python3": "Python"}


def toolchains(project, ref=None):
    """{program: what to install} for each program the projects' commands start that Rail does not install and
    this machine lacks."""
    names = set()
    for p in project.layout(ref).projects:
        names |= {part["tool"] for part in p["parts"]} | {p["manager"]}
    names |= {VIA[kind(name)] for name in needed(project, ref)}
    return {name: TOOLCHAIN_OF[name] for name in sorted(filter(None, names)) if name in TOOLCHAIN_OF and not which(name)}


# A tool a project runs through its package manager, from its own dependencies: Rail installs none of them, since
# each has to stand beside the project's code. {tool: the package that brings it}.
OWN = {"pytest": "pytest", "oxlint": "oxlint", "tsc": "typescript"}
ADD = {"uv": "uv add --dev {}", "poetry": "poetry add --group dev {}", "pip": "pip install {} (and add it to the"
       " requirements file)", "pnpm": "pnpm add -D {}", "npm": "npm install -D {}", "yarn": "yarn add -D {}",
       "bun": "bun add -d {}"}
DECLARED_IN = ("pyproject.toml", "uv.lock", "poetry.lock", "requirements.txt", "requirements-dev.txt", "package.json")


def own(project):
    """[(project, tool, the command that adds it)] for each tool a project's verify runs from the project's own
    dependencies that is neither declared in its manifests nor on this machine."""
    lacking = []
    for p in project.layout(None).projects:
        if p["folder"] is None:
            continue
        for tool in sorted({part["tool"] for part in p["parts"]} & set(OWN)):
            package, folders = OWN[tool], {p["folder"], ""}
            there = which(tool) or any(
                os.path.exists(os.path.join(project.root, folder, env, tool))
                for folder in folders for env in (".venv/bin", "node_modules/.bin"))
            for folder in folders:
                for manifest in DECLARED_IN:
                    path = os.path.join(project.root, folder, manifest)
                    if not there and os.path.exists(path):
                        with open(path, errors="replace") as f:
                            there = bool(re.search(rf"(?<![\w-]){re.escape(package)}(?![\w-])", f.read()))
            if not there:
                lacking.append((p["name"], tool, ADD.get(p["manager"], "add {} to its dependencies").format(package)))
    return lacking


def ensure(project, ref=None, timeout=None):
    """Install each listed tool the tree's commands name and this machine lacks. Returns (the names installed,
    [(name, why not)] for those that could not be)."""
    done, failed = [], []
    for name in missing(project, ref):
        ok, output = install(name, timeout)
        if ok:
            done.append(name)
        else:
            failed.append((name, output))
    return done, failed


def versioned(names):
    return ", ".join(f"{name} {catalog()[name].get('version') or catalog()[name].get('commit', '')[:12]}".strip()
                     for name in names)


def line(name):
    """The install of a tool as one line a person can read, or run."""
    entry, how = catalog()[name], kind(name)
    version = entry.get("version", "")
    if how == "uv":
        # uv keeps one environment per tool, in a folder of its own: beside the bin folder, so a tools folder that
        # is not ~/.local shares nothing with the person's own `uv tool install`.
        return (f"UV_TOOL_DIR={tools_dir()}/share/uv/tools UV_TOOL_BIN_DIR={bin_dir()} uv tool install --force"
                f" {entry['uv']}=={version}")
    if how == "npm":
        return f"npm install -g --prefix {tools_dir()} {entry['npm']}@{version}"
    if how == "go":
        return f"GOBIN={bin_dir()} go install {entry['go']}@v{version}"
    if how == "rustup":
        return f"rustup component add {entry['rustup']}"
    if how == "git":
        return f"git fetch --depth 1 {entry['git']} {entry['commit']}, checked out into {folder(name)}"
    asset = (entry.get("assets") or {}).get(machine())
    if not asset:
        return ""
    return f"{entry['file'].format(version=version, asset=asset[0])} (sha256 {asset[1]}) into {bin_dir()}"


def install(name, timeout=None):
    """Install one tool of the list. Returns (whether it is there now, what to show when it is not)."""
    entry, how = catalog()[name], kind(name)
    via = VIA[how]
    if not which(via):
        return False, (f"{name} is installed with {via}, which is not on this machine"
                       + (f": install {TOOLCHAINS[via]} first; Rail installs no toolchain" if via in TOOLCHAINS else ""))
    os.makedirs(bin_dir(), exist_ok=True)
    if how == "file":
        asset = (entry.get("assets") or {}).get(machine())
        if not asset:
            return False, f"{name} {entry['version']} has no release for this kind of machine ({machine()}): install it your own way"
        ok, output = _fetch(name, entry, asset)
    elif how == "git":
        ok, output = _clone(name, entry)
    else:
        code, output, _ = run_shell(line(name), os.path.expanduser("~"), None, timeout)
        ok = code == 0
        output = f"$ {line(name)}\n{tail(output, 20)}"
    if ok and not present(name):
        ok, output = False, (f"{output}\n{name} {entry.get('version', '')} is still not what PATH finds after its"
                             f" install ({bin_dir()} is where it goes): {which(name) or 'nothing'}")
    return ok, "" if ok else output


def _clone(name, entry):
    """One commit of a repository, with no history and no .git folder: files to read, not a checkout to work in."""
    target = folder(name)
    part = target + ".part"
    shutil.rmtree(part, ignore_errors=True)
    os.makedirs(part)
    for args in (["init", "--quiet"], ["fetch", "--quiet", "--depth", "1", entry["git"], entry["commit"]],
                 ["checkout", "--quiet", "FETCH_HEAD"]):
        done = subprocess.run(["git", *args], cwd=part, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if done.returncode:
            shutil.rmtree(part, ignore_errors=True)
            return False, f"$ git {' '.join(args)}\n{tail(done.stderr, 5)}"
    shutil.rmtree(os.path.join(part, ".git"), ignore_errors=True)
    with open(os.path.join(part, FETCHED), "w") as f:
        f.write(entry["commit"] + "\n")
    shutil.rmtree(target, ignore_errors=True)
    os.replace(part, target)
    return True, ""


def _fetch(name, entry, asset):
    url = entry["file"].format(version=entry["version"], asset=asset[0])
    with tempfile.TemporaryDirectory(prefix="rail-fetch-") as tmp:
        archive = os.path.join(tmp, "archive")
        got = subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", archive, url], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL)
        if got.returncode:
            return False, f"$ curl -fsSL -o ... {url}\n{tail(got.stderr, 5)}"
        with open(archive, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        if digest != asset[1]:
            return False, f"{url}\nits sha256 is {digest}, and the list expects {asset[1]}: nothing was installed"
        member = entry["member"].format(version=entry["version"], asset=asset[0])
        try:
            with tarfile.open(archive) as tar:
                source = tar.extractfile(member)
                if source is None:
                    return False, f"{url}\nholds no file {member}"
                target = os.path.join(bin_dir(), name)
                with tempfile.NamedTemporaryFile(dir=bin_dir(), prefix=f".{name}-", delete=False) as f:
                    shutil.copyfileobj(source, f)  # beside the target, so the rename is one step on one disk
                os.chmod(f.name, 0o755)
                os.replace(f.name, target)
        except (tarfile.TarError, KeyError, OSError) as e:
            return False, f"{url}\n{e}"
    return True, ""
