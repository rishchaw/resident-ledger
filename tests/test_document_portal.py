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


def test_manager_inventory_and_named_scans(portal, monkeypatch):
    from ticketpilot import document_store as vault

    (_, _, mgr), (first, second, _) = portal
    library = BASE + "/manage/documents"

    def ask(question, **options):
        result = mgr.post(library + "/ask", headers=ADMIN, json={"question": question, **options})
        assert result.status_code == 200, result.text
        return result.json()

    def upload(unit, session, title):
        path = f"{library}/unit/{unit}/{session['tenant']['id']}/upload"
        result = mgr.post(path, headers={**ADMIN, "Content-Type": "image/jpeg", "X-Document-Name": title},
                          content=b"fictional image")
        assert result.status_code == 201, result.text
        return result.json()["id"]

    inventory = "What documents do I have?"
    assert "No documents" in ask(inventory)["answer"]
    photo = upload("1A", first, "____.jpg")
    lease = upload("1A", first, "May Lease.jpg")
    other = upload("1B", second, "May Lease.jpg")
    with monkeypatch.context() as m:
        m.setattr(vault, "read_chunks", lambda *args: pytest.fail("Inventory must not read content"))
        m.setattr(document_generation, "provider", lambda: pytest.fail("Inventory must not invoke a model"))
        for question in (inventory, "Ano ang mga dokumento ko?", "List all files", "How many scans do I have?"):
            catalog = ask(question, generate=True)
            assert catalog["mode"] == "inventory" and catalog["documents_checked"] == 0
            assert {d["id"] for d in catalog["documents"]} == {photo, lease, other}
            assert all(set(d) == {"id", "unit", "title", "uploaded_at", "status"} for d in catalog["documents"])
        assert [d["id"] for d in ask("List files for Unit 1B")["documents"]] == [other]
        assert not ask("List files for Unit 9Z")["sources"]
        assert ask("List files for former tenants")["documents_in_scope"] == 0
        ambiguous = ask("What is May Lease.jpg about?")
        assert {d["id"] for d in ambiguous["documents"]} == {lease, other}
        assert not ask("What is Missing May Lease.jpg about?")["sources"]
        assert not ask("What is ____.jpg about?", unit="1B")["sources"]
        assert not ask("Summarize this file", document_id=photo, status="moved_out")["sources"]

    summary = ask("What is ____.jpg about?")
    assert summary["mode"] == "overview" and summary["documents_checked"] == 1
    assert {s["id"] for s in summary["sources"]} == {photo}
    assert "15000" in str(summary["sources"]) and "[1]" in summary["answer"]
    assert ask("What is “MAY lease.jpeg” about?", unit="1B")["sources"][0]["id"] == other
    assert ask("Summarize this document", document_id=lease)["sources"][0]["id"] == lease
    assert ask("Magkano ang upa sa May Lease.jpg?", unit="1A")["sources"][0]["id"] == lease
    assert not ask("Does May Lease.jpg allow pets?", unit="1A")["sources"]
    assert mgr.post(library + "/ask", headers=ADMIN, json={**QUESTION, "document_id": "../"}).status_code == 422
    assert mgr.delete(f"{library}/unit/1A/file/{photo}", headers=ADMIN).status_code == 204
    assert photo not in str(ask(inventory))
    assert not ask("What is ____.jpg about?")["sources"]
    assert not ask("Summarize this file", document_id=photo)["sources"]


def test_manager_search_catalog_scope_and_recheck(monkeypatch):
    from ticketpilot import documents

    docs = [{"id": f"{i:032x}", "unit": "1A", "status": "active", "title": f"Unit 2B scan {i}.pdf",
             "uploaded_at": "2026-01-01", "search_terms": []} for i in range(20)]
    docs[-1]["status"] = "moved_out"
    monkeypatch.setattr(documents.tenant_auth, "_registry", lambda: [{"unit": "1A"}])
    monkeypatch.setattr(documents.vault, "list_documents", lambda *a, **kw: list(docs))
    monkeypatch.setattr(documents.vault, "read_chunks", lambda *a: [{"page": 2, "text": TEXT}])
    assert len(documents.ask({"question": "List documents"})["documents"]) == 20
    assert len(documents.ask({"question": "List documents for current tenants"})["documents"]) == 19
    named = {"question": "What is Unit 2B scan 19.pdf about?", "unit": "1A"}
    result = documents.ask(named)
    assert result["sources"][0]["id"] == docs[-1]["id"]
    assert result["sources"][0]["status"] == "moved_out"
    assert result["sources"][0]["page"] == 2
    assert not documents.ask({**named, "status": "active"})["sources"]

    def remove_during_generation(question, answer):
        assert ".pdf" not in question
        docs.pop()
        return answer

    monkeypatch.setattr(document_generation, "provider", lambda: "fictional")
    monkeypatch.setattr(document_generation, "summarize", remove_during_generation)
    monkeypatch.setattr(documents.tenant_auth, "_counter", lambda *a, **kw: None)
    with pytest.raises(documents.HTTPException) as conflict:
        documents.ask({**named, "generate": True})
    assert conflict.value.status_code == 409


@pytest.mark.parametrize("question,expected", [
    ("Who is the tenant of Unit 1A?", "Alex Sample"),
    ("When does the lease expire?", "December"),
    ("Magkano ang upa?", "9,000"),
    ("What is the lease commencement date?", "January"),
    ("What is the depoist?", "18,000"),
])
def test_clause_synonyms(question, expected):
    text = ("LESSEE: Alex Sample. The term shall commence 1 January 2026 and continue until 31 December 2026. "
            "The monthly rental is PHP 9,000.00. Security deposit is PHP 18,000.00.")
    record = {"id": "sample", "unit": "1A", "status": "active", "title": "Fictional lease.pdf",
              "pages": [{"page": 1, "text": text}]}
    assert expected in document_rag.answer_question(question, [record])["answer"]
