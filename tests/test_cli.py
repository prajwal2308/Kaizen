import csv
import importlib.metadata
import io
import json
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone

import pytest

from onepact import cli
from onepact.cli import main
from onepact.config import load_config, set_config_value, unset_config_value
from onepact.sqlite_storage import SqliteTaskStore
from onepact.storage import HabitStore, JournalStore, Task, TaskStore


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr("onepact.cli.TaskStore", lambda: TaskStore(data_dir=tmp_path))
    monkeypatch.setattr("onepact.cli.JournalStore", lambda: JournalStore(data_dir=tmp_path))
    # Existing tests target the JSON store directly (e.g. TaskStore(data_dir=tmp_path).load()
    # below), so force backend="json" here regardless of the real default -- this is the
    # "keep JSON store for tests/back-compat" half of switching the CLI's default backend
    # to sqlite. Tests that specifically exercise sqlite-default behavior re-patch
    # onepact.cli.load_config themselves to the unmodified function.
    monkeypatch.setattr(
        "onepact.cli.load_config",
        lambda: {**load_config(data_dir=tmp_path), "backend": "json"},
    )
    monkeypatch.setattr(
        "onepact.cli.set_config_value",
        lambda key, value: set_config_value(key, value, data_dir=tmp_path),
    )
    monkeypatch.setattr(
        "onepact.cli.unset_config_value",
        lambda key: unset_config_value(key, data_dir=tmp_path),
    )
    monkeypatch.setattr(
        "onepact.cli.SqliteTaskStore", lambda: SqliteTaskStore(data_dir=tmp_path)
    )
    monkeypatch.setattr("onepact.cli.HabitStore", lambda: HabitStore(data_dir=tmp_path))


def test_add_and_list(capsys):
    assert main(["add", "buy milk"]) == 0
    assert main(["list"]) == 0
    out = capsys.readouterr().out
    assert "buy milk" in out


def test_done_hides_from_default_list(capsys):
    main(["add", "task one"])
    main(["done", "1"])
    capsys.readouterr()

    main(["list"])
    assert "task one" not in capsys.readouterr().out

    main(["list", "--all"])
    assert "task one" in capsys.readouterr().out


def test_done_unknown_id_errors():
    assert main(["done", "999"]) == 1


def test_done_accepts_multiple_ids(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    main(["add", "task three"])
    capsys.readouterr()

    assert main(["done", "1", "2", "3"]) == 0
    out = capsys.readouterr().out
    assert "Marked #1 done." in out
    assert "Marked #2 done." in out
    assert "Marked #3 done." in out

    tasks = TaskStore(data_dir=tmp_path).load()
    assert all(t.done for t in tasks)


def test_done_multiple_ids_reports_each_unknown_one(capsys, tmp_path):
    main(["add", "task one"])
    capsys.readouterr()

    assert main(["done", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert "Marked #1 done." in captured.out
    assert "No task with id 999" in captured.err

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].done is True


def test_done_with_only_unknown_ids_does_not_write(capsys, tmp_path):
    main(["add", "task one"])
    capsys.readouterr()

    assert main(["done", "998", "999"]) == 1
    err = capsys.readouterr().err
    assert "No task with id 998" in err
    assert "No task with id 999" in err

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].done is False


def test_done_multiple_ids_each_creates_its_own_recurring_occurrence(tmp_path):
    main(["add", "water the plants", "--repeat", "daily"])
    main(["add", "water the garden", "--repeat", "daily"])

    assert main(["done", "1", "2"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == [
        "water the plants",
        "water the garden",
        "water the plants",
        "water the garden",
    ]
    assert [t.id for t in tasks] == [1, 2, 3, 4]


def test_done_dedupes_a_repeated_id_in_one_call(capsys, tmp_path):
    main(["add", "water the plants", "--repeat", "daily"])
    capsys.readouterr()

    assert main(["done", "1", "1"]) == 0
    out = capsys.readouterr().out
    assert out.count("Marked #1 done.") == 1
    assert out.count("Created #") == 1

    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 2
    assert [t.id for t in tasks] == [1, 2]


def test_done_daily_recurring_creates_next_occurrence(capsys, tmp_path):
    main(["add", "water the plants", "--repeat", "daily", "--priority", "high"])
    capsys.readouterr()

    assert main(["done", "1"]) == 0
    out = capsys.readouterr().out
    assert "Marked #1 done." in out
    assert "Created #2: water the plants" in out
    assert "(next daily occurrence)" in out

    today = datetime.now(timezone.utc).date()
    expected_due = (today + timedelta(days=1)).isoformat()
    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 2
    next_task = tasks[1]
    assert next_task.title == "water the plants"
    assert next_task.priority == "high"
    assert next_task.repeat == "daily"
    assert next_task.due == expected_due
    assert next_task.done is False


def test_done_weekly_recurring_creates_next_occurrence(tmp_path):
    main(["add", "take out recycling", "--repeat", "weekly"])

    assert main(["done", "1"]) == 0

    today = datetime.now(timezone.utc).date()
    expected_due = (today + timedelta(days=7)).isoformat()
    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 2
    assert tasks[1].due == expected_due
    assert tasks[1].repeat == "weekly"


def test_done_monthly_recurring_creates_next_occurrence(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "pay rent", "--repeat", "monthly"])
    capsys.readouterr()

    assert main(["done", "1"]) == 0
    out = capsys.readouterr().out
    assert "(next monthly occurrence)" in out

    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 2
    assert tasks[1].due == "2026-02-10"
    assert tasks[1].repeat == "monthly"


def test_done_monthly_recurring_clamps_to_shorter_month(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 31))
    main(["add", "month-end review", "--repeat", "monthly"])

    assert main(["done", "1"]) == 0

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[1].due == "2026-02-28"


def test_done_yearly_recurring_creates_next_occurrence(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 3, 15))
    main(["add", "renew passport", "--repeat", "yearly"])
    capsys.readouterr()

    assert main(["done", "1"]) == 0
    out = capsys.readouterr().out
    assert "(next yearly occurrence)" in out

    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 2
    assert tasks[1].due == "2027-03-15"
    assert tasks[1].repeat == "yearly"


def test_done_yearly_recurring_clamps_leap_day(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2028, 2, 29))
    main(["add", "leap day task", "--repeat", "yearly"])

    assert main(["done", "1"]) == 0

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[1].due == "2029-02-28"


def test_done_recurring_preserves_tags(tmp_path):
    main(["add", "standup", "--repeat", "daily", "--tag", "work", "--tag", "team"])

    main(["done", "1"])

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[1].tags == ["work", "team"]


def test_done_non_recurring_task_creates_no_next_occurrence(capsys, tmp_path):
    main(["add", "one-off task"])
    capsys.readouterr()

    assert main(["done", "1"]) == 0
    out = capsys.readouterr().out
    assert "Created #" not in out

    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 1


def test_done_recurring_marks_original_done_and_keeps_repeat(tmp_path):
    main(["add", "water the plants", "--repeat", "daily"])

    main(["done", "1"])

    tasks = TaskStore(data_dir=tmp_path).load()
    original = tasks[0]
    assert original.done is True
    assert original.done_at is not None
    assert original.repeat == "daily"


def test_done_recurring_chains_across_multiple_completions(tmp_path):
    main(["add", "daily habit", "--repeat", "daily"])

    main(["done", "1"])
    main(["done", "2"])

    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 3
    assert [t.done for t in tasks] == [True, True, False]
    assert tasks[2].title == "daily habit"
    assert tasks[2].repeat == "daily"


