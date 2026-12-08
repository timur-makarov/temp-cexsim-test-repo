# Retries, consult and waits

## The retry budget

A failure counts as stuck only when it repeats. Each failed step event carries a `signature`: the step's name
and a hash of the tail of its output, normalised so that the same failure gives the same signature on every
run. The engine lower-cases the output and replaces numbers, hex strings, absolute paths and temp-folder
names with placeholders, then collapses whitespace, so a new line number, commit or temp path doesn't make
the same failure look new.

**An attempt is one ship, however many of its steps failed.** A ship runs every step that does not depend on
one that failed (`rail docs loop`), so one ship can fail at several steps. It is still one attempt. The engine
counts it at the first step that failed, and the briefs name that step. Two ships failed the same way when they
hold the same failures, all of them: the engine compares the signatures of every failed step of the one ship
with those of the other. A ship that fails the same test and one `Check:` line fewer than the ship before it
has lost a failure, which is progress, and a ship with a new failure beside the old ones failed another way
too. The triage runs on one patch are one attempt in the same way, however many of their answers stop the
change (`rail docs triage`). A failed step outside a ship, such as a setup at a claim or a review run, is an
attempt of its own.

`[retry] budget` (2 by default) counts the attempts in a row that failed the same way. When a
ship fails the same way twice, the consult pack advises once, and you get one more attempt. If that fails
too, whatever its output, the ticket is stuck. When there is no pack, it is stuck at the budget. An attempt
that failed another way than the one before it is progress: the count of same failures starts again at 1. It
also starts again when a ship first fails at another step than the ship before it.

`[retry] cap` (5 by default) bounds the rest: after that many failed attempts counted at one step, whatever
their signatures, the ticket is stuck. This is what stops an agent that keeps producing new errors.
An agent could also make a failure look new by changing the text it prints; the cap bounds that too.

**A stuck ticket gets one diagnosis.** Before anything else happens to it, a run that did not write the change
says why the attempts fail: a stuck ticket more often has a wrong or too large contract than a worker that
needs a hint. `rail next` answers `DIAGNOSE` for the ticket, on either tier, and `rail next --ticket NN` starts
the run. It is a question of the triage step (`rail docs triage`), type `stuck`, on the contract writer's
model (`[worker] contract`), with `[triage] command`. The brief shows the ticket, each failed attempt in the
journal with its step, signature and detail, the last attempt's output where this machine still has it, the
reviewer's findings, consult's advice, and the change. Consult advises the worker about the code, before the
cap; the diagnosis asks whether the contract is at fault. `rail advance` ships nothing until it is made.

| Answer | Its evidence, and the engine's check | What happens then |
|---|---|---|
| `contract`: a `Check:` line or a Done Contract item is wrong, or two contradict each other | The line or lines, word for word: each is in the Done Contract | `STUCK_CONTRACT`, a task for the contract writer: amend the contract (`rail amend NN "why"`). The amend gives a fresh budget and cap |
| `too-large`: the work is more than one ticket | The parts, one on each line: at least two | `STUCK_SPLIT`, a task for the contract writer: file a ticket for each part with `rail add`, then drop this one with `rail drop NN --reason "why" --replaced-by A,B` |
| `waits-for`: the work needs what another open ticket changes, and that ticket has not merged yet | The id of each such ticket, one on each line: each is a ticket, not this one, neither merged nor dropped, and waiting for it makes no circle | The engine adds them to the ticket's `after` (an `amended` event by the engine). The ticket waits in flight (`WAITING_AFTER`); once they merge, its branch starts again from the base branch, which holds their work (`RESTART`), and the budget and cap start again |
| `approach`: the contract is right, and the attempts share a mistake | What they share, and what to do instead | The engine starts the ticket's branch again from the base branch under a new name (`RESTART`, as after a rotated secret: `rail docs triage`), the worker's next brief has what the run named, and the budget and cap start again |
| `machine`: the failures are the machine's or a tool's | The failure that shows it | The ticket waits for a person (`TOOL_DOWN`, below) |
| `cannot-tell` | None | As without a diagnosis (below) |

- **Once.** A ticket gets one diagnosis. At the cap again after it, the ticket is dropped or waits as below,
  and the record and the wait's brief have the diagnosis.
- **No answer.** A run that timed out, gave invalid output or named evidence that fails the check is started
  once more. After two such runs the ticket is handled as if the answer were `cannot-tell`, and so it is when
  neither `[triage] command` nor `[review] command` is set.
- **The tier stays.** No answer changes it: a PERSON ticket whose contract the diagnosis amended still stops at
  the person's merge.
- **A split ticket's issue stays open.** The drop's record names the tickets that replace it. When the ticket
  came from a GitHub issue, the engine writes that issue into each of them (`external_id`), the issue keeps
  its `rail` label and gets a comment, and each part's pull request says `Part of #N` while another part is
  open. The last part's says `Closes #N`.

The wording of the diagnosis and of the two tasks has not been tested with a model run. Assumed, not
verified: that a fresh run can tell a wrong contract from a wrong approach from the journal and the change.

