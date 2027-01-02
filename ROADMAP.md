# Roadmap

This is the single source of truth for what to build next. It's a flat,
ordered checklist — each item is meant to be small enough to design,
implement, test, and ship in one sitting.

**Working rule:** always do the *first unchecked item*, in order. Don't skip
ahead, don't batch multiple items in one commit. Keep the tool working and
`pytest -q` green after every single item. When an item is done, check it off
here and add a dated entry under `[Unreleased]` in `CHANGELOG.md` in the same
commit.

If every item below is checked, don't stop: read through the codebase for a
genuinely useful next phase (informed by what actually got built), append a
new batch of items in this same format, and start on the first one.

## Phase 1 — Foundations

- [x] 1. Project scaffolding: `pyproject.toml`, `src/onepact` layout, console entry point
- [x] 2. `Task` dataclass + JSON `TaskStore` (load/save/next_id)
- [x] 3. CLI: `add`, `list` (+ `--all`), `done`, `rm`
- [x] 4. Unit tests for storage and CLI
- [x] 5. GitHub Actions CI (ruff + pytest)
- [x] 6. `onepact edit <id> <new-title>` command + tests
- [x] 7. Priorities: `--priority {low,med,high}` on `add`, shown in `list`, sortable
- [x] 8. Due dates: `--due YYYY-MM-DD` on `add`; `list` shows overdue items distinctly
- [x] 9. Tags: `--tag work --tag home` (repeatable) on `add`; `list --tag work` filters
- [x] 10. `onepact show <id>` — full detail view of a single task

## Phase 2 — Journaling

- [x] 11. `Entry` model (id, timestamp, body) + `JournalStore` (separate JSON file)
- [x] 12. `onepact journal "free text entry"` appends an entry
- [x] 13. `onepact journal` with no args opens `$EDITOR` for a longer entry
- [x] 14. `onepact journal list` — most recent entries first, with `--limit`
- [x] 15. `onepact journal show <id>`
- [x] 16. Link a journal entry to a task: `--task <id>` on `journal`
- [x] 17. `onepact journal search <text>` — substring search across entries
- [x] 18. Tests for all journal commands
- [x] 19. README section documenting journaling workflow
- [x] 20. `onepact journal rm <id>` with confirmation prompt (skippable via `--yes`)

## Phase 3 — Search, filtering, recurrence

- [x] 21. `onepact find <text>` — search task titles (case-insensitive substring)
- [x] 22. `list --sort {priority,due,created}` 
- [x] 23. `list --overdue` shorthand filter
- [x] 24. Recurring tasks: `--repeat {daily,weekly}` on `add`
- [x] 25. Completing a recurring task auto-creates the next occurrence
- [x] 26. `onepact list --tag <t> --priority <p>` combinable filters
- [x] 27. Config file support: `~/.onepact/config.toml` for defaults (e.g. default priority)
- [x] 28. `onepact config show` / `onepact config set <key> <value>`
- [x] 29. Colorized terminal output (respect `NO_COLOR` / non-tty)
- [x] 30. Tests for sorting, filtering, recurrence, and config

## Phase 4 — Storage evolution & data safety

- [x] 31. Design a SQLite schema equivalent to the current JSON model
- [x] 32. `SqliteTaskStore` implementing the same interface as `TaskStore`
- [x] 33. One-time migration command: `onepact migrate json-to-sqlite`
- [x] 34. Switch default backend to SQLite behind a storage interface; keep JSON store for tests/back-compat
- [x] 35. `onepact export --format json` and `onepact export --format csv`
- [x] 36. `onepact import <file>` (round-trips with export)
- [x] 37. Automatic backup of the data file before destructive operations (`rm`, `migrate`)
- [x] 38. `onepact undo` — revert the last destructive action (single-level undo log)
- [x] 39. Data integrity tests: migration round-trip, export/import round-trip
- [x] 40. Document data locations and backup strategy in README

## Phase 5 — Habits & daily review

