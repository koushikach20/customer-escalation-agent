"""Exercise the mock HTTP API against a freshly seeded SQLite database."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from time import monotonic
from typing import Iterator

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from pydantic import BaseModel

from core.config import Settings
from domain.refunds.contracts import (
    EmailReceipt, GetPaymentsOut, GetRefundHistoryOut, Order, RefundReceipt, Shipment, TicketReceipt,
)
from domain.refunds.mock_backend import repository, run
from domain.refunds.mock_backend.api import create_app
from domain.refunds.mock_backend.seed import build

KEY = "test-mock-key"
HEADERS = {"X-API-Key": KEY}
REFUND = {"order_id": "4821", "amount": 100, "reason_code": "damaged"}


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Seed a database isolated from development data."""
    path = tmp_path / "mock.db"
    build(path)
    return path


@pytest.fixture
def client(db_path: Path) -> Iterator[TestClient]:
    """Create an authenticated in-process client."""
    settings = Settings(mock_backend_api_key=KEY, mock_backend_client_timeout=0.02)
    with TestClient(create_app(db_path, settings), headers=HEADERS) as test_client:
        yield test_client


@pytest.mark.parametrize("url, model, field, expected", [
    ("/orders/4821", Order, "order_id", "4821"),
    ("/shipments/4821", Shipment, "order_id", "4821"),
    ("/payments?order_id=3310", GetPaymentsOut, "payments", 2),
    ("/customers/C012/refunds", GetRefundHistoryOut, "refunds", 3),
    ("/customers/C001/refunds", GetRefundHistoryOut, "refunds", 0),
])
def test_reads(
    client: TestClient, url: str, model: type[BaseModel], field: str, expected: str | int,
) -> None:
    response = client.get(url)
    assert response.status_code == 200
    value = getattr(model.model_validate(response.json()), field)
    assert (len(value) if isinstance(value, list) else value) == expected


