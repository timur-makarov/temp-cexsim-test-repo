"""A new dependency is looked up (rail docs kinds).

A model sometimes names a package that does not exist, and a name that does not exist can be registered by someone
who waited for it. So when a change adds a dependency to a manifest, the engine asks a public record of the
registries (deps.dev) whether the package exists, when it and the version the lockfile holds were published, and
what its licence is. A package that does not exist fails the step `dependencies`, and so does one published within
`[dependencies] cooldown_days`. What was found goes on the pull request.

Read here: package.json (npm), pyproject.toml and requirements files (PyPI), go.mod (Go), Cargo.toml (crates.io).
A dependency that names a path, a git repository, a URL or a workspace is not a registry's and is not looked up.
"""

import datetime
import json
import posixpath
import re
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request

from . import gitx
from .project import PRODUCT_SPEC
from .util import match_any

TIMEOUT = 15
REGISTRY = {"npm": "npm", "pypi": "PyPI", "go": "the Go module index", "cargo": "crates.io"}
LOCAL = ("workspace:", "file:", "link:", "portal:", "git+", "git:", "github:", "http:", "https:", "catalog:")


def normal(name):
    """A PyPI name as the index compares it."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement(line):
    """(name, pinned version or None) of one requirement line, or None for a line that names no registry package."""
    line = line.split(" #")[0].strip()
    if not line or line.startswith(("#", "-", "git+", "http:", "https:", ".", "/")) or " @ " in line or "@" in line.split(";")[0]:
        return None
    m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)", line)
    if not m:
        return None
    pin = re.match(r"==\s*([^\s;,]+)\s*(?:;.*)?$", m.group(2))
    return normal(m.group(1)), pin.group(1) if pin else None


def _pyproject(text):
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return {}
    found = {}
    project = data.get("project") or {}
    lists = [project.get("dependencies") or [], *(project.get("optional-dependencies") or {}).values(),
             *(data.get("dependency-groups") or {}).values(),
             ((data.get("tool") or {}).get("uv") or {}).get("dev-dependencies") or []]
    local = set(map(normal, ((data.get("tool") or {}).get("uv") or {}).get("sources") or {}))
    for items in lists:
        for item in items if isinstance(items, list) else []:
            got = _requirement(item) if isinstance(item, str) else None
            if got and got[0] not in local:
                found[got[0]] = got[1]
    poetry = (data.get("tool") or {}).get("poetry") or {}
    tables = [poetry.get("dependencies") or {}, poetry.get("dev-dependencies") or {},
              *[(g or {}).get("dependencies") or {} for g in (poetry.get("group") or {}).values()]]
    for table in tables:
        for name, spec in table.items():
            if name.lower() == "python" or (isinstance(spec, dict) and any(k in spec for k in ("path", "git", "url"))):
                continue
            found[normal(name)] = None
    return found


def _requirements(text):
    return dict(got for got in map(_requirement, text.splitlines()) if got)


def _package_json(text):
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    found = {}
    for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        for name, spec in (data.get(key) or {}).items() if isinstance(data.get(key), dict) else []:
            spec = spec if isinstance(spec, str) else ""
            if spec.startswith("npm:"):  # an alias: the package is the one after npm:
                name, spec = spec[4:].rsplit("@", 1) if "@" in spec[5:] else (spec[4:], "")
            if spec.startswith(LOCAL) or spec.startswith((".", "/", "~/")) or "/" in spec:
                continue
            found[name] = spec if re.fullmatch(r"\d+\.\d+\.\d+[\w.+-]*", spec) else None
    return found


def _go_mod(text):
    found, block = {}, False
    replaced = {m.group(1) for m in re.finditer(r"^\s*(?:replace\s+)?(\S+)(?:\s+\S+)?\s+=>\s+[./]", text, re.M)}
    for line in text.splitlines():
        line = line.split("//")[0].strip()
        if line.startswith("require ("):
            block = True
        elif block and line == ")":
            block = False
        else:
            m = re.match(r"(?:require\s+)?(\S+)\s+(v\S+)$", line) if block or line.startswith("require ") else None
            if m and m.group(1) not in replaced:
                found[m.group(1)] = m.group(2)
    return found


def _cargo(text):
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return {}
    tables = [data, data.get("workspace") or {}, *(data.get("target") or {}).values()]
    found = {}
    for table in tables:
        for key in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, spec in (table.get(key) or {}).items() if isinstance(table, dict) else []:
                if isinstance(spec, dict):
                    if any(k in spec for k in ("path", "git", "workspace")) or spec.get("registry"):
                        continue
                    name, spec = spec.get("package") or name, spec.get("version") or ""
                found[name] = spec[1:] if isinstance(spec, str) and re.fullmatch(r"=\d+\.\d+\.\d+[\w.+-]*", spec) else None
    return found


def reader(path):
    """(the registry, the reader of the manifest) for a file's path, or None."""
    name = posixpath.basename(path)
    if name == "package.json":
        return "npm", _package_json
    if name == "pyproject.toml":
        return "pypi", _pyproject
    if re.fullmatch(r"requirements[\w.-]*\.txt", name) or (posixpath.basename(posixpath.dirname(path)) == "requirements"
                                                           and name.endswith(".txt")):
        return "pypi", _requirements
    if name == "go.mod":
        return "go", _go_mod
    if name == "Cargo.toml":
        return "cargo", _cargo
    return None


