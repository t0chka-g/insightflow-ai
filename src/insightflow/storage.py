import os
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from insightflow.models import Advice, Analysis, Dataset, Report, Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    owner INTEGER PRIMARY KEY,
    settings TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS datasets (
    owner INTEGER NOT NULL REFERENCES users(owner) ON DELETE CASCADE,
    id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created TEXT NOT NULL,
    PRIMARY KEY (owner, id)
);
CREATE TABLE IF NOT EXISTS reports (
    owner INTEGER NOT NULL,
    id TEXT NOT NULL,
    dataset_id TEXT NOT NULL,
    analysis TEXT NOT NULL,
    advice TEXT NOT NULL,
    source TEXT NOT NULL,
    created TEXT NOT NULL,
    period TEXT NOT NULL,
    signal_count INTEGER NOT NULL,
    PRIMARY KEY (owner, id),
    FOREIGN KEY (owner, dataset_id) REFERENCES datasets(owner, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS report_history ON reports(owner, created DESC, id DESC);
PRAGMA user_version=1;
"""


def now():
    return datetime.now(UTC).isoformat()


class Repository:
    def __init__(self, directory):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "insightflow.sqlite3"
        descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(descriptor)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("PRAGMA user_version").fetchone()[0] not in {0, 1}:
                raise RuntimeError("Неподдерживаемая версия локальной базы")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def settings(self, owner):
        with self.connect() as db:
            row = db.execute("SELECT settings FROM users WHERE owner=?", (owner,)).fetchone()
        return Settings.model_validate_json(row["settings"]) if row else Settings()

    def save_settings(self, owner, settings):
        with self.connect(write=True) as db:
            db.execute(
                """INSERT INTO users VALUES (?,?,?)
                          ON CONFLICT(owner) DO UPDATE SET settings=excluded.settings""",
                (owner, settings.model_dump_json(), now()),
            )

    def save(self, owner, dataset, analysis, advice, existing=None):
        report_id = uuid4().hex[:16]
        dataset_id = existing or uuid4().hex
        created = now()
        with self.connect(write=True) as db:
            if existing is None:
                db.execute(
                    "INSERT OR IGNORE INTO users VALUES (?,?,?)",
                    (owner, Settings().model_dump_json(), created),
                )
                db.execute(
                    "INSERT INTO datasets VALUES (?,?,?,?)",
                    (owner, dataset_id, dataset.model_dump_json(), created),
                )
            elif not db.execute(
                "SELECT 1 FROM datasets WHERE owner=? AND id=?", (owner, existing)
            ).fetchone():
                raise ValueError("Исходный набор недоступен")
            db.execute(
                "INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    owner,
                    report_id,
                    dataset_id,
                    analysis.model_dump_json(),
                    advice.model_dump_json(),
                    dataset.source,
                    created,
                    " — ".join(map(str, dataset.period)),
                    len(analysis.signals),
                ),
            )
        return Report(
            id=report_id,
            dataset_id=dataset_id,
            created_at=created,
            source=dataset.source,
            analysis=analysis,
            advice=advice,
        )

    def history(self, owner):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id, source, period, created, signal_count FROM reports
                   WHERE owner=? ORDER BY created DESC, id DESC LIMIT 20""",
                    (owner,),
                )
            ]

    def report(self, owner, report_id=None):
        with self.connect() as db:
            if report_id is None:
                row = db.execute(
                    """SELECT * FROM reports WHERE owner=?
                                    ORDER BY created DESC, id DESC LIMIT 1""",
                    (owner,),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM reports WHERE owner=? AND id=?", (owner, report_id)
                ).fetchone()
        if row is None:
            return None
        return Report(
            id=row["id"],
            dataset_id=row["dataset_id"],
            created_at=row["created"],
            source=row["source"],
            analysis=Analysis.model_validate_json(row["analysis"]),
            advice=Advice.model_validate_json(row["advice"]),
        )

    def dataset(self, owner, dataset_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT payload FROM datasets WHERE owner=? AND id=?", (owner, dataset_id)
            ).fetchone()
        return Dataset.model_validate_json(row["payload"]) if row else None

    def delete_report(self, owner, report_id):
        with self.connect(write=True) as db:
            row = db.execute(
                "DELETE FROM reports WHERE owner=? AND id=? RETURNING dataset_id",
                (owner, report_id),
            ).fetchone()
            if row is None:
                return False
            db.execute(
                """DELETE FROM datasets WHERE owner=? AND id=? AND NOT EXISTS (
                           SELECT 1 FROM reports WHERE owner=? AND dataset_id=?)""",
                (owner, row["dataset_id"], owner, row["dataset_id"]),
            )
        return True

    def delete_all(self, owner):
        with self.connect(write=True) as db:
            db.execute("DELETE FROM users WHERE owner=?", (owner,))
