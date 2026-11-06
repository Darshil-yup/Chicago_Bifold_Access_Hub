"""Follow-up schedules and settings live in Access (T_Followup_Schedules / T_Followup_Settings); the Hub keeps a copy."""
import pytest

import config
import database
import email_access
import followup_access
from mailer import email_store, reminder_store


@pytest.fixture(autouse=True)
def hub(tmp_path, monkeypatch):
    db = str(tmp_path / "q.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", db)
    monkeypatch.setattr(database, "DB_PATH", db)
    database.init_db()
    email_store.init_email_db()
    reminder_store.init_reminder_db()
    yield
    followup_access.set_backend(None)


@pytest.fixture
def access():
    b = followup_access.MemoryBackend()
    followup_access.set_backend(b)
    return b


def _save(inq=1, number="Q-1", **kw):
    data = {"inquiry_number": number, "customer_id": 9, "customer_name": "Acme", "recipient_email": "buyer@acme.com",
            "frequency": "weekly", "max_count": 3, **kw}
    return reminder_store.save_followup_series(inq, data)


def _row(b, inq):
    return next((s for s in b.series if s["inquiry_id"] == inq), None)


def test_a_schedule_saved_on_the_quotes_page_is_written_to_access(access):
    s = _save()
    row = _row(access, 1)
    assert row and row["id"] == s["id"] and row["recipient_email"] == "buyer@acme.com" and row["frequency"] == "weekly"
    assert row["status"] == "active" and row["sent_count"] == 0 and row["next_due"] == s["next_due"]


def test_pausing_resuming_and_stopping_follow_into_access(access):
    _save()
    reminder_store.pause_followup_series("Q-1")
    assert _row(access, 1)["status"] == "paused"
    reminder_store.resume_followup_series("Q-1")
    assert _row(access, 1)["status"] == "active"
    reminder_store.stop_followup_series("Q-1", reason="Customer replied")
    assert _row(access, 1)["status"] == "stopped" and _row(access, 1)["stop_reason"] == "Customer replied"


def test_a_change_made_in_access_reaches_the_hub(access):
    _save()
    _row(access, 1).update(status="paused", frequency="monthly", next_due="2030-01-02 14:00:00", max_count=9)
    followup_access.sync_cache()
    s = reminder_store.get_followup_series(1)
    assert (s["status"], s["frequency"], s["next_due"], s["max_count"]) == ("paused", "monthly", "2030-01-02 14:00:00", 9)
    assert reminder_store.get_reminder_states([1]) == {1: "paused"}
    c = reminder_store.get_connection()
    assert c.execute("SELECT COUNT(*) FROM followup_dirty").fetchone()[0] == 0         # a refresh is not a change to write back
    c.close()


def test_a_schedule_added_or_deleted_in_access_appears_or_disappears(access):
    _save()
    access.series.append({"id": 40, "inquiry_id": 77, "inquiry_number": "Q-77", "customer_id": None, "customer_name": "Zed",
                          "recipient_email": "z@z.com", "frequency": "weekly", "sender_profile_id": None, "template_id": None,
                          "max_count": 5, "sent_count": 0, "first_due": "2030-01-01 14:00:00", "next_due": "2030-01-01 14:00:00",
                          "last_sent_at": None, "status": "active", "stop_reason": None, "created_by": "admin"})
    access.series = [s for s in access.series if s["inquiry_id"] != 1]
    followup_access.sync_cache()
    assert reminder_store.get_followup_series(77)["id"] == 40
    assert reminder_store.get_followup_series(1) is None


def test_the_first_sync_copies_the_hubs_schedules_and_settings_up(monkeypatch):
    _save()
    reminder_store.set_reminder_setting("default_cc", "boss@example.com")
    b = followup_access.MemoryBackend()
    followup_access.set_backend(b)
    r = followup_access.sync_cache()
    assert r["copied_to_access"] >= 2 and _row(b, 1)["recipient_email"] == "buyer@acme.com"
    assert b.settings["default_cc"] == "boss@example.com" and b.settings["window_start_hour"] == "8"
    assert followup_access.sync_cache()["copied_to_access"] == 0


def test_settings_changes_are_written_to_access_and_read_back(access):
    followup_access.sync_cache()
    reminder_store.set_reminder_setting("window_start_hour", 9)
    assert access.settings["window_start_hour"] == "9"
    access.settings["window_end_hour"] = "18"
    followup_access.sync_cache()
    assert reminder_store.get_reminder_setting("window_end_hour") == "18"


def test_a_setting_that_cannot_be_written_is_refused_and_put_back(access):
    followup_access.sync_cache()
    access.upsert_setting = lambda n, v: (_ for _ in ()).throw(email_access.EmailConfigUnavailable("down"))
    with pytest.raises(email_access.EmailConfigUnavailable):
        reminder_store.set_reminder_setting("window_start_hour", 11)
    assert reminder_store.get_reminder_setting("window_start_hour") == "8"


