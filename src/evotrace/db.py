"""SQLite 访问层：数据库文件固定命名为 ``evotrace.db``（数据库名为 evotrace）。

所有表结构集中在 :data:`SCHEMA` 中，建表语句幂等（IF NOT EXISTS）。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Sequence

DB_FILENAME = "evotrace.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS repos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    path        TEXT NOT NULL,
    head_sha    TEXT,
    head_date   TEXT,
    commit_count INTEGER DEFAULT 0,
    collected_at TEXT
);

CREATE TABLE IF NOT EXISTS commits (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id        INTEGER REFERENCES repos(id),
    sha            TEXT NOT NULL UNIQUE,
    parents        TEXT NOT NULL DEFAULT '',
    is_merge       INTEGER NOT NULL DEFAULT 0,
    author_name    TEXT NOT NULL,
    author_email   TEXT NOT NULL,
    authored_at    TEXT NOT NULL,
    committed_at   TEXT NOT NULL,
    year           INTEGER,
    month          INTEGER,
    weekday        INTEGER,
    hour           INTEGER,
    subject        TEXT,
    message        TEXT,
    lines_added    INTEGER NOT NULL DEFAULT 0,
    lines_deleted  INTEGER NOT NULL DEFAULT 0,
    files_changed  INTEGER NOT NULL DEFAULT 0,
    commit_type    TEXT NOT NULL DEFAULT 'other',
    is_bugfix      INTEGER NOT NULL DEFAULT 0,
    is_release     INTEGER NOT NULL DEFAULT 0,
    has_issue_ref  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS commit_files (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    commit_id      INTEGER NOT NULL REFERENCES commits(id),
    path           TEXT NOT NULL,
    canonical_path TEXT NOT NULL,
    status         TEXT,
    additions      INTEGER DEFAULT 0,
    deletions      INTEGER DEFAULT 0,
    is_python      INTEGER DEFAULT 0,
    is_test        INTEGER DEFAULT 0,
    is_docs        INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS releases (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    tag          TEXT NOT NULL UNIQUE,
    version      TEXT NOT NULL,
    major        INTEGER NOT NULL,
    minor        INTEGER NOT NULL,
    patch        INTEGER NOT NULL,
    prerelease   TEXT NOT NULL DEFAULT '',
    is_prerelease INTEGER NOT NULL DEFAULT 0,
    date         TEXT NOT NULL,
    commit_sha   TEXT NOT NULL,
    commit_id    INTEGER,
    prev_tag     TEXT,
    prev_version TEXT,
    bump         TEXT,
    is_initial   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS functions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    path            TEXT NOT NULL,
    qualname        TEXT NOT NULL,
    name            TEXT NOT NULL,
    class_name      TEXT,
    kind            TEXT NOT NULL,
    first_commit_id INTEGER,
    born_date       TEXT,
    died_commit_id  INTEGER,
    died_date       TEXT,
    death_kind      TEXT,
    n_versions      INTEGER NOT NULL DEFAULT 1,
    is_public       INTEGER NOT NULL DEFAULT 0,
    is_async        INTEGER NOT NULL DEFAULT 0,
    first_complexity INTEGER,
    last_complexity INTEGER,
    max_complexity  INTEGER,
    min_complexity  INTEGER,
    first_n_lines   INTEGER,
    last_n_lines    INTEGER,
    max_n_lines     INTEGER,
    ever_deprecated INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS function_versions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    function_id   INTEGER NOT NULL REFERENCES functions(id),
    commit_id     INTEGER NOT NULL REFERENCES commits(id),
    commit_date   TEXT,
    blob_sha      TEXT,
    path          TEXT NOT NULL,
    qualname      TEXT NOT NULL,
    lineno        INTEGER,
    end_lineno    INTEGER,
    n_lines       INTEGER,
    n_sloc        INTEGER,
    cyclomatic    INTEGER,
    n_params      INTEGER,
    signature     TEXT,
    returns       TEXT,
    has_docstring INTEGER,
    docstring_len INTEGER,
    is_deprecated INTEGER,
    is_public     INTEGER,
    body_hash     TEXT,
    change_kind   TEXT
);

CREATE TABLE IF NOT EXISTS function_changes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    function_id       INTEGER NOT NULL REFERENCES functions(id),
    commit_id         INTEGER NOT NULL REFERENCES commits(id),
    change_type       TEXT NOT NULL,
    old_qualname      TEXT,
    new_qualname      TEXT,
    old_path          TEXT,
    new_path          TEXT,
    sig_changed       INTEGER NOT NULL DEFAULT 0,
    body_changed      INTEGER NOT NULL DEFAULT 0,
    doc_changed       INTEGER NOT NULL DEFAULT 0,
    decorator_changed INTEGER NOT NULL DEFAULT 0,
    params_added      INTEGER NOT NULL DEFAULT 0,
    params_removed    INTEGER NOT NULL DEFAULT 0,
    complexity_before INTEGER,
    complexity_after  INTEGER,
    complexity_delta  INTEGER,
    is_breaking       INTEGER NOT NULL DEFAULT 0,
    breaking_kind     TEXT,
    detail            TEXT
);

CREATE TABLE IF NOT EXISTS breaking_changes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    function_id INTEGER REFERENCES functions(id),
    commit_id   INTEGER REFERENCES commits(id),
    commit_sha  TEXT,
    commit_date TEXT,
    path        TEXT,
    qualname    TEXT,
    is_public   INTEGER NOT NULL DEFAULT 0,
    kind        TEXT NOT NULL,
    detail      TEXT,
    release_tag TEXT
);

CREATE TABLE IF NOT EXISTS release_metrics (
    release_id         INTEGER PRIMARY KEY REFERENCES releases(id),
    n_files            INTEGER,
    loc                INTEGER,
    sloc               INTEGER,
    n_functions        INTEGER,
    n_public_functions INTEGER,
    n_classes          INTEGER,
    n_public_classes   INTEGER,
    total_complexity   INTEGER,
    avg_complexity     REAL,
    median_complexity  REAL,
    max_complexity     INTEGER,
    avg_n_lines        REAL,
    parse_errors       INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS release_facts (
    release_id             INTEGER PRIMARY KEY REFERENCES releases(id),
    prev_release_id        INTEGER,
    breaking_count         INTEGER NOT NULL DEFAULT 0,
    public_added_count     INTEGER NOT NULL DEFAULT 0,
    public_removed_count   INTEGER NOT NULL DEFAULT 0,
    deprecated_removed_count INTEGER NOT NULL DEFAULT 0,
    z3_status              TEXT,
    z3_rules               TEXT,
    z3_unsat_core          TEXT,
    z3_explanation         TEXT
);

CREATE TABLE IF NOT EXISTS removals (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    release_id          INTEGER REFERENCES releases(id),
    function_id         INTEGER,
    path                TEXT,
    qualname            TEXT,
    commit_sha          TEXT,
    commit_date         TEXT,
    kind                TEXT,
    detail              TEXT,
    deprecated_before   INTEGER NOT NULL DEFAULT 0,
    deprecated_releases INTEGER NOT NULL DEFAULT 0,
    deprecated_tags     TEXT,
    z3_status           TEXT,
    z3_unsat_core       TEXT
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    repo         TEXT,
    package      TEXT,
    started_at   TEXT,
    finished_at  TEXT,
    stats_json   TEXT
);

CREATE INDEX IF NOT EXISTS idx_commits_year ON commits(year);
CREATE INDEX IF NOT EXISTS idx_commits_type ON commits(commit_type);
CREATE INDEX IF NOT EXISTS idx_commit_files_commit ON commit_files(commit_id);
CREATE INDEX IF NOT EXISTS idx_commit_files_path ON commit_files(canonical_path);
CREATE INDEX IF NOT EXISTS idx_fv_function ON function_versions(function_id);
CREATE INDEX IF NOT EXISTS idx_fv_commit ON function_versions(commit_id);
CREATE INDEX IF NOT EXISTS idx_fc_function ON function_changes(function_id);
CREATE INDEX IF NOT EXISTS idx_fc_commit ON function_changes(commit_id);
CREATE INDEX IF NOT EXISTS idx_fc_type ON function_changes(change_type);
CREATE INDEX IF NOT EXISTS idx_bc_commit ON breaking_changes(commit_id);
CREATE INDEX IF NOT EXISTS idx_functions_path ON functions(path);
CREATE INDEX IF NOT EXISTS idx_functions_public ON functions(is_public);
"""


