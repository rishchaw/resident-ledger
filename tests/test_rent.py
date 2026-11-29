"""Exercise the private ledger and the reminder claim protocol in isolation."""
from datetime import date
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from ticketpilot import firestore_store, rent, storage
from ticketpilot.api import app

RENT = "/api/apartments/manage/rent"
MANAGER = {"X-Admin-Token": "fictional-manager-access"}
LEASE = {
    "unit": "1A",
    "monthly_centavos": 850_000,
    "start_date": "2026-01-15",
    "end_date": "2026-04-30",
    "first_due_date": "2026-01-31",
}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_TOKEN", MANAGER["X-Admin-Token"])
    monkeypatch.setenv("APARTMENT_UNITS", "1A,1B,2A,2B,2C,3A,3B,3C")
    monkeypatch.setenv("STORAGE_MODE", "sqlite")
    monkeypatch.setattr(storage, "PATH", tmp_path / "rent.db")
    monkeypatch.setattr(rent, "today", lambda: date(2026, 2, 28))
    return TestClient(app)


def create(client, **terms):
    response = client.post(RENT, headers=MANAGER, json={**LEASE, **terms})
    assert response.status_code == 201, response.json()
    return response.json()


def test_manager_only_and_rent_absent_from_other_queues(client):
    for method, path, body in [
        ("GET", RENT, None),
        ("POST", RENT, LEASE),
        ("GET", RENT + "/reminders", None),
    ]:
        assert client.request(method, path, json=body).status_code == 401
    result = create(client)
    lease = result["lease"]
    path = RENT + "/" + lease["id"]
    assert client.get(path).status_code == 401
    assert client.get(path, headers=MANAGER).headers["Cache-Control"] == "no-store"
    queue = client.get("/api/apartments/manage/concerns", headers=MANAGER)
    assert queue.status_code == 200
    assert str(lease["monthly_centavos"]) not in queue.text
    assert client.get("/api/tickets", headers=MANAGER).json()["items"] == []
    assert firestore_store._apartment_collection("rent_example") == firestore_store.RENT_COLLECTION
    assert firestore_store._apartment_collection("apt_example") != firestore_store.RENT_COLLECTION


def test_per_unit_rates_month_end_and_nonoverlapping_renewal(client):
    result = create(client)
    assert [(r["due_date"], r["status"]) for r in result["timeline"]] == [
        ("2026-01-31", "overdue"),
        ("2026-02-28", "due_today"),
        ("2026-03-31", "scheduled"),
        ("2026-04-30", "scheduled"),
    ]
    assert client.post(RENT, headers=MANAGER, json=LEASE).status_code == 409
    assert client.post(RENT, headers=MANAGER, json={**LEASE, "unit": "9Z"}).status_code == 404
    assert client.post(RENT, headers=MANAGER, json={**LEASE, "first_due_date": "2026-01-01"}).status_code == 422
    assert client.post(RENT, headers=MANAGER, json={**LEASE, "monthly_centavos": 150.5}).status_code == 422
    create(client, unit="1B", monthly_centavos=900_000)
    create(client, start_date="2026-05-01", first_due_date="2026-05-31", end_date="2026-08-31",
           monthly_centavos=950_000)
    result = client.get(RENT, headers=MANAGER).json()
    assert len(result["units"]) == 8
    assert [(lease["unit"], lease["monthly_centavos"]) for lease in result["leases"]] == [
        ("1A", 950_000), ("1A", 850_000), ("1B", 900_000),
    ]


