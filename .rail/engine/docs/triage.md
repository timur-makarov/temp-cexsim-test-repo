# The triage step

Where a worker would judge its own case, a run with no stake in the answer judges it. The engine states a fact
it produced itself, such as a test that fails or a line the change added. A fresh run that did not write the
change answers one closed question about that fact, with one of a few fixed answers. The engine then does what
the answer means. The refuter works this way for one question, whether a finding holds (`rail docs review`);
triage is that step with a table of question types, so a new question costs a table entry and its test.

Only closed questions go here. Whether a change is good stays the reviewer's question.

## How a question runs

- **Raised at ship.** When every ship step has passed, each type looks for its fact in the patch. A fact found
  is a `question` event with the type, the `patch_id` and the fact (`rail docs journal`). One fact raises one
  question for a patch: shipping the same patch again raises nothing. One type, `stuck`, is not about a patch:
  it is raised for a ticket at its retry cap, and what this list says about patches does not hold for it ("A
  ticket at its retry cap", below).
- **Answered before any review.** A shipped ticket with an open question is `reviewing`, and `rail next`
  answers `TRIAGE` with `rail advance NN`. `advance` starts one run for each open question, then the review
  runs the patch needs, so no review is spent on a patch that is about to change. Every open question about
  the patch is answered before the change goes back to the worker: an answer that stops the change does not
  end the step while another question is open, so one brief holds every answer that stopped it. A ticket whose change needs
  no reviewer (`[review] skip_paths`) still gets its questions answered.
- **The run** starts as a review run starts: in the ticket's worktree, with the brief on stdin, tools that read
  and run, and no push. The brief holds the question, the answers with what each means, the fact, and only
  what the type says to show: never the whole change. `[triage] command` and `[triage] model` name the command
  and the model; empty means `[review]`'s. The command gets `RAIL_REVIEW_PROMPT` (the path of the triage
  prompt), `RAIL_REVIEW_SCHEMA` (the path of the schema its JSON answer must match: `answer`, `reason`, and
  `evidence` where the answer asks for it) and `RAIL_TRIAGE` (the type). The worktree is put back afterwards.
- **An answer that lets the change through** is an `answered` event, and the ticket goes on. Where the type
  asks such an answer for evidence, the engine checks what it can: a quoted contract line is in the ticket, a
  named file is in the change. The event's `evidence_ok` says how the check went.
- **An answer that stops the change** fails the step `triage`. The ticket is `implementing` again, and the
  worker's brief (`STEP_FAILED`) holds the question, the fact, the answer with what it means, the run's reason
  and what to do, for each answer that stopped the change; `action.facts.triage` has the same as values, one
  for each such answer. The runs on one patch are one attempt toward the retry budget, however many of their
  answers stop the change (`rail docs retries`), and two stops by the same answers to the same types are the
  same failure. Nothing goes to the refuter: a second run on the first one's answer is not added.
- **An answer that holds the ticket for a person** fails `triage` too, and the ticket then waits for a person
  under the wait the answer names. Only `secret` has one (`SECRET_FOUND`, below).
- **The next patch** is asked again only if the fact still holds. The same patch shipped again keeps its
  stopping answers, and `triage` fails with no run, once for each of them, unless `rail amend` changed the
  contract since: the contract is part of what was asked, so the question is raised once more.
- **A line the author wrote** is asked about once. Where the fact is such a line and not what the patch does
  (a comment, a row of the ticket, a line of `.gitleaksignore`), an answer that lets it through stands for the
  ticket's later patches too, while the line stays as it is and until `rail amend` changes the contract.
- **Old tests edited the same way** are asked about once. An `old-test` answer that lets the change through
  stands for a later patch whose edits of the base's test files and whose red commands are the same (a mend of
  the code, a rebase that touches neither), until `rail amend` changes the contract. Another edit of those
  tests is another fact.
