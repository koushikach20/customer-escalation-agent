"""Prepare and probe the isolated Docker Compose services."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import Request, urlopen

from core.config import Settings

_SCHEMA = Path(__file__).resolve().parents[1] / "domain/refunds/mock_backend/schema.sql"


def _columns(connection: sqlite3.Connection, table: str) -> list[tuple[int, str, str, int, str | None, int]]:
    return connection.execute("SELECT * FROM pragma_table_info(?)", (table,)).fetchall()


def _validate_enterprise(path: Path) -> None:
    # Allow SQLite to recover a hot journal while refusing to create a missing file.
    with (
        closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True)) as actual,
        closing(sqlite3.connect(":memory:")) as expected,
    ):
        if actual.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        expected.executescript(_SCHEMA.read_text(encoding="utf-8"))
        tables = expected.execute("SELECT name FROM sqlite_master WHERE type='table'")
        for (table,) in tables:
            if _columns(actual, table) != _columns(expected, table):
                raise ValueError(f"Incompatible SQLite table: {table}")
        ledger = _columns(actual, "write_idempotency")
        if ledger and ledger != [
            (0, "key", "TEXT", 0, None, 1),
            (1, "action", "TEXT", 1, None, 0),
            (2, "fingerprint", "TEXT", 1, None, 0),
            (3, "receipt", "TEXT", 1, None, 0),
        ]:
            raise ValueError("Incompatible SQLite idempotency ledger")
        if actual.execute("SELECT 1 FROM orders LIMIT 1").fetchone() is None:
            raise ValueError("Enterprise database has no seed orders")


def prepare_enterprise(path: Path) -> None:
    """Validate existing enterprise data or publish a complete fresh seed atomically."""
    from domain.refunds.mock_backend.seed import build

    try:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            if any(path.with_name(path.name + suffix).exists()
                   for suffix in ("-wal", "-shm", "-journal")):
                raise ValueError("SQLite sidecars exist without their database")
            with TemporaryDirectory(dir=path.parent) as directory:
                staged = Path(directory) / path.name
                build(staged)
                _validate_enterprise(staged)
                try:
                    os.link(staged, path)
                except FileExistsError:
                    pass  # Another initializer published first.
        _validate_enterprise(path)
    except (sqlite3.Error, OSError, ValueError) as error:
        raise RuntimeError(f"Cannot initialize enterprise database at {path}: {error}") from error


def prepare_retrieval(settings: Settings) -> None:
    """Build a missing index, then validate it with the real cached embedding model."""
    from domain.refunds.retrieval import MiniLMEmbedder, build_index, load_retriever

    embedder = MiniLMEmbedder(settings.embedding_model)
    if not (settings.chroma_dir / "chroma.sqlite3").exists():
        build_index(settings, embedder)
    retriever = load_retriever(settings, embedder)
    if not retriever.rank("refund policy", 1).dense:
        raise RuntimeError("Prepared policy index returned no dense search results")
    print("Policy retrieval assets verified", flush=True)


def _enterprise_key(settings: Settings) -> str:
    key = settings.mock_backend_api_key
    if key is None or not key.get_secret_value().strip():
        raise ValueError("Set MOCK_BACKEND_API_KEY for the Compose deployment")
    return key.get_secret_value()


def _enterprise_health(settings: Settings) -> None:
    with closing(sqlite3.connect(
        f"{settings.mock_backend_db.resolve().as_uri()}?mode=ro", uri=True
    )) as connection:
        order = connection.execute("SELECT order_id FROM orders ORDER BY order_id LIMIT 1").fetchone()
    if order is None:
        raise RuntimeError("No enterprise orders available")
    request = Request(
        f"http://127.0.0.1:8001/orders/{quote(order[0], safe='')}",
        headers={"X-API-Key": _enterprise_key(settings)},
    )
    with urlopen(request, timeout=3) as response:
        response.read()


def main() -> None:
    """Run one Compose initialization, serving, or health command."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("enterprise", "enterprise-health", "retrieval"))
    mode = parser.parse_args().mode
    settings = Settings.from_env()
    if mode == "retrieval":
        prepare_retrieval(settings)
    elif mode == "enterprise-health":
        _enterprise_health(settings)
    else:
        import uvicorn

        from domain.refunds.mock_backend.api import create_app

        _enterprise_key(settings)
        prepare_enterprise(settings.mock_backend_db)
        uvicorn.run(create_app(settings.mock_backend_db, settings), host="0.0.0.0", port=8001, workers=1)


if __name__ == "__main__":
    main()