- [x] 41. `Habit` model (name, frequency, streak) + `HabitStore`
- [x] 42. `onepact habit add <name> --daily|--weekly`
- [x] 43. `onepact habit check <name>` — mark today's occurrence done
- [x] 44. `onepact habit list` — shows current streak per habit
- [x] 45. Streak-breaking logic: missed day resets streak, tested with fixed clock
- [x] 46. `onepact review` — a single daily-review view: overdue tasks, today's habits, last journal entry
- [x] 47. `onepact review --since yesterday` for a quick catch-up view
- [x] 48. Stats: `onepact stats` — tasks completed this week, current streaks, journal cadence
- [x] 49. Tests for habits and review/stats commands
- [x] 50. README section documenting habits + daily review workflow

## Phase 6 — Polish & release

- [x] 51. Consistent error handling: exit codes, no raw tracebacks on user errors
- [x] 52. `onepact --version`
- [x] 53. Shell completion script (bash/zsh) generation
- [x] 54. Man-page-style `--help` polish for every subcommand (examples in help text)
- [x] 55. Type-check with `mypy` (or `pyright`) added to CI
- [x] 56. Packaging: verify `pip install .` works in a clean venv from a tagged release
- [x] 57. `CONTRIBUTING.md` with dev setup, test, and lint instructions
- [x] 58. Expand CI matrix (3.10–3.13) and add a coverage report step
- [ ] 59. Tag and publish `v1.0.0` (CHANGELOG entry, GitHub release notes)
- [x] 60. Post-1.0: revisit this roadmap, write Phase 7 based on real usage

## Phase 7 — Living with onepact

Phases 1-6 built the feature set; this phase is about the friction that
only shows up after actually using it day to day. Each of these is a
real gap found by reading the current code against what a daily user
would hit, not a hypothetical:

- [x] 61. `onepact habit rm <name>` — habits can be added but never removed; a habit you stopped doing (or mistyped) is stuck forever. Same confirm/`--yes` pattern as `journal rm`.
- [x] 62. `onepact habit edit <name> <new-name>` — rename a habit without losing its streak history. No habit command currently touches an existing habit after creation.
- [x] 63. `onepact tags` — list every tag currently in use across tasks, with a count per tag. `list --tag <t>` already filters by tag, but finding out what tags exist in the first place means reading raw data.
- [x] 64. `--due today` / `--due tomorrow` shorthand on `add` and `edit`, resolved to real dates at write time. Not a general natural-language date parser — just the two inputs that are actually typed daily instead of `YYYY-MM-DD`.
- [x] 65. `onepact journal edit <id>` — fix a journal entry's body in place (reuses the existing `$EDITOR` flow from the no-args `journal` command) without losing its id, timestamp, or linked task. Currently the only way to correct a typo is `rm` + re-add, which loses all three.
- [x] 66. `onepact archive` — move completed, non-recurring tasks older than a configurable number of days out of the active task file into a separate archive file. `list`/`find`/`show` only ever grow; there's no way to declutter without permanently losing history via `rm`.
- [x] 67. `onepact stats --weekly` — compare this week's numbers (tasks completed, journal entries) against last week's. `stats` currently reports one rolling-7-day snapshot with nothing to compare it to, so trends aren't visible.
- [x] 68. README section documenting the above (habit maintenance, tag overview, due-date shorthand, journal correction, archiving, stats trends).

## Phase 8 — Terminal UI

Everything so far is single-shot commands: run one, get one screen of
output, back to the shell prompt. This phase adds an optional
full-screen interactive view on top of the same stores, for anyone who
wants a dashboard instead of memorized commands. Built on Python's
built-in `curses` rather than a third-party TUI library, matching the
project's existing zero-runtime-dependency stance. Every CLI command
keeps working exactly as it does today — this is additive, not a
replacement.

