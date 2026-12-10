"""Per-occupancy private vault. The manifest is the authorization and search index."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from hashlib import sha256
import json
import re
from uuid import uuid4

from ticketpilot import document_objects as objects

MANILA = timezone(timedelta(hours=8))
MAX_DOCUMENTS = 48
MAX_UPLOAD = 3 * 1024 * 1024
MAX_OCR = 40000
TYPES = {"application/pdf", "image/png", "image/jpeg"}


class Missing(Exception):
    """Document/tenancy is absent or outside the caller's visibility."""


class Conflict(Exception):
    """Stale tenancy or frequent concurrent writes."""


class Invalid(Exception):
    """Invalid request or capacity limit."""


class Unavailable(Exception):
    """Private storage could not complete the operation."""


def operation(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (Missing, Invalid, Conflict, Unavailable):
            raise
        except Exception:
            raise Unavailable("Private document storage unavailable") from None
    return run


def _now():
    return datetime.now(MANILA)


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _key(unit):
    if not isinstance(unit, str) or not unit.strip() or len(unit) > 40:
        raise Invalid("Invalid unit.")
    return "catalog/" + sha256(unit.encode()).hexdigest()


def _manifest(key):
    try:
        data, revision = objects.backend().get(key)
    except objects.Absent:
        return {"occupancies": {}, "documents": {}, "retired": [], "revision": 0}, None
    return json.loads(data), revision


def _change(key, mutate):
    for _ in range(8):
        state, previous = _manifest(key)
        if not mutate(state):
            return
        # Always advance even when a later operation returns the manifest to earlier values (S3 ETag ABA).
        state["revision"] += 1
        try:
            objects.backend().put(key, _dump(state), previous)
            return
        except objects.Precondition:
            continue
    raise Conflict("Document records changed repeatedly.")


def _token(tenant_id):
    if not isinstance(tenant_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", tenant_id):
        raise Missing
    return sha256(tenant_id.encode()).hexdigest()


def _expires(moved):
    # Purge one day early to allow daily retries before the one-year maximum.
    return date.fromisoformat(moved) + timedelta(days=364)


def _expired(occ):
    return bool(occ["moved_out_on"] and _now().date() >= _expires(occ["moved_out_on"]))


def _occupancy(unit, tenant_id, info):
    moved = info["moved_out_on"]
    return {"unit": unit, "occupancy_id": tenant_id, "status": "moved_out" if moved else "active",
            "tenant_status": "moved_out" if moved else "current", "moved_out_on": moved,
            "retain_until": _expires(moved).isoformat() if moved else None}


@operation
def current(unit, tenant_id):
    token = _token(tenant_id)
    def start(state):
        existing = state["occupancies"].get(tenant_id)
        if existing and not existing["moved_out_on"]:
            return False
        if token in state["retired"] or existing:
            raise Missing
        if any(not item["moved_out_on"] for item in state["occupancies"].values()):
            raise Conflict("This unit has an active tenancy.")
        state["occupancies"][tenant_id] = {"moved_out_on": None}
        return True
    _change(_key(unit), start)
    return tenant_id


begin_tenancy = current


@operation
def list_occupancies(unit):
    state, _ = _manifest(_key(unit))
    return [_occupancy(unit, i, info) for i, info in state["occupancies"].items() if not _expired(info)]


@operation
def move_out(unit, occupancy_id, moved_out_on):
    token = _token(occupancy_id)
    if type(moved_out_on) is not date or moved_out_on > _now().date():
        raise Invalid("Choose a past or present move-out date.")
    key = _key(unit)
    def close(state):
        info = state["occupancies"].get(occupancy_id)
        if info is None and token in state["retired"]:
            return False
        if info is None:
            # Caller verified the manager-selected slot against the auth registry.
            if any(not row["moved_out_on"] for row in state["occupancies"].values()):
                raise Conflict("This unit has a different active tenancy.")
            info = {"moved_out_on": None}
            state["occupancies"][occupancy_id] = info
        if info["moved_out_on"] == moved_out_on.isoformat():
            return False
        if info["moved_out_on"]:
            raise Conflict("The move-out date has already been recorded.")
        info["moved_out_on"] = moved_out_on.isoformat()
        state["retired"].append(token)
        return True
    _change(key, close)
    if _now().date() >= _expires(moved_out_on.isoformat()):
        _sweep(key)


def _visible(state, doc, tenant_id):
    info = state["occupancies"].get(doc["occupancy_id"])
    if not info or _expired(info) or doc["phase"] != "ready":
        return False
    return tenant_id is None or (doc["occupancy_id"] == tenant_id and not info["moved_out_on"]
                                 and doc["shared_with_tenant"])


def _present(unit, state, doc, terms=False):
    info = _occupancy(unit, doc["occupancy_id"], state["occupancies"][doc["occupancy_id"]])
    return {**info, **{k: v for k, v in doc.items() if k not in {"phase", "search_terms"}},
            **({"search_terms": doc["search_terms"]} if terms else {})}


@operation
def list_documents(unit, *, tenant_id=None, include_search_terms=False):
    state, _ = _manifest(_key(unit))
    return [_present(unit, state, doc, include_search_terms and tenant_id is None)
            for doc in reversed(state["documents"].values()) if _visible(state, doc, tenant_id)]


def _file_prefix(key, doc_id):
    return "files/" + key.removeprefix("catalog/") + "/" + doc_id + "/"


def _metadata(unit, doc_id, tenant_id=None):
    state, _ = _manifest(_key(unit))
    doc = state["documents"].get(doc_id)
    if not doc or not _visible(state, doc, tenant_id):
        raise Missing
    return _present(unit, state, doc)


def _search_terms(filename, chunks):
    words = re.findall(r"[^\W_]{2,64}", (filename + " " + " ".join(p["text"] for p in chunks)).casefold())
    return [word for word, _ in Counter(words).most_common(200)]


@operation
def upload(unit, occupancy_id, *, filename, content_type, content, chunks, uploaded_by, shared_with_tenant=False):
    _token(occupancy_id)
    if not isinstance(content, bytes) or not 0 < len(content) <= MAX_UPLOAD or content_type not in TYPES:
        raise Invalid("Choose a PDF, JPEG or PNG up to 3 MiB.")
    if not isinstance(filename, str) or not filename.isprintable() or not 0 < len(filename) <= 120:
        raise Invalid("Choose a short document title.")
    if uploaded_by not in {"tenant", "manager"} or type(shared_with_tenant) is not bool:
        raise Invalid("Invalid sharing choice.")
    if (not isinstance(chunks, list) or not all(isinstance(p, dict) and set(p) == {"page", "text"}
            and type(p["page"]) is int and p["page"] > 0 and isinstance(p["text"], str) for p in chunks)
            or len(chunks) > 64 or sum(len(p["text"]) for p in chunks) > MAX_OCR):
        raise Invalid("Document text exceeds the search limit.")
    doc_id = uuid4().hex
    key = _key(unit)
    now = _now()
    doc = {"id": doc_id, "occupancy_id": occupancy_id, "filename": filename, "title": filename,
           "content_type": content_type, "size": len(content), "uploaded_by": uploaded_by,
           "uploaded_at": now.isoformat(), "shared_with_tenant": uploaded_by == "tenant" or shared_with_tenant,
           "search_terms": _search_terms(filename, chunks), "phase": "pending"}

    def reserve(state):
        info = state["occupancies"].get(occupancy_id)
        if not info or info["moved_out_on"]:
            raise Missing
        if len(state["documents"]) >= MAX_DOCUMENTS:
            raise Invalid("This unit's document limit is 48. Remove files before uploading.")
        state["documents"][doc_id] = doc
        return True

    def activate(state):
        info = state["occupancies"].get(occupancy_id)
        item = state["documents"].get(doc_id)
        if not info or info["moved_out_on"] or not item or item["phase"] != "pending":
            raise Conflict("The tenancy changed before the upload finished.")
        item["phase"] = "ready"
        return True

    _change(key, reserve)
    prefix = _file_prefix(key, doc_id)
    # A failed/interrupted write leaves an invisible reservation for the scheduled sweeper.
    objects.backend().put(prefix + "original", content)
    objects.backend().put(prefix + "pages", _dump(chunks))
    _change(key, activate)
    return _metadata(unit, doc_id)


def _read(unit, doc_id, suffix, tenant_id=None):
    _metadata(unit, doc_id, tenant_id)
    try:
        data, _ = objects.backend().get(_file_prefix(_key(unit), doc_id) + suffix)
    except objects.Absent:
        _metadata(unit, doc_id, tenant_id)
        raise Unavailable("Private file temporarily unavailable") from None
    return _metadata(unit, doc_id, tenant_id), data


@operation
def read_document(unit, doc_id, *, tenant_id=None):
    return _read(unit, doc_id, "original", tenant_id)


@operation
def read_chunks(unit, doc_id):
    return json.loads(_read(unit, doc_id, "pages")[1])


def _delete_objects(key, doc_id):
    prefix = _file_prefix(key, doc_id)
    for suffix in ("pages", "original"):
        objects.backend().delete(prefix + suffix)


def _forget(key, removed):
    def forget(state):
        changed = False
        for doc_id in removed:
            item = state["documents"].get(doc_id)
            if item and item["phase"] == "deleting":
                del state["documents"][doc_id]
                changed = True
        return changed
    _change(key, forget)


@operation
def remove_document(unit, doc_id, *, tenant_id=None):
    key = _key(unit)
    def hide(state):
        item = state["documents"].get(doc_id)
        if not item:
            raise Missing
        if item["phase"] == "deleting" and tenant_id is None:
            return False
        if not _visible(state, item, tenant_id) or tenant_id is not None and item["uploaded_by"] != "tenant":
            raise Missing
        item["phase"] = "deleting"
        item["search_terms"] = []
        return True
    _change(key, hide)
    _delete_objects(key, doc_id)
    _forget(key, [doc_id])


def _sweep(key):
    cutoff = _now() - timedelta(hours=1)
    def mark(state):
        changed = False
        for doc in state["documents"].values():
            occ = state["occupancies"][doc["occupancy_id"]]
            if doc["phase"] == "deleting":
                continue
            stale = doc["phase"] == "pending" and datetime.fromisoformat(doc["uploaded_at"]) < cutoff
            if _expired(occ) or stale:
                doc.update(phase="deleting", search_terms=[])
                changed = True
        return changed
    _change(key, mark)
    state, _ = _manifest(key)
    hidden = [i for i, doc in state["documents"].items() if doc["phase"] == "deleting"]
    # Save progress after small batches so a deadline or transport failure can resume.
    for index in range(0, len(hidden), 8):
        batch = hidden[index:index + 8]
        for doc_id in batch:
            _delete_objects(key, doc_id)
        _forget(key, batch)
    def forget(state):
        owners = {doc["occupancy_id"] for doc in state["documents"].values()}
        expired = [i for i, occ in state["occupancies"].items() if i not in owners and _expired(occ)]
        for owner in expired:
            del state["occupancies"][owner]
        return bool(expired)
    _change(key, forget)
    return len(hidden)


@operation
def purge():
    removed = 0
    # Enumerate all existing catalogs, including renamed or removed units.
    for key, _ in objects.backend().keys("catalog/"):
        if re.fullmatch(r"catalog/[a-f0-9]{64}", key):
            removed += _sweep(key)
    # Reconcile orphaned late uploads even if the writer crashed after a concurrent sweep.
    cutoff = (_now() - timedelta(hours=1)).timestamp()
    live_units = {}
    for name, modified in objects.backend().keys("files/"):
        match = re.fullmatch(r"files/([a-f0-9]{64})/([a-f0-9]{32})/(original|pages)", name)
        if match and modified < cutoff:
            key = "catalog/" + match[1]
            if key not in live_units:
                live_units[key] = set(_manifest(key)[0]["documents"])
            if match[2] not in live_units[key]:
                # A newly published metadata reservation may have raced the inventory snapshot.
                state, _ = _manifest(key)
                if match[2] not in state["documents"]:
                    objects.backend().delete(name)
    return {"documents_purged": removed}


def handler(event, context):
    return purge()


if __name__ == "__main__":
    print(json.dumps(purge()))
