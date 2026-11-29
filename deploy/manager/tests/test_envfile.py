import pytest

from hub_manager import envfile

A, B = "a" * 64, "b" * 64


def test_validate_key():
    assert envfile.validate_key(A) is None
    assert "32" in envfile.validate_key("short")
    assert "spaces" in envfile.validate_key("a" * 20 + " " + "b" * 20)
    assert envfile.validate_key("") is not None


def test_status_never_returns_values(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text(f"DASHBOARD_PASSWORD = x\nFOLLOWUP_SECRET={A}\n", encoding="utf-8")
    assert envfile.key_status(f) == {"FOLLOWUP_SECRET": True, "FOLLOWUP_PULL_KEY": False}


def test_write_replaces_the_two_lines_keeps_the_rest_and_backs_up(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("DASHBOARD_PASSWORD = x\nfollowup_secret = old\nOTHER=1\n", encoding="utf-8")
    bak = envfile.write_keys(f, A, B)
    text = f.read_text(encoding="utf-8")
    assert "DASHBOARD_PASSWORD = x" in text and "OTHER=1" in text and "old" not in text
    assert text.count("FOLLOWUP_SECRET=") == 1 and f"FOLLOWUP_SECRET={A}" in text and f"FOLLOWUP_PULL_KEY={B}" in text
    assert bak.read_text(encoding="utf-8").count("old") == 1


def test_write_refuses_a_bad_key_and_changes_nothing(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("A=1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        envfile.write_keys(f, "short", B)
    assert f.read_text(encoding="utf-8") == "A=1\n"


def test_find_env_file(tmp_path):
    d = tmp_path / "Chicago BiFold Access Hub"
    d.mkdir()
    (d / "hub.env").write_text("A=1\n", encoding="utf-8")
    assert envfile.find_env_file(tmp_path) == d / "hub.env"
    assert envfile.find_env_file(tmp_path / "nothing") is None


def test_a_key_that_is_32_long_only_because_of_quotes_is_refused(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("A=1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        envfile.write_keys(f, '"' + "a" * 30 + '"', B)
    assert f.read_text(encoding="utf-8") == "A=1\n"


def test_a_quoted_key_is_saved_without_its_quotes(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("A=1\n", encoding="utf-8")
    envfile.write_keys(f, f' "{A}" ', f"'{B}'")
    text = f.read_text(encoding="utf-8")
    assert f"FOLLOWUP_SECRET={A}\n" in text and f"FOLLOWUP_PULL_KEY={B}\n" in text


def test_an_empty_value_counts_as_missing(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("FOLLOWUP_SECRET=\nFOLLOWUP_PULL_KEY=\"\"\n", encoding="utf-8")
    assert envfile.key_status(f) == {"FOLLOWUP_SECRET": False, "FOLLOWUP_PULL_KEY": False}


def test_a_commented_out_key_is_ignored(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text(f"# FOLLOWUP_SECRET={A}\nOTHER=1\n", encoding="utf-8")
    assert envfile.key_status(f)["FOLLOWUP_SECRET"] is False
    envfile.write_keys(f, A, B)
    text = f.read_text(encoding="utf-8")
    assert f"# FOLLOWUP_SECRET={A}" in text and text.count(f"FOLLOWUP_SECRET={A}") == 2


def test_a_bad_key_creates_no_backup(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("A=1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        envfile.write_keys(f, "short", B)
    assert not list(tmp_path.glob("hub.env.bak*")) and not (tmp_path / "hub.env.new").exists()


def test_a_second_save_keeps_the_first_backup(tmp_path):
    f = tmp_path / "hub.env"
    f.write_text("ORIGINAL=1\n", encoding="utf-8")
    first = envfile.write_keys(f, A, B)
    second = envfile.write_keys(f, B, A)
    assert first.name == "hub.env.bak" and second != first and second.name.startswith("hub.env.bak-")
    assert first.read_text(encoding="utf-8") == "ORIGINAL=1\n"
    assert f"FOLLOWUP_SECRET={A}" in second.read_text(encoding="utf-8")


def test_the_temp_file_is_removed_when_the_replace_fails(tmp_path, monkeypatch):
    f = tmp_path / "hub.env"
    f.write_text("A=1\n", encoding="utf-8")
    def boom(*a, **k):
        raise OSError("locked")
    monkeypatch.setattr(envfile.os, "replace", boom)
    with pytest.raises(OSError):
        envfile.write_keys(f, A, B)
    assert not (tmp_path / "hub.env.new").exists() and f.read_text(encoding="utf-8") == "A=1\n"


def test_find_env_file_also_looks_in_the_second_folder_name(tmp_path):
    d = tmp_path / "Chicago BiFold Hub"
    d.mkdir()
    (d / "hub.env").write_text("A=1\n", encoding="utf-8")
    assert envfile.find_env_file(tmp_path) == d / "hub.env"
