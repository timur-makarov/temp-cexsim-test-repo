# Kinds: what a revert doesn't undo

A person bears responsibility for what can't be undone, and for nothing else. A ticket is PERSON when its change
does something of a kind below; every other change is AUTO: the engine accepts its contract, the reviewer reviews
it, and the engine merges it. A person may still hold any ticket with `rail:hold`.

A PERSON ticket takes one act of a person: the merge. The engine accepts its contract as it accepts an AUTO
ticket's, the worker builds it, the reviewer reviews it, and it then waits at `MERGE_BY_PERSON`
with a pull request that says in "Read these" what a person should read (`rail docs github`). The person reads
the built change there, where there is something to read, and merges it or closes it.

Each kind has an id. The engine holds the ids as one list, and `[kinds]`, `person_reason` and the journal use them.

| Id | Kind | Why a revert doesn't undo it | Takes effect |
|---|---|---|---|
| `data-loss` | Deleting data; a migration | The data may be gone. A migration's `rollback` is a claim nobody has run | merge (dev data), release (prod data) |
| `data-shape` | A stored or shared data shape: a database schema, a file or wire format, the keys of stored data, a new storage service | Data written in the new shape meanwhile stays after a revert, and old code may not read it; other programs may already depend on the shape | merge, release |
| `data-exposure` | Data copied out of where it lives: production data into a preview, a log, a test fixture, a third party | The copy exists; a revert stops the next copy, not this one | merge, release; at push when a check copies it |
| `external-effect` | An effect outside the system: a message to a real person, a payment, charge or refund, a call that changes a third party's state, text published outside the repository | It happened | release; at merge when dev is wired to real recipients or real money |
| `access` | Credentials, secrets, authentication and permissions | Access granted meanwhile was usable; a leaked secret stays leaked | merge, release |
| `runs-with-secrets` | Code that runs where secrets are: CI workflows, agent settings and hooks, a dependency's install and build scripts | A secret it read is out, and the revert doesn't take it back | push, for what a ticket branch reaches (below); release, for the prod build and deploy |
| `controls` | Rail's own gates, the files that set an agent's permissions, tools or spend limits, and the text every agent and reviewer is told (`AGENTS.md`, `CLAUDE.md`, each `REVIEW.md`) | A weakened gate lets later changes through before anyone looks | merge |
| `infrastructure` | Infrastructure a change can delete or replace | The resource and its data are gone | merge or release, by where it is applied |
| `money` | Money committed: a new paid service or plan, a higher tier of one, spend past the caps | The money is spent and the contract signed | merge |
| `licence` | Licence terms the project takes on: a new dependency, copied code | The terms bind what was shipped under them | merge |
| `public-release` | A release that can't be pulled back: a published library version, an app store build, a public API others call | Others already have it | release |

Not on the list, so AUTO: size; the first of something other code will copy; a change to `REVIEW.md` or tests; a
refactor of any size; a change to what users see in the product, when it sends nothing outside the system. Over
`[size] cap`, the first ship offers a split, because a reviewer checks a small change better; the cap raises no
tier (`rail docs loop`).

## How a ticket's kinds are found

- **Paths.** `[kinds]` in `.rail/config.toml` maps kind ids to globs. `person_paths` means `controls` and
  `migration_paths` means `data-loss`, so a config with only those two works as before. A ticket whose
  `scope_paths` reach one is PERSON at `rail add` and at `rail amend`: the engine raises the tier in the ticket
  and, when the ticket has no `person_reason`, writes one naming every kind reached, each with the first path that
  reaches it: `person_reason = "<kind>: <path>; <kind>: <path>"`. A changed file on one raises the tier at
  ship, with a `tier_raised` event naming the `kind`. `rail init` asks for the paths of each kind in the project.

  ```toml
  [kinds]
  runs-with-secrets = [".github/workflows/**", ".claude/**"]
  access = ["src/auth/**"]
  data-shape = ["db/schema/**"]
  ```

- **The author.** A ticket written `PERSON` names its kind in `person_reason`: the id, a colon, and where, such
  as `person_reason = "access: src/auth/session.py"`. Separate several with `"; "`, such as
  `"external-effect: emails each customer; data-shape: db/schema/orders.sql"`. Ticket lint fails a PERSON
  ticket without one, or with a part whose id is not in the list. A change with none of these kinds is AUTO,
  however large or new.