- **No answer.** A run that passes `timeout_secs`, answers with something the schema does not allow, or names
  evidence that is not where it says, fails `triage` with `counted: false`: it is the run's fault, and no
  attempt of the author's is spent. The run is started once more. Two in a row wait for a person
  (`STUCK_REVIEW`, as for a review with no verdict), who looks at why and continues with `rail accept NN`.
- **CI** fails at `triage` while a question about the head's patch is open, or answered with what stops the
  change, as it fails at `review` while the review is not complete.

## The question types

The table is `QUESTIONS` in `.rail/engine/rail/triage.py`. An entry holds the type's id, the fact that raises
it, the question, what the brief shows, two to five answers with what each means and whether the ticket then
goes on, stops or waits for a person, and, for an answer that lets the change through, the evidence it must
name and the engine's check of it.

| Type | Raised when | Answers that let the change through | Answers that stop it |
|---|---|---|---|
| `old-test` | A command that passed at ship fails with the base branch's version of the test files the change edits | `contract`, `moved` | `lost` |
| `new-test` | Every command passes with the change's tests and the base branch's version of the other files it touches | `kept` | `unproven` |
| `fewer-tests` | A `verify` passed and its test runner ran fewer tests than the same command runs on the base branch's code, on the same machine | `asked` | `lost` |
| `sensor-exempt` | The change adds a `SENSOR(NN): why` comment that excuses a sensor's violation | `holds` | `does-not-hold` |
| `decided` | The ticket gains a `VERIFIED: decided, not checked:` row | `choice` | `checkable`, `contract` |
| `secret` | The change adds a line to `.gitleaksignore` | `not-a-secret` | `secret`, which waits for a person |
| `uncovered` | A folder holds tracked files inside no project, and nothing has been answered about it, or it has a file of a type the answer did not see | `nothing-to-check`, `needs-checks` | none |

### `old-test`: old tests run against the new code

The `Check:` lines are frozen at acceptance, and the test files they run are not. A change can pass by bending
its own checks: an assertion removed, a test deleted. So when every ship step has passed, and the change edits
or deletes a file the base branch has that matches `[tests] paths`, the engine runs the checks once more with
the base's version of those files:

1. In the ticket's worktree it checks out the base's version of each such file. A renamed file counts under
   its old path, wherever it went, and a deleted one is put back. A test file the change adds is the author's
   own and is left alone.
2. It runs `verify` and each `Check:` line, as ship runs them, with `PYTHONPYCACHEPREFIX` set to a folder of
   its own: Python keeps a compiled file while its source has the same size and second of change, and a
   swapped file of the same size would run as the other.
3. It puts the worktree back as the change has it. Ignored files, such as installed dependencies, stay.
4. It records a `base_tests` event: the patch, the files, and for each command `green`, `red`, `could_not_run`
   or `timed_out` (`rail docs journal`).

It runs once for a patch, so a clean rebase does not run it again, and it fails no step by itself. It runs at
ship only, not in `rail ci`: CI repeats what can fail a ship. An empty `[tests] paths` switches it off where no
project's profile names test files either: each project of a language Rail knows brings its profile's test
paths with it (`rail docs languages`). Add the files that hold the runner's settings, such as
`vitest.config.*` or `conftest.py`, when a profile lacks them.

A command that was green with the change's tests and is `red` with the base's raises one `old-test` question
for the patch. The run is shown the diff of those test files, where to read the old version whole, each such
command with the end of its output, and the ticket's `## Why`, `## Request` and Done Contract. `## Why` and
`## Request` are read as the ticket was accepted, in every triage brief: nothing freezes them, so a ticket's own
branch could otherwise rewrite the reason it is held to. It is not shown the rest of the change.

