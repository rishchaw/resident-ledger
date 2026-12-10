"""HTTP acceptance against fictional accounts, isolated local storage and a private fake OCR scan."""
from datetime import date
import pytest
from fastapi.testclient import TestClient
from ticketpilot.api import app
from ticketpilot import storage, tenant_accounts, document_rag, document_generation

BASE = "/api/apartments"
ADMIN = {"X-Admin-Token": "fictional-test-manager"}
SCAN = {"Content-Type": "image/png", "X-Document-Name": "Example lease.png"}
UNITS = ["1A", "1B", "2A", "2B", "2C", "3A", "3B", "3C"]
TEXT = "The lease expires on September 30, 2028. Monthly rent is 15000 pesos."
QUESTION = {"question": "When does the lease expire?", "unit": "1A"}


@pytest.fixture
def portal(tmp_path, monkeypatch):
    path = tmp_path / "fictional.db"
    for key, value in {"STORAGE_MODE": "sqlite", "SQLITE_PATH": str(path), "ADMIN_TOKEN": ADMIN["X-Admin-Token"],
                       "APARTMENT_UNITS": ",".join(UNITS), "TENANT_COOKIE_SECURE": "true"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(storage, "PATH", path)
    monkeypatch.delenv("DOCUMENT_RAG_MODEL", raising=False)
    monkeypatch.setattr(document_rag, "extract_pages", lambda raw, mime: [{"page": 1, "text": TEXT}])
    inventory = tenant_accounts.new_inventory(UNITS)
    tenant_accounts.apply_inventory(inventory)
    clients = [TestClient(app, base_url="https://testserver") for _ in range(3)]
    sessions = []
    for account, browser in zip(inventory["accounts"], clients):
        result = browser.post("/api/tenant/login", json={"username": account["username"], "password": account["password"]},
                              headers={"X-TicketPilot-Login": "1"})
        assert result.status_code == 200
        sessions.append(result.json())
    yield clients, sessions
    for browser in clients:
        browser.close()


def test_owner_isolation_search_delete_and_moveout(portal):
    (tenant, neighbor, mgr), (session, _, _) = portal
    mine = BASE + "/documents"
    library = BASE + "/manage/documents"
    resident = session["tenant"]["id"]
    csrf = {"X-CSRF-Token": session["csrf_token"]}
    assert tenant.post(mine, content=b"fixture", headers=SCAN).status_code == 403
    assert tenant.post(library + "/ask", json=QUESTION).status_code == 401
    item = tenant.post(mine, content=b"fictional scan", headers={**SCAN, **csrf})
    assert item.status_code == 201, item.text
    doc = item.json()["id"]
    assert neighbor.get(mine + "/" + doc).status_code == 404
    assert doc not in neighbor.get(mine).text
    own = tenant.get(mine + "/" + doc)
    assert own.content == b"fictional scan"
    assert own.headers["cache-control"] == "no-store"
    assert own.headers["content-disposition"].startswith("attachment;")
    unit = library + "/unit/1A"
    assert mgr.get(unit, headers=ADMIN).json()["registered_id"] == resident
    upload = unit + "/" + resident + "/upload"
    manager_item = mgr.post(upload, headers={**ADMIN, **SCAN}, content=b"fictional manager copy")
    assert manager_item.status_code == 201, manager_item.text
    private_id = manager_item.json()["id"]
    assert tenant.get(mine + "/" + private_id).status_code == 404
    shared_id = mgr.post(upload, headers={**ADMIN, **SCAN, "X-Share-With-Tenant": "true"}, content=b"shared copy").json()["id"]
    assert tenant.get(mine + "/" + shared_id).content == b"shared copy"
    assert tenant.delete(mine + "/" + shared_id, headers=csrf).status_code in (403, 404)
    answer = mgr.post(library + "/ask", headers=ADMIN, json=QUESTION)
    assert answer.status_code == 200, answer.text
    assert answer.json()["sources"] and "2028" in str(answer.json()["sources"])
    assert tenant.delete(mine + "/" + doc, headers=csrf).status_code == 204
    assert mgr.get(unit + "/file/" + doc, headers=ADMIN).status_code == 404
    formerly = mgr.post(unit + "/" + resident + "/move-out", headers=ADMIN, json={"moved_out_on": date.today().isoformat()})
    assert formerly.status_code == 200, formerly.text
    assert tenant.get(mine).status_code == 401
    response = mgr.post(library + "/ask", headers=ADMIN, json={**QUESTION, "status": "moved_out"}).json()
    assert response["sources"] and all(src["status"] == "moved_out" and src["id"] != doc for src in response["sources"])
    assert mgr.get(unit + "/file/" + shared_id, headers=ADMIN).content == b"shared copy"
    for remaining in [private_id, shared_id]:
        assert mgr.delete(unit + "/file/" + remaining, headers=ADMIN).status_code == 204
    assert mgr.post(library + "/ask", headers=ADMIN, json=QUESTION).json()["sources"] == []


def test_manager_can_archive_a_temporarily_disabled_occupant(portal):
    from ticketpilot import tenant_auth_store

    (_, _, mgr), (session, _, _) = portal
    resident = session["tenant"]["id"]
    user = tenant_auth_store.get("user:unit-1a")
    tenant_auth_store.put_if_version(user["id"], {**user, "active": False}, user["version"])
    unit = BASE + "/manage/documents/unit/1A"
    data = mgr.get(unit, headers=ADMIN).json()
    assert data["login_active"] is False and data["may_archive"] is True
    from ticketpilot.documents import MANILA
    from datetime import datetime
    move = mgr.post(unit + "/" + resident + "/move-out", headers=ADMIN,
                    json={"moved_out_on": datetime.now(MANILA).date().isoformat()})
    assert move.status_code == 200
    assert mgr.get(unit, headers=ADMIN).json()["may_archive"] is False


def test_bounds_and_auth_before_parsing(portal):
    (tenant, _, mgr), (session, _, _) = portal
    anonymous = TestClient(app)
    assert anonymous.post(BASE + "/documents", content=b"x").status_code == 401
    assert anonymous.get(BASE + "/manage/documents").status_code == 401
    assert tenant.post(BASE + "/documents", content=b"x", headers={**SCAN, "X-CSRF-Token": session["csrf_token"],
                       "Content-Length": "9000000"}).status_code == 413
    bad = mgr.post(BASE + "/manage/documents/ask", content=b"{private body", headers={**ADMIN, "Content-Type": "application/json"})
    assert bad.status_code == 422 and "private body" not in bad.text


def test_provider_synthesis_is_scoped_and_requires_valid_citations(monkeypatch):
    monkeypatch.setenv("DOCUMENT_RAG_MODEL", "amazon.fictional-v1:0")
    monkeypatch.setenv("STORAGE_MODE", "dynamodb")
    item = {"mode": "extractive", "answer": "Example", "sources": [
        {"id": "hidden-storage-id", "title": "private-name.pdf", "status": "moved_out", "unit": "1A", "quote": "Lease ended in May."}]}
    def generate(name, model, payload):
        assert name == "Amazon Bedrock" and "private-name" not in payload and "hidden-storage-id" not in payload
        return "The former tenant's lease ended in May [1]."
    monkeypatch.setattr(document_generation, "invoke", generate)
    assert document_generation.summarize("When?", item)["mode"] == "generated"
    monkeypatch.setattr(document_generation, "invoke", lambda *args: "Unsupported [7]")
    assert document_generation.summarize("When?", item)["mode"] == "extractive"
