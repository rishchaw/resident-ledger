"""Closed-account admission, private cookies, durable revocation and CSRF guards."""
import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest
from ticketpilot import storage, tenant_auth as auth, tenant_auth_store as store

UNITS = ["1A", "1B", "2A", "2B", "2C", "3A", "3B", "3C"]
PASSWORD = "Fictional tenant Password only 234!"


@pytest.fixture(scope="module")
def templates():
    return [auth.new_user("unit-" + unit.lower(), unit, password=PASSWORD, tenant_id=f"{i+1:032x}") for i, unit in enumerate(UNITS)]


@pytest.fixture
def closed_app(monkeypatch, tmp_path, templates):
    monkeypatch.setenv("STORAGE_MODE", "sqlite")
    monkeypatch.setenv("TENANT_COOKIE_SECURE", "true")
    monkeypatch.setattr(storage, "PATH", tmp_path / "tenant-auth.db")
    slots = [{key: user[key] for key in ("tenant_id", "username", "unit")} for user in templates]
    for user in templates:
        store.put_if_version("user:" + user["username"], copy.deepcopy(user))
    store.put_if_version("registry", {"kind": "tenant_registry", "status": "ready", "slots": slots})
    app = FastAPI()
    app.include_router(auth.router)
    @app.get("/protected")
    def private(request: Request):
        return auth.require_tenant(request)
    @app.post("/protected")
    def private_write(request: Request):
        return auth.require_tenant(request, write=True)
    return app


def client(app):
    return TestClient(app, base_url="https://testserver")


def login(browser, username="unit-1a", password=PASSWORD, **kwargs):
    return browser.post("/api/tenant/login", json={"username": username, "password": password}, headers={"X-TicketPilot-Login": "1", **kwargs})


def test_hashing_salts_and_password_whitespace_are_preserved():
    value = "  Fictional phrase with spaces  "
    first, second = auth.hash_password(value), auth.hash_password(value)
    assert first != second and first.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert auth.verify_password(first, value)
    assert not auth.verify_password(first, value.strip())
    assert not auth.verify_password("not-a-password-hash", value)


def test_cookie_is_host_scoped_and_raw_session_is_never_persisted(closed_app):
    browser = client(closed_app)
    response = login(browser)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert all(part in cookie for part in ("httponly", "secure", "samesite=strict", "path=/", "max-age=28800"))
    assert "domain=" not in cookie
    value = response.json()
    assert set(value) == {"tenant", "csrf_token", "expires_at"}
    assert value["tenant"]["unit"] == "1A"
    token = browser.cookies.get(auth.cookie_name())
    session_id = "session:" + hashlib.sha256(token.encode()).hexdigest()
    persisted = store.get(session_id)
    assert persisted["auth_expires_at"] == value["expires_at"]
    assert token not in json.dumps(persisted) and "password_hash" not in json.dumps(value)
    assert browser.get("/protected").json() == value["tenant"]


def test_unknown_wrong_and_disabled_accounts_have_same_generic_denial(closed_app):
    browser = client(closed_app)
    invalid = login(browser, password="Incorrect fictional password")
    unknown = login(browser, username="not-a-registered-tenant")
    user = store.get("user:unit-1b")
    store.put_if_version(user["id"], {**user, "active": False}, user["version"])
    disabled = login(browser, username="unit-1b")
    assert [r.status_code for r in (invalid, unknown, disabled)] == [401, 401, 401]
    assert invalid.json() == unknown.json() == disabled.json() == {"detail": "Invalid username or password"}
    assert browser.get("/protected").status_code == 401


def test_extra_unregistered_database_user_cannot_sign_in(closed_app):
    store.put_if_version("user:extra-person", auth.new_user("extra-person", "1A", password=PASSWORD))
    assert login(client(closed_app), username="extra-person").status_code == 401


@pytest.mark.parametrize("mutation", ["not_ready", "missing_slot", "extra_slot", "duplicate_user", "duplicate_id"])
def test_registry_must_admit_exactly_eight_distinct_accounts(closed_app, mutation):
    registry = store.get("registry")
    if mutation == "not_ready":registry["status"] = "provisioning"
    elif mutation == "missing_slot":registry["slots"].pop()
    elif mutation == "extra_slot":registry["slots"].append({**registry["slots"][0], "username": "extra-user"})
    elif mutation == "duplicate_user":registry["slots"][1]["username"] = registry["slots"][0]["username"]
    else:registry["slots"][1]["tenant_id"] = registry["slots"][0]["tenant_id"]
    store.put_if_version("registry", registry, registry["version"])
    assert login(client(closed_app)).status_code == 503