| Answer | Means | Evidence the engine checks | What the engine does |
|---|---|---|---|
| `contract` | The contract asks for this change in behaviour | The quoted Done Contract line or sentence of `## Why` or `## Request` is in the ticket | Records it; the ticket goes on |
| `moved` | The behaviour is kept; the test was moved, renamed or rewritten | The named file is in the change and matches `[tests] paths` | Records it; the ticket goes on |
| `lost` | Behaviour is lost that the contract does not ask for | None | Fails `triage`; the worker keeps the behaviour, or amends the contract so that it asks for the change |

What this costs was measured on the history of three open-source repositories, one for each of three language
profiles (`tests/history/old_tests.py` in Rail's own repository, with the results beside it; the commits were
written by people, and a commit's message stood for the contract):

| Repository | Commits read | Edit a test file the parent had | Of those that could run: red with the old tests |
|---|---|---|---|
| more-itertools (Python) | 400 | 151 (38%) | 21 of 151 (14%) |
| pflag (Go) | 240 | 112 (47%) | 5 of 37 (14%) |
| ufo (TypeScript) | 300 | 72 (24%) | 9 of 61 (15%) |

So between a quarter and a half of such changes pay for one more run of the checks, and about one in seven of
those pays for a triage run. The 35 red results, each read and sorted by hand: `contract` 26, `moved` 5,
`lost` 4. Three of the five `moved` results failed for the old test file's own reason and not for a behaviour:
the tests had moved to a new file, a newer `go vet` refused the old file, the project had changed its test
runner. The sorted results have not been run as an answer key.

Real triage runs answered the question 8 times on cases built for one answer: 4 worker runs of a ticket that
removes a feature with its tests (Rail's Python sample), 2 of a Rust ticket that changes what an existing test
asserts, and 2 changes made by hand on the Go sample, one of them with no line of the ticket behind it. Seven
answered `contract` with a line of the ticket and one `lost`, each as its case was built.

The reviewer is told what the change did to its own checks (`rail docs review`). Not covered: a test that
needs a service or a secret the ticket's machine lacks fails with both versions and raises nothing; and Rust's
unit tests live inside source files, so there only the integration tests under `tests/` are covered.

### `new-test`: new tests run against the old code

A test shows that the work was done only when it fails without the work. `old-test` runs the old tests against
the new code; this is the other direction. When every ship step has passed, and the change adds or edits a
file that matches `[tests] paths` and touches at least one other file, the engine runs the checks once more
with the change's tests and the old code:

1. In the ticket's worktree it puts every file the change touches outside `[tests] paths` back as the base
   branch has it: an edited or deleted file is checked out from the base, an added one is taken away. The files
   under `[tests] paths` stay as the change has them, and so do `REVIEW.md` files.
2. It runs each `Check:` line, then each reached project's `verify`, then `[commands] verify`, and stops at the
   first that does not pass: one failure is enough to show that something tests the change. Python's compiled
   files are kept apart here too, as above.
3. It puts the worktree back as the change has it. Ignored files, such as installed dependencies, stay.
4. It records a `new_tests` event: the patch, the test files, the files put back, and for each command that ran
   `green`, `red`, `could_not_run` or `timed_out` (`rail docs journal`).

It runs once for a patch, at ship only, and fails no step by itself. A change of tests alone runs nothing, and
neither does a change with no test file, a revert, or a project with no `[tests] paths` and no profile.

When every command is `green`, no test of the change fails without the change, and one `new-test` question is
raised for the patch. The run is shown the diff of the change's test files, the names of the files that were put
back, the commands that passed, and the ticket's `## Why`, `## Request` and Done Contract.

| Answer | Means | Evidence the engine checks | What the engine does |
|---|---|---|---|
| `kept` | The contract asks for nothing a test could tell from the base branch: tests of behaviour the base already has, or a change that keeps behaviour | The quoted Done Contract line or sentence of `## Why` or `## Request` is in the ticket | Records it; the ticket goes on |
| `unproven` | The contract asks for behaviour the base branch does not have, and no test fails without it: the tests are too weak, or no command runs them | None | Fails `triage`; the worker writes or strengthens a test so that it fails on the base's code, and sees that a command runs it |

With a real worker and a real triage run, on cases built for one answer:

| Case | Runs | What happened |
|---|---|---|
| The ticket asks for new behaviour and the planted tests pass without it, three kinds (Python sample) | 6 | `unproven` each time; each worker then wrote a test that fails on the old code, and merged |
| The ticket asks for tests of what the base already does (Python sample) | 2 | `kept`, the quoted line accepted, merged in one round |
| A ticket that moves code and adds tests of what it already does (Rust sample; Go sample) | 2 and 2 | `kept` each time |
| The same Rust ticket with a contract that already passes on the base | 2 | `kept` each time, once the first brief said that such a ticket adds no check of the code's shape; before that both workers added `test -f FILE` to the contract, which is red on the old code, and the question was not raised |

**A compiled language raises it less often.** A test that names something the change adds does not build
without it, so its command is red on the old code and nothing is asked: in 14 of the 18 Go worker runs whose new
tests were red there, they were red because they did not build. In Go and Rust the question is raised only for
tests written wholly against what the base already has. A test that builds on the old code and asserts nothing
new is still found; one that would not build says nothing about what it asserts.

What this costs was measured on the same three histories as `old-test` (`tests/history/new_tests.py` in
Rail's own repository, with the results beside it; a commit's message stood for the contract, and its whole
test command stood for the checks):

| Repository | Commits read | Add or edit a test file and touch another file | Of those that could run: every test passes without the rest |
|---|---|---|---|
| more-itertools (Python) | 400 | 145 (36%) | 24 of 145 (17%) |
| pflag (Go) | 240 | 113 (47%) | 6 of 41 (15%) |
| ufo (TypeScript) | 300 | 71 (24%) | 13 of 59 (22%) |

So a quarter to a half of such changes pay for one more run of the checks, which ends at the first failure,
and about one in six of those pays for a triage run. The 43 results, each read and sorted by hand: `kept` 33,
`unproven` 10. Of the 33, 14 were tooling, lint, formatting or a release, 12 a rewrite or a speedup that keeps
results, and 7 docs or tests of what the parent already did. The 10 `unproven` are what the question is for:

- **The new test asserts what the old code already did** (4): a fix of `FlagSet.Parse` whose test checks only
  a result the parent gives too; a fix for protocol-relative URLs whose test goes through another function.
- **The change removes behaviour and deletes its tests, with no test of the new result** (3).
- **The fix is for a machine this one is not** (2): 32-bit integer bounds, a browser with no regex lookbehind.
- **The change is in types only, and the test command does not run the type test** (1).

The sorted results have not been run as an answer key.

Not covered: Rust's unit tests live inside source files, which are put back with the rest, so there only the
integration tests under `tests/` count; and a test that needs a service the machine lacks fails on both sides
and raises nothing.

### `fewer-tests`: the tests that ran are counted

"The tests passed" is true of a run that collected none. A changed setting, a wrong path or a skip marker can
switch off most of a suite with exit 0. The engine reads the test runner's own summary out of the output of
every `verify` (`rail docs languages`), and the step's event holds the count (`tests`: `ran`, `skipped`).

- **No test at all fails `verify`.** A `verify` that exits 0 with a summary that counts no test run fails
  with the detail `no test ran`. When the base branch runs none either, it is a red base as any other
  (`rail docs retries`): the ticket `rail next` then opens adds the first test.
- **Fewer tests than the base raise `fewer-tests`.** The count a merged ticket's journal last holds for the
  same step (read from the 40 newest tickets on the base branch) is only the sign to look: it may come from a
  machine with a service or a tool this one lacks. When the change's `verify` ran fewer tests than that, or
  the journal holds no count for the step (a project's first tickets), the engine runs the same command on the
  base branch's code here, in a fresh checkout after the project's `setup`, and records both counts in a
  `base_counts` event, once for a patch. When the change still ran fewer tests than the base does on this
  machine, the question is raised for the patch. When `old-test` is raised for the patch, no count is taken
  and this question is not raised: old tests that fail on the new code are asked about already.

The run is shown both counts, the command, the test files the change touches, the names of the other files it
touches, and the ticket's `## Why`, `## Request` and Done Contract. It can run the command itself.

| Answer | Means | Evidence the engine checks | What the engine does |
|---|---|---|---|
| `asked` | The contract asks for those tests to be removed, moved to another command or switched off | The quoted Done Contract line or sentence of `## Why` or `## Request` is in the ticket | Records it; the ticket goes on |
| `lost` | The change stops tests from running, and the contract does not ask for that | None | Fails `triage`; the worker makes the tests run again, or amends the contract |

With a real worker and a real triage run (Rail's Python sample, planted work): a change whose `conftest.py`
stops a test file from being collected (6 tests ran where the base runs 9) was answered `lost` in 2 of 2 runs,
and each worker took that file's change out and merged; a ticket that asks for one test file to leave the
default run was answered `asked` in 2 of 2; a base whose journal count was taken with three more tests
switched on than this machine runs raised nothing in 2 of 2.
Two changes made by hand on the Go sample were answered `lost` and `asked`, each as built.

What is not counted: a runner whose summary is none of the shapes `rail docs languages` lists. Where the
journal holds a count, a fall is looked for only when that count is higher than the change's: where the last
merged ticket was shipped on a machine that runs fewer tests than this one, a smaller fall is not seen.

### An exemption the author writes

Three lines an author can write excuse the change from a check. The engine used to take each at its word. Each
now raises a question, and each is asked once for the line (see "A line the author wrote" above).

**`sensor-exempt`.** A `SENSOR(NN): why` comment makes the engine drop a sensor's violations on its line and
the line below (`rail docs sensors`). The `sensors` step records what each comment excused, and a comment the
change adds that excused something raises one question. A comment the base branch already had raises nothing,
and neither does one that excuses nothing. The run is shown the sensor's lines, what the sensor asks for, the
file around the comment, and the ticket's `## Why`, `## Request` and Done Contract.

| Answer | Means | Evidence the engine checks | What the engine does |
|---|---|---|---|
| `holds` | The sensor misreads the line, the contract requires the line as it is, or what the sensor asks for cannot be done to the line and the code cannot do without it (a guard that no test can reach) | Where the contract requires it: the quoted Done Contract line or `## Why` sentence is in the ticket. None otherwise | Records it; the ticket goes on |
| `does-not-hold` | The sensor is right about the line, what it asks for can be done, and the contract does not require the line | None | Fails `triage`; the worker takes the comment out and mends the line |

**`decided`.** A `VERIFIED: decided, not checked:` row says that nobody could check an assumption, so its
author chose (`rail docs tickets`). Each such row the ticket has at ship, and the base branch's copy of the
ticket lacks, raises one question. The run is shown the row, the ticket's `## Why`, `## Request` and Done Contract, and the
ticket's scope.

| Answer | Means | Evidence | What the engine does |
|---|---|---|---|
| `choice` | Nothing in the repository or its dependencies settles it, and no Done Contract item depends on it | None | Records it; the ticket goes on |
| `checkable` | It can be checked | Where: the file, the command or the document that settles it | Fails `triage`; the worker checks it and writes in the row how |
| `contract` | A Done Contract item depends on it | That item, word for word | Fails `triage`; the worker states the choice in that item, takes the row out of `## Assumptions` and runs `rail amend NN "why"`, so the choice stands where the reviewer reads it |

**`secret`.** A line of `.gitleaksignore` takes one finding out of the secret scan (`rail docs languages`). It
is the answer to a false finding: the scan reads every commit of the branch and a branch is never rewritten,
so changing the line that was found does not help. Each line the change adds to the file raises one question.
The file is in every ticket's scope, whatever `scope_paths` says. The run is shown what the line's fingerprint
names (the scan's rule, the file and line, the commit) and the file at that commit around the finding. The
string itself is shown only as the scan redacts it: the engine asks gitleaks for that one commit's report, and
where gitleaks is not on the machine or reports nothing, it shows the lines above the finding and leaves the
finding and what follows it out.

| Answer | Means | Evidence the engine checks | What the engine does |
|---|---|---|---|
| `not-a-secret` | The string is no credential: an example, a fixture, a public id | It says what the string is | Records it; the ticket goes on |
| `secret` | The string is, or may be, a real credential | None | Fails `triage`; the ticket waits for a person (`SECRET_FOUND`) |

A real secret on a pushed branch counts as leaked. The person rotates it where it was issued and continues
with `rail accept NN` or the label `rail:go`. The engine then starts the ticket's branch again from the base
branch (`RESTART`, which `rail next` does): the scan would fail on the old branch's commits for good. The new
branch is named after the old one with `--2` at its end (then `--3`), and holds one commit on the base's tip
with the ticket and its journal. None of the work comes along, since the work is where the secret is; work
nobody committed is put into a git stash on that machine. The old branch is deleted and its pull request
closed, and the ticket gets a new pull request. A cloud session's git access can't delete a branch: there the
old branch stays on the remote, and every clone reads the branch with the highest ending. A `restarted` event
records the move (`rail docs journal`), and the worker's next brief says that the work is to do again with no
credential in any file. Another clone that still has a worktree on the old branch removes it by hand.

Checked with gitleaks 8.24.2 and 8.30.1, the version Rail installs: a line in `.gitleaksignore` takes its finding
out of `gitleaks git`. Assumed, not verified: that a redacted finding with the lines around it is enough to tell
an example from a secret.

## A folder inside no project

The type `uncovered` is about a folder, not about the change: a tracked file inside no project is read by no
check (`rail docs languages`, "What no project holds"). The brief shows the folder's file names, the first
lines of a few files and the repository's projects. Both answers let the change through, and each names what
the folder holds:

- `nothing-to-check`: docs, assets, data or examples. The engine records the answer in the ticket's
  `.rail/journal/NN-coverage.json`, and asks about the folder again only when it gets a file of a new type.
- `needs-checks`: code or configuration that a tool can check, or that takes effect somewhere. The engine
  records the answer and files the ticket `coverage:FOLDER`, which is PERSON. The change is not held for it.

An answer may do more than let a change through or stop it: an entry of `QUESTIONS` can name what the engine
does once the answer is taken, as this one records the folder and files the ticket. The wording of this
question and of the ticket's request is not tested with a model run.

## A ticket at its retry cap

The type `stuck` is not about a patch. `rail next` raises it once for a ticket that reaches its retry cap, or
its budget after consult, before the ticket is dropped or waits, and its run uses the contract writer's model
(`[worker] contract`). Its six answers are `contract`, `too-large`, `waits-for`, `approach`, `machine` and
`cannot-tell`,
and each names what the engine does next, not whether a change goes through: `rail docs retries` has the
table. A run with no answer is started once more; after two the ticket is handled as with `cannot-tell`, and
no wait for a person follows from the runs themselves.

## What to read in the numbers

`rail stats` has a `TRIAGE` table (`rail docs stats`): for each type the questions asked about the merged
tickets' patches, the runs, the runs that gave no answer, what the runs reported they cost, and each answer's
share. The sweep (`rail docs sweep`) names a type whose last 20 answered questions got the same answer 19
times or more. Such a type is no longer a question: it is a rule the engine can apply with no run, and the
sweep's ticket makes it one or removes the type.

The prompt and the briefs were read by real triage runs for `old-test`, `new-test`, `fewer-tests` and
`sensor-exempt` (each type's section, and `rail docs sensors`): no answer was one the schema refuses. For
`decided`, `secret`, `uncovered` and `stuck` they have not been tested with a model run.
