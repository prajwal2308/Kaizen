from __future__ import annotations

import calendar
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


def _default_data_dir() -> Path:
    """`~/.onepact` by default, or `$ONEPACT_HOME` if it's set -- useful
    for keeping separate profiles (work vs. personal) or pointing a test
    run at a scratch directory without a `--data-dir` flag on every
    single command.
    """
    override = os.environ.get("ONEPACT_HOME")
    if override:
        return Path(override)
    return Path.home() / ".onepact"


DATA_DIR = _default_data_dir()
DATA_FILE = "tasks.json"
JOURNAL_FILE = "journal.json"
HABIT_FILE = "habits.json"

PRIORITIES = ("low", "med", "high")
DEFAULT_PRIORITY = "med"
_PRIORITY_RANK = {p: i for i, p in enumerate(PRIORITIES)}

REPEATS = ("daily", "weekly", "monthly", "yearly")


def priority_rank(priority: str) -> int:
    """Higher rank sorts first (high, then med, then low)."""
    return -_PRIORITY_RANK[priority]


@dataclass
class Task:
    id: int
    title: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    done: bool = False
    done_at: str | None = None
    priority: str = DEFAULT_PRIORITY
    due: str | None = None
    tags: list[str] = field(default_factory=list)
    repeat: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Task:
        return cls(
            id=data["id"],
            title=data["title"],
            created_at=data.get("created_at", ""),
            done=data.get("done", False),
            done_at=data.get("done_at"),
            priority=data.get("priority", DEFAULT_PRIORITY),
            due=data.get("due"),
            tags=list(data.get("tags", [])),
            repeat=data.get("repeat"),
        )


def is_overdue(task: Task, today: str) -> bool:
    """A task is overdue if it has a due date in the past and isn't done yet.

    `today` is an ISO `YYYY-MM-DD` string; ISO dates compare correctly as strings.
    """
    return task.due is not None and not task.done and task.due < today


def is_due_today(task: Task, today: str) -> bool:
    """A task is due today if its due date is today and it isn't done yet.
    Never true for a task `is_overdue` already covers (that needs `due <
    today`, this needs `due == today`), so a task is at most one of the two.
    """
    return task.due == today and not task.done


_REPEAT_DELTA = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}


def _add_one_month(d: date) -> date:
    """Adds one calendar month to `d`, landing on the same day of the next
    month -- not a fixed 30-day delta, so a task due the 1st stays due on
    the 1st every month. Clamped to the new month's last day when `d.day`
    doesn't exist there (Jan 31 -> Feb 28, or Feb 29 in a leap year).
    """
    year, month = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def _add_one_year(d: date) -> date:
    """Adds one calendar year to `d`, landing on the same month and day
    next year. The only day that doesn't exist in every year is Feb 29,
    which rolls to Feb 28 when the next year isn't a leap year.
    """
    year = d.year + 1
    if d.month == 2 and d.day == 29 and not calendar.isleap(year):
        return date(year, 2, 28)
    return date(year, d.month, d.day)


def _next_repeat_due(today: date, repeat: str) -> date:
    if repeat == "monthly":
        return _add_one_month(today)
    if repeat == "yearly":
        return _add_one_year(today)
    return today + _REPEAT_DELTA[repeat]


def complete_task(tasks: list[Task], task_id: int, today: date) -> tuple[Task, Task | None] | None:
    """Marks the task with this id done (setting `done_at` to the current
    moment) and, if it's recurring, appends the next occurrence to
    `tasks` in place -- same title, priority, tags, and repeat setting,
    due one day (`daily`), one week (`weekly`), one calendar month
    (`monthly`), or one calendar year (`yearly`) from `today`. Returns
    `(completed_task, next_occurrence_or_None)`, or `None` if no task
    with this id exists. Shared by `cmd_done` and the interactive task
    panel in `onepact ui` so this isn't duplicated in two places.
    """
    for t in tasks:
        if t.id == task_id:
            t.done = True
            t.done_at = datetime.now(timezone.utc).isoformat()
            next_task = None
            if t.repeat:
                next_due = _next_repeat_due(today, t.repeat).isoformat()
                next_task = Task(
                    id=max((x.id for x in tasks), default=0) + 1,
                    title=t.title,
                    priority=t.priority,
                    due=next_due,
                    tags=list(t.tags),
                    repeat=t.repeat,
                )
                tasks.append(next_task)
            return t, next_task
    return None