class EvotraceDB:
    """对 SQLite 数据库 ``evotrace.db`` 的薄封装。"""

    def __init__(self, path: str | Path = DB_FILENAME) -> None:
        self.path = str(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.initialize()

    # -- 基础 ----------------------------------------------------------------
    def initialize(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def __enter__(self) -> "EvotraceDB":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # -- 通用查询 ------------------------------------------------------------
    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, params)

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        self.conn.executemany(sql, rows)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        return list(self.conn.execute(sql, params).fetchall())

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Optional[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row is not None else None

    def insert(self, table: str, data: dict[str, Any]) -> int:
        cols = ", ".join(data.keys())
        marks = ", ".join("?" for _ in data)
        cur = self.conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(data.values()))
        return int(cur.lastrowid)

    # -- meta ----------------------------------------------------------------
    def set_meta(self, key: str, value: Any) -> None:
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, text))

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    # -- 统计 ----------------------------------------------------------------
    def table_counts(self) -> dict[str, int]:
        tables = [
            "repos", "commits", "commit_files", "releases", "functions",
            "function_versions", "function_changes", "breaking_changes",
            "release_metrics", "release_facts", "removals", "analysis_runs",
        ]
        return {t: int(self.scalar(f"SELECT COUNT(*) FROM {t}") or 0) for t in tables}

    def clear_derived(self) -> None:
        """清空可重新计算的派生表（保留 commits / commit_files / releases）。"""
        for t in ("breaking_changes", "release_facts", "removals", "release_metrics"):
            self.conn.execute(f"DELETE FROM {t}")
        self.conn.commit()