- [x] 69. `onepact ui` — a new top-level command that launches a full-screen `curses` dashboard. First pass is read-only: a task panel (same info as `list`), a habit panel (name/frequency/streak), and a recent-journal panel, laid out side by side or stacked depending on terminal size.
- [x] 70. A thin state/action layer between the dashboard and `curses` itself (what's focused, what a keypress does to the underlying stores) kept separate from the actual screen-drawing code, so that layer can be unit-tested without a real terminal -- `curses` itself can't run under `pytest` without one.
- [x] 71. Task panel becomes interactive: arrow keys/`j`/`k` to move the selection, `space`/`enter` to toggle a task done, writing through to the real `TaskStore`/`SqliteTaskStore` (whichever backend is active) rather than a separate copy of the data.
- [x] 72. Habit panel becomes interactive: a keypress checks in the selected habit, reusing `cmd_habit_check`'s existing streak logic rather than duplicating it.
- [x] 73. `Tab`/`shift+Tab` to switch which panel has focus, `q` to quit, and the existing `color.py` palette reused for priorities/overdue/streaks so the dashboard looks consistent with the plain-CLI output instead of introducing its own color scheme.
- [x] 74. Graceful fallback: `onepact ui` on a terminal too small for the layout, or on a platform/environment where `curses` can't initialize (e.g. output piped to a file), prints a clear error instead of crashing.
- [x] 75. README section documenting `onepact ui`: what it shows, its keybindings, and that it's optional -- every existing command is unaffected.

## Phase 9 — Closing the loop

Phase 8 built a real dashboard; this phase closes a handful of gaps
that reading back through the whole codebase and CHANGELOG surfaced
-- one explicitly flagged as a known limitation when it shipped
(item 79), one left over from the dashboard itself still being
read-only in one panel (item 76), and a few consistency gaps between
features that grew independently across earlier phases:

- [x] 76. `onepact ui`'s Journal panel becomes interactive: a keypress opens `$EDITOR` to add a new entry directly from the dashboard, reusing the existing journal-add logic rather than duplicating it -- the same pattern items 71/72 already established for the Tasks/Habits panels.
- [x] 77. `--tag <t>` (repeatable) on `onepact journal`, shown in `journal list`/`show` and filterable via `journal list --tag <t>` -- tasks support tags, journal entries currently only support task-linking; this closes that inconsistency.
- [x] 78. `ONEPACT_HOME` environment variable overrides the default `~/.onepact` data directory (falls back to the current default when unset) -- useful for separate profiles or testing without a flag on every command.
- [x] 79. Fix `undo`'s known gap with multi-file destructive operations (flagged in the CHANGELOG when `archive` shipped): extend the undo log to record every file a destructive operation touched, not just one, so `onepact undo` right after an `archive` run actually reverses the `archive.json` append too, not just restoring the active task list.
- [x] 80. `list`/`review`/`onepact ui`'s Tasks panel distinguish a task due today from one merely not-yet-overdue, with its own marker -- today's work is more actionable than next week's and currently looks identical to it.
- [x] 81. `export`/`import` extended to cover journal entries and habits, not just tasks -- the existing data-safety story (Phase 4) only covers tasks today, leaving `journal.json`/`habits.json` without an equivalent one-shot backup/restore path.
- [x] 82. README documentation for items 76-81.

## Phase 10 — Rounding out the edges

Every roadmap item through Phase 9 is checked off (item 59 stays
blocked on the external decision noted there). Reading back through
`cli.py` against how `onepact` actually gets used day to day surfaced
a handful of asymmetries between commands that do nearly the same
thing -- each one small, each one a real gap rather than a hypothetical:

- [x] 83. `edit` gains `--priority`, `--tag` (repeatable, replaces the task's existing tags), and `--repeat`, and its `title` positional becomes optional (omit it to leave the title unchanged) -- until now `edit` could only change `title`/`--due`, so changing anything else meant deleting the task and re-adding it, losing its id, `created_at`, and done history in the process.
- [x] 84. `journal rm` and `habit rm` get the same backup-then-`undo` safety net `rm`/`migrate`/`archive` already have -- both currently delete for good right after their confirmation prompt, with no way back, unlike every other destructive command. The undo log already supports more than one file per action (item 79), so this is the same mechanism, not a new one.
- [x] 85. `onepact done <id> [<id> ...]` accepts more than one id in a single call, reporting each one individually -- clearing several tasks at once is one of the most repetitive parts of a daily session and currently takes one full command per task.
- [x] 86. `list --tag <t>` and `journal list --tag <t>` become repeatable (`--tag work --tag urgent` narrows to items carrying all of them) -- `add`/`journal add`'s own `--tag` is already repeatable, so a task or entry can carry several tags today with no way to filter by more than one at a time.
- [x] 87. README documentation for items 83-86.

## Phase 11 — Edit parity, finished; archive made visible

Item 83 fixed `edit` so every field `add` can set, `edit` can touch
after the fact too. Reading `habit edit`/`journal edit` against that
same standard surfaced the identical gap, twice more, plus a separate
one found by reading `archive` against the rest of the data-safety
story (items 37-40, 81):

- [x] 88. `habit edit <name> [<new-name>]` gains `--daily`/`--weekly` (mutually exclusive, like `habit add`) to change a habit's frequency after creation, and `new-name` becomes optional so changing just the frequency doesn't require retyping the name too -- until now the only way to fix a habit set up with the wrong frequency was delete-and-recreate, losing its streak and check-in history, the same gap item 83 already closed for tasks.
- [x] 89. `journal edit <id>` gains `--tag` (repeatable, replaces the entry's existing tags) and `--task <id>` (changes which task it's linked to, validated the same way `journal add --task` already is) -- until now `journal edit` could only change an entry's body, so fixing its tags or task link meant losing its id and timestamp to a delete-and-recreate.
- [x] 90. `onepact archive list` -- a read-only view of `archive.json` in the same line format `list` already uses. Right now, once a task is archived it's invisible to every other command; the only way to see what's in there is opening the raw JSON file by hand.
- [x] 91. `export`/`import --what archive` extends the `--what` flag (item 81) to cover `archive.json` -- the one task-related file Phase 4's/item 81's data-safety story still doesn't reach, even though it holds real task history.
- [x] 92. README documentation for items 88-91.

## Phase 12 — Filters, removals, and listings catch up

Every roadmap item through Phase 11 is checked off (item 59 stays
blocked on the external decision noted there). Reading `cli.py` once
more for commands that do nearly the same thing but don't yet match
surfaced four more real gaps -- two pairs of filters that stop at the
command they were first built for, and one piece of multi-target
convenience (item 85) that never reached the other removal commands:

- [x] 93. `find` gains `--tag` (repeatable, same "all of them" semantics as `list --tag`) and `--priority`, matching the filters `list` already has -- until now, finding a task by both title text and tag/priority meant running `find` and `list` separately and cross-referencing by hand.
- [x] 94. `journal search <text>` gains `--tag` (repeatable, same semantics), matching `journal list --tag` -- the same gap as item 93, one phase later: searching entry bodies and filtering by tag were two separate commands with no way to combine them.
- [x] 95. `rm`, `journal rm`, and `habit rm` all accept more than one target per call, the same multi-id convenience `done` gained in item 85 -- clearing several tasks, entries, or habits at once currently takes one full command (and, for tasks/entries, one confirmation) per target.
- [x] 96. `journal tags` -- lists every tag in use across journal entries, with a count per tag, mirroring `onepact tags` for tasks. Journal entries have supported tags since item 77, but there's still no way to see what tags exist without reading `journal.json` by hand, the same gap `onepact tags` (item 63) closed for tasks two phases before journal tags even existed.
- [x] 97. README documentation for items 93-96.

## Phase 13 — Undo reaches the two commands it never covered

Every destructive command added since item 37 -- `rm`, `migrate`, `archive`,
`journal rm`, `habit rm` -- backs up its store and records an `undo` entry
before it touches anything. Checking which commands actually change state
against that list surfaced two that never got the same treatment, one of
them a real gap: marking a task done is itself a state change (and, for
recurring tasks, a second one -- it creates the next occurrence), but
`storage.py` sets `Task.done = True` in exactly one place and nothing in the
codebase ever sets it back. Right now there is no way to undo a mistaken
`done` at all -- not via `undo`, not via `edit`. `habit check` has the same
gap, plus the multi-name convenience `done`/`rm`/`journal rm`/`habit rm`
already have (item 85, item 95) that it never picked up:

- [x] 98. `done <id> [<id> ...]` backs up `tasks.json` before its first successful completion and records it in the `undo` log, the same way `rm` already does -- closing the one remaining way to lose data with no way back: marking the wrong task (or tasks) done, including the extra next-occurrence a recurring task creates, currently cannot be reversed by anything.
- [x] 99. `habit check <name> [<name> ...]` gains the same multi-name support `done`/`rm`/`journal rm`/`habit rm` already have, plus the same backup-then-`undo` safety net item 98 gives `done` -- checking in several habits at once currently takes one command per habit, and a mistaken check-in (which can reset a streak) has no way back either.
- [x] 100. README documentation for items 98-99.

## Phase 14 — Find and show catch up to list and the multi-target commands

Every roadmap item through Phase 13 is checked off (item 59 stays blocked
on the external decision noted there). Reading `cli.py` once more for
commands that do nearly the same thing but don't yet match surfaced two
more real gaps -- one left over from item 93 itself, and one more command
pair that never picked up the multi-target convenience `done`/`rm`/
`journal rm`/`habit rm`/`habit check` already share:

- [x] 101. `find` gains `--overdue` and `--sort {priority,due,created}`, matching the two filters `list` already has that item 93 didn't reach -- item 93 gave `find` the same `--tag`/`--priority` filters `list` has, but `find` still always sorts by priority and has no way to narrow to just overdue tasks, even though `list` has supported both for phases now.
- [x] 102. `show <id> [<id> ...]` and `journal show <id> [<id> ...]` accept more than one id per call, printing each one's full detail in turn (separated the way multiple `done`/`rm` results already are) -- reviewing several tasks or entries in detail currently takes one full command per id, the same repetitiveness `done` (item 85) and the removal commands (item 95) already solved for their own commands.
- [x] 103. README documentation for items 101-102.

## Phase 15 — Edit joins the safety net; archive list catches up to list

Every roadmap item through Phase 14 is checked off (item 59 stays blocked
on the external decision noted there). Checking every state-changing
command against the backup-then-`undo` safety net `rm`/`migrate`/`archive`/
`journal rm`/`habit rm`/`done`/`habit check` already share turned up the
last command family that never picked it up, plus one more read-only
command left behind the filters its siblings already have:

- [x] 104. `edit`, `journal edit`, and `habit edit` back up their store before applying any change and record it in the `undo` log, the same safety net every other state-changing command already has -- right now a mistaken `edit` (the wrong title, priority flipped to the wrong value, tags wiped by a typo'd `--tag`) has no way back at all, not via `undo`, not by re-editing, since the old values are gone the moment the new ones are saved.
- [x] 105. `archive list` gains `--tag` (repeatable) and `--priority`, matching the filters `list`/`find` already have, plus `--sort {priority,due,created}` -- archived tasks are plain `Task` objects with the same fields, but `archive list` still has no way to narrow or reorder what it shows, even though `list`/`find` have had these filters for phases and an archive only grows over time.
- [x] 106. README documentation for items 104-105.

## Phase 16 — The last two listing commands catch up

Every roadmap item through Phase 15 is checked off (item 59 stays blocked
on the external decision noted there). Reading `cli.py` once more for
commands that do nearly the same thing but don't yet match surfaced two
more real gaps -- the last two listing commands that never picked up a
flag their closest sibling already has:

- [x] 107. `journal search <text>` gains `--limit N`, matching `journal list --limit` -- `journal list` already caps how many entries print at once, but `journal search`, which can just as easily return a long run of matches on a common word, has no equivalent way to cap its own output.
- [x] 108. `habit list` gains `--daily`/`--weekly` (mutually exclusive, the same flag definitions `habit add`/`habit edit` already use) to filter to just the habits of one frequency -- `habit list` has had no filter of any kind since it was added, even though every other `add`/`edit` pair in the tool already has a matching `list`/`find` filter for the field it introduces.
- [x] 109. README documentation for items 107-108.

## Phase 17 — Monthly recurrence

Every roadmap item through Phase 16 is checked off (item 59 stays blocked
on the external decision noted there), and that phase's own closing audit
found nothing left to fix in the "does sibling command X match sibling
command Y" vein -- the first time an audit has come up empty since that
pattern started. Rather than force a weaker version of the same search,
this phase looks for a different kind of gap: a genuinely common
real-world need the tool has never covered at all. Recurring tasks and
habits have only ever supported `daily`/`weekly` since the feature was
first built; `monthly` -- rent, a monthly review, a subscription renewal
-- is at least as common and has simply never been added:

- [x] 110. `--repeat` on `add`/`edit` gains `monthly` alongside `daily`/`weekly` -- a monthly task's next occurrence is due one calendar month later (same day of month, clamped to that month's last day if it's shorter -- Jan 31 rolls to Feb 28/29, not March 3), not a fixed 30-day delta, so it lands on the same date each month the way a real monthly bill or review does.
- [x] 111. `habit add`/`habit edit` gain `--monthly` alongside `--daily`/`--weekly`, with its own streak grace period (same calendar-month logic as item 110, not a fixed day count) -- a monthly habit currently has nowhere to go but a misleading `--weekly`.
- [x] 112. README documentation for items 110-111.

## Phase 18 — Yearly recurrence

Every roadmap item through Phase 17 is checked off (item 59 stays blocked
on the external decision noted there). Phase 17 added real calendar-month
arithmetic for `monthly` recurrence; `yearly` -- an anniversary, an annual
subscription renewal, a yearly review -- is the next most common
recurrence interval the tool still has no way to express, and the same
calendar-arithmetic approach extends to it almost for free:

- [x] 113. `--repeat` on `add`/`edit` gains `yearly` alongside `daily`/`weekly`/`monthly` -- a yearly task's next occurrence is due one calendar year later (same month and day, with Feb 29 rolling to Feb 28 in a non-leap year), via a new `_add_one_year()` helper alongside item 110's `_add_one_month()`. Update the SQLite `CHECK` constraint (`sqlite_storage.py` and its mirrored copy in `SCHEMA.md`) for the new value in this same item, not as an afterthought -- item 110 only caught that exact miss by testing against the real default backend by hand, not from the test suite.
- [x] 114. `habit add`/`habit edit`/`habit list` gain `--yearly` alongside `--daily`/`--weekly`/`--monthly`, with its own streak grace period reusing item 113's `_add_one_year()` -- a yearly habit currently has nowhere to go but a misleading `--monthly`, which would count anything short of 12 strict 30-day months as on time when a full year apart is what it should mean.
- [x] 115. README documentation for items 113-114.

## Phase 19 — Habits remember their best streak

Every roadmap item through Phase 18 is checked off (item 59 stays blocked
on the external decision noted there). The last four phases finished the
recurrence story; reading `storage.py`'s `Habit` model against what a
habit tracker is actually for turned up a real, separate gap that
recurrence has nothing to do with: a habit only ever remembers its
*current* streak. A missed check-in resets it to 1 and the memory of how
long the best run was is just gone -- there's no record of it anywhere,
even though that's one of the more motivating numbers a habit tracker
can show:

- [x] 116. `Habit` gains a `best_streak` field that `check_in_habit()` updates to the running maximum every time the current streak grows, and never lowers when the current streak resets -- shown alongside the current streak in `habit list`, `habit check`'s own confirmation line, and `onepact ui`'s Habits panel (all three display the same model, so all three need it, not just the first one touched). An existing `habits.json` with no `best_streak` field yet initializes it to that habit's current `streak` on first load, not to 0 -- a habit already at a streak of 5 shouldn't suddenly look like its best is 0.
- [x] 117. `stats`'s "Current streaks" section shows each habit's best streak alongside the current one too, matching `habit list` and the dashboard -- it's the same `h.best_streak` field item 116 already added, just one more place that was reading `h.streak` alone.
- [x] 118. README documentation for items 116-117.

## Phase 20 — A detail view for habits

Every roadmap item through Phase 19 is checked off (item 59 stays blocked
on the external decision noted there). Every other object the tool tracks
has a dedicated detail view alongside its compact list -- tasks have
`show <id>` next to `list`, journal entries have `journal show <id>` next
to `journal list` -- but habits have only ever had `habit list`'s
compact one-line-per-habit view. That line already carries name,
frequency, streak, and best streak, but it was never meant to carry
everything: a habit's `created_at` is nowhere in the CLI at all, and its
exact `last_checked` date is only ever shown when it happens to be
today -- check in on a habit yesterday and there is no way, short of
reading `habits.json` by hand, to see when that was.

- [x] 119. `habit show <name> [<name> ...]` -- a dedicated detail view for one or more habits (frequency, current streak, best streak, created, and last checked, or "(never)" if it's never been checked in), mirroring `show`/`journal show`'s own multi-name/blank-line-separated/per-name-error conventions rather than inventing a new one.
- [x] 120. README documentation for item 119.

## Phase 21 — Undo's own help text has been stale for a long time

Every roadmap item through Phase 20 is checked off (item 59 stays blocked
on the external decision noted there). This phase's own closing-audit
habit of cross-checking README against real `--help` output caught
something new: it had only ever checked README *against* `--help`,
never `--help` itself against what the code actually does. The
top-level `onepact --help` listing still describes `undo` as reverting
"the last destructive action (rm or migrate)" -- true back when `undo`
was first built, but `_record_undo()` has since been wired into `done`,
`edit`, `archive`, `journal edit`, `journal rm`, `habit edit`,
`habit rm`, and `habit check` too, across half a dozen different
phases, without this one summary line ever being updated to match. The
dedicated "Undo" prose each of those commands' own README sections
carries is accurate (confirmed while scoping this phase) -- it's only
this one `--help` one-liner, the first thing anyone actually runs
`onepact undo --help` or `onepact --help` to read, that's been wrong:

- [x] 121. Fix `undo`'s top-level `--help` summary to list every command it actually covers today (`rm`, `done`, `edit`, `migrate`, `archive`, `journal edit`/`rm`, `habit edit`/`rm`/`check`), and add a test asserting the exact text so a future command gaining undo support can't let this drift silently again the way it just did.
- [x] 122. Closing documentation audit for item 121.

## Phase 22 — A detail view for archived tasks

Every roadmap item through Phase 21 is checked off (item 59 stays blocked
on the external decision noted there). Phase 20 gave habits their own
`show`, closing the one place a parallel detail view was missing among
tasks/journal/habits; reading through the `archive` command turned up
the same shape of gap one level deeper -- `archive list` shows every
archived task in the same compact one-line format `list` uses, but once
a task is archived, `show <id>` can no longer find it at all (it only
ever reads the active store), and there's no `archive show` to replace
it. The only way to see an archived task's due date, tags, repeat
setting, or exact timestamps is opening `archive.json` by hand, exactly
the gap `habit show` closed for habits two phases ago:

- [x] 123. `archive show <id> [<id> ...]` -- a dedicated detail view for one or more archived tasks (status, priority, due, tags, repeat, created, completed), mirroring `show`'s own field set and `show`/`journal show`/`habit show`'s multi-id/dedupe/blank-line-separated/per-id-error conventions. Implementing this surfaced a real, separate bug along the way: `main()`'s bare-invocation auto-dispatch for `archive` (the trick that lets `onepact archive --days 5` work without spelling out `archive run`) silently rewrote `archive show 1` into `archive run show 1` because `_ARCHIVE_SUBCOMMANDS` only listed `run`/`list` -- fixed by adding `show` to that set, and added a test asserting `_ARCHIVE_SUBCOMMANDS`/`_JOURNAL_SUBCOMMANDS` always match the real command tree so a future subcommand added to either group can't silently repeat this.
- [x] 124. Closing documentation audit for item 123.

## Phase 23 — A way back from `config set`

Every roadmap item through Phase 22 is checked off (item 59 stays blocked
on the external decision noted there). The last three phases each gave
some object a detail view it was missing (`habit show`, `archive show`)
or fixed a documentation gap; reading `config` against that same "is
there a clean way back" lens turned up a different kind of asymmetry --
`config set <key> <value>` writes a value to `config.toml`, but there's
no `config unset <key>` to undo it. The only way back to a key's
built-in default today is hand-editing or deleting the file, and
deleting it loses every other key already set along with it:

- [x] 125. `config unset <key>` -- removes a key from `config.toml` (if it's there at all) so the next load falls back to its built-in default, leaving every other key untouched. Unsetting a key that was never explicitly set is a no-op success, not an error, since the default was already in effect either way. Implementing this surfaced a real gap in the CLI test suite's own isolation fixture: `_isolated_store` already redirects `set_config_value` to write into the test's `tmp_path` instead of the real data directory, but had nothing redirecting a brand-new `unset_config_value` the same way -- fixed in the same commit, not discovered later, since item 110's and item 123's own lessons about catching this kind of miss before it ships were still fresh.
- [x] 126. Closing documentation audit for item 125.

## Phase 24 — `export` learns the trick `import` already knew

Every roadmap item through Phase 23 is checked off (item 59 stays blocked
on the external decision noted there). Reading `export`/`import` against
each other rather than against a different command pair turned up an
asymmetry inside the same pair: `import <file>` has always inferred its
`--format` from the file's own `.json`/`.csv` extension, falling back to
an explicit `--format` only when the extension doesn't say -- but
`export` still requires `--format` on every call, even `export --output
tasks.csv`, where the extension already says exactly as much as it does
for `import`. One direction of this round trip learned the shortcut; the
other never did:

- [x] 127. `export`'s `--format` becomes optional, inferred from `--output`'s own extension the same way `import`'s already is from its file's -- `export -o tasks.csv` no longer needs a redundant `--format csv` repeating what the filename already says. An explicit `--format` still overrides the inference (needed for stdout, which has no filename to infer from, or to write JSON into a file not named `.json`). No `--output` and no `--format` -- or an `--output` whose extension isn't `.json`/`.csv` -- errors out the same way an unrecognized `import` extension without `--format` already does.
- [x] 128. Closing documentation audit for item 127.

## Phase 25 — `archive list` gets a `--limit`

Every roadmap item through Phase 24 is checked off (item 59 stays blocked
on the external decision noted there). `journal list`/`journal search`
gained `--limit` back in items 99/107 because a journal is an
append-only log that only ever grows -- unlike the active task list,
which stays bounded by the user's own habit of finishing or removing
things. Reading `archive` against that same reasoning turns up the
identical shape of log: `archive.json` is exactly as append-only (that's
the whole point of archiving instead of deleting), yet `archive list`
has no `--limit` of its own to cap a long-running archive's output:

- [x] 129. `archive list` gains `--limit N`, matching `journal list --limit`/`journal search --limit`'s own flag definition (same `_positive_int` type, same "Show at most this many" help text, same rejection of `0` and non-numeric values) -- applied after filtering and sorting, so it always caps to the first N of whatever order `--sort` produced, not N arbitrary ones.
- [ ] 130. Closing documentation audit for item 129.

---

When you reach the end of this list, don't leave it empty: propose the next
phase yourself, in this same format, based on what would make the tool
genuinely more useful — not filler.
