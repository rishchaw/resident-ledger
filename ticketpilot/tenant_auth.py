"""Closed tenant accounts and private, persisted opaque browser sessions.

No public signup or provider-specific identity service is required. Credentials
and sessions live only in the dedicated auth store. The registry contains exactly
eight approved slots; unit claims never come from browser input.
"""
from __future__ import annotations
import hashlib
import os
import re
import secrets
import time
from urllib.parse import urlsplit
from uuid import uuid4
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from ticketpilot import tenant_auth_store as store

class PrivateAuthRoute(APIRoute):
    """Prevent validation errors from reflecting raw credential request bodies."""
    def get_route_handler(self):
        original = super().get_route_handler()
        async def protected_validation(request):
            # Bound the actual stream before Pydantic parses credential input;
            # Content-Length alone is not sufficient for chunked requests.
            if request.method in {"POST", "PUT", "PATCH"}:
                try:
                    declared = int(request.headers.get("content-length", "0"))
                except ValueError:
                    declared = 4097
                if declared < 0 or declared > 4096:
                    return JSONResponse(status_code=413, content={"detail": "Tenant request is too large"}, headers={"Cache-Control": "no-store"})
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 4096:
                        return JSONResponse(status_code=413, content={"detail": "Tenant request is too large"}, headers={"Cache-Control": "no-store"})
                    body.extend(chunk)
                # Starlette's body/json readers reuse this request-local cache.
                request._body = bytes(body)
            try:
                return await original(request)
            except RequestValidationError:
                return JSONResponse(status_code=422, content={"detail": "Invalid tenant authentication request"}, headers={"Cache-Control": "no-store"})
        return protected_validation


router = APIRouter(prefix="/api/tenant", tags=["Tenant login"], route_class=PrivateAuthRoute)
PASSWORDS = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16, type=Type.ID)
_DUMMY_HASH = PASSWORDS.hash(secrets.token_urlsafe(32))
SESSION_SECONDS = 8 * 60 * 60
REGISTRY_ID = "registry"
MAX_CAS_ATTEMPTS = 6
RECOVERY_SECONDS = 15 * 60
RECOVERY_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
RECOVERY_SELECTORS = "ABCDEFGH"


def canonical_username(value):
    if not isinstance(value, str):
        raise ValueError("Invalid tenant username")
    value = value.strip().casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,63}", value):
        raise ValueError("Invalid tenant username")
    return value


def hash_password(password):
    if not isinstance(password, str) or not 15 <= len(password) <= 128:
        raise ValueError("Use a password between 15 and 128 characters")
    return PASSWORDS.hash(password)


def verify_password(password_hash, password):
    if not isinstance(password, str) or not 1 <= len(password) <= 128:
        return False
    try:
        return PASSWORDS.verify(password_hash, password)
    except (VerificationError, InvalidHashError, TypeError, ValueError):
        return False


