"""Private document operations. The caller's session determines tenant ownership."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import partial
import json
import re
from urllib.parse import quote, unquote

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

from ticketpilot import apartments, document_generation, document_rag, document_search, document_store as vault, tenant_auth
from ticketpilot.document_rag import MAX_UPLOAD_BYTES

MANILA = timezone(timedelta(hours=8))
TYPES = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}


class VaultRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def private(request):
            try:
                return await original(request)
            except vault.Missing:
                raise HTTPException(404, "Document or tenancy unavailable.") from None
            except vault.Conflict:
                raise HTTPException(409, "The tenancy or document changed. Refresh the list before trying again.") from None
            except (vault.Invalid, document_rag.DocumentInputError) as error:
                raise HTTPException(422, str(error)) from None
            except (vault.Unavailable, document_rag.DocumentProcessingUnavailable):
                raise HTTPException(503, "Private storage or scan processing is unavailable. Try again shortly.") from None
        return private


router = APIRouter(prefix="/api/apartments", route_class=VaultRoute, tags=["Tenant documents"])


def manager(request):
    code = request.headers.get("x-admin-token", "")
    apartments.manager(code if code.isascii() else None)
    tenant_auth._origin(request)


def slot_for(unit):
    slots = [s for s in tenant_auth._registry() if s["unit"] == unit]
    if len(slots) != 1:
        raise HTTPException(404, "Tenancy unavailable.")
    return slots[0]


def active_occupancy(unit):
    slot = slot_for(unit)
    account = tenant_auth._registered_user(slot["username"], [slot])
    if not account:
        raise HTTPException(409, "This unit has no active tenant account.")
    return vault.current(unit, account["tenant_id"])


async def bounded_bytes(request, limit):
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = -1
    if not 0 <= declared <= limit:
        raise HTTPException(413, "Request exceeds the size limit.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise HTTPException(413, "Request exceeds the size limit.")
        body.extend(chunk)
    return bytes(body)


async def fields(request, allowed):
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "Expected a JSON request.")
    try:
        data = json.loads(await bounded_bytes(request, 4096))
    except (ValueError, UnicodeError, RecursionError):
        data = None
    if not isinstance(data, dict) or set(data) - allowed:
        raise HTTPException(422, "Invalid request fields.")
    return data


def document_name(header, extension):
    name = unquote(header)
    if not name or len(name) > 110 or not name.isprintable() or any(c in name for c in '/\\:*?"<>|'):
        raise HTTPException(422, "Choose a short document title without special path characters.")
    # The download suffix is server-controlled and comes from the verified media type.
    stem = re.sub(r"\.(pdf|jpe?g|png)$", "", name, flags=re.I).strip(" .")
    if not stem:
        raise HTTPException(422, "A document title is required.")
    return stem + extension


async def upload(request, unit, occupancy, role, shared):
    media_type = request.headers.get("content-type", "").lower()
    if media_type not in TYPES:
        raise HTTPException(415, "Choose a PDF, JPEG or PNG scan.")
    name = document_name(request.headers.get("x-document-name", ""), TYPES[media_type])
    raw = await bounded_bytes(request, MAX_UPLOAD_BYTES)
    pages = await run_in_threadpool(document_rag.extract_pages, raw, media_type)
    return await run_in_threadpool(partial(
        vault.upload, unit, occupancy, filename=name, content_type=media_type, content=raw,
        chunks=pages, uploaded_by=role, shared_with_tenant=shared,
    ))


def download(result):
    metadata, raw = result
    return Response(raw, media_type=metadata["content_type"], headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(metadata["filename"], safe=""),
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.get("/documents")
def tenant_list(request: Request):
    tenant = tenant_auth.require_tenant(request)
    vault.current(tenant["unit"], tenant["id"])
    return {"documents": vault.list_documents(tenant["unit"], tenant_id=tenant["id"])}


@router.post("/documents", status_code=201)
async def tenant_upload(request: Request):
    tenant = await run_in_threadpool(tenant_auth.require_tenant, request, True)
    occupancy = await run_in_threadpool(vault.current, tenant["unit"], tenant["id"])
    return await upload(request, tenant["unit"], occupancy, "tenant", True)


@router.get("/documents/{doc_id}")
def tenant_download(doc_id: str, request: Request):
    tenant = tenant_auth.require_tenant(request)
    return download(vault.read_document(tenant["unit"], doc_id, tenant_id=tenant["id"]))


@router.delete("/documents/{doc_id}", status_code=204)
def tenant_remove(doc_id: str, request: Request):
    tenant = tenant_auth.require_tenant(request, write=True)
    vault.remove_document(tenant["unit"], doc_id, tenant_id=tenant["id"])
    return Response(status_code=204)


@router.get("/manage/documents")
def manager_directory(request: Request):
    manager(request)
    return {"units": [slot["unit"] for slot in tenant_auth._registry()],
            "generation": document_generation.provider()}


@router.get("/manage/documents/unit/{unit}")
def manager_list(unit: str, request: Request):
    manager(request)
    slot = slot_for(unit)
    account = tenant_auth._registered_user(slot["username"], [slot])
    if account:
        # Retrying a partially completed move-out must still expose its archived entry.
        try:
            vault.current(unit, account["tenant_id"])
        except (vault.Missing, vault.Conflict):
            pass
    incumbent = account or tenant_auth._read("user:" + slot["username"])
    may_archive = (incumbent and incumbent.get("tenant_id") == slot["tenant_id"]
                   and incumbent.get("departed") is not True)
    return {"documents": vault.list_documents(unit), "occupancies": vault.list_occupancies(unit),
            "registered_id": slot["tenant_id"], "login_active": bool(account), "may_archive": bool(may_archive)}


@router.post("/manage/documents/unit/{unit}/{occupancy}/upload", status_code=201)
async def manager_upload(unit: str, occupancy: str, request: Request):
    manager(request)
    if await run_in_threadpool(active_occupancy, unit) != occupancy:
        raise HTTPException(409, "The tenant has changed. Refresh this unit.")
    share = request.headers.get("x-share-with-tenant", "false")
    if share not in ("true", "false"):
        raise HTTPException(422, "Invalid sharing choice.")
    return await upload(request, unit, occupancy, "manager", share == "true")


@router.get("/manage/documents/unit/{unit}/file/{doc_id}")
def manager_download(unit: str, doc_id: str, request: Request):
    manager(request)
    slot_for(unit)
    return download(vault.read_document(unit, doc_id))


@router.delete("/manage/documents/unit/{unit}/file/{doc_id}", status_code=204)
def manager_remove(unit: str, doc_id: str, request: Request):
    manager(request)
    slot_for(unit)
    vault.remove_document(unit, doc_id)
    return Response(status_code=204)


@router.post("/manage/documents/unit/{unit}/{occupancy}/move-out")
async def move_out(unit: str, occupancy: str, request: Request):
    manager(request)
    data = await fields(request, {"moved_out_on"})
    try:
        day = date.fromisoformat(data["moved_out_on"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, "Enter the actual move-out date.") from None
    if day > datetime.now(MANILA).date():
        raise HTTPException(422, "Move-out cannot be in the future.")
    def close():
        if slot_for(unit)["tenant_id"] != occupancy:
            raise HTTPException(409, "The tenant has changed. Refresh this unit.")
        vault.move_out(unit, occupancy, day)
        tenant_auth.retire_tenant(unit, occupancy)
    await run_in_threadpool(close)
    return {"archived": True}


def ask(data):
    question = data.get("question")
    unit_filter = data.get("unit")
    status = data.get("status", "all")
    generate = data.get("generate", False)
    if (not isinstance(question, str) or not 3 <= len(question.strip()) <= 500
            or status not in ("all", "active", "moved_out") or type(generate) is not bool):
        raise HTTPException(422, "Enter a question of 3 to 500 characters and valid filters.")
    units = [slot["unit"] for slot in tenant_auth._registry()]
    if unit_filter is not None:
        if unit_filter not in units:
            raise HTTPException(422, "Choose a registered unit.")
        units = [unit_filter]
    selected_id = data.get("document_id")
    if selected_id is not None and (not isinstance(selected_id, str) or not re.fullmatch(r"[a-f0-9]{32}", selected_id)):
        raise HTTPException(422, "Choose a document from the list.")

    def retrieve(doc):
        try:
            return {**doc, "pages": vault.read_chunks(doc["unit"], doc["id"])}
        except vault.Missing:  # Deleted or expired during the search.
            return None

    def empty(message, total=0):
        return {"mode": "no_match", "sources": [], "answer": message,
                "documents_checked": 0, "documents_in_scope": total}

    # A filename can itself contain a unit label. Resolve it before applying query filters.
    named = document_search.EXTENSION.search(document_search.normalized(question))
    query = question
    if not named:
        refs = document_search.unit_refs(question)
        if refs:
            units = [u for u in units if u.casefold() in refs]
            if not units:
                return empty("The unit in the question does not match the selected unit. Check the filters.")

    with ThreadPoolExecutor(max_workers=4) as pool:
        catalogs = pool.map(partial(vault.list_documents, include_search_terms=True), units)
        records = [doc for catalog in catalogs for doc in catalog if status == "all" or doc["status"] == status]
        if not records:
            return empty("No documents in this selection. Check the filters or upload a file first.")
        if named:
            matches, query = document_search.filename_query(question, records)
            refs = document_search.unit_refs(query)
            records = [doc for doc in matches if not refs or doc["unit"].casefold() in refs]
        requested_status = document_search.tenancy_filter(query)
        if requested_status != "all":
            records = [doc for doc in records if doc["status"] == requested_status]
            if not records:
                return empty("No documents match this tenancy. Check the unit and tenancy filters.")
        if selected_id is not None:
            records = [doc for doc in records if doc["id"] == selected_id]
        if not records:
            return empty("That file was not found in this selection. Check the filename and filters or list your documents.")
        listing = not named and selected_id is None and document_search.inventory_question(query)
        if listing or (named and len(records) > 1):
            result = document_search.listing(records, ambiguous=not listing)
            evidence = []
        else:
            overview = (named or selected_id is not None) and document_search.overview_question(query)
            candidates = records if overview else document_generation.candidates(query, records)
            evidence = [doc for doc in pool.map(retrieve, candidates) if doc is not None]
            if overview and evidence:
                result = document_search.overview(evidence[0])
                query = "Summarize the document and its main dates, amounts and terms, citing the excerpts."
            else:
                result = document_rag.answer_question(query, evidence)
    if generate and result["sources"] and document_generation.provider():
        tenant_auth._counter("rate:document-generation", limit=12, seconds=3600)
        result = document_generation.summarize(query, result)
    # Recheck the live catalog after retrieval / inference to discard in-flight removals
    # and status changes. Never cache a generated answer or its evidence.
    returned = result.get("documents", result["sources"])
    for unit in {src["unit"] for src in returned}:
        live = {doc["id"]: doc["status"] for doc in vault.list_documents(unit)}
        if any(live.get(src["id"]) != src["status"] for src in returned if src["unit"] == unit):
            raise HTTPException(409, "The source documents changed. Ask the question again.")
    return {**result, "documents_checked": len(evidence), "documents_in_scope": len(records)}


@router.post("/manage/documents/ask")
async def question(request: Request):
    manager(request)
    data = await fields(request, {"question", "unit", "status", "generate", "document_id"})
    return await run_in_threadpool(ask, data)
