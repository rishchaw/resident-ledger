"""Cloud Monitoring request and completeness contracts on fictional data."""

from datetime import datetime, timedelta, timezone
from threading import Lock
from unittest.mock import MagicMock

import pytest

from ticketpilot import observability_gcp as gcp


START = datetime(2026, 1, 1, tzinfo=timezone.utc)
END = START + timedelta(hours=1)
PERIOD = 300


@pytest.fixture
def monitoring(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "example-tenant-portal")
    monkeypatch.setenv("K_SERVICE", "resident-ledger")
    monkeypatch.setenv("OBSERVABILITY_GCP_REGION", "asia-southeast1")
    monkeypatch.setattr(gcp, "_authorization", lambda _: {"Authorization": "synthetic token"})
    calls = []
    lock = Lock()

    def setup(payload, status=200):
        def get(endpoint, **kwargs):
            with lock:
                calls.append((endpoint, kwargs))
            response = MagicMock()
            response.__enter__.return_value = response
            response.status_code = status
            response.json.return_value = payload(kwargs["params"]["filter"])
            return response

        # Use a synthetic provider transport even when Google Cloud packages or credentials are available.
        monkeypatch.setattr("requests.get", get)
        return calls

    return setup


def point(minute, **value):
    return {"interval": {"endTime": (START + timedelta(minutes=minute)).isoformat()}, "value": value}


def test_monitors_only_current_cloud_run_service(monitoring):
    def payload(filter_value):
        if "response_code_class" in filter_value:
            return {}
        if "request_count" in filter_value:
            return {"timeSeries": [{"points": [point(15, int64Value="7"), point(5, int64Value="3")]}]}
        return {"timeSeries": [{"points": [point(5, doubleValue=0.25)]}]}

    calls = monitoring(payload)
    series = {metric["id"]: metric for metric in gcp.collect(START, END, PERIOD)}
    assert set(series) == {"requests", "http_5xx", "latency_p95", "cpu", "memory", "instances"}
    assert len(calls) == len(series)
    since = int(START.timestamp())
    assert series["requests"]["points"] == [[since, 3], [since + 600, 7]]
    assert series["http_5xx"]["points"] == [[since, 0], [since + 600, 0]]
    assert series["cpu"]["points"] == [[since, 25]]
    assert series["memory"]["points"] == [[since, 25]]
    assert series["latency_p95"]["points"] == [[since, 0.25]]
    for endpoint, call in calls:
        assert endpoint == "https://monitoring.googleapis.com/v3/projects/example-tenant-portal/timeSeries"
        params = call["params"]
        assert 'project="example-tenant-portal"' in params["filter"]
        assert 'resource.type="cloud_run_revision"' in params["filter"]
        assert 'resource.labels.service_name="resident-ledger"' in params["filter"]
        assert 'resource.labels.location="asia-southeast1"' in params["filter"]
        assert params["aggregation.alignmentPeriod"] == "300s"
        if "request_latencies" in params["filter"]:
            assert params["aggregation.perSeriesAligner"] == "ALIGN_SUM"
            assert params["aggregation.crossSeriesReducer"] == "REDUCE_PERCENTILE_95"
        assert call["allow_redirects"] is False


def test_empty_cloud_run_service_has_no_data(monitoring):
    monitoring(lambda _: {})
    assert all(metric["points"] == [] for metric in gcp.collect(START, END, PERIOD))


@pytest.mark.parametrize("partial", [{"nextPageToken": "partial"}, {"unreachable": ["region"]},
                                     {"executionErrors": [{"code": 5}]}])
def test_partial_metrics_fail_the_snapshot(monitoring, partial):
    monitoring(lambda filter_value: partial if "cpu" in filter_value else {})
    with pytest.raises(RuntimeError, match="incomplete data"):
        gcp.collect(START, END, PERIOD)


def test_monitoring_errors_do_not_expose_provider_response(monitoring):
    monitoring(lambda _: {"error": {"message": "private payload"}}, status=403)
    with pytest.raises(RuntimeError, match="could not read") as result:
        gcp.collect(START, END, PERIOD)
    assert "private payload" not in str(result.value)


def test_missing_scope_rejects_before_provider_contact(monkeypatch):
    monkeypatch.delenv("OBSERVABILITY_GCP_REGION", raising=False)
    with pytest.raises(RuntimeError, match="project, service and region"):
        gcp.collect(START, END, PERIOD)
