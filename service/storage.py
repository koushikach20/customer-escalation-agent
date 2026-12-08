"""Durable service records and cross-process serialization for checkpoint transitions."""

import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from pathlib import Path
from time import monotonic

from domain.refunds.contracts import ResolveRequest


LOCK_TIMEOUT_SECONDS = 5.0


class WorkflowBusy(Exception):
    """A cooperating workflow still holds the SQLite writer lock."""


class RequestStore:
    """Store request inputs and write-once approval decisions beside checkpoints."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock_path = path.with_name(f"{path.name}.lock.db")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS service_requests (
                    request_id TEXT PRIMARY KEY, request TEXT NOT NULL, decision TEXT
                )
            """)

    @asynccontextmanager
    async def serialized(self) -> AsyncIterator[None]:
        """Hold a SQLite writer lock until the checkpoint transition settles."""
        deadline = monotonic() + LOCK_TIMEOUT_SECONDS
        with closing(sqlite3.connect(self.lock_path, timeout=0)) as lock:
            while True:
                try:
                    lock.execute("BEGIN IMMEDIATE")
                    break
                except sqlite3.OperationalError as exc:
                    # Python 3.10 does not expose SQLite result codes.
                    if str(exc) != "database is locked":
                        raise
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise WorkflowBusy("Workflow lock acquisition timed out") from exc
                    await asyncio.sleep(min(0.025, remaining))
                    if monotonic() >= deadline:
                        raise WorkflowBusy("Workflow lock acquisition timed out") from exc
            yield

    def submit(self, request: ResolveRequest) -> None:
        """Reserve a request ID before running the graph."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO service_requests(request_id, request) VALUES (?, ?)",
                       (request.request_id, request.model_dump_json()))

    def read(self, request_id: str) -> ResolveRequest | None:
        """Read the original request for creation or recovery."""
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT request FROM service_requests WHERE request_id=?", (request_id,)).fetchone()
            return ResolveRequest.model_validate_json(row[0]) if row else None

    def ids(self) -> list[str]:
        """Return registered thread IDs in submission order."""
        with closing(sqlite3.connect(self.path)) as db:
            return [row[0] for row in db.execute("SELECT request_id FROM service_requests ORDER BY rowid")]

    def decision(self, request_id: str) -> dict[str, str] | None:
        """Read the accepted decision or expiry record."""
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT decision FROM service_requests WHERE request_id=?", (request_id,)).fetchone()
            return json.loads(row[0]) if row and row[0] else None

    def accept(self, request_id: str, payload: dict[str, str]) -> None:
        """Commit one irreversible decision before the graph can dispatch writes."""
        with closing(sqlite3.connect(self.path)) as db, db:
            result = db.execute("UPDATE service_requests SET decision=? WHERE request_id=? AND decision IS NULL",
                                (json.dumps(payload), request_id))
            if result.rowcount != 1:
                raise RuntimeError("Approval decision was already recorded")
