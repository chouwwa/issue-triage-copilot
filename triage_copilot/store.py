"""SQLite queue, label cache and append-only attempt history."""

import math
import sqlite3
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from time import time

from .labels import SUCCESS

ISSUE_FIELDS = ("id", "repo", "number", "title", "body", "state", "state_reason",
                "comments_count", "url", "updated_at")
SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, title TEXT NOT NULL,
    body TEXT NOT NULL, state TEXT NOT NULL, state_reason TEXT, comments_count INTEGER NOT NULL,
    url TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS labels (
    issue_id TEXT NOT NULL REFERENCES issues(id), label TEXT NOT NULL, value TEXT NOT NULL,
    flag TEXT NOT NULL, reason TEXT NOT NULL, model TEXT NOT NULL, input_hash TEXT NOT NULL,
    updated_at REAL NOT NULL, PRIMARY KEY (issue_id, label)
);
CREATE INDEX IF NOT EXISTS idx_labels_flag ON labels(flag);
CREATE TABLE IF NOT EXISTS label_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, issue_id TEXT NOT NULL REFERENCES issues(id),
    label_group TEXT NOT NULL, model TEXT NOT NULL, input_hash TEXT NOT NULL,
    status TEXT NOT NULL, prompt_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
    latency_ms REAL NOT NULL, created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_created ON label_runs(created_at);
CREATE INDEX IF NOT EXISTS idx_runs_issue ON label_runs(issue_id);
"""


class Store:
    def __init__(self, path):
        self.path = Path(path).resolve()

    @contextmanager
    def _rw(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:
                yield conn
        finally:
            conn.close()

    @contextmanager
    def _ro(self):
        conn = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN")
            yield conn
        finally:
            conn.close()

    def initialize(self):
        with self._rw() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    def upsert_issues(self, issues):
        columns = ", ".join(ISSUE_FIELDS)
        markers = ", ".join(":" + field for field in ISSUE_FIELDS)
        updates = ", ".join(f"{field}=excluded.{field}" for field in ISSUE_FIELDS[1:])
        with self._rw() as conn:
            conn.executemany(f"INSERT INTO issues ({columns}) VALUES ({markers}) "
                             f"ON CONFLICT(id) DO UPDATE SET {updates}", issues)

    def issues(self):
        with self._ro() as conn:
            issues = {row["id"]: {**dict(row), "labels": {}}
                      for row in conn.execute("""
                        SELECT * FROM issues
                        ORDER BY NOT EXISTS (SELECT 1 FROM labels WHERE issue_id=issues.id
                                             AND input_hash <> '') DESC, updated_at DESC, id
                      """)}
            for row in conn.execute("SELECT * FROM labels"):
                label = dict(row)
                issues[label.pop("issue_id")]["labels"][label.pop("label")] = label
        return list(issues.values())

    @contextmanager
    def group_transaction(self, issue_id):
        # Serialize cache checks and updates across workers. WAL keeps readers available.
        with self._rw() as conn:
            conn.execute("BEGIN IMMEDIATE")
            issue = dict(conn.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone())
            labels = {row["label"]: dict(row) for row in
                      conn.execute("SELECT * FROM labels WHERE issue_id=?", (issue_id,))}
            yield conn, issue, labels

    def save_group_result(self, conn, issue_id, group, model, digest, results,
                          status, prompt_tokens=0, output_tokens=0, latency_ms=0.0):
        stamp = time()
        for name, (value, flag, reason) in results.items():
            if flag in SUCCESS:
                updates = ("value=excluded.value, input_hash=excluded.input_hash, "
                           "model=excluded.model, ")
                saved_hash = digest
            else:
                reason = f"{flag}: {str(value)[:80]}"
                value, saved_hash, updates = "", "", ""
            conn.execute(f"""
                INSERT INTO labels (issue_id, label, value, flag, reason, model, input_hash, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(issue_id, label) DO UPDATE SET {updates}
                    flag=excluded.flag, reason=excluded.reason, updated_at=excluded.updated_at
            """, (issue_id, name, value, flag, reason, model if saved_hash else "", saved_hash, stamp))
        conn.execute("""
            INSERT INTO label_runs (issue_id, label_group, model, input_hash, status,
                                    prompt_tokens, output_tokens, latency_ms, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (issue_id, group, model, digest, status, prompt_tokens, output_tokens, latency_ms, stamp))

    def telemetry(self, since_s=86400.0):
        with self._ro() as conn:
            rows = [dict(row) for row in conn.execute("""
                SELECT * FROM label_runs WHERE created_at >= ? ORDER BY id
            """, (time() - since_s,))]
        calls = [row for row in rows if row["status"] != "bypass"]
        per_model = {}
        for row in calls:
            per_model.setdefault(row["model"], []).append(row)
        return {**_summarize(calls), "by_status": dict(Counter(row["status"] for row in rows)),
                "per_model": {model: _summarize(items) for model, items in per_model.items()}}


def _summarize(rows):
    latencies = sorted(row["latency_ms"] for row in rows)
    count = len(rows)

    def percentile(fraction):
        return round(latencies[math.ceil(fraction * count) - 1], 3) if count else None

    return {
        "model_calls": count,
        "fallback_rate": round(sum(row["status"] != "ok" for row in rows) / count, 4) if count else 0,
        "prompt_tokens": sum(row["prompt_tokens"] for row in rows),
        "output_tokens": sum(row["output_tokens"] for row in rows),
        "latency_ms_p50": percentile(.50),
        "latency_ms_p95": percentile(.95),
    }
