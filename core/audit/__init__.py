"""Append-only SQLite storage for generic audit events."""

from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from sqlite3 import Error, connect

from core.contracts import AuditEvent


class AuditUnavailable(Exception):
    """The required durable audit operation could not be completed."""


def _safe_json(event: AuditEvent) -> str:
    # Old checkpoints can still contain these free-text fields.
    payload = {name: value for name, value in event.payload.items() if name not in {"comment", "unsupported_claims"}}
    return event.model_copy(update={"payload": payload}).model_dump_json()


class AuditStore:
    """Persist audit contracts in insertion order with event-ID deduplication."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS audit_events (
                    position INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                    request_id TEXT NOT NULL, event TEXT NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS audit_request ON audit_events(request_id, position)")

    def append(self, events: Iterable[AuditEvent]) -> None:
        """Append new events in the order supplied."""
        try:
            with closing(connect(self.path)) as db, db:
                db.executemany(
                    "INSERT INTO audit_events(event_id, request_id, event) VALUES (?, ?, ?) "
                    "ON CONFLICT(event_id) DO NOTHING",
                    ((event.event_id, event.request_id, _safe_json(event)) for event in events),
                )
        except Error as exc:
            raise AuditUnavailable("Audit events could not be persisted") from exc

    def read(self, request_id: str) -> list[AuditEvent]:
        """Return the request's persisted events in insertion order."""
        try:
            with closing(connect(self.path)) as db:
                rows = db.execute(
                    "SELECT event FROM audit_events WHERE request_id=? ORDER BY position", (request_id,),
                )
                return [AuditEvent.model_validate_json(event) for (event,) in rows]
        except Error as exc:
            raise AuditUnavailable("Audit events could not be read") from exc
