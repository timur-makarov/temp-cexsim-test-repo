#!/usr/bin/env python3
"""The Python sensor `python-lint`, and the safe fixes of the Python fix step (rail docs sensors, rail docs
languages): the ruff of Rail's list with Rail's settings, ruff-report.toml and ruff-fix.toml beside this file, and
none of the project's own.

ruff reads the Python version a project runs on from the project's own settings only. Given `--config FILE`, or
`--isolated`, it takes its own default, under which `X | None` is valid, so a rule or a fix that depends on the
version would be wrong for a project that still runs on 3.8: the fix would write `int | None`, which fails when
the module is imported there. So this finds the lowest version the project declares and passes it on as
`--target-version`, and for the fixes the project's line length too, which ruff weighs before it joins lines.

usage: ruff_check.py              every finding of the project, `path:line:col: CODE message`; exit 0 for none,
                                  1 for some, 2 when ruff failed
       ruff_check.py --fix FILES  the safe fixes, on those files only
"""

import configparser
import os
import re
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
OLDEST, NEWEST = (3, 7), (3, 15)  # the versions ruff 0.17.6 takes
FLOOR = {None, ">=", ">", "==", "===", "~=", "^", "~"}  # the operators that set a lowest version
CLAUSE = re.compile(r"(<=|>=|===|==|!=|~=|<|>|\^|~)?\s*v?(\d+)(?:\.(\d+))?(?:\.(?:\d+|\*))*")


def lowest(spec):
    """The lowest (major, minor) a version specifier allows: PEP 440 as `requires-python` has it, and poetry's own
    (`^3.8`, `>=3.8 <4`, `3.8 || 3.9`). None when it sets no lower bound."""
    floors = []
    for alternative in re.split(r"\|\|?", spec):
        bound = None
        for clause in re.split(r",|\s+(?=[<>=!~^])", alternative):
            m = CLAUSE.fullmatch(clause.strip())
            if m and m.group(1) in FLOOR:
                version = (int(m.group(2)), int(m.group(3) or 0))
                bound = max(bound or version, version)
        if bound is None:
            return None  # an alternative with no lower bound allows any version
        floors.append(bound)
    return min(floors) if floors else None


def read_toml(path):
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def folders():
    """The project's folder and those above it, up to the repository's root."""
    here = os.getcwd()
    while True:
        yield here
        if os.path.exists(os.path.join(here, ".git")) or os.path.dirname(here) == here:
            return
        here = os.path.dirname(here)


def declared():
    """The lowest Python version the project says it runs on, from the nearest folder that says one: pyproject.toml's
    `requires-python`, or poetry's `python` dependency, or setup.cfg's `python_requires`. None when none does."""
    for folder in folders():
        data = read_toml(os.path.join(folder, "pyproject.toml"))
        specs = [(data.get("project") or {}).get("requires-python"),
                 (((data.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}).get("python")]
        cfg = configparser.ConfigParser(interpolation=None)
        try:
            cfg.read(os.path.join(folder, "setup.cfg"), encoding="utf-8")
            specs.append(cfg.get("options", "python_requires", fallback=None))
        except configparser.Error:
            pass
        for spec in specs:
            if isinstance(spec, str) and lowest(spec):
                major, minor = min(max(lowest(spec), OLDEST), NEWEST)
                return f"py{major}{minor}"
    return None


def line_length():
    """The line length of the project's own ruff settings, from the nearest folder that has them."""
    for folder in folders():
        for name, key in ((".ruff.toml", ()), ("ruff.toml", ()), ("pyproject.toml", ("tool", "ruff"))):
            path = os.path.join(folder, name)
            if not os.path.isfile(path):
                continue
            data = read_toml(path)
            for part in key:
                data = data.get(part) or {}
            if name != "pyproject.toml" or data:
                found = data.get("line-length")
                return found if isinstance(found, int) else None
    return None


def main(argv):
    target = declared()
    version = ["--target-version", target] if target else []
    if argv[:1] == ["--fix"]:
        if len(argv) == 1:
            return 0
        length = line_length()
        command = ["ruff", "check", "--config", os.path.join(HERE, "ruff-fix.toml"), *version,
                   *(["--line-length", str(length)] if length else []), "--fix-only", "--force-exclude", *argv[1:]]
    else:
        command = ["ruff", "check", "--config", os.path.join(HERE, "ruff-report.toml"), *version, "--ignore-noqa",
                   "--no-fix", "--output-format", "concise", "--extend-exclude", ".rail", "--extend-exclude",
                   ".claude", "."]
    try:
        os.execvp(command[0], command)
    except OSError as error:
        sys.stderr.write(f"{command[0]}: {error}\n")
        return 127


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
