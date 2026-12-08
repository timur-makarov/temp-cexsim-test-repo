# The loop

Rail keeps an agent on a railroad: the engine says what is legal next and what counts as done, and the
agent writes the code.

```text
rail next --json -> do action.brief -> rail advance --json -> repeat
```

- `owner` says who acts: `agent`, `person` or `none`. When it isn't `agent`, tell the person what is
  needed, then take the next ticket or stop.
- `action.kind` is `agent_task` (do the brief), `script` (run `action.command`), `person_wait` (a person
  acts; the brief says what) or `rest` (nothing to do).
- `action.model` and `action.effort` name the model and effort for an `agent_task` that is a ticket's work,
  from `[worker] ladder` (`person_ladder` for a PERSON ticket). The rung is the number of failed attempts at
  the step the ticket is failing, 0 when there are none, capped at the last rung; a person's act starts it
  again at 0. Writing a ticket's contract (`TICKET_LINT`), filing a sweep's tickets (`SWEEP_TICKETS`),
  deciding on a dropped `after` (`AFTER_DROPPED`) and what the diagnosis of a stuck ticket asks of its contract
  (`STUCK_CONTRACT`, `STUCK_SPLIT`) name `[worker] contract` instead, when it is set.
  With an empty ladder neither is there. A session a person is driving does the brief itself and
  may ignore them. An unattended runner, a cloud session a scheduled task starts, starts one subagent on
  that model and effort, gives it the brief word for word and the `cwd`, and runs `rail advance` itself when
  the subagent returns (`rail docs cloud`). `rail work NN` has the engine start that worker itself, as it
  starts the reviewer, and record what the run cost (below).
- `reason.code` names the situation, and `reason.message` says it in a sentence on a refusal. The codes an
  agent meets most: `IMPLEMENT` (do the ticket's work), `REVERT_SHIP` and `REVERT` (a revert ticket: the reverse is
  in the worktree and only the ship is left, or it has to be undone by hand; `rail docs tickets`), `VERIFY_ASSUMPTIONS` (open `ASSUMED:` rows),
  `TICKET_LINT` (fix the ticket), `STEP_FAILED` (a ship step failed; the output is in the brief),
  `ANSWER_FINDINGS`, `TRIAGE` (a question the engine raised about the shipped patch is answered first: run
  `rail advance`; `rail docs triage`), `REBASING` and `CONFLICT`, `SPLIT`, `RED_BASE` (the base branch fails `verify`),
  `ASK_COVERAGE` (a ticket the engine filed to ask about folders inside no project: run `rail advance NN`; `rail docs languages`),
  `WAITING_AFTER` and `SCOPE_OVERLAP` (another ticket goes first), `AFTER_DROPPED` (decide
  whether it stands without the dropped one), `DIAGNOSE` (a ticket at the retry cap gets one diagnosis first: run `rail next --ticket NN`),
  `STUCK_CONTRACT` and `STUCK_SPLIT` (the diagnosis asks the contract writer to amend the contract, or to split
  the ticket), `STUCK` (an AUTO ticket at the retry cap whose diagnosis names nothing to do: `rail next` drops
  it; `rail docs retries`),
  `DROP_PENDING`, `CI_WAIT`, `GITHUB_LIMIT` (GitHub's rate limit is used up: sleep as the script says, or come
  back at the time the brief names), `NO_WORK`. A person's turn is `MERGE_BY_PERSON`, the one
  act a PERSON ticket takes; `APPROVE_CONTRACT` and `APPROVE_AMEND`, only for a kind the project names in
  `approve_contract` (`rail docs kinds`); on a PERSON ticket `RETRY_CAP` (the retry budget or the cap);
  `STUCK_REVIEW`, `HOLD` or `MERGE_FAILED`; `SECRET_FOUND` (a triage run judged that the
  branch's commits hold a real secret, and a person rotates it: `rail docs triage`); and `BUDGET` (the ticket's runs cost more than
  `[worker] ticket_usd` since a person last acted); and `TOOL_MISSING` (a declared tool's credential isn't set on
  this machine, so no ticket is claimed there: `rail docs tools`) and `TOOL_DOWN` (a step failed twice in a row for
  the machine's own reason, a program that can't start or a declared tool out of reach: `rail docs retries`). `STOPPED` is a person's brake: an issue labelled `rail:stop`
  is open, and nothing is done on the ticket, or on any ticket, until it is closed (`rail docs cloud`); it comes
  before every other answer for a ticket that isn't merged or dropped. `BUDGET_DAY` is a rest that lifts by itself: the runs of the
  last 24 hours cost more than `[worker] daily_usd` (`rail docs retries`). Act on `owner` and `action`; the
  code is for logs and for telling two briefs apart.
