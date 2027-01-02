from __future__ import annotations

import argparse
import csv
import io
import json
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from pathlib import Path

from onepact import ui
from onepact.color import colorize, should_color
from onepact.config import (
    BACKENDS,
    DEFAULTS,
    SUPPORTED_KEYS,
    load_config,
    set_config_value,
    unset_config_value,
)
from onepact.editor import read_entry_from_editor as _read_entry_from_editor
from onepact.sqlite_storage import SqliteTaskStore
from onepact.storage import (
    DEFAULT_PRIORITY,
    PRIORITIES,
    REPEATS,
    Entry,
    Habit,
    HabitStore,
    JournalStore,
    Task,
    TaskStore,
    check_in_habit,
    complete_task,
    is_due_today,
    is_overdue,
    priority_rank,
)


def _onepact_version() -> str:
    try:
        return _pkg_version("onepact")
    except PackageNotFoundError:
        return "unknown"


def _examples(*commands: str) -> str:
    """Formats a man-page-style "Examples:" block for a subparser's
    `epilog`. Pair with `formatter_class=argparse.RawDescriptionHelpFormatter`
    so argparse doesn't rewrap or collapse the indentation.
    """
    lines = "\n".join(f"  {c}" for c in commands)
    return f"Examples:\n{lines}"


_DUE_SHORTHANDS = {"today": 0, "tomorrow": 1}


def _parse_due(value: str) -> str:
    if value in _DUE_SHORTHANDS:
        return value
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid due date {value!r}, expected YYYY-MM-DD, 'today', or 'tomorrow'"
        ) from None
    return value


