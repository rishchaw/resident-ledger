"""Exercise the same-origin manager metrics API without querying a cloud account."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from ticketpilot import manager_observability as telemetry
from ticketpilot.api import app

PATH = "/api/apartments/manage/observability"
AUTH = {"X-Admin-Token": "fictional-observability-manager"}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", AUTH["X-Admin-Token"])
    monkeypatch.setattr(telemetry, "_cache", {})


def request(**kwargs):
    with TestClient(app) as browser:
        return browser.get(PATH, **kwargs)


@pytest.mark.parametrize("headers", [{}, {"X-Admin-Token": "wrong"}, {"Authorization": "Bearer fictional-scrape-token"}])
def test_observability_denies_without_manager_code(monkeypatch, headers):
    monkeypatch.setenv("STORAGE_MODE", "dynamodb")
    def unexpected(*args):
        pytest.fail("Anonymous users must not trigger provider queries")
    monkeypatch.setattr(telemetry, "_provider_summary", unexpected)
    response = request(headers=headers)
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_embedded_local_snapshot_without_external_dependencies(monkeypatch):
    monkeypatch.setenv("STORAGE_MODE", "sqlite")
    response = request(headers=AUTH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["source"] == "Local application" and result["provider"] == "local"
    assert result["period"] == 0
    assert result["end"] == result["start"]
    assert {row["id"] for row in result["series"]} >= {"requests", "server_errors", "cpu_time"}
    assert all(row["points"][0][0] == result["end"] for row in result["series"])
    assert AUTH["X-Admin-Token"] not in response.text


@pytest.mark.parametrize(("backend", "provider", "source", "module", "delay"), [
    ("dynamodb", "aws", "Amazon CloudWatch", "observability_aws", 120),
    ("firestore", "gcp", "Google Cloud Monitoring", "observability_gcp", 300),
])
def test_metrics_are_scoped_to_serving_backend_and_cached(monkeypatch, backend, provider, source, module, delay):
    monkeypatch.setenv("STORAGE_MODE", backend)
    from importlib import import_module
    integration = import_module("ticketpilot." + module)
    start = 1800000200
    calls = []
    monkeypatch.setattr(telemetry, "time", lambda: start)
    def collect(begin, end, period):
        calls.append((int(begin.timestamp()), int(end.timestamp()), period))
        return [{"id": "requests", "label": "Requests", "unit": "count", "summary": "sum", "points": []}]
    monkeypatch.setattr(integration, "collect", collect)

    expected_end = (start - delay) // 900 * 900
    invalid = request(params={"window": "31d"}, headers=AUTH)
    assert invalid.status_code == 422 and calls == []
    first = request(params={"window": "24h"}, headers=AUTH)
    result = first.json()
    assert first.status_code == 200
    assert result["source"] == source and result["provider"] == provider
    assert result["start"] == expected_end - 86400 and result["end"] == expected_end and result["period"] == 900
    assert result["series"][0]["points"] == []
    assert request(params={"window": "24h"}, headers=AUTH).json() == result
    assert request(params={"window": "24h"}).status_code == 401
    assert len(calls) == 1
    assert request(params={"window": "1h"}, headers=AUTH).status_code == 200
    assert calls[-1][2] == 300 and len(calls) == 2


def test_provider_failure_is_sanitized_and_temporarily_backed_off(monkeypatch):
    monkeypatch.setenv("STORAGE_MODE", "dynamodb")
    calls = []
    def fail(*args):
        calls.append(1)
        raise RuntimeError("fictional private provider response")
    monkeypatch.setattr(telemetry, "_provider_summary", fail)

    for _ in range(2):
        response = request(headers=AUTH)
        assert response.status_code == 503
        assert response.headers["retry-after"] == "20"
        assert response.headers["cache-control"] == "no-store"
        assert "private provider response" not in response.text
    assert calls == [1]
    assert request(params={"window": "1h"}, headers=AUTH).status_code == 503
    assert calls == [1, 1]


def test_concurrent_refresh_does_not_duplicate_provider_reads(monkeypatch):
    monkeypatch.setenv("STORAGE_MODE", "dynamodb")
    started, release = Event(), Event()
    def blocked(*args):
        started.set()
        assert release.wait(10)
        return {"series": []}
    monkeypatch.setattr(telemetry, "_provider_summary", blocked)
    with ThreadPoolExecutor(max_workers=1) as executor:
        original = executor.submit(request, headers=AUTH)
        try:
            assert started.wait(5)
            duplicate = request(headers=AUTH)
            assert duplicate.status_code == 429 and duplicate.headers["retry-after"] == "5"
        finally:
            release.set()
        assert original.result().status_code == 200