# --- the version the lockfile holds -------------------------------------------------------------


def _toml_lock(system, text, name):
    """The versions a uv.lock, poetry.lock or Cargo.lock holds of a registry's package."""
    try:
        packages = tomllib.loads(text).get("package") or []
    except tomllib.TOMLDecodeError:
        return set()
    same = normal if system == "pypi" else str
    found = set()
    for p in packages:
        if not isinstance(p, dict) or not p.get("version") or same(str(p.get("name"))) != same(name):
            continue
        source = p.get("source")
        if system == "cargo" and not str(source or "").startswith("registry+"):
            continue  # a path or git dependency
        if isinstance(source, dict) and ("registry" not in source or source.get("type") in ("directory", "git", "url", "file")):
            continue
        found.add(str(p["version"]))
    return found


def _npm_lock(lock, text, name):
    quoted = re.escape(name)
    if lock == "package-lock.json":
        try:
            entry = (json.loads(text).get("packages") or {}).get(f"node_modules/{name}") or {}
        except ValueError:
            return set()
        return {entry["version"]} if entry.get("version") else set()
    if lock == "pnpm-lock.yaml":
        return set(re.findall(rf"^\s+['\"]?{quoted}['\"]?:\n\s+specifier: .*\n\s+version: ['\"]?(\d[^\s('\"]*)", text, re.M))
    if lock == "yarn.lock":
        return set(re.findall(rf"^\"?{quoted}@[^\n]*:\n\s+version:? \"?(\d[^\s\"]*)", text, re.M))
    return set(re.findall(rf"\"{quoted}@(\d[^\"]*)\"", text))  # bun.lock


LOCKS = {"npm": ("pnpm-lock.yaml", "package-lock.json", "yarn.lock", "bun.lock"), "pypi": ("uv.lock", "poetry.lock"),
         "cargo": ("Cargo.lock",)}


def locked(project, ref, system, manifest, name):
    """The version of `name` that the nearest lockfile at or above the manifest holds on the branch and did not hold
    on the base, when it is one version. A package the base's lock already held for another package's sake, and the
    change now declares, has no version that is new: the one version the lock holds is it. Else None."""
    folder = posixpath.dirname(manifest)
    while True:
        for lock in LOCKS.get(system, ()):
            path = posixpath.join(folder, lock)
            texts = gitx.read_blobs([f"{ref}:{path}", f"{project.base_ref}:{path}"], project.root)
            now = texts.get(f"{ref}:{path}")
            if now is None:
                continue
            read = (lambda text, lock=lock: _npm_lock(lock, text, name)) if system == "npm" else \
                (lambda text: _toml_lock(system, text, name))
            held = read(now)
            new = held - read(texts.get(f"{project.base_ref}:{path}") or "") or held
            return next(iter(new)) if len(new) == 1 else None
        if not folder:
            return None
        folder = posixpath.dirname(folder)


REGISTRY_OF = {"typescript": "npm", "python": "pypi", "rust": "cargo", "go": "go"}  # a profile's registry, as `reader` names it


def added(project, ref):
    """The dependencies the change adds to a manifest: [{system, name, version or None, manifest}], a name once
    for a registry. A name the base branch's manifest already has is not new, whatever its version, and neither
    is the package name of a member of a workspace on the branch: the manager links the member, whatever the
    registry holds under that name."""
    private = project.config["dependencies"]["private"]
    own = {(REGISTRY_OF.get(p["profile"]), p["member"]) for p in project.layout(ref).projects if p.get("member")}
    rows = gitx.out(["diff", "--name-status", "--no-renames", f"{project.base_ref}...{ref}", *PRODUCT_SPEC], project.root)
    found = {}
    for row in rows.splitlines():
        status, path = row.split("\t")[0][:1], row.split("\t")[-1]
        how = reader(path)
        if status == "D" or not how:
            continue
        system, read = how
        texts = gitx.read_blobs([f"{ref}:{path}", f"{project.base_ref}:{path}"], project.root)
        now, before = read(texts.get(f"{ref}:{path}") or ""), read(texts.get(f"{project.base_ref}:{path}") or "")
        for name, pinned in now.items():
            if name in before or (system, name) in found or (system, name) in own or match_any(private, name):
                continue
            found[(system, name)] = {"system": system, "name": name, "manifest": path,
                                     "version": pinned or locked(project, ref, system, path, name)}
    return list(found.values())