def test_done_backs_up_data_before_marking(capsys, tmp_path):
    main(["add", "task one"])
    before = (tmp_path / "tasks.json").read_text()
    capsys.readouterr()

    assert main(["done", "1"]) == 0
    out = capsys.readouterr().out
    assert "Marked #1 done." in out
    assert "Backed up previous data to" in out

    backups = list((tmp_path / "backups").glob("tasks.json.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text() == before


def test_done_unknown_id_creates_no_backup(tmp_path):
    main(["add", "task one"])
    main(["done", "999"])
    assert not (tmp_path / "backups").exists()


def test_undo_reverts_done(capsys, tmp_path):
    main(["add", "task one"])
    main(["done", "1"])
    capsys.readouterr()

    assert main(["undo"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].done is False


def test_undo_reverts_a_multi_id_done(tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    main(["done", "1", "2"])

    assert main(["undo"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.done for t in tasks] == [False, False]


def test_undo_reverts_done_also_removes_the_recurring_next_occurrence(tmp_path):
    main(["add", "water the plants", "--repeat", "daily"])
    main(["done", "1"])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 2

    assert main(["undo"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 1
    assert tasks[0].done is False


def test_add_default_priority_is_med(capsys):
    main(["add", "no priority given"])
    main(["list"])
    out = capsys.readouterr().out
    assert "(med) no priority given" in out


def test_add_uses_config_default_priority(capsys, tmp_path):
    (tmp_path / "config.toml").write_text('priority = "high"\n')

    main(["add", "task with config default"])
    main(["list"])
    out = capsys.readouterr().out
    assert "(high) task with config default" in out


def test_add_explicit_priority_overrides_config(tmp_path):
    (tmp_path / "config.toml").write_text('priority = "high"\n')

    main(["add", "explicit wins", "--priority", "low"])

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].priority == "low"


def test_config_show_default(capsys):
    assert main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "priority = med" in out


def test_config_show_reflects_file(capsys, tmp_path):
    (tmp_path / "config.toml").write_text('priority = "high"\n')

    main(["config", "show"])
    out = capsys.readouterr().out
    assert "priority = high" in out


def test_config_show_includes_unknown_keys_from_file(capsys, tmp_path):
    (tmp_path / "config.toml").write_text('priority = "high"\nmystery = "value"\n')

    main(["config", "show"])
    out = capsys.readouterr().out
    assert "priority = high" in out
    assert "mystery = value" in out


def test_config_set_preserves_other_keys_via_cli(tmp_path):
    (tmp_path / "config.toml").write_text('mystery = "kept"\npriority = "low"\n')

    main(["config", "set", "priority", "high"])

    text = (tmp_path / "config.toml").read_text()
    assert 'mystery = "kept"' in text
    assert 'priority = "high"' in text


def test_config_set_updates_value(capsys, tmp_path):
    assert main(["config", "set", "priority", "high"]) == 0
    out = capsys.readouterr().out
    assert "Set priority = high" in out

    main(["config", "show"])
    out = capsys.readouterr().out
    assert "priority = high" in out


def test_config_set_then_add_uses_new_default(tmp_path):
    main(["config", "set", "priority", "high"])

    main(["add", "task after config set"])

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].priority == "high"


def test_config_set_unknown_key_errors(capsys):
    assert main(["config", "set", "bogus", "value"]) == 1
    err = capsys.readouterr().err
    assert "Unknown config key" in err


def test_config_set_invalid_priority_value_errors(capsys, tmp_path):
    assert main(["config", "set", "priority", "urgent"]) == 1
    err = capsys.readouterr().err
    assert "Invalid value" in err
    assert not (tmp_path / "config.toml").exists()


def test_config_unset_resets_value_to_default(capsys, tmp_path):
    main(["config", "set", "priority", "high"])
    capsys.readouterr()

    assert main(["config", "unset", "priority"]) == 0
    out = capsys.readouterr().out
    assert "Unset priority (back to default: med)" in out

    main(["config", "show"])
    out = capsys.readouterr().out
    assert "priority = med" in out


def test_config_unset_preserves_other_keys(tmp_path):
    (tmp_path / "config.toml").write_text('mystery = "kept"\npriority = "high"\n')

    main(["config", "unset", "priority"])

    text = (tmp_path / "config.toml").read_text()
    assert 'mystery = "kept"' in text
    assert "priority" not in text


def test_config_unset_already_at_default_is_a_no_op_success(capsys):
    assert main(["config", "unset", "priority"]) == 0
    out = capsys.readouterr().out
    assert "priority was already using its default: med" in out


def test_config_unset_then_add_uses_built_in_default(tmp_path):
    main(["config", "set", "priority", "high"])
    main(["config", "unset", "priority"])

    main(["add", "task after config unset"])

    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].priority == "med"


def test_config_unset_unknown_key_errors(capsys):
    assert main(["config", "unset", "bogus"]) == 1
    err = capsys.readouterr().err
    assert "Unknown config key" in err


def test_config_unset_backend_resets_to_sqlite(capsys, tmp_path):
    main(["config", "set", "backend", "json"])
    capsys.readouterr()

    assert main(["config", "unset", "backend"]) == 0
    out = capsys.readouterr().out
    assert "Unset backend (back to default: sqlite)" in out


def test_migrate_json_to_sqlite_copies_tasks(capsys, tmp_path):
    main(["add", "write tests", "--priority", "high", "--tag", "work"])
    main(["add", "ship it", "--due", "2026-09-22", "--repeat", "weekly"])
    capsys.readouterr()

    assert main(["migrate", "json-to-sqlite"]) == 0
    out = capsys.readouterr().out
    assert "Migrated 2 task(s)" in out

    sqlite_tasks = SqliteTaskStore(data_dir=tmp_path).load()
    json_tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in sqlite_tasks] == ["write tests", "ship it"]
    assert sqlite_tasks[0].priority == "high"
    assert sqlite_tasks[0].tags == ["work"]
    assert sqlite_tasks[1].repeat == "weekly"
    # The JSON store is untouched -- this is a copy, not a move.
    assert [t.title for t in json_tasks] == ["write tests", "ship it"]


def test_migrate_json_to_sqlite_handles_empty_store(capsys):
    assert main(["migrate", "json-to-sqlite"]) == 0
    out = capsys.readouterr().out
    assert "Migrated 0 task(s)" in out


def test_migrate_refuses_to_overwrite_existing_sqlite_data(capsys, tmp_path):
    main(["add", "original json task"])
    capsys.readouterr()
    SqliteTaskStore(data_dir=tmp_path).save(
        [Task(id=99, title="already migrated task")]
    )

    assert main(["migrate", "json-to-sqlite"]) == 1
    err = capsys.readouterr().err
    assert "already has 1 task(s)" in err

    sqlite_tasks = SqliteTaskStore(data_dir=tmp_path).load()
    assert [t.title for t in sqlite_tasks] == ["already migrated task"]


def test_migrate_invalid_direction_errors():
    with pytest.raises(SystemExit):
        main(["migrate", "sqlite-to-json"])


def test_migrate_round_trip_preserves_every_field(tmp_path):
    main(["add", "no due, no tags, low priority", "--priority", "low"])
    main(
        ["add", "multi-tag high priority", "--priority", "high", "--tag", "work",
         "--tag", "urgent", "--tag", "home"]
    )
    main(["add", "due and weekly repeat", "--due", "2026-10-01", "--repeat", "weekly"])
    main(["add", "daily repeat, will be completed", "--repeat", "daily"])
    main(["done", "4"])

    original = TaskStore(data_dir=tmp_path).load()
    # #5 is the auto-created next occurrence of the completed daily task.
    assert [t.id for t in original] == [1, 2, 3, 4, 5]

    assert main(["migrate", "json-to-sqlite"]) == 0

    migrated = SqliteTaskStore(data_dir=tmp_path).load()
    assert len(migrated) == len(original)
    for orig, got in zip(original, migrated):
        assert got.id == orig.id
        assert got.title == orig.title
        assert got.created_at == orig.created_at
        assert got.done == orig.done
        assert got.done_at == orig.done_at
        assert got.priority == orig.priority
        assert got.due == orig.due
        assert got.tags == orig.tags
        assert got.repeat == orig.repeat


def _use_real_backend_default(monkeypatch, tmp_path):
    """Undoes the autouse fixture's forced backend="json" for a single test,
    so `add`/`list`/etc. exercise whatever backend config.py actually
    defaults to (sqlite).
    """
    monkeypatch.setattr("onepact.cli.load_config", lambda: load_config(data_dir=tmp_path))


def test_default_backend_is_sqlite_when_unconfigured(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)

    main(["add", "stored in sqlite"])
    main(["list"])
    out = capsys.readouterr().out
    assert "stored in sqlite" in out

    assert SqliteTaskStore(data_dir=tmp_path).path.exists()
    assert not TaskStore(data_dir=tmp_path).path.exists()


def test_config_set_backend_json_switches_back_to_json_store(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    set_config_value("backend", "json", data_dir=tmp_path)

    main(["add", "stored in json"])
    main(["list"])
    out = capsys.readouterr().out
    assert "stored in json" in out

    assert TaskStore(data_dir=tmp_path).path.exists()
    assert not SqliteTaskStore(data_dir=tmp_path).path.exists()


def test_sqlite_backend_auto_migrates_existing_json_tasks(capsys, tmp_path, monkeypatch):
    main(["add", "already in json", "--priority", "high", "--tag", "work"])
    capsys.readouterr()

    _use_real_backend_default(monkeypatch, tmp_path)
    main(["list"])
    out = capsys.readouterr().out
    assert "already in json" in out

    sqlite_tasks = SqliteTaskStore(data_dir=tmp_path).load()
    assert [t.title for t in sqlite_tasks] == ["already in json"]
    assert sqlite_tasks[0].priority == "high"
    assert sqlite_tasks[0].tags == ["work"]
    # A copy, not a move -- the JSON file is untouched.
    json_tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in json_tasks] == ["already in json"]


def test_sqlite_backend_does_not_re_migrate_once_db_exists(tmp_path, monkeypatch):
    main(["add", "original"])
    _use_real_backend_default(monkeypatch, tmp_path)
    main(["list"])  # triggers the one-time auto-migration

    # A task added directly to the JSON store afterwards should not appear --
    # the sqlite db already exists, so it's no longer auto-migrated from.
    tasks = TaskStore(data_dir=tmp_path).load()
    tasks.append(Task(id=2, title="added to json after migration"))
    TaskStore(data_dir=tmp_path).save(tasks)

    sqlite_tasks = SqliteTaskStore(data_dir=tmp_path).load()
    assert [t.title for t in sqlite_tasks] == ["original"]


def test_migrate_command_ignores_backend_config(capsys, tmp_path):
    (tmp_path / "config.toml").write_text('backend = "sqlite"\n')
    main(["add", "json task"])
    capsys.readouterr()

    assert main(["migrate", "json-to-sqlite"]) == 0
    out = capsys.readouterr().out
    assert "Migrated 1 task(s)" in out
    assert [t.title for t in TaskStore(data_dir=tmp_path).load()] == ["json task"]


def test_journal_task_link_checks_active_backend(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    main(["add", "task in sqlite"])
    capsys.readouterr()

    assert main(["journal", "note about it", "--task", "1"]) == 0
    out = capsys.readouterr().out
    assert "linked to task #1" in out

    assert main(["journal", "bad link", "--task", "999"]) == 1
    err = capsys.readouterr().err
    assert "No task with id 999" in err


def test_config_set_backend_rejects_invalid_value(capsys):
    assert main(["config", "set", "backend", "xml"]) == 1
    err = capsys.readouterr().err
    assert "Invalid value 'xml' for 'backend'" in err


def test_config_set_backend_accepts_sqlite(tmp_path):
    main(["config", "set", "backend", "sqlite"])
    text = (tmp_path / "config.toml").read_text()
    assert 'backend = "sqlite"' in text


def test_export_json_to_stdout(capsys):
    main(["add", "write tests", "--priority", "high", "--tag", "work", "--tag", "urgent"])
    main(["add", "ship it", "--due", "2026-09-22", "--repeat", "weekly"])
    main(["done", "1"])
    capsys.readouterr()

    assert main(["export", "--format", "json"]) == 0
    out = capsys.readouterr().out
    tasks = json.loads(out)
    assert [t["title"] for t in tasks] == ["write tests", "ship it"]
    assert tasks[0]["priority"] == "high"
    assert tasks[0]["tags"] == ["work", "urgent"]
    assert tasks[0]["done"] is True
    assert tasks[0]["done_at"] is not None
    assert tasks[1]["due"] == "2026-09-22"
    assert tasks[1]["repeat"] == "weekly"


def test_export_json_empty_store(capsys):
    assert main(["export", "--format", "json"]) == 0
    out = capsys.readouterr().out
    assert json.loads(out) == []


def test_export_csv_to_stdout(capsys):
    main(["add", "write tests", "--priority", "high", "--tag", "work", "--tag", "urgent"])
    main(["add", "ship it", "--due", "2026-09-22", "--repeat", "weekly"])
    main(["done", "1"])
    capsys.readouterr()

    assert main(["export", "--format", "csv"]) == 0
    out = capsys.readouterr().out
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0] == [
        "id", "title", "priority", "due", "done", "done_at", "created_at", "tags", "repeat",
    ]
    assert rows[1][0:5] == ["1", "write tests", "high", "", "true"]
    assert rows[1][7] == "work;urgent"
    assert rows[2][0:5] == ["2", "ship it", "med", "2026-09-22", "false"]
    assert rows[2][8] == "weekly"


def test_export_csv_empty_store(capsys):
    assert main(["export", "--format", "csv"]) == 0
    out = capsys.readouterr().out
    rows = list(csv.reader(io.StringIO(out)))
    assert len(rows) == 1
    assert rows[0][0] == "id"


def test_export_json_to_file(capsys, tmp_path):
    main(["add", "write tests"])
    capsys.readouterr()

    out_file = tmp_path / "export.json"
    assert main(["export", "--format", "json", "--output", str(out_file)]) == 0
    msg = capsys.readouterr().out
    assert f"Exported 1 task(s) to {out_file}" in msg

    tasks = json.loads(out_file.read_text())
    assert [t["title"] for t in tasks] == ["write tests"]


def test_export_csv_to_file(capsys, tmp_path):
    main(["add", "write tests"])
    capsys.readouterr()

    out_file = tmp_path / "export.csv"
    assert main(["export", "--format", "csv", "-o", str(out_file)]) == 0
    msg = capsys.readouterr().out
    assert f"Exported 1 task(s) to {out_file}" in msg

    rows = list(csv.reader(io.StringIO(out_file.read_text())))
    assert rows[1][1] == "write tests"


def test_export_without_format_or_inferable_output_errors(capsys):
    assert main(["export"]) == 1
    err = capsys.readouterr().err
    assert "Cannot infer format from --output" in err


def test_export_infers_json_format_from_output_extension(capsys, tmp_path):
    main(["add", "write tests"])
    capsys.readouterr()

    out_file = tmp_path / "export.json"
    assert main(["export", "--output", str(out_file)]) == 0
    tasks = json.loads(out_file.read_text())
    assert [t["title"] for t in tasks] == ["write tests"]


def test_export_infers_csv_format_from_output_extension(capsys, tmp_path):
    main(["add", "write tests"])
    capsys.readouterr()

    out_file = tmp_path / "export.csv"
    assert main(["export", "--output", str(out_file)]) == 0
    rows = list(csv.reader(io.StringIO(out_file.read_text())))
    assert rows[1][1] == "write tests"


def test_export_format_flag_overrides_output_extension(capsys, tmp_path):
    main(["add", "write tests"])
    capsys.readouterr()

    out_file = tmp_path / "export.txt"
    assert main(["export", "--format", "json", "--output", str(out_file)]) == 0
    tasks = json.loads(out_file.read_text())
    assert [t["title"] for t in tasks] == ["write tests"]


def test_export_unknown_output_extension_without_format_errors(capsys, tmp_path):
    out_file = tmp_path / "export.txt"
    assert main(["export", "--output", str(out_file)]) == 1
    err = capsys.readouterr().err
    assert "Cannot infer format from --output" in err
    assert not out_file.exists()


def test_export_without_output_still_requires_format(capsys):
    assert main(["export", "--what", "journal"]) == 1
    err = capsys.readouterr().err
    assert "Cannot infer format from --output" in err


def test_export_rejects_invalid_format():
    with pytest.raises(SystemExit):
        main(["export", "--format", "xml"])


def test_export_reads_from_active_backend(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    main(["add", "stored in sqlite"])
    capsys.readouterr()

    assert main(["export", "--format", "json"]) == 0
    tasks = json.loads(capsys.readouterr().out)
    assert [t["title"] for t in tasks] == ["stored in sqlite"]


def test_import_json_round_trips_with_export(capsys, tmp_path):
    main(["add", "write tests", "--priority", "high", "--tag", "work", "--tag", "urgent"])
    main(["add", "ship it", "--due", "2026-09-22", "--repeat", "weekly"])
    main(["done", "1"])
    capsys.readouterr()

    export_file = tmp_path / "export.json"
    main(["export", "--format", "json", "--output", str(export_file)])
    original = TaskStore(data_dir=tmp_path).load()

    # Clear the store, then import the export back in.
    TaskStore(data_dir=tmp_path).save([])
    capsys.readouterr()

    assert main(["import", str(export_file)]) == 0
    out = capsys.readouterr().out
    assert f"Imported 2 task(s) from {export_file}" in out

    imported = TaskStore(data_dir=tmp_path).load()
    assert len(imported) == 2
    for orig, got in zip(original, imported):
        assert got.title == orig.title
        assert got.priority == orig.priority
        assert got.due == orig.due
        assert got.tags == orig.tags
        assert got.repeat == orig.repeat
        assert got.done == orig.done
        assert got.done_at == orig.done_at
        assert got.created_at == orig.created_at


def test_import_csv_round_trips_with_export(capsys, tmp_path):
    main(["add", "write tests", "--priority", "high", "--tag", "work", "--tag", "urgent"])
    main(["add", "ship it", "--due", "2026-09-22", "--repeat", "weekly"])
    main(["done", "1"])
    capsys.readouterr()

    export_file = tmp_path / "export.csv"
    main(["export", "--format", "csv", "--output", str(export_file)])
    original = TaskStore(data_dir=tmp_path).load()

    TaskStore(data_dir=tmp_path).save([])
    capsys.readouterr()

    assert main(["import", str(export_file)]) == 0
    imported = TaskStore(data_dir=tmp_path).load()
    assert len(imported) == 2
    for orig, got in zip(original, imported):
        assert got.title == orig.title
        assert got.priority == orig.priority
        assert got.due == orig.due
        assert got.tags == orig.tags
        assert got.repeat == orig.repeat
        assert got.done == orig.done
        assert got.done_at == orig.done_at


def test_import_infers_format_from_extension(tmp_path):
    (tmp_path / "data.json").write_text(json.dumps([{"id": 1, "title": "from json ext"}]))
    main(["import", str(tmp_path / "data.json")])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["from json ext"]


def test_import_format_flag_overrides_extension(tmp_path):
    (tmp_path / "data.txt").write_text(json.dumps([{"id": 1, "title": "from txt override"}]))
    main(["import", str(tmp_path / "data.txt"), "--format", "json"])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["from txt override"]


def test_import_unknown_extension_without_format_errors(capsys, tmp_path):
    data_file = tmp_path / "data.txt"
    data_file.write_text("[]")
    assert main(["import", str(data_file)]) == 1
    err = capsys.readouterr().err
    assert "Cannot infer format" in err


def test_import_missing_file_errors(capsys, tmp_path):
    missing = tmp_path / "missing.json"
    assert main(["import", str(missing)]) == 1
    err = capsys.readouterr().err
    assert f"No such file: {missing}" in err


def test_import_malformed_json_errors(capsys, tmp_path):
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("not json")
    assert main(["import", str(bad_file)]) == 1
    err = capsys.readouterr().err
    assert f"Could not parse {bad_file} as json" in err


def test_import_appends_to_existing_tasks_with_new_ids(tmp_path):
    main(["add", "already here"])
    export_file = tmp_path / "export.json"
    main(["export", "--format", "json", "--output", str(export_file)])

    main(["import", str(export_file)])

    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["already here", "already here"]
    assert [t.id for t in tasks] == [1, 2]


def test_import_json_missing_optional_fields_uses_defaults(tmp_path):
    (tmp_path / "minimal.json").write_text(json.dumps([{"id": 1, "title": "bare minimum"}]))
    main(["import", str(tmp_path / "minimal.json")])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].priority == "med"
    assert tasks[0].done is False
    assert tasks[0].tags == []


def test_import_writes_to_active_backend(capsys, tmp_path, monkeypatch):
    export_file = tmp_path / "export.json"
    export_file.write_text(json.dumps([{"id": 1, "title": "goes to sqlite"}]))

    _use_real_backend_default(monkeypatch, tmp_path)
    assert main(["import", str(export_file)]) == 0

    tasks = SqliteTaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["goes to sqlite"]


def test_export_import_round_trip_via_sqlite_backend(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    main(["add", "write tests", "--priority", "high", "--tag", "work", "--tag", "urgent"])
    main(["add", "ship it", "--due", "2026-09-22", "--repeat", "weekly"])
    main(["done", "1"])
    capsys.readouterr()

    export_file = tmp_path / "export.json"
    main(["export", "--format", "json", "--output", str(export_file)])
    original = SqliteTaskStore(data_dir=tmp_path).load()

    SqliteTaskStore(data_dir=tmp_path).save([])
    capsys.readouterr()

    assert main(["import", str(export_file)]) == 0
    imported = SqliteTaskStore(data_dir=tmp_path).load()
    assert len(imported) == 2
    for orig, got in zip(original, imported):
        assert got.title == orig.title
        assert got.priority == orig.priority
        assert got.due == orig.due
        assert got.tags == orig.tags
        assert got.repeat == orig.repeat
        assert got.done == orig.done
        assert got.done_at == orig.done_at
        assert got.created_at == orig.created_at


def test_export_what_journal_json_to_stdout(capsys):
    main(["add", "placeholder"])
    main(["journal", "hit the gym", "--tag", "health"])
    main(["journal", "finished the report", "--task", "1"])
    capsys.readouterr()

    assert main(["export", "--what", "journal", "--format", "json"]) == 0
    out = capsys.readouterr().out
    entries = json.loads(out)
    assert [e["body"] for e in entries] == ["hit the gym", "finished the report"]
    assert entries[0]["tags"] == ["health"]
    assert entries[1]["task_id"] == 1


def test_export_what_journal_csv_to_stdout(capsys):
    main(["journal", "hit the gym", "--tag", "health"])
    capsys.readouterr()

    assert main(["export", "--what", "journal", "--format", "csv"]) == 0
    out = capsys.readouterr().out
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0] == ["id", "body", "created_at", "task_id", "tags"]
    assert rows[1][1] == "hit the gym"
    assert rows[1][4] == "health"


def test_export_what_habits_json_to_stdout(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    assert main(["export", "--what", "habits", "--format", "json"]) == 0
    out = capsys.readouterr().out
    habits = json.loads(out)
    assert habits[0]["name"] == "exercise"
    assert habits[0]["streak"] == 1


def test_export_what_habits_csv_to_stdout(capsys):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["export", "--what", "habits", "--format", "csv"]) == 0
    out = capsys.readouterr().out
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0] == ["name", "frequency", "streak", "best_streak", "created_at", "last_checked"]
    assert rows[1][0:4] == ["exercise", "daily", "0", "0"]


def test_export_what_defaults_to_tasks(capsys):
    main(["add", "a task"])
    capsys.readouterr()

    assert main(["export", "--format", "json"]) == 0
    out = capsys.readouterr().out
    tasks = json.loads(out)
    assert [t["title"] for t in tasks] == ["a task"]


def test_export_what_archive_json_to_stdout(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="old done task",
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            )
        ]
    )
    main(["archive"])
    capsys.readouterr()

    assert main(["export", "--what", "archive", "--format", "json"]) == 0
    out = capsys.readouterr().out
    tasks = json.loads(out)
    assert [t["title"] for t in tasks] == ["old done task"]
    assert tasks[0]["priority"] == "high"


def test_export_what_archive_csv_to_stdout(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])
    capsys.readouterr()

    assert main(["export", "--what", "archive", "--format", "csv"]) == 0
    out = capsys.readouterr().out
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0] == [
        "id", "title", "priority", "due", "done", "done_at", "created_at", "tags", "repeat",
    ]
    assert rows[1][1] == "old done task"


def test_export_what_archive_empty(capsys):
    assert main(["export", "--what", "archive", "--format", "json"]) == 0
    out = capsys.readouterr().out
    assert json.loads(out) == []


def test_import_archive_round_trips_with_export(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="old done task",
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            )
        ]
    )
    main(["archive"])
    capsys.readouterr()

    export_file = tmp_path / "archive_export.json"
    main(["export", "--what", "archive", "--format", "json", "--output", str(export_file)])
    original = json.loads((tmp_path / "archive.json").read_text())

    (tmp_path / "archive.json").write_text("[]")
    capsys.readouterr()

    assert main(["import", str(export_file), "--what", "archive"]) == 0
    out = capsys.readouterr().out
    assert f"Imported 1 archived task(s) from {export_file}" in out

    imported = json.loads((tmp_path / "archive.json").read_text())
    assert len(imported) == 1
    assert imported[0]["title"] == original[0]["title"]
    assert imported[0]["priority"] == original[0]["priority"]


def test_import_archive_csv_round_trips_with_export(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="old done task",
                priority="high",
                tags=["work"],
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            )
        ]
    )
    main(["archive"])

    export_file = tmp_path / "archive_export.csv"
    main(["export", "--what", "archive", "--format", "csv", "--output", str(export_file)])

    (tmp_path / "archive.json").write_text("[]")

    assert main(["import", str(export_file), "--what", "archive"]) == 0
    imported = json.loads((tmp_path / "archive.json").read_text())
    assert len(imported) == 1
    assert imported[0]["title"] == "old done task"
    assert imported[0]["priority"] == "high"
    assert imported[0]["tags"] == ["work"]


