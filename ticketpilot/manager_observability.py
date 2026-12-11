"""Private, bounded metrics summaries for the deployment serving the manager."""
from datetime import datetime, timezone
from threading import Lock
from time import monotonic, process_time, time
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from prometheus_client import PROCESS_COLLECTOR

from ticketpilot import storage
from ticketpilot.apartments import manager
from ticketpilot.observability import REQUESTS

Window = Literal["1h", "6h", "24h"]
WINDOWS = {"1h": (3600, 300), "6h": (21600, 300), "24h": (86400, 900)}
SOURCES = {
    "dynamodb": ("aws", "Amazon CloudWatch", 120),
    "firestore": ("gcp", "Google Cloud Monitoring", 300),
}
CACHE_SECONDS = 90
RETRY_SECONDS = 20
_locks = {(backend, window): Lock() for backend in SOURCES for window in WINDOWS}
_cache = {}
router = APIRouter(prefix="/api/apartments/manage", tags=["Manager observability"])


def _local_snapshot():
    instant = int(time())
    totals = {"requests": 0, "server_errors": 0}
    for metric in REQUESTS.collect():
        for sample in metric.samples:
            if sample.name == "ticketpilot_http_requests_total":
                totals["requests"] += int(sample.value)
                if sample.labels.get("status", "").startswith("5"):
                    totals["server_errors"] += int(sample.value)
    definitions = [
        ("requests", "Requests since process start", "count", totals["requests"]),
        ("server_errors", "Server errors since process start", "count", totals["server_errors"]),
        ("cpu_time", "CPU time since process start", "seconds", process_time()),
    ]
    for metric in PROCESS_COLLECTOR.collect():
        if metric.name == "process_resident_memory_bytes":
            definitions.append(("resident_memory", "Process memory", "MiB", metric.samples[0].value / 1024**2))
    series = [{"id": key, "label": label, "unit": unit, "summary": "latest", "points": [[instant, value]]}
              for key, label, unit, value in definitions]
    return {"provider": "local", "source": "Local application", "start": instant, "end": instant,
            "period": 0, "series": series}


def _provider_summary(backend, window):
    provider, source, delay = SOURCES[backend]
    duration, period = WINDOWS[window]
    end = (int(time()) - delay) // period * period
    start = end - duration
    if provider == "aws":
        from ticketpilot.observability_aws import collect
    else:
        from ticketpilot.observability_gcp import collect
    series = collect(datetime.fromtimestamp(start, timezone.utc), datetime.fromtimestamp(end, timezone.utc), period)
    return {"provider": provider, "source": source, "start": start, "end": end, "period": period, "series": series}


def _unavailable():
    return HTTPException(503, "Deployment metrics are temporarily unavailable.",
                         headers={"Retry-After": str(RETRY_SECONDS), "Cache-Control": "no-store"})


@router.get("/observability")
def deployment_metrics(window: Window = "6h", x_admin_token: Annotated[str | None, Header()] = None):
    # Validate access before serving cached data or querying a provider.
    manager(x_admin_token if x_admin_token and x_admin_token.isascii() else None)
    backend = storage.mode()
    if backend == "sqlite":
        return _local_snapshot()

    key = (backend, window)
    lock = _locks[key]
    if not lock.acquire(timeout=1):
        raise HTTPException(429, "Deployment metrics are already refreshing.",
                            headers={"Retry-After": "5", "Cache-Control": "no-store"})
    try:
        expires, payload = _cache.get(key, (0, None))
        if monotonic() >= expires:
            try:
                payload = _provider_summary(backend, window)
            except RuntimeError:
                _cache[key] = (monotonic() + RETRY_SECONDS, None)
                raise _unavailable() from None
            _cache[key] = (monotonic() + CACHE_SECONDS, payload)
        if payload is None:
            raise _unavailable()
        return payload
    finally:
        lock.release()
