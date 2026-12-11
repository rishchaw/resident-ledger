"""Read the current Cloud Run service's native metrics using its runtime ADC."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache
from math import isfinite
import os
import re
from threading import Lock
from typing import NamedTuple

_SCOPE = "https://www.googleapis.com/auth/monitoring.read"
_API = "https://monitoring.googleapis.com/v3"
_AUTH_LOCK = Lock()


class Metric(NamedTuple):
    id: str
    label: str
    metric: str
    unit: str
    summary: str
    aligner: str
    reducer: str
    extra_filter: str = ""
    scale: int = 1


_METRICS = (
    Metric("requests", "Requests", "request_count", "count", "sum", "ALIGN_SUM", "REDUCE_SUM"),
    Metric("http_5xx", "HTTP 5xx", "request_count", "count", "sum", "ALIGN_SUM", "REDUCE_SUM",
           ' AND metric.labels.response_code_class="5xx"'),
    # Align histogram counts before reducing across revisions and response codes.
    # Percentiles of the combined histogram retain the weight of each observation.
    Metric("latency_p95", "p95 request latency", "request_latencies", "ms", "peak", "ALIGN_SUM", "REDUCE_PERCENTILE_95"),
    Metric("cpu", "p95 CPU utilization", "container/cpu/utilizations", "percent", "latest", "ALIGN_SUM",
           "REDUCE_PERCENTILE_95", scale=100),
    Metric("memory", "p95 memory utilization", "container/memory/utilizations", "percent", "latest", "ALIGN_SUM",
           "REDUCE_PERCENTILE_95", scale=100),
    Metric("instances", "Average instances", "container/instance_count", "instances", "latest", "ALIGN_MEAN", "REDUCE_SUM"),
)


def _resource():
    project = os.getenv("GOOGLE_CLOUD_PROJECT", "")
    service = os.getenv("K_SERVICE", "")
    region = os.getenv("OBSERVABILITY_GCP_REGION", "")
    if (not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project)
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}[a-z0-9]", service)
            or not re.fullmatch(r"[a-z]+-[a-z]+[0-9]+", region)):
        raise RuntimeError("Cloud Run Monitoring requires the deployment project, service and region")
    return (f"{_API}/projects/{project}/timeSeries",
            f'project="{project}" AND resource.type="cloud_run_revision" '
            f'AND resource.labels.service_name="{service}" '
            f'AND resource.labels.location="{region}"')


@lru_cache(maxsize=1)
def _credentials():
    from google.auth import default

    credentials, _ = default(scopes=[_SCOPE])
    return credentials


def _authorization(endpoint):
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import Request
    from requests import RequestException, Session

    try:
        with Session() as session:
            transport = Request(session)

            def bounded_request(url, method="GET", body=None, headers=None, timeout=2, **kwargs):
                return transport(url, method, body, headers, timeout=min(timeout, 2), **kwargs)

            headers = {}
            # Prepare one header set before the parallel reads. ADC refresh updates mutable credentials.
            with _AUTH_LOCK:
                _credentials().before_request(bounded_request, "GET", endpoint, headers)
            return headers
    except (GoogleAuthError, RequestException):
        raise RuntimeError("Cloud Monitoring authentication failed") from None


def _points(payload, start, end, period, scale):
    if payload.get("nextPageToken") or payload.get("unreachable") or payload.get("executionErrors"):
        raise RuntimeError("Cloud Monitoring returned incomplete data")
    series = payload.get("timeSeries", [])
    if len(series) > 1:
        raise RuntimeError("Cloud Monitoring returned unexpected series")
    values = {}
    first, last = int(start.timestamp()), int(end.timestamp())
    for point in series[0]["points"] if series else ():
        # Monitoring timestamps the end of a bucket. The portal charts use its start.
        stamp = int(datetime.fromisoformat(point["interval"]["endTime"].replace("Z", "+00:00")).timestamp()) - period
        value = point["value"]
        number = float(value["doubleValue"]) if "doubleValue" in value else int(value["int64Value"])
        if not first <= stamp < last or (stamp - first) % period or stamp in values:
            raise RuntimeError("Cloud Monitoring returned unexpected timestamps")
        scaled = number * scale
        if not isfinite(scaled) or scaled < 0:
            raise RuntimeError("Cloud Monitoring returned invalid metric values")
        values[stamp] = scaled
    return [[stamp, value] for stamp, value in sorted(values.items())]


def _read_metric(endpoint, headers, resource_filter, metric, start, end, period):
    from requests import RequestException, get

    params = {
        "filter": f'{resource_filter} AND metric.type="run.googleapis.com/{metric.metric}"{metric.extra_filter}',
        "interval.startTime": start.isoformat(),
        "interval.endTime": end.isoformat(),
        "aggregation.alignmentPeriod": f"{period}s",
        "aggregation.perSeriesAligner": metric.aligner,
        "aggregation.crossSeriesReducer": metric.reducer,
        "view": "FULL",
        "pageSize": 100,
    }
    try:
        with get(endpoint, params=params, headers=headers, timeout=(2, 3), allow_redirects=False) as response:
            if response.status_code != 200:
                raise RuntimeError("Cloud Monitoring could not read the Cloud Run metrics")
            points = _points(response.json(), start, end, period, metric.scale)
    except (RequestException, AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        raise RuntimeError("Cloud Monitoring returned unusable metric data") from None
    return {"id": metric.id, "label": metric.label, "unit": metric.unit, "summary": metric.summary, "points": points}


def collect(start: datetime, end: datetime, period: int) -> list[dict]:
    """Read service-wide Cloud Run metrics for a bounded, aligned chart range."""
    endpoint, resource_filter = _resource()
    headers = _authorization(endpoint)
    with ThreadPoolExecutor(max_workers=len(_METRICS)) as workers:
        def read(metric):
            return _read_metric(endpoint, headers, resource_filter, metric, start, end, period)

        results = list(workers.map(read, _METRICS))

    # In an observed request bucket, an absent error series means the filter found
    # no matching responses. Leave periods without request observations as gaps.
    requests, server_errors = results[:2]
    errors = dict(server_errors["points"])
    observed = {stamp for stamp, _ in requests["points"]} | errors.keys()
    server_errors["points"] = [[stamp, errors.get(stamp, 0)] for stamp in sorted(observed)]
    return results