def new_user(username, unit, *, password, tenant_id=None):
    username = canonical_username(username)
    if not isinstance(unit, str) or not unit.strip() or len(unit.strip()) > 40:
        raise ValueError("Invalid tenant unit")
    tenant_id = tenant_id or uuid4().hex
    if not isinstance(tenant_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", tenant_id):
        raise ValueError("Invalid tenant identifier")
    return {"kind": "tenant_user", "tenant_id": tenant_id, "username": username,
            "unit": unit.strip(), "password_hash": hash_password(password),
            "credential_version": 1, "active": True}


def cookie_secure():
    # Production defaults fail closed. Only explicit local/test setup disables it.
    return os.getenv("TENANT_COOKIE_SECURE", "true").casefold() != "false"


def cookie_name():
    return "__Host-ticketpilot_tenant" if cookie_secure() else "ticketpilot_tenant_local"


def _unavailable():
    return HTTPException(503, "Tenant login is temporarily unavailable")


def _read(record_id):
    try:
        return store.get(record_id)
    except store.Unavailable:
        raise _unavailable() from None


def _registry_record():
    value = _read(REGISTRY_ID)
    if not value or value.get("kind") != "tenant_registry" or value.get("status") != "ready":
        raise _unavailable()
    slots = value.get("slots")
    if not isinstance(slots, list) or len(slots) != 8:
        raise _unavailable()
    usernames, identifiers = set(), set()
    for slot in slots:
        if not isinstance(slot, dict):
            raise _unavailable()
        username, tenant_id, unit = slot.get("username"), slot.get("tenant_id"), slot.get("unit")
        try:
            if canonical_username(username) != username:
                raise _unavailable()
        except ValueError:
            raise _unavailable() from None
        if not isinstance(tenant_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", tenant_id) or not isinstance(unit, str) or not unit.strip() or len(unit) > 40 or username in usernames or tenant_id in identifiers:
            raise _unavailable()
        usernames.add(username)
        identifiers.add(tenant_id)
    aliases = value.get("login_names", {})
    if not isinstance(aliases, dict) or not set(aliases).issubset(usernames):
        raise _unavailable()
    seen = set()
    for name in aliases.values():
        try:
            if canonical_username(name) != name or name in usernames or name in seen:
                raise _unavailable()
        except ValueError:
            raise _unavailable() from None
        seen.add(name)
    return value


def _registry():
    value = _registry_record()
    aliases = value.get("login_names", {})
    return [{**slot, "login_name": aliases.get(slot["username"], slot["username"])}
            for slot in value["slots"]]


def _registered_user(username, slots=None):
    slots = _registry() if slots is None else slots
    slot = next((entry for entry in slots if entry["username"] == username), None)
    if slot is None:
        return None
    user = _read("user:" + username)
    if not user or user.get("kind") != "tenant_user" or user.get("active") is not True or user.get("departed"):
        return None
    if any(user.get(key) != slot[key] for key in ("username", "tenant_id", "unit")):
        return None
    if user.get("login_name", username) != slot.get("login_name", username):
        return None
    if type(user.get("credential_version")) is not int or user["credential_version"] < 1:
        return None
    return user


def retire_tenant(unit, tenant_id):
    """Permanently revoke one immutable occupant after their documents are archived."""
    for _ in range(MAX_CAS_ATTEMPTS):
        slot = next((row for row in _registry() if row["unit"] == unit and row["tenant_id"] == tenant_id), None)
        if not slot:
            raise HTTPException(409, "The occupancy changed. Refresh before continuing.")
        user = _read("user:" + slot["username"])
        if not user or any(user.get(key) != slot[key] for key in ("unit", "tenant_id", "username")):
            raise HTTPException(409, "The occupancy changed. Refresh before continuing.")
        if user.get("departed") is True and user["active"] is False:
            return
        try:
            store.put_if_version(user["id"], {**user, "active": False, "departed": True,
                                 "credential_version": user["credential_version"] + 1}, user["version"])
            return
        except store.Conflict:
            continue
        except store.Unavailable:
            raise _unavailable() from None
    raise HTTPException(409, "The occupancy changed. Refresh before continuing.")


def _principal(user):
    return {"id": user["tenant_id"], "username": user.get("login_name", user["username"]), "unit": user["unit"]}


def _origin(request):
    # Compare browser origin with the request's host without trusting forwarded
    # scheme headers. Cloud Run may terminate TLS ahead of Uvicorn.
    origin = request.headers.get("origin")
    if not origin:
        return
    try:
        parsed = urlsplit(origin)
        host = urlsplit(("https" if cookie_secure() else parsed.scheme) + "://" + request.headers.get("host", ""))
        expected_scheme = "https" if cookie_secure() else parsed.scheme
        valid = parsed.scheme in {"https", "http"} and parsed.scheme == expected_scheme and parsed.hostname and parsed.username is None and parsed.password is None and not parsed.path and not parsed.query and not parsed.fragment and parsed.hostname.casefold() == (host.hostname or "").casefold() and (parsed.port or (443 if parsed.scheme == "https" else 80)) == (host.port or (443 if host.scheme == "https" else 80))
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(403, "Request origin is not permitted")


def _counter(record_id, *, limit, seconds):
    instant = int(time.time())
    window = instant // seconds
    for attempt in range(MAX_CAS_ATTEMPTS):
        previous = _read(record_id)
        if previous and previous.get("kind") != "tenant_rate":
            raise _unavailable()
        if previous:
            if type(previous.get("window")) is not int or type(previous.get("version")) is not int or previous["version"] < 1:
                raise _unavailable()
            # An in-flight request from the preceding window cannot rewind the
            # newer persisted bucket and reset its allowance.
            window = max(window, previous["window"])
        count = previous.get("count", 0) if previous and previous.get("window") == window else 0
        if type(count) is not int or count < 0:
            raise _unavailable()
        if count >= limit:
            raise HTTPException(429, "Too many login attempts. Please try again later.", headers={"Retry-After": str(max(1, (window + 1) * seconds - instant))})
        value = {"kind": "tenant_rate", "window": window, "count": count + 1, "window_ends_at": (window + 1) * seconds}
        try:
            store.put_if_version(record_id, value, previous["version"] if previous else None)
            return
        except store.Conflict:
            if attempt + 1 < MAX_CAS_ATTEMPTS:
                time.sleep(min(0.002 * (2 ** attempt), 0.03))
        except store.Unavailable:
            raise _unavailable() from None
    raise _unavailable()


def _throttle(username, slots):
    _counter("rate:global", limit=60, seconds=300)
    known = any(slot["username"] == username for slot in slots)
    _counter("rate:" + username if known else "rate:unknown", limit=10, seconds=900)


def _session(request):
    token = request.cookies.get(cookie_name())
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise HTTPException(401, "Tenant login required")
    record_id = "session:" + hashlib.sha256(token.encode("ascii")).hexdigest()
    record = _read(record_id)
    if not record or record.get("kind") != "tenant_session" or type(record.get("auth_expires_at")) is not int or record["auth_expires_at"] <= int(time.time()):
        raise HTTPException(401, "Tenant login required")
    username = record.get("username")
    try:
        if canonical_username(username) != username:
            raise HTTPException(401, "Tenant login required")
    except ValueError:
        raise HTTPException(401, "Tenant login required") from None
    user = _registered_user(username)
    if not user or user["tenant_id"] != record.get("tenant_id") or user["credential_version"] != record.get("credential_version"):
        raise HTTPException(401, "Tenant login required")
    if not isinstance(record.get("csrf_token"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", record["csrf_token"]):
        raise HTTPException(401, "Tenant login required")
    return record_id, record, user


def _csrf(request, record):
    _origin(request)
    supplied = request.headers.get("x-csrf-token", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", supplied) or not secrets.compare_digest(supplied, record["csrf_token"]):
        raise HTTPException(403, "Refresh the page before submitting this request")


def require_tenant(request, write=False):
    _, record, user = _session(request)
    if write:
        _csrf(request, record)
    return _principal(user)


def tenant_from_request(request):
    try:
        return require_tenant(request)
    except HTTPException as exc:
        if exc.status_code == 401:
            return None
        raise


def _payload(record, user):
    return {"tenant": _principal(user), "csrf_token": record["csrf_token"], "expires_at": record["auth_expires_at"]}


def _issue(user, response):
    for _ in range(3):
        token = secrets.token_urlsafe(32)
        record_id = "session:" + hashlib.sha256(token.encode("ascii")).hexdigest()
        value = {"kind": "tenant_session", "tenant_id": user["tenant_id"], "username": user["username"],
                 "credential_version": user["credential_version"], "csrf_token": secrets.token_urlsafe(32),
                 "auth_expires_at": int(time.time()) + SESSION_SECONDS}
        try:
            record = store.put_if_version(record_id, value)
        except store.Conflict:
            continue
        except store.Unavailable:
            raise _unavailable() from None
        response.set_cookie(cookie_name(), token, max_age=SESSION_SECONDS, path="/", secure=cookie_secure(), httponly=True, samesite="strict")
        response.headers["Cache-Control"] = "no-store"
        return _payload(record, user)
    raise _unavailable()


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    username: str
    password: SecretStr = Field(min_length=1, max_length=128)


class PasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    current_password: SecretStr
    new_password: SecretStr


@router.post("/login")
def login(item: LoginInput, request: Request, response: Response):
    if request.headers.get("x-ticketpilot-login") != "1":
        raise HTTPException(403, "Open the tenant login page to sign in")
    _origin(request)
    slots = _registry()
    try:
        username = canonical_username(item.username)
    except ValueError:
        username = None
    slot = next((entry for entry in slots if entry["login_name"] == username), None)
    slot_name = slot["username"] if slot else None
    _throttle(slot_name, slots)
    user = _registered_user(slot_name, slots)
    password = item.password.get_secret_value()
    candidate = user.get("password_hash") if user else _DUMMY_HASH
    valid = verify_password(candidate, password)
    if not user or not valid:
        raise HTTPException(401, "Invalid username or password")
    return _issue(user, response)


@router.get("/session")
def session(request: Request, response: Response):
    _, record, user = _session(request)
    response.headers["Cache-Control"] = "no-store"
    return _payload(record, user)


@router.post("/logout", status_code=204)
def logout(request: Request):
    record_id, record, _ = _session(request)
    _csrf(request, record)
    try:
        # Concurrent deletion is already a logged-out session; no active row is
        # deleted if its version unexpectedly changed.
        removed = store.delete(record_id, record["version"])
        if not removed and _read(record_id) is not None:
            raise _unavailable()
    except store.Unavailable:
        raise _unavailable() from None
    response = Response(status_code=204)
    response.delete_cookie(cookie_name(), path="/", secure=cookie_secure(), httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/password")
def change_password(item: PasswordInput, request: Request, response: Response):
    record_id, record, user = _session(request)
    _csrf(request, record)
    _throttle(user["username"], _registry())
    current, replacement = item.current_password.get_secret_value(), item.new_password.get_secret_value()
    if not verify_password(user.get("password_hash"), current):
        raise HTTPException(401, "Current password is incorrect")
    if replacement == current:
        raise HTTPException(400, "Choose a different password")
    try:
        encoded = hash_password(replacement)
    except ValueError:
        raise HTTPException(400, "Use a password between 15 and 128 characters") from None
    value = {**user, "password_hash": encoded, "credential_version": user["credential_version"] + 1}
    try:
        saved = store.put_if_version("user:" + user["username"], value, user["version"])
        store.delete(record_id, record["version"])
    except store.Conflict:
        raise HTTPException(409, "Account changed. Sign in again before retrying.") from None
    except store.Unavailable:
        raise _unavailable() from None
    return _issue(saved, response)


class UsernameInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    current_password: SecretStr
    new_username: str


@router.post("/username")
def change_username(item: UsernameInput, request: Request, response: Response):
    record_id, record, user = _session(request)
    _csrf(request, record)
    _throttle(user["username"], _registry())
    if not verify_password(user["password_hash"], item.current_password.get_secret_value()):
        raise HTTPException(401, "Current password is incorrect")
    try:
        name = canonical_username(item.new_username)
    except ValueError:
        raise HTTPException(400, "Use 3 to 64 letters, numbers, dots, hyphens or underscores. Start with a letter or number.") from None
    slot_name = user["username"]
    if name == user.get("login_name", slot_name):
        raise HTTPException(400, "Choose a different username")
    registry = _registry_record()
    aliases = dict(registry.get("login_names", {}))
    reserved = {slot["username"] for slot in registry["slots"]}
    if (name in reserved and name != slot_name) or name in aliases.values():
        raise HTTPException(409, "That username is unavailable")
    if name == slot_name:
        aliases.pop(slot_name, None)
    else:
        aliases[slot_name] = name
    try:
        saved = store.save_registry_user(registry, {**registry, "login_names": aliases}, user, {
            **user, "login_name": name, "credential_version": user["credential_version"] + 1,
        })
        store.delete(record_id, record["version"])
    except store.Conflict:
        raise HTTPException(409, "Account changed. Sign in again before retrying.") from None
    except store.Unavailable:
        raise _unavailable() from None
    return _issue(saved, response)

class RecoveryIssueInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    tenant_id: str = Field(pattern=r"^[A-Za-z0-9_-]{16,80}$")


class RecoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    code: SecretStr = Field(max_length=100)
    new_password: SecretStr = Field(min_length=15, max_length=128)


def _recovery_slots():
    return sorted(_registry(), key=lambda slot: slot["username"])


def _manager_recovery(request, token):
    from ticketpilot.apartments import manager

    manager(token if token and token.isascii() else None)
    _origin(request)


@router.get("/manage/recovery")
def recovery_accounts(request: Request, response: Response, x_admin_token: str | None = Header(default=None)):
    _manager_recovery(request, x_admin_token)
    slots = _recovery_slots()
    accounts = [{"unit": slot["unit"], "tenant_id": slot["tenant_id"]}
                for slot in slots if _registered_user(slot["username"], slots)]
    response.headers["Cache-Control"] = "no-store"
    return {"accounts": accounts}


@router.post("/manage/recovery")
def issue_recovery(item: RecoveryIssueInput, request: Request, response: Response,
                   x_admin_token: str | None = Header(default=None)):
    _manager_recovery(request, x_admin_token)
    slots = _recovery_slots()
    selection = next(((index, slot) for index, slot in enumerate(slots)
                      if slot["tenant_id"] == item.tenant_id), None)
    if selection is None:
        raise HTTPException(409, "This tenant account is no longer eligible. Refresh and select the current resident.")
    index, slot = selection
    username = slot["username"]
    user = _registered_user(username, slots)
    if user is None:
        raise HTTPException(409, "This tenant account is no longer eligible. Refresh and select the current resident.")
    _counter("rate:recovery-issue:" + username, limit=6, seconds=RECOVERY_SECONDS)

    code = RECOVERY_SELECTORS[index] + "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(15))
    expires_at = int(time.time()) + RECOVERY_SECONDS
    challenge = {"hash": hashlib.sha256(code.encode("ascii")).hexdigest(), "expires_at": expires_at,
                 "credential_version": user["credential_version"]}
    try:
        store.put_if_version(user["id"], {**user, "recovery": challenge}, user["version"])
    except store.Conflict:
        raise HTTPException(409, "The tenant account changed. Refresh and try again.") from None
    except store.Unavailable:
        raise _unavailable() from None

    response.headers["Cache-Control"] = "no-store"
    return {"code": "-".join(code[start:start + 4] for start in range(0, 16, 4)),
            "expires_at": expires_at}


def _invalid_recovery():
    return HTTPException(401, "This recovery code is invalid or expired", headers={"Cache-Control": "no-store"})


def _recovery_user(raw_code):
    if not raw_code.isascii():
        raise _invalid_recovery()
    code = re.sub(r"[-\s]", "", raw_code).upper().translate(str.maketrans("OIL", "011"))
    if len(code) != 16 or code[0] not in RECOVERY_SELECTORS or any(char not in RECOVERY_ALPHABET for char in code):
        raise _invalid_recovery()
    # The first character selects one of the eight approved slots. The remaining
    # secret has more than 73 bits of entropy, allowing a point read without a token index.
    slots = _recovery_slots()
    slot = slots[RECOVERY_SELECTORS.index(code[0])]
    user = _registered_user(slot["username"], slots)
    challenge = user.get("recovery") if user else None
    if (not isinstance(challenge, dict) or challenge.get("credential_version") != user["credential_version"]
            or type(challenge.get("expires_at")) is not int or challenge["expires_at"] <= int(time.time())):
        raise _invalid_recovery()
    expected = challenge.get("hash")
    supplied = hashlib.sha256(code.encode("ascii")).hexdigest()
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or not secrets.compare_digest(expected, supplied):
        raise _invalid_recovery()
    return user


@router.post("/recovery")
def redeem_recovery(item: RecoveryInput, request: Request, response: Response):
    if request.headers.get("x-ticketpilot-login") != "1":
        raise HTTPException(403, "Open the tenant login page to recover your account")
    _origin(request)
    _counter("rate:recovery-redeem", limit=30, seconds=300)
    user = _recovery_user(item.code.get_secret_value())
    password = item.new_password.get_secret_value()
    if verify_password(user.get("password_hash"), password):
        raise HTTPException(400, "Choose a different password")

    # The password update and challenge consumption share a single CAS write.
    # Concurrent redemptions, password changes and occupant changes cannot both win.
    value = {**user, "password_hash": hash_password(password), "credential_version": user["credential_version"] + 1}
    challenge = value.pop("recovery")
    login_rate_id = "rate:" + user["username"]
    login_rate = _read(login_rate_id)
    if challenge["expires_at"] <= int(time.time()):
        raise _invalid_recovery()
    try:
        saved = store.put_if_version(user["id"], value, user["version"])
    except store.Conflict:
        raise _invalid_recovery() from None
    except store.Unavailable:
        raise _unavailable() from None

    if login_rate and login_rate.get("kind") == "tenant_rate":
        # Clear an existing unit lockout without weakening the global login
        # window or reporting failure after the new password has committed.
        try:
            store.put_if_version(login_rate_id, {**login_rate, "count": 0}, login_rate["version"])
        except (store.Conflict, store.Unavailable):
            pass

    response.headers["Cache-Control"] = "no-store"
    return {"username": _principal(saved)["username"]}