def test_payment_versions_partial_and_repeat_submission(client):
    lease = create(client)["lease"]
    path = RENT + "/" + lease["id"]
    payment = {
        "due_date": "2026-02-28",
        "paid_on": "2026-02-27",
        "amount_centavos": 400_000,
        "expected_version": lease["version"],
        "payment_id": str(uuid4()),
    }
    assert client.post(path + "/payments", json=payment).status_code == 401
    first = client.post(path + "/payments", headers=MANAGER, json=payment)
    assert first.status_code == 201
    detail = first.json()
    assert detail["timeline"][1]["paid_centavos"] == 400_000
    assert detail["timeline"][1]["status"] == "due_today"
    assert client.post(path + "/payments", headers=MANAGER, json=payment).json() == detail
    next_payment = {**payment, "payment_id": str(uuid4()), "amount_centavos": 450_000}
    assert client.post(path + "/payments", headers=MANAGER, json=next_payment).status_code == 409
    next_payment["expected_version"] = detail["lease"]["version"]
    assert client.post(path + "/payments", headers=MANAGER,
                       json={**next_payment, "amount_centavos": 450_001}).status_code == 422
    assert client.post(path + "/payments", headers=MANAGER,
                       json={**next_payment, "paid_on": "2026-03-01"}).status_code == 422
    last = client.post(path + "/payments", headers=MANAGER, json=next_payment).json()
    assert last["timeline"][1]["status"] == "paid"
    assert len(last["timeline"][1]["payments"]) == 2
    fetched = client.get(path, headers=MANAGER).json()
    assert fetched == last
    terms = {k: value for k, value in LEASE.items() if k != "unit"}
    terms["expected_version"] = last["lease"]["version"]
    assert client.patch(path, headers=MANAGER, json={**terms, "monthly_centavos": 900_000}).status_code == 409
    assert client.patch(path, headers=MANAGER, json={**terms, "end_date": "2026-05-31"}).status_code == 200


def test_reminder_claims_dedupe_and_paid_rent_removed(client):
    lease = create(client, start_date="2026-01-31", end_date="2026-03-30")["lease"]
    create(client, unit="1B", start_date="2026-03-07", first_due_date="2026-03-10")
    payload = client.get(RENT + "/reminders", headers=MANAGER).json()
    assert {(r["unit"], r["kind"]) for r in payload["reminders"]} == {
        ("1A", "rent_overdue"), ("1A", "rent_due"), ("1A", "lease_end"), ("1B", "lease_start"),
    }
    assert all(set(item) == {"key", "unit", "kind", "due_date"} for item in payload["reminders"])
    claim = {"date": payload["date"], "keys": [r["key"] for r in payload["reminders"]]}
    assert client.post(RENT + "/reminders/claim", json=claim).status_code == 401
    assert client.post(RENT + "/reminders/claim", headers=MANAGER,
                       json={**claim, "keys": claim["keys"][:-1]}).status_code == 409
    first = client.post(RENT + "/reminders/claim", headers=MANAGER, json=claim).json()
    assert first["claimed"] is True
    assert client.post(RENT + "/reminders/claim", headers=MANAGER, json=claim).json() == {"claimed": False}
    finish = {"date": claim["date"], "sent": False, "claim_token": first["claim_token"]}
    assert client.post(RENT + "/reminders/finish", headers=MANAGER,
                       json={**finish, "claim_token": "x" * 43}).status_code == 409
    assert client.post(RENT + "/reminders/finish", headers=MANAGER, json=finish).status_code == 200
    latest = client.post(RENT + "/reminders/claim", headers=MANAGER, json=claim).json()
    assert latest["claimed"] and latest["claim_token"] != first["claim_token"]
    assert client.post(RENT + "/reminders/finish", headers=MANAGER, json={
        **finish, "sent": True, "claim_token": latest["claim_token"],
    }).status_code == 200
    assert client.post(RENT + "/reminders/claim", headers=MANAGER, json=claim).json() == {"claimed": False}
    assert client.post(RENT + "/" + lease["id"] + "/payments", headers=MANAGER, json={
        "due_date": "2026-02-28", "paid_on": "2026-02-28", "amount_centavos": 850_000,
        "payment_id": str(uuid4()), "expected_version": lease["version"],
    }).status_code == 201
    remaining = client.get(RENT + "/reminders", headers=MANAGER).json()["reminders"]
    assert all(row["kind"] != "rent_due" for row in remaining)