- `guide` names the page `[guides]` gives for the brief's situation, such as the start of a ticket or a
  failure that repeats; the brief then ends with that page's text, or the sections the key names (`rail docs
  guides`). It is a hint, and part of the brief, so a subagent that gets the brief word for word gets the
  guide too.
- `action.facts` holds the values the brief is made of, so a host or a test reads a fact where it would have
  parsed a sentence. Every `agent_task` and `person_wait` that `rail next` answers has it, and so has the same
  answer when `rail advance` gives it; an answer a verb writes about its own failure, such as the output of
  the step that just failed, has the brief alone. An answer about one ticket has `ticket`, `title`, `branch`
  and `ticket_file`. The other keys go by code: `IMPLEMENT` has `why`, `decided`, `done_contract` (its `text`
  and the command of each `Check:` line), `scope_paths`, `out_of_scope`, `size` (`count`, `cap`),
  `migration`, `base_green`, `tools`, `tried`, `history`, `save_note`, `findings` and `person_note`;
  `STEP_FAILED` has `failures` (one for each failed step of the last ship: `step`, `status`, `detail`,
  `signature`, `output`), `advice` and `findings`, and `triage` (one for each answer) when triage answers
  stopped the change;
  `ANSWER_FINDINGS` has `findings`, each with its id, severity, file, line, claim, check and evidence as the
  journal holds them; `REBASING` and `CONFLICT` have `conflicted`, the files git names. A person's wait has
  `wait`: its `kind` (`approval` of something a revert doesn't undo or of money, `grant` of something the
  machine lacks, `hold` for a person's own brake) and each way to answer it that works here, by name:
  `accept` (the command), `label` (`rail:go`, when the pull request is open), `drop`, `answer`, `amend`,
  `merge`, `issue`, or `set` (the names to set on the machine). `guide` and `consult` hold the text a brief
  ends with, and `adopted` the branch a brief of `rail adopt` opens with. The brief is written from the facts
  alone, in the same words as before, so a worker reads what it read.
- `.rail/engine/answer-v1.json` says what an answer may hold: the shape every answer has, the shape of a
  refusal with every code of one, and under `codes` every `reason.code` with the owners and kinds of action it
  may have and the keys of its `facts`. The parts that describe values are JSON Schema. A change that adds a
  code, a kind of wait or a fact adds it to this file: the test suite checks every answer it reads against
  the file, and fails on a code or a fact key the file does not name.
- `steps` lists what the command ran: `ran` with `pass` or `fail`, `could_not_run` with `fail` (the shell
  couldn't start the command: it isn't on the machine, or isn't executable), `not_run`, or `unavailable`. A
  skipped step never looks like a pass, and a step that couldn't start never looks like a check that ran.
- `note` is on `rail add`'s answer only, and the text form prints it last: a session that filed a person's
  request stops there and tells them the ticket number, since another session builds it.
- Exit codes: 0 when the command worked, 2 for a usage error, 3 when a step failed.

## What next does

`next` makes some moves itself: it accepts an AUTO ticket, claims a ticket, makes
its worktree in `.claude/worktrees/NN`, copies the files `.worktreeinclude` lists, and runs `setup` there:
each project's that the ticket's scope reaches, as a step `setup:NAME`, then `[commands] setup` (`rail docs
languages`).
It prefers this session's own tickets; then tickets no session holds (a shipped ticket, which any session
may move through CI and the merge, and work an ended session left); then new work in ID order. Within
each of these, a ticket a person marked to go first comes before the others (`rail docs tickets`). A ticket
another session is implementing or reviewing is left alone while it keeps moving. After
`[claim] stale_minutes` (30) with no journal event, the next `rail next` resumes it, and
`rail next --ticket NN` takes it over at once. A ticket that waited for a person goes on with whoever
reads the answer: the session that sees your `rail:go`, or the one you tell `accept NN`, takes it over at
once, because the session that claimed it rested at the wait. A session whose ticket was taken over is told
to stop work on it.

**The checks run once on the base.** At a ticket's first claim, once setup has passed, `next` runs each
`Check:` line of the Done Contract once in the new worktree, which still holds the base branch, the same way
ship runs it. It records each result in a `base_checks` event: `red`, `green`, `could_not_run` or `timed_out`.
Then it resets the worktree to what it was, because a check may write files. A check that is already green on
the base can't show that the work was done, and `rail stats` counts how often every check was. When every check
was green, the IMPLEMENT brief says so and asks for a `Check:` line that fails now, added with `rail amend`
(`rail docs contract`); it stops saying so once the contract's checks differ from the ones run on the base. A new
test in a file an old check already runs does not count: the contract stays the same. The reviewer is told as
well (`rail docs review`). This is never
a gate: the result fails nothing, spends no attempt, and changes neither the ticket's state nor its owner, and
a failure inside it doesn't stop `next`. It runs once per ticket: not on a resume, not on a takeover, and not
for a ticket with no `Check:` line yet. `[commands] base_checks = false` switches it off. An adopted ticket
has the event already: `rail adopt` ran its checks on the base before filing it, as a gate (`rail docs adopt`).

**Work in flight is saved as it goes.** `rail save` commits a ticket's in-scope changes as they are and
pushes them, with no checks. Two hooks run it: at the end of each agent turn, and at most every ten minutes
while the agent works. So a machine that goes away takes minutes of work with it, and each save shows other
sessions that the ticket is alive. Where no hook runs, the brief asks the agent to run `rail save` itself.
A save is pushed before `verify` runs, the project's secret scan included, so it leaves out a file whose
name says it holds secrets (`.env`, `*.pem`, `*.key`, an SSH key) and says so; the ship commits it after
`verify`, or `.gitignore` keeps it out for good.
Saves carry `[skip ci]`; the commit a ship pushes is the one CI checks, so a save with no changed file
leaves a shipped ticket's branch alone. A claim protects work in flight: a shipped ticket that came back
(a red check, a review finding) has none until a file changes, so a session that only reads for
`stale_minutes` may find the ticket taken over, and loses nothing by it. With GitHub reachable, `next`
also takes in issues labelled `rail`, and every command that meets a wait labels it `rail:needs-you`.

## What advance does

In the ticket's worktree, `advance` commits your in-scope changes and ships: it rebases onto a moved base,
then runs ticket lint, the ASSUMED rows, scope, structure rules, the migration fields, size, doc-lint, the
lookup of each dependency the change adds (`rail docs kinds`),
`verify` (each project's that the change reaches, as a step `verify:NAME` with one result for each part of it;
where the project's untested-line sensor is due, its run of the tests with coverage on is the `tests` part too,
`rail docs sensors`;
then `[commands] verify`; `rail docs languages`), each `Check:` line, the sensors the change touches (`rail docs sensors`), and, when the change
reaches a surface of the product, the product step: it starts the product, drives each such surface and stops
it (`rail docs product`). When all pass and the
change edits test files the base branch has, it runs `verify` and the `Check:` lines once more with the base's
version of those files; when it adds or edits test files and touches other files, it runs them with the base's
version of those other files. Then it has a fresh run answer each question that these or another fact of the
patch raise (`rail docs triage`). Then it runs the review, unless every changed file is in
`[review] skip_paths` (see [review](review.md)).

**Verified rows with nothing built yet are no ship.** When the ticket's `ASSUMED:` rows were open on its
branch, each is closed now and the branch changes no file of the product, `advance` commits the ticket, writes
a `verified` event and answers the build brief (`IMPLEMENT`), with one step in the answer: `assumptions`, `1
verified; nothing is built yet, so no ship ran`. A ship there would run the `Check:` lines on no change, fail
them and count an attempt nobody made, and it did so for every worker that did what the `VERIFY_ASSUMPTIONS`
brief says and no more, since `rail work` and an unattended runner run `rail advance` after each run. It
happens once per ticket: a later `advance` with nothing built ships, and fails as on any ticket. Not tested
with a model run.

**One ship gives every failure it can.** A failed step ends the ship only when the steps after it could say
nothing true about the change. Every other step runs whether an earlier one failed or not, and the brief holds
each failure under the name of its step, with what that step printed. So a change that breaks a rule, fails a
test and misses a `Check:` line gets all three in one brief, and the ship is one attempt, however many of its
steps failed (`rail docs retries`).

These steps end the ship, and the steps after them are `not_run`:

| Step | Why nothing runs after it |
|---|---|
| The rebase, on a conflict | The change is not on the base branch yet, so every check would read code that is not what merges |
| The setup of a project (`setup:NAME`), whether the fix step or `verify` runs it | Nothing of the project is installed, so its commands, the `Check:` lines and the sensors would fail for that alone. What failed before the setup in the same ship is still in the brief |
| `ticket-lint` | The ticket is wrong, or its contract differs from the accepted one: the checks would hold the change against a contract that does not stand |
| `assumptions` | An open ASSUMED row is work that comes before the build, and it has a brief of its own |
| `scope` | A file outside `scope_paths` has to leave the change, and every later result would be about a change that still holds it |
| `size`, when it offers the split | Nothing failed, and the agent decides about the split first (below). Only a ship with no failure so far offers it |
| `dependencies` | A dependency that failed its lookup must not be installed, and every step after this one runs the project's commands, which install it |

These steps end nothing: `rules`, `migration`, `doc-lint`, each part of each project's `verify`, `[commands]
verify`, the check of a revert, each `Check:` line, and `sensors`, where each sensor runs even when another
could not. One kind of sensor is left out: a sensor that measures what the tests ran has nothing to measure
after tests that failed, so it waits for a ship whose tests pass (`rail docs sensors`). The product step runs only when every step before it passed: starting the product is the dearest
check, and a product built from code that fails `verify` would mostly fail for the reason `verify` named. Once
it runs, it drives every surface, also after one of them failed. The triage and the review wait for a ship
with no failure. `rail ci` runs the same steps the same way, and its answer lists every failure.

**The steps leave the worktree as they found it.** `advance` commits the change before the steps run, so
whatever differs from that commit afterwards was written by a command of `verify`, a `Check:` line, a sensor or
the product step. When the steps end, the engine puts back each tracked file such a command rewrote and removes
each file it left behind that git does not ignore, whether the ship passed or failed. The step's detail names
the files (`rewrote tracked files, which Rail put back: ...`, `left files behind, which Rail removed: ...`), its
event holds them as `rewrote` and `left_behind`, and the pull request's row of the step says so too. A check
that changes files is a fault of the project's check: make it write to a temporary folder or to a path
`.gitignore` names. What a project's `setup` writes is left alone. `rail work`'s own run of the checks and
`rail ci` do the same.

**Over the size cap, a split is offered.** When an AUTO ticket's change is over `[size] cap` and no file on a
kind's paths made it PERSON, its first such ship stops at `size` with a `SPLIT` task and
a `split_offered` event, and the ticket stays `implementing`. Nothing failed: it spends no attempt and doesn't
move the model ladder. The brief says how to split: keep a first part that is under the cap and meets a `Check:`
on its own, put the rest on a local branch `split/NN-rest`, narrow the contract with `rail amend` (accepted at
once on an AUTO ticket), and file the rest with `rail add` and `after`. The offer is made once per ticket: the
next ship goes on as AUTO, under the cap or over it, so an agent that can't split just runs `rail advance` again.
Size raises no tier: a large change is reverted like a small one, and the split is offered because a reviewer
checks a small change better. CI never offers.

With no remote, a ready AUTO ticket is merged by the next
`advance` (run it from the project's root: the merge removes the worktree), as a squash commit on the base
branch; a PERSON ticket waits at `MERGE_BY_PERSON` for `rail accept NN` first. With a remote, every ticket has a pull request;
once its required checks are green, `advance` merges an AUTO ticket through GitHub's async merge, and a
person merges a PERSON ticket. When only CI waits remain, `next` returns `gh run watch` for the run, then
`rail next`. GitHub shows a push on the pull request a moment after it took it; until it does, the answer
says the branch is on the remote and that there is nothing to push, and `next` returns `sleep 20; rail next`.

When the rebase meets a conflict, `advance` undoes it and asks you to rebase by hand. While that rebase is
open in the worktree, `next`, `advance` and `save` only say how to end it (`REBASING`), and nothing is
written to the ticket: git moves the branch when the rebase finishes, so a commit made meanwhile would be
lost.

## What work does

`rail work NN` runs a ticket's agent work, the way `advance` runs the reviewer. It builds the
brief `next` would give for the ticket, and runs only when that is a ticket's work: `TICKET_LINT`,
`VERIFY_ASSUMPTIONS`, `IMPLEMENT`, `REVERT`, `STEP_FAILED`, `RED_CHECK`, `ANSWER_FINDINGS`, `CONFLICT`, `REBASING`,
`SPLIT`, a sweep's `SWEEP_TICKETS` (`rail docs sweep`), `AFTER_DROPPED`, `STUCK_CONTRACT` or `STUCK_SPLIT`. For any other
answer, such as `SETUP_FAILED` or a `BUDGET` wait, it runs nothing and returns that answer, and so it does when
`[worker] command` is empty. Over `[worker] daily_usd` it starts no worker and answers `BUDGET_DAY`.

It runs `[worker] command` in the answer's `cwd` (the ticket's worktree, or the project's root for a
contract), with the brief on stdin and one line added: reply in one line, and don't run `rail advance`. The
command gets `RAIL_TICKET`, `RAIL_MODEL` and `RAIL_EFFORT` (the rung the answer names), `ANTHROPIC_MODEL` when
a model is named, `RAIL_SESSION`, `RAIL_WORKER=1` and `RAIL_RUNNER_SESSION`, the session that ran `rail work`.
The worker's CLI is a session of its own, and a rail command it runs, such as `rail amend` or `rail answer`,
acts for the session `RAIL_RUNNER_SESSION` names, so its answer is the one that session would get and not
`CLAIMED_ELSEWHERE`. Inside the run, `rail advance`, `next`, `work` and `save`
refuse, and the save hooks do nothing: the claim belongs to the session that ran `rail work`, and `rail work`
saves the work in flight for it every `[claim] save_minutes` while the worker runs, as the save hook does, so
a run longer than `stale_minutes` keeps its claim. Past `[worker] timeout_minutes` the engine ends the run.
Not every Claude Code version honours `--max-turns` (2.1.332 ignores it), so the wall clock is the bound every
run has: the engine kills the command's whole process group, whatever the CLI does with its flags.

`RAIL_SESSION` is the last run's session when that run ended `done` on the same model and effort, and empty
otherwise; the default command passes it to `claude --resume`, so the same worker keeps a ticket while its rung
stays the same, and a run that ran away is not continued. A resume that fails before any turn, because the
session lives on another machine, runs once more as a fresh session.

The run is recorded in a `worked` event (`rail docs journal`): model, effort, cost, turns, minutes, session
and how it ended (`done`, `turns`, `budget`, `timeout`, `error`), read from the command's last JSON `result`
line when there is one, and counts of the dead ends its tool calls show. A command that prints no JSON gets an
event with no cost. A run log, one line per tool call, is appended to `.git/rail/cache/work/NN` and never
committed: a command line can carry a token. While a rebase is open in the worktree the event waits in the
local cache, and the next `rail work` or `rail advance` writes it once the rebase has ended.

**The checks after the run.** After work that a ship comes after (`IMPLEMENT`, `REVERT`, `STEP_FAILED`,
`RED_CHECK`, `ANSWER_FINDINGS`), when the run ended `done`, `rail work` commits the work as `advance` would and
runs the ship's checks on it itself: every step from `ticket-lint` to `sensors`. It leaves out the rebase, the
split offer, the second run that names a flake, the product step and the triage. It writes no `step` event, so
nothing it finds is an attempt. When steps fail, the same worker session goes on with a brief that holds each
failed step and its output, and the checks run again after it, at most `[worker] mend_rounds` times (2). With 0,
`rail work` runs no check.

No further run starts when no failure is the worker's to mend (the machine could not start the command,
a declared tool is out of reach, or `verify` fails on the base branch too), when the ticket or the day is over
its budget, or when under a minute of `[worker] timeout_minutes` is left: the runs of one `rail work` share
that wall clock, and the time of the checks comes on top of it. Each run has its own `worked` event. Its
`checked` is `pass` or the steps that failed after the run, and `mends` is the steps a further run was started
on. `rail stats` counts both.

Why the engine runs them: the build guide asks the worker to run the checks before it stops, and in 30 model
runs none did (`rail docs guides`). Each failure then cost an attempt and a fresh session one rung up the
ladder. With the rounds, in 18 runs of a worker on claude-sonnet-5-5 on the Python sample project, the checks
failed after the first run in 14 (at `verify` in 10, at `sensors` in 4). The same session mended each in one
more run, but for one whose mend of `verify` failed `sensors` and took a run more, and no ship failed. Twelve of those runs were the tickets of an earlier
test in which 7 of 12 had a failed ship: 21 worker runs for 2.16 dollars became 20 for 2.28, with no attempt
spent. Other languages and models were not run, and of the steps only `verify` and `sensors` failed.

The ship's own run stays the one that counts, so on work that was right the first time `verify`, the `Check:`
lines and the sensors run twice: once here and once in the ship. That is the price of the rounds, and
`mend_rounds = 0` takes it away.

`rail work` ships nothing. It answers `WORKED`, with `rail advance NN` as the command to run next and the
worker's last words in `reply`. Its `worker` step fails when the run didn't end `done`, and its `precheck`
step, the last run of the checks, fails when a step still fails after the last run; `advance` then ships what
is there and counts it, as after any attempt.

## Other verbs

- `rail status`: every ticket, its state and owner, LAST (the age of its last journal event) and NOTE (what it
  waits for, a stale warning, or its pull request), then leftovers to clean up.
- `rail context NN`: the `## Areas` rows a ticket touches, a directory digest, and what earlier tickets on
  the same paths left (`rail docs tickets`, "What a ticket carries on").
- `rail sensors NN`: the sensors on the change as the ticket's worktree has it now, before a ship (`rail docs
  sensors`).
- `rail adopt BRANCH`: put work already on a branch with no ticket onto the rail (`rail docs adopt`).
- `rail stats`: what the tickets' journals and the base branch say: tickets by tier, how many were reverted,
  how often every check was green on the base before the work, failed steps, the reviewer's cost and hit
  rate, and how the grilling went.
- `rail docs TOPIC`: these pages. `rail docs cli` and `rail docs config` are the references.
