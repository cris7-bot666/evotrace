import sqlite3

import pytest

from evotrace.db import DB_FILENAME, EvotraceDB


def test_default_filename_is_evotrace():
    assert DB_FILENAME == "evotrace.db"


def test_schema_initialized_and_meta(tmp_path):
    db = EvotraceDB(tmp_path / "evotrace.db")
    try:
        counts = db.table_counts()
        assert set(counts) >= {"commits", "functions", "function_changes", "breaking_changes", "removals"}
        assert all(v == 0 for v in counts.values())
        db.set_meta("package", "flask")
        db.set_meta("stats", {"a": 1})
        assert db.get_meta("package") == "flask"
        assert db.get_meta("stats") == '{"a": 1}'
        assert db.get_meta("missing", "fallback") == "fallback"
    finally:
        db.close()


def test_insert_query_and_context_manager(tmp_path):
    path = tmp_path / "evotrace.db"
    with EvotraceDB(path) as db:
        rid = db.insert("repos", {"name": "r", "path": "/x"})
        assert rid == 1
        db.insert("commits", {
            "repo_id": rid, "sha": "a" * 40, "author_name": "A", "author_email": "a@x",
            "authored_at": "2020-01-01T00:00:00+00:00", "committed_at": "2020-01-01T00:00:00+00:00",
            "year": 2020, "month": 1, "weekday": 2, "hour": 0, "subject": "init", "message": "",
        })
        db.conn.commit()
    with EvotraceDB(path) as db:
        assert db.scalar("SELECT COUNT(*) FROM commits") == 1
        assert db.query_one("SELECT subject FROM commits")["subject"] == "init"


def test_transaction_rolls_back_on_error(tmp_path):
    db = EvotraceDB(tmp_path / "evotrace.db")
    try:
        with pytest.raises(RuntimeError):
            with db.transaction() as conn:
                conn.execute("INSERT INTO meta(key, value) VALUES ('k', 'v')")
                raise RuntimeError("boom")
        assert db.get_meta("k") is None
    finally:
        db.close()


def test_foreign_keys_enforced(tmp_path):
    db = EvotraceDB(tmp_path / "evotrace.db")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            db.insert("commit_files", {"commit_id": 999, "path": "x", "canonical_path": "x"})
    finally:
        db.close()


def test_clear_derived(tmp_path):
    db = EvotraceDB(tmp_path / "evotrace.db")
    try:
        db.insert("releases", {
            "tag": "0.1.0", "version": "0.1.0", "major": 0, "minor": 1, "patch": 0,
            "date": "2020-01-01", "commit_sha": "a" * 40,
        })
        db.insert("release_facts", {"release_id": 1, "breaking_count": 0})
        db.insert("removals", {"release_id": 1, "path": "x", "qualname": "f"})
        db.clear_derived()
        counts = db.table_counts()
        assert counts["release_facts"] == 0 and counts["removals"] == 0
        assert counts["releases"] == 1
    finally:
        db.close()