def test_while_access_is_down_the_hub_keeps_its_change_and_writes_it_later(access):
    _save()
    access.down = True
    reminder_store.pause_followup_series("Q-1")                 # Access cannot be written: the Hub still pauses it
    assert reminder_store.get_followup_series(1)["status"] == "paused"
    assert _row(access, 1)["status"] == "active"
    access.down = False
    followup_access.sync_cache()                                # next refresh: the change is written, not overwritten
    assert _row(access, 1)["status"] == "paused" and reminder_store.get_followup_series(1)["status"] == "paused"


def test_a_pending_change_is_never_overwritten_by_an_older_access_value(access):
    """A reminder was sent (count and next due moved) but Access was busy: a refresh must not roll it back and resend."""
    _save()
    c = reminder_store.get_connection()
    with c:
        c.execute("UPDATE followup_series SET sent_count = 1, next_due = '2031-05-05 14:00:00', last_sent_at = '2031-04-28 14:00:00' WHERE inquiry_id = 1")
    c.close()
    access.down = True
    assert followup_access.sync_cache() is None                 # cannot even read: nothing is touched
    assert reminder_store.get_followup_series(1)["sent_count"] == 1
    access.down = False
    followup_access.sync_cache()
    row = _row(access, 1)
    assert row["sent_count"] == 1 and row["next_due"] == "2031-05-05 14:00:00"


def test_the_scheduler_marks_what_it_changes_so_it_is_written_to_access(access):
    _save()
    followup_access.flush()
    c = reminder_store.get_connection()
    with c:   # what dispatch does after a send
        c.execute("UPDATE followup_series SET sent_count = sent_count + 1, last_sent_at = '2031-04-28 14:00:00' WHERE inquiry_id = 1")
    assert c.execute("SELECT COUNT(*) FROM followup_dirty").fetchone()[0] == 1
    c.close()
    assert followup_access.flush() == 1 and _row(access, 1)["sent_count"] == 1


def test_without_access_or_with_write_through_off_the_hub_keeps_its_own_copy(monkeypatch):
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "")
    assert followup_access.sync_cache() is None and followup_access.flush() == 0
    _save()
    reminder_store.pause_followup_series("Q-1")
    assert reminder_store.get_followup_series(1)["status"] == "paused"
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "x.accdb")
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", False)
    assert followup_access.get_backend() is None


def test_a_database_without_the_follow_up_tables_leaves_the_hub_as_it_was():
    class NoTables:
        def read(self):
            raise email_access.EmailConfigUnavailable("no tables")
    followup_access.set_backend(NoTables())
    _save()
    assert followup_access.sync_cache() is None
    assert reminder_store.get_followup_series(1) is not None


# ── the reminder sent log ────────────────────────────────────────────────────

def _log(**kw):
    return reminder_store.record_reminder_log(**{"series_id": 1, "inquiry_id": 1, "inquiry_number": "Q-1",
                                                 "recipient_email": "buyer@acme.com", "sender_profile_id": None,
                                                 "outbox_id": 5, "due_at": "2030-01-01 14:00:00", **kw})


def test_the_first_sync_copies_the_existing_log_up_once(access):
    lid = _log()
    followup_access.sync_cache()
    assert [r["id"] for r in access.log] == [lid] and access.settings["send_log_copied"] == "1"
    access.log.clear()                                                     # the client emptied it in Access: not copied back
    followup_access.sync_cache()
    assert access.log == [] and reminder_store.get_reminder_logs() == []


def test_a_new_log_row_and_its_later_status_change_reach_access(access):
    followup_access.sync_cache()
    lid = _log()
    followup_access.flush()
    assert access.log[0]["id"] == lid and access.log[0]["status"] == "queued"
    from mailer import sender
    sender._update_reminder_log_status(5, "sent")
    assert access.log[0]["status"] == "sent"
    assert reminder_store.get_reminder_logs()[0]["status"] == "sent"


def test_edits_and_additions_in_access_show_in_the_hub_log(access):
    followup_access.sync_cache()
    lid = _log()
    followup_access.flush()
    access.log[0]["status"] = "failed"
    access.log[0]["error"] = "Mailbox full"
    access.log.append({"id": 90, "series_id": None, "inquiry_id": 1, "inquiry_number": "Q-1", "recipient_email": "x@y.com",
                       "sender_profile_id": None, "outbox_id": None, "due_at": None, "dispatched_at": "2030-02-02 10:00:00",
                       "status": "sent", "error": None, "notes": "Sent by hand"})
    followup_access.sync_cache()
    logs = {r["id"]: r for r in reminder_store.get_reminder_logs(inquiry_id=1)}
    assert logs[lid]["status"] == "failed" and logs[lid]["error"] == "Mailbox full" and logs[90]["notes"] == "Sent by hand"


def test_log_rows_waiting_for_access_are_kept_not_overwritten(access):
    followup_access.sync_cache()
    access.down = True
    lid = _log()
    followup_access.flush()
    access.down = False
    assert access.log == []
    followup_access.sync_cache()
    assert [r["id"] for r in access.log] == [lid] and len(reminder_store.get_reminder_logs()) == 1


def test_a_database_without_the_log_table_still_syncs_schedules(access):
    access.no_log_table = True
    _save()
    r = followup_access.sync_cache()
    assert r["schedules"] == 1 and r["log"] == 0
    assert _log() > 0