- **The reviewer.** It lists each kind it sees in the change in `kinds`, on every ticket; on an AUTO ticket one
  makes it PERSON (`rail docs review`). When it names a kind on a file that no path of that kind matches, the
  next sweep lists the file, so that a ticket adds its path (`rail docs sweep`).

## A new dependency is looked up

A model sometimes names a package that does not exist, and a name that does not exist can be registered by
someone who waited for it. So when a change adds a dependency to a manifest, the step `dependencies` looks it
up before `verify`, which may install it. It runs at ship and in CI, and only for such a change. On a CI
runner it runs before setup, which is what installs a dependency there, and for a pull request with no
ticket too.

- **What counts as added.** A name that the base branch's version of the manifest does not have, in
  `package.json` (npm), `pyproject.toml` and requirements files (PyPI), `go.mod` (Go) or `Cargo.toml`
  (crates.io). A new version of a name the base has is not looked up. A dependency that names a path, a git
  repository, a URL or a workspace is not a registry's, and neither is the package name of a member of a
  workspace in the repository, which the manager links whatever version is written, nor a name that matches
  `[dependencies] private`, for packages of a registry of your own.
- **What is asked.** The record at `[dependencies] record`, by default deps.dev, a public record of the
  registries: whether the package exists, when its first version was published, and for the version the
  lockfile newly holds (or the manifest pins), when that was published and under which licence.
- **What fails the step.** The record has no package of that name; it has the package and not that version;
  the package was first published, or the version was published, fewer than `[dependencies] cooldown_days`
  days ago (7; 0 keeps only the first two). A new package is refused for some days because that is when a
  malicious upload is found and taken down.
- **A record out of reach** is `could_not_run`: nothing was checked, the step fails, and it costs no attempt
  (`rail docs retries`). `[dependencies] lookup = false` switches the lookup off for a machine that cannot
  reach it.
- **What passes** is on the pull request, under Risk: each new dependency with its registry, the dates and
  the licence. A new dependency is the kind `licence`, so where `[kinds] licence` names the manifests a person
  merges it and reads those lines.

```toml
[dependencies]
cooldown_days = 7
private = ["@acme/*"]
```

The package managers have a cooldown setting of their own, which also holds for what a dependency brings
with it: Rail does not write it.

The `accepted` event records the ticket's kinds: its `person_reason`'s, in the order written, and those its
scope's paths reach (`rail docs journal`).

## A contract a person approves before the build

`approve_contract` in `.rail/config.toml` lists kind ids. A PERSON ticket that holds one of them waits at
`APPROVE_CONTRACT` before anything is built, and an amend of its Done Contract waits at `APPROVE_AMEND`; a person
answers with `rail accept NN` or the `rail:go` label. The list is empty in a new project.

```toml
approve_contract = ["money", "public-release"]
```

It is for a kind whose build is itself the cost: a contract that is wrong wastes a run, and with no approval the
person finds that out at the merge. A ticket's kinds here are those its `person_reason` names, those its scope's
paths reach, and those a ship raised its tier for. A name that is no kind id is refused when the config is read.

Two numbers say whether a kind belongs on the list. `rail stats` counts the PERSON tickets a person closed without
a merge, by kind (`rail docs stats`). And when a person closed three or more of the last 20 PERSON tickets that
ended, and they share a kind the list does not name, the sweep's summary names that kind, so that the sweep's
author may propose it (`rail docs sweep`).

## `runs-with-secrets` at push

Rail's CI workflow runs the ticket branch's own Rail, config and workflow file, and `.claude/**` hooks run in the
ticket's worktree on the worker's machine. So a ticket branch controls what CI and the worker's session do with
any secret they hold, at push, before any PERSON gate: a person's merge comes after the push, and a contract a
person approved (`approve_contract`) was approved before the code existed. No tier can stop that.

What bounds it is which secrets are in reach at all: only the key of a tool declared `ci = true`, a test or dev
key, with every other secret in a GitHub environment that only the base branch may deploy to. `rail doctor`
checks both (`rail docs tools`). A leak of such a key is still possible, and nothing detects one.
