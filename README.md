# onepact

A local-first CLI for tasks, journaling, and daily review — built one small,
real increment at a time. See [ROADMAP.md](ROADMAP.md) for the running build
log and what's next, and [CHANGELOG.md](CHANGELOG.md) for what shipped when.
[SCHEMA.md](SCHEMA.md) designs the SQLite schema implemented by
`SqliteTaskStore` (`src/onepact/sqlite_storage.py`), which is the default
task storage backend as of this release; see
[Storage backend](#storage-backend) below.

## Why

One pact with yourself, kept one day at a time: no big-bang rewrite, no
scope creep — just a working tool that gets a little better every day.

## Install (development)

```bash
git clone https://github.com/prajwal2308/onepact.git
cd onepact
pip install -e .
```

Check it installed with `onepact --version`.

## Usage

```bash
onepact add "write the weekly review"
onepact add "renew passport" --priority high
onepact add "pay rent" --due 2026-09-01
onepact add "call the dentist" --due tomorrow
onepact add "mow the lawn" --tag home --tag chores --priority high
onepact add "take out the trash" --repeat weekly
onepact add "pay rent" --repeat monthly --due 2026-09-01
onepact add "renew passport" --repeat yearly --due 2026-09-01
onepact list
onepact list --tag home
onepact list --tag home --tag urgent
onepact list --priority high
onepact list --tag home --priority high
onepact list --sort due
onepact list --overdue
onepact tags
onepact find passport
onepact find passport --tag admin --priority high
onepact find passport --overdue
onepact find passport --sort due
onepact show 1
onepact show 1 2 3
onepact edit 1 "write and send the weekly review"
onepact edit 1 "write and send the weekly review" --due today
onepact edit 1 --priority high
onepact edit 1 --tag work --tag urgent
onepact edit 1 --repeat weekly
onepact done 1
onepact done 5
onepact done 2 3 4
onepact list --all
onepact rm 1
onepact rm 1 2 3
```

`find` searches task titles with a case-insensitive substring match; like
`list`, it hides completed tasks unless you pass `--all`. It also takes
the same `--tag <t>` (repeatable, narrows to tasks with all of them),
`--priority <p>`, `--overdue`, and `--sort {priority,due,created}`
`list` has (same defaults too — unsorted output is priority order), so
a title search can be filtered and ordered the same way a plain listing
can — `find passport --tag admin --priority high --overdue` combines
all four.

`list --tag <t>`, `--priority <p>`, and `--overdue` all combine — pass
several to narrow down further, e.g. `list --tag home --priority high`
shows only high-priority tasks tagged `home`. `--tag` is itself
repeatable (`--tag home --tag urgent`), narrowing to tasks carrying
*all* of the tags given, not just one.

`list --sort {priority,due,created}` controls ordering: `priority` (the
default) shows high-priority tasks first, `due` shows the soonest due
date first with undated tasks last, and `created` shows the oldest task
first.

`list --overdue` is shorthand for showing only past-due, unfinished
tasks — the same ones flagged `OVERDUE` in a regular `list`. A task due
today but not yet overdue gets its own `DUE TODAY` marker instead, in
`list`, `find`, and `show` — distinct from a task due later, which
shows its due date with no marker at all.

`tags` lists every tag currently in use, alphabetically, each with a
count of how many tasks carry it — useful for finding out what tags
exist before filtering `list --tag <t>` with one. Like `list`/`find`,
it excludes completed tasks unless you pass `--all`.

`show <id> [<id> ...]` prints full detail for one or more tasks —
status, priority, due date (with the same `OVERDUE`/`DUE TODAY`
markers `list`/`find` use), tags, repeat setting, and timestamps. Give
it more than one id to review several at once; each is printed in
turn with a blank line between them, and an unknown id is reported on
stderr without stopping the rest from being shown (exit code `1` if
any id was unknown, same convention `done`/`rm` follow). `show` only
ever reads, so there's nothing for `onepact undo` to reverse here.

`--due` accepts `today` and `tomorrow` as shorthand for the actual
date, on both `add` and `edit` — resolved to a real `YYYY-MM-DD` the
moment the command runs, not re-evaluated later. `edit`'s `--due` is
optional; leaving it out keeps the task's existing due date.

`edit <id>`'s `title` is optional too, and so is every flag
(`--due`/`--priority`/`--tag`/`--repeat`) — each one changes only the
field it names, and anything you don't pass is left exactly as it was.
`--tag` on `edit` replaces the task's tags with the ones you give it
(not add to them); pass it more than once to set several at once, the
same way `add --tag` does. Calling `edit <id>` with no title and no
flags at all is rejected rather than treated as a no-op save, since
there'd be nothing to change. Like `rm`, `edit` backs up `tasks.json`
before applying the change and records it in the undo log, so
`onepact undo` right after an `edit` restores every field it just
changed — not just one of them.

`--repeat {daily,weekly,monthly,yearly}` on `add` marks a task as
recurring, shown as `[repeat: daily]`/`[repeat: weekly]`/
`[repeat: monthly]`/`[repeat: yearly]` in `list` and `find`, and as a
`Repeat:` line in `show`. Running `done` on a recurring task marks it
done as usual and creates the next occurrence — same title, priority,
tags, and repeat setting — due one day (`daily`), one week (`weekly`),
one calendar month (`monthly`), or one calendar year (`yearly`) from
today. `monthly` lands on the same day of the month each time, not a
fixed 30-day delta — due the 31st rolls to the 28th (or 29th in a leap
year) in a shorter February, rather than spilling into March. `yearly`
lands on the same month and day each time; the one date that doesn't
exist every year, Feb 29, rolls to Feb 28 when the next year isn't a
leap year.

`done` takes more than one id at a time (`done 2 3 4`), marking each
one done and reporting it on its own line — a recurring task among
them still gets its own "Created #N" line for its next occurrence. An
id that doesn't exist is reported on stderr without stopping the rest
from being processed; the exit code is `1` if any id was unknown, but
every id that did exist is still marked done either way.

Like `rm`, `done` backs up the active store before its first
successful completion, so `onepact undo` right after a `done` (single
id or several) un-marks them, and for a recurring task also removes
the next occurrence that `done` created — the whole store goes back to
exactly how it looked right before the command ran.

`rm` takes more than one id too (`rm 1 2 3`), same as `done` — each
id is removed and reported on its own line, backed up and saved once
for the whole batch rather than once per id, and an unknown id doesn't
stop the rest from being removed (exit code `1` if any was unknown,
but everything that did exist is still gone and backed up). `onepact
undo` right after a multi-id `rm` brings all of them back in one go,
the same as it would for a single one.

Tasks are stored in `~/.onepact/onepact.db` (SQLite) by default; see
[Storage backend](#storage-backend) for how to use JSON instead.

## Storage backend

```bash
onepact config set backend sqlite   # default
onepact config set backend json
onepact migrate json-to-sqlite
```

Tasks are stored either as a SQLite database (`~/.onepact/onepact.db`,
schema: [SCHEMA.md](SCHEMA.md)) or as JSON (`~/.onepact/tasks.json`),
controlled by the `backend` config key — `sqlite` is the default, `json`
is kept for compatibility with earlier releases. The first time the
sqlite backend is used and `onepact.db` doesn't exist yet, any tasks
already in `tasks.json` are copied over automatically, so upgrading
doesn't strand existing data behind a manual step. After that first copy
the two stores are independent — further changes to one aren't reflected
in the other, so switching `backend` back and forth won't merge them.

`onepact migrate json-to-sqlite` does the same copy explicitly and on
demand: it's a copy, not a move (`tasks.json` is untouched either way),
and it refuses to run again once `onepact.db` already has tasks in it, so
it can't accidentally double up or overwrite data. It always reads from
the JSON store and writes to the SQLite store by name, regardless of
which backend is currently active.

## Export & import

```bash
onepact export --format json
onepact export --format csv
onepact export --output backup.json
onepact export -o tasks.csv
onepact import backup.json
onepact import tasks.csv
onepact import some-file --format json

onepact export --what journal -o journal-backup.json
onepact export --what habits -o habits-backup.json
onepact export --what archive -o archive-backup.json
onepact import journal-backup.json --what journal
onepact import habits-backup.json --what habits
onepact import archive-backup.json --what archive
```

`export` prints every task from whichever backend is currently active as
JSON or CSV; add `--output`/`-o <file>` to write to a file instead of
stdout. The `json` format is the same array-of-objects shape as
`tasks.json`, so it's a full-fidelity dump of every field. The `csv`
format has one row per task with a header
(`id,title,priority,due,done,done_at,created_at,tags,repeat`); `tags` are
joined with `;` since a task can have several and CSV already uses `,`
as its own delimiter.

`import <file>` reads tasks back from a file `export` produced (or any
file in the same shape) and adds them to whichever backend is currently
active, so `export` and `import` round-trip a task list. The format is
inferred from the file's `.json`/`.csv` extension, or set explicitly with
`--format`. Every field carries over except `id` — each imported task
gets a fresh one from the active store, so importing never overwrites or
collides with tasks you already have; run it against an empty store (or
a fresh backend) if you want an exact restore, including ids.

`export`'s `--format` is optional too, the same way `import`'s already
was: when you write to a file, it's inferred from `--output`'s own
`.json`/`.csv` extension, so `export -o tasks.csv` needs no separate
`--format csv` repeating what the filename already says. `--format`
still wins when you pass it explicitly (useful for writing JSON to a
file that isn't named `.json`, or to stdout, which has no filename to
infer from at all). An unrecognized extension with no `--format` errors
out the same way an unrecognized import extension does, naming both
ways to fix it.

`--what {tasks,journal,habits,archive}` on both `export` and `import`
picks what to back up — it defaults to `tasks`, so every command above
keeps working unchanged. `--what journal` covers `journal.json` (CSV
header `id,body,created_at,task_id,tags`); `--what habits` covers
`habits.json` (CSV header
`name,frequency,streak,best_streak,created_at,last_checked`).
Journal entries behave like tasks on import — each gets a fresh `id`, so
nothing is ever overwritten. Habits are identified by name, not an id, so
importing a habit whose name you already have skips it (reported on
stderr) rather than overwriting or duplicating it; everything else in
the file still imports normally.

`--what archive` covers `archive.json` — same fields and CSV header as
tasks, since an archived task is just a task. Importing into the
archive never touches the active task list; the imported tasks get
fresh ids scoped to the archive's own existing contents, same "append,
never overwrite" rule the other `--what` values follow.

## Archiving

```bash
onepact archive
onepact archive --days 60
onepact archive list
onepact archive list --tag home --priority high
onepact archive list --sort due
onepact archive list --limit 20
onepact archive show 1
onepact archive show 1 2
```

`archive` moves completed, non-recurring tasks out of the active task
list and into `~/.onepact/archive.json`, so `list`/`find`/`show` don't
just grow forever but you don't lose the history either. Only tasks
that are done, aren't recurring, and have been done for at least
`--days` (default 30) qualify; a recurring task is never archived even
once marked done, since that completed instance is the record of a
past occurrence, not clutter. Running `archive` again later appends
any newly-qualifying tasks to the same `archive.json` rather than
overwriting it. Like `rm`/`migrate`, it backs up the active store (and
`archive.json` itself, if it already existed) first, so `onepact undo`
right after an `archive` reverses both halves of the move together:
the tasks come back into the active list and `archive.json` is
restored to whatever it held immediately before that run.

`archive list` prints every archived task, one line each, in the same
format the plain `list` already uses -- the only way to see what's in
`archive.json` without opening it by hand. It takes the same `--tag`
(repeatable, narrows to tasks with all of them), `--priority`, and
`--sort {priority,due,created}` `list`/`find` already have, so a
growing archive can still be narrowed and reordered the same way an
active list can. `--limit N` caps the output to the first N tasks after
filtering and sorting, matching `journal list --limit`/
`journal search --limit` -- an archive is an append-only log of
everything ever done, exactly like the journal, and can just as easily
grow long enough that a single run's output is more than you want to
scroll through. There's no `--all` (every archived task is already
done -- that's what qualified it for archiving) or `--overdue`
(an archived task's due date is historical, and `is_overdue()` already
excludes done tasks, so it would never match). `archive list` is
read-only either way: it never touches the active task list or writes
anything. (`archive` on its own is shorthand for `archive run`, which
is what actually moves tasks; spelling it out explicitly also works.)

`archive show <id> [<id> ...]` prints one archived task's full detail
-- status, priority, due, tags, repeat, created, and completed -- the
same fields the active `show` prints, since once a task is archived
`show <id>` itself can no longer find it: it only ever reads the active
store, and the whole point of archiving is moving a task out of that
store. `archive list`'s one-line-per-task view was never meant to carry
everything either, same as `habit list`'s own compact view wasn't,
so this is the one place to see an archived task's due date or exact
timestamps without opening `archive.json` by hand. Like `show`/
`journal show`/`habit show`, it takes more than one id at a time,
printing each on its own and separating multiple with a blank line, and
an unknown id is reported without stopping the rest from printing (exit
code `1` if any id was unknown). Read-only, so there's nothing for
`onepact undo` to reverse here.

## Data & backups

Everything onepact stores lives under `~/.onepact/`:

| Path                    | What it is                                              |
| ------------------------ | -------------------------------------------------------- |
| `onepact.db`             | Tasks, if `backend` is `sqlite` (the default)             |
| `tasks.json`              | Tasks, if `backend` is `json`                             |
| `journal.json`            | Journal entries — always JSON, regardless of `backend`    |
| `habits.json`              | Habits — always JSON, regardless of `backend`            |
| `archive.json`              | Tasks moved out by `archive` — always JSON               |
| `config.toml`              | Settings written by `config set` (or edited by hand)     |
| `backups/`                 | Timestamped snapshots made before `edit`/`done`/`rm`/`migrate`/`archive`/`journal rm`/`habit rm`/`habit check`/`journal edit`/`habit edit` write |
| `.undo.json`                | Pointer used by `undo`; managed automatically             |

```bash
onepact undo
```

`edit`, `done`, `rm`, `migrate json-to-sqlite`, `archive`, `journal rm`,
`habit rm`, `habit check`, `journal edit`, and `habit edit` all copy
the file they're about to overwrite into `~/.onepact/backups/`
(timestamped) before writing, so a mistaken edit, completion, removal,
migration, archive run, or check-in always has a copy to recover from.
Nothing is backed up the first time any of these commands runs against
a fresh data directory — there's nothing there yet to protect, and
`habit check` specifically also skips the backup when every habit it
was given was already checked in today, since nothing actually
changed.

`onepact undo` reverts whichever of those ten was run most recently,
restoring whatever it backed up. It's a single-level undo: only the
very last reversible action can be undone, so running `undo` twice in
a row (with nothing destructive in between) reports "Nothing to undo"
the second time rather than reaching further back — even if older
backups are still sitting in `backups/` from earlier in the day.

These automatic backups protect against a bad `edit`, `done`, `rm`,
`migrate`, `archive`, `journal rm`, `habit rm`, `habit check`,
`journal edit`, or `habit edit`, but they live inside `~/.onepact/`
itself, so they're no help if that whole directory is lost, moved, or
corrupted. For real disaster recovery, use
[`export`](#export--import) to write a copy of your tasks somewhere
else entirely — a synced folder, another drive, version control — on
whatever cadence matters to you; `import` brings it back on a fresh
install or after a real loss, not just a single bad command.

Set `ONEPACT_HOME` to point onepact at a different directory instead of
`~/.onepact` — every file in the table above moves with it. Useful for
keeping separate profiles (work vs. personal) or trying something out
in a scratch directory without passing `--data-dir` on every command:

```bash
export ONEPACT_HOME=~/.onepact-work
onepact list   # reads/writes ~/.onepact-work instead
```

An unset or empty `ONEPACT_HOME` falls back to the regular `~/.onepact`.

## Configuration

```bash
onepact config show
onepact config set priority high
onepact config unset priority
```

`config show` prints the current configuration; `config set <key> <value>`
writes a value to `~/.onepact/config.toml` (creating it if needed) and
rejects unknown keys, or invalid values for a known key (`priority` must
be `low`/`med`/`high`, `backend` must be `sqlite`/`json`) — nothing is
written on an invalid `set`. Supported keys: `priority` — the default
`add` uses when `--priority` is omitted (an explicit `--priority` still
wins) — and `backend` — which task store `onepact` uses, see
[Storage backend](#storage-backend). `config unset <key>` removes a key
from the file, falling back to its built-in default (`med` for
`priority`, `sqlite` for `backend`) on the next load — the way back from
a `config set` without hand-editing or deleting the file (which would
also lose any other key already set). Unsetting a key that was never
explicitly set is a no-op success, not an error, since the default was
already in effect either way. You can also edit the file directly:

```toml
# ~/.onepact/config.toml
priority = "high"
backend = "json"
```

## Color

`list`, `find`, `show`, `journal list`, and `journal search` colorize
priorities, `OVERDUE`/`DUE TODAY`, tags, `repeat`, and linked-task markers when
standard output is a real terminal. Color is off automatically when
output is piped or redirected, and can be turned off on a terminal too
by setting the `NO_COLOR` environment variable (to any value, including
empty — see [no-color.org](https://no-color.org)). There's no separate
`--color`/`--no-color` flag; it's autodetected.

## Journaling

```bash
onepact journal "wrote the weekly review"
onepact journal "drafted the proposal" --task 1
onepact journal "fixed the deploy script" --tag work
onepact journal
onepact journal list
onepact journal list --limit 5
onepact journal list --tag work
onepact journal list --tag work --tag urgent
onepact journal show 1
onepact journal show 1 2 3
onepact journal edit 1
onepact journal edit 1 --tag work --tag urgent
onepact journal edit 1 --task 2
onepact journal search proposal
onepact journal search proposal --tag work
onepact journal search proposal --limit 5
onepact journal rm 1
onepact journal rm 1 --yes
onepact journal rm 1 2 3 --yes
onepact journal tags
```

Journal entries are free-form, timestamped notes, separate from tasks.
Run `onepact journal "text"` to append one directly, or `onepact journal`
with no text to open `$EDITOR` (falling back to `$VISUAL`, then `vi`) for
something longer — an empty entry, whether from a closed editor or from
`journal "   "`, is discarded rather than saved.

Add `--task <id>` to link an entry to an existing task (rejected if the
task doesn't exist); `journal list` and `journal show` display the link
when present. Add `--tag <t>` (repeatable) to tag an entry, same as
tasks; `journal list --tag <t>` filters to entries with that tag, and
`--tag` is repeatable there too (`--tag work --tag urgent` narrows to
entries with all of them), same as `list --tag` for tasks.
`journal list` shows entries most recent first, one line each,
optionally capped with `--limit N`. `journal show <id> [<id> ...]`
prints one or more entries' full bodies -- give it more than one id to
review several at once, each printed in turn with a blank line between
them, same as `show` does for tasks. `journal edit <id>` opens that entry's existing body
in `$EDITOR` so you can fix it in place -- the id and timestamp always
stay the same; an empty result aborts the whole edit without saving
anything, same as leaving a new entry blank. Add `--tag` (repeatable)
to replace the entry's tags, or `--task <id>` to change which task
it's linked to (rejected for an unknown id, checked before `$EDITOR`
even opens) -- either or both combine with the body edit in the same
call; omit them and the existing tags/link carry over untouched. Like
`edit`, it backs up `journal.json` before saving and records it in the
undo log, so `onepact undo` right after a `journal edit` restores the
body, tags, and task link together.
`journal search <text>` does a case-insensitive substring search across entry bodies,
most recent match first; it also takes the same `--tag <t>` (repeatable,
narrows to entries with all of them) and `--limit N` `journal list` has,
so a body search can be narrowed by tag and capped the same way a plain
listing can -- `--limit` applies after `--tag`, so it always caps the
final, already-filtered result rather than the full match list.
`journal rm <id>` asks for confirmation before
deleting; pass `--yes` (or `-y`) to skip the prompt. Like `rm`, it backs
up `journal.json` first, so `onepact undo` right after a `journal rm`
brings the entry back. It also takes more than one id at a time, same
as `rm`: each is confirmed and removed on its own, backed up once for
the whole batch, and declining one (or an unknown id) skips just that
one without stopping the rest. `journal tags` lists every tag
currently in use across journal entries, alphabetically, each with a
count of how many entries carry it — the same thing `tags` does for
tasks, useful for finding out what tags exist before filtering
`journal list --tag <t>`/`journal search <text> --tag <t>` with one.
Unlike `tags`, there's no `--all` flag: journal entries don't have a
done/not-done state to filter by, so every entry's tags always count.

Entries are stored as JSON in `~/.onepact/journal.json`, separate from
`tasks.json`.

## Habits

```bash
onepact habit add "exercise" --daily
onepact habit add "review inbox" --weekly
onepact habit add "pay rent" --monthly
onepact habit add "renew passport" --yearly
onepact habit check "exercise"
onepact habit check "exercise" "reading"
onepact habit edit "exercise" "workout"
onepact habit edit "workout" --weekly
onepact habit show "workout"
onepact habit show "workout" "reading"
onepact habit list
onepact habit list --daily
onepact habit rm "workout"
onepact habit rm "exercise" "reading"
```

`habit add <name>` creates a new habit to track, with exactly one of
`--daily`/`--weekly`/`--monthly`/`--yearly` saying how often you
intend to check in on it. A name can only be added once; adding it
again errors out rather than creating a second habit with the same
name, since name is how every habit command refers to one.

`habit check <name> [<name> ...]` marks today's occurrence of one or
more habits done, increasing each one's streak by one; checking the
same habit again later the same day doesn't count it twice (reported
as "already checked in today" rather than an error). If too much time
has passed since the last check-in — more than a day for a `--daily`
habit, more than a week for `--weekly`, more than a calendar month for
`--monthly`, or more than a calendar year for `--yearly` (the same
calendar-aware arithmetic a `--repeat monthly`/`--repeat yearly` task's
next occurrence uses, not a fixed day count — a late check-in into a
short February isn't judged the same as one into a longer month, and a
year apart is judged by the calendar rather than a day count that
would vary with leap years) — the streak resets to 1 instead of
continuing, since the streak was already broken. A habit also tracks
its *best* streak — the highest it's ever reached — separately from
the current one; a missed check-in resets the current streak but never
lowers the best, so a slip doesn't erase the memory of the longest run.
`habit check`'s own confirmation line shows both, e.g. "streak is now
3 (best: 12)". Each name
is reported on its own line, and an unknown name doesn't stop the rest
from being checked in (exit code `1` if any name was unknown, but
every name that did exist is still checked in either way). Like `done`,
it backs up `habits.json` before the first actual check-in in a call
(one already checked in today changes nothing, so it alone triggers no
backup) and records it in the undo log, so `onepact undo` right after
a `check` — single name or several — restores every streak and
`last_checked` it just changed.

`habit edit <name> [<new-name>]` renames a habit, keeping its frequency
and streak exactly as they were -- only the name changes. Renaming to
a name another habit already has errors out instead of merging them.
`new-name` is optional, and so is `--daily`/`--weekly`/`--monthly`/
`--yearly` (mutually exclusive, same as on `habit add`) to change the
habit's frequency without renaming it; pass both to rename and change
frequency in one call. Either way the streak and check-in history
carry over untouched.
Calling `habit edit <name>` with no new name and no frequency flag is
rejected rather than treated as a no-op, since there'd be nothing to
change. Like `edit`, it backs up `habits.json` before saving and
records it in the undo log, so `onepact undo` right after a
`habit edit` restores the name and frequency it just changed.

`habit show <name> [<name> ...]` prints one habit's full detail --
frequency, current streak, best streak, when it was created, and when
it was last checked in (or "(never)" if it hasn't been yet) -- the one
piece of a habit's history `habit list`'s compact one-line-per-habit
view leaves out: the exact date of the last check-in on any day other
than today. Like `show`/`journal show`, it takes more than one name at
a time, printing each on its own and separating multiple with a blank
line, and an unknown name is reported without stopping the rest from
printing (exit code `1` if any name was unknown).

`habit list` shows every habit's name, frequency, current streak, and
best streak, flagging whichever ones you've already checked in on
today. Add `--daily`, `--weekly`, `--monthly`, or `--yearly` (mutually
exclusive, same flags `habit add`/`habit edit` already use) to show
only the habits of one frequency; "No habits." prints either way if
nothing matches, whether that's because the filter excluded everything
or because there are no habits at all.

`habit rm <name>` removes a habit (and its streak) after asking you to
confirm; `--yes`/`-y` skips the prompt. Like `rm`, it backs up
`habits.json` first, so `onepact undo` right after a `habit rm` brings
the habit back with its streak and check-in history intact. It also
takes more than one name at a time, same as `rm`: each is confirmed
and removed on its own, backed up once for the whole batch, and
declining one (or an unknown name) skips just that one without
stopping the rest.

Habits are stored as JSON in `~/.onepact/habits.json`, separate from
tasks and journal entries.

## Daily review

```bash
onepact review
onepact review --since yesterday
```

One view for the start of your day: your overdue, unfinished tasks,
then separately, the tasks due today but not yet overdue (both sorted
the same way `list` sorts them), every habit with its current and best
streak and whether you've checked in on it today, and your single most recent
journal entry. Each section prints its own message when it has nothing
to show, so `review` always has the same shape whether you're just
getting started or have months of data.

`--since yesterday` is for catching up after a day away: it broadens
the journal section from just the single most recent entry to every
entry from yesterday or today, most recent first. The overdue/due-today
tasks and habits sections don't change — they already show everything
relevant regardless of how long it's been.

## Stats

```bash
onepact stats
onepact stats --weekly
```

Three numbers at a glance: how many tasks you've completed in the last
7 days, every habit's current and best streak, and how many journal
entries you've written in the last 7 days. "Last 7 days" is a rolling
window ending today (not the calendar week), the same style `review
--since yesterday` already uses.

`--weekly` adds a `(last week: N)` comparison next to the tasks-completed
and journal-entries numbers, using that same rolling-window style shifted
back one week — useful for noticing whether you're trending up or down
rather than just seeing one snapshot. Habit streaks aren't compared this
way, since a streak is already a running count rather than a per-week
number.

## Terminal UI

```bash
onepact ui
```

A full-screen dashboard on top of the regular commands, not a
replacement for them — every command above keeps working exactly as
it does today. `ui` shows three panels: Tasks (unfinished tasks, same
info as `list`), Habits (name, frequency, current streak, and best
streak), and Journal (your 5 most recent entries). Side by side on a wide terminal,
stacked on a narrow one.

`Tab`/`Shift+Tab` move focus between panels (the focused one's title
is highlighted); `↑`/`↓` or `j`/`k` move the selection within whichever
panel has focus; `q` quits. `space`/`enter` acts on whatever's
selected: on the Tasks panel, marks the task done (including creating
a recurring task's next occurrence); on the Habits panel, checks in
the habit. Both write through to the real store right away, same as
`onepact done`/`onepact habit check`. On the Journal panel, `a`/`A`
opens `$EDITOR` to write a new entry (same as the no-args `onepact
journal` command), handing the terminal back to the dashboard once you
save and close it. Each of these is specific to its own panel —
`space`/`enter` does nothing on the Journal panel, and `a`/`A` does
nothing on the Tasks or Habits panels.

Tasks and habits are colored the same way the plain commands already
color them — priority (red/yellow/blue), overdue in red, due today in
cyan, a habit's streak in magenta, green once checked in today — so
the dashboard looks like the same tool rather than introducing its own
palette. Respects `NO_COLOR` the same way the rest of `onepact` does.

If your terminal can't run `ui` at all (no real terminal attached,
e.g. piped output), it prints a one-line error and exits instead of
a raw traceback. If it's just too small for the layout, it shows a
"Terminal too small" message with the current and required size
instead of a garbled screen — resize the window and it recovers on
its own, no need to restart.

## Daily habits & review workflow

Habits, journaling, and daily review are meant to be used together,
day after day:

```bash
# once, when you start tracking a habit
onepact habit add "exercise" --daily
onepact habit add "weekly planning" --weekly

# each morning
onepact review

# through the day, as you do things
onepact habit check "exercise"
onepact journal "felt good about the standup today"

# after a day (or more) away from onepact
onepact review --since yesterday

# every so often, to see how it's going
onepact stats
```

`review` is the thing to run first: it surfaces anything overdue,
shows every habit's streak so you know what still needs a check-in
today, and reminds you what you last journaled. Check habits off and
journal as you go through the day — neither depends on the other
having happened first. If a day or more slips by without opening
onepact, `review --since yesterday` catches you up on everything you
journaled instead of just the latest entry, and the next `habit check`
will say plainly if a streak broke rather than quietly pretending it
didn't. `stats` is for zooming out occasionally — a quick read on
whether tasks are actually getting done, streaks are holding, and
journaling is happening regularly, without re-reading everything by
hand.

## Shell completion

```bash
# bash, for your current session
source <(onepact completion bash)

# bash, permanently (adjust the path for your system)
onepact completion bash > /etc/bash_completion.d/onepact

# zsh (somewhere on your $fpath, then restart your shell)
onepact completion zsh > ~/.zsh/completions/_onepact
```

Tab-completes top-level commands (`onepact d<TAB>` → `done`) and, one
level deeper, each command group's own subcommands (`onepact journal
<TAB>` → `add edit list rm search show tags`; same for `habit`,
`config`, and `archive`). It doesn't complete flag values. The script
is generated from `onepact`'s actual command set each time you run
`completion`, so it can't go stale the way a hand-copied one would as
commands are added.

## Development

```bash
pip install -e . pytest pytest-cov ruff mypy
pytest -q
ruff check src tests
mypy
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the project structure and
what to check before opening a change.

## Status

Early days — see [ROADMAP.md](ROADMAP.md) for the current phase and what's
planned next.
