"""Merge-Databases finds the main database however the client wrote the note, and says what it looked at when it cannot."""
import sqlite3
from pathlib import Path

import pytest

import merge_databases as md


def make(path: Path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE T_Contacts (ID INTEGER PRIMARY KEY, Company TEXT)")
    c.commit()
    c.close()


@pytest.fixture()
def setup(tmp_path):
    (tmp_path / "destination").mkdir()
    (tmp_path / "incoming").mkdir()
    main = tmp_path / "elsewhere" / "main-copy.db"
    main.parent.mkdir()
    make(main)
    return tmp_path, main


def write(folder: Path, name: str, text: str, encoding="utf-8"):
    (folder / name).write_bytes(text.encode(encoding))


def test_a_plain_note_with_the_path(setup):
    root, main = setup
    write(root / "destination", "where.txt", f"{main}\n")
    assert md.read_destination(root / "destination") == main


def test_comments_quotes_and_blank_lines_are_ignored(setup):
    root, main = setup
    write(root / "destination", "where.txt", f'# the main database\n\n   "{main}"   \n')
    assert md.read_destination(root / "destination") == main


def test_a_note_saved_as_unicode_by_notepad_is_read(setup):
    root, main = setup
    write(root / "destination", "where.txt", f"{main}\r\n", encoding="utf-16")
    assert md.read_destination(root / "destination") == main


def test_a_note_with_a_utf8_mark_and_windows_line_ends_is_read(setup):
    root, main = setup
    write(root / "destination", "where.txt", f"\ufeff{main}\r\n")
    assert md.read_destination(root / "destination") == main


def test_a_note_saved_as_where_txt_txt_is_still_found(setup):
    root, main = setup
    write(root / "destination", "where.txt.txt", f"{main}\n")
    assert md.read_destination(root / "destination") == main


def test_a_path_equals_prefix_is_accepted(setup):
    root, main = setup
    write(root / "destination", "where.txt", f"path = {main}\n")
    assert md.read_destination(root / "destination") == main


def test_a_note_put_next_to_the_destination_folder_is_found_too(setup):
    root, main = setup
    write(root, "where.txt", f"{main}\n")                           # the client made it one folder too high
    assert md.read_destination(root / "destination") == main


def test_the_shipped_note_of_comments_plus_the_clients_own_note(setup):
    root, main = setup
    write(root / "destination", "where-is-the-main-database.txt", "# Add ONE line below\n# Example: D:\\x.accdb\n")
    write(root / "destination", "where.txt", f"{main}\n")
    assert md.read_destination(root / "destination") == main


def test_main_on_the_command_line_needs_no_note(setup):
    root, main = setup
    assert md.read_destination(root / "destination", str(main)) == main
    with pytest.raises(SystemExit) as e:
        md.read_destination(root / "destination", str(root / "nope.accdb"))
    assert "--main was not found" in str(e.value)


def test_a_path_that_does_not_exist_is_named(setup):
    root, main = setup
    write(root / "destination", "where.txt", "Z:\\Nowhere\\DBMS_be.accdb\n")
    with pytest.raises(SystemExit) as e:
        md.read_destination(root / "destination")
    assert "Nowhere" in str(e.value) and "was not found" in str(e.value)


def test_when_nothing_is_found_it_says_what_it_looked_at_and_how_to_fix_it(setup):
    root, main = setup
    write(root / "destination", "where-is-the-main-database.txt", "# only comments\n")
    with pytest.raises(SystemExit) as e:
        md.read_destination(root / "destination")
    msg = str(e.value)
    assert "where-is-the-main-database.txt" in msg and "--main" in msg and "where.txt.txt" in msg and str(root / "destination") in msg


def test_the_whole_run_with_main_given(setup):
    root, main = setup
    c = sqlite3.connect(root / "incoming" / "pilot.db")
    c.execute("CREATE TABLE T_Contacts (ID INTEGER PRIMARY KEY, Company TEXT)")
    c.execute("INSERT INTO T_Contacts VALUES (1, 'Acme')")
    c.commit(); c.close()
    out = []
    assert md.run(root, True, True, None, None, out=out.append, main=str(main)) == 0
    c = sqlite3.connect(main)
    assert c.execute("SELECT COUNT(*) FROM T_Contacts").fetchone()[0] == 1
    c.close()
