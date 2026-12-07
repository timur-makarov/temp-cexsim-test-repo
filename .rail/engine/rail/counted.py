"""How many tests a command ran, read from what the test runner printed (rail docs languages).

"The tests passed" is true of a run that collected none: a changed setting, a wrong path or a marker can skip most
of a suite with exit 0. So the engine reads the runner's own summary out of the output of each `verify`: no test at
all fails the step, and fewer tests than the base branch's last count raise a question (rail docs triage).

A runner whose summary is not one of the shapes below is not counted, and nothing follows from that. Two runners
say in words that they found no test, when a setting lets them pass so, and cargo says nothing at all for a
package with no test target: each is a count of none.
"""

import json
import re

from . import gitx

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# pytest's last line: "3 passed, 2 skipped in 0.02s", bare or between rows of =.
PYTEST = re.compile(r"^=* ?((?:\d+ [a-z]+(?:, )?)+) in [\d.]+s(?: \([^)]*\))? ?=*$")
PYTEST_RAN = ("passed", "failed", "error", "errors", "xfailed", "xpassed")
UNITTEST = re.compile(r"^Ran (\d+) tests? in [\d.]+s$")
UNITTEST_SKIPPED = re.compile(r"^(?:OK|FAILED) \(.*?skipped=(\d+)")
CARGO = re.compile(r"^test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored;")
GO = re.compile(r"^Go tests: (\d+) passed, (\d+) failed, (\d+) skipped\.$")
JEST = re.compile(r"^Tests:\s+(.*?), (\d+) total$")
VITEST = re.compile(r"^Tests\s+(.*?)\s*\((\d+)\)$")
MOCHA = re.compile(r"^(\d+) (passing|failing|pending)\b")
BUN = re.compile(r"^(\d+) (pass|fail|skip|todo)$")
NODE = re.compile(r"^[#ℹ] (tests|pass|fail|cancelled|skipped|todo) (\d+)$")
NO_FILES = re.compile(r"^No tests?(?: files)? found, exiting with code 0$")  # vitest and jest with passWithNoTests
CARGO_BUILT = re.compile(r"^Finished `test` profile .* target\(s\) in ")  # cargo test, before it runs a target
OTHER_ON_CARGO = re.compile(r"\b\d+ tests? run\b")  # nextest's summary, which is not read


def counts(output):
    """{"ran": tests that passed or failed, "skipped": tests the runner collected and did not run} summed over every
    summary in the output, or None when it holds no summary this reads."""
    ran = skipped = 0
    found = False
    node, mocha_block = {}, False
    rows = [ANSI.sub("", row).strip() for row in (output or "").splitlines()]
    bun = any(row.startswith("bun test v") for row in rows)
    for n, row in enumerate(rows):
        if NO_FILES.match(row):
            found = True
            continue
        m = PYTEST.match(row)
        if m:
            for part in m.group(1).split(", "):
                number, word = part.split(" ")
                if word in PYTEST_RAN:
                    ran += int(number)
                elif word == "skipped":
                    skipped += int(number)
            found = True
            continue
        m = UNITTEST.match(row)
        if m:
            gone = next((int(s.group(1)) for later in rows[n + 1:n + 4] for s in [UNITTEST_SKIPPED.match(later)] if s), 0)
            ran, skipped, found = ran + int(m.group(1)) - gone, skipped + gone, True
            continue
        m = CARGO.match(row) or GO.match(row)
        if m:
            ran, skipped, found = ran + int(m.group(1)) + int(m.group(2)), skipped + int(m.group(3)), True
            continue
        m = JEST.match(row) or VITEST.match(row)
        if m:
            for part in re.split(r", | \| ", m.group(1)):
                number, _, word = part.strip().partition(" ")
                if number.isdigit() and word in ("passed", "failed"):
                    ran += int(number)
                elif number.isdigit() and word in ("skipped", "todo", "pending"):
                    skipped += int(number)
            found = True
            continue
        m = NODE.match(row)
        if m:
            if m.group(1) == "tests" and node:  # the next summary of a run of several
                ran, skipped, node = ran + node.get("pass", 0) + node.get("fail", 0) + node.get("cancelled", 0), \
                    skipped + node.get("skipped", 0) + node.get("todo", 0), {}
            node[m.group(1)] = int(m.group(2))
            continue
        m = BUN.match(row) if bun else None
        if m:
            if m.group(2) in ("pass", "fail"):
                ran += int(m.group(1))
            else:
                skipped += int(m.group(1))
            found = True
            continue
        m = MOCHA.match(row)
        if m and (m.group(2) == "passing" or mocha_block):
            mocha_block = True
            if m.group(2) == "pending":
                skipped += int(m.group(1))
            else:
                ran += int(m.group(1))
            found = True
        elif row:
            mocha_block = False
    if "tests" in node:
        ran += node.get("pass", 0) + node.get("fail", 0) + node.get("cancelled", 0)
        skipped += node.get("skipped", 0) + node.get("todo", 0)
        found = True
    if not found and any(CARGO_BUILT.match(row) for row in rows) and not any(OTHER_ON_CARGO.search(row) for row in rows):
        found = True  # cargo built the tests and ran no target: each target it runs prints a `test result:` line
    return {"ran": ran, "skipped": skipped} if found else None


def on_base(project, step, recent=40):
    """What the base branch's journal last recorded for a verify step: {"ran", "skipped", "ticket"} of the latest
    passed step of that name that holds a count, read from the `recent` newest tickets there, or None. A ticket's
    journal reaches the base branch when the ticket merges, so this is the count of the last merged change that
    ran the step."""
    names = gitx.git(["ls-tree", "--name-only", f"{project.base_ref}:.rail/journal"], project.root, check=False).stdout
    files = [name for name in names.splitlines() if re.fullmatch(r"\d+-events\.jsonl", name)]
    files = sorted(files, key=lambda name: int(name.split("-")[0]))[-recent:]
    refs = [f"{project.base_ref}:.rail/journal/{name}" for name in files]
    best = None
    for ref, text in gitx.read_blobs(refs, project.root).items():
        for line in (text or "").splitlines():
            if '"tests"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("event") == "step" and e.get("step") == step and e.get("result") == "pass" \
                    and isinstance(e.get("tests"), dict) and (best is None or e.get("at", "") >= best.get("at", "")):
                best = e
    return {**best["tests"], "ticket": str(best.get("ticket"))} if best else None


NONE_RAN = ("The command passed, and its test runner ran no test{skipped}: a suite that runs nothing checks nothing."
            " Make the tests run: look at the runner's settings, the paths it collects and what skips them. A project"
            " with no test yet gets its first one now.")


def none_ran(tests):
    """What a step is told whose command passed with no test run, or None."""
    if not tests or tests["ran"]:
        return None
    return NONE_RAN.format(skipped=f" ({tests['skipped']} skipped)" if tests["skipped"] else "")
