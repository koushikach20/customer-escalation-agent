"""Offline checks for container asset and enterprise database initialization."""

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.config import Settings
from domain.refunds import retrieval
from tools.container_startup import prepare_enterprise, prepare_retrieval


def test_enterprise_seed_is_reused_with_durable_records(tmp_path: Path) -> None:
    path = tmp_path / "enterprise" / "mock.db"
    prepare_enterprise(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE write_idempotency "
            "(key TEXT PRIMARY KEY, action TEXT NOT NULL, fingerprint TEXT NOT NULL, receipt TEXT NOT NULL)"
        )
        db.execute("INSERT INTO write_idempotency VALUES ('key', 'refund', 'hash', 'receipt')")
    prepare_enterprise(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT receipt FROM write_idempotency").fetchall() == [("receipt",)]


@pytest.mark.parametrize("invalid", ["corrupt", "schema", "sidecar"])
def test_enterprise_rejects_invalid_data_without_replacing_it(tmp_path: Path, invalid: str) -> None:
    path = tmp_path / "mock.db"
    artifact = path
    if invalid == "schema":
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE orders (wrong_column TEXT)")
    elif invalid == "corrupt":
        path.write_bytes(b"invalid SQLite bytes")
    else:
        artifact = path.with_suffix(".db-wal")
        artifact.write_bytes(b"existing WAL")
    before = artifact.read_bytes()
    with pytest.raises(RuntimeError, match="Cannot initialize enterprise database"):
        prepare_enterprise(path)
    assert artifact.read_bytes() == before
    assert path.exists() == (invalid != "sidecar")


def test_retrieval_builds_once_and_checks_existing_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(chroma_dir=tmp_path / "chroma")
    calls = []

    def build(config: Settings, _embedder: object) -> None:
        calls.append("build")
        config.chroma_dir.mkdir()
        (config.chroma_dir / "chroma.sqlite3").touch()

    def load(_config: Settings, _embedder: object) -> SimpleNamespace:
        calls.append("load")
        return SimpleNamespace(rank=lambda *_: SimpleNamespace(dense=["result"]))

    monkeypatch.setattr(retrieval, "build_index", build)
    monkeypatch.setattr(retrieval, "load_retriever", load)
    prepare_retrieval(settings)
    prepare_retrieval(settings)
    assert calls == ["build", "load", "load"]

    def incompatible(_config: Settings, _embedder: object) -> None:
        raise ValueError("incompatible collection")

    monkeypatch.setattr(retrieval, "load_retriever", incompatible)
    with pytest.raises(ValueError, match="incompatible collection"):
        prepare_retrieval(settings)
    assert calls.count("build") == 1