**With no diagnosis to act on,** an AUTO ticket that is stuck is dropped by the engine with a record
(`STUCK`): nothing
merged, so nothing needs undoing, and a wait would only spend a person's attention on doubt. `rail next` writes a
`dropped` event with `by: "engine"`, the step, its last failure's signature and the diagnosis's answer; writes
the drop's mark on the
counter branch; closes the pull request; takes the `rail` label off the issue with a comment that says what was
tried, why it stopped and what the diagnosis said; and removes the worktree and branches. The closed pull
request keeps the commits on
GitHub. To try again, label the issue `rail` again. A PERSON ticket that is stuck waits for a person
(`RETRY_CAP`): a person is there anyway.

**A flaky check.** A flake is a `verify` or `Check:` command that both failed and passed on the same code (the
same `patch_id`). When one of them fails at ship, the engine runs that one command once more, at once. When the
second run passes, the step still fails and counts like any failure: a race the change brought in looks exactly
like an old flake, so a pass on the second try proves nothing about the change. The engine writes a `flake`
event, and the failure's brief says to find why the command is not deterministic and to add no retry, sleep or
skip. A command that fails on a patch where another ship passed it, or the other way round, is a flake too.
A command that could not run is not run again, and `rail ci` runs nothing twice. Nor is a project's tests
part run a third time where the untested-line sensor's run of the tests came first (`rail docs sensors`). The reviewer's brief
names each flake on the patch it reviews; the sweep opens a ticket for a command that was flaky in two or more
merged tickets (`rail docs sweep`); `rail stats` has a FLAKES table.

**Spending has two caps of its own.** They are sums of what the runs reported (`cost_usd` on the `worked`
events of `rail work` and on the review, refuter and sweep steps): the CLI's own estimate, not the
bill. Consult records no cost, and neither does a session a person drives.

- `[worker] ticket_usd` (40 by default; 0 switches it off) bounds one ticket. When its runs since a person
  last acted cost more, the ticket waits for a person (`BUDGET`) in whatever state it is, a ticket with no
  contract yet included, and the brief gives the sum by what ran. This holds on AUTO too: money spent is not
  undone by a revert. `rail accept NN` or `rail:go` lets it go on and starts the count again, as either gives
  a fresh retry cap; that answer approves nothing else, so a contract or a merge that waits still waits.
  `rail drop NN --by person` ends it. A rebase that is open in the worktree is finished first.
- `[worker] daily_usd` (0 by default: off) bounds every ticket together. While the runs of the last 24 hours
  cost more, `rail next` rests (`BUDGET_DAY`) and `rail work` starts no worker. No ticket changes state, and
  the rest lifts by itself as the runs get older: the answer's `wait_secs` and its brief say when. A dropped
  ticket's journal goes with its branch, so its drop mark keeps its cost, and the day's sum counts all of it
  when the drop was in the last 24 hours.

**The mark comes first.** When the counter branch can't be pushed (offline, or a push refused other than by
another clone's push), nothing is removed or closed: the ticket rests as `DROP_PENDING` until a later
`rail next` writes the mark and finishes the drop. `rail drop` works the same way.

