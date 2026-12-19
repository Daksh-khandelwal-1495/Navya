"""Undo the last task: put back what Navya changed in the workspace, safely."""

from __future__ import annotations

from pathlib import Path

from navya.tools.workspace import CreateTextFileArguments, WorkspaceService
from navya.undo import UndoJournal


def setup(tmp_path: Path):
    files = WorkspaceService(tmp_path / "ws")
    journal = UndoJournal(files.root, tmp_path / "data" / "undo")
    files.journal = journal
    return files, journal


def create(files: WorkspaceService, path: str, text: str = "hi") -> None:
    files.create_text_file(CreateTextFileArguments(relative_path=path, content=text))


def test_nothing_changed_means_nothing_to_undo(tmp_path: Path) -> None:
    files, journal = setup(tmp_path)
    files.list_files()
    assert journal.finish("What files do I have?") is None


def test_undo_puts_everything_back_in_reverse_order(tmp_path: Path) -> None:
    files, journal = setup(tmp_path)
    (files.root / "old.txt").write_text("keep me", encoding="utf-8")
    files.create_folder("notes")
    create(files, "notes/hello.txt")
    files.copy_file("old.txt", "notes/old-copy.txt")
    files.move_file("old.txt", "renamed.txt")
    entry = journal.finish("tidy up")
    assert entry is not None and len(entry.changes) == 4
    assert entry.describe()[0].startswith("Create folder notes")

    report = journal.undo(entry.id)
    assert (files.root / "old.txt").read_text(encoding="utf-8") == "keep me"
    assert not (files.root / "renamed.txt").exists()
    assert not (files.root / "notes").exists()
    assert len(report) == 4 and all("left alone" not in line for line in report)
    kept = list((tmp_path / "data" / "undo" / "trash").rglob("hello.txt"))
    assert kept, "created files are kept in the undo folder, not deleted"
    assert journal.last() is None  # already undone


def test_files_you_changed_since_are_left_alone(tmp_path: Path) -> None:
    files, journal = setup(tmp_path)
    create(files, "draft.txt", "first")
    entry = journal.finish("write a draft")
    (files.root / "draft.txt").write_text("my own edits", encoding="utf-8")
    report = journal.undo(entry.id)
    assert (files.root / "draft.txt").read_text(encoding="utf-8") == "my own edits"
    assert "left alone" in report[0]


def test_a_move_is_not_reversed_onto_a_new_file(tmp_path: Path) -> None:
    files, journal = setup(tmp_path)
    (files.root / "a.txt").write_text("A", encoding="utf-8")
    files.move_file("a.txt", "b.txt")
    entry = journal.finish("rename")
    (files.root / "a.txt").write_text("new A", encoding="utf-8")
    report = journal.undo(entry.id)
    assert (files.root / "a.txt").read_text(encoding="utf-8") == "new A"
    assert (files.root / "b.txt").exists() and "left alone" in report[0]


def test_journal_survives_a_restart(tmp_path: Path) -> None:
    files, journal = setup(tmp_path)
    create(files, "x.txt")
    entry = journal.finish("make x")
    again = UndoJournal(files.root, tmp_path / "data" / "undo")
    assert again.last() is not None and again.last().id == entry.id
    again.undo(entry.id)
    assert not (files.root / "x.txt").exists()


def test_a_folder_with_your_files_in_it_stays(tmp_path: Path) -> None:
    files, journal = setup(tmp_path)
    files.create_folder("box")
    entry = journal.finish("make a box")
    (files.root / "box" / "mine.txt").write_text("mine", encoding="utf-8")
    report = journal.undo(entry.id)
    assert (files.root / "box" / "mine.txt").exists() and "left alone" in report[0]