def _positive_int(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        n = None
    if n is None or n < 1:
        raise argparse.ArgumentTypeError(
            f"invalid value {value!r}, expected a positive integer"
        )
    return n


def _get_task_store() -> TaskStore | SqliteTaskStore:
    """Returns the active task store for the `backend` config key (default
    sqlite). The first time sqlite is selected and its database doesn't
    exist yet, any existing JSON tasks are copied over automatically so
    switching the default doesn't strand data behind an explicit `migrate`
    -- same copy semantics as cmd_migrate, and tasks.json is left as is.
    """
    if load_config()["backend"] == "json":
        return TaskStore()
    sqlite_store = SqliteTaskStore()
    if not sqlite_store.path.exists():
        json_tasks = TaskStore().load()
        if json_tasks:
            sqlite_store.save(json_tasks)
    return sqlite_store


def _backup_file(path: Path) -> Path | None:
    """Copies `path` into a timestamped file under its parent's `backups/`
    directory before a destructive operation (`rm`, `migrate`) overwrites
    it. A no-op, returning None, if `path` doesn't exist yet -- there's
    nothing to protect.
    """
    if not path.exists():
        return None
    backup_dir = path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    backup_path = backup_dir / f"{path.name}.{timestamp}.bak"
    shutil.copy2(path, backup_path)
    return backup_path


_UNDO_LOG_FILE = ".undo.json"


def _record_undo(data_dir: Path, entries: list[tuple[Path, Path | None]]) -> None:
    """Points the single-level undo log at every file this destructive
    operation touched, as `(target, backup)` pairs -- `backup` is `None`
    when `target` didn't exist before the operation, so `undo` deletes
    it instead of restoring it from a backup that was never made.
    Overwrites whatever the log previously pointed at -- only the most
    recent reversible action is ever undoable, across however many
    files it touched.
    """
    log_path = data_dir / _UNDO_LOG_FILE
    log_path.write_text(
        json.dumps(
            {
                "entries": [
                    {"target": str(target), "backup": str(backup) if backup else None}
                    for target, backup in entries
                ]
            }
        ),
        encoding="utf-8",
    )


def cmd_add(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    tags = list(dict.fromkeys(args.tags or []))
    priority = args.priority or load_config()["priority"]
    task = Task(
        id=store.next_id(tasks),
        title=args.title,
        priority=priority,
        due=_resolve_due(args.due),
        tags=tags,
        repeat=args.repeat,
    )
    tasks.append(task)
    store.save(tasks)
    print(f"Added #{task.id}: {task.title}")
    return 0


_PRIORITY_COLOR = {"high": "red", "med": "yellow", "low": "blue"}


def _format_task_line(t: Task, today: str, color: bool = False) -> str:
    mark = "x" if t.done else " "
    priority = colorize(f"({t.priority})", _PRIORITY_COLOR[t.priority], enabled=color)
    line = f"[{mark}] #{t.id} {priority} {t.title}"
    if t.due:
        line += f" [due {t.due}]"
        if is_overdue(t, today):
            line += colorize(" OVERDUE", "red", "bold", enabled=color)
        elif is_due_today(t, today):
            line += colorize(" DUE TODAY", "cyan", "bold", enabled=color)
    if t.tags:
        line += colorize(f" [tags: {', '.join(t.tags)}]", "cyan", enabled=color)
    if t.repeat:
        line += colorize(f" [repeat: {t.repeat}]", "magenta", enabled=color)
    return line


def cmd_list(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    if not args.all:
        tasks = [t for t in tasks if not t.done]
    if args.tags:
        tasks = [t for t in tasks if all(tag in t.tags for tag in args.tags)]
    if args.priority:
        tasks = [t for t in tasks if t.priority == args.priority]
    today = _today().isoformat()
    if args.overdue:
        tasks = [t for t in tasks if is_overdue(t, today)]
    if not tasks:
        print("No tasks.")
        return 0
    if args.sort == "due":
        tasks.sort(key=lambda t: (t.due is None, t.due or "", t.id))
    elif args.sort == "created":
        tasks.sort(key=lambda t: (t.created_at, t.id))
    else:
        tasks.sort(key=lambda t: (priority_rank(t.priority), t.id))
    color = should_color()
    for t in tasks:
        print(_format_task_line(t, today, color))
    return 0


def cmd_find(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    if not args.all:
        tasks = [t for t in tasks if not t.done]
    query = args.text.lower()
    matches = [t for t in tasks if query in t.title.lower()]
    if args.tags:
        matches = [t for t in matches if all(tag in t.tags for tag in args.tags)]
    if args.priority:
        matches = [t for t in matches if t.priority == args.priority]
    today = _today().isoformat()
    if args.overdue:
        matches = [t for t in matches if is_overdue(t, today)]
    if not matches:
        print("No matching tasks.")
        return 0
    if args.sort == "due":
        matches.sort(key=lambda t: (t.due is None, t.due or "", t.id))
    elif args.sort == "created":
        matches.sort(key=lambda t: (t.created_at, t.id))
    else:
        matches.sort(key=lambda t: (priority_rank(t.priority), t.id))
    color = should_color()
    for t in matches:
        print(_format_task_line(t, today, color))
    return 0


def cmd_tags(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    if not args.all:
        tasks = [t for t in tasks if not t.done]
    counts: dict[str, int] = {}
    for t in tasks:
        for tag in t.tags:
            counts[tag] = counts.get(tag, 0) + 1
    if not counts:
        print("No tags.")
        return 0
    for tag in sorted(counts):
        print(f"{tag} ({counts[tag]})")
    return 0


def cmd_show(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    today = _today().isoformat()
    color = should_color()
    ok = True
    first = True
    for task_id in dict.fromkeys(args.id):
        t = next((t for t in tasks if t.id == task_id), None)
        if t is None:
            print(f"No task with id {task_id}", file=sys.stderr)
            ok = False
            continue
        if not first:
            print()
        first = False
        print(f"#{t.id} {t.title}")
        status = "done" if t.done else "pending"
        print(f"Status: {colorize(status, 'green' if t.done else 'yellow', enabled=color)}")
        print(f"Priority: {colorize(t.priority, _PRIORITY_COLOR[t.priority], enabled=color)}")
        due_line = f"Due: {t.due}" if t.due else "Due: (none)"
        if t.due and is_overdue(t, today):
            due_line += colorize(" (OVERDUE)", "red", "bold", enabled=color)
        elif t.due and is_due_today(t, today):
            due_line += colorize(" (DUE TODAY)", "cyan", "bold", enabled=color)
        print(due_line)
        print(f"Tags: {', '.join(t.tags) if t.tags else '(none)'}")
        print(f"Repeat: {t.repeat}" if t.repeat else "Repeat: (none)")
        print(f"Created: {t.created_at}")
        if t.done_at:
            print(f"Completed: {t.done_at}")
    return 0 if ok else 1


def cmd_done(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    backup_path = None
    any_succeeded = False
    ok = True
    for task_id in dict.fromkeys(args.id):
        result = complete_task(tasks, task_id, _today())
        if result is None:
            print(f"No task with id {task_id}", file=sys.stderr)
            ok = False
            continue
        if not any_succeeded:
            backup_path = _backup_file(store.path)
        any_succeeded = True
        completed, next_task = result
        print(f"Marked #{completed.id} done.")
        if next_task is not None:
            print(
                f"Created #{next_task.id}: {next_task.title} "
                f"[due {next_task.due}] (next {completed.repeat} occurrence)"
            )
    if any_succeeded:
        store.save(tasks)
        if backup_path is not None:
            print(f"Backed up previous data to {backup_path}")
            _record_undo(store.data_dir, [(store.path, backup_path)])
    return 0 if ok else 1


def cmd_edit(store: TaskStore, args: argparse.Namespace) -> int:
    if (
        args.title is None
        and args.due is None
        and args.priority is None
        and args.tags is None
        and args.repeat is None
    ):
        print("Nothing to edit: pass a new title or at least one flag.", file=sys.stderr)
        return 1
    tasks = store.load()
    for t in tasks:
        if t.id == args.id:
            backup_path = _backup_file(store.path)
            if args.title is not None:
                t.title = args.title
            if args.due is not None:
                t.due = _resolve_due(args.due)
            if args.priority is not None:
                t.priority = args.priority
            if args.tags is not None:
                t.tags = list(dict.fromkeys(args.tags))
            if args.repeat is not None:
                t.repeat = args.repeat
            store.save(tasks)
            print(f"Edited #{t.id}: {t.title}")
            if backup_path is not None:
                print(f"Backed up previous data to {backup_path}")
                _record_undo(store.data_dir, [(store.path, backup_path)])
            return 0
    print(f"No task with id {args.id}", file=sys.stderr)
    return 1


def cmd_journal(store: JournalStore, args: argparse.Namespace) -> int:
    if args.text is not None:
        body = args.text
    else:
        try:
            body = _read_entry_from_editor()
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"Could not open editor: {exc}", file=sys.stderr)
            return 1
    body = body.strip()
    if not body:
        print("Empty entry, nothing journaled.", file=sys.stderr)
        return 1
    task_id = args.task
    if task_id is not None and not any(t.id == task_id for t in _get_task_store().load()):
        print(f"No task with id {task_id}", file=sys.stderr)
        return 1
    tags = list(dict.fromkeys(args.tags or []))
    entries = store.load()
    entry = Entry(id=store.next_id(entries), body=body, task_id=task_id, tags=tags)
    entries.append(entry)
    store.save(entries)
    suffix = f" (linked to task #{task_id})" if task_id is not None else ""
    print(f"Journaled #{entry.id}{suffix}")
    return 0


def _format_entry_line(e: Entry, color: bool = False) -> str:
    first_line = e.body.splitlines()[0] if e.body else ""
    line = f"#{e.id} [{e.created_at}] {first_line}"
    if e.task_id is not None:
        line += colorize(f" [task #{e.task_id}]", "cyan", enabled=color)
    if e.tags:
        line += colorize(f" [tags: {', '.join(e.tags)}]", "cyan", enabled=color)
    return line


def cmd_journal_list(store: JournalStore, args: argparse.Namespace) -> int:
    entries = list(reversed(store.load()))
    if args.tags:
        entries = [e for e in entries if all(tag in e.tags for tag in args.tags)]
    if args.limit is not None:
        entries = entries[: args.limit]
    if not entries:
        print("No journal entries.")
        return 0
    color = should_color()
    for e in entries:
        print(_format_entry_line(e, color))
    return 0


def cmd_journal_search(store: JournalStore, args: argparse.Namespace) -> int:
    entries = list(reversed(store.load()))
    query = args.text.lower()
    matches = [e for e in entries if query in e.body.lower()]
    if args.tags:
        matches = [e for e in matches if all(tag in e.tags for tag in args.tags)]
    if args.limit is not None:
        matches = matches[: args.limit]
    if not matches:
        print("No matching journal entries.")
        return 0
    color = should_color()
    for e in matches:
        print(_format_entry_line(e, color))
    return 0


def cmd_journal_tags(store: JournalStore, args: argparse.Namespace) -> int:
    entries = store.load()
    counts: dict[str, int] = {}
    for e in entries:
        for tag in e.tags:
            counts[tag] = counts.get(tag, 0) + 1
    if not counts:
        print("No tags.")
        return 0
    for tag in sorted(counts):
        print(f"{tag} ({counts[tag]})")
    return 0


def cmd_journal_show(store: JournalStore, args: argparse.Namespace) -> int:
    entries = store.load()
    ok = True
    first = True
    for entry_id in dict.fromkeys(args.id):
        e = next((e for e in entries if e.id == entry_id), None)
        if e is None:
            print(f"No journal entry with id {entry_id}", file=sys.stderr)
            ok = False
            continue
        if not first:
            print()
        first = False
        print(f"#{e.id} [{e.created_at}]")
        print(f"Task: #{e.task_id}" if e.task_id is not None else "Task: (none)")
        print(f"Tags: {', '.join(e.tags) if e.tags else '(none)'}")
        print(e.body)
    return 0 if ok else 1


def cmd_journal_edit(store: JournalStore, args: argparse.Namespace) -> int:
    entries = store.load()
    entry = next((e for e in entries if e.id == args.id), None)
    if entry is None:
        print(f"No journal entry with id {args.id}", file=sys.stderr)
        return 1
    if args.task is not None and not any(t.id == args.task for t in _get_task_store().load()):
        print(f"No task with id {args.task}", file=sys.stderr)
        return 1
    try:
        body = _read_entry_from_editor(entry.body)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Could not open editor: {exc}", file=sys.stderr)
        return 1
    body = body.strip()
    if not body:
        print("Empty entry, nothing changed.", file=sys.stderr)
        return 1
    backup_path = _backup_file(store.path)
    entry.body = body
    if args.tags is not None:
        entry.tags = list(dict.fromkeys(args.tags))
    if args.task is not None:
        entry.task_id = args.task
    store.save(entries)
    print(f"Edited #{entry.id}")
    if backup_path is not None:
        print(f"Backed up previous data to {backup_path}")
        _record_undo(store.data_dir, [(store.path, backup_path)])
    return 0


def _confirm(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def cmd_journal_rm(store: JournalStore, args: argparse.Namespace) -> int:
    entries = store.load()
    backup_path = None
    any_succeeded = False
    ok = True
    for entry_id in dict.fromkeys(args.id):
        entry = next((e for e in entries if e.id == entry_id), None)
        if entry is None:
            print(f"No journal entry with id {entry_id}", file=sys.stderr)
            ok = False
            continue
        if not args.yes:
            preview = entry.body.splitlines()[0] if entry.body else ""
            if not _confirm(f"Remove journal entry #{entry.id} ({preview!r})?"):
                print("Aborted.")
                ok = False
                continue
        if not any_succeeded:
            backup_path = _backup_file(store.path)
        entries = [e for e in entries if e.id != entry_id]
        any_succeeded = True
        print(f"Removed #{entry_id}")
    if any_succeeded:
        store.save(entries)
        if backup_path is not None:
            print(f"Backed up previous data to {backup_path}")
            _record_undo(store.data_dir, [(store.path, backup_path)])
    return 0 if ok else 1


def cmd_habit_add(store: HabitStore, args: argparse.Namespace) -> int:
    habits = store.load()
    if any(h.name == args.name for h in habits):
        print(f"Habit {args.name!r} already exists", file=sys.stderr)
        return 1
    if args.daily:
        frequency = "daily"
    elif args.monthly:
        frequency = "monthly"
    elif args.yearly:
        frequency = "yearly"
    else:
        frequency = "weekly"
    habit = Habit(name=args.name, frequency=frequency)
    habits.append(habit)
    store.save(habits)
    print(f"Added habit {args.name!r} ({frequency})")
    return 0


def cmd_habit_edit(store: HabitStore, args: argparse.Namespace) -> int:
    if (
        args.new_name is None
        and not args.daily
        and not args.weekly
        and not args.monthly
        and not args.yearly
    ):
        print(
            "Nothing to edit: pass a new name or --daily/--weekly/--monthly/--yearly.",
            file=sys.stderr,
        )
        return 1
    habits = store.load()
    habit = next((h for h in habits if h.name == args.name), None)
    if habit is None:
        print(f"No habit named {args.name!r}", file=sys.stderr)
        return 1
    if args.new_name is not None:
        if args.new_name != habit.name and any(h.name == args.new_name for h in habits):
            print(f"Habit {args.new_name!r} already exists", file=sys.stderr)
            return 1
    backup_path = _backup_file(store.path)
    if args.new_name is not None:
        habit.name = args.new_name
    if args.daily:
        habit.frequency = "daily"
    elif args.weekly:
        habit.frequency = "weekly"
    elif args.monthly:
        habit.frequency = "monthly"
    elif args.yearly:
        habit.frequency = "yearly"
    store.save(habits)
    if args.new_name is not None:
        print(f"Renamed habit {args.name!r} to {args.new_name!r}")
    if args.daily or args.weekly or args.monthly or args.yearly:
        print(f"Changed {habit.name!r} to check in {habit.frequency}")
    if backup_path is not None:
        print(f"Backed up previous data to {backup_path}")
        _record_undo(store.data_dir, [(store.path, backup_path)])
    return 0


def cmd_habit_show(store: HabitStore, args: argparse.Namespace) -> int:
    habits = store.load()
    today = _today().isoformat()
    color = should_color()
    ok = True
    first = True
    for name in dict.fromkeys(args.name):
        h = next((h for h in habits if h.name == name), None)
        if h is None:
            print(f"No habit named {name!r}", file=sys.stderr)
            ok = False
            continue
        if not first:
            print()
        first = False
        print(f"{h.name} [{h.frequency}]")
        print(f"Streak: {h.streak} (best: {h.best_streak})")
        print(f"Created: {h.created_at}")
        if h.last_checked is None:
            print("Last checked: (never)")
        else:
            last_checked_line = f"Last checked: {h.last_checked}"
            if h.last_checked == today:
                last_checked_line += colorize(" (checked in today)", "green", enabled=color)
            print(last_checked_line)
    return 0 if ok else 1


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _resolve_due(value: str | None) -> str | None:
    """Resolves the `--due today`/`--due tomorrow` shorthand to a real
    ISO date at the moment it's written, so a task added today with
    `--due tomorrow` keeps that fixed date rather than re-evaluating
    "tomorrow" relative to whenever it's later read. Anything else
    (an explicit YYYY-MM-DD, or None) passes through unchanged -- this
    is deliberately just the two shorthands, not a date parser.
    """
    if value in _DUE_SHORTHANDS:
        return (_today() + timedelta(days=_DUE_SHORTHANDS[value])).isoformat()
    return value


def cmd_habit_check(store: HabitStore, args: argparse.Namespace) -> int:
    habits = store.load()
    backup_path = None
    any_succeeded = False
    ok = True
    for name in dict.fromkeys(args.name):
        habit = next((h for h in habits if h.name == name), None)
        if habit is None:
            print(f"No habit named {name!r}", file=sys.stderr)
            ok = False
            continue
        status = check_in_habit(habit, _today())
        if status == "already":
            print(f"Habit {name!r} already checked in today.")
            continue
        if not any_succeeded:
            backup_path = _backup_file(store.path)
        any_succeeded = True
        if status == "missed":
            print(
                f"Checked in {name!r}: streak reset to 1 (missed a check-in, "
                f"best: {habit.best_streak})"
            )
        else:
            print(f"Checked in {name!r}: streak is now {habit.streak} (best: {habit.best_streak})")
    if any_succeeded:
        store.save(habits)
        if backup_path is not None:
            print(f"Backed up previous data to {backup_path}")
            _record_undo(store.data_dir, [(store.path, backup_path)])
    return 0 if ok else 1


def _format_habit_line(h: Habit, today: str, color: bool = False) -> str:
    streak = colorize(f"streak: {h.streak}", "magenta", enabled=color)
    line = f"{h.name} [{h.frequency}] {streak} (best: {h.best_streak})"
    if h.last_checked == today:
        line += colorize(" (checked in today)", "green", enabled=color)
    return line


def cmd_habit_list(store: HabitStore, args: argparse.Namespace) -> int:
    habits = store.load()
    if args.daily:
        habits = [h for h in habits if h.frequency == "daily"]
    elif args.weekly:
        habits = [h for h in habits if h.frequency == "weekly"]
    elif args.monthly:
        habits = [h for h in habits if h.frequency == "monthly"]
    elif args.yearly:
        habits = [h for h in habits if h.frequency == "yearly"]
    if not habits:
        print("No habits.")
        return 0
    today = _today().isoformat()
    color = should_color()
    for h in habits:
        print(_format_habit_line(h, today, color))
    return 0


def cmd_habit_rm(store: HabitStore, args: argparse.Namespace) -> int:
    habits = store.load()
    backup_path = None
    any_succeeded = False
    ok = True
    for name in dict.fromkeys(args.name):
        habit = next((h for h in habits if h.name == name), None)
        if habit is None:
            print(f"No habit named {name!r}", file=sys.stderr)
            ok = False
            continue
        if not args.yes:
            if not _confirm(f"Remove habit {habit.name!r} (streak: {habit.streak})?"):
                print("Aborted.")
                ok = False
                continue
        if not any_succeeded:
            backup_path = _backup_file(store.path)
        habits = [h for h in habits if h.name != name]
        any_succeeded = True
        print(f"Removed habit {name!r}")
    if any_succeeded:
        store.save(habits)
        if backup_path is not None:
            print(f"Backed up previous data to {backup_path}")
            _record_undo(store.data_dir, [(store.path, backup_path)])
    return 0 if ok else 1


def cmd_review(_store: None, args: argparse.Namespace) -> int:
    today = _today().isoformat()
    color = should_color()

    tasks = _get_task_store().load()
    overdue = sorted(
        (t for t in tasks if is_overdue(t, today)),
        key=lambda t: (priority_rank(t.priority), t.id),
    )
    print("Overdue tasks:")
    if overdue:
        for t in overdue:
            print(f"  {_format_task_line(t, today, color)}")
    else:
        print("  No overdue tasks.")

    due_today = sorted(
        (t for t in tasks if is_due_today(t, today)),
        key=lambda t: (priority_rank(t.priority), t.id),
    )
    print()
    print("Due today:")
    if due_today:
        for t in due_today:
            print(f"  {_format_task_line(t, today, color)}")
    else:
        print("  No tasks due today.")

    habits = HabitStore().load()
    print()
    print("Today's habits:")
    if habits:
        for h in habits:
            print(f"  {_format_habit_line(h, today, color)}")
    else:
        print("  No habits.")

    entries = JournalStore().load()
    print()
    if args.since == "yesterday":
        cutoff = (_today() - timedelta(days=1)).isoformat()
        recent = [e for e in entries if e.created_at[:10] >= cutoff]
        print("Entries since yesterday:")
        if recent:
            for e in reversed(recent):
                print(f"  {_format_entry_line(e, color)}")
        else:
            print("  No journal entries since yesterday.")
    else:
        print("Last journal entry:")
        if entries:
            print(f"  {_format_entry_line(entries[-1], color)}")
        else:
            print("  No journal entries.")

    return 0


def cmd_stats(_store: None, args: argparse.Namespace) -> int:
    today = _today()
    week_start = (today - timedelta(days=6)).isoformat()
    prev_week_start = (today - timedelta(days=13)).isoformat()
    prev_week_end = (today - timedelta(days=7)).isoformat()

    tasks = _get_task_store().load()
    completed_this_week = sum(
        1 for t in tasks if t.done and t.done_at and t.done_at[:10] >= week_start
    )
    completed_line = f"Tasks completed this week: {completed_this_week}"
    if args.weekly:
        completed_last_week = sum(
            1
            for t in tasks
            if t.done and t.done_at and prev_week_start <= t.done_at[:10] <= prev_week_end
        )
        completed_line += f" (last week: {completed_last_week})"
    print(completed_line)

    habits = HabitStore().load()
    print()
    print("Current streaks:")
    if habits:
        for h in habits:
            print(f"  {h.name}: {h.streak} (best: {h.best_streak})")
    else:
        print("  No habits.")

    entries = JournalStore().load()
    recent_entries = sum(1 for e in entries if e.created_at[:10] >= week_start)
    entries_line = f"Journal entries in the last 7 days: {recent_entries}"
    if args.weekly:
        recent_entries_last_week = sum(
            1 for e in entries if prev_week_start <= e.created_at[:10] <= prev_week_end
        )
        entries_line += f" (last week: {recent_entries_last_week})"
    print()
    print(entries_line)

    return 0


def cmd_ui(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    habit_store = HabitStore()
    habits = habit_store.load()
    journal_store = JournalStore()
    entries = journal_store.load()
    today = _today().isoformat()
    return ui.run(
        tasks,
        habits,
        entries,
        today,
        save_tasks=store.save,
        save_habits=habit_store.save,
        save_entries=journal_store.save,
    )


def _subcommands_of(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    """Returns {name: subparser} for `parser`'s subparsers action, if it has
    one. Relies on argparse's private `_SubParsersAction` (the same
    introspection point tools like argcomplete use), since argparse has no
    public API for walking a parser's command tree.
    """
    for action in parser._actions:  # noqa: SLF001
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            return dict(action.choices)
    return {}


def _command_tree() -> dict[str, list[str]]:
    """Maps every top-level command to its own subcommands (empty for a
    command with none), read directly from build_parser() so completion
    scripts can't go stale as commands are added or renamed.
    """
    top = _subcommands_of(build_parser())
    return {name: sorted(_subcommands_of(sub)) for name, sub in sorted(top.items())}


def _bash_completion_script(tree: dict[str, list[str]]) -> str:
    commands = " ".join(tree)
    cases = "\n".join(
        f'        {name})\n'
        f'            COMPREPLY=($(compgen -W "{" ".join(subs)}" -- "$cur"))\n'
        f"            ;;"
        for name, subs in tree.items()
        if subs
    )
    return f"""\
_onepact_completions() {{
    local cur
    COMPREPLY=()
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=($(compgen -W "{commands}" -- "$cur"))
        return 0
    fi
    case "${{COMP_WORDS[1]}}" in
{cases}
    esac
}}
complete -F _onepact_completions onepact
"""


def _zsh_completion_script(tree: dict[str, list[str]]) -> str:
    commands = " ".join(tree)
    cases = "\n".join(
        f"        {name})\n"
        f"            _values '{name} subcommand' {' '.join(subs)}\n"
        f"            ;;"
        for name, subs in tree.items()
        if subs
    )
    return f"""\
#compdef onepact

_onepact() {{
    if (( CURRENT == 2 )); then
        _values 'onepact command' {commands}
        return
    fi
    case ${{words[2]}} in
{cases}
    esac
}}

_onepact
"""


def cmd_completion(_store: None, args: argparse.Namespace) -> int:
    tree = _command_tree()
    if args.shell == "bash":
        print(_bash_completion_script(tree), end="")
    else:
        print(_zsh_completion_script(tree), end="")
    return 0


def cmd_rm(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    backup_path = None
    any_succeeded = False
    ok = True
    for task_id in dict.fromkeys(args.id):
        remaining = [t for t in tasks if t.id != task_id]
        if len(remaining) == len(tasks):
            print(f"No task with id {task_id}", file=sys.stderr)
            ok = False
            continue
        if not any_succeeded:
            backup_path = _backup_file(store.path)
        tasks = remaining
        any_succeeded = True
        print(f"Removed #{task_id}")
    if any_succeeded:
        store.save(tasks)
        if backup_path is not None:
            print(f"Backed up previous data to {backup_path}")
            _record_undo(store.data_dir, [(store.path, backup_path)])
    return 0 if ok else 1


def cmd_config_show(_store: None, args: argparse.Namespace) -> int:
    config = load_config()
    for key in sorted(config):
        print(f"{key} = {config[key]}")
    return 0


def cmd_config_set(_store: None, args: argparse.Namespace) -> int:
    if args.key not in SUPPORTED_KEYS:
        print(
            f"Unknown config key {args.key!r}. Supported keys: {', '.join(SUPPORTED_KEYS)}",
            file=sys.stderr,
        )
        return 1
    if args.key == "priority" and args.value not in PRIORITIES:
        print(
            f"Invalid value {args.value!r} for 'priority', "
            f"expected one of {', '.join(PRIORITIES)}",
            file=sys.stderr,
        )
        return 1
    if args.key == "backend" and args.value not in BACKENDS:
        print(
            f"Invalid value {args.value!r} for 'backend', "
            f"expected one of {', '.join(BACKENDS)}",
            file=sys.stderr,
        )
        return 1
    set_config_value(args.key, args.value)
    print(f"Set {args.key} = {args.value}")
    return 0


def cmd_config_unset(_store: None, args: argparse.Namespace) -> int:
    if args.key not in SUPPORTED_KEYS:
        print(
            f"Unknown config key {args.key!r}. Supported keys: {', '.join(SUPPORTED_KEYS)}",
            file=sys.stderr,
        )
        return 1
    default_value = DEFAULTS[args.key]
    if unset_config_value(args.key):
        print(f"Unset {args.key} (back to default: {default_value})")
    else:
        print(f"{args.key} was already using its default: {default_value}")
    return 0


def cmd_migrate(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    sqlite_store = SqliteTaskStore()
    existing = sqlite_store.load()
    if existing:
        print(
            f"SQLite store already has {len(existing)} task(s); refusing to overwrite. "
            f"Remove {sqlite_store.path} to re-migrate.",
            file=sys.stderr,
        )
        return 1
    backup_path = _backup_file(sqlite_store.path)
    sqlite_store.save(tasks)
    print(f"Migrated {len(tasks)} task(s) from {store.path} to {sqlite_store.path}")
    if backup_path is not None:
        print(f"Backed up previous data to {backup_path}")
        _record_undo(sqlite_store.data_dir, [(sqlite_store.path, backup_path)])
    return 0


_ARCHIVE_FILE = "archive.json"
_DEFAULT_ARCHIVE_DAYS = 30


def cmd_archive(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = store.load()
    cutoff = (_today() - timedelta(days=args.days)).isoformat()
    to_archive = [
        t
        for t in tasks
        if t.done and not t.repeat and t.done_at is not None and t.done_at[:10] <= cutoff
    ]
    if not to_archive:
        print("No tasks to archive.")
        return 0

    backup_path = _backup_file(store.path)

    archive_path = store.data_dir / _ARCHIVE_FILE
    archive_backup_path = _backup_file(archive_path)
    archived: list[dict] = []
    if archive_path.exists():
        with archive_path.open("r", encoding="utf-8") as f:
            archived = json.load(f)
    archived.extend(t.to_dict() for t in to_archive)
    store.data_dir.mkdir(parents=True, exist_ok=True)
    with archive_path.open("w", encoding="utf-8") as f:
        json.dump(archived, f, indent=2)

    archived_ids = {t.id for t in to_archive}
    remaining = [t for t in tasks if t.id not in archived_ids]
    store.save(remaining)

    print(f"Archived {len(to_archive)} task(s) to {archive_path}")
    if backup_path is not None:
        print(f"Backed up previous data to {backup_path}")
        _record_undo(
            store.data_dir,
            [(store.path, backup_path), (archive_path, archive_backup_path)],
        )
    return 0


def cmd_archive_show(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = _load_archived_tasks(store.data_dir)
    today = _today().isoformat()
    color = should_color()
    ok = True
    first = True
    for task_id in dict.fromkeys(args.id):
        t = next((t for t in tasks if t.id == task_id), None)
        if t is None:
            print(f"No archived task with id {task_id}", file=sys.stderr)
            ok = False
            continue
        if not first:
            print()
        first = False
        print(f"#{t.id} {t.title}")
        status = "done" if t.done else "pending"
        print(f"Status: {colorize(status, 'green' if t.done else 'yellow', enabled=color)}")
        print(f"Priority: {colorize(t.priority, _PRIORITY_COLOR[t.priority], enabled=color)}")
        due_line = f"Due: {t.due}" if t.due else "Due: (none)"
        if t.due and is_overdue(t, today):
            due_line += colorize(" (OVERDUE)", "red", "bold", enabled=color)
        elif t.due and is_due_today(t, today):
            due_line += colorize(" (DUE TODAY)", "cyan", "bold", enabled=color)
        print(due_line)
        print(f"Tags: {', '.join(t.tags) if t.tags else '(none)'}")
        print(f"Repeat: {t.repeat}" if t.repeat else "Repeat: (none)")
        print(f"Created: {t.created_at}")
        if t.done_at:
            print(f"Completed: {t.done_at}")
    return 0 if ok else 1


def _load_archived_tasks(data_dir: Path) -> list[Task]:
    archive_path = data_dir / _ARCHIVE_FILE
    if not archive_path.exists():
        return []
    with archive_path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    return [Task.from_dict(item) for item in raw]


def _save_archived_tasks(data_dir: Path, tasks: list[Task]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    archive_path = data_dir / _ARCHIVE_FILE
    with archive_path.open("w", encoding="utf-8") as f:
        json.dump([t.to_dict() for t in tasks], f, indent=2)


def cmd_archive_list(store: TaskStore, args: argparse.Namespace) -> int:
    tasks = _load_archived_tasks(store.data_dir)
    if args.tags:
        tasks = [t for t in tasks if all(tag in t.tags for tag in args.tags)]
    if args.priority:
        tasks = [t for t in tasks if t.priority == args.priority]
    if not tasks:
        print("No archived tasks.")
        return 0
    if args.sort == "due":
        tasks.sort(key=lambda t: (t.due is None, t.due or "", t.id))
    elif args.sort == "created":
        tasks.sort(key=lambda t: (t.created_at, t.id))
    else:
        tasks.sort(key=lambda t: (priority_rank(t.priority), t.id))
    if args.limit is not None:
        tasks = tasks[: args.limit]
    today = _today().isoformat()
    color = should_color()
    for t in tasks:
        print(_format_task_line(t, today, color))
    return 0


def cmd_undo(_store: None, args: argparse.Namespace) -> int:
    data_dir = TaskStore().data_dir
    log_path = data_dir / _UNDO_LOG_FILE
    if not log_path.exists():
        print("Nothing to undo.", file=sys.stderr)
        return 1
    log = json.loads(log_path.read_text(encoding="utf-8"))
    entries = [
        (Path(e["target"]), Path(e["backup"]) if e["backup"] else None)
        for e in log["entries"]
    ]
    log_path.unlink()

    for _target, backup in entries:
        if backup is not None and not backup.exists():
            print("Nothing to undo.", file=sys.stderr)
            return 1

    for target, backup in entries:
        if backup is not None:
            shutil.copy2(backup, target)
            backup.unlink()
        elif target.exists():
            target.unlink()

    targets = ", ".join(str(target) for target, _backup in entries)
    print(f"Restored {targets}, undoing the last destructive action.")
    return 0


_EXPORT_CSV_FIELDS = (
    "id",
    "title",
    "priority",
    "due",
    "done",
    "done_at",
    "created_at",
    "tags",
    "repeat",
)


def _tasks_to_csv(tasks: list[Task]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_EXPORT_CSV_FIELDS)
    for t in tasks:
        writer.writerow(
            [
                t.id,
                t.title,
                t.priority,
                t.due or "",
                "true" if t.done else "false",
                t.done_at or "",
                t.created_at,
                ";".join(t.tags),
                t.repeat or "",
            ]
        )
    return buf.getvalue()


_ENTRY_CSV_FIELDS = ("id", "body", "created_at", "task_id", "tags")


def _entries_to_csv(entries: list[Entry]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_ENTRY_CSV_FIELDS)
    for e in entries:
        writer.writerow(
            [
                e.id,
                e.body,
                e.created_at,
                e.task_id if e.task_id is not None else "",
                ";".join(e.tags),
            ]
        )
    return buf.getvalue()


def _entries_from_csv(text: str) -> list[Entry]:
    reader = csv.DictReader(io.StringIO(text))
    entries = []
    for row in reader:
        tags = [tag for tag in (row.get("tags") or "").split(";") if tag]
        task_id_raw = row.get("task_id") or ""
        entries.append(
            Entry(
                id=0,
                body=row.get("body", ""),
                created_at=row.get("created_at") or "",
                task_id=int(task_id_raw) if task_id_raw else None,
                tags=tags,
            )
        )
    return entries


_HABIT_CSV_FIELDS = (
    "name",
    "frequency",
    "streak",
    "best_streak",
    "created_at",
    "last_checked",
)


def _habits_to_csv(habits: list[Habit]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_HABIT_CSV_FIELDS)
    for h in habits:
        writer.writerow(
            [h.name, h.frequency, h.streak, h.best_streak, h.created_at, h.last_checked or ""]
        )
    return buf.getvalue()


def _habits_from_csv(text: str) -> list[Habit]:
    reader = csv.DictReader(io.StringIO(text))
    habits = []
    for row in reader:
        streak_raw = row.get("streak") or "0"
        streak = int(streak_raw) if streak_raw else 0
        best_streak_raw = row.get("best_streak")
        best_streak = int(best_streak_raw) if best_streak_raw else streak
        habits.append(
            Habit(
                name=row.get("name", ""),
                frequency=row.get("frequency") or "daily",
                streak=streak,
                best_streak=best_streak,
                created_at=row.get("created_at") or "",
                last_checked=row.get("last_checked") or None,
            )
        )
    return habits


_EXPORT_LABELS = {
    "tasks": "task(s)",
    "journal": "journal entry(s)",
    "habits": "habit(s)",
    "archive": "archived task(s)",
}


def cmd_export(_store: None, args: argparse.Namespace) -> int:
    fmt = args.format or (args.output and _infer_export_format(Path(args.output)))
    if fmt is None:
        print(
            "Cannot infer format from --output; pass --format json|csv "
            "(or write to a .json/.csv file)",
            file=sys.stderr,
        )
        return 1
    if args.what == "journal":
        entries = JournalStore().load()
        if fmt == "json":
            text = json.dumps([e.to_dict() for e in entries], indent=2)
        else:
            text = _entries_to_csv(entries).rstrip("\n")
        count = len(entries)
    elif args.what == "habits":
        habits = HabitStore().load()
        if fmt == "json":
            text = json.dumps([h.to_dict() for h in habits], indent=2)
        else:
            text = _habits_to_csv(habits).rstrip("\n")
        count = len(habits)
    elif args.what == "archive":
        archived = _load_archived_tasks(_get_task_store().data_dir)
        if fmt == "json":
            text = json.dumps([t.to_dict() for t in archived], indent=2)
        else:
            text = _tasks_to_csv(archived).rstrip("\n")
        count = len(archived)
    else:
        tasks = _get_task_store().load()
        if fmt == "json":
            text = json.dumps([t.to_dict() for t in tasks], indent=2)
        else:
            text = _tasks_to_csv(tasks).rstrip("\n")
        count = len(tasks)

    label = _EXPORT_LABELS[args.what]
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"Exported {count} {label} to {args.output}")
    else:
        print(text)
    return 0


def _infer_export_format(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix == ".csv":
        return "csv"
    return None


def _tasks_from_csv(text: str) -> list[Task]:
    reader = csv.DictReader(io.StringIO(text))
    tasks = []
    for row in reader:
        tags = [tag for tag in (row.get("tags") or "").split(";") if tag]
        tasks.append(
            Task(
                id=0,
                title=row.get("title", ""),
                created_at=row.get("created_at") or "",
                done=(row.get("done") or "").strip().lower() == "true",
                done_at=row.get("done_at") or None,
                priority=row.get("priority") or DEFAULT_PRIORITY,
                due=row.get("due") or None,
                tags=tags,
                repeat=row.get("repeat") or None,
            )
        )
    return tasks


def _parse_imported_tasks(path: Path, fmt: str) -> list[Task]:
    if fmt == "json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [Task.from_dict(item) for item in raw]
    return _tasks_from_csv(path.read_text(encoding="utf-8"))


def _parse_imported_entries(path: Path, fmt: str) -> list[Entry]:
    if fmt == "json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [Entry.from_dict(item) for item in raw]
    return _entries_from_csv(path.read_text(encoding="utf-8"))


def _parse_imported_habits(path: Path, fmt: str) -> list[Habit]:
    if fmt == "json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [Habit.from_dict(item) for item in raw]
    return _habits_from_csv(path.read_text(encoding="utf-8"))


_IMPORT_PARSE_ERRORS = (OSError, json.JSONDecodeError, csv.Error, KeyError, TypeError)


def cmd_import(_store: None, args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.exists():
        print(f"No such file: {path}", file=sys.stderr)
        return 1
    fmt = args.format or _infer_export_format(path)
    if fmt is None:
        print(
            f"Cannot infer format from {path.suffix!r}; pass --format json|csv",
            file=sys.stderr,
        )
        return 1

    if args.what == "journal":
        try:
            imported_entries = _parse_imported_entries(path, fmt)
        except _IMPORT_PARSE_ERRORS as exc:
            print(f"Could not parse {path} as {fmt}: {exc}", file=sys.stderr)
            return 1
        store = JournalStore()
        entries = store.load()
        for e in imported_entries:
            e.id = store.next_id(entries)
            entries.append(e)
        store.save(entries)
        print(f"Imported {len(imported_entries)} journal entry(s) from {path}")
        return 0

    if args.what == "habits":
        try:
            imported_habits = _parse_imported_habits(path, fmt)
        except _IMPORT_PARSE_ERRORS as exc:
            print(f"Could not parse {path} as {fmt}: {exc}", file=sys.stderr)
            return 1
        habit_store = HabitStore()
        habits = habit_store.load()
        existing_names = {h.name for h in habits}
        added = [h for h in imported_habits if h.name not in existing_names]
        skipped = len(imported_habits) - len(added)
        habits.extend(added)
        habit_store.save(habits)
        print(f"Imported {len(added)} habit(s) from {path}")
        if skipped:
            print(
                f"Skipped {skipped} habit(s) with a name that already exists",
                file=sys.stderr,
            )
        return 0

    if args.what == "archive":
        try:
            imported_tasks = _parse_imported_tasks(path, fmt)
        except _IMPORT_PARSE_ERRORS as exc:
            print(f"Could not parse {path} as {fmt}: {exc}", file=sys.stderr)
            return 1
        data_dir = _get_task_store().data_dir
        archived = _load_archived_tasks(data_dir)
        next_id = max((t.id for t in archived), default=0) + 1
        for t in imported_tasks:
            t.id = next_id
            next_id += 1
            archived.append(t)
        _save_archived_tasks(data_dir, archived)
        print(f"Imported {len(imported_tasks)} archived task(s) from {path}")
        return 0

    try:
        imported_tasks = _parse_imported_tasks(path, fmt)
    except _IMPORT_PARSE_ERRORS as exc:
        print(f"Could not parse {path} as {fmt}: {exc}", file=sys.stderr)
        return 1
    task_store = _get_task_store()
    tasks = task_store.load()
    for t in imported_tasks:
        t.id = task_store.next_id(tasks)
        tasks.append(t)
    task_store.save(tasks)
    print(f"Imported {len(imported_tasks)} task(s) from {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="onepact", description="A local-first task and journal CLI."
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"onepact {_onepact_version()}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser(
        "add",
        help="Add a new task",
        epilog=_examples(
            'onepact add "write the weekly review"',
            'onepact add "renew passport" --priority high',
            'onepact add "pay rent" --due 2026-09-01',
            'onepact add "call the dentist" --due tomorrow',
            'onepact add "take out the trash" --repeat weekly',
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_add.add_argument("title", help="Task title")
    p_add.add_argument(
        "--priority",
        choices=PRIORITIES,
        default=None,
        help="Task priority (default: from config, or med)",
    )
    p_add.add_argument(
        "--due",
        type=_parse_due,
        default=None,
        help="Due date as YYYY-MM-DD, 'today', or 'tomorrow'",
    )
    p_add.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Tag the task (repeatable)",
    )
    p_add.add_argument(
        "--repeat",
        choices=REPEATS,
        default=None,
        help="Make this task recur daily, weekly, monthly, or yearly",
    )
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser(
        "list",
        help="List tasks",
        epilog=_examples(
            "onepact list",
            "onepact list --all",
            "onepact list --tag home --priority high",
            "onepact list --sort due",
            "onepact list --overdue",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_list.add_argument("--all", action="store_true", help="Include completed tasks")
    p_list.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Filter to tasks with this tag (repeatable; narrows to tasks with all of them)",
    )
    p_list.add_argument(
        "--priority",
        choices=PRIORITIES,
        default=None,
        help="Filter to tasks with this priority",
    )
    p_list.add_argument(
        "--overdue", action="store_true", help="Show only overdue tasks"
    )
    p_list.add_argument(
        "--sort",
        choices=("priority", "due", "created"),
        default="priority",
        help="Sort order (default: priority)",
    )
    p_list.set_defaults(func=cmd_list)

    p_find = sub.add_parser(
        "find",
        help="Search task titles by substring",
        epilog=_examples(
            "onepact find passport",
            "onepact find passport --all",
            "onepact find passport --tag admin --priority high",
            "onepact find passport --overdue",
            "onepact find passport --sort due",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_find.add_argument("text", help="Substring to search for (case-insensitive)")
    p_find.add_argument("--all", action="store_true", help="Include completed tasks")
    p_find.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Filter to tasks with this tag (repeatable; narrows to tasks with all of them)",
    )
    p_find.add_argument(
        "--priority",
        choices=PRIORITIES,
        default=None,
        help="Filter to tasks with this priority",
    )
    p_find.add_argument(
        "--overdue", action="store_true", help="Show only overdue matches"
    )
    p_find.add_argument(
        "--sort",
        choices=("priority", "due", "created"),
        default="priority",
        help="Sort order (default: priority)",
    )
    p_find.set_defaults(func=cmd_find)

    p_tags = sub.add_parser(
        "tags",
        help="List every tag in use across tasks, with a count per tag",
        epilog=_examples("onepact tags", "onepact tags --all"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_tags.add_argument("--all", action="store_true", help="Include completed tasks")
    p_tags.set_defaults(func=cmd_tags)

    p_show = sub.add_parser(
        "show",
        help="Show full details for one or more tasks",
        epilog=_examples("onepact show 1", "onepact show 1 2 3"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_show.add_argument("id", type=int, nargs="+", help="Task id(s)")
    p_show.set_defaults(func=cmd_show)

    p_review = sub.add_parser(
        "review",
        help="Daily-review view: overdue and due-today tasks, today's habits, last journal entry",
        epilog=_examples("onepact review", "onepact review --since yesterday"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_review.add_argument(
        "--since",
        choices=("yesterday",),
        default=None,
        help="Broaden the journal section to every entry since yesterday, for catching up",
    )
    p_review.set_defaults(func=cmd_review, store_type="none")

    p_stats = sub.add_parser(
        "stats",
        help="Tasks completed this week, current streaks, journal cadence",
        epilog=_examples("onepact stats", "onepact stats --weekly"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_stats.add_argument(
        "--weekly",
        action="store_true",
        help="Compare this week's tasks-completed and journal counts against last week's",
    )
    p_stats.set_defaults(func=cmd_stats, store_type="none")

    p_ui = sub.add_parser(
        "ui",
        help="Full-screen dashboard: tasks, habits, and recent journal entries",
        epilog=_examples("onepact ui"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_ui.set_defaults(func=cmd_ui)

    p_completion = sub.add_parser(
        "completion",
        help="Print a shell completion script",
        epilog=_examples("onepact completion bash", "onepact completion zsh"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_completion.add_argument(
        "shell", choices=("bash", "zsh"), help="Shell to generate a completion script for"
    )
    p_completion.set_defaults(func=cmd_completion, store_type="none")

    p_done = sub.add_parser(
        "done",
        help="Mark one or more tasks done",
        epilog=_examples("onepact done 1", "onepact done 1 2 3"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_done.add_argument("id", type=int, nargs="+", help="Task id(s)")
    p_done.set_defaults(func=cmd_done)

    p_edit = sub.add_parser(
        "edit",
        help="Edit a task's title, due date, priority, tags, or repeat setting",
        epilog=_examples(
            'onepact edit 1 "write and send the weekly review"',
            'onepact edit 1 "write the weekly review" --due tomorrow',
            "onepact edit 1 --priority high",
            "onepact edit 1 --tag work --tag urgent",
            "onepact edit 1 --repeat weekly",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_edit.add_argument("id", type=int, help="Task id")
    p_edit.add_argument(
        "title", nargs="?", default=None, help="New task title (omit to leave unchanged)"
    )
    p_edit.add_argument(
        "--due",
        type=_parse_due,
        default=None,
        help="New due date as YYYY-MM-DD, 'today', or 'tomorrow'",
    )
    p_edit.add_argument(
        "--priority",
        choices=PRIORITIES,
        default=None,
        help="New priority",
    )
    p_edit.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Replace the task's tags with these (repeatable)",
    )
    p_edit.add_argument(
        "--repeat",
        choices=REPEATS,
        default=None,
        help="New repeat setting (daily, weekly, monthly, or yearly)",
    )
    p_edit.set_defaults(func=cmd_edit)

    p_rm = sub.add_parser(
        "rm",
        help="Remove one or more tasks",
        epilog=_examples("onepact rm 1", "onepact rm 1 2 3"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_rm.add_argument("id", type=int, nargs="+", help="Task id(s)")
    p_rm.set_defaults(func=cmd_rm)

    p_undo = sub.add_parser(
        "undo",
        help=(
            "Revert the last destructive action (rm, done, edit, migrate, "
            "archive, journal edit/rm, or habit edit/rm/check)"
        ),
        epilog=_examples("onepact undo"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_undo.set_defaults(func=cmd_undo, store_type="none")

    p_config = sub.add_parser("config", help="View, change, or reset configuration")
    config_sub = p_config.add_subparsers(dest="config_command", required=True)

    p_config_show = config_sub.add_parser(
        "show",
        help="Show current configuration",
        epilog=_examples("onepact config show"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_config_show.set_defaults(func=cmd_config_show, store_type="none")

    p_config_set = config_sub.add_parser(
        "set",
        help="Set a configuration value",
        epilog=_examples(
            "onepact config set priority high", "onepact config set backend json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_config_set.add_argument("key", help="Configuration key")
    p_config_set.add_argument("value", help="Configuration value")
    p_config_set.set_defaults(func=cmd_config_set, store_type="none")

    p_config_unset = config_sub.add_parser(
        "unset",
        help="Reset a configuration value to its default",
        epilog=_examples("onepact config unset priority", "onepact config unset backend"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_config_unset.add_argument("key", help="Configuration key")
    p_config_unset.set_defaults(func=cmd_config_unset, store_type="none")

    p_migrate = sub.add_parser(
        "migrate",
        help="One-time migration between storage backends",
        epilog=_examples("onepact migrate json-to-sqlite"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_migrate.add_argument(
        "direction",
        choices=("json-to-sqlite",),
        help="Migration direction",
    )
    p_migrate.set_defaults(func=cmd_migrate, store_type="json")

    p_archive = sub.add_parser(
        "archive",
        help="Move old completed tasks out of the active list, list archived ones, or show one",
    )
    archive_sub = p_archive.add_subparsers(dest="archive_command", required=True)

    p_archive_run = archive_sub.add_parser(
        "run",
        help="Move old completed tasks out of the active task list",
        epilog=_examples("onepact archive", "onepact archive --days 60"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_archive_run.add_argument(
        "--days",
        type=_positive_int,
        default=_DEFAULT_ARCHIVE_DAYS,
        help=(
            "Archive completed tasks done at least this many days ago "
            f"(default: {_DEFAULT_ARCHIVE_DAYS})"
        ),
    )
    p_archive_run.set_defaults(func=cmd_archive)

    p_archive_list = archive_sub.add_parser(
        "list",
        help="List archived tasks",
        epilog=_examples(
            "onepact archive list",
            "onepact archive list --tag home --priority high",
            "onepact archive list --sort due",
            "onepact archive list --limit 20",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_archive_list.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Filter to tasks with this tag (repeatable; narrows to tasks with all of them)",
    )
    p_archive_list.add_argument(
        "--priority",
        choices=PRIORITIES,
        default=None,
        help="Filter to tasks with this priority",
    )
    p_archive_list.add_argument(
        "--sort",
        choices=("priority", "due", "created"),
        default="priority",
        help="Sort order (default: priority)",
    )
    p_archive_list.add_argument(
        "--limit",
        type=_positive_int,
        default=None,
        help="Show at most this many tasks",
    )
    p_archive_list.set_defaults(func=cmd_archive_list)

    p_archive_show = archive_sub.add_parser(
        "show",
        help="Show full details for one or more archived tasks",
        epilog=_examples("onepact archive show 1", "onepact archive show 1 2"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_archive_show.add_argument("id", type=int, nargs="+", help="Archived task id(s)")
    p_archive_show.set_defaults(func=cmd_archive_show)

    p_export = sub.add_parser(
        "export",
        help="Export tasks, journal entries, habits, or archived tasks as JSON or CSV",
        epilog=_examples(
            "onepact export --format json",
            "onepact export --output tasks.csv",
            "onepact export --what journal --output journal.json",
            "onepact export --what habits --output habits.json",
            "onepact export --what archive --output archive.json",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_export.add_argument(
        "--format",
        choices=("json", "csv"),
        default=None,
        help="Export format (default: inferred from --output's extension)",
    )
    p_export.add_argument(
        "--output",
        "-o",
        default=None,
        help="Write to this file instead of stdout",
    )
    p_export.add_argument(
        "--what",
        choices=("tasks", "journal", "habits", "archive"),
        default="tasks",
        help="What to export (default: tasks)",
    )
    p_export.set_defaults(func=cmd_export, store_type="none")

    p_import = sub.add_parser(
        "import",
        help="Import tasks, journal entries, habits, or archived tasks from a JSON or CSV export",
        epilog=_examples(
            "onepact import backup.json",
            "onepact import tasks.csv",
            "onepact import journal.json --what journal",
            "onepact import habits.json --what habits",
            "onepact import archive.json --what archive",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_import.add_argument("file", help="Path to a file produced by `export`")
    p_import.add_argument(
        "--format",
        choices=("json", "csv"),
        default=None,
        help="Import format (default: inferred from the file extension)",
    )
    p_import.add_argument(
        "--what",
        choices=("tasks", "journal", "habits", "archive"),
        default="tasks",
        help="What to import (default: tasks)",
    )
    p_import.set_defaults(func=cmd_import, store_type="none")

    p_journal = sub.add_parser("journal", help="Manage journal entries")
    journal_sub = p_journal.add_subparsers(dest="journal_command", required=True)

    p_journal_add = journal_sub.add_parser(
        "add",
        help="Append a journal entry",
        epilog=_examples(
            'onepact journal "wrote the weekly review"',
            'onepact journal "drafted the proposal" --task 1',
            'onepact journal "fixed the deploy script" --tag work',
            "onepact journal",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_journal_add.add_argument(
        "text",
        nargs="?",
        default=None,
        help="Journal entry text (omit to write a longer entry in $EDITOR)",
    )
    p_journal_add.add_argument(
        "--task",
        type=int,
        default=None,
        help="Link this entry to task <id>",
    )
    p_journal_add.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Tag the entry (repeatable)",
    )
    p_journal_add.set_defaults(func=cmd_journal, store_type="journal")

    p_journal_list = journal_sub.add_parser(
        "list",
        help="List journal entries, most recent first",
        epilog=_examples(
            "onepact journal list",
            "onepact journal list --limit 5",
            "onepact journal list --tag work",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_journal_list.add_argument(
        "--limit",
        type=_positive_int,
        default=None,
        help="Show at most this many entries",
    )
    p_journal_list.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Filter to entries with this tag (repeatable; narrows to entries with all of them)",
    )
    p_journal_list.set_defaults(func=cmd_journal_list, store_type="journal")

    p_journal_show = journal_sub.add_parser(
        "show",
        help="Show one or more journal entries",
        epilog=_examples("onepact journal show 1", "onepact journal show 1 2 3"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_journal_show.add_argument("id", type=int, nargs="+", help="Entry id(s)")
    p_journal_show.set_defaults(func=cmd_journal_show, store_type="journal")

    p_journal_edit = journal_sub.add_parser(
        "edit",
        help="Edit a journal entry's body, tags, or linked task",
        epilog=_examples(
            "onepact journal edit 1",
            "onepact journal edit 1 --tag work --tag urgent",
            "onepact journal edit 1 --task 2",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_journal_edit.add_argument("id", type=int, help="Entry id")
    p_journal_edit.add_argument(
        "--task",
        type=int,
        default=None,
        help="Change the linked task to <id>",
    )
    p_journal_edit.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Replace the entry's tags with these (repeatable)",
    )
    p_journal_edit.set_defaults(func=cmd_journal_edit, store_type="journal")

    p_journal_search = journal_sub.add_parser(
        "search",
        help="Search journal entries by substring",
        epilog=_examples(
            "onepact journal search proposal",
            "onepact journal search proposal --tag work",
            "onepact journal search proposal --limit 5",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_journal_search.add_argument("text", help="Substring to search for (case-insensitive)")
    p_journal_search.add_argument(
        "--tag",
        dest="tags",
        action="append",
        default=None,
        help="Filter to entries with this tag (repeatable; narrows to entries with all of them)",
    )
    p_journal_search.add_argument(
        "--limit",
        type=_positive_int,
        default=None,
        help="Show at most this many matches",
    )
    p_journal_search.set_defaults(func=cmd_journal_search, store_type="journal")

    p_journal_rm = journal_sub.add_parser(
        "rm",
        help="Remove one or more journal entries",
        epilog=_examples(
            "onepact journal rm 1", "onepact journal rm 1 --yes", "onepact journal rm 1 2 3"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_journal_rm.add_argument("id", type=int, nargs="+", help="Entry id(s)")
    p_journal_rm.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip the confirmation prompt",
    )
    p_journal_rm.set_defaults(func=cmd_journal_rm, store_type="journal")

    p_journal_tags = journal_sub.add_parser(
        "tags",
        help="List every tag in use across journal entries, with a count per tag",
        epilog=_examples("onepact journal tags"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_journal_tags.set_defaults(func=cmd_journal_tags, store_type="journal")

    p_habit = sub.add_parser("habit", help="Manage habits")
    habit_sub = p_habit.add_subparsers(dest="habit_command", required=True)

    p_habit_add = habit_sub.add_parser(
        "add",
        help="Add a new habit",
        epilog=_examples(
            'onepact habit add "exercise" --daily',
            'onepact habit add "review inbox" --weekly',
            'onepact habit add "pay rent" --monthly',
            'onepact habit add "renew passport" --yearly',
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_habit_add.add_argument("name", help="Habit name")
    habit_freq = p_habit_add.add_mutually_exclusive_group(required=True)
    habit_freq.add_argument(
        "--daily", action="store_true", help="Check in on this habit daily"
    )
    habit_freq.add_argument(
        "--weekly", action="store_true", help="Check in on this habit weekly"
    )
    habit_freq.add_argument(
        "--monthly", action="store_true", help="Check in on this habit monthly"
    )
    habit_freq.add_argument(
        "--yearly", action="store_true", help="Check in on this habit yearly"
    )
    p_habit_add.set_defaults(func=cmd_habit_add, store_type="habit")

    p_habit_edit = habit_sub.add_parser(
        "edit",
        help="Rename a habit or change its frequency",
        epilog=_examples(
            'onepact habit edit "exercise" "workout"',
            'onepact habit edit "exercise" --weekly',
            'onepact habit edit "exercise" --monthly',
            'onepact habit edit "exercise" --yearly',
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_habit_edit.add_argument("name", help="Current habit name")
    p_habit_edit.add_argument(
        "new_name", nargs="?", default=None, help="New habit name (omit to leave unchanged)"
    )
    habit_edit_freq = p_habit_edit.add_mutually_exclusive_group()
    habit_edit_freq.add_argument(
        "--daily", action="store_true", help="Change this habit to check in daily"
    )
    habit_edit_freq.add_argument(
        "--weekly", action="store_true", help="Change this habit to check in weekly"
    )
    habit_edit_freq.add_argument(
        "--monthly", action="store_true", help="Change this habit to check in monthly"
    )
    habit_edit_freq.add_argument(
        "--yearly", action="store_true", help="Change this habit to check in yearly"
    )
    p_habit_edit.set_defaults(func=cmd_habit_edit, store_type="habit")

    p_habit_show = habit_sub.add_parser(
        "show",
        help="Show full detail for one or more habits",
        epilog=_examples(
            'onepact habit show "exercise"',
            'onepact habit show "exercise" "reading"',
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_habit_show.add_argument("name", nargs="+", help="Habit name(s)")
    p_habit_show.set_defaults(func=cmd_habit_show, store_type="habit")

    p_habit_check = habit_sub.add_parser(
        "check",
        help="Mark today's occurrence of one or more habits done",
        epilog=_examples(
            'onepact habit check "exercise"',
            'onepact habit check "exercise" "reading"',
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_habit_check.add_argument("name", nargs="+", help="Habit name(s)")
    p_habit_check.set_defaults(func=cmd_habit_check, store_type="habit")

    p_habit_list = habit_sub.add_parser(
        "list",
        help="List habits and their current streaks",
        epilog=_examples("onepact habit list", "onepact habit list --daily"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    habit_list_freq = p_habit_list.add_mutually_exclusive_group()
    habit_list_freq.add_argument(
        "--daily", action="store_true", help="Show only daily habits"
    )
    habit_list_freq.add_argument(
        "--weekly", action="store_true", help="Show only weekly habits"
    )
    habit_list_freq.add_argument(
        "--monthly", action="store_true", help="Show only monthly habits"
    )
    habit_list_freq.add_argument(
        "--yearly", action="store_true", help="Show only yearly habits"
    )
    p_habit_list.set_defaults(func=cmd_habit_list, store_type="habit")

    p_habit_rm = habit_sub.add_parser(
        "rm",
        help="Remove one or more habits",
        epilog=_examples(
            'onepact habit rm "exercise"',
            'onepact habit rm "exercise" --yes',
            'onepact habit rm "exercise" "reading"',
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_habit_rm.add_argument("name", nargs="+", help="Habit name(s)")
    p_habit_rm.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip the confirmation prompt",
    )
    p_habit_rm.set_defaults(func=cmd_habit_rm, store_type="habit")

    return parser


_JOURNAL_SUBCOMMANDS = {"add", "list", "show", "edit", "search", "rm", "tags"}
_ARCHIVE_SUBCOMMANDS = {"run", "list", "show"}


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    if argv and argv[0] == "journal":
        rest = argv[1:]
        if not rest or rest[0] not in _JOURNAL_SUBCOMMANDS:
            argv = ["journal", "add", *rest]
    if argv and argv[0] == "archive":
        rest = argv[1:]
        if not rest or rest[0] not in _ARCHIVE_SUBCOMMANDS:
            argv = ["archive", "run", *rest]

    parser = build_parser()
    args = parser.parse_args(argv)
    store_type = getattr(args, "store_type", "task")
    store: TaskStore | SqliteTaskStore | JournalStore | HabitStore | None
    if store_type == "journal":
        store = JournalStore()
    elif store_type == "habit":
        store = HabitStore()
    elif store_type == "json":
        store = TaskStore()
    elif store_type == "none":
        store = None
    else:
        store = _get_task_store()
    try:
        return args.func(store, args)
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
