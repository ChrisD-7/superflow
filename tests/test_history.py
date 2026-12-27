"""The list of dictations, and the scratchpad."""

import json
import multiprocessing
import stat
from datetime import datetime, timedelta

from superflow import notes
from superflow.history import History
from superflow.paths import data_dir


def write_rows(*rows) -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    lines = [row if isinstance(row, str) else json.dumps(row) for row in rows]
    (data_dir() / "history.jsonl").write_text("\n".join(lines) + "\n")


def days_ago(days: int, text="one two") -> dict:
    moment = datetime.now().astimezone() - timedelta(days=days)
    return {"id": f"day-{days}", "ts": moment.isoformat(timespec="seconds"), "text": text, "duration": 1.0}


def test_add_and_read_back_newest_first():
    history = History()
    history.add("first one", duration=2.0, model="m")
    history.add("Zweiter Satz – äöü")
    assert [row["text"] for row in history.rows()] == ["Zweiter Satz – äöü", "first one"]
    assert history.rows()[1]["words"] == 2
    assert stat.S_IMODE(history.path.stat().st_mode) == 0o600


def test_damaged_lines_are_skipped_but_never_deleted():
    write_rows(days_ago(1), '{"text": "half a li', "[1, 2]", days_ago(0))
    history = History()
    assert len(history.rows()) == 2
    assert history.delete("day-1")
    assert '{"text": "half a li' in history.path.read_text()


def test_a_new_line_never_joins_a_half_written_one():
    write_rows(days_ago(0))
    with History().path.open("a") as file:
        file.write('{"text": "power cu')
    history = History()
    history.add("after the power cut")
    assert [row["text"] for row in history.rows()] == ["after the power cut", "one two"]


def test_old_rows_without_an_id_can_be_deleted_one_by_one():
    write_rows({"text": "a"}, {"text": "b"}, {"text": "c"})
    history = History()
    middle = history.rows()[1]["id"]
    assert history.delete(middle)
    assert not history.delete(middle)
    assert [row["text"] for row in history.rows()] == ["c", "a"]


def test_a_streak_still_counts_before_the_first_dictation_of_the_day():
    write_rows(days_ago(3), days_ago(2), days_ago(1))
    assert History().stats()["streak_days"] == 3
    write_rows(days_ago(3), days_ago(1), days_ago(0))
    assert History().stats()["streak_days"] == 2
    write_rows(days_ago(3), days_ago(2))
    assert History().stats()["streak_days"] == 0


def test_numbers_of_an_empty_history():
    assert History().stats() == {
        "total_words": 0,
        "today_words": 0,
        "daily_words": {},
        "streak_days": 0,
        "avg_wpm": 0,
    }


def test_delete_older_than():
    write_rows(days_ago(40), days_ago(31), days_ago(5), {"text": "no date"})
    assert History().delete_older_than(30) == 2
    assert [row["text"] for row in History().rows()] == ["no date", "one two"]


def _write_and_delete(worker: int) -> None:
    history = History()
    for number in range(25):
        history.add(f"keep {worker}-{number}")
        assert history.delete(history.add("remove")["id"])


def test_adding_and_deleting_from_several_programs_loses_nothing():
    workers = [multiprocessing.get_context("spawn").Process(target=_write_and_delete, args=(n,)) for n in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert all(worker.exitcode == 0 for worker in workers)
    assert len({row["text"] for row in History().rows()}) == 100


def test_scratchpad_notes():
    first = notes.save_note("", "Ideas", "Ship")
    second = notes.save_note("", "  ", "")
    assert second["title"] == "Untitled note"
    notes.save_note(first["id"], "Ideas 2", "Ship it")
    assert [note["title"] for note in notes.read_notes()] == ["Ideas 2", "Untitled note"]
    assert notes.delete_note(first["id"])
    assert not notes.delete_note(first["id"])


def test_a_damaged_scratchpad_is_kept():
    notes.save_note("", "Ideas", "Ship")
    path = data_dir() / "scratchpad.json"
    path.write_text(path.read_text()[:-20])
    broken = path.read_text()
    notes.save_note("", "New", "")
    assert [copy.read_text() for copy in data_dir().glob("scratchpad.broken-*.json")] == [broken]
