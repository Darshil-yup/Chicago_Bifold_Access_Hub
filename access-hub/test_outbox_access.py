"""The email outbox is recorded in Access (T_Email_Outbox); the Hub keeps the working copy it sends from."""
import pytest

import config
import database
import email_access
import outbox_access
from mailer import email_store


@pytest.fixture(autouse=True)
def hub(tmp_path, monkeypatch):
    db = str(tmp_path / "q.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", db)
    monkeypatch.setattr(database, "DB_PATH", db)
    database.init_db()
    email_store.init_email_db()
    outbox_access._recent.clear()
    yield
    outbox_access.set_backend(None)
    email_access.set_backend(None)


@pytest.fixture
def access():
    b = outbox_access.MemoryBackend()
    outbox_access.set_backend(b)
    mail = email_access.MemoryBackend()
    mail.settings["outbox_copied"] = "1"                                   # the one-time copy of the old outbox is done
    email_access.set_backend(mail)
    return b


def _queue(subject="Hello", to="a@example.com", **kw):
    return email_store.enqueue_email("test_message", to, subject, "Body text", "<p>Body</p>", **kw)["id"]


def _row(b, i):
    return next((r for r in b.rows if r["id"] == i), None)


def test_a_queued_email_is_written_to_access_at_once(access):
    i = _queue()
    r = _row(access, i)
    assert r["status"] == "queued" and r["to_recipients"] == "a@example.com" and r["subject"] == "Hello" and r["body_html"] == "<p>Body</p>"


def test_every_step_of_sending_follows_into_access(access):
    i = _queue()
    email_store.claim_next_batch(5)
    email_store.mark_retry(i, "Temporary failure", 60)
    assert _row(access, i)["status"] == "queued" and _row(access, i)["attempts"] == 1 and _row(access, i)["last_error"] == "Temporary failure"
    email_store.mark_sent(i)
    assert _row(access, i)["status"] == "sent" and _row(access, i)["sent_at"]
    j = _queue("Second")
    email_store.mark_failed(j, "Rejected")
    assert _row(access, j)["status"] == "failed"
    email_store.requeue_message(j)
    assert _row(access, j)["status"] == "queued"
    email_store.discard_message(j)
    assert _row(access, j)["status"] == "discarded"


def test_cancelling_in_access_stops_the_email_being_sent(access):
    i = _queue()
    _row(access, i)["status"] = "discarded"
    outbox_access._recent.clear()                                          # (the client edits long after the Hub wrote it)
    outbox_access.sync_cache()
    assert email_store.claim_next_batch(5) == []
    assert email_store.get_outbox()[0]["status"] == "discarded"


def test_a_failed_email_set_to_queued_in_access_is_sent_again(access):
    i = _queue()
    email_store.mark_failed(i, "Rejected")
    _row(access, i)["status"] = "queued"
    _row(access, i)["next_attempt_at"] = None
    outbox_access.sync_cache()
    outbox_access._recent.clear()
    outbox_access.sync_cache()
    claimed = email_store.claim_next_batch(5)
    assert [r["id"] for r in claimed] == [i]


def test_a_stale_access_value_never_turns_a_sent_email_back_into_queued(access):
    """Access can show a just-written row's old value for a few seconds."""
    i = _queue()
    stale = dict(_row(access, i))
    email_store.mark_sent(i)
    _row(access, i).update(status=stale["status"], sent_at=None)          # what a stale read would show
    outbox_access.sync_cache()
    assert email_store.get_outbox()[0]["status"] == "sent"
    assert email_store.claim_next_batch(5) == []                           # nothing is sent twice


def test_rows_waiting_for_access_are_kept_and_written_later(access):
    access.down = True
    i = _queue()
    email_store.mark_sent(i)
    assert access.rows == []
    access.down = False
    outbox_access.sync_cache()
    assert _row(access, i)["status"] == "sent" and email_store.get_outbox()[0]["status"] == "sent"


def test_the_first_sync_copies_the_existing_outbox_up_once(tmp_path):
    ids = [_queue("One"), _queue("Two")]
    b = outbox_access.MemoryBackend()
    outbox_access.set_backend(b)
    mail = email_access.MemoryBackend()
    email_access.set_backend(mail)
    r = outbox_access.sync_cache()
    assert r["copied_to_access"] == 2 and sorted(x["id"] for x in b.rows) == sorted(ids) and mail.settings["outbox_copied"] == "1"
    b.rows.clear()                                                         # the client emptied it: not copied back
    outbox_access._recent.clear()
    outbox_access.sync_cache()
    assert email_store.get_outbox() == [] and b.rows == []


def test_a_row_added_or_deleted_in_access_appears_or_disappears(access):
    i = _queue()
    outbox_access._recent.clear()
    access.rows.append({"id": 77, "event": "manual", "to_recipients": "b@example.com", "subject": "By hand", "body_text": "Hi",
                        "body_html": None, "dedupe_key": None, "status": "queued", "attempts": 0, "next_attempt_at": None,
                        "last_error": None, "created_at": "2030-01-01 10:00:00", "sent_at": None, "sender_profile_id": None,
                        "from_address": None, "reply_to": None, "cc_recipients": None})
    access.rows = [r for r in access.rows if r["id"] != i]
    outbox_access.sync_cache()
    ids = {r["id"] for r in email_store.get_outbox()}
    assert ids == {77}


def test_without_access_or_a_table_the_hub_keeps_working(monkeypatch):
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "")
    assert outbox_access.sync_cache() is None and outbox_access.flush() == 0
    i = _queue()
    email_store.mark_sent(i)
    assert email_store.get_outbox()[0]["status"] == "sent"
    b = outbox_access.MemoryBackend()
    b.no_table = True
    outbox_access.set_backend(b)
    assert outbox_access.sync_cache() is None
    assert email_store.get_outbox()[0]["status"] == "sent"


def test_an_email_written_before_the_first_sync_does_not_stop_the_old_ones_being_copied(tmp_path):
    old = _queue("Old")                                                   # already in the Hub's outbox
    b = outbox_access.MemoryBackend()
    outbox_access.set_backend(b)
    email_access.set_backend(email_access.MemoryBackend())
    new = _queue("New")                                                   # flushed to Access before any sync ran
    outbox_access._recent.clear()
    outbox_access.sync_cache()
    assert {r["id"] for r in b.rows} == {old, new} and {r["id"] for r in email_store.get_outbox()} == {old, new}


def _local_status(i):
    c = email_store.get_connection()
    try:
        return c.execute("SELECT status FROM email_outbox WHERE id = ?", (i,)).fetchone()[0]
    finally:
        c.close()


def test_a_restart_queues_mail_left_sending_again(access):
    i = _queue()
    email_store.claim_next_batch(5)                       # cut off mid-send: the row stays 'sending'
    assert _local_status(i) == "sending"
    assert email_store.requeue_interrupted() == 1
    assert _local_status(i) == "queued"
    assert email_store.requeue_interrupted() == 0