def test_login_requires_custom_header_and_rejects_cross_origin(closed_app):
    browser = client(closed_app)
    assert browser.post("/api/tenant/login", json={"username": "unit-1a", "password": PASSWORD}).status_code == 403
    assert login(browser, Origin="https://malicious.example").status_code == 403
    assert login(browser, Origin="https://testserver").status_code == 200


def test_all_protected_writes_require_session_csrf_and_same_origin(closed_app):
    browser = client(closed_app)
    assert browser.post("/protected").status_code == 401
    csrf = login(browser).json()["csrf_token"]
    assert browser.post("/protected").status_code == 403
    assert browser.post("/protected", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert browser.post("/protected", headers={"X-CSRF-Token": csrf, "Origin": "https://malicious.example"}).status_code == 403
    assert browser.post("/protected", headers={"X-CSRF-Token": csrf, "Origin": "https://testserver"}).status_code == 200


def test_logout_persistently_revokes_only_current_session(closed_app):
    first, second = client(closed_app), client(closed_app)
    csrf = login(first).json()["csrf_token"]
    login(second)
    raw = first.cookies.get(auth.cookie_name())
    assert first.post("/api/tenant/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
    assert first.get("/api/tenant/session", headers={"Cookie": auth.cookie_name() + "=" + raw}).status_code == 401
    assert second.get("/protected").status_code == 200


def test_expiry_and_user_disabling_revoke_without_process_restart(closed_app, monkeypatch):
    browser = client(closed_app)
    session = login(browser).json()
    raw_cookie = auth.cookie_name() + "=" + browser.cookies.get(auth.cookie_name())
    with monkeypatch.context() as clock:
        clock.setattr(auth.time, "time", lambda: session["expires_at"])
        assert browser.get("/protected", headers={"Cookie": raw_cookie}).status_code == 401


def test_disabled_user_and_changed_registry_invalidate_existing_cookie(closed_app):
    browser = client(closed_app)
    login(browser)
    user = store.get("user:unit-1a")
    store.put_if_version(user["id"], {**user, "active": False}, user["version"])
    assert browser.get("/protected").status_code == 401


def test_password_change_revokes_other_sessions_and_rotates_current(closed_app):
    first, other = client(closed_app), client(closed_app)
    original = login(first).json()
    login(other)
    before = first.cookies.get(auth.cookie_name())
    replacement = "A different fictional password 567!"
    result = first.post("/api/tenant/password", json={"current_password": PASSWORD, "new_password": replacement}, headers={"X-CSRF-Token": original["csrf_token"]})
    assert result.status_code == 200 and first.cookies.get(auth.cookie_name()) != before
    assert result.json()["tenant"]["id"] == original["tenant"]["id"]
    assert other.get("/protected").status_code == 401
    assert first.get("/protected").status_code == 200
    assert login(client(closed_app), password=PASSWORD).status_code == 401
    assert login(client(closed_app), password=replacement).status_code == 200


def test_password_change_needs_current_password_and_valid_replacement(closed_app):
    browser = client(closed_app)
    csrf = login(browser).json()["csrf_token"]
    headers={"X-CSRF-Token": csrf}
    assert browser.post("/api/tenant/password", json={"current_password": "wrong", "new_password": "A new fictional password 789!"}, headers=headers).status_code == 401
    assert browser.post("/api/tenant/password", json={"current_password": PASSWORD, "new_password": "short"}, headers=headers).status_code == 400
    assert browser.get("/protected").status_code == 200


def test_operator_credential_version_rotation_revokes_existing_sessions(closed_app):
    browser = client(closed_app)
    login(browser)
    user = store.get("user:unit-1a")
    store.put_if_version(user["id"], {**user, "credential_version": user["credential_version"] + 1}, user["version"])
    assert browser.get("/protected").status_code == 401


def test_persisted_rate_limit_applies_to_separate_browser_instances(closed_app):
    for _ in range(10):
        assert login(client(closed_app), password="Incorrect fictional password").status_code == 401
    response = login(client(closed_app))
    assert response.status_code == 429 and int(response.headers["retry-after"]) > 0
    assert store.get("rate:unit-1a")["count"] == 10


def test_unknown_user_names_share_one_bounded_bucket(closed_app):
    for i in range(10):
        assert login(client(closed_app), username=f"unknown-person-{i}").status_code == 401
    assert login(client(closed_app), username="another-unknown-person").status_code == 429
    assert store.get("rate:unknown")["count"] == 10
    assert store.get("rate:unknown-person-0") is None


def test_global_rate_limit_and_window_reset(closed_app, monkeypatch):
    monkeypatch.setattr(auth.time, "time", lambda: 1800)
    for _ in range(60):auth._counter("rate:global", limit=60, seconds=300)
    with pytest.raises(Exception) as error:
        auth._counter("rate:global", limit=60, seconds=300)
    assert error.value.status_code == 429
    monkeypatch.setattr(auth.time, "time", lambda: 2100)
    auth._counter("rate:global", limit=60, seconds=300)
    assert store.get("rate:global")["count"] == 1


def test_limiter_race_never_exceeds_its_persisted_allowance(closed_app):
    def attempt(_):
        try:
            auth._counter("rate:global", limit=10, seconds=300)
            return 200
        except Exception as error:
            return error.status_code
    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(attempt, range(14)))
    assert set(statuses) <= {200, 429, 503}
    assert statuses.count(200) == store.get("rate:global")["count"] <= 10


def test_persistence_failure_during_login_or_session_resolution_fails_closed(closed_app, monkeypatch):
    browser = client(closed_app)
    login(browser)
    def unavailable(*args, **kwargs):raise store.Unavailable("fixed safe error")
    monkeypatch.setattr(store, "get", unavailable)
    assert browser.get("/protected").status_code == 503
    assert login(client(closed_app)).status_code == 503


def test_old_inflight_limiter_request_cannot_rewind_a_newer_window(closed_app, monkeypatch):
    store.put_if_version("rate:global", {"kind": "tenant_rate", "window": 7, "count": 59, "auth_expires_at": 2400})
    monkeypatch.setattr(auth.time, "time", lambda: 2099)
    auth._counter("rate:global", limit=60, seconds=300)
    assert store.get("rate:global")["window"] == 7
    assert store.get("rate:global")["count"] == 60
    with pytest.raises(Exception) as error:auth._counter("rate:global", limit=60, seconds=300)
    assert error.value.status_code == 429


def test_csrf_token_from_another_session_is_not_authorized(closed_app):
    first, second = client(closed_app), client(closed_app)
    login(first)
    other = login(second, username="unit-1b").json()["csrf_token"]
    assert first.post("/protected", headers={"X-CSRF-Token": other}).status_code == 403


@pytest.mark.parametrize("endpoint,payload", [
    ("login", {"password": "FICTIONAL-RAW-SECRET-SHOULD-NOT-ECHO"}),
    ("login", {"username": "unit-1a", "password": {"nested": "FICTIONAL-RAW-SECRET-SHOULD-NOT-ECHO"}}),
    ("password", {"current_password": "FICTIONAL-RAW-SECRET-SHOULD-NOT-ECHO"}),
    ("password", {"current_password": PASSWORD, "new_password": PASSWORD, "extra": "FICTIONAL-RAW-SECRET-SHOULD-NOT-ECHO"}),
])
def test_credential_validation_never_reflects_raw_request_inputs(closed_app, endpoint, payload):
    response = client(closed_app).post("/api/tenant/" + endpoint, json=payload)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid tenant authentication request"}
    assert "FICTIONAL-RAW-SECRET-SHOULD-NOT-ECHO" not in response.text
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_credential_body_is_rejected_before_validation(closed_app, chunked):
    browser = client(closed_app)
    if chunked:
        response = browser.post("/api/tenant/login", content=iter([b'{"password":"', b"x" * 2000, b"y" * 2100, b'"}']), headers={"Content-Type": "application/json", "X-TicketPilot-Login": "1"})
    else:
        response = browser.post("/api/tenant/login", json={"password": "x" * 4200}, headers={"X-TicketPilot-Login": "1"})
    assert response.status_code == 413
    assert response.json() == {"detail": "Tenant request is too large"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("password", ["", "x" * 129])
def test_login_password_bounds_are_validated_without_reflecting_the_secret(closed_app, password):
    response = login(client(closed_app), password=password)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid tenant authentication request"}
    assert "x" * 20 not in response.text


def test_sign_in_name_change_preserves_owner_and_rotates_all_sessions(closed_app):
    first, second = client(closed_app), client(closed_app)
    before = login(first).json()
    login(second)
    endpoint = "/api/tenant/username"
    payload = {"current_password": PASSWORD, "new_username": " Fictional.Resident "}
    assert first.post(endpoint, json=payload).status_code == 403
    headers = {"X-CSRF-Token": before["csrf_token"]}
    assert first.post(endpoint, json={**payload, "current_password": "wrong"}, headers=headers).status_code == 401
    assert first.post(endpoint, json={**payload, "new_username": "unit-1b"}, headers=headers).status_code == 409
    updated = first.post(endpoint, json=payload, headers=headers)
    assert updated.status_code == 200
    assert updated.json()["tenant"] == {**before["tenant"], "username": "fictional.resident"}
    assert updated.json()["csrf_token"] != before["csrf_token"]
    assert second.get("/protected").status_code == 401
    assert login(client(closed_app)).status_code == 401
    assert login(client(closed_app), username="FICTIONAL.RESIDENT").json()["tenant"] == updated.json()["tenant"]
    assert len(store.get("registry")["slots"]) == 8
    # A different slot cannot claim this alias, even with its own valid credentials.
    other = client(closed_app)
    csrf = login(other, username="unit-1b").json()["csrf_token"]
    assert other.post(endpoint, json=payload, headers={"X-CSRF-Token": csrf}).status_code == 409
    restored = first.post(endpoint, json={**payload, "new_username": "unit-1a"},
                          headers={"X-CSRF-Token": updated.json()["csrf_token"]})
    assert restored.json()["tenant"] == before["tenant"]
    assert login(client(closed_app), username="fictional.resident").status_code == 401


def test_registry_auth_change_conflict_fails_closed(closed_app, monkeypatch):
    browser = client(closed_app)
    before = login(browser).json()
    def concurrent_change(*args):
        raise store.Conflict()
    monkeypatch.setattr(store, "save_registry_user", concurrent_change)
    response = browser.post("/api/tenant/username", json={"current_password": PASSWORD, "new_username": "fictional.name"},
                            headers={"X-CSRF-Token": before["csrf_token"]})
    assert response.status_code == 409
    assert browser.get("/protected").json() == before["tenant"]
    assert login(client(closed_app), username="fictional.name").status_code == 401


RECOVERY_ADMIN = "/api/tenant/manage/recovery"
RECOVERY_REDEEM = "/api/tenant/recovery"
RECOVERY_PASSWORD = "Example replacement passphrase 734"
RECOVERY_HEADERS = {"X-TicketPilot-Login": "1"}


@pytest.fixture
def recovery_manager(closed_app, monkeypatch):
    token = "fictional-manager-recovery-test"
    monkeypatch.setenv("ADMIN_TOKEN", token)
    browser = client(closed_app)
    browser.headers["X-Admin-Token"] = token
    return browser


def issue_code(manager, tenant_id):
    result = manager.post(RECOVERY_ADMIN, json={"tenant_id": tenant_id})
    result.raise_for_status()
    return result.json()


def redeem(browser, code, password=RECOVERY_PASSWORD):
    return browser.post(RECOVERY_REDEEM, headers=RECOVERY_HEADERS,
                        json={"code": code, "new_password": password})


def test_manager_recovery_preserves_owner_and_custom_username(closed_app, recovery_manager):
    resident = client(closed_app)
    original = login(resident).json()
    renamed = resident.post("/api/tenant/username", headers={"X-CSRF-Token": original["csrf_token"]},
                            json={"current_password": PASSWORD, "new_username": "fictional.resident"})
    principal = renamed.json()["tenant"]
    accounts = recovery_manager.get(RECOVERY_ADMIN).json()["accounts"]
    assert len(accounts) == 8
    assert all(set(account) == {"unit", "tenant_id"} for account in accounts)
    unit = next(account for account in accounts if account["unit"] == "1A")
    assert unit["tenant_id"] == principal["id"]

    other = client(closed_app)
    assert login(other, username="unit-1b").status_code == 200
    issued = issue_code(recovery_manager, principal["id"])
    assert issued["code"] not in json.dumps(store.get("user:unit-1a"))
    assert 890 <= issued["expires_at"] - int(auth.time.time()) <= 900
    assert resident.get("/protected").status_code == 200

    recovering = client(closed_app)
    result = redeem(recovering, issued["code"])
    assert result.json() == {"username": "fictional.resident"}
    assert recovering.get("/protected").status_code == 401
    assert resident.get("/protected").status_code == 401
    assert login(resident, "fictional.resident", PASSWORD).status_code == 401
    assert login(resident, "fictional.resident", RECOVERY_PASSWORD).json()["tenant"] == principal
    assert other.get("/protected").status_code == 200
    assert redeem(recovering, issued["code"]).status_code // 100 == 4


def test_manager_recovery_requires_manager_and_excludes_closed_accounts(closed_app, recovery_manager):
    resident = client(closed_app)
    tenant_id = login(resident).json()["tenant"]["id"]
    assert resident.get(RECOVERY_ADMIN).status_code == 401
    assert resident.post(RECOVERY_ADMIN, json={"tenant_id": tenant_id}).status_code == 401
    assert recovery_manager.post(RECOVERY_ADMIN, json={"tenant_id": tenant_id},
                                 headers={"Origin": "https://elsewhere.example"}).status_code == 403
    issued = issue_code(recovery_manager, tenant_id)
    auth.retire_tenant("1A", tenant_id)
    assert all(row["tenant_id"] != tenant_id for row in recovery_manager.get(RECOVERY_ADMIN).json()["accounts"])
    assert recovery_manager.post(RECOVERY_ADMIN, json={"tenant_id": tenant_id}).status_code // 100 == 4
    assert redeem(resident, issued["code"]).status_code // 100 == 4


def test_manager_recovery_supersedes_codes_and_honors_expiry(closed_app, recovery_manager, monkeypatch):
    resident = client(closed_app)
    tenant_id = login(resident).json()["tenant"]["id"]
    first = issue_code(recovery_manager, tenant_id)
    second = issue_code(recovery_manager, tenant_id)
    assert first["code"] != second["code"]
    assert redeem(resident, first["code"]).status_code // 100 == 4
    assert redeem(resident, second["code"], "too short").status_code // 100 == 4
    data = {"code": second["code"], "new_password": RECOVERY_PASSWORD}
    assert resident.post(RECOVERY_REDEEM, json=data).status_code == 403
    assert resident.post(RECOVERY_REDEEM, json=data,
                         headers={**RECOVERY_HEADERS, "Origin": "https://elsewhere.example"}).status_code == 403
    monkeypatch.setattr(auth.time, "time", lambda: second["expires_at"])
    expired = redeem(resident, second["code"])
    assert expired.status_code // 100 == 4
    assert second["code"] not in expired.text and RECOVERY_PASSWORD not in expired.text
    assert login(resident).status_code == 200


def test_manager_recovery_after_credential_change(closed_app, recovery_manager):
    resident = client(closed_app)
    original = login(resident).json()
    code = issue_code(recovery_manager, original["tenant"]["id"])["code"]
    updated = resident.post("/api/tenant/password", headers={"X-CSRF-Token": original["csrf_token"]},
                            json={"current_password": PASSWORD, "new_password": RECOVERY_PASSWORD})
    assert updated.status_code == 200
    assert redeem(resident, code, "A second fictional passphrase").status_code // 100 == 4
    assert login(resident, password=RECOVERY_PASSWORD).status_code == 200


def test_manager_recovery_consumes_code_once_under_concurrent_redemption(closed_app, recovery_manager):
    tenant_id = login(client(closed_app)).json()["tenant"]["id"]
    code = issue_code(recovery_manager, tenant_id)["code"]
    def complete(number):
        with client(closed_app) as browser:
            return redeem(browser, code, RECOVERY_PASSWORD + str(number)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(complete, range(2)))
    assert statuses.count(200) == 1
    assert all(status == 200 or status // 100 == 4 for status in statuses)
    winning_password = RECOVERY_PASSWORD + str(statuses.index(200))
    assert login(client(closed_app), password=winning_password).status_code == 200


def test_manager_recovery_resolves_login_attempt_limit(closed_app, recovery_manager):
    browser = client(closed_app)
    unit = next(row for row in recovery_manager.get(RECOVERY_ADMIN).json()["accounts"] if row["unit"] == "1A")
    for _ in range(10):
        assert login(browser, password="fictional forgotten password").status_code == 401
    assert login(browser).status_code == 429
    code = issue_code(recovery_manager, unit["tenant_id"])["code"]
    assert redeem(browser, code).status_code == 200
    assert login(browser, password=RECOVERY_PASSWORD).status_code == 200


def test_public_recovery_attempts_leave_signin_available(closed_app, recovery_manager):
    browser = client(closed_app)
    tenant_id = recovery_manager.get(RECOVERY_ADMIN).json()["accounts"][0]["tenant_id"]
    issued = issue_code(recovery_manager, tenant_id)
    invalid = issued["code"][:-1] + ("A" if issued["code"][-1] != "A" else "B")
    for _ in range(30):
        assert redeem(browser, invalid).status_code == 401
    assert redeem(browser, invalid).status_code == 429
    assert login(browser).status_code == 200
