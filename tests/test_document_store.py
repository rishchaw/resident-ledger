from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace

import boto3
from moto import mock_aws
import pytest

from ticketpilot import document_objects as obj, document_store as vault, storage

FIRST = "fictional-first-tenant"
NEXT = "fictional-replacement-two"


@pytest.fixture(params=["sqlite", "s3", "gcs"])
def backend(request, monkeypatch, tmp_path):
    obj._objects.cache_clear()
    monkeypatch.setattr(storage, "PATH", tmp_path / "private.db")
    if request.param == "sqlite":
        monkeypatch.setenv("STORAGE_MODE", "sqlite")
        yield obj.backend()
    elif request.param == "s3":
        monkeypatch.setenv("STORAGE_MODE", "dynamodb")
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        monkeypatch.setenv("DOCUMENT_BUCKET", "fictional-private-document-test")
        with mock_aws():
            boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="fictional-private-document-test")
            yield obj.backend()
    else:
        # Exercise the GCS generation-checked adapter with no cloud access or credentials.
        from google.api_core.exceptions import NotFound, PreconditionFailed
        values = {}
        class Blob:
            def __init__(self, key):
                self.name = key
            def reload(self, **kwargs):
                if self.name not in values:
                    raise NotFound("absent")
                _, self.generation, self.updated = values[self.name]
            def upload_from_string(self, data, *, if_generation_match, **kwargs):
                previous = values.get(self.name, (None, 0, None))
                if previous[1] != if_generation_match:
                    raise PreconditionFailed("changed")
                values[self.name] = (data, previous[1] + 1, vault._now())
            def download_as_bytes(self, *, if_generation_match, **kwargs):
                self.reload()
                if self.generation != if_generation_match:
                    raise PreconditionFailed("changed")
                return values[self.name][0]
            def delete(self, **kwargs):
                if self.name not in values:
                    raise NotFound("absent")
                del values[self.name]
        def inventory(prefix):
            result = []
            for name, (_, _, updated) in values.items():
                if name.startswith(prefix):
                    result.append(SimpleNamespace(name=name, updated=updated))
            return result
        objects = obj.GCSObjects.__new__(obj.GCSObjects)
        objects.bucket = SimpleNamespace(blob=Blob, list_blobs=inventory)
        monkeypatch.setattr(obj, "backend", lambda: objects)
        yield objects
    obj._objects.cache_clear()


def scan(occupant=FIRST, role="tenant", shared=False):
    return vault.upload("1A", occupant, filename="Fictional lease.pdf", content_type="application/pdf",
                        content=b"fictional sample", chunks=[{"page": 1, "text": "synthetic due in seven days"}],
                        uploaded_by=role, shared_with_tenant=shared)


def test_visibility_delete_and_archive(backend):
    vault.current("1A", FIRST)
    own = scan()["id"]
    private = scan(role="manager")["id"]
    shared = scan(role="manager", shared=True)["id"]
    assert {d["id"] for d in vault.list_documents("1A", tenant_id=FIRST)} == {own, shared}
    assert vault.list_documents("1A", tenant_id=NEXT) == []
    assert "search_terms" not in vault.list_documents("1A", tenant_id=FIRST, include_search_terms=True)[0]
    assert "synthetic" in vault.list_documents("1A", include_search_terms=True)[0]["search_terms"]
    assert vault.read_chunks("1A", own) == [{"page": 1, "text": "synthetic due in seven days"}]
    for unit, tenant, file_id in [("1A", NEXT, own), ("1A", FIRST, private), ("3C", FIRST, own)]:
        with pytest.raises(vault.Missing):
            vault.read_document(unit, file_id, tenant_id=tenant)
    with pytest.raises(vault.Missing):
        vault.remove_document("1A", shared, tenant_id=FIRST)
    vault.remove_document("1A", own, tenant_id=FIRST)
    with pytest.raises(vault.Missing):
        vault.read_chunks("1A", own)
    moved = vault._now().date()
    vault.move_out("1A", FIRST, moved)
    assert vault.list_documents("1A", tenant_id=FIRST) == []
    assert vault.read_document("1A", private)[0]["moved_out_on"] == moved.isoformat()
    assert all(row["status"] == "moved_out" for row in vault.list_documents("1A"))
    vault.current("1A", NEXT)
    assert vault.list_documents("1A", tenant_id=NEXT) == []
    with pytest.raises(vault.Missing):
        vault.current("1A", FIRST)
    with pytest.raises(vault.Missing):
        scan(FIRST)
    assert vault.read_document("1A", scan(NEXT)["id"], tenant_id=NEXT)[1] == b"fictional sample"


