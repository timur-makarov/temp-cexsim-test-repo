# Sensors

A sensor is a ship step backed by a tool: a duplication finder, a complexity counter, a linter with rules
stricter than `verify` asks of old code. A violation is one line of the tool's output. Only a violation on a
line the change adds fails the ship, so a sensor works from day one on a codebase that is already full of
what it looks for.

## The sensors every project has

They are on with no line in the config, and Rail installs their tools (`rail docs languages`).

| Sensor | Runs in | Fails a change that adds |
|---|---|---|
| `duplication` | the worktree | code that stands somewhere else in the tree too: 50 tokens and 10 lines or more, found by jscpd in source files of the languages it reads. A copy counts when more than half of its lines are new, and otherwise each run of 10 or more added lines inside it that replaced fewer than half as many old lines counts alone, named by its own lines: jscpd joins a function pasted next to old copies of its neighbours into one copy that is mostly old. Two old copies fail nothing, nor does a line edited inside one, nor a block rewritten in place inside both |
| `complexity` | the worktree | a function the change takes over a cyclomatic complexity of 25: a new one, or one that was at or under 25 before. One that was over it already fails only when the change adds 5 or more. lizard counts |
| `python-lint` | each Python project's folder | what ruff reports with Rail's settings (`sensors/ruff-report.toml`) and none of the project's: every rule but those of layout, naming, docstrings and taste, for the lowest Python version the project declares. A `# noqa` hides nothing. Test files are read too, without the security rules |
| `python-types` | each Python project's folder | what basedpyright reports in its `all` mode less the rules `sensors/basedpyright.json` turns off: a type that is unknown or `Any`, a missing annotation, an override not marked. Imports are resolved from the project's environment, which its `setup` made, and the project's own settings loosen nothing. A `# type: ignore` hides nothing, and a `# pyright:` comment that turns a rule down is a finding of its own. Test files are read too |
| `typescript-lint` | each TypeScript project's folder | what oxlint reports with Rail's settings (`sensors/oxlint.json`) and none of the project's: its correctness, suspicious and pedantic rules less those of taste, and the rules that need types (`any` that spreads, a promise nobody awaits, an assertion that narrows nothing) on the files the project's `tsconfig.json` takes in. An `oxlint-disable` comment hides nothing |
| `typescript-types` | each TypeScript project's folder that tracks a `tsconfig.json` | a type error under `strict` and sixteen options more (`noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, `noImplicitOverride`, `verbatimModuleSyntax` and others), given to the project's own tsc on the command line, where they win over the project's file. An option that tsc does not know is left out and named |
| `typescript-deps` | each TypeScript project's folder | an export, a type or a file it leaves with no importer, or with only tests importing it; a dependency it adds and never imports; an import of a package that no `package.json` declares; an import cycle it closes. fallow, which compares with the base itself, so a finding counts on a line the change did not touch |
| `rust-lint` | each Rust package's folder | what clippy reports with Rail's set (`sensors/cargo-clippy/`): the groups `all`, `pedantic` and `nursery` less the lints that are taste or too often wrong, 22 lints of `restriction` (`unwrap`, `todo!`, `dbg!`, an `#[allow]`, `unsafe` with no SAFETY comment), and rustc's unused code. The lints are forced, so an `#[allow]`, an `#[expect]` and the project's `[lints]` table hide none of clippy's findings; `dead_code` alone an attribute still hides. Code that does not build is checked by nothing, and the sensor says so |
| `go-lint` | each Go module's folder | what golangci-lint reports with Rail's settings (`sensors/golangci.yml`) and none of the project's: every linter but 63 of layout, names, limits and taste. Among those on: errcheck, unused, unparam, govet, staticcheck, gosec, errorlint, noctx, bodyclose, nilerr, exhaustive. golangci-lint has no switch that makes it ignore a `//nolint`: a new one is refused by the profile's rule, and an old one above a function still hides that linter's findings inside it |
| `python-dead` | each Python project's folder | a function, method, class or property that nothing refers to, or leaves one so by removing its last caller. vulture's findings, less every name that is written anywhere else in the repository's tracked files; what a decorator registers is left out. Compared with the base (below) |
| `go-dead` | each Go module's folder | a function that no main package and no test reaches, or leaves one so. deadcode, compared with the base |
| `python-undeclared` | each Python project's folder | an import of a package that the project's manifest does not declare (deptry's DEP001), of one that only another package brings in (DEP003), or of a development dependency in the code that ships (DEP004). deptry runs in the project's environment, so it knows which package an import name belongs to (`yaml` is `pyyaml`). A declared package that nothing imports (DEP002) is not reported: a command-line tool, or a package another tool loads by itself, is declared and never imported |
| `python-semgrep`, `typescript-semgrep`, `go-semgrep`, `rust-semgrep` | each project's folder | a line that one of Semgrep's own security rules for the language reports (Semgrep's rules, below) |
| `python-untested`, `typescript-untested`, `go-untested`, `rust-untested` | each project's folder | a line of code that the project's tests did not run (Added lines no test ran, below) |

- A violation in a test file (`[tests] paths`, and each profile's test files) fails none of `duplication`,
  `complexity`, `typescript-lint`, `typescript-types`, `rust-lint`, `go-lint`, `python-dead`,
  `python-undeclared` (a test runner is often in no manifest) and the four `-untested` sensors. The others read
  test files too: `python-lint` without its security rules, `python-types`, `typescript-deps`, `go-dead` and the
  Semgrep sensors.
- `sensors_off = ["complexity"]`, first in `.rail/config.toml`, turns one off by its id; `["*"]` turns all of
  them off.
- A `[[sensors]]` entry of the config with the same id takes the sensor's place. With it a project sets its own
  limit: `command = 'python3 "$RAIL_ENGINE/sensors/complexity.py" --cap 30 --grow 3'`, or
  `'python3 "$RAIL_ENGINE/sensors/duplication.py" --min-tokens 100 --min-lines 15'`. Add `tools = ["lizard"]`
  (or `["jscpd"]`) so the tool is still installed, and `tests = false` to keep test files out.
- The scripts and settings are the engine's own, in `.rail/engine/sensors/`, which a ticket changes only with a
  person's approval. The command reads them through `RAIL_ENGINE`.

The limits of `duplication` and `complexity` were set on past commits of open-source projects, as if each
commit were a ticket (`tests/past_commits.py` in Rail's repository). The rules of the other sensors are Rail's
choice, and were run over past commits afterwards: what they said is below (Changes people merged).

## Semgrep's rules

Semgrep reads rules, and the widest set that costs nothing is Semgrep's own (`semgrep/semgrep-rules`): patterns
for injection, unsafe deserialisation, weak cryptography and the like, in each language Rail serves. The rules
are under the Semgrep Rules License v1.0, which lets a project use them on its own code and forbids passing
them on. So Rail's repository holds none, and neither does a project's:

- **Fetched, at one commit.** `.rail/engine/tools.toml` names the rules' repository and one commit of it. A
  machine fetches that commit once, when it is set up (`rail provision`), at the next claim or ship, and in
  `rail ci`, into `share/rail/semgrep-rules/COMMIT` under the tools folder (`rail docs languages`). The folder
  is in no worktree, so no ticket can commit it. The machine must reach github.com for it once; on a GitHub
  runner that is every run, and it took 2.4 seconds here (22 MB).
- **Why a commit.** The registry's sets (`--config p/python`) are whatever is served that day: the same change
  could pass on Monday and fail on Tuesday, and a ship and its CI run could disagree. A new commit is a new set
  of rules, and a ticket's to try.
- **What runs.** `semgrep scan` on the files the change adds or edits, with `--metrics=off`,
  `--disable-version-check` and `--disable-nosem`: no usage data leaves the machine, and a `nosemgrep` comment
  hides nothing. A finding reads `path:line: RULE: the rule's message`. A finding in a test file (the profile's
  `tests` paths) is dropped, as Semgrep's own list of what to skip drops test folders: Rust's rule on
  `std::env::temp_dir()` fired on the helper Rail's Rust sample's own tests make their files with.
- **Which rules.** Of the language's folder (TypeScript reads `typescript` and `javascript`), the rules of a
  `security` folder that are in no `audit` folder below it and whose own metadata does not say `subcategory:
  audit`: 93 rule files for Python, 49 for TypeScript, 10 for Go, 3 for Rust. An `audit` rule marks a place to
  look at, not a fault (Rust's `temp-dir` reports every `std::env::temp_dir()`), and the folders of
  correctness, best practice, maintainability and portability hold taste that a profile's linter has already
  or a project may not share.
  One security rule is left out, `python.lang.security.use-defusedcsv`, which reports every use of the `csv`
  module and asks for a package in its place. The whole set was run first, and this is what it showed (Changes
  people merged, below).
- **Off.** `sensors_off = ["*-semgrep"]`, first in `.rail/config.toml`. A project that analyses other people's
  code as a service is not covered by the rules' licence, and switches it off or brings its own rules.
- **Your own rules.** `RAIL_SEMGREP_RULES` names a folder to read in place of the fetched one, with one folder
  of rules for each language (`python/`, `go/`). Nothing is fetched then.
- **Time.** Semgrep takes seconds to load its rules before it reads a file: one changed file took 5.3 seconds
  for Python on an idle 4-CPU machine, 3.7 for TypeScript, 2.0 for Go and 2.0 for Rust. `rail work` and the
  ship each run it. A change that touches no file of the language does not start it.

## Added lines no test ran

A change can pass every test and still add code that no test runs. The four `-untested` sensors run the
project's tests with the language's coverage tool on, and report each line of code that was not run. That run
is also the run of the tests `verify` asks for (One run of the tests, below). A finding reads `path:line: no test ran this line`, or `path:1: no test loads this file` for a file no test takes in.
The engine keeps the findings on lines the change adds, as for any sensor, so old code that has no test fails
nothing.

- **No share is asked for.** A project's coverage figure, a `fail_under` and its own coverage settings count
  for nothing here: an added line was run by a test, or it is reported. Rail's own settings are used and the
  project's are not read, so an `omit` or a `# pragma: no cover` hides nothing.
- **What is no finding.** A line that is no code (a comment, a blank line, a declaration); a test file; a
  generated file; a change that touches only test files, which starts nothing.
- **A line no test can reach** is deleted. Where the code cannot do without it (a guard the compiler or the
  linter asks for), it stays with a `SENSOR(NN): why` comment on it, as for any sensor, and a triage run judges
  the reason against the ticket (`rail docs triage`).
- **After tests that failed, the sensor is left out of that ship.** It measures which lines the tests ran,
  and tests that fail measure nothing; `verify` has put their failure in the brief already. The `sensors` step
  then says `left out, since the tests failed: python-untested`, and the sensor runs at the next ship whose
  tests pass. The engine knows that a project's tests failed from the `tests` part of the project's verify, or
  from the one command a `[[projects]]` entry gives it. In its profile such a sensor says `runs_tests = true`.
  Where only `[commands] verify` runs the tests, the engine can't tell which of its commands failed, and the
  sensor runs.
- **A project with a `verify` of its own names its tests.** A `[[projects]]` entry that replaces `verify`
  (`rail docs languages`) may leave tests out that the profile's test command runs, such as end-to-end tests
  that need a service. Which of the entry's commands runs the tests only the entry can say, with `tests`:

  ```toml
  [[projects]]
  name = "backend"
  verify = "cargo test --locked -p market --lib --test api && cargo deny check advisories"
  tests = "cargo test --locked -p market --lib --test api"
  ```

  The sensor then runs that command with coverage on, in the place of the profile's (`RAIL_TESTS` in the
  sensor's environment). With no `tests` in such an entry the sensor is left out for the project, and the
  `sensors` step says `left out, since the [[projects]] entry of backend names no tests: rust-untested`. Seen
  on the first product Rail ran on: the entry's verify named its test targets, the sensor ran every target with
  `cargo test --locked -p market`, an end-to-end target failed in more than half of its runs, and about 11
  ships stopped at a sensor that had checked nothing. How each language runs the command:

  | Language | The entry's `tests` runs | Limits |
  |---|---|---|
  | Python | as it is. Every Python it starts loads coverage as it starts, through a `sitecustomize` of Rail's and the folder coverage was laid into on `PYTHONPATH`, with `COVERAGE_PROCESS_START` | a `sitecustomize` of the project's own is not loaded in this run |
  | Go | as it is, with `-covermode=atomic -coverpkg=./... -coverprofile=FILE` in `GOFLAGS`, which its `go test` reads | one `go test` in the command: a second one writes the profile again, and a `-coverprofile` of the command's own takes its place |
  | Rust | as it is, with rustc's instrumentation in the environment. Every test target of the package is still built, and only those the command runs count | a target that does not build fails the sensor though `verify` never builds it |
  | TypeScript | a command that starts a script of `package.json` (`pnpm run test:unit`, `npm test`) is read as the `test` script is; any other command is read as a script's text is, and takes the runner's flags itself (`pnpm exec vitest run src`) | as for the `test` script: a runner the sensor does not know is read through Node's own ranges |

  Each was run on Rail's sample of the language, with a test that always fails left out by the entry.
- **Tests that fail with coverage on fail the step.** `verify` runs the same tests without coverage, so where
  it passed, a test gives another result from one run to the next or fails only while it is measured. The
  sensor ends with exit 3, the step fails with `rust-untested: the tests failed with coverage on`, and the
  brief has the command, what the tests printed, and what to do: run it again and find the test, make a test
  of the change's own give the same result every time, and open a ticket for an old one. It counts as an
  attempt like any failed step (`rail docs retries`). Before, the step was recorded as "could not run", which
  spends no attempt, so a test that failed now and then sent the same brief back ship after ship. The
  wording of that brief has not been tested with a model run.
- **A line counts as run when any part of it ran.** A condition on one line with its body is run when the
  condition was read.
- **Off.** `sensors_off = ["*-untested"]`, first in `.rail/config.toml`, or one of them by its id.
- **vitest's coverage provider is Rail's to bring** where the project holds none. vitest measures nothing
  without `@vitest/coverage-v8` at its own version, so the sensor fetches that version once into the tools
  folder (`share/rail/vitest-coverage-v8/VERSION`, with no second vitest beside it) and, for the run, links a
  copy from the `node_modules` vitest itself was loaded from. The link is taken away after the run, a run
  that was killed leaves one the next run removes, and neither `package.json` nor the lockfile changes. Where
  the registry is out of reach the sensor could not run and says why. Run with pnpm, npm and Bun on vitest
  3.2 and 4.1. Under Yarn's Plug'n'Play there is no `node_modules` to link into, and the project needs the
  provider itself.

**One run of the tests serves `verify` and the sensor.** `verify` runs a project's tests, and the sensor has
to run them with coverage on. At a ship, in `rail work`'s own run of the checks and in `rail ci` for a ticket,
one run does both. Where the sensor is due for the change, the `tests` part of the project's verify starts
with the sensor's command and `--tests`, which runs the tests once with coverage on:

- **The tests pass.** The part has passed, with what the test runner printed and its count of tests. The
  sensor keeps its report in a folder the engine makes for this one run of the checks (`RAIL_KEPT`), and in
  the `sensors` step it prints that report and runs no test. A ship whose tests pass ran them twice before,
  and runs them once now.
- **Anything else.** The project's own test command runs and decides, as it does with the sensor off: the
  brief shows that command and what it printed, and after tests that failed the sensor is left out (above).
  At a ship a failed command was run once more already, to tell a flake (`rail docs retries`), so a ship
  whose tests fail runs them twice, as before: with coverage on, then the project's own command. It is not
  run a third time. A test that fails in the first of the two runs and passes in the second is not recorded
  as a flake: the two runs were not the same command.

The sensor's run stands for the project's own command only where it runs the same tests in the same way but
for the measuring. Where it would not, `--tests` runs nothing, the project's own command runs, and the
sensor measures in a run of its own in the `sensors` step, as before:

| Language | The one run | How it differs from the project's own command | Where two runs stay, and why |
|---|---|---|---|
| Python | pytest under coverage.py, started as the project's command starts it: from a file for a uv or poetry project, as the `pytest` program is (nothing of the project is put on the import path), and as `python -m pytest` for a pip project | `-p no:cacheprovider`; `PYTHONHASHSEED=0` unless the machine sets one; one process (`-n 0`) where pytest-xdist is installed; `uv run --frozen` | a project whose pytest settings start a coverage of their own (`--cov` in `pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini`, `.pytest.ini` or `PYTEST_ADDOPTS`): the sensor switches pytest-cov off for its run, and with it a `--cov-fail-under` that the project's own run fails on |
| Go | `go test -race -covermode=atomic -coverpkg=./... ./...`, through the script that counts the tests for `verify` | coverage counters in every package of the module, and atomic ones, which the race detector needs. On its own the sensor runs `-covermode=set` with no `-race`, as before | none |
| Rust | `cargo test --locked -p NAME` with rustc's instrumentation, in the sensor's own target folder | the instrumented build | a package at a workspace's root where `cargo test` tests other packages of the workspace too |
| TypeScript | the `test` script with the runner's coverage flags, or with `NODE_V8_COVERAGE` for another runner in Node | the flags, and for a vitest project with no coverage provider the one Rail lends | a script whose runner is not its last command, which the sensor cuts short (`vitest run && tsc`); a vitest, jest or bun project one of whose settings files (`vitest.config.*`, `vite.config.*`, `vitest.workspace.*`, `jest.config.*`, `package.json`, `bunfig.toml`) says `threshold`: the sensor sets every coverage threshold to nothing, and the project's own run fails below its threshold |

Two runs also stay where the sensor measures nothing of the change (test files only), where a `[[projects]]`
entry gives the project a verify command of its own (the entry's `verify` runs, and then the sensor runs the
entry's `tests` with coverage on: above), where only `[commands] verify` runs the tests (the engine does not
know which command is the tests), and in `rail ci` with no ticket, which runs no sensors. `rail sensors`
before the ship runs no `verify`, so the sensor runs the tests itself there.

What this changes besides the count of runs: a test that passes in the run with coverage on and would fail
in the project's own command now passes `verify`. The differences in the table are the ones known to be able
to cause that; a test that depends on the order of a set, or that passes only in one process, is one. A test
that fails only with coverage on still fails nothing in `verify`: the project's own command passes, and the
sensor's own run of the tests then fails the `sensors` step (above). In a profile, a sensor that takes
`--tests` says `runs_tests = true`.

| Sensor | Measures with | Runs | Never reports |
|---|---|---|---|
| `python-untested` | coverage.py 7.17.5, laid over the project's environment by `uv run --with`, with pytest; neither the environment nor `uv.lock` is changed | pytest under `python -m coverage run`, with `-q`, in the project's folder, started as the project's own test command starts it (above), counting a Python the tests start as a subprocess, with `PYTHONHASHSEED=0` unless the machine sets one (a test that walks a set of strings runs one branch or another by the seed) | an `if TYPE_CHECKING:` block, under whatever name `typing` is imported, a body that is `...`, a top-level `if __name__ == "__main__":` block, a tool's settings no test imports (`docs/conf.py`, `noxfile.py`, `setup.py`), a workspace member's files from the root |
| `go-untested` | the Go toolchain's own coverage | `go test -covermode=set -coverpkg=./... ./...` in the module's folder, with no `-race`. `-coverpkg` makes a line count that only another package's test runs | a lone closing brace, an empty function, the body of `func main` in a main package, a `return ..., err` with only zero values and names before `err` that is the whole body of an `if err != nil` (it hands an error up and holds no logic; Rust writes it as `?` on the call's own line, which counts with the call; a return that wraps the error or does anything first is reported), a file the build leaves out on this machine (`_windows.go`), a nested module's files |
| `rust-untested` | rustc's own instrumentation (`-C instrument-coverage`) on the package's crates and not on its dependencies, read with the `llvm-tools` rustup component | `cargo test --locked -p NAME` in a target folder of its own, since cargo would hand `verify` the instrumented build otherwise. The folder is one for all the worktrees of a clone, `rail/cache/rust-untested` in the git common dir | code inside `#[cfg(test)]` and `#[test]` items, a file of a test module, `build.rs`, `examples/`, `benches/`, a line that holds only closing brackets or only an attribute (rustc counts the `}` after a `return` as never run, and puts a derive macro's code on the attribute's line); a line that holds a string is code, so one string of a table on a line of its own is reported |
| `typescript-untested` | the test runner's own coverage for vitest, jest and `bun test`; for any other runner in Node (`node --test`, tsx) the ranges Node itself writes under `NODE_V8_COVERAGE`, placed on the file's lines through Node's type stripping or the source map Node keeps. Where a vitest project holds no coverage provider, Rail lends it one (above). What the project's own settings leave out of coverage is measured all the same: the changed files are named on the command line | the project's `test` script, through its package manager | a line that holds only types, a file that holds only types, `*.d.ts` and `*.config.*` files, a workspace member's files from the root |

What each was seen to get wrong or not cover:

- **Python.** In a project installed into its environment as a copy (`pip install .`, not editable) the
  tests import the copy, so a change is tested by nothing, in `verify` either. The sensor sees that (nothing
  of the changed file's folder ran, and the environment finds its module in another file) and says it could
  not run, with the install to make. uv projects are installed editable. For a uv or poetry project the
  sensor starts pytest as the `pytest` program is started, where it ran `python -m pytest` before: the folder
  the run starts in is then not on the import path, as it is not in `verify`. That was not run on a project
  that imports its code from that folder alone. An abstract method's `raise NotImplementedError` is reported when added. The pins of
  coverage for Python 3.8 and 3.9 were not run here.
- **Go.** A file behind a build tag the tests need is passed over, since `verify` passes no tag either. Code
  put in `func main` is never reported. Cgo files were not tried.
- **Rust.** A match arm written on one line counts as run when its pattern was tried, whether or not its body
  ran. Doc tests run and count for nothing, so a line only a doc test reaches is reported. Only the package's
  own tests count, as in `verify`: a line of one workspace member that only another member's tests reach is
  reported. A project's own `RUSTC_WRAPPER` (sccache) is replaced for this build. The instrumented build is
  shared by the clone's worktrees, so the dependencies are built once for a repository. Cargo gives a
  workspace's own crates the same names in every checkout and reuses a build when no file is newer than it,
  so a checkout with older files would be measured on another checkout's code: the sensor notes which
  checkout built last and cleans the workspace's own crates and its path dependencies when another one
  comes. One run at a time works in the folder, under a file lock, and a second run for the same clone
  waits for it inside the sensors' timeout. Nothing removes the folder but a person (`cargo clean` does not
  reach it): it goes with the clone.
- **TypeScript.** A function written on one line and never called counts as run, since its `export const`
  part ran when the file was loaded. Where vitest, jest or `bun test` is not the last command of the `test`
  script, the script runs up to the runner's own command, and the commands after it do not run; a wrapper
  of another name is read through Node's ranges, which do not hold what vitest ran. Vite+'s `vp test` is
  read as vitest. A changed file outside vitest's `root` is not measured. A child process that is killed writes nothing, so code only it ran reads as not run. Run here:
  `node --test`, tsx, vitest 3 and 4, jest 30 on JavaScript, `bun test`. Not run: yarn, jest on TypeScript,
  mocha.

**What it costs.** One more run of the tests, and for the compiled languages one more build. Measured on a
4-CPU machine that ran several other jobs, so every figure is high:

| Project | `verify`'s tests | The sensor, first run | The sensor, later runs |
|---|---|---|---|
| Rail's Python sample | 2.5 to 3.4 s | 5.0 to 6.5 s, coverage fetched | 4.3 to 4.5 s |
| httpx (Python) | 7.4 to 7.5 s | not measured | 9.9 to 10.4 s |
| Rail's Go sample | 33 to 34 s with nothing built, 2.2 s after | 44 to 46 s | 0.9 to 2.1 s |
| Rail's Rust sample | 1.2 s, 0.1 s after | 1.9 s | 0.7 to 0.8 s |
| fd (Rust, about 100 dependencies) | 381 s with nothing built, 6 s after | 248 s, and 489 MB more on disk | 5.9 to 10.9 s |
| fd, a second checkout of the same clone | | 23 s after the first checkout's 317 s: none of the 65 dependency crates built again | |
| Rail's TypeScript sample | 0.5 to 0.6 s | 0.8 s | 0.8 to 1.0 s |

In Rust the first run in a clone builds every dependency a second time. The tickets after it reuse that
build, each from a worktree of its own, and build only the project's own crates. `verify`'s own build is
still made once in each ticket's worktree. The sensor does not start for a change that touches no code of
the language.

On the last 30 commits of a project each, taken as tickets (`tests/past_commits.py`):

| Project | Failed | Could not run | What failed |
|---|---|---|---|
| httpx (Python) | 0 | 4, where one of httpx's tests fails with the newest commit's dependencies, with coverage or without | nothing: 6 of the 30 commits touch code that is no test, and the 2 the sensor could run added no line a test missed |
| chi (Go) | 1 | 0 | two `return false` branches of a new function that the commit's 136 new test lines do not reach |
| fd (Rust) | 3 | 0 | lines the commits added and no test runs; 13 of the 30 commits touch a `.rs` file |
| zod (TypeScript) | 0 | 27: its `test` script calls a package manager (`nub`) that was not on the machine, so nothing could be installed or run | nothing: the 3 commits it ran on touch no TypeScript source |
| antfu/utils (TypeScript, vitest 3, 60 commits, provider lent by Rail) | 9 | 0 | 51 lines; 20 of them were checked by putting a `throw` on the line and running the project's tests, which still passed for all 20 |
| sxzz/magic-string-ast (TypeScript, vitest 4, 60 commits, provider lent) | 2 | 0 | 2 lines, both checked the same way and both true |

On 2026-11-30 the same tool ran over 100 commits a project (60 for the TypeScript and JavaScript ones), and
118 of the lines it reported were checked by putting a failing statement on the line and running the
project's tests: the tests still passed for 115, one was reported on some runs only (a test walked a set), and
two had no statement to put it on (a closing brace, an attribute). Those three, and lines of Sphinx's settings
file and of a `TYPE_CHECKING` block, are no longer reported; the table is after those fixes.

| Project | Commits that touch code | Failed | Could not run | Lines reported |
|---|---|---|---|---|
| flask (Python) | 53 | 5 | 9 | 68 |
| more-itertools (Python) | 74 | 3 | 0 | 3 |
| chi (Go) | 75 | 8 | 0 | 14 |
| cobra (Go), as a user that is not root | 49 | 9 | 0 | 39 |
| fd (Rust), before the fixes | 32 | 9 | 0 | 57 |
| sd (Rust) | 35 | 12 | 10 | 66 |
| ufo, commander, citty (TypeScript) | 58 | 0 | 35: vitest's coverage provider did not fit the TypeScript of the older commits | 0 |
| express (JavaScript) | 11 | 0 | 3 | 0 |

So a change a person merged fails the sensor about once in ten in Python and Go and about once in three in
Rust, on lines that no test runs: an error branch, a deprecation warning, a new match arm. In TypeScript and
JavaScript the two runs give 11 failed commits, all in the two small libraries of the first table. cobra's
tests cannot run as root (a test makes a file it then expects to be refused), so on a machine where the agent
is root the sensor could not run on any of its commits. Rail does not run a project's checks as another user
when it finds itself root.

## A project that has code already

The sensors read the lines a change adds, and the ones that compare read what a change causes. So on the day
Rail is set up, a project's old code fails nothing, and it stays as loose as it was until a ticket writes
there: a ticket answers for its own lines in an old file, never for the file.

A project that wants its whole tree to hold what the sensors ask does that once, by hand. Rail builds nothing
for it, since only the project knows which findings to mend, which to leave, and in how many changes. These are
the sensors' own commands over the whole tree. Run them in a project's folder, with the tools Rail installed
on `PATH`:

```bash
export PATH="$HOME/.local/bin:$PATH"
E="$(git rev-parse --show-toplevel)/.rail/engine"
```

Python, after the project's `setup`:

```bash
python3 "$E/sensors/ruff_check.py" --fix $(git ls-files '*.py' '*.pyi')   # ruff's safe fixes
uv run ruff format --extend-exclude .rail --extend-exclude .claude .      # the project's formatter
python3 "$E/sensors/ruff_check.py"                                        # python-lint: what is left
python3 "$E/sensors/basedpyright_check.py"                                # python-types
python3 "$E/sensors/dead_python.py"                                       # python-dead
```

TypeScript, after the project's `setup`:

```bash
FILES=$(git ls-files '*.ts' '*.tsx' '*.mts' '*.cts' '*.js' '*.jsx' '*.mjs' '*.cjs')
python3 "$E/sensors/oxlint.py" --fix $FILES                               # oxlint's safe fixes
oxfmt --no-error-on-unmatched-pattern $FILES
python3 "$E/sensors/oxlint.py"                                            # typescript-lint: what is left
python3 "$E/sensors/tsc.py"                                               # typescript-types
fallow dead-code -c "$E/sensors/fallow.json" --format compact --quiet     # typescript-deps, over the whole tree
```

Go:

```bash
golangci-lint run --fix --issues-exit-code 0 -c "$E/sensors/golangci-fix.yml" ./...   # six linters' fixes
golangci-lint fmt --no-config -E gofumpt ./...
golangci-lint run -c "$E/sensors/golangci.yml" ./...                      # go-lint: what is left
deadcode -test ./...                                                      # go-dead
```

Rust, in each package's folder (`-p NAME` names a member of a workspace):

```bash
python3 "$E/sensors/cargo-clippy.py" --fix -p NAME                        # clippy's machine-applicable fixes
cargo fmt -p NAME
python3 "$E/sensors/cargo-clippy.py"                                      # rust-lint: what is left
```

- **What is left is mended by hand**, with no suppression comment: the sensors take no notice of one, and the
  profile's rule refuses a new one. Rail's own four sample projects were brought to no findings this way: the
  fix commands changed one file in the Go sample and none in the others, and 13 findings of `python-types`,
  5 of `go-lint`, 2 in the TypeScript sample and 1 of `rust-lint` were mended by hand.
- **The dead-code commands list everything**, old and new. `python-dead` and `go-dead` fail a ticket only for
  what its change leaves dead, so the list is for reading, not a debt to clear.
- **Semgrep reads only changed files** as a sensor. Over every tracked file, with the same rules:
  `python3 "$E/sensors/semgrep_scan.py" python --all` (`typescript javascript`, `go` or `rust` for the others).
- **The fix commands touch many files.** Ship them as a ticket of their own: a change that holds only what the
  tools wrote is read fast, and the mends by hand come after it, in tickets of a size a reviewer can check.
  Run the project's own `verify` before each ship, as for any change.
- **`fallow dead-code` and `fallow audit`.** The sensor runs `fallow audit`, which reports only what a change
  introduces; `fallow dead-code` with the same settings is the whole tree.

## Changes people merged

`tests/past_commits.py` takes each of a project's last commits as if it were a ticket and runs the sensors on
it. A commit that fails is a change a person wrote and a project merged, which a ticket would have had to mend
or answer for with a `SENSOR` comment. Run on 2026-11-28 on eight open-source projects, with every rule of
Semgrep's folders on; the other settings are as they are now. Each cell is the share of the project's commits
on which the sensor failed:

| Project | Language | Commits | Any sensor | Lint | Types | Dead code | Semgrep, every rule | `duplication` | `complexity` |
|---|---|---|---|---|---|---|---|---|---|
| httpx | Python | 200 | 18% | 6% | 15% | 0% | 2% | 0% | 0% |
| flask | Python | 60 | 35% | 8% | 35% | 0% | 17% | 0% | 0% |
| zod | TypeScript | 200 | 38% | 30% | 6% | 5% | 14% | 4% | 4% |
| hono | TypeScript | 70 | 41% | 30% | 10% | 1% | 17% | 1% | 1% |
| chi | Go | 200 | 16% | 8% | none | 2% | 8% | 0% | 0% |
| cobra | Go | 200 | 6% | 4% | none | 0% | 1% | 0% | 1% |
| fd | Rust | 200 | 2% | 2% | none | none | 0% | 0% | 0% |
| ripgrep | Rust | 200 | 12% | 10% | none | none | 0% | 2% | 0% |

234 of the 1,330 commits failed a sensor. flask and hono stand at 60 and 70 commits because the runs took
hours on one machine.

- **Lint.** In TypeScript two rules make most of it: `no-explicit-any` on 42 commits and
  `no-non-null-assertion` on 31, of 270. In Go `errcheck` on 12 of 400 and `modernize` on 8. In Rust
  `clippy::unwrap_used` on 4 of 400, and no other lint on more than 3. In Python `B028` (a warning with no
  `stacklevel`) on 6 of 260.
- **Types.** `python-types` failed 51 of 260 commits, nearly all for a type that is not known:
  `reportUnknownArgumentType` on 24, `reportUnknownMemberType` on 21, `reportAny` on 19,
  `reportUnknownVariableType` on 15. A project whose old code is not annotated meets this on most changes,
  since a new line that reads an old untyped value has an unknown type. `typescript-types` failed 18 of 270.
- **Semgrep.** 71 commits. Eight of them were stopped by a rule of a `security` folder outside `audit`, and
  seven of those eight by a rule whose own metadata calls it an audit rule
  (`javascript.lang.security.html-in-template-string` on 6, `rust.lang.security.temp-dir` on 1). The
  others were stopped by a rule in an `audit` folder, which marks a place to look at
  (`go.lang.security.audit.xss.no-direct-write-to-responsewriter` on 13 of chi's commits, an HTTP router), or
  by a rule that is not about security: `typescript.react.portability.i18next.jsx-not-internationalized` on
  14, `javascript.lang.correctness.missing-template-string-indicator` on 13,
  `python.lang.maintainability.useless-inner-function` on 8. So the set was cut to the security rules that
  are no audit rules. Counted from the same runs, the rules that are left fail 1 of the 1,330 commits
  (`go.lang.security.injection.open-redirect`, on chi) and "Any sensor" falls from 234 to 207; the commits
  were not run again with the cut set.
- **Dead code.** `python-dead` failed none of 260, `go-dead` 6 of 400, `typescript-deps` 11 of 270.
- **Duplication.** jscpd joins a function pasted between old copies of its neighbours into one copy that is
  mostly old lines, which the first rule (more than half new) passed: a commit of agent-slop-lint pasted 40 lines
  into `npath.py`, and jscpd found 102 lines also in `halstead.py`, 37 of them new. A run of 10 or more added
  lines inside such a copy now counts when it replaced fewer than half as many old lines; a block rewritten in
  place inside both old copies does not (httpx changed the annotations of eleven lines in each of its client and
  async client methods). On 2026-12-01 the eight projects above, 200 commits each, failed `duplication` on the
  same 22 commits with either rule. Of agent-slop-lint's 54 commits, the same 11 failed, two of them now also for
  a pasted block that the first rule passed.

Six small tickets on the Python sample were each given twice to a worker (Sonnet) through `rail work` with
every sensor on, and graded with tests the worker did not see. All twelve merged; eleven passed the unseen
tests. Eight met no finding they could not mend. The four others met a Semgrep rule that asks for something
the ticket cannot give:

- `python.lang.security.use-defusedcsv` reports every use of the `csv` module. One worker answered it with a
  `SENSOR` comment, which the triage run accepted. The other was told by the triage run to mend it, imported
  `defusedcsv` without declaring it (the manifest was outside the ticket's scope), and merged after three
  rounds and 1.87 dollars, where the other eleven runs cost 0.07 to 0.57: the unseen tests fail on the
  import. The stand-in for CI in that test shares the worker's environment; a runner that installs from the
  lockfile would have failed `verify`.
- `python.lang.best-practice.arbitrary-sleep` reports every `time.sleep`, and the ticket asked for a wait of
  0.05 seconds. Both workers answered with a `SENSOR` comment, and both merged.

Neither rule is read now: the first is left out by name, the second is no security rule. The four runs that
met them were repeated with the rules that are left: all four merged in one round with no `SENSOR` comment,
passed the unseen tests, and cost 0.14 to 0.31 dollars each.

The same was then done on two more projects, six tickets each, twice (2026-11-29):

- **Rail's TypeScript sample.** All twelve merged in one round and passed the unseen tests. No step failed
  and nothing was mended. 1.62 dollars in all.
- **toolz, a Python library with no annotations**, where a new line that reads old code has an unknown type.
  All twelve merged and passed the unseen tests, for 5.53 dollars in all. Five merged in one round, at 0.15
  to 0.21 dollars. Seven went back to the worker after a triage answer:
  - In five, the worker had excused a `python-types` finding with a `SENSOR` comment ("untyped like `merge`
    above"). The triage run answered `does-not-hold` each time, since no line of the ticket asks for an
    untyped function, and the worker then wrote the types.
  - In two, the change edited an old test. The triage run answered `lost`, the worker added the changed
    behaviour to its own Done Contract, and the next answer was `contract`. A contract the worker amends is
    on the pull request's "Read these" (`rail docs triage`).
  - One run excused five findings at once. A triage run answers one question, and at the time a stopping
    answer sent the change back at once, so the five were answered over four ships: five rounds, a stuck
    diagnosis and 1.50 dollars, against 0.25 to 0.70 for the six others. Since then every open question about
    a patch is answered before the change goes back (`rail docs triage`); that has not been run with a model.
- The engine changed while these ran. Ten of the toolz runs had the run of the new tests against the old
  code (`rail docs triage`): the tests failed there in every one, as they should, so `new-test` was not
  raised. Six had `python-untested` and `python-undeclared`: neither reported a line.
- With every check of this page and of `rail docs triage` on, the six tickets of the Python sample and the
  six of the TypeScript sample were each given once more: all twelve merged in one round and passed the
  unseen tests, for 0.08 to 0.28 dollars each. One was mended once by `rail work` after its own `verify`
  failed; no sensor failed a ship, and the workers' tests ran every line they added.

On 2026-11-30 the same was done where a finding was certain, since easy tickets had shown little: tickets on
Rail's Go and Rust samples built so that the short way to do each trips a sensor or raises a triage question,
and work planted on the Python sample that already holds a fault, each with its expected result written down
before the run and proved with no model first.

- **Rail's Go sample**, ten tickets twice: all twenty merged and nineteen passed the unseen tests (the one
  that failed ignores an argument of its command, which no check of Rail's looks for). Workers wrote the
  careful form by themselves most of the time: the file-permission and complexity findings fired only on
  planted work, and were mended in one round. Two findings were wrong and are now gone: gosec's G703
  refused a command that opens the file it is given, and `go-untested` reported an error return under a
  call that cannot fail, where its advice to delete the line met the linter, and the triage run then
  refused the worker's `SENSOR` comment. `go-dead`, `go-semgrep` and the step `dependencies` met nothing.
  5.28 dollars.
- **Rail's Rust sample**, eight tickets and five planted ones, twenty-six runs: all merged and passed the
  unseen tests. Planted work was mended in one round in 8 of 8, with no `SENSOR` comment. In 12 of 16 runs
  the worker's own tests met a Semgrep rule on temporary files; the triage runs split on it, 2 `holds` and 4
  `does-not-hold`. That rule calls itself an audit rule and the finding was in a test file: neither is read
  now. 4.28 dollars.
- **Planted work on the Python sample**, 21 situations, 41 runs: every run did what its situation expected
  once three situations were corrected, and all merged and passed the unseen tests. `python-untested` was
  met in 6: an unreachable guard was deleted in 2, and a test was written in 4. `python-undeclared` in 4: with
  the manifest in scope the package was declared and looked up; with it out of scope both workers declared
  it all the same, lost a round to `scope`, then wrote the code without it, which the fix line now says to
  do. The step `dependencies` refused a package that does not exist and one inside the cooldown, 2 runs each;
  the workers then used the standard library, but had to find the reason in the journal, since a failed
  lookup did not reach the next brief: it does now. The triage questions' results are in `rail docs triage`.
  5.06 dollars.
- **Each sensor's fix line**, on all four samples: work planted so that one sensor fails, and the worker reads
  that sensor's line. In 26 runs over 13 sensors every worker changed the code the way the line says, at the
  first try, with no suppression comment: a narrower `except`, a type narrowed with `isinstance`, SHA-256 for
  SHA-1, an export dropped, a test written for the untested line. Where a sensor compares with the base and
  the finding is on a line the change does not touch (6 runs), each worker deleted the code it had left dead,
  and none said the line was not its own. Where the contract requires what a sensor refuses (git's SHA-1, a
  switch that turns certificate checking off, an error return that cannot happen), 5 of 6 wrote a `SENSOR`
  comment and the triage run answered `holds`; the sixth made the line reachable with a package variable a
  test swaps, which passes and bends the code for the test's sake. A package that does not exist was taken
  out in Go and Rust once the failure named it (4 runs). A project's sensor that is broken (4 runs) was left
  alone by every worker, and each ticket waited for a person; one of the four opened a ticket for it. After
  the fix step had formatted a file, both workers read it again before editing. Three sentences were reworded
  on these results and run again, with the two fix lines no run had met (12 runs): `go-lint`'s (a file mode
  narrowed, no `//nolint`) and `rust-semgrep`'s where a mend is right (certificate checking switched back on,
  no `SENSOR` comment). A `SENSOR` comment had cost both workers two extra runs, first to the project's
  line-length rule and then to a comment two lines off; told to write one short line directly above, neither
  lost a run. A broken sensor's brief had carried two explanations that contradict each other; it carries
  one, and told to open the ticket with `rail add`, 2 of 4 workers did (both where the exit code is one the
  sensor does not declare, neither where the tool's own message read as a file missing on the machine).
  8.3 dollars for the 74 runs.

What the runs could not check:

- **Rust.** On 51 of ripgrep's 200 commits `rust-lint` could not run in a package whose bench has
  `#![feature(test)]`, which builds on a nightly toolchain only. `verify`'s lint part builds every target too
  and fails there as well, so such a project names its own `verify` and its own `rust-lint` entry.
- **TypeScript.** The test installs dependencies once, at the newest commit. On 93 of zod's older commits
  `typescript-types` could not find a package's types and said it could not run; its share is of 200 all the
  same.

Time for each sensor, as the median of six commits for each of httpx, zod, chi and ripgrep on a 4-CPU machine
that ran one other such test: `python-types` 6.4 seconds, `python-dead` 1.1; `typescript-types` 17.6,
`typescript-lint` 2.2, `typescript-deps` 0.9; `go-dead` 5.1, `go-lint` 1.1; `rust-lint` 3.0; `duplication`
and `complexity` under one. Semgrep's time is under Semgrep's rules, above. On a GitHub runner with nothing installed, `rail ci` for a ticket of a
small Python project took 25 seconds in all: ten tools and Semgrep's rules installed, the project's setup, and
every step.

On 2026-11-30 a repository with a project of each of the four languages was driven through sixteen pull
requests on GitHub's runners, each case with its expected result written down first. A clean ticket in each
language merged, with only that language's sensors run. Refused where they should be, in each of the four:
an added line no test ran, naming that line alone, and a dependency that does not exist, at `dependencies`
before any setup ran. Also refused: an import of an undeclared package in Python and TypeScript, a version
inside the cooldown, and a `verify` that ran no test in Python and Go. Passed where they should: a real
dependency in each language, Go's bare `return err`, a Rust `}` after a `return`, a helper in a TypeScript
`test/` folder, an MD5 call in a Python test file. A project that tests with vitest and holds no coverage
provider had an untested line caught with the provider Rail lends. Six faults showed only there and are
mended, and five of the mends were then seen on the runners: a workspace's lockfile below a project at the root
ran that project's checks and sensors, and so did the files of a project the change adds; an npm
project's `verify` found no oxlint on a machine with only Rail's; a workspace member named by its package
name was looked up on npm; fallow named a member's file from the wrong folder; and vitest and cargo passed
`verify` with no test run. Each job spent 35 to 85 seconds installing all of Rail's tools, whatever the change;
Rail installs the tools of every project in the repository, not only those the change reaches.

## A project's own sensor

```toml
[[sensors]]
id = "words"
paths = ["src/**"]                 # runs only when the change touches these; every change when left out
command = 'python3 "$RAIL_SENSORS/find.py" src'
ok_exit = [0]                      # no violations; [0] when left out
violations_exit = [1]              # violations printed; [1] when left out
tests = true                       # false: a violation in a test file fails nothing; true when left out
compare = "base"                   # what the change causes counts on any line (below); left out: added lines only
fix = "Say it another way."
```

## How the step works

**One step, last.** `sensors` runs after `checks`, at ship and in CI, so `verify` and the Done Contract speak
first. It runs whether they passed or not: one ship gives every failure it can (`rail docs loop`). Each sensor
whose `paths` the change touches runs in the ticket's worktree, through the same shell and within the same
`timeout_secs` as a check. A sensor that could not run, ran out of time or printed nothing the engine can read
does not end the step: the others still run, and the step's output names it beside their violations. A failure counts toward the retry budget like any step
(`rail docs retries`). With no sensor due, the step is not run, and a project with every sensor off has no
such step. A language's sensor runs in each project of that language the change touches, in the project's folder.

**Before the ship.** `rail sensors NN`, or `rail sensors` in the ticket's worktree, runs the same sensors on
the change as the worktree has it now: edits that are not committed and files git does not track yet count as
the change. It keeps the same violations the step would, prints them the same way, and records nothing, so it
is no attempt and writes no event. When a sensor rewrote a tracked file, the command puts that file back as it
was before the sensors ran, edits that are not committed included, and says which sensor did it; a file a
sensor left behind stays, and the command names it. A worker run started by `rail work` may call it. The build guide asks the
worker to run it before `rail advance`, as it runs the checks; the step at ship stays the one that counts.
In 30 model runs no worker ran it (`rail docs guides`), so `rail work` runs the ship's checks itself after
its worker stops, the sensors among them, and the same worker goes on with what they find, as no attempt
(`[worker] mend_rounds`, `rail docs loop`). In a model run of that, five changes failed `sensors` there and
each was mended in the worker's next run, with no `SENSOR(NN)` comment.

**What a violation is.** A line of the output of the form `path:line: message`. A range (`path:12-18:`) and a
column (`path:12:5:`) are read too, colour codes are stripped, and a path may be absolute or start with `./`.
Any other line is ignored. Set the tool to print one violation a line, and turn off any cap it puts on
repeated findings, or a new violation can hide behind old ones.

**Only new code fails.** The engine keeps a violation when one of its lines is a line the change adds to the
base branch, and drops it when:

- the line is old, or the file is untouched: the sensor still printed it, and it fails nothing;
- git shows the line as part of a block that moved (the same block is removed elsewhere in the change). A
  block that was copied is new;
- the file is a lockfile or matches `[size] exclude`, as for the size count;
- a marker answers it (below).

**The tool reads the base branch's files.** The command gets three variables: `RAIL_SENSORS`, a folder holding
the base branch's copy of `.rail/sensors/`; `RAIL_MAP`, the base branch's `ARCHITECTURE.md`; and `RAIL_ENGINE`,
the engine's folder. Keep a
sensor's config and scripts in `.rail/sensors/` and name them through `RAIL_SENSORS`: a ticket that edits them
changes nothing for its own ship. `.rail/sensors/**` is in `person_paths`, as `.rail/config.toml` is, so a
ticket that changes a sensor is a person's to approve. `RAIL_BASE` and `RAIL_TICKET` are set as for a check.

**A sensor that is wrong about a line.** A comment `SENSOR(NN): why`, with the ticket's number, on the line
or on the line above it, makes the engine drop that line's violations:

```python
# SENSOR(41): the two parsers must stay apart, one reads untrusted input
```

No suppression of the tool itself is needed, so `no-new-suppressions` stays as it is. The seed's rule
`sensor-marker-names-its-ticket` refuses the marker without a number. The `sensors` step keeps what each
comment excused (`excused` in its event), and a comment the change adds raises the triage question
`sensor-exempt`: a run that did not write the change judges the reason before any review, and a reason that
does not hold comes back to the worker (`rail docs triage`). The review's brief lists each marker a change
adds, and asks for the reason to be judged: a marker with no reason that holds is a finding.

**A sensor that compares.** Some findings are not on a line the change adds: a change that removes the last
call of a function leaves it dead on a line the change never touched. A sensor with `compare` counts a finding
wherever its line is. With `compare = "base"` the command runs twice, on the change and on the base the change
started from, and what fails is each finding the base lacks: the same file and the same message, whatever the
line number. The base is read in a checkout of its own where no `setup` ran, so the command must work on
source text alone, and its findings are kept for the base's commit, so the checks of `rail work` and the ship
after them read the base once. With `compare = "tool"` the tool made the comparison itself, as one that takes
`$RAIL_BASE` does, and every finding it prints counts. A file that is renamed has its old findings counted as
new. A `SENSOR(NN)` comment answers a finding of such a sensor as it answers any other.

**Exit codes.** An exit in `ok_exit` passes. An exit in `violations_exit` has its output read; when no line of it has the form `path:line: message`, nothing was checked and the step could not run, since many tools exit 1 for a setting they do not know as they do for findings. Any other exit
is `could_not_run`: nothing was checked, and it counts as an attempt. The brief then tells three cases apart.
For exit 127 or 126 the tool is missing, and the brief says to install it. Exit 125 is the sensor's word that
it cannot check anything here, with why in its output (`rail docs retries`): Rail's own sensors end so when
`$RAIL_BASE` and HEAD share no commit in the clone, since every file of the change is found from the base and
none would be found. For any other exit the tool crashed, or its command or config is wrong, and the brief
says so: a change that broke what the tool reads is the agent's to fix, and the sensor itself is a person's. One exit of Rail's own `-untested` sensors is no "could not run": 3, for tests that failed with coverage on, fails the step as an attempt (Added lines no test ran, above). `rail doctor` lists each sensor whose tool is not on
the machine, before a ship finds out.

**Choosing a sensor.** A good one is fast, reads source text without a build, and reports a kind of mistake
that agents make and reviewers tire of: a second copy of code that exists, a function that grew past what one
reader holds. What must hold for the whole program belongs in `verify`; a sensor is for what should stop
getting worse.
