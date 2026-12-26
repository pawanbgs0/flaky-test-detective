"""Transactional report storage and SQL-window analytics.

PostgreSQL is the production-style target; SQLite is a local demo/test alternative.
The SQL is intentionally portable across these engines.
"""
from contextlib import contextmanager
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    project VARCHAR(80) NOT NULL,
    run_key VARCHAR(120) NOT NULL,
    started_at VARCHAR(27) NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    test_count INTEGER NOT NULL CHECK(test_count > 0),
    PRIMARY KEY(project, run_key)
);
CREATE TABLE IF NOT EXISTS results (
    project VARCHAR(80) NOT NULL,
    run_key VARCHAR(120) NOT NULL,
    suite VARCHAR(512) NOT NULL,
    classname VARCHAR(512) NOT NULL,
    name VARCHAR(512) NOT NULL,
    status VARCHAR(8) NOT NULL CHECK(status IN ('passed','failed','skipped')),
    duration_ms INTEGER CHECK(duration_ms >= 0),
    PRIMARY KEY(project, run_key, suite, classname, name),
    FOREIGN KEY(project, run_key) REFERENCES runs(project, run_key) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_runs_project_time ON runs(project, started_at, run_key);
CREATE INDEX IF NOT EXISTS idx_results_identity ON results(project, suite, classname, name, run_key);
"""

RANK_SQL = """
WITH ordered AS (
    SELECT res.suite, res.classname, res.name, res.status,
        LAG(res.status) OVER (
            PARTITION BY res.suite, res.classname, res.name
            ORDER BY runs.started_at ASC, runs.run_key ASC
        ) AS previous_status
    FROM results AS res
    JOIN runs USING (project, run_key)
    WHERE res.project = ? AND res.status <> 'skipped'
), grouped AS (
    SELECT suite, classname, name, COUNT(*) AS observations,
        SUM(CASE WHEN status = 'passed' THEN 1 ELSE 0 END) AS passes,
        SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failures,
        SUM(CASE WHEN previous_status IS NOT NULL AND previous_status <> status THEN 1 ELSE 0 END) AS switches
    FROM ordered GROUP BY suite, classname, name
)
SELECT suite, classname, name, observations, passes, failures, switches,
       CAST(switches AS DOUBLE PRECISION) / (observations - 1) AS switch_rate
FROM grouped
WHERE observations >= ? AND switches > 0
ORDER BY switch_rate DESC, observations DESC, suite ASC, classname ASC, name ASC
LIMIT ? OFFSET ?
"""

HISTORY_SQL = """
SELECT res.suite, res.classname, res.name, res.status, res.duration_ms, runs.run_key, runs.started_at
FROM results AS res JOIN runs USING(project, run_key)
WHERE res.project = ? AND res.suite = ? AND res.classname = ? AND res.name = ?
ORDER BY runs.started_at DESC, runs.run_key DESC
LIMIT ? OFFSET ?
"""

TREND_SQL = """
SELECT substr(runs.started_at, 1, 10) AS day,
       COUNT(*) AS test_executions,
       SUM(CASE WHEN res.status = 'failed' THEN 1 ELSE 0 END) AS failures,
       SUM(CASE WHEN res.status = 'passed' THEN 1 ELSE 0 END) AS passes,
       SUM(CASE WHEN res.status = 'skipped' THEN 1 ELSE 0 END) AS skipped,
       CAST(SUM(CASE WHEN res.status = 'failed' THEN 1 ELSE 0 END) AS DOUBLE PRECISION)
           / NULLIF(SUM(CASE WHEN res.status <> 'skipped' THEN 1 ELSE 0 END), 0) AS failure_rate
FROM results AS res JOIN runs USING(project, run_key)
WHERE res.project = ?
GROUP BY substr(runs.started_at, 1, 10)
ORDER BY day DESC LIMIT ? OFFSET ?
"""


class RunConflict(Exception):
    """The run key already exists with different content or timestamp."""


class Database:
    def __init__(self, url: str):
        self.url = url
        self.sqlite = url.startswith("sqlite:///")
        if self.sqlite:
            self.path = url.removeprefix("sqlite:///")
            if self.path == ":memory:":
                raise ValueError("use a SQLite file, not per-connection in-memory DB")
        elif not url.startswith(("postgresql://", "postgres://")):
            raise ValueError("DATABASE_URL must use postgresql:// or sqlite:///")

    @contextmanager
    def connect(self):
        if self.sqlite:
            connection = sqlite3.connect(self.path, timeout=10)
            connection.execute("PRAGMA foreign_keys=ON")
            connection.row_factory = sqlite3.Row
            try:
                with connection:
                    yield connection
            finally:
                connection.close()
        else:
            import psycopg
            from psycopg.rows import dict_row
            with psycopg.connect(self.url, row_factory=dict_row, connect_timeout=5) as connection:
                yield connection

    def execute(self, connection, sql, values=()):
        return connection.execute(sql if self.sqlite else sql.replace("?", "%s"), values)

    def initialize(self):
        with self.connect() as con:
            if not self.sqlite:
                # Serialize concurrent app startups to guard CREATE IF NOT EXISTS races.
                self.execute(con, "SELECT pg_advisory_xact_lock(4281062)")
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    self.execute(con, statement)

    def healthy(self):
        with self.connect() as con:
            self.execute(con, "SELECT 1").fetchone()
        return True

    def ingest(self, project, run_key, started_at, content_hash, results):
        with self.connect() as con:
            inserted = self.execute(con, """
                INSERT INTO runs(project, run_key, started_at, content_hash, test_count)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project, run_key) DO NOTHING
                RETURNING run_key
            """, (project, run_key, started_at, content_hash, len(results))).fetchone()
            if inserted is None:
                existing = self.execute(con, """
                    SELECT content_hash, started_at, test_count FROM runs
                    WHERE project = ? AND run_key = ?
                """, (project, run_key)).fetchone()
                if existing is None or (existing["content_hash"], existing["started_at"]) != (content_hash, started_at):
                    raise RunConflict
                return False, existing["test_count"]
            inserts = [(project, run_key, result.suite, result.classname, result.name,
                        result.status, result.duration_ms) for result in results]
            sql = """
                INSERT INTO results(project, run_key, suite, classname, name, status, duration_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """
            if self.sqlite:
                con.executemany(sql, inserts)
            else:
                with con.cursor() as cur:
                    cur.executemany(sql.replace("?", "%s"), inserts)
            return True, len(results)

    def _rows(self, sql, values):
        with self.connect() as con:
            return [dict(row) for row in self.execute(con, sql, values).fetchall()]

    def ranks(self, project, min_observations, limit, offset):
        return self._rows(RANK_SQL, (project, min_observations, limit, offset))

    def history(self, project, suite, classname, name, limit, offset):
        return self._rows(HISTORY_SQL, (project, suite, classname, name, limit, offset))

    def trends(self, project, limit, offset):
        return self._rows(TREND_SQL, (project, limit, offset))