@pytest.mark.parametrize("url", [
    "/orders/9999", "/shipments/9999", "/payments?order_id=9999", "/customers/missing/refunds",
])
def test_unknown_ids(client: TestClient, url: str) -> None:
    response = client.get(url)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_auth(db_path: Path) -> None:
    with TestClient(create_app(db_path, Settings(mock_backend_api_key=KEY))) as client:
        assert client.get("/orders/4821").status_code == 401
        assert client.delete("/admin/faults", headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.post("/refunds", json=REFUND).status_code == 401
    with TestClient(create_app(db_path, Settings()), headers=HEADERS) as client:
        assert client.get("/orders/4821").status_code == 401


@pytest.mark.parametrize("table, body, model, status", [
    ("refunds", REFUND, RefundReceipt, "succeeded"),
    ("emails", {"customer_id": "C001", "subject": "Refund", "body": "Refund issued"},
     EmailReceipt, "queued"),
    ("tickets", {"request_id": "req-1", "summary": "Review", "reasons": ["legal_threat"],
                 "priority": "normal"}, TicketReceipt, "open"),
])
def test_writes_replay(
    client: TestClient, db_path: Path, table: str, body: dict, model: type[BaseModel], status: str,
) -> None:
    url = f"/{table}"
    assert client.post(url, json=body).status_code == 422
    headers = {"Idempotency-Key": "test-write"}
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: client.post(url, json=body, headers=headers), range(2)))
    first, replay = responses
    assert first.status_code == replay.status_code == 200
    assert first.json() == replay.json()
    assert model.model_validate(first.json()).status == status
    changed = {
        "refunds": {"reason_code": "duplicate_charge"},
        "emails": {"body": "Different body"},
        "tickets": {"summary": "Different request summary"},
    }
    with TestClient(create_app(db_path, Settings(mock_backend_api_key=KEY)), headers=HEADERS) as reopened:
        repeat = {**body, "amount": "100.00"} if table == "refunds" else body
        assert reopened.post(url, json=repeat, headers=headers).json() == first.json()
        conflict = reopened.post(url, json={**body, **changed[table]}, headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "conflict"
        assert reopened.post(url, json=body, headers=headers).json() == first.json()
    with closing(repository.connect(str(db_path))) as conn:
        rows = conn.execute(f"SELECT * FROM {table} WHERE idempotency_key=?", ("test-write",))
        assert len(rows.fetchall()) == 1


def test_idempotency_rejects_cross_action_and_legacy_replay(client: TestClient, db_path: Path) -> None:
    headers = {"Idempotency-Key": "legacy-candidate"}
    refund = client.post("/refunds", json=REFUND, headers=headers)
    assert refund.status_code == 200
    email = {"customer_id": "C001", "subject": "Refund", "body": "Approved"}
    assert client.post("/emails", json=email, headers=headers).status_code == 409
    with closing(repository.connect(str(db_path))) as conn, conn:
        conn.execute("DROP TABLE write_idempotency")
    result = client.post("/refunds", json=REFUND, headers=headers)
    assert result.status_code == 409
    assert "Legacy" in result.json()["message"]
    with closing(repository.connect(str(db_path))) as conn:
        refunds = conn.execute("SELECT count(*) FROM refunds WHERE idempotency_key=?", ("legacy-candidate",))
        assert refunds.fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM emails").fetchone()[0] == 0


def test_refund_balance(client: TestClient) -> None:
    def refund(order_id: str, amount: float, key: str) -> Response:
        return client.post(
            "/refunds", json={**REFUND, "order_id": order_id, "amount": amount},
            headers={"Idempotency-Key": key},
        )

    assert refund("9999", 1, "missing").status_code == 404
    assert refund("6101", 1, "historical").status_code == 400
    assert refund("4821", 2499.01, "over").json()["code"] == "invalid_input"
    assert refund("4821", 0.01, "partial").status_code == 200
    assert client.get("/payments?order_id=4821").json()["payments"][0]["status"] == "refunded"
    assert refund("4821", 2499, "over-after-partial").status_code == 400
    assert refund("4821", 2498.99, "remainder").status_code == 200
    assert refund("4821", 0.01, "exhausted").status_code == 400
    assert len(client.get("/customers/C001/refunds").json()["refunds"]) == 2
    assert refund("3310", 1799, "duplicate").status_code == 200
    payments = client.get("/payments?order_id=3310").json()["payments"]
    assert [payment["status"] for payment in payments] == ["refunded", "succeeded"]


def test_unknown_email_customer(client: TestClient) -> None:
    response = client.post(
        "/emails", json={"customer_id": "missing", "subject": "Refund", "body": "Refund issued"},
        headers={"Idempotency-Key": "test-email"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


@pytest.mark.parametrize("mode, status, code", [
    ("timeout", 504, "timeout"), ("unavailable", 503, "unavailable"), ("error500", 500, "internal"),
])
def test_counted_fault(client: TestClient, mode: str, status: int, code: str) -> None:
    response = client.post("/admin/faults", json={"target": "orders", "mode": mode, "count": 1})
    assert response.status_code == 204
    start = monotonic()
    response = client.get("/orders/4821")
    assert response.status_code == status
    assert response.json()["code"] == code
    if mode == "timeout":
        assert monotonic() - start > 0.02
    assert client.get("/orders/4821").status_code == 200


def test_environment_faults_and_clear(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(db_path.parent)
    monkeypatch.setenv("MOCK_BACKEND_API_KEY", KEY)
    monkeypatch.setenv("MOCK_BACKEND_FAULTS", """
    [{"target":"orders","mode":"unavailable"},{"target":"refunds","mode":"error500"}]
    """)
    with TestClient(create_app(db_path, Settings.from_env()), headers=HEADERS) as client:
        headers = {"Idempotency-Key": "test-fault"}
        assert client.post("/refunds", json=REFUND, headers=headers).status_code == 500
        assert client.get("/customers/C001/refunds").json()["refunds"] == []
        assert client.get("/orders/4821").status_code == 503
        assert client.post("/admin/faults", json={"target": "orders", "mode": "off"}).status_code == 204
        assert client.get("/orders/4821").status_code == 200
        assert client.delete("/admin/faults").status_code == 204
        assert client.post("/refunds", json=REFUND, headers=headers).status_code == 200


def test_runner_seeds_only_missing_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "data" / "mock.db"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MOCK_BACKEND_DB", str(path))
    monkeypatch.setenv("MOCK_BACKEND_API_KEY", KEY)
    monkeypatch.setenv("MOCK_BACKEND_FAULTS", "[]")

    def serve(app, *, host: str, port: int) -> None:
        assert host == "0.0.0.0"
        assert port == 8001
        with TestClient(app, headers=HEADERS) as client:
            assert client.get("/orders/4821").status_code == 200
            client.post("/refunds", json=REFUND, headers={"Idempotency-Key": "runner"})

    monkeypatch.setattr(run.uvicorn, "run", serve)
    run.main()
    first_contents = path.read_bytes()
    run.main()
    assert path.read_bytes() == first_contents