def test_expiry_is_enforced_prior_to_schedule_and_physical_purge(backend, monkeypatch):
    instant = vault._now()
    vault.current("1A", FIRST)
    old = scan()["id"]
    vault.move_out("1A", FIRST, instant.date())
    vault.current("1A", NEXT)
    active = scan(NEXT)["id"]
    monkeypatch.setattr(vault, "_now", lambda: instant + timedelta(days=364))
    with pytest.raises(vault.Missing):
        vault.read_chunks("1A", old)
    assert [d["id"] for d in vault.list_documents("1A")] == [active]
    assert vault.purge() == {"documents_purged": 1}
    assert vault.purge() == {"documents_purged": 0}
    assert not any(old in key for key, _ in backend.keys("files/"))
    assert all(row["occupancy_id"] != FIRST for row in vault.list_occupancies("1A"))
    with pytest.raises(vault.Missing):
        vault.current("1A", FIRST)


def test_storage_cas_prevents_lost_update(backend):
    with pytest.raises(obj.Absent):
        backend.get("catalog/test")
    backend.put("catalog/test", b"first")
    _, revision = backend.get("catalog/test")
    backend.put("catalog/test", b"second", revision)
    with pytest.raises(obj.Precondition):
        backend.put("catalog/test", b"third", revision)
    with pytest.raises(obj.Precondition):
        backend.put("catalog/test", b"third")
    assert backend.get("catalog/test")[0] == b"second"


def test_partial_delete_hides_data_and_sweeper_retries(backend, monkeypatch):
    vault.current("1A", FIRST)
    doc = scan()
    delete = backend.delete
    monkeypatch.setattr(backend, "delete", lambda key: (_ for _ in ()).throw(OSError("fictional failure")))
    with pytest.raises(vault.Unavailable):
        vault.remove_document("1A", doc["id"])
    assert vault.list_documents("1A", include_search_terms=True) == []
    with pytest.raises(vault.Missing):
        vault.read_chunks("1A", doc["id"])
    monkeypatch.setattr(backend, "delete", delete)
    assert vault.purge()["documents_purged"] == 1


def test_partial_upload_is_unsearchable_and_reconciled(backend, monkeypatch):
    instant = vault._now()
    vault.current("1A", FIRST)
    put = backend.put
    def fail_pages(key, data, previous=None):
        if key.endswith("/pages"):
            raise OSError("fictional failure")
        put(key, data, previous)
    monkeypatch.setattr(backend, "put", fail_pages)
    with pytest.raises(vault.Unavailable):
        scan()
    assert vault.list_documents("1A") == []
    assert len(backend.keys("files/")) == 1
    monkeypatch.setattr(backend, "put", put)
    monkeypatch.setattr(vault, "_now", lambda: instant + timedelta(hours=2))
    assert vault.purge()["documents_purged"] == 1
    assert backend.keys("files/") == []


def test_unopened_backdated_lease_can_be_closed_and_never_resurrected(backend):
    vault.move_out("1A", FIRST, vault._now().date() - timedelta(days=400))
    assert vault.list_occupancies("1A") == []
    with pytest.raises(vault.Missing):
        vault.current("1A", FIRST)
    vault.current("1A", NEXT)


def test_distinct_database_and_encrypted_content(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_MODE", "sqlite")
    monkeypatch.setattr(storage, "PATH", tmp_path / "first.db")
    vault.current("1A", FIRST)
    scan()
    with closing(obj.backend().connect()) as conn:
        for (data,) in conn.execute("SELECT ciphertext FROM objects"):
            assert b"fictional" not in data and b"synthetic" not in data
    monkeypatch.setattr(storage, "PATH", tmp_path / "second.db")
    assert vault.list_documents("1A") == []
    vault.current("1A", NEXT)
    with ThreadPoolExecutor(max_workers=2) as threads:
        items = list(threads.map(lambda _: scan(NEXT), range(2)))
    assert {i["id"] for i in items} == {i["id"] for i in vault.list_documents("1A")}
