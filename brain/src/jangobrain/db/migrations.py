"""Forward-only schema migrations. Append to MIGRATIONS; never edit a shipped entry."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "jobs and heartbeats",
        """
        CREATE TABLE jobs (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            type          TEXT NOT NULL,
            payload_json  TEXT NOT NULL DEFAULT '{}',
            status        TEXT NOT NULL DEFAULT 'queued'
                          CHECK (status IN ('queued','running','succeeded','failed')),
            priority      INTEGER NOT NULL DEFAULT 100,
            attempts      INTEGER NOT NULL DEFAULT 0,
            max_attempts  INTEGER NOT NULL DEFAULT 3,
            run_after     TEXT NOT NULL,
            created_at    TEXT NOT NULL,
            started_at    TEXT,
            finished_at   TEXT,
            locked_by     TEXT,
            locked_at     TEXT,
            last_error    TEXT,
            result_json   TEXT
        );
        CREATE INDEX idx_jobs_claim ON jobs (status, run_after, priority, id);
        CREATE TABLE service_heartbeats (
            service   TEXT PRIMARY KEY,
            pid       INTEGER NOT NULL,
            version   TEXT NOT NULL,
            beat_at   TEXT NOT NULL,
            started_at TEXT NOT NULL
        );
        """,
    ),
    (
        2,
        "sources, capture events, stages, review queue",
        """
        CREATE TABLE sources (
            source_id        TEXT PRIMARY KEY,
            content_sha256   TEXT NOT NULL UNIQUE,
            source_type      TEXT NOT NULL,
            category         TEXT NOT NULL,
            title            TEXT NOT NULL,
            filename         TEXT,
            original_location TEXT,
            repo_path        TEXT NOT NULL,
            mime_type        TEXT,
            size_bytes       INTEGER,
            captured_at      TEXT NOT NULL,
            ingested_at      TEXT,
            processing_state TEXT NOT NULL DEFAULT 'captured',
            last_error       TEXT,
            user_context     TEXT,
            user_context_kind TEXT,
            capture_channel  TEXT,
            previous_version_of TEXT
        );
        CREATE INDEX idx_sources_state ON sources (processing_state);
        CREATE INDEX idx_sources_captured ON sources (captured_at);
        CREATE INDEX idx_sources_location ON sources (original_location);
        CREATE TABLE capture_events (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id   TEXT NOT NULL REFERENCES sources(source_id),
            captured_at TEXT NOT NULL,
            duplicate   INTEGER NOT NULL DEFAULT 0,
            original_location TEXT,
            user_context TEXT,
            channel     TEXT
        );
        CREATE TABLE source_stages (
            source_id   TEXT NOT NULL REFERENCES sources(source_id),
            stage       TEXT NOT NULL,
            status      TEXT NOT NULL CHECK (status IN ('running','succeeded','failed')),
            started_at  TEXT NOT NULL,
            finished_at TEXT,
            detail_json TEXT,
            error       TEXT,
            PRIMARY KEY (source_id, stage)
        );
        CREATE TABLE review_items (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            kind        TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','approved','rejected','resolved')),
            created_at  TEXT NOT NULL,
            resolved_at TEXT,
            title       TEXT NOT NULL,
            summary     TEXT,
            source_id   TEXT,
            run_id      TEXT,
            payload_json TEXT NOT NULL DEFAULT '{}',
            resolution_json TEXT
        );
        CREATE INDEX idx_review_status ON review_items (status, kind)
        """,
    ),
    (
        3,
        "processing runs and review suppressions",
        """
        CREATE TABLE processing_runs (
            run_id      TEXT PRIMARY KEY,
            source_id   TEXT,
            started_at  TEXT NOT NULL,
            finished_at TEXT,
            status      TEXT NOT NULL,
            model       TEXT,
            stats_json  TEXT
        );
        CREATE INDEX idx_runs_source ON processing_runs (source_id);
        CREATE TABLE review_suppressions (
            fingerprint TEXT PRIMARY KEY,
            created_at  TEXT NOT NULL,
            item_id     INTEGER
        )
        """,
    ),
    (
        4,
        "sensitive source flag",
        """
        ALTER TABLE sources ADD COLUMN sensitive INTEGER NOT NULL DEFAULT 0
        """,
    ),
]


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT name FROM sqlite_master WHERE name='schema_migrations'").fetchone()
    if not row:
        return 0
    return conn.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    current = schema_version(conn)
    for version, name, sql in MIGRATIONS:
        if version <= current:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in filter(None, (s.strip() for s in sql.split(";"))):
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?,?,?)",
                (version, name, utcnow()),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return schema_version(conn)
