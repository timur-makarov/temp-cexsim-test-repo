"""`go test`, with the tests counted (rail docs languages).

    python3 "$RAIL_ENGINE/sensors/go_tests.py" [what `go test` takes, such as -race ./...]

`go test` prints one line for a package, so a test that is skipped, or a package that lost its tests, reads the
same as a pass. This runs `go test -json` and prints what `go test` prints: each package's line, the output of each
test that failed, and what was not a test's output, such as a build error. Its last line counts the tests, and
the engine reads it: `Go tests: N passed, N failed, N skipped.` A test with subtests is counted by its subtests.
It exits as `go test` does.
"""

import json
import subprocess
import sys


def main(args):
    try:
        ran = subprocess.Popen(["go", "test", "-json", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors="replace")
    except FileNotFoundError:
        print("go_tests: go is not on PATH", file=sys.stderr)
        return 127
    held, ended = {}, {}
    for line in ran.stdout:
        try:
            e = json.loads(line) if line.startswith("{") else None
        except ValueError:
            e = None
        if not isinstance(e, dict) or "Action" not in e:
            sys.stdout.write(line)  # what go prints outside the events, such as a module it cannot load
            continue
        test = (e.get("Package") or e.get("ImportPath"), e.get("Test"))
        if e["Action"] in ("output", "build-output"):
            if e.get("Test"):
                held.setdefault(test, []).append(e.get("Output") or "")
            else:
                sys.stdout.write(e.get("Output") or "")
        elif e.get("Test") and e["Action"] in ("pass", "fail", "skip"):
            ended[test] = e["Action"]
            if e["Action"] == "fail":
                sys.stdout.write("".join(held.get(test) or []))
            held.pop(test, None)
        sys.stdout.flush()
    code = ran.wait()
    # A test that has subtests passes when they do: the subtests are what ran.
    parents = {(package, name.rsplit("/", 1)[0]) for package, name in ended if "/" in name}
    leaves = [action for test, action in ended.items() if test not in parents]
    print(f"Go tests: {leaves.count('pass')} passed, {leaves.count('fail')} failed, {leaves.count('skip')} skipped.")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