# --- the lookup ------------------------------------------------------------------------------------


class Unreachable(Exception):
    pass


def _get(url):
    """The JSON at `url`, None for 404; Unreachable for anything else."""
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "rail"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            return json.loads(answer.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Unreachable(f"{url} answered {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Unreachable(f"{url}: {getattr(e, 'reason', e)}") from None


def _when(stamp):
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def lookup(registry, dep):
    """What the record says of one dependency: `dep` with `exists`, and for one that exists `first_published` and
    `published` (of the version, where it is known and the record has it) as dates, and `licences`."""
    base = f"{registry.rstrip('/')}/v3/systems/{dep['system']}/packages/{urllib.parse.quote(dep['name'], safe='')}"
    package = _get(base)
    if package is None:
        return {**dep, "exists": False}
    versions = [v for v in package.get("versions") or [] if isinstance(v, dict)]
    stamps = sorted(s for s in (_when(v.get("publishedAt")) for v in versions) if s)
    version = dep.get("version") or next(((v.get("versionKey") or {}).get("version") for v in versions
                                          if v.get("isDefault")), None)
    found = {**dep, "exists": True, "first_published": stamps[0].date().isoformat() if stamps else None}
    one = _get(f"{base}/versions/{urllib.parse.quote(version, safe='')}") if version else None
    if one:
        when = _when(one.get("publishedAt"))
        found["licences"] = [x for x in one.get("licenses") or [] if isinstance(x, str)]
        if dep.get("version") and when:
            found["published"] = when.date().isoformat()
    elif dep.get("version"):
        found["version_exists"] = False
    return found


def _days(date, today):
    return (today - datetime.date.fromisoformat(date)).days


def judge(found, cooldown, today=None):
    """What is wrong with a looked-up dependency, in a sentence, or None."""
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    where = REGISTRY[found["system"]]
    if not found["exists"]:
        return (f"{found['name']} ({found['manifest']}): the record has no package of that name on {where}. A name"
                " that does not exist can be registered by anyone: see what the package you mean is called.")
    if found.get("version_exists") is False:
        return (f"{found['name']} {found['version']} ({found['manifest']}): the record has the package and not that"
                " version.")
    if cooldown <= 0:
        return None
    if found.get("first_published") and _days(found["first_published"], today) < cooldown:
        return (f"{found['name']} ({found['manifest']}): the package was first published on"
                f" {found['first_published']}, less than {cooldown} days ago. Use a package that has been there"
                " longer, or wait.")
    if found.get("published") and _days(found["published"], today) < cooldown:
        return (f"{found['name']} {found['version']} ({found['manifest']}): this version was published on"
                f" {found['published']}, less than {cooldown} days ago. Pin an older version, or wait.")
    return None


def said(found):
    """One dependency in a line, for a receipt and the pull request."""
    parts = [REGISTRY[found["system"]]]
    if found.get("published"):
        parts.append(f"this version published {found['published']}")
    if found.get("first_published"):
        parts.append(f"first published {found['first_published']}")
    parts.append("licence " + (", ".join(found["licences"]) if found.get("licences") else "not in the record"))
    return f"{found['name']}{' ' + found['version'] if found.get('version') else ''} ({'; '.join(parts)})"


def step(project, run, patch_id, new):
    """Record the step `dependencies` for the dependencies the change adds. False when one fails it."""
    settings = project.config["dependencies"]
    registry = settings["record"]
    looked, wrong, others = [], [], []
    began = time.monotonic()

    def ms():
        return int((time.monotonic() - began) * 1000)
    try:
        for dep in new:
            found = lookup(registry, dep)
            looked.append({k: v for k, v in found.items() if v is not None})
            problem = judge(found, settings["cooldown_days"])
            if problem:
                wrong.append(problem)
            elif found["exists"]:
                others.append(looked[-1])
    except Unreachable as e:
        return run.record("dependencies", False, patch_id, "the record could not be reached", ms(), status="could_not_run",
                          output=f"The change adds {len(new)} dependency(ies) ({', '.join(d['name'] for d in new)}), and"
                                 f" the record that says whether each exists could not be read: {e}. Nothing was"
                                 " checked. `[dependencies] lookup = false` switches the lookup off for a machine"
                                 " that cannot reach it.")
    listed = "\n".join(f"- {said(x)}" for x in others)  # those the record lets through: a refused one is above
    return run.record("dependencies", not wrong, patch_id,
                      f"{len(wrong)} of {len(new)} refused" if wrong else f"{len(new)} new: " + ", ".join(
                          x["name"] + (f" {x['version']}" if x.get("version") else "") for x in looked), ms(),
                      output="New dependencies the record does not let through:\n" + "\n".join(f"- {w}" for w in wrong)
                             + (f"\n\nThe others:\n{listed}" if listed and wrong else ""),
                      dependencies=looked)