class TaskStore:
    """Persists tasks as JSON in a single file. Not safe for concurrent writers."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = data_dir or DATA_DIR
        self.path = self.data_dir / DATA_FILE

    def load(self) -> list[Task]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        return [Task.from_dict(item) for item in raw]

    def save(self, tasks: list[Task]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            json.dump([t.to_dict() for t in tasks], f, indent=2)

    def next_id(self, tasks: list[Task]) -> int:
        return max((t.id for t in tasks), default=0) + 1


@dataclass
class Entry:
    id: int
    body: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    task_id: int | None = None
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Entry:
        return cls(
            id=data["id"],
            body=data["body"],
            created_at=data.get("created_at", ""),
            task_id=data.get("task_id"),
            tags=list(data.get("tags", [])),
        )


class JournalStore:
    """Persists journal entries as JSON in their own file, separate from tasks."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = data_dir or DATA_DIR
        self.path = self.data_dir / JOURNAL_FILE

    def load(self) -> list[Entry]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        return [Entry.from_dict(item) for item in raw]

    def save(self, entries: list[Entry]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            json.dump([e.to_dict() for e in entries], f, indent=2)

    def next_id(self, entries: list[Entry]) -> int:
        return max((e.id for e in entries), default=0) + 1


@dataclass
class Habit:
    name: str
    frequency: str
    streak: int = 0
    best_streak: int = 0
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    last_checked: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Habit:
        streak = data.get("streak", 0)
        return cls(
            name=data["name"],
            frequency=data.get("frequency", "daily"),
            streak=streak,
            # A habit saved before best_streak existed has no history of its
            # own best run beyond whatever streak it's already at -- default
            # to that rather than 0, so it doesn't look like it's never had
            # a streak at all.
            best_streak=data.get("best_streak", streak),
            created_at=data.get("created_at", ""),
            last_checked=data.get("last_checked"),
        )


_STREAK_GRACE_DAYS = {"daily": 1, "weekly": 7}


def _within_grace_period(today: date, last_checked: date, frequency: str) -> bool:
    """Whether a check-in on `today` continues the streak rather than
    breaking it, given the habit was last checked in on `last_checked`.
    `monthly`/`yearly` use the same calendar arithmetic as a recurring
    task's next occurrence (`_add_one_month`/`_add_one_year`) -- the
    grace period is "within one calendar month/year of the last
    check-in", not a fixed day count, so a 28-day gap into a short
    February isn't treated the same as a 31-day gap into a long month,
    and a year apart is judged by the calendar, not by a count of days
    that would vary with leap years.
    """
    if frequency == "monthly":
        return today <= _add_one_month(last_checked)
    if frequency == "yearly":
        return today <= _add_one_year(last_checked)
    return (today - last_checked).days <= _STREAK_GRACE_DAYS[frequency]


def check_in_habit(habit: Habit, today: date) -> str:
    """Marks `habit` checked in for `today`, mutating it in place.
    Continues the streak if the gap since `last_checked` is within the
    habit's frequency's grace period, resets it to 1 otherwise -- same
    rule either way, just whether it's a break or a continuation.
    `best_streak` tracks the highest the streak has ever reached and
    never goes back down when the current streak resets, so a missed
    check-in doesn't erase the memory of the habit's longest run.
    Returns `"already"` if the habit was already checked in today
    (nothing changes), `"missed"` if a check-in was overdue (streak
    reset to 1), or `"ok"` for a normal increment. Shared by
    `cmd_habit_check` and the interactive habit panel in `onepact ui`
    so the streak rules aren't duplicated in two places.
    """
    today_str = today.isoformat()
    if habit.last_checked == today_str:
        return "already"
    missed = False
    if habit.last_checked is not None:
        last_checked_date = date.fromisoformat(habit.last_checked)
        if not _within_grace_period(today, last_checked_date, habit.frequency):
            habit.streak = 0
            missed = True
    habit.streak += 1
    habit.best_streak = max(habit.best_streak, habit.streak)
    habit.last_checked = today_str
    return "missed" if missed else "ok"


class HabitStore:
    """Persists habits as JSON in their own file, separate from tasks and
    journal entries. Habits are identified by name rather than an int id,
    since every roadmapped habit command (`add`, `check`, `list`) refers to
    one by name.
    """

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = data_dir or DATA_DIR
        self.path = self.data_dir / HABIT_FILE

    def load(self) -> list[Habit]:
        if not self.path.exists():
            return []
        with self.path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        return [Habit.from_dict(item) for item in raw]

    def save(self, habits: list[Habit]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            json.dump([h.to_dict() for h in habits], f, indent=2)