Both count since the step last passed or since a person last continued the ticket. A step has passed when a
ship ran it and no part of it failed: a `Check:` line that passes beside one that fails is no pass of `checks`. A review run counts when
it leaves a blocking finding open, and all such runs at a review step count as the same failure, so the
budget there is a plain count of failed runs. A review run that timed out, or whose output is invalid (not
JSON, not `review/v1`, a finding on a file or line that doesn't exist, or a non-zero exit), is the reviewer's
fault, not the change's: it doesn't count and doesn't move the worker ladder. It is started once more, and
two such runs in a row wait for a person. A command that
times out at ship, such as `verify` or a check, counts like any other failure.

## One line of work per ticket

A ticket has one line of work at a time: one worker carries it from its claim to its merge, on one branch. The
engine starts no second line of work on the same ticket beside the first, and it does not build a ticket several
times over to keep the best result.

This is not the "attempt" of the retry budget. An attempt is one ship that counts toward `[retry] budget` and
`cap` (above, and `rail docs journal`, "The retry budget"): the same line of work, tried again after a failed
step. Every attempt of a ticket belongs to its one line of work.

Why only one. Several lines of work with the best one kept pay only where something can rank them. For most web,
API and command-line work every line of work that passes the checks looks the same to those checks. What differs
is design and how well the code reads, which only a reviewer judges, at the price of a review for each line of
work and with a reviewer's own false alarms.

Three cases where several lines of work might pay, named so that they are recognised. None is built:

- a bug that lines of work fail on in different ways;
- performance work with a benchmark that ranks the results;
- a rewrite with a check of the old code against the new that ranks them.

## The machine's failures

Some failures are the machine's and not the change's, and more attempts would not mend them. They spend no
attempt, the worker ladder doesn't move, and consult is not asked:

- **A command the shell couldn't start** (exit 127: not found; 126: found but not executable) is recorded as
  `could_not_run`: nothing was checked. A verify that couldn't run is never taken for a red base. The brief
  says to put the program back if the change removed it, or to read `rail doctor`, which names the tool or
  toolchain that is missing, install what Rail does not install itself (`rail docs languages`), and open a
  ticket so that `[commands] provision` (or `setup`) installs it on every machine.
  A sensor that ends with an exit code it doesn't declare is `could_not_run` too, with a brief of its own: the
  tool crashed or is set up wrongly, and nothing needs installing (`rail docs sensors`).
- **A check that says it cannot run here** (exit 125, as in `git bisect run`) is `could_not_run` the same way.
  The check started, found it cannot check anything on this machine, and printed why: the secret scan and
  Rail's own sensors do this in a clone that lacks the base branch's commits, where they would read nothing and
  pass (`rail docs languages`). The brief says to mend the machine or the clone, which the change can't do.
  A check of the project's own that has nothing to check here ends with 125, never 0. Not 2: pytest ends a run
  whose collection failed with 2, and tsc one with type errors.
- **A declared tool out of reach.** After a failed `verify`, `Check:` line or sensor, the engine runs the
  probe of each declared tool whose names are set (`rail docs tools`). When one fails, the step's failure may
  be the tool's alone: the event keeps `tools_down`, and the brief says to run the ship once more. The
  base branch is not tried either, since it would fail the same way. A probe runs only then, so a tool that
  is up costs nothing.
- **A red base.** A `verify` command that fails at ship is run once more on the base branch. When it fails
  there too, the base is red: two tickets that each pass can break it together. The failure is no attempt,
  `rail next` opens one ticket that fixes the base, and this ticket waits for it (`RED_BASE`). A `Check:` line
  or a sensor that failed in the same ship is no attempt either, since on a red base it may fail for the
  base's reason alone. A failure of any other step in that ship is the change's own, and the ship counts.

The same failure of one of the first three kinds at one step twice in a row waits for a person (`TOOL_DOWN`), on an AUTO ticket too: the
brief names the program or the tool, and `rail accept NN` or `rail:go` continues the ticket and starts the
count again. "The same" is the same output for a command that couldn't start and the same tools for a probe;
`[retry] cap` such failures in a row at one step wait too, whatever they were. A failure that counts, or a
pass of the step, ends the row. The reviewer's command that can't start is the reviewer's fault and follows
the review rules above.

## Consult

Consult asks a different model for advice when you are stuck. Its brief is the ticket, the diff and the
failing step's raw output, plus one question; your own story is left out. It answers `proceed`, `change`
or `stop` (a product decision the ticket leaves open; a plainly wrong check is one you amend), and the engine keeps the advice in `.rail/journal/NN-advice.md`. It is read-only and never
checks the change, and at most three run per ticket. Every verdict is advice, `stop` too: you still get the one attempt after
it. The advice given at the budget is in the answer of
`rail advance` and, until the next attempt, in the brief of `rail next`, so a fresh worker gets it too. Ask it yourself with `rail consult NN "question"`.

## Waits

A ticket waits for a person (`owner: person`) for an approval, a person's merge, a review that timed out or gave
invalid output twice in a row, or a failure of the machine's twice in a row; a ticket whose kind the project
names in `approve_contract` also for its contract and for an amended Done Contract (`rail docs kinds`); and a
PERSON ticket also for the retry budget or cap. On an AUTO ticket the cap is no wait: the ticket is dropped
(above). Two more are no wait on either tier: a finding the refuter upheld stands, and disputing it again comes
back as a failed review that counts toward the cap; and when a ticket it comes after was dropped, the agent
decides, with the contract writer's model (`[worker] contract`), whether to remove that ticket from `after`
(`rail amend NN "why" --file FILE`) or to drop this one (`rail drop NN --reason "why"`). Both are recorded. The brief says what is
needed. One act continues any wait:

```text
rail accept NN "what to do differently"
```

The note goes into your next brief, with a fresh retry budget and a fresh cap. If it holds beyond this ticket, open a
ticket that writes it into the project's part of `AGENTS.md`, or into a rule.

Each entry of `rail next`'s `waits` list has `kind`, what the wait asks of the person:

- `approval`: something a revert doesn't undo, money included (`APPROVE_CONTRACT`, `APPROVE_AMEND`,
  `MERGE_BY_PERSON`, `BUDGET`, and on a PERSON ticket `RETRY_CAP`).
- `grant`: the machine lacks something a person gives once, a setting needs repair, or something outside the
  repository is a person's to do (`TOOL_MISSING`, `TOOL_DOWN`, `STUCK_REVIEW`, `MERGE_FAILED`, `SECRET_FOUND`).
  `STUCK_REVIEW` is also the wait of a triage run that gave no answer twice in a row, and `SECRET_FOUND` is
  the wait of a triage answer: a real secret is in the branch's commits, and a person rotates it (`rail docs
  triage`).
- `hold`: the person's own brake (`HOLD`, `STOPPED`).
