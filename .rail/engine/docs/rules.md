# Structure rules

A structure rule stops a bad shape from entering the code. It is a text match on added lines and added
files, so old code never fails and a new rule works from day one.

```toml
[[rules]]
id = "web-no-db"
files = "apps/web/**"          # the files the rule applies to; all files when left out
forbid = ["@acme/db"]          # text an added line in those files may not contain
fix = "Call the API client in apps/web/lib/api."
why = "ticket 41"

[[rules]]
id = "migrations-home"
files = "**/*.sql"
only_in = "db/migrations/**"   # each added file that matches must sit under this glob
fix = "Create migrations with make migration."
```

- `fix` is printed to the agent when the rule breaks.
- `why` is a note for whoever reads the config, such as the ticket that added the rule. The engine prints it nowhere.
- `allow` lists paths the rule skips.
- `flag = true` makes a rule that fails nothing: an added line that matches goes onto the pull request's "Read
  these" list (`rail docs github`), with the rule's `why` as its reason. Write one for what gives the code new
  reach in this project: reading an environment variable, a new route, an outbound URL. The seed ships none.
- Globs, here and everywhere in the config: `**` matches across folders, `*` and `?` stay inside one, and
  `{ts,tsx}` matches either word, as in `**/*.{ts,tsx}`.
- A rule prevents mistakes; real dependency analysis belongs in `verify`, with any checker the project likes.
  A tool whose findings should fail only on new lines is a sensor (`rail docs sensors`).
- A finding a rule already covers is not a review finding.
- The seed ships four rules: no new suppressions or skipped tests, a `SHORTCUT` marker must carry its
  ticket's number, so must a `SENSOR` marker (`rail docs sensors`), and a `TODO` or `FIXME` must name the
  ticket that will do the work (`rail docs tickets`). `SHORTCUT` is how an agent says "I cut
  this corner on purpose": `SHORTCUT(41): linear scan, fine under 1,000 rows; index it past that`. A rule is a
  text match, so it refuses the marker without a number; it can't find a shortcut nobody marked.
- One rule is built in and in no config, `no-invisible-characters`: an added line may not hold a character a
  reader of the diff does not see and a compiler, a shell or a model does. These are the controls that reorder text
  on screen (U+202A to U+202E, U+2066 to U+2069), the zero-width space and the word joiner, the invisible operators
  (U+2061 to U+2064), the tag block (U+E0000 to U+E007F), a byte-order mark anywhere but at the start of a line, and
  a zero-width joiner or non-joiner between ASCII characters. A joiner inside an emoji or a word of Persian or
  Hindi passes, and so does a flag's tag sequence. For text that needs such characters as they are, name its paths:
  `[[rules]]` with `id = "no-invisible-characters"` and `allow = ["locales/**"]`.
- Each project of Python, TypeScript, Rust or Go that Rail finds has one more rule, forbidding that language's
  suppression markers in its own files inside the project's paths. The rule is in no config: it comes with the
  language's profile (`rail docs languages`).