def test_import_archive_assigns_fresh_ids_scoped_to_the_archive(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="already archived", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    export_file = tmp_path / "archive_export.json"
    main(["export", "--what", "archive", "--format", "json", "--output", str(export_file)])

    main(["import", str(export_file), "--what", "archive"])
    archived = json.loads((tmp_path / "archive.json").read_text())
    assert [a["title"] for a in archived] == ["already archived", "already archived"]
    assert [a["id"] for a in archived] == [1, 2]


def test_import_archive_does_not_touch_the_active_task_list(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    export_file = tmp_path / "archive_export.json"
    main(["export", "--what", "archive", "--format", "json", "--output", str(export_file)])

    main(["import", str(export_file), "--what", "archive"])
    assert TaskStore(data_dir=tmp_path).load() == []


def test_import_archive_malformed_json_errors(capsys, tmp_path):
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("not json")
    assert main(["import", str(bad_file), "--what", "archive"]) == 1
    err = capsys.readouterr().err
    assert f"Could not parse {bad_file} as json" in err


def test_import_journal_round_trips_with_export(capsys, tmp_path):
    main(["add", "placeholder"])
    main(["journal", "hit the gym", "--tag", "health"])
    main(["journal", "finished the report", "--task", "1"])
    capsys.readouterr()

    export_file = tmp_path / "journal_export.json"
    main(["export", "--what", "journal", "--format", "json", "--output", str(export_file)])
    original = JournalStore(data_dir=tmp_path).load()

    JournalStore(data_dir=tmp_path).save([])
    capsys.readouterr()

    assert main(["import", str(export_file), "--what", "journal"]) == 0
    out = capsys.readouterr().out
    assert f"Imported 2 journal entry(s) from {export_file}" in out

    imported = JournalStore(data_dir=tmp_path).load()
    assert len(imported) == 2
    for orig, got in zip(original, imported):
        assert got.body == orig.body
        assert got.tags == orig.tags
        assert got.task_id == orig.task_id
        assert got.created_at == orig.created_at


def test_import_journal_csv_round_trips_with_export(tmp_path):
    main(["journal", "hit the gym", "--tag", "health"])
    export_file = tmp_path / "journal_export.csv"
    main(["export", "--what", "journal", "--format", "csv", "--output", str(export_file)])
    original = JournalStore(data_dir=tmp_path).load()

    JournalStore(data_dir=tmp_path).save([])

    assert main(["import", str(export_file), "--what", "journal"]) == 0
    imported = JournalStore(data_dir=tmp_path).load()
    assert len(imported) == 1
    assert imported[0].body == original[0].body
    assert imported[0].tags == original[0].tags


def test_import_journal_assigns_new_ids(tmp_path):
    main(["journal", "already here"])
    export_file = tmp_path / "journal_export.json"
    main(["export", "--what", "journal", "--format", "json", "--output", str(export_file)])

    main(["import", str(export_file), "--what", "journal"])

    entries = JournalStore(data_dir=tmp_path).load()
    assert [e.body for e in entries] == ["already here", "already here"]
    assert [e.id for e in entries] == [1, 2]


def test_import_habits_round_trips_with_export(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    export_file = tmp_path / "habits_export.json"
    main(["export", "--what", "habits", "--format", "json", "--output", str(export_file)])

    HabitStore(data_dir=tmp_path).save([])
    capsys.readouterr()

    assert main(["import", str(export_file), "--what", "habits"]) == 0
    out = capsys.readouterr().out
    assert f"Imported 1 habit(s) from {export_file}" in out

    imported = HabitStore(data_dir=tmp_path).load()
    assert len(imported) == 1
    assert imported[0].name == "exercise"
    assert imported[0].streak == 1


def test_import_habits_csv_round_trips_with_export(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    export_file = tmp_path / "habits_export.csv"
    main(["export", "--what", "habits", "--format", "csv", "--output", str(export_file)])

    HabitStore(data_dir=tmp_path).save([])

    assert main(["import", str(export_file), "--what", "habits"]) == 0
    imported = HabitStore(data_dir=tmp_path).load()
    assert len(imported) == 1
    assert imported[0].name == "exercise"
    assert imported[0].frequency == "daily"


def test_import_habits_csv_round_trips_best_streak(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 1))
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 2))
    main(["habit", "check", "exercise"])

    export_file = tmp_path / "habits_export.csv"
    main(["export", "--what", "habits", "--format", "csv", "--output", str(export_file)])
    HabitStore(data_dir=tmp_path).save([])

    assert main(["import", str(export_file), "--what", "habits"]) == 0
    imported = HabitStore(data_dir=tmp_path).load()
    assert imported[0].streak == 2
    assert imported[0].best_streak == 2


def test_import_habits_skips_names_that_already_exist(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    export_file = tmp_path / "habits_export.json"
    main(["export", "--what", "habits", "--format", "json", "--output", str(export_file)])
    capsys.readouterr()

    assert main(["import", str(export_file), "--what", "habits"]) == 0
    captured = capsys.readouterr()
    assert "Imported 0 habit(s)" in captured.out
    assert "Skipped 1 habit(s) with a name that already exists" in captured.err

    habits = HabitStore(data_dir=tmp_path).load()
    assert len(habits) == 1


def test_import_habits_csv_without_best_streak_column_defaults_to_streak(tmp_path):
    old_export = tmp_path / "old_export.csv"
    old_export.write_text(
        "name,frequency,streak,created_at,last_checked\n"
        "exercise,daily,5,2026-01-01T00:00:00+00:00,2026-01-05\n"
    )

    assert main(["import", str(old_export), "--what", "habits"]) == 0
    imported = HabitStore(data_dir=tmp_path).load()
    assert imported[0].streak == 5
    assert imported[0].best_streak == 5


def test_import_journal_malformed_json_errors(capsys, tmp_path):
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("not json")
    assert main(["import", str(bad_file), "--what", "journal"]) == 1
    err = capsys.readouterr().err
    assert f"Could not parse {bad_file} as json" in err


def test_import_habits_malformed_json_errors(capsys, tmp_path):
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("not json")
    assert main(["import", str(bad_file), "--what", "habits"]) == 1
    err = capsys.readouterr().err
    assert f"Could not parse {bad_file} as json" in err


def test_add_with_priority_shown_in_list(capsys):
    main(["add", "fix the outage", "--priority", "high"])
    main(["list"])
    out = capsys.readouterr().out
    assert "(high) fix the outage" in out


def test_list_sorts_by_priority_high_first(capsys):
    main(["add", "low task", "--priority", "low"])
    main(["add", "high task", "--priority", "high"])
    main(["add", "med task", "--priority", "med"])
    capsys.readouterr()

    main(["list"])
    out = capsys.readouterr().out
    assert out.index("high task") < out.index("med task") < out.index("low task")


def test_list_sort_priority_is_the_default(capsys):
    main(["add", "low task", "--priority", "low"])
    main(["add", "high task", "--priority", "high"])
    capsys.readouterr()

    main(["list", "--sort", "priority"])
    out = capsys.readouterr().out
    assert out.index("high task") < out.index("low task")


def test_list_sort_due_earliest_first(capsys):
    main(["add", "due later", "--due", "2026-12-01"])
    main(["add", "due sooner", "--due", "2026-10-01"])
    main(["add", "no due date"])
    capsys.readouterr()

    main(["list", "--sort", "due"])
    out = capsys.readouterr().out
    assert out.index("due sooner") < out.index("due later") < out.index("no due date")


def test_list_sort_created_oldest_first(capsys):
    main(["add", "created first"])
    main(["add", "created second"])
    main(["add", "created third"])
    capsys.readouterr()

    main(["list", "--sort", "created"])
    out = capsys.readouterr().out
    assert out.index("created first") < out.index("created second") < out.index("created third")


def test_list_sort_invalid_choice_errors():
    with pytest.raises(SystemExit):
        main(["list", "--sort", "bogus"])


def test_list_overdue_shows_only_overdue_tasks(capsys):
    main(["add", "past due", "--due", "2000-01-01"])
    main(["add", "future due", "--due", "2099-01-01"])
    main(["add", "no due date"])
    capsys.readouterr()

    main(["list", "--overdue"])
    out = capsys.readouterr().out
    assert "past due" in out
    assert "future due" not in out
    assert "no due date" not in out


def test_list_overdue_excludes_done_tasks(capsys):
    main(["add", "past due", "--due", "2000-01-01"])
    main(["done", "1"])
    capsys.readouterr()

    main(["list", "--overdue"])
    out = capsys.readouterr().out
    assert "No tasks." in out


def test_list_overdue_no_matches(capsys):
    main(["add", "future due", "--due", "2099-01-01"])
    capsys.readouterr()

    assert main(["list", "--overdue"]) == 0
    out = capsys.readouterr().out
    assert "No tasks." in out


def test_list_overdue_combines_with_tag(capsys):
    main(["add", "overdue work task", "--due", "2000-01-01", "--tag", "work"])
    main(["add", "overdue home task", "--due", "2000-01-01", "--tag", "home"])
    capsys.readouterr()

    main(["list", "--overdue", "--tag", "work"])
    out = capsys.readouterr().out
    assert "overdue work task" in out
    assert "overdue home task" not in out


def test_list_filters_by_priority(capsys):
    main(["add", "high task", "--priority", "high"])
    main(["add", "low task", "--priority", "low"])
    capsys.readouterr()

    main(["list", "--priority", "high"])
    out = capsys.readouterr().out
    assert "high task" in out
    assert "low task" not in out


def test_list_combines_tag_and_priority(capsys):
    main(["add", "work high", "--priority", "high", "--tag", "work"])
    main(["add", "work low", "--priority", "low", "--tag", "work"])
    main(["add", "home high", "--priority", "high", "--tag", "home"])
    capsys.readouterr()

    main(["list", "--tag", "work", "--priority", "high"])
    out = capsys.readouterr().out
    assert "work high" in out
    assert "work low" not in out
    assert "home high" not in out


def test_list_priority_invalid_choice_errors():
    with pytest.raises(SystemExit):
        main(["list", "--priority", "urgent"])


def test_list_overdue_combines_with_priority(capsys):
    main(["add", "overdue high", "--due", "2000-01-01", "--priority", "high"])
    main(["add", "overdue low", "--due", "2000-01-01", "--priority", "low"])
    capsys.readouterr()

    main(["list", "--overdue", "--priority", "high"])
    out = capsys.readouterr().out
    assert "overdue high" in out
    assert "overdue low" not in out


def test_list_combines_tag_priority_and_overdue(capsys):
    main(["add", "match", "--due", "2000-01-01", "--priority", "high", "--tag", "work"])
    main(["add", "wrong priority", "--due", "2000-01-01", "--priority", "low", "--tag", "work"])
    main(["add", "wrong tag", "--due", "2000-01-01", "--priority", "high", "--tag", "home"])
    main(["add", "not overdue", "--due", "2099-01-01", "--priority", "high", "--tag", "work"])
    capsys.readouterr()

    main(["list", "--tag", "work", "--priority", "high", "--overdue"])
    out = capsys.readouterr().out
    assert "match" in out
    assert "wrong priority" not in out
    assert "wrong tag" not in out
    assert "not overdue" not in out


def test_list_sort_applies_after_overdue_filter(capsys):
    main(["add", "overdue later", "--due", "2000-01-05"])
    main(["add", "overdue sooner", "--due", "2000-01-01"])
    main(["add", "not overdue", "--due", "2099-01-01"])
    capsys.readouterr()

    main(["list", "--overdue", "--sort", "due"])
    out = capsys.readouterr().out
    assert "not overdue" not in out
    assert out.index("overdue sooner") < out.index("overdue later")


def test_list_sort_due_with_all_undated_tasks_orders_by_id(capsys):
    main(["add", "first"])
    main(["add", "second"])
    main(["add", "third"])
    capsys.readouterr()

    main(["list", "--sort", "due"])
    out = capsys.readouterr().out
    assert out.index("first") < out.index("second") < out.index("third")


def test_add_with_due_shown_in_list(capsys):
    main(["add", "renew passport", "--due", "2099-01-01"])
    main(["list"])
    out = capsys.readouterr().out
    assert "[due 2099-01-01]" in out
    assert "OVERDUE" not in out


def test_list_marks_past_due_task_overdue(capsys):
    main(["add", "pay rent", "--due", "2000-01-01"])
    main(["list"])
    out = capsys.readouterr().out
    assert "[due 2000-01-01] OVERDUE" in out


def test_list_does_not_mark_done_task_overdue(capsys):
    main(["add", "pay rent", "--due", "2000-01-01"])
    main(["done", "1"])
    capsys.readouterr()
    main(["list", "--all"])
    out = capsys.readouterr().out
    assert "OVERDUE" not in out


def test_list_marks_task_due_today(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport", "--due", "today"])
    capsys.readouterr()

    main(["list"])
    out = capsys.readouterr().out
    assert "[due 2026-01-10] DUE TODAY" in out
    assert "OVERDUE" not in out


def test_list_does_not_mark_future_due_task_due_today(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport", "--due", "tomorrow"])
    capsys.readouterr()

    main(["list"])
    out = capsys.readouterr().out
    assert "DUE TODAY" not in out


def test_list_does_not_mark_done_task_due_today(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport", "--due", "today"])
    main(["done", "1"])
    capsys.readouterr()

    main(["list", "--all"])
    out = capsys.readouterr().out
    assert "DUE TODAY" not in out


def test_add_invalid_due_date_errors():
    with pytest.raises(SystemExit):
        main(["add", "bad date", "--due", "not-a-date"])


def test_add_due_today_resolves_to_real_date(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport", "--due", "today"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2026-01-10" in out


def test_add_due_tomorrow_resolves_to_real_date(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport", "--due", "tomorrow"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2026-01-11" in out


def test_add_with_tags_shown_in_list(capsys):
    main(["add", "clean garage", "--tag", "home", "--tag", "chores"])
    main(["list"])
    out = capsys.readouterr().out
    assert "[tags: home, chores]" in out


def test_add_without_tags_shows_no_tags_bracket(capsys):
    main(["add", "no tags here"])
    main(["list"])
    out = capsys.readouterr().out
    assert "[tags:" not in out


def test_add_dedupes_repeated_tags(capsys):
    main(["add", "dedupe me", "--tag", "work", "--tag", "work"])
    main(["list"])
    out = capsys.readouterr().out
    assert "[tags: work]" in out


def test_list_filters_by_tag(capsys):
    main(["add", "work task", "--tag", "work"])
    main(["add", "home task", "--tag", "home"])
    capsys.readouterr()

    main(["list", "--tag", "work"])
    out = capsys.readouterr().out
    assert "work task" in out
    assert "home task" not in out


def test_list_multiple_tags_requires_all_of_them(capsys):
    main(["add", "work and urgent", "--tag", "work", "--tag", "urgent"])
    main(["add", "work only", "--tag", "work"])
    main(["add", "urgent only", "--tag", "urgent"])
    capsys.readouterr()

    main(["list", "--tag", "work", "--tag", "urgent"])
    out = capsys.readouterr().out
    assert "work and urgent" in out
    assert "work only" not in out
    assert "urgent only" not in out


def test_list_single_tag_flag_still_works_as_before(capsys):
    main(["add", "work task", "--tag", "work", "--tag", "urgent"])
    main(["add", "home task", "--tag", "home"])
    capsys.readouterr()

    main(["list", "--tag", "work"])
    out = capsys.readouterr().out
    assert "work task" in out
    assert "home task" not in out


def test_show_displays_full_detail(capsys):
    main(["add", "renew passport", "--priority", "high", "--due", "2099-01-01", "--tag", "admin"])
    capsys.readouterr()

    assert main(["show", "1"]) == 0
    out = capsys.readouterr().out
    assert "#1 renew passport" in out
    assert "Status: pending" in out
    assert "Priority: high" in out
    assert "Due: 2099-01-01" in out
    assert "OVERDUE" not in out
    assert "Tags: admin" in out
    assert "Created:" in out


def test_show_marks_overdue_task(capsys):
    main(["add", "pay rent", "--due", "2000-01-01"])
    capsys.readouterr()

    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2000-01-01 (OVERDUE)" in out


def test_show_marks_task_due_today(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport", "--due", "today"])
    capsys.readouterr()

    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2026-01-10 (DUE TODAY)" in out


def test_show_task_without_due_or_tags(capsys):
    main(["add", "bare task"])
    capsys.readouterr()

    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: (none)" in out
    assert "Tags: (none)" in out
    assert "Repeat: (none)" in out


def test_add_with_repeat_shown_in_list(capsys):
    main(["add", "take out the trash", "--repeat", "weekly"])
    main(["list"])
    out = capsys.readouterr().out
    assert "[repeat: weekly]" in out


def test_add_without_repeat_shows_no_repeat_bracket(capsys):
    main(["add", "one-off task"])
    main(["list"])
    out = capsys.readouterr().out
    assert "[repeat:" not in out


def test_show_displays_repeat(capsys):
    main(["add", "daily standup", "--repeat", "daily"])
    capsys.readouterr()

    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Repeat: daily" in out


def test_add_invalid_repeat_choice_errors():
    with pytest.raises(SystemExit):
        main(["add", "bad repeat", "--repeat", "biweekly"])


def test_show_done_task_includes_completed_at(capsys):
    main(["add", "finish report"])
    main(["done", "1"])
    capsys.readouterr()

    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Status: done" in out
    assert "Completed:" in out


def test_show_unknown_id_errors():
    assert main(["show", "999"]) == 1


def test_show_accepts_multiple_ids(capsys):
    main(["add", "task one"])
    main(["add", "task two"])
    capsys.readouterr()

    assert main(["show", "1", "2"]) == 0
    out = capsys.readouterr().out
    assert "#1 task one" in out
    assert "#2 task two" in out
    assert out.index("#1 task one") < out.index("#2 task two")


def test_show_multiple_ids_are_separated_by_a_blank_line(capsys):
    main(["add", "task one"])
    main(["add", "task two"])
    capsys.readouterr()

    main(["show", "1", "2"])
    out = capsys.readouterr().out
    assert "\n\n#2 task two" in out


def test_show_multiple_ids_reports_each_unknown_one(capsys):
    main(["add", "task one"])
    capsys.readouterr()

    assert main(["show", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert "#1 task one" in captured.out
    assert "No task with id 999" in captured.err


def test_show_dedupes_a_repeated_id_in_one_call(capsys):
    main(["add", "task one"])
    capsys.readouterr()

    main(["show", "1", "1"])
    out = capsys.readouterr().out
    assert out.count("#1 task one") == 1


def test_show_dedupes_a_repeated_id_alongside_an_unknown_one(capsys):
    main(["add", "task one"])
    capsys.readouterr()

    assert main(["show", "1", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert captured.out.count("#1 task one") == 1
    assert "No task with id 999" in captured.err


def test_edit_changes_title(capsys):
    main(["add", "original title"])
    capsys.readouterr()

    assert main(["edit", "1", "corrected title"]) == 0
    capsys.readouterr()

    main(["list"])
    out = capsys.readouterr().out
    assert "corrected title" in out
    assert "original title" not in out


def test_edit_unknown_id_errors():
    assert main(["edit", "999", "new title"]) == 1


def test_edit_without_due_leaves_due_date_unchanged(capsys):
    main(["add", "renew passport", "--due", "2099-01-01"])
    capsys.readouterr()

    main(["edit", "1", "renew passport urgently"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2099-01-01" in out


def test_edit_due_sets_an_explicit_date(capsys):
    main(["add", "renew passport"])
    capsys.readouterr()

    main(["edit", "1", "renew passport", "--due", "2099-01-01"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2099-01-01" in out


def test_edit_due_today_resolves_to_real_date(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport"])
    capsys.readouterr()

    main(["edit", "1", "renew passport", "--due", "today"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2026-01-10" in out


def test_edit_due_tomorrow_resolves_to_real_date(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "renew passport"])
    capsys.readouterr()

    main(["edit", "1", "renew passport", "--due", "tomorrow"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Due: 2026-01-11" in out


def test_edit_invalid_due_date_errors():
    main(["add", "renew passport"])
    with pytest.raises(SystemExit):
        main(["edit", "1", "renew passport", "--due", "not-a-date"])


def test_edit_without_title_leaves_title_unchanged(capsys):
    main(["add", "renew passport"])
    capsys.readouterr()

    assert main(["edit", "1", "--priority", "high"]) == 0
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "#1 renew passport" in out
    assert "Priority: high" in out


def test_edit_priority(capsys):
    main(["add", "renew passport"])
    capsys.readouterr()

    main(["edit", "1", "--priority", "high"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Priority: high" in out


def test_edit_rejects_invalid_priority():
    main(["add", "renew passport"])
    with pytest.raises(SystemExit):
        main(["edit", "1", "--priority", "urgent"])


def test_edit_tags_replaces_existing_tags(capsys):
    main(["add", "renew passport", "--tag", "admin"])
    capsys.readouterr()

    main(["edit", "1", "--tag", "work", "--tag", "urgent"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Tags: work, urgent" in out


def test_edit_tags_dedupes_repeated_tags(capsys):
    main(["add", "renew passport"])
    capsys.readouterr()

    main(["edit", "1", "--tag", "work", "--tag", "work"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Tags: work" in out


def test_edit_without_tag_leaves_tags_unchanged(capsys):
    main(["add", "renew passport", "--tag", "admin"])
    capsys.readouterr()

    main(["edit", "1", "new title"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Tags: admin" in out


def test_edit_repeat(capsys):
    main(["add", "take out the trash"])
    capsys.readouterr()

    main(["edit", "1", "--repeat", "weekly"])
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Repeat: weekly" in out


def test_edit_rejects_invalid_repeat():
    main(["add", "take out the trash"])
    with pytest.raises(SystemExit):
        main(["edit", "1", "--repeat", "biweekly"])


def test_edit_with_no_title_and_no_flags_errors(capsys):
    main(["add", "renew passport"])
    capsys.readouterr()

    assert main(["edit", "1"]) == 1
    err = capsys.readouterr().err
    assert "Nothing to edit" in err


def test_edit_with_no_title_and_no_flags_does_not_touch_the_task(capsys, tmp_path):
    main(["add", "renew passport", "--priority", "high"])
    capsys.readouterr()

    main(["edit", "1"])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].title == "renew passport"
    assert tasks[0].priority == "high"


def test_edit_combines_multiple_fields_in_one_call(capsys):
    main(["add", "renew passport"])
    capsys.readouterr()

    main(
        [
            "edit",
            "1",
            "renew passport urgently",
            "--priority",
            "high",
            "--due",
            "2099-01-01",
            "--tag",
            "admin",
            "--repeat",
            "weekly",
        ]
    )
    main(["show", "1"])
    out = capsys.readouterr().out
    assert "#1 renew passport urgently" in out
    assert "Priority: high" in out
    assert "Due: 2099-01-01" in out
    assert "Tags: admin" in out
    assert "Repeat: weekly" in out


def test_edit_backs_up_data_before_changing(capsys, tmp_path):
    main(["add", "renew passport"])
    before = (tmp_path / "tasks.json").read_text()
    capsys.readouterr()

    assert main(["edit", "1", "--priority", "high"]) == 0
    out = capsys.readouterr().out
    assert "Backed up previous data to" in out

    backups = list((tmp_path / "backups").glob("tasks.json.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text() == before


def test_edit_unknown_id_creates_no_backup(tmp_path):
    main(["add", "renew passport"])
    main(["edit", "999", "--priority", "high"])
    assert not (tmp_path / "backups").exists()


def test_edit_nothing_to_edit_creates_no_backup(tmp_path):
    main(["add", "renew passport"])
    main(["edit", "1"])
    assert not (tmp_path / "backups").exists()


def test_undo_reverts_edit(tmp_path):
    main(["add", "renew passport", "--priority", "low"])
    main(["edit", "1", "renamed", "--priority", "high", "--tag", "admin"])

    assert main(["undo"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks[0].title == "renew passport"
    assert tasks[0].priority == "low"
    assert tasks[0].tags == []


def test_rm_removes_task(capsys):
    main(["add", "temp task"])
    assert main(["rm", "1"]) == 0
    capsys.readouterr()
    main(["list", "--all"])
    assert "temp task" not in capsys.readouterr().out


def test_rm_unknown_id_errors():
    assert main(["rm", "999"]) == 1


def test_rm_backs_up_data_before_removing(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    before = (tmp_path / "tasks.json").read_text()
    capsys.readouterr()

    assert main(["rm", "1"]) == 0
    out = capsys.readouterr().out
    assert "Removed #1" in out
    assert "Backed up previous data to" in out

    backups = list((tmp_path / "backups").glob("tasks.json.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text() == before


def test_rm_unknown_id_creates_no_backup(tmp_path):
    main(["add", "task one"])
    main(["rm", "999"])
    assert not (tmp_path / "backups").exists()


def test_rm_accepts_multiple_ids(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    main(["add", "task three"])
    capsys.readouterr()

    assert main(["rm", "1", "2", "3"]) == 0
    out = capsys.readouterr().out
    assert "Removed #1" in out
    assert "Removed #2" in out
    assert "Removed #3" in out
    assert TaskStore(data_dir=tmp_path).load() == []


def test_rm_multiple_ids_reports_each_unknown_one(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    capsys.readouterr()

    assert main(["rm", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert "Removed #1" in captured.out
    assert "No task with id 999" in captured.err

    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["task two"]


def test_rm_with_only_unknown_ids_does_not_write(tmp_path):
    main(["add", "task one"])
    main(["rm", "998", "999"])
    assert not (tmp_path / "backups").exists()
    tasks = TaskStore(data_dir=tmp_path).load()
    assert len(tasks) == 1


def test_rm_dedupes_a_repeated_id_in_one_call(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    capsys.readouterr()

    assert main(["rm", "1", "1"]) == 0
    out = capsys.readouterr().out
    assert out.count("Removed #1") == 1
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["task two"]


def test_rm_dedupes_a_repeated_id_alongside_an_unknown_one(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    capsys.readouterr()

    assert main(["rm", "1", "1", "999"]) == 1
    out = capsys.readouterr().out
    assert out.count("Removed #1") == 1
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["task two"]


def test_undo_reverts_a_multi_id_rm(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    main(["rm", "1", "2"])
    capsys.readouterr()

    assert main(["undo"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["task one", "task two"]


def test_rm_backs_up_from_active_backend(tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    main(["add", "task in sqlite"])

    assert main(["rm", "1"]) == 0
    backups = list((tmp_path / "backups").glob("onepact.db.*.bak"))
    assert len(backups) == 1


def test_migrate_backs_up_existing_sqlite_file_before_overwrite(tmp_path):
    SqliteTaskStore(data_dir=tmp_path).save([])
    main(["add", "new task"])

    assert main(["migrate", "json-to-sqlite"]) == 0

    backups = list((tmp_path / "backups").glob("onepact.db.*.bak"))
    assert len(backups) == 1


def test_migrate_creates_no_backup_on_first_run(tmp_path):
    main(["add", "new task"])
    main(["migrate", "json-to-sqlite"])
    assert not (tmp_path / "backups").exists()


def test_archive_moves_old_completed_tasks_to_archive_file(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )

    assert main(["archive"]) == 0
    out = capsys.readouterr().out
    assert "Archived 1 task(s)" in out

    assert TaskStore(data_dir=tmp_path).load() == []
    archive_path = tmp_path / "archive.json"
    archived = json.loads(archive_path.read_text())
    assert len(archived) == 1
    assert archived[0]["title"] == "old done task"


def test_archive_excludes_recurring_tasks(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="recurring done task",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
                repeat="weekly",
            )
        ]
    )

    main(["archive"])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["recurring done task"]
    assert not (tmp_path / "archive.json").exists()


def test_archive_excludes_tasks_not_old_enough(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="recently done", done=True, done_at="2026-01-25T00:00:00+00:00")]
    )

    main(["archive"])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["recently done"]


def test_archive_excludes_undone_tasks(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save([Task(id=1, title="still pending")])

    main(["archive"])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["still pending"]


def test_archive_with_nothing_to_archive(capsys):
    assert main(["archive"]) == 0
    out = capsys.readouterr().out
    assert "No tasks to archive." in out


def test_archive_respects_custom_days_flag(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="done 10 days ago", done=True, done_at="2026-01-22T00:00:00+00:00")]
    )

    main(["archive", "--days", "5"])
    tasks = TaskStore(data_dir=tmp_path).load()
    assert tasks == []


def test_archive_appends_across_multiple_runs(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="first batch", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    TaskStore(data_dir=tmp_path).save(
        [Task(id=2, title="second batch", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    archived = json.loads((tmp_path / "archive.json").read_text())
    assert [a["title"] for a in archived] == ["first batch", "second batch"]


def test_archive_backs_up_active_store_before_overwrite(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )

    main(["archive"])

    backups = list((tmp_path / "backups").glob("tasks.json.*.bak"))
    assert len(backups) == 1


def test_archive_rejects_invalid_days():
    with pytest.raises(SystemExit):
        main(["archive", "--days", "0"])


def test_archive_list_with_nothing_archived(capsys):
    assert main(["archive", "list"]) == 0
    out = capsys.readouterr().out
    assert "No archived tasks." in out


def test_archive_list_shows_archived_tasks(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="old done task",
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            )
        ]
    )
    main(["archive"])
    capsys.readouterr()

    assert main(["archive", "list"]) == 0
    out = capsys.readouterr().out
    assert "[x] #1 (high) old done task" in out


def test_archive_list_reflects_multiple_runs(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="first batch", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    TaskStore(data_dir=tmp_path).save(
        [Task(id=2, title="second batch", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list"])
    out = capsys.readouterr().out
    assert "first batch" in out
    assert "second batch" in out
    assert out.index("first batch") < out.index("second batch")


def test_archive_list_does_not_affect_the_active_task_list(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    main(["archive", "list"])
    assert TaskStore(data_dir=tmp_path).load() == []


def test_archive_list_reads_from_active_backend(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    main(["add", "sqlite task"])
    main(["done", "1"])
    tasks = SqliteTaskStore(data_dir=tmp_path).load()
    tasks[0].done_at = "2020-01-01T00:00:00+00:00"
    SqliteTaskStore(data_dir=tmp_path).save(tasks)
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list"])
    out = capsys.readouterr().out
    assert "sqlite task" in out


def test_archive_list_filters_by_tag(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="work task",
                tags=["work"],
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="home task",
                tags=["home"],
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--tag", "work"])
    out = capsys.readouterr().out
    assert "work task" in out
    assert "home task" not in out


def test_archive_list_multiple_tags_requires_all_of_them(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="both tags",
                tags=["work", "urgent"],
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="one tag",
                tags=["work"],
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--tag", "work", "--tag", "urgent"])
    out = capsys.readouterr().out
    assert "both tags" in out
    assert "one tag" not in out


def test_archive_list_filters_by_priority(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="high task",
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="low task",
                priority="low",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--priority", "high"])
    out = capsys.readouterr().out
    assert "high task" in out
    assert "low task" not in out


def test_archive_list_priority_invalid_choice_errors():
    with pytest.raises(SystemExit):
        main(["archive", "list", "--priority", "urgent"])


def test_archive_list_sorts_by_priority_by_default(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="archived low",
                priority="low",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="archived high",
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list"])
    out = capsys.readouterr().out
    assert out.index("archived high") < out.index("archived low")


def test_archive_list_sort_due_earliest_first(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="due later",
                due="2026-01-20",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="due sooner",
                due="2026-01-10",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--sort", "due"])
    out = capsys.readouterr().out
    assert out.index("due sooner") < out.index("due later")


def test_archive_list_sort_created_oldest_first(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="created first",
                created_at="2025-01-01T00:00:00+00:00",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="created second",
                created_at="2025-06-01T00:00:00+00:00",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--sort", "created"])
    out = capsys.readouterr().out
    assert out.index("created first") < out.index("created second")


def test_archive_list_sort_invalid_choice_errors():
    with pytest.raises(SystemExit):
        main(["archive", "list", "--sort", "urgent"])


def test_archive_list_combines_tag_and_priority(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="match",
                tags=["work"],
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="wrong priority",
                tags=["work"],
                priority="low",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=3,
                title="wrong tag",
                tags=["home"],
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--tag", "work", "--priority", "high"])
    out = capsys.readouterr().out
    assert "match" in out
    assert "wrong priority" not in out
    assert "wrong tag" not in out


def test_archive_list_sort_applies_after_tag_filter(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="work due later",
                tags=["work"],
                due="2026-01-20",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="work due sooner",
                tags=["work"],
                due="2026-01-05",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=3,
                title="home due earliest",
                tags=["home"],
                due="2026-01-01",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--tag", "work", "--sort", "due"])
    out = capsys.readouterr().out
    assert "home due earliest" not in out
    assert out.index("work due sooner") < out.index("work due later")


def test_archive_list_respects_limit(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="low priority",
                priority="low",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="medium priority",
                priority="med",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=3,
                title="high priority",
                priority="high",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--limit", "2"])
    out = capsys.readouterr().out
    assert "high priority" in out
    assert "medium priority" in out
    assert "low priority" not in out


def test_archive_list_limit_applies_after_sort(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="due later",
                due="2026-01-20",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
            Task(
                id=2,
                title="due sooner",
                due="2026-01-05",
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            ),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "list", "--sort", "due", "--limit", "1"])
    out = capsys.readouterr().out
    assert "due sooner" in out
    assert "due later" not in out


def test_archive_list_invalid_limit_errors():
    with pytest.raises(SystemExit):
        main(["archive", "list", "--limit", "0"])
    with pytest.raises(SystemExit):
        main(["archive", "list", "--limit", "not-a-number"])


def test_archive_run_explicit_subcommand_still_works(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )

    assert main(["archive", "run"]) == 0
    assert TaskStore(data_dir=tmp_path).load() == []


def test_archive_run_explicit_subcommand_accepts_days_flag(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="done 10 days ago", done=True, done_at="2026-01-22T00:00:00+00:00")]
    )

    main(["archive", "run", "--days", "5"])
    assert TaskStore(data_dir=tmp_path).load() == []


def test_archive_show_displays_full_detail(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(
                id=1,
                title="old done task",
                priority="high",
                tags=["work"],
                done=True,
                done_at="2026-01-01T00:00:00+00:00",
            )
        ]
    )
    main(["archive"])
    capsys.readouterr()

    assert main(["archive", "show", "1"]) == 0
    out = capsys.readouterr().out
    assert "#1 old done task" in out
    assert "Status: done" in out
    assert "Priority: high" in out
    assert "Due: (none)" in out
    assert "Tags: work" in out
    assert "Repeat: (none)" in out
    assert "Created:" in out
    assert "Completed: 2026-01-01T00:00:00+00:00" in out


def test_archive_show_unknown_id_errors():
    assert main(["archive", "show", "999"]) == 1


def test_archive_show_only_sees_archived_tasks_not_active_ones(tmp_path):
    main(["add", "still active"])
    assert main(["archive", "show", "1"]) == 1


def test_archive_show_accepts_multiple_ids(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(id=1, title="task one", done=True, done_at="2026-01-01T00:00:00+00:00"),
            Task(id=2, title="task two", done=True, done_at="2026-01-01T00:00:00+00:00"),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    assert main(["archive", "show", "1", "2"]) == 0
    out = capsys.readouterr().out
    assert "#1 task one" in out
    assert "#2 task two" in out
    assert out.index("#1 task one") < out.index("#2 task two")


def test_archive_show_multiple_ids_are_separated_by_a_blank_line(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [
            Task(id=1, title="task one", done=True, done_at="2026-01-01T00:00:00+00:00"),
            Task(id=2, title="task two", done=True, done_at="2026-01-01T00:00:00+00:00"),
        ]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "show", "1", "2"])
    out = capsys.readouterr().out
    assert "\n\n#2 task two" in out


def test_archive_show_multiple_ids_reports_each_unknown_one(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="task one", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])
    capsys.readouterr()

    assert main(["archive", "show", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert "#1 task one" in captured.out
    assert "No archived task with id 999" in captured.err


def test_archive_show_dedupes_a_repeated_id_in_one_call(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="task one", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "show", "1", "1"])
    out = capsys.readouterr().out
    assert out.count("#1 task one") == 1


def test_archive_show_dedupes_a_repeated_id_alongside_an_unknown_one(
    monkeypatch, capsys, tmp_path
):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="task one", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])
    capsys.readouterr()

    assert main(["archive", "show", "1", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert captured.out.count("#1 task one") == 1
    assert "No archived task with id 999" in captured.err


def test_archive_show_output_is_colorized_when_forced_on(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="task one", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])
    capsys.readouterr()

    main(["archive", "show", "1"])
    out = capsys.readouterr().out
    assert "\033[32mdone\033[0m" in out


def test_archive_show_marks_overdue_on_a_hand_edited_not_done_entry(
    monkeypatch, capsys, tmp_path
):
    """`archive run` only ever archives done tasks, so the OVERDUE/DUE
    TODAY branches in cmd_archive_show (copied verbatim from cmd_show)
    are unreachable through the normal archive/undo path -- but
    `archive.json` can still hold a not-done entry via a hand-edited or
    `import --what archive`'d file, so this exercises that path
    directly rather than assuming it's truly dead code.
    """
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    (tmp_path / "archive.json").write_text(
        json.dumps([Task(id=1, title="hand-edited entry", due="2000-01-01").to_dict()])
    )

    assert main(["archive", "show", "1"]) == 0
    out = capsys.readouterr().out
    assert "Due: 2000-01-01 (OVERDUE)" in out


def test_undo_reverts_rm(capsys, tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    capsys.readouterr()

    main(["rm", "1"])
    capsys.readouterr()

    assert main(["undo"]) == 0
    out = capsys.readouterr().out
    assert "Restored" in out
    assert "undoing the last destructive action" in out

    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["task one", "task two"]


def test_undo_consumes_the_backup(tmp_path):
    main(["add", "task one"])
    main(["rm", "1"])

    assert main(["undo"]) == 0
    assert not list((tmp_path / "backups").glob("*.bak"))


def test_undo_twice_in_a_row_errors_the_second_time(capsys, tmp_path):
    main(["add", "task one"])
    main(["rm", "1"])
    main(["undo"])
    capsys.readouterr()

    assert main(["undo"]) == 1
    err = capsys.readouterr().err
    assert "Nothing to undo" in err


def test_undo_with_no_prior_destructive_action_errors(capsys):
    assert main(["undo"]) == 1
    err = capsys.readouterr().err
    assert "Nothing to undo" in err


def test_undo_only_reverts_the_most_recent_action(tmp_path):
    main(["add", "task one"])
    main(["add", "task two"])
    main(["rm", "1"])
    main(["rm", "2"])

    assert main(["undo"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["task two"]

    # The undo log is single-level: the still-older backup from the first
    # rm is left on disk untouched, but it's no longer reachable via undo.
    assert main(["undo"]) == 1


def test_undo_reverts_migrate(tmp_path):
    SqliteTaskStore(data_dir=tmp_path).save([])
    main(["add", "new task"])
    main(["migrate", "json-to-sqlite"])

    assert main(["undo"]) == 0
    assert SqliteTaskStore(data_dir=tmp_path).load() == []


def test_undo_does_not_apply_to_first_ever_migrate(tmp_path):
    main(["add", "new task"])
    main(["migrate", "json-to-sqlite"])

    assert main(["undo"]) == 1


def test_undo_handles_a_missing_backup_file_gracefully(capsys, tmp_path):
    main(["add", "task one"])
    main(["rm", "1"])
    for backup in (tmp_path / "backups").glob("*.bak"):
        backup.unlink()

    assert main(["undo"]) == 1
    err = capsys.readouterr().err
    assert "Nothing to undo" in err


def test_undo_reverts_archive_restores_tasks_and_removes_archive_file(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])
    assert (tmp_path / "archive.json").exists()

    assert main(["undo"]) == 0
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["old done task"]
    assert not (tmp_path / "archive.json").exists()


def test_undo_reverts_archive_when_archive_file_already_had_entries(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="first batch", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    TaskStore(data_dir=tmp_path).save(
        [Task(id=2, title="second batch", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    assert main(["undo"]) == 0
    archived = json.loads((tmp_path / "archive.json").read_text())
    assert [a["title"] for a in archived] == ["first batch"]
    tasks = TaskStore(data_dir=tmp_path).load()
    assert [t.title for t in tasks] == ["second batch"]


def test_undo_after_archive_consumes_both_backups(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 2, 1))
    TaskStore(data_dir=tmp_path).save(
        [Task(id=1, title="old done task", done=True, done_at="2026-01-01T00:00:00+00:00")]
    )
    main(["archive"])

    assert main(["undo"]) == 0
    assert not list((tmp_path / "backups").glob("*.bak"))


def test_find_matches_task_titles(capsys):
    main(["add", "write the onboarding docs"])
    main(["add", "fix a parser bug"])
    main(["add", "review the docs one more time"])
    capsys.readouterr()

    main(["find", "docs"])
    out = capsys.readouterr().out
    assert "onboarding docs" in out
    assert "review the docs" in out
    assert "fix a parser bug" not in out


def test_find_is_case_insensitive(capsys):
    main(["add", "Renew the PASSPORT"])
    capsys.readouterr()

    main(["find", "passport"])
    out = capsys.readouterr().out
    assert "Renew the PASSPORT" in out


def test_find_excludes_done_tasks_by_default(capsys):
    main(["add", "finish the docs"])
    main(["done", "1"])
    capsys.readouterr()

    main(["find", "docs"])
    out = capsys.readouterr().out
    assert "No matching tasks." in out


def test_find_all_includes_done_tasks(capsys):
    main(["add", "finish the docs"])
    main(["done", "1"])
    capsys.readouterr()

    main(["find", "docs", "--all"])
    out = capsys.readouterr().out
    assert "finish the docs" in out


def test_find_no_matches(capsys):
    main(["add", "an entry about cooking"])
    capsys.readouterr()

    assert main(["find", "gardening"]) == 0
    out = capsys.readouterr().out
    assert "No matching tasks." in out


def test_find_filters_by_tag(capsys):
    main(["add", "renew passport", "--tag", "admin"])
    main(["add", "renew license", "--tag", "home"])
    capsys.readouterr()

    main(["find", "renew", "--tag", "admin"])
    out = capsys.readouterr().out
    assert "renew passport" in out
    assert "renew license" not in out


def test_find_multiple_tags_requires_all_of_them(capsys):
    main(["add", "renew passport", "--tag", "admin", "--tag", "urgent"])
    main(["add", "renew license", "--tag", "admin"])
    capsys.readouterr()

    main(["find", "renew", "--tag", "admin", "--tag", "urgent"])
    out = capsys.readouterr().out
    assert "renew passport" in out
    assert "renew license" not in out


def test_find_filters_by_priority(capsys):
    main(["add", "renew passport", "--priority", "high"])
    main(["add", "renew license", "--priority", "low"])
    capsys.readouterr()

    main(["find", "renew", "--priority", "high"])
    out = capsys.readouterr().out
    assert "renew passport" in out
    assert "renew license" not in out


def test_find_combines_tag_and_priority_filters(capsys):
    main(["add", "renew passport", "--tag", "admin", "--priority", "high"])
    main(["add", "renew license", "--tag", "admin", "--priority", "low"])
    capsys.readouterr()

    main(["find", "renew", "--tag", "admin", "--priority", "high"])
    out = capsys.readouterr().out
    assert "renew passport" in out
    assert "renew license" not in out


def test_find_sorts_by_priority(capsys):
    main(["add", "docs low", "--priority", "low"])
    main(["add", "docs high", "--priority", "high"])
    capsys.readouterr()

    main(["find", "docs"])
    out = capsys.readouterr().out
    assert out.index("docs high") < out.index("docs low")


def test_find_overdue_shows_only_overdue_matches(capsys):
    main(["add", "passport past due", "--due", "2000-01-01"])
    main(["add", "passport future due", "--due", "2099-01-01"])
    main(["add", "passport no due date"])
    capsys.readouterr()

    main(["find", "passport", "--overdue"])
    out = capsys.readouterr().out
    assert "passport past due" in out
    assert "passport future due" not in out
    assert "passport no due date" not in out


def test_find_overdue_no_matches(capsys):
    main(["add", "passport future due", "--due", "2099-01-01"])
    capsys.readouterr()

    assert main(["find", "passport", "--overdue"]) == 0
    out = capsys.readouterr().out
    assert "No matching tasks." in out


def test_find_overdue_combines_with_tag_and_priority(capsys):
    main(["add", "match", "--due", "2000-01-01", "--priority", "high", "--tag", "work"])
    main(["add", "wrong priority", "--due", "2000-01-01", "--priority", "low", "--tag", "work"])
    main(["add", "not overdue", "--due", "2099-01-01", "--priority", "high", "--tag", "work"])
    capsys.readouterr()

    main(["find", "match", "--tag", "work", "--priority", "high", "--overdue"])
    out = capsys.readouterr().out
    assert "match" in out
    assert "wrong priority" not in out
    assert "not overdue" not in out


def test_find_sort_due_earliest_first(capsys):
    main(["add", "docs later", "--due", "2099-01-05"])
    main(["add", "docs sooner", "--due", "2099-01-01"])
    capsys.readouterr()

    main(["find", "docs", "--sort", "due"])
    out = capsys.readouterr().out
    assert out.index("docs sooner") < out.index("docs later")


def test_find_sort_created_oldest_first(capsys):
    main(["add", "docs first"])
    main(["add", "docs second"])
    capsys.readouterr()

    main(["find", "docs", "--sort", "created"])
    out = capsys.readouterr().out
    assert out.index("docs first") < out.index("docs second")


def test_find_sort_applies_after_overdue_filter(capsys):
    main(["add", "docs overdue later", "--due", "2000-01-05"])
    main(["add", "docs overdue sooner", "--due", "2000-01-01"])
    main(["add", "docs not overdue", "--due", "2099-01-01"])
    capsys.readouterr()

    main(["find", "docs", "--overdue", "--sort", "due"])
    out = capsys.readouterr().out
    assert "docs not overdue" not in out
    assert out.index("docs overdue sooner") < out.index("docs overdue later")


def test_find_sort_invalid_choice_errors():
    with pytest.raises(SystemExit):
        main(["find", "docs", "--sort", "urgent"])


def test_tags_empty_store(capsys):
    assert main(["tags"]) == 0
    out = capsys.readouterr().out
    assert "No tags." in out


def test_tags_lists_each_tag_with_a_count(capsys):
    main(["add", "task 1", "--tag", "work", "--tag", "urgent"])
    main(["add", "task 2", "--tag", "work"])
    capsys.readouterr()

    assert main(["tags"]) == 0
    out = capsys.readouterr().out
    assert "work (2)" in out
    assert "urgent (1)" in out


def test_tags_sorted_alphabetically(capsys):
    main(["add", "task 1", "--tag", "zebra"])
    main(["add", "task 2", "--tag", "apple"])
    capsys.readouterr()

    main(["tags"])
    out = capsys.readouterr().out
    assert out.index("apple") < out.index("zebra")


def test_tags_excludes_done_tasks_by_default(capsys):
    main(["add", "task 1", "--tag", "home"])
    main(["done", "1"])
    capsys.readouterr()

    assert main(["tags"]) == 0
    out = capsys.readouterr().out
    assert "No tags." in out


def test_tags_all_includes_done_tasks(capsys):
    main(["add", "task 1", "--tag", "home"])
    main(["done", "1"])
    capsys.readouterr()

    assert main(["tags", "--all"]) == 0
    out = capsys.readouterr().out
    assert "home (1)" in out


def test_tags_ignores_untagged_tasks(capsys):
    main(["add", "task with no tags"])
    capsys.readouterr()

    assert main(["tags"]) == 0
    out = capsys.readouterr().out
    assert "No tags." in out


def test_journal_tags_empty_store(capsys):
    assert main(["journal", "tags"]) == 0
    out = capsys.readouterr().out
    assert "No tags." in out


def test_journal_tags_lists_each_tag_with_a_count(capsys):
    main(["journal", "entry one", "--tag", "work", "--tag", "urgent"])
    main(["journal", "entry two", "--tag", "work"])
    capsys.readouterr()

    assert main(["journal", "tags"]) == 0
    out = capsys.readouterr().out
    assert "work (2)" in out
    assert "urgent (1)" in out


def test_journal_tags_sorted_alphabetically(capsys):
    main(["journal", "entry one", "--tag", "zebra"])
    main(["journal", "entry two", "--tag", "apple"])
    capsys.readouterr()

    main(["journal", "tags"])
    out = capsys.readouterr().out
    assert out.index("apple") < out.index("zebra")


def test_journal_tags_ignores_untagged_entries(capsys):
    main(["journal", "entry with no tags"])
    capsys.readouterr()

    assert main(["journal", "tags"]) == 0
    out = capsys.readouterr().out
    assert "No tags." in out


def test_journal_appends_entry(capsys, tmp_path):
    assert main(["journal", "wrote some code today"]) == 0
    out = capsys.readouterr().out
    assert "Journaled #1" in out

    entries = JournalStore(data_dir=tmp_path).load()
    assert len(entries) == 1
    assert entries[0].body == "wrote some code today"


def test_journal_entries_get_incrementing_ids(tmp_path):
    main(["journal", "first"])
    main(["journal", "second"])

    entries = JournalStore(data_dir=tmp_path).load()
    assert [e.id for e in entries] == [1, 2]
    assert [e.body for e in entries] == ["first", "second"]


def test_journal_does_not_affect_task_list(capsys):
    main(["add", "a task"])
    main(["journal", "an entry"])
    capsys.readouterr()

    main(["list"])
    out = capsys.readouterr().out
    assert "a task" in out


def test_journal_without_text_opens_editor(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(
        "onepact.cli._read_entry_from_editor", lambda: "a longer entry\nwritten in $EDITOR\n"
    )

    assert main(["journal"]) == 0
    out = capsys.readouterr().out
    assert "Journaled #1" in out

    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].body == "a longer entry\nwritten in $EDITOR"


def test_journal_empty_editor_entry_aborts(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda: "   \n")

    assert main(["journal"]) == 1
    err = capsys.readouterr().err
    assert "Empty entry" in err
    assert JournalStore(data_dir=tmp_path).load() == []


def test_journal_whitespace_only_text_aborts(tmp_path):
    assert main(["journal", "   "]) == 1
    assert JournalStore(data_dir=tmp_path).load() == []


def test_journal_editor_failure_reported(monkeypatch, capsys):
    def _boom():
        raise OSError("no such editor")

    monkeypatch.setattr("onepact.cli._read_entry_from_editor", _boom)

    assert main(["journal"]) == 1
    err = capsys.readouterr().err
    assert "Could not open editor" in err


def test_journal_list_empty(capsys):
    assert main(["journal", "list"]) == 0
    out = capsys.readouterr().out
    assert "No journal entries." in out


def test_journal_list_shows_most_recent_first(capsys):
    main(["journal", "first entry"])
    main(["journal", "second entry"])
    main(["journal", "third entry"])
    capsys.readouterr()

    main(["journal", "list"])
    out = capsys.readouterr().out
    assert out.index("third entry") < out.index("second entry") < out.index("first entry")


def test_journal_list_respects_limit(capsys):
    main(["journal", "first entry"])
    main(["journal", "second entry"])
    main(["journal", "third entry"])
    capsys.readouterr()

    main(["journal", "list", "--limit", "2"])
    out = capsys.readouterr().out
    assert "third entry" in out
    assert "second entry" in out
    assert "first entry" not in out


def test_journal_list_shows_only_first_line_of_multiline_entry(capsys, tmp_path):
    main(["journal", "line one"])
    capsys.readouterr()

    store = JournalStore(data_dir=tmp_path)
    entries = store.load()
    entries[0].body = "line one\nline two"
    store.save(entries)

    main(["journal", "list"])
    out = capsys.readouterr().out
    assert "line one" in out
    assert "line two" not in out


def test_journal_list_invalid_limit_errors():
    with pytest.raises(SystemExit):
        main(["journal", "list", "--limit", "0"])
    with pytest.raises(SystemExit):
        main(["journal", "list", "--limit", "not-a-number"])


def test_journal_show_displays_full_entry(capsys):
    main(["journal", "wrote some tests today"])
    capsys.readouterr()

    assert main(["journal", "show", "1"]) == 0
    out = capsys.readouterr().out
    assert "#1 [" in out
    assert "wrote some tests today" in out


def test_journal_show_displays_full_multiline_body(capsys, tmp_path):
    main(["journal", "line one"])
    capsys.readouterr()

    store = JournalStore(data_dir=tmp_path)
    entries = store.load()
    entries[0].body = "line one\nline two"
    store.save(entries)

    main(["journal", "show", "1"])
    out = capsys.readouterr().out
    assert "line one" in out
    assert "line two" in out


def test_journal_show_unknown_id_errors():
    assert main(["journal", "show", "999"]) == 1


def test_journal_show_accepts_multiple_ids(capsys):
    main(["journal", "first entry"])
    main(["journal", "second entry"])
    capsys.readouterr()

    assert main(["journal", "show", "1", "2"]) == 0
    out = capsys.readouterr().out
    assert "first entry" in out
    assert "second entry" in out
    assert out.index("first entry") < out.index("second entry")


def test_journal_show_multiple_ids_are_separated_by_a_blank_line(capsys):
    main(["journal", "first entry"])
    main(["journal", "second entry"])
    capsys.readouterr()

    main(["journal", "show", "1", "2"])
    out = capsys.readouterr().out
    assert "\n\n#2" in out


def test_journal_show_multiple_ids_reports_each_unknown_one(capsys):
    main(["journal", "first entry"])
    capsys.readouterr()

    assert main(["journal", "show", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert "first entry" in captured.out
    assert "No journal entry with id 999" in captured.err


def test_journal_show_dedupes_a_repeated_id_in_one_call(capsys):
    main(["journal", "first entry"])
    capsys.readouterr()

    main(["journal", "show", "1", "1"])
    out = capsys.readouterr().out
    assert out.count("first entry") == 1


def test_journal_show_dedupes_a_repeated_id_alongside_an_unknown_one(capsys):
    main(["journal", "first entry"])
    capsys.readouterr()

    assert main(["journal", "show", "1", "1", "999"]) == 1
    captured = capsys.readouterr()
    assert captured.out.count("first entry") == 1
    assert "No journal entry with id 999" in captured.err


def test_journal_add_with_task_links_entry(capsys, tmp_path):
    main(["add", "write the report"])
    capsys.readouterr()

    assert main(["journal", "finished a draft", "--task", "1"]) == 0
    out = capsys.readouterr().out
    assert "linked to task #1" in out

    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].task_id == 1


def test_journal_add_with_unknown_task_errors(capsys, tmp_path):
    assert main(["journal", "orphaned note", "--task", "999"]) == 1
    err = capsys.readouterr().err
    assert "No task with id 999" in err
    assert JournalStore(data_dir=tmp_path).load() == []


def test_journal_add_with_tags(tmp_path):
    main(["journal", "fixed the deploy script", "--tag", "work", "--tag", "urgent"])
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].tags == ["work", "urgent"]


def test_journal_add_without_tags_defaults_to_empty_list(tmp_path):
    main(["journal", "a plain entry"])
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].tags == []


def test_journal_add_deduplicates_repeated_tags(tmp_path):
    main(["journal", "entry", "--tag", "work", "--tag", "work"])
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].tags == ["work"]


def test_journal_list_shows_tags(capsys):
    main(["journal", "fixed the deploy script", "--tag", "work", "--tag", "urgent"])
    capsys.readouterr()

    main(["journal", "list"])
    out = capsys.readouterr().out
    assert "[tags: work, urgent]" in out


def test_journal_list_filters_by_tag(capsys):
    main(["journal", "work entry", "--tag", "work"])
    main(["journal", "home entry", "--tag", "home"])
    capsys.readouterr()

    main(["journal", "list", "--tag", "work"])
    out = capsys.readouterr().out
    assert "work entry" in out
    assert "home entry" not in out


def test_journal_list_multiple_tags_requires_all_of_them(capsys):
    main(["journal", "work and urgent entry", "--tag", "work", "--tag", "urgent"])
    main(["journal", "work only entry", "--tag", "work"])
    capsys.readouterr()

    main(["journal", "list", "--tag", "work", "--tag", "urgent"])
    out = capsys.readouterr().out
    assert "work and urgent entry" in out
    assert "work only entry" not in out


def test_journal_list_tag_filter_with_no_matches(capsys):
    main(["journal", "home entry", "--tag", "home"])
    capsys.readouterr()

    assert main(["journal", "list", "--tag", "work"]) == 0
    out = capsys.readouterr().out
    assert "No journal entries." in out


def test_journal_show_displays_tags(capsys):
    main(["journal", "fixed the deploy script", "--tag", "work", "--tag", "urgent"])
    capsys.readouterr()

    main(["journal", "show", "1"])
    out = capsys.readouterr().out
    assert "Tags: work, urgent" in out


def test_journal_show_displays_no_tags_when_untagged(capsys):
    main(["journal", "a plain entry"])
    capsys.readouterr()

    main(["journal", "show", "1"])
    out = capsys.readouterr().out
    assert "Tags: (none)" in out


def test_journal_list_shows_linked_task(capsys):
    main(["add", "write the report"])
    main(["journal", "finished a draft", "--task", "1"])
    capsys.readouterr()

    main(["journal", "list"])
    out = capsys.readouterr().out
    assert "[task #1]" in out


def test_journal_show_displays_linked_task(capsys):
    main(["add", "write the report"])
    main(["journal", "finished a draft", "--task", "1"])
    capsys.readouterr()

    main(["journal", "show", "1"])
    out = capsys.readouterr().out
    assert "Task: #1" in out


def test_journal_show_displays_no_task_when_unlinked(capsys):
    main(["journal", "a standalone note"])
    capsys.readouterr()

    main(["journal", "show", "1"])
    out = capsys.readouterr().out
    assert "Task: (none)" in out


def test_journal_edit_updates_body(monkeypatch, capsys, tmp_path):
    main(["journal", "original entry"])
    capsys.readouterr()
    monkeypatch.setattr(
        "onepact.cli._read_entry_from_editor", lambda initial="": "corrected entry\n"
    )

    assert main(["journal", "edit", "1"]) == 0
    out = capsys.readouterr().out
    assert "Edited #1" in out

    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].body == "corrected entry"


def test_journal_edit_passes_existing_body_to_the_editor(monkeypatch, tmp_path):
    main(["journal", "entry to fix"])
    received = {}

    def fake_read(initial=""):
        received["initial"] = initial
        return "fixed entry\n"

    monkeypatch.setattr("onepact.cli._read_entry_from_editor", fake_read)
    main(["journal", "edit", "1"])

    assert received["initial"] == "entry to fix"


def test_journal_edit_preserves_id_timestamp_and_task_link(monkeypatch, tmp_path):
    main(["add", "linked task"])
    main(["journal", "entry to fix", "--task", "1"])
    before = JournalStore(data_dir=tmp_path).load()[0]

    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "fixed entry\n")
    main(["journal", "edit", "1"])

    after = JournalStore(data_dir=tmp_path).load()[0]
    assert after.id == before.id
    assert after.created_at == before.created_at
    assert after.task_id == before.task_id
    assert after.body == "fixed entry"


def test_journal_edit_unknown_id_errors(capsys):
    assert main(["journal", "edit", "999"]) == 1
    err = capsys.readouterr().err
    assert "No journal entry with id 999" in err


def test_journal_edit_empty_result_aborts(monkeypatch, capsys, tmp_path):
    main(["journal", "entry to keep"])
    capsys.readouterr()
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "   \n")

    assert main(["journal", "edit", "1"]) == 1
    err = capsys.readouterr().err
    assert "Empty entry, nothing changed." in err

    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].body == "entry to keep"


def test_journal_edit_tags_replaces_existing_tags(monkeypatch, tmp_path):
    main(["journal", "entry to fix", "--tag", "admin"])
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "fixed entry\n")

    assert main(["journal", "edit", "1", "--tag", "work", "--tag", "urgent"]) == 0
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].tags == ["work", "urgent"]
    assert entries[0].body == "fixed entry"


def test_journal_edit_tags_dedupes_repeated_tags(monkeypatch, tmp_path):
    main(["journal", "entry to fix"])
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "fixed entry\n")

    main(["journal", "edit", "1", "--tag", "work", "--tag", "work"])
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].tags == ["work"]


def test_journal_edit_without_tag_leaves_tags_unchanged(monkeypatch, tmp_path):
    main(["journal", "entry to fix", "--tag", "admin"])
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "fixed entry\n")

    main(["journal", "edit", "1"])
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].tags == ["admin"]


def test_journal_edit_task_changes_the_linked_task(monkeypatch, tmp_path):
    main(["add", "first task"])
    main(["add", "second task"])
    main(["journal", "entry to fix", "--task", "1"])
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "fixed entry\n")

    assert main(["journal", "edit", "1", "--task", "2"]) == 0
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].task_id == 2


def test_journal_edit_task_rejects_unknown_task_id(monkeypatch, capsys, tmp_path):
    main(["journal", "entry to fix"])
    capsys.readouterr()

    assert main(["journal", "edit", "1", "--task", "999"]) == 1
    err = capsys.readouterr().err
    assert "No task with id 999" in err

    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].body == "entry to fix"


def test_journal_edit_task_rejection_does_not_open_the_editor(monkeypatch, capsys):
    main(["journal", "entry to fix"])
    capsys.readouterr()
    opened = []
    monkeypatch.setattr(
        "onepact.cli._read_entry_from_editor",
        lambda initial="": opened.append(True) or initial,
    )

    main(["journal", "edit", "1", "--task", "999"])
    assert opened == []


def test_journal_edit_tag_and_task_together(monkeypatch, tmp_path):
    main(["add", "linked task"])
    main(["journal", "entry to fix"])
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "fixed entry\n")

    assert main(["journal", "edit", "1", "--tag", "work", "--task", "1"]) == 0
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].tags == ["work"]
    assert entries[0].task_id == 1
    assert entries[0].body == "fixed entry"


def test_journal_edit_editor_failure_reported(monkeypatch, capsys):
    main(["journal", "entry"])
    capsys.readouterr()

    def _boom(initial=""):
        raise OSError("editor not found")

    monkeypatch.setattr("onepact.cli._read_entry_from_editor", _boom)

    assert main(["journal", "edit", "1"]) == 1
    err = capsys.readouterr().err
    assert "Could not open editor" in err


def test_journal_edit_backs_up_data_before_changing(monkeypatch, capsys, tmp_path):
    main(["journal", "original entry"])
    before = (tmp_path / "journal.json").read_text()
    capsys.readouterr()
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "fixed entry\n")

    assert main(["journal", "edit", "1"]) == 0
    out = capsys.readouterr().out
    assert "Backed up previous data to" in out

    backups = list((tmp_path / "backups").glob("journal.json.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text() == before


def test_journal_edit_unknown_id_creates_no_backup(tmp_path):
    main(["journal", "edit", "999"])
    assert not (tmp_path / "backups").exists()


def test_journal_edit_empty_result_creates_no_backup(monkeypatch, tmp_path):
    main(["journal", "original entry"])
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "   ")

    main(["journal", "edit", "1"])
    assert not (tmp_path / "backups").exists()


def test_undo_reverts_journal_edit(monkeypatch, tmp_path):
    main(["journal", "original entry", "--tag", "work"])
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda initial="": "changed entry\n")
    main(["journal", "edit", "1", "--tag", "urgent"])

    assert main(["undo"]) == 0
    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].body == "original entry"
    assert entries[0].tags == ["work"]


def test_journal_search_finds_matching_entries(capsys):
    main(["journal", "wrote the onboarding docs"])
    main(["journal", "fixed a bug in the parser"])
    main(["journal", "reviewed the docs one more time"])
    capsys.readouterr()

    main(["journal", "search", "docs"])
    out = capsys.readouterr().out
    assert "onboarding docs" in out
    assert "reviewed the docs" in out
    assert "fixed a bug" not in out


def test_journal_search_is_case_insensitive(capsys):
    main(["journal", "Wrote the ONBOARDING docs"])
    capsys.readouterr()

    main(["journal", "search", "onboarding"])
    out = capsys.readouterr().out
    assert "Wrote the ONBOARDING docs" in out


def test_journal_search_shows_most_recent_match_first(capsys):
    main(["journal", "docs pass one"])
    main(["journal", "unrelated entry"])
    main(["journal", "docs pass two"])
    capsys.readouterr()

    main(["journal", "search", "docs"])
    out = capsys.readouterr().out
    assert out.index("docs pass two") < out.index("docs pass one")


def test_journal_search_no_matches(capsys):
    main(["journal", "an entry about cooking"])
    capsys.readouterr()

    assert main(["journal", "search", "gardening"]) == 0
    out = capsys.readouterr().out
    assert "No matching journal entries." in out


def test_journal_search_filters_by_tag(capsys):
    main(["journal", "drafted the proposal", "--tag", "work"])
    main(["journal", "drafted another proposal", "--tag", "home"])
    capsys.readouterr()

    main(["journal", "search", "proposal", "--tag", "work"])
    out = capsys.readouterr().out
    assert "drafted the proposal" in out
    assert "drafted another proposal" not in out


def test_journal_search_multiple_tags_requires_all_of_them(capsys):
    main(["journal", "drafted the proposal", "--tag", "work", "--tag", "urgent"])
    main(["journal", "drafted another proposal", "--tag", "work"])
    capsys.readouterr()

    main(["journal", "search", "proposal", "--tag", "work", "--tag", "urgent"])
    out = capsys.readouterr().out
    assert "drafted the proposal" in out
    assert "drafted another proposal" not in out


def test_journal_search_tag_filter_with_no_matches(capsys):
    main(["journal", "drafted the proposal", "--tag", "work"])
    capsys.readouterr()

    assert main(["journal", "search", "proposal", "--tag", "home"]) == 0
    out = capsys.readouterr().out
    assert "No matching journal entries." in out


def test_journal_search_on_empty_store(capsys):
    assert main(["journal", "search", "anything"]) == 0
    out = capsys.readouterr().out
    assert "No matching journal entries." in out


def test_journal_search_respects_limit(capsys):
    main(["journal", "docs first"])
    main(["journal", "docs second"])
    main(["journal", "docs third"])
    capsys.readouterr()

    main(["journal", "search", "docs", "--limit", "2"])
    out = capsys.readouterr().out
    assert "docs third" in out
    assert "docs second" in out
    assert "docs first" not in out


def test_journal_search_limit_applies_after_tag_filter(capsys):
    main(["journal", "docs one", "--tag", "work"])
    main(["journal", "docs two", "--tag", "work"])
    main(["journal", "docs three", "--tag", "home"])
    capsys.readouterr()

    main(["journal", "search", "docs", "--tag", "work", "--limit", "1"])
    out = capsys.readouterr().out
    assert "docs two" in out
    assert "docs one" not in out
    assert "docs three" not in out


def test_journal_search_invalid_limit_errors():
    with pytest.raises(SystemExit):
        main(["journal", "search", "docs", "--limit", "0"])
    with pytest.raises(SystemExit):
        main(["journal", "search", "docs", "--limit", "not-a-number"])


def test_journal_add_explicit_keyword_still_works(capsys, tmp_path):
    assert main(["journal", "add", "explicit add keyword"]) == 0
    out = capsys.readouterr().out
    assert "Journaled #1" in out
    assert JournalStore(data_dir=tmp_path).load()[0].body == "explicit add keyword"


def test_journal_editor_entry_can_link_to_task(monkeypatch, capsys, tmp_path):
    main(["add", "write the report"])
    capsys.readouterr()
    monkeypatch.setattr("onepact.cli._read_entry_from_editor", lambda: "drafted it\n")

    assert main(["journal", "--task", "1"]) == 0
    out = capsys.readouterr().out
    assert "linked to task #1" in out

    entries = JournalStore(data_dir=tmp_path).load()
    assert entries[0].body == "drafted it"
    assert entries[0].task_id == 1




def test_journal_rm_with_yes_flag_skips_prompt(capsys, tmp_path):
    main(["journal", "entry to remove"])
    capsys.readouterr()

    assert main(["journal", "rm", "1", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "Removed #1" in out
    assert JournalStore(data_dir=tmp_path).load() == []


def test_journal_rm_short_yes_flag(tmp_path):
    main(["journal", "entry to remove"])

    assert main(["journal", "rm", "1", "-y"]) == 0
    assert JournalStore(data_dir=tmp_path).load() == []


def test_journal_rm_backs_up_before_removing(capsys, tmp_path):
    main(["journal", "entry to remove"])
    capsys.readouterr()

    main(["journal", "rm", "1", "--yes"])
    out = capsys.readouterr().out
    assert "Backed up previous data to" in out
    backups = list((tmp_path / "backups").glob("journal.json.*.bak"))
    assert len(backups) == 1


def test_journal_rm_accepts_multiple_ids(capsys, tmp_path):
    main(["journal", "entry one"])
    main(["journal", "entry two"])
    capsys.readouterr()

    assert main(["journal", "rm", "1", "2", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "Removed #1" in out
    assert "Removed #2" in out
    assert JournalStore(data_dir=tmp_path).load() == []


def test_journal_rm_multiple_ids_reports_each_unknown_one(capsys, tmp_path):
    main(["journal", "entry one"])
    capsys.readouterr()

    assert main(["journal", "rm", "1", "999", "--yes"]) == 1
    captured = capsys.readouterr()
    assert "Removed #1" in captured.out
    assert "No journal entry with id 999" in captured.err


def test_journal_rm_dedupes_a_repeated_id_in_one_call(capsys, tmp_path):
    main(["journal", "entry one"])
    main(["journal", "entry two"])
    capsys.readouterr()

    assert main(["journal", "rm", "1", "1", "--yes"]) == 0
    out = capsys.readouterr().out
    assert out.count("Removed #1") == 1
    entries = JournalStore(data_dir=tmp_path).load()
    assert [e.body for e in entries] == ["entry two"]


def test_journal_rm_dedupes_a_repeated_id_alongside_an_unknown_one(capsys, tmp_path):
    main(["journal", "entry one"])
    main(["journal", "entry two"])
    capsys.readouterr()

    assert main(["journal", "rm", "1", "1", "999", "--yes"]) == 1
    out = capsys.readouterr().out
    assert out.count("Removed #1") == 1
    entries = JournalStore(data_dir=tmp_path).load()
    assert [e.body for e in entries] == ["entry two"]


def test_undo_reverts_journal_rm(capsys, tmp_path):
    main(["journal", "entry to remove"])
    capsys.readouterr()

    main(["journal", "rm", "1", "--yes"])
    capsys.readouterr()

    assert main(["undo"]) == 0
    out = capsys.readouterr().out
    assert "Restored" in out
    entries = JournalStore(data_dir=tmp_path).load()
    assert [e.body for e in entries] == ["entry to remove"]


def test_undo_after_journal_rm_consumes_the_backup(tmp_path):
    main(["journal", "entry to remove"])
    main(["journal", "rm", "1", "--yes"])

    assert main(["undo"]) == 0
    assert not list((tmp_path / "backups").glob("*.bak"))


def test_journal_rm_confirmed_removes_entry(monkeypatch, capsys, tmp_path):
    main(["journal", "entry to remove"])
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")

    assert main(["journal", "rm", "1"]) == 0
    out = capsys.readouterr().out
    assert "Removed #1" in out
    assert JournalStore(data_dir=tmp_path).load() == []


def test_journal_rm_declined_keeps_entry(monkeypatch, capsys, tmp_path):
    main(["journal", "entry to keep"])
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")

    assert main(["journal", "rm", "1"]) == 1
    out = capsys.readouterr().out
    assert "Aborted." in out
    entries = JournalStore(data_dir=tmp_path).load()
    assert len(entries) == 1
    assert entries[0].body == "entry to keep"


def test_journal_rm_prompt_includes_id_and_preview(monkeypatch, capsys):
    main(["journal", "buy milk and eggs"])
    capsys.readouterr()
    captured_prompt = {}

    def fake_input(prompt=""):
        captured_prompt["value"] = prompt
        return "n"

    monkeypatch.setattr("builtins.input", fake_input)
    main(["journal", "rm", "1"])

    assert "#1" in captured_prompt["value"]
    assert "buy milk and eggs" in captured_prompt["value"]


def test_journal_rm_unknown_id_errors(capsys):
    assert main(["journal", "rm", "999"]) == 1
    err = capsys.readouterr().err
    assert "No journal entry with id 999" in err


def test_journal_rm_eof_on_prompt_aborts(monkeypatch, tmp_path):
    main(["journal", "entry to keep"])

    def raise_eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)

    assert main(["journal", "rm", "1"]) == 1
    entries = JournalStore(data_dir=tmp_path).load()
    assert len(entries) == 1


def test_habit_add_daily(capsys, tmp_path):
    assert main(["habit", "add", "exercise", "--daily"]) == 0
    out = capsys.readouterr().out
    assert "Added habit 'exercise' (daily)" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert len(habits) == 1
    assert habits[0].name == "exercise"
    assert habits[0].frequency == "daily"
    assert habits[0].streak == 0
    assert habits[0].last_checked is None


def test_habit_add_weekly(tmp_path):
    assert main(["habit", "add", "review inbox", "--weekly"]) == 0
    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].frequency == "weekly"


def test_habit_add_monthly(capsys, tmp_path):
    assert main(["habit", "add", "pay rent", "--monthly"]) == 0
    out = capsys.readouterr().out
    assert "Added habit 'pay rent' (monthly)" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].frequency == "monthly"


def test_habit_add_yearly(capsys, tmp_path):
    assert main(["habit", "add", "renew passport", "--yearly"]) == 0
    out = capsys.readouterr().out
    assert "Added habit 'renew passport' (yearly)" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].frequency == "yearly"


def test_habit_add_rejects_duplicate_name(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "add", "exercise", "--weekly"]) == 1
    err = capsys.readouterr().err
    assert "'exercise' already exists" in err

    habits = HabitStore(data_dir=tmp_path).load()
    assert len(habits) == 1
    assert habits[0].frequency == "daily"


def test_habit_add_requires_a_frequency_flag():
    with pytest.raises(SystemExit):
        main(["habit", "add", "exercise"])


def test_habit_add_rejects_both_frequency_flags():
    with pytest.raises(SystemExit):
        main(["habit", "add", "exercise", "--daily", "--weekly"])
    with pytest.raises(SystemExit):
        main(["habit", "add", "exercise", "--weekly", "--monthly"])
    with pytest.raises(SystemExit):
        main(["habit", "add", "exercise", "--monthly", "--yearly"])


def test_habit_add_is_independent_of_tasks_and_journal(tmp_path):
    main(["add", "a task"])
    main(["journal", "an entry"])
    main(["habit", "add", "exercise", "--daily"])

    assert [t.title for t in TaskStore(data_dir=tmp_path).load()] == ["a task"]
    assert [e.body for e in JournalStore(data_dir=tmp_path).load()] == ["an entry"]
    assert [h.name for h in HabitStore(data_dir=tmp_path).load()] == ["exercise"]


def test_habit_edit_renames_habit(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "workout"]) == 0
    out = capsys.readouterr().out
    assert "Renamed habit 'exercise' to 'workout'" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert len(habits) == 1
    assert habits[0].name == "workout"


def test_habit_edit_preserves_streak_and_frequency(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2024, 1, 10))
    main(["habit", "add", "exercise", "--weekly"])
    main(["habit", "check", "exercise"])

    assert main(["habit", "edit", "exercise", "workout"]) == 0

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].name == "workout"
    assert habits[0].frequency == "weekly"
    assert habits[0].streak == 1
    assert habits[0].last_checked == "2024-01-10"


def test_habit_edit_unknown_name_errors(capsys):
    assert main(["habit", "edit", "nonexistent", "new"]) == 1
    err = capsys.readouterr().err
    assert "No habit named 'nonexistent'" in err


def test_habit_edit_rejects_collision_with_existing_habit(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "read", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "read"]) == 1
    err = capsys.readouterr().err
    assert "Habit 'read' already exists" in err

    habits = HabitStore(data_dir=tmp_path).load()
    assert sorted(h.name for h in habits) == ["exercise", "read"]


def test_habit_edit_to_same_name_is_a_no_op_success(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "exercise"]) == 0
    habits = HabitStore(data_dir=tmp_path).load()
    assert [h.name for h in habits] == ["exercise"]


def test_habit_edit_does_not_disturb_other_habits(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "read", "--weekly"])

    assert main(["habit", "edit", "exercise", "workout"]) == 0
    habits = {h.name for h in HabitStore(data_dir=tmp_path).load()}
    assert habits == {"workout", "read"}


def test_habit_edit_changes_frequency_without_renaming(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "--weekly"]) == 0
    out = capsys.readouterr().out
    assert "Changed 'exercise' to check in weekly" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].name == "exercise"
    assert habits[0].frequency == "weekly"


def test_habit_edit_changes_frequency_preserves_streak(monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2024, 1, 10))
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])

    assert main(["habit", "edit", "exercise", "--weekly"]) == 0
    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].streak == 1
    assert habits[0].last_checked == "2024-01-10"


def test_habit_edit_changes_frequency_to_monthly(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "--monthly"]) == 0
    out = capsys.readouterr().out
    assert "Changed 'exercise' to check in monthly" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].frequency == "monthly"


def test_habit_edit_changes_frequency_to_yearly(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "--yearly"]) == 0
    out = capsys.readouterr().out
    assert "Changed 'exercise' to check in yearly" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].frequency == "yearly"


def test_habit_edit_renames_and_changes_frequency_together(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "workout", "--weekly"]) == 0
    out = capsys.readouterr().out
    assert "Renamed habit 'exercise' to 'workout'" in out
    assert "Changed 'workout' to check in weekly" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].name == "workout"
    assert habits[0].frequency == "weekly"


def test_habit_edit_with_no_new_name_and_no_frequency_flag_errors(capsys):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "edit", "exercise"]) == 1
    err = capsys.readouterr().err
    assert "Nothing to edit" in err


def test_habit_edit_rejects_both_daily_and_weekly():
    main(["habit", "add", "exercise", "--daily"])
    with pytest.raises(SystemExit):
        main(["habit", "edit", "exercise", "--daily", "--weekly"])
    with pytest.raises(SystemExit):
        main(["habit", "edit", "exercise", "--weekly", "--monthly"])
    with pytest.raises(SystemExit):
        main(["habit", "edit", "exercise", "--monthly", "--yearly"])


def test_habit_edit_backs_up_data_before_changing(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    before = (tmp_path / "habits.json").read_text()
    capsys.readouterr()

    assert main(["habit", "edit", "exercise", "--weekly"]) == 0
    out = capsys.readouterr().out
    assert "Backed up previous data to" in out

    backups = list((tmp_path / "backups").glob("habits.json.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text() == before


def test_habit_edit_unknown_name_creates_no_backup(tmp_path):
    main(["habit", "edit", "nonexistent", "--daily"])
    assert not (tmp_path / "backups").exists()


def test_habit_edit_collision_creates_no_backup(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "reading", "--daily"])
    main(["habit", "edit", "exercise", "reading"])
    assert not (tmp_path / "backups").exists()


def test_habit_edit_nothing_to_edit_creates_no_backup(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "edit", "exercise"])
    assert not (tmp_path / "backups").exists()


def test_undo_reverts_habit_edit(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "edit", "exercise", "workout", "--weekly"])

    assert main(["undo"]) == 0
    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].name == "exercise"
    assert habits[0].frequency == "daily"


def test_habit_show_displays_full_detail(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "show", "exercise"]) == 0
    out = capsys.readouterr().out
    assert "exercise [daily]" in out
    assert "Streak: 0 (best: 0)" in out
    assert "Created:" in out
    assert "Last checked: (never)" in out


def test_habit_show_displays_checked_in_today(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2024, 1, 10))
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["habit", "show", "exercise"])
    out = capsys.readouterr().out
    assert "Streak: 1 (best: 1)" in out
    assert "Last checked: 2024-01-10 (checked in today)" in out


def test_habit_show_displays_past_last_checked_without_today_marker(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2024, 1, 10))
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    monkeypatch.setattr("onepact.cli._today", lambda: date(2024, 1, 11))
    main(["habit", "show", "exercise"])
    out = capsys.readouterr().out
    assert "Last checked: 2024-01-10" in out
    assert "(checked in today)" not in out


def test_habit_show_unknown_name_errors():
    assert main(["habit", "show", "nope"]) == 1


def test_habit_show_accepts_multiple_names(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "reading", "--weekly"])
    capsys.readouterr()

    assert main(["habit", "show", "exercise", "reading"]) == 0
    out = capsys.readouterr().out
    assert "exercise [daily]" in out
    assert "reading [weekly]" in out
    assert out.index("exercise [daily]") < out.index("reading [weekly]")


def test_habit_show_multiple_names_are_separated_by_a_blank_line(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "reading", "--weekly"])
    capsys.readouterr()

    main(["habit", "show", "exercise", "reading"])
    out = capsys.readouterr().out
    assert "\n\nreading [weekly]" in out


def test_habit_show_multiple_names_reports_each_unknown_one(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "show", "exercise", "nope"]) == 1
    captured = capsys.readouterr()
    assert "exercise [daily]" in captured.out
    assert "No habit named 'nope'" in captured.err


def test_habit_show_dedupes_a_repeated_name_in_one_call(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    main(["habit", "show", "exercise", "exercise"])
    out = capsys.readouterr().out
    assert out.count("exercise [daily]") == 1


def test_habit_show_dedupes_a_repeated_name_alongside_an_unknown_one(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "show", "exercise", "exercise", "nope"]) == 1
    captured = capsys.readouterr()
    assert captured.out.count("exercise [daily]") == 1
    assert "No habit named 'nope'" in captured.err


def test_habit_show_output_is_colorized_when_forced_on(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    monkeypatch.setattr("onepact.cli._today", lambda: date(2024, 1, 10))
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["habit", "show", "exercise"])
    out = capsys.readouterr().out
    assert "\033[32m (checked in today)\033[0m" in out


def test_habit_check_increments_streak_from_zero(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    today = datetime.now(timezone.utc).date().isoformat()
    assert main(["habit", "check", "exercise"]) == 0
    out = capsys.readouterr().out
    assert "Checked in 'exercise': streak is now 1" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].streak == 1
    assert habits[0].last_checked == today


def test_habit_check_twice_in_one_day_does_not_double_increment(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    assert main(["habit", "check", "exercise"]) == 0
    out = capsys.readouterr().out
    assert "already checked in today" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].streak == 1


def test_habit_check_continues_streak_within_daily_grace_period(monkeypatch, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    store = HabitStore(data_dir=tmp_path)
    habits = store.load()
    habits[0].streak = 3
    habits[0].last_checked = "2026-01-09"
    store.save(habits)

    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    assert main(["habit", "check", "exercise"]) == 0

    habits = store.load()
    assert habits[0].streak == 4
    assert habits[0].last_checked == "2026-01-10"


def test_habit_check_resets_streak_after_a_missed_daily_checkin(capsys, monkeypatch, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    store = HabitStore(data_dir=tmp_path)
    habits = store.load()
    habits[0].streak = 3
    habits[0].last_checked = "2026-01-08"
    store.save(habits)
    capsys.readouterr()

    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    assert main(["habit", "check", "exercise"]) == 0
    out = capsys.readouterr().out
    assert "streak reset to 1 (missed a check-in, best: 1)" in out

    habits = store.load()
    assert habits[0].streak == 1
    assert habits[0].last_checked == "2026-01-10"


def test_habit_check_continues_streak_within_weekly_grace_period(monkeypatch, tmp_path):
    main(["habit", "add", "review inbox", "--weekly"])
    store = HabitStore(data_dir=tmp_path)
    habits = store.load()
    habits[0].streak = 2
    habits[0].last_checked = "2026-01-03"
    store.save(habits)

    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    assert main(["habit", "check", "review inbox"]) == 0

    habits = store.load()
    assert habits[0].streak == 3
    assert habits[0].last_checked == "2026-01-10"


def test_habit_check_resets_streak_after_a_missed_weekly_checkin(monkeypatch, tmp_path):
    main(["habit", "add", "review inbox", "--weekly"])
    store = HabitStore(data_dir=tmp_path)
    habits = store.load()
    habits[0].streak = 2
    habits[0].last_checked = "2026-01-02"
    store.save(habits)

    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    assert main(["habit", "check", "review inbox"]) == 0

    habits = store.load()
    assert habits[0].streak == 1
    assert habits[0].last_checked == "2026-01-10"


def test_habit_check_unknown_name_errors(capsys):
    assert main(["habit", "check", "nonexistent"]) == 1
    err = capsys.readouterr().err
    assert "No habit named 'nonexistent'" in err


def test_habit_check_does_not_disturb_other_habits(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])

    main(["habit", "check", "exercise"])

    habits = HabitStore(data_dir=tmp_path).load()
    by_name = {h.name: h for h in habits}
    assert by_name["exercise"].streak == 1
    assert by_name["review inbox"].streak == 0
    assert by_name["review inbox"].last_checked is None


def test_habit_check_accepts_multiple_names(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    capsys.readouterr()

    assert main(["habit", "check", "exercise", "review inbox"]) == 0
    out = capsys.readouterr().out
    assert "Checked in 'exercise': streak is now 1" in out
    assert "Checked in 'review inbox': streak is now 1" in out

    habits = HabitStore(data_dir=tmp_path).load()
    assert all(h.streak == 1 for h in habits)


def test_habit_check_multiple_names_reports_each_unknown_one(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "check", "exercise", "nonexistent"]) == 1
    captured = capsys.readouterr()
    assert "Checked in 'exercise': streak is now 1" in captured.out
    assert "No habit named 'nonexistent'" in captured.err

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].streak == 1


def test_habit_check_with_only_unknown_names_does_not_write(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "nonexistent1", "nonexistent2"])
    assert not (tmp_path / "backups").exists()
    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].streak == 0


def test_habit_check_dedupes_a_repeated_name_in_one_call(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "check", "exercise", "exercise"]) == 0
    out = capsys.readouterr().out
    assert out.count("Checked in 'exercise': streak is now 1") == 1

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].streak == 1


def test_habit_check_dedupes_a_repeated_name_alongside_an_unknown_one(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "check", "exercise", "exercise", "nonexistent"]) == 1
    out = capsys.readouterr().out
    assert out.count("streak is now 1") == 1

    habits = HabitStore(data_dir=tmp_path).load()
    assert habits[0].streak == 1


def test_habit_check_backs_up_data_before_checking_in(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    before = (tmp_path / "habits.json").read_text()
    capsys.readouterr()

    assert main(["habit", "check", "exercise"]) == 0
    out = capsys.readouterr().out
    assert "Backed up previous data to" in out

    backups = list((tmp_path / "backups").glob("habits.json.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text() == before


def test_habit_check_unknown_name_creates_no_backup(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "nonexistent"])
    assert not (tmp_path / "backups").exists()


def test_habit_check_already_checked_in_creates_no_backup(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    assert (tmp_path / "backups").exists()
    for backup in (tmp_path / "backups").glob("*"):
        backup.unlink()

    main(["habit", "check", "exercise"])
    assert not list((tmp_path / "backups").glob("*"))


def test_undo_reverts_a_multi_name_habit_check(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    main(["habit", "check", "exercise", "review inbox"])

    assert main(["undo"]) == 0
    habits = HabitStore(data_dir=tmp_path).load()
    assert all(h.streak == 0 for h in habits)
    assert all(h.last_checked is None for h in habits)


def test_habit_check_already_checked_in_name_alongside_a_new_one_still_backs_up(
    capsys, tmp_path
):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    main(["habit", "add", "reading", "--daily"])
    capsys.readouterr()

    assert main(["habit", "check", "exercise", "reading", "bogus"]) == 1
    captured = capsys.readouterr()
    assert "already checked in today" in captured.out
    assert "Checked in 'reading': streak is now 1" in captured.out
    assert "No habit named 'bogus'" in captured.err
    assert "Backed up previous data to" in captured.out

    assert main(["undo"]) == 0
    habits = {h.name: h for h in HabitStore(data_dir=tmp_path).load()}
    assert habits["exercise"].streak == 1
    assert habits["reading"].streak == 0
    assert habits["reading"].last_checked is None


def test_habit_list_empty(capsys):
    assert main(["habit", "list"]) == 0
    out = capsys.readouterr().out
    assert "No habits." in out


def test_habit_list_shows_name_frequency_and_streak(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    assert main(["habit", "list"]) == 0
    out = capsys.readouterr().out
    assert "exercise [daily] streak: 1" in out
    assert "review inbox [weekly] streak: 0" in out


def test_habit_list_filters_by_daily(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    capsys.readouterr()

    main(["habit", "list", "--daily"])
    out = capsys.readouterr().out
    assert "exercise" in out
    assert "review inbox" not in out


def test_habit_list_filters_by_weekly(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    capsys.readouterr()

    main(["habit", "list", "--weekly"])
    out = capsys.readouterr().out
    assert "review inbox" in out
    assert "exercise" not in out


def test_habit_list_filters_by_monthly(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "pay rent", "--monthly"])
    capsys.readouterr()

    main(["habit", "list", "--monthly"])
    out = capsys.readouterr().out
    assert "pay rent" in out
    assert "exercise" not in out


def test_habit_list_filters_by_yearly(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "renew passport", "--yearly"])
    capsys.readouterr()

    main(["habit", "list", "--yearly"])
    out = capsys.readouterr().out
    assert "renew passport" in out
    assert "exercise" not in out


def test_habit_list_filter_with_no_matches(capsys):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "list", "--weekly"]) == 0
    out = capsys.readouterr().out
    assert "No habits." in out


def test_habit_list_rejects_both_daily_and_weekly():
    with pytest.raises(SystemExit):
        main(["habit", "list", "--daily", "--weekly"])


def test_habit_list_flags_a_habit_checked_in_today(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["habit", "list"])
    out = capsys.readouterr().out
    assert "exercise [daily] streak: 1 (best: 1) (checked in today)" in out
    assert "review inbox [weekly] streak: 0 (best: 0)" in out
    assert "review inbox [weekly] streak: 0 (best: 0) (checked in today)" not in out


def test_habit_list_output_is_colorized_when_forced_on(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["habit", "list"])
    out = capsys.readouterr().out
    assert "\033[35mstreak: 1\033[0m" in out
    assert "\033[32m (checked in today)\033[0m" in out


def test_habit_rm_with_yes_flag_skips_prompt(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "rm", "exercise", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "Removed habit 'exercise'" in out
    assert HabitStore(data_dir=tmp_path).load() == []


def test_habit_rm_short_yes_flag(tmp_path):
    main(["habit", "add", "exercise", "--daily"])

    assert main(["habit", "rm", "exercise", "-y"]) == 0
    assert HabitStore(data_dir=tmp_path).load() == []


def test_habit_rm_backs_up_before_removing(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    main(["habit", "rm", "exercise", "--yes"])
    out = capsys.readouterr().out
    assert "Backed up previous data to" in out
    backups = list((tmp_path / "backups").glob("habits.json.*.bak"))
    assert len(backups) == 1


def test_habit_rm_accepts_multiple_names(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "reading", "--weekly"])
    capsys.readouterr()

    assert main(["habit", "rm", "exercise", "reading", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "Removed habit 'exercise'" in out
    assert "Removed habit 'reading'" in out
    assert HabitStore(data_dir=tmp_path).load() == []


def test_habit_rm_multiple_names_reports_each_unknown_one(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()

    assert main(["habit", "rm", "exercise", "nonexistent", "--yes"]) == 1
    captured = capsys.readouterr()
    assert "Removed habit 'exercise'" in captured.out
    assert "No habit named 'nonexistent'" in captured.err


def test_habit_rm_dedupes_a_repeated_name_in_one_call(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "reading", "--weekly"])
    capsys.readouterr()

    assert main(["habit", "rm", "exercise", "exercise", "--yes"]) == 0
    out = capsys.readouterr().out
    assert out.count("Removed habit 'exercise'") == 1
    habits = {h.name for h in HabitStore(data_dir=tmp_path).load()}
    assert habits == {"reading"}


def test_habit_rm_dedupes_a_repeated_name_alongside_an_unknown_one(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "reading", "--weekly"])
    capsys.readouterr()

    assert main(["habit", "rm", "exercise", "exercise", "nonexistent", "--yes"]) == 1
    out = capsys.readouterr().out
    assert out.count("Removed habit 'exercise'") == 1
    habits = {h.name for h in HabitStore(data_dir=tmp_path).load()}
    assert habits == {"reading"}


def test_undo_reverts_habit_rm(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["habit", "rm", "exercise", "--yes"])
    capsys.readouterr()

    assert main(["undo"]) == 0
    out = capsys.readouterr().out
    assert "Restored" in out
    habits = HabitStore(data_dir=tmp_path).load()
    assert [h.name for h in habits] == ["exercise"]
    assert habits[0].streak == 1


def test_undo_after_habit_rm_consumes_the_backup(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "rm", "exercise", "--yes"])

    assert main(["undo"]) == 0
    assert not list((tmp_path / "backups").glob("*.bak"))


def test_undo_help_text_lists_every_command_it_actually_covers(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert (
        "Revert the last destructive action (rm, done, edit, migrate, "
        "archive, journal edit/rm, or habit edit/rm/check)" in out
    )


def test_review_help_text_mentions_due_today_section(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert (
        "Daily-review view: overdue and due-today tasks, today's habits, "
        "last journal entry" in out
    )


def test_habit_rm_confirmed_removes_habit(monkeypatch, capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")

    assert main(["habit", "rm", "exercise"]) == 0
    out = capsys.readouterr().out
    assert "Removed habit 'exercise'" in out
    assert HabitStore(data_dir=tmp_path).load() == []


def test_habit_rm_declined_keeps_habit(monkeypatch, capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    capsys.readouterr()
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")

    assert main(["habit", "rm", "exercise"]) == 1
    out = capsys.readouterr().out
    assert "Aborted." in out
    habits = HabitStore(data_dir=tmp_path).load()
    assert len(habits) == 1
    assert habits[0].name == "exercise"


def test_habit_rm_prompt_includes_name_and_streak(monkeypatch, capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()
    captured_prompt = {}

    def fake_input(prompt=""):
        captured_prompt["value"] = prompt
        return "n"

    monkeypatch.setattr("builtins.input", fake_input)
    main(["habit", "rm", "exercise"])

    assert "exercise" in captured_prompt["value"]
    assert "streak: 1" in captured_prompt["value"]


def test_habit_rm_unknown_name_errors(capsys):
    assert main(["habit", "rm", "nonexistent"]) == 1
    err = capsys.readouterr().err
    assert "No habit named 'nonexistent'" in err


def test_habit_rm_eof_on_prompt_aborts(monkeypatch, tmp_path):
    main(["habit", "add", "exercise", "--daily"])

    def raise_eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)

    assert main(["habit", "rm", "exercise"]) == 1
    habits = HabitStore(data_dir=tmp_path).load()
    assert len(habits) == 1


def test_habit_rm_does_not_disturb_other_habits(tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "read", "--weekly"])

    assert main(["habit", "rm", "exercise", "--yes"]) == 0
    habits = HabitStore(data_dir=tmp_path).load()
    assert len(habits) == 1
    assert habits[0].name == "read"


def test_review_shows_empty_states_for_everything(capsys):
    assert main(["review"]) == 0
    out = capsys.readouterr().out
    assert "Overdue tasks:" in out
    assert "No overdue tasks." in out
    assert "Due today:" in out
    assert "No tasks due today." in out
    assert "Today's habits:" in out
    assert "No habits." in out
    assert "Last journal entry:" in out
    assert "No journal entries." in out


def test_review_shows_only_overdue_undone_tasks(capsys):
    main(["add", "overdue high", "--due", "2020-01-01", "--priority", "high"])
    main(["add", "not due yet", "--due", "2099-01-01"])
    main(["add", "overdue but done", "--due", "2020-01-01"])
    main(["done", "3"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    assert "overdue high" in out
    assert "not due yet" not in out
    assert "overdue but done" not in out


def test_review_excludes_a_task_with_no_due_date(capsys):
    main(["add", "no due date at all"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    assert "no due date at all" not in out
    assert "No overdue tasks." in out


def test_review_output_is_colorized_when_forced_on(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    main(["add", "colorful overdue task", "--due", "2020-01-01", "--priority", "high"])
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    assert "\033[31m(high)\033[0m" in out
    assert "\033[31;1m OVERDUE\033[0m" in out
    assert "\033[35mstreak: 1\033[0m" in out
    assert "\033[32m (checked in today)\033[0m" in out


def test_review_reads_overdue_tasks_from_active_backend(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    main(["add", "overdue in sqlite", "--due", "2020-01-01"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    assert "overdue in sqlite" in out


def test_review_sorts_overdue_tasks_by_priority(capsys):
    main(["add", "low one", "--due", "2020-01-01", "--priority", "low"])
    main(["add", "high one", "--due", "2020-01-01", "--priority", "high"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    assert out.index("high one") < out.index("low one")


def test_review_shows_only_tasks_due_today(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "due today", "--due", "today"])
    main(["add", "overdue", "--due", "2020-01-01"])
    main(["add", "due tomorrow", "--due", "tomorrow"])
    main(["add", "due today but done", "--due", "today"])
    main(["done", "4"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    due_today_section = out.split("Due today:")[1].split("Today's habits:")[0]
    assert "due today" in due_today_section
    assert "overdue" not in due_today_section
    assert "due tomorrow" not in due_today_section
    assert "due today but done" not in due_today_section


def test_review_sorts_due_today_tasks_by_priority(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "low one", "--due", "today", "--priority", "low"])
    main(["add", "high one", "--due", "today", "--priority", "high"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    due_today_section = out.split("Due today:")[1].split("Today's habits:")[0]
    assert due_today_section.index("high one") < due_today_section.index("low one")


def test_review_shows_all_habits_with_todays_check_in_status(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    assert "exercise [daily] streak: 1 (best: 1) (checked in today)" in out
    assert "review inbox [weekly] streak: 0 (best: 0)" in out


def test_review_shows_only_the_most_recent_journal_entry(capsys):
    main(["journal", "first entry"])
    main(["journal", "second entry, most recent"])
    capsys.readouterr()

    main(["review"])
    out = capsys.readouterr().out
    assert "second entry, most recent" in out
    assert "first entry" not in out


def test_review_since_yesterday_shows_entries_from_today_and_yesterday(
    capsys, monkeypatch, tmp_path
):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["journal", "too old"])
    main(["journal", "from yesterday"])
    main(["journal", "from today"])
    store = JournalStore(data_dir=tmp_path)
    entries = store.load()
    entries[0].created_at = "2026-01-08T00:00:00+00:00"
    entries[1].created_at = "2026-01-09T12:00:00+00:00"
    entries[2].created_at = "2026-01-10T06:00:00+00:00"
    store.save(entries)
    capsys.readouterr()

    main(["review", "--since", "yesterday"])
    out = capsys.readouterr().out
    assert "Entries since yesterday:" in out
    assert "from yesterday" in out
    assert "from today" in out
    assert "too old" not in out


def test_review_since_yesterday_shows_most_recent_first(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["journal", "earlier today"])
    main(["journal", "later today"])
    capsys.readouterr()

    main(["review", "--since", "yesterday"])
    out = capsys.readouterr().out
    assert out.index("later today") < out.index("earlier today")


def test_review_since_yesterday_empty_state(capsys):
    assert main(["review", "--since", "yesterday"]) == 0
    out = capsys.readouterr().out
    assert "Entries since yesterday:" in out
    assert "No journal entries since yesterday." in out


def test_review_since_rejects_invalid_value():
    with pytest.raises(SystemExit):
        main(["review", "--since", "lastweek"])


def test_stats_empty_state(capsys):
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "Tasks completed this week: 0" in out
    assert "No habits." in out
    assert "Journal entries in the last 7 days: 0" in out


def test_stats_counts_tasks_completed_within_the_week(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "done 6 days ago"])
    main(["add", "done 7 days ago"])
    main(["add", "not done"])
    store = TaskStore(data_dir=tmp_path)
    tasks = store.load()
    tasks[0].done = True
    tasks[0].done_at = "2026-01-04T00:00:00+00:00"
    tasks[1].done = True
    tasks[1].done_at = "2026-01-03T00:00:00+00:00"
    store.save(tasks)
    capsys.readouterr()

    main(["stats"])
    out = capsys.readouterr().out
    assert "Tasks completed this week: 1" in out


def test_stats_shows_current_streaks_for_each_habit(capsys):
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "add", "review inbox", "--weekly"])
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["stats"])
    out = capsys.readouterr().out
    assert "exercise: 1 (best: 1)" in out
    assert "review inbox: 0 (best: 0)" in out


def test_stats_best_streak_survives_a_missed_checkin(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 1))
    main(["habit", "add", "exercise", "--daily"])
    main(["habit", "check", "exercise"])
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 2))
    main(["habit", "check", "exercise"])
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["habit", "check", "exercise"])
    capsys.readouterr()

    main(["stats"])
    out = capsys.readouterr().out
    assert "exercise: 1 (best: 2)" in out


def test_stats_counts_journal_entries_within_the_last_7_days(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["journal", "within window"])
    main(["journal", "outside window"])
    store = JournalStore(data_dir=tmp_path)
    entries = store.load()
    entries[0].created_at = "2026-01-04T00:00:00+00:00"
    entries[1].created_at = "2026-01-03T00:00:00+00:00"
    store.save(entries)
    capsys.readouterr()

    main(["stats"])
    out = capsys.readouterr().out
    assert "Journal entries in the last 7 days: 1" in out


def test_stats_counts_completed_tasks_from_active_backend(capsys, tmp_path, monkeypatch):
    _use_real_backend_default(monkeypatch, tmp_path)
    main(["add", "done in sqlite"])
    main(["done", "1"])
    capsys.readouterr()

    main(["stats"])
    out = capsys.readouterr().out
    assert "Tasks completed this week: 1" in out


def test_stats_without_weekly_flag_shows_no_comparison(capsys, monkeypatch):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "a task"])
    capsys.readouterr()

    main(["stats"])
    out = capsys.readouterr().out
    assert "last week" not in out


def test_stats_weekly_compares_tasks_completed_to_last_week(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["add", "done this week"])
    main(["add", "done last week"])
    main(["add", "done the week before"])
    store = TaskStore(data_dir=tmp_path)
    tasks = store.load()
    tasks[0].done = True
    tasks[0].done_at = "2026-01-04T00:00:00+00:00"
    tasks[1].done = True
    tasks[1].done_at = "2025-12-30T00:00:00+00:00"
    tasks[2].done = True
    tasks[2].done_at = "2025-12-20T00:00:00+00:00"
    store.save(tasks)
    capsys.readouterr()

    main(["stats", "--weekly"])
    out = capsys.readouterr().out
    assert "Tasks completed this week: 1 (last week: 1)" in out


def test_stats_weekly_compares_journal_entries_to_last_week(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    main(["journal", "this week"])
    main(["journal", "last week"])
    main(["journal", "the week before"])
    store = JournalStore(data_dir=tmp_path)
    entries = store.load()
    entries[0].created_at = "2026-01-04T00:00:00+00:00"
    entries[1].created_at = "2025-12-30T00:00:00+00:00"
    entries[2].created_at = "2025-12-20T00:00:00+00:00"
    store.save(entries)
    capsys.readouterr()

    main(["stats", "--weekly"])
    out = capsys.readouterr().out
    assert "Journal entries in the last 7 days: 1 (last week: 1)" in out


def test_stats_weekly_with_nothing_last_week_shows_zero(capsys, monkeypatch):
    monkeypatch.setattr("onepact.cli._today", lambda: date(2026, 1, 10))
    capsys.readouterr()

    main(["stats", "--weekly"])
    out = capsys.readouterr().out
    assert "Tasks completed this week: 0 (last week: 0)" in out
    assert "Journal entries in the last 7 days: 0 (last week: 0)" in out


def test_list_output_has_no_ansi_codes_by_default(capsys):
    main(["add", "plain task", "--due", "2000-01-01", "--tag", "work"])
    capsys.readouterr()

    main(["list"])
    out = capsys.readouterr().out
    assert "\033[" not in out


def test_list_output_is_colorized_when_forced_on(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    main(["add", "colorful task", "--priority", "high", "--due", "2000-01-01", "--tag", "work"])
    capsys.readouterr()

    main(["list"])
    out = capsys.readouterr().out
    assert "\033[31m(high)\033[0m" in out
    assert "\033[31;1m OVERDUE\033[0m" in out
    assert "\033[36m [tags: work]\033[0m" in out


def test_find_output_is_colorized_when_forced_on(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    main(["add", "colorful task", "--priority", "low"])
    capsys.readouterr()

    main(["find", "colorful"])
    out = capsys.readouterr().out
    assert "\033[34m(low)\033[0m" in out


def test_show_output_is_colorized_when_forced_on(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    main(["add", "colorful task", "--priority", "med", "--due", "2000-01-01"])
    capsys.readouterr()

    main(["show", "1"])
    out = capsys.readouterr().out
    assert "Status: \033[33mpending\033[0m" in out
    assert "Priority: \033[33mmed\033[0m" in out
    assert "\033[31;1m (OVERDUE)\033[0m" in out


def test_journal_list_output_is_colorized_when_forced_on(monkeypatch, capsys):
    monkeypatch.setattr("onepact.cli.should_color", lambda: True)
    main(["add", "linked task"])
    main(["journal", "an entry", "--task", "1"])
    capsys.readouterr()

    main(["journal", "list"])
    out = capsys.readouterr().out
    assert "\033[36m [task #1]\033[0m" in out


def test_export_to_an_unwritable_path_errors_cleanly_instead_of_crashing(capsys, tmp_path):
    main(["add", "a task"])
    capsys.readouterr()

    bad_path = tmp_path / "no-such-directory" / "out.json"
    assert main(["export", "--format", "json", "--output", str(bad_path)]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: ")
    assert "Traceback" not in err


def test_corrupted_json_store_file_errors_cleanly_instead_of_crashing(capsys, tmp_path):
    (tmp_path / "tasks.json").write_text("not valid json {{{")

    assert main(["list"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: ")
    assert "Traceback" not in err


def test_malformed_habit_date_errors_cleanly_instead_of_crashing(capsys, tmp_path):
    main(["habit", "add", "exercise", "--daily"])
    store = HabitStore(data_dir=tmp_path)
    habits = store.load()
    habits[0].last_checked = "not-a-date"
    store.save(habits)
    capsys.readouterr()

    assert main(["habit", "check", "exercise"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: ")
    assert "Traceback" not in err


def test_normal_commands_are_unaffected_by_the_error_handling_wrapper(capsys):
    assert main(["add", "a plain task"]) == 0
    capsys.readouterr()
    assert main(["list"]) == 0
    out = capsys.readouterr().out
    assert "a plain task" in out


def test_version_flag_prints_version_and_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    out = capsys.readouterr().out
    assert out.strip() == f"onepact {importlib.metadata.version('onepact')}"


def test_onepact_version_falls_back_when_package_metadata_is_missing(monkeypatch):
    def raise_not_found(_name):
        raise importlib.metadata.PackageNotFoundError

    monkeypatch.setattr("onepact.cli._pkg_version", raise_not_found)
    assert cli._onepact_version() == "unknown"


def test_command_tree_reflects_real_commands():
    tree = cli._command_tree()
    assert "add" in tree
    assert tree["add"] == []
    assert tree["journal"] == sorted(["add", "list", "show", "edit", "search", "rm", "tags"])
    assert tree["habit"] == sorted(["add", "check", "edit", "list", "rm", "show"])
    assert tree["config"] == sorted(["show", "set", "unset"])
    assert tree["archive"] == sorted(["run", "list", "show"])


def test_bare_invocation_dispatch_sets_match_real_subcommands():
    """main()'s bare-invocation auto-dispatch sets must list every real
    subcommand of their group -- `archive show` once silently became
    `archive run show` because `_ARCHIVE_SUBCOMMANDS` didn't know
    about `show` yet, and nothing caught it until tried by hand.
    """
    tree = cli._command_tree()
    assert cli._JOURNAL_SUBCOMMANDS == set(tree["journal"])
    assert cli._ARCHIVE_SUBCOMMANDS == set(tree["archive"])


def test_completion_bash_contains_expected_structure(capsys):
    assert main(["completion", "bash"]) == 0
    out = capsys.readouterr().out
    assert "complete -F _onepact_completions onepact" in out
    assert "journal)" in out
    assert "habit)" in out


def test_completion_bash_script_is_valid_and_functional(capsys, tmp_path):
    main(["completion", "bash"])
    script = capsys.readouterr().out
    script_path = tmp_path / "onepact_completion.bash"
    script_path.write_text(script)

    subprocess.run(["bash", "-n", str(script_path)], check=True)

    harness = f'''
source "{script_path}"
COMP_WORDS=(onepact journal "")
COMP_CWORD=2
_onepact_completions
echo "${{COMPREPLY[@]}}"
'''
    result = subprocess.run(
        ["bash", "-c", harness], check=True, capture_output=True, text=True
    )
    assert result.stdout.split() == sorted(
        ["add", "list", "show", "edit", "search", "rm", "tags"]
    )


def test_completion_zsh_contains_expected_structure(capsys):
    assert main(["completion", "zsh"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("#compdef onepact")
    assert "_values" in out
    assert "habit)" in out


def test_completion_zsh_script_has_valid_syntax(capsys, tmp_path):
    main(["completion", "zsh"])
    script = capsys.readouterr().out
    script_path = tmp_path / "_onepact"
    script_path.write_text(script)

    if shutil.which("zsh"):
        subprocess.run(["zsh", "-n", str(script_path)], check=True)


def test_completion_rejects_invalid_shell():
    with pytest.raises(SystemExit):
        main(["completion", "fish"])


def _has_examples(subparser) -> bool:
    epilog = subparser.epilog or ""
    return epilog.startswith("Examples:") and "\n  onepact " in epilog


def test_every_leaf_subcommand_has_examples_in_its_help():
    parser = cli.build_parser()
    top = cli._subcommands_of(parser)
    missing = []
    for name, subparser in top.items():
        nested = cli._subcommands_of(subparser)
        if nested:
            for sub_name, sub_subparser in nested.items():
                if not _has_examples(sub_subparser):
                    missing.append(f"{name} {sub_name}")
        elif not _has_examples(subparser):
            missing.append(name)
    assert missing == []


def test_help_output_preserves_example_formatting(capsys):
    with pytest.raises(SystemExit):
        main(["add", "--help"])
    out = capsys.readouterr().out
    assert "Examples:" in out
    assert '  onepact add "write the weekly review"' in out


def test_subcommand_help_output_preserves_example_formatting(capsys):
    with pytest.raises(SystemExit):
        main(["journal", "rm", "--help"])
    out = capsys.readouterr().out
    assert "Examples:" in out
    assert "  onepact journal rm 1" in out
    assert "  onepact journal rm 1 --yes" in out
