"""Read service-wide AWS Lambda metrics using the portal's execution role."""

from datetime import datetime, timedelta
from functools import lru_cache
import math
import os
import re
from typing import NamedTuple

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


class Metric(NamedTuple):
    name: str
    statistic: str
    label: str
    unit: str
    summary: str


PORTAL_METRICS = {
    "requests": Metric("UrlRequestCount", "Sum", "HTTP requests", "count", "sum"),
    "server_errors": Metric("Url5xxCount", "Sum", "HTTP 5xx responses", "count", "sum"),
    "invocations": Metric("Invocations", "Sum", "Lambda invocations", "count", "sum"),
    "function_errors": Metric("Errors", "Sum", "Lambda function errors", "count", "sum"),
    "throttles": Metric("Throttles", "Sum", "Lambda throttles", "count", "sum"),
    "duration_p95": Metric("Duration", "p95", "Lambda duration p95", "ms", "peak"),
    "concurrency": Metric("ConcurrentExecutions", "Maximum", "Concurrent executions", "instances", "peak"),
}
RETENTION_METRICS = {
    "retention_runs": Metric("Invocations", "Sum", "Retention invocations", "count", "sum"),
    "retention_errors": Metric("Errors", "Sum", "Retention function errors", "count", "sum"),
}
FUNCTION_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


@lru_cache(maxsize=1)
def _client(region: str):
    return boto3.session.Session().client(
        "cloudwatch",
        region_name=region,
        config=Config(
            connect_timeout=2,
            read_timeout=3,
            retries={"mode": "standard", "total_max_attempts": 2},
            ignore_configured_endpoint_urls=True,
        ),
    )


def _query(key: str, function: str, metric: Metric, period: int) -> dict:
    return {
        "Id": key,
        "MetricStat": {
            "Metric": {
                "Namespace": "AWS/Lambda",
                "MetricName": metric.name,
                "Dimensions": [{"Name": "FunctionName", "Value": function}],
            },
            "Period": period,
            "Stat": metric.statistic,
        },
        "ReturnData": True,
    }


def _points(row: dict, start: datetime, end: datetime) -> list:
    timestamps, values = row.get("Timestamps", []), row.get("Values", [])
    if len(timestamps) != len(values) or any(not math.isfinite(value) for value in values):
        raise RuntimeError("Invalid CloudWatch metric data")
    return sorted([int(timestamp.timestamp()), value]
                  for timestamp, value in zip(timestamps, values, strict=True)
                  if start <= timestamp < end)


def collect(start: datetime, end: datetime, period: int) -> list[dict]:
    """Return aligned native metric series. Missing observations stay empty."""
    function = os.getenv("AWS_LAMBDA_FUNCTION_NAME", "")
    region = os.getenv("AWS_REGION", "")
    retention = os.getenv("OBSERVABILITY_RETENTION_FUNCTION", "")
    if not region or not FUNCTION_PATTERN.fullmatch(function) or (
        retention and not FUNCTION_PATTERN.fullmatch(retention)
    ):
        raise RuntimeError("CloudWatch observability is not configured")
    if period not in (300, 900) or not timedelta(0) < end - start <= timedelta(days=1):
        raise RuntimeError("CloudWatch time window is out of range")

    metrics = PORTAL_METRICS.copy()
    queries = [_query(key, function, metric, period) for key, metric in PORTAL_METRICS.items()]
    if retention:
        metrics.update(RETENTION_METRICS)
        queries.extend(_query(key, retention, metric, period) for key, metric in RETENTION_METRICS.items())
    try:
        result = _client(region).get_metric_data(
            MetricDataQueries=queries, StartTime=start, EndTime=end,
            ScanBy="TimestampAscending", MaxDatapoints=1000,
        )
    except (BotoCoreError, ClientError) as exc:
        raise RuntimeError("CloudWatch metrics are unavailable") from exc

    rows = {row["Id"]: row for row in result.get("MetricDataResults", [])}
    # Bounded requests fit on one page. Never turn a partial response into zero.
    if result.get("NextToken") or rows.keys() != metrics.keys() or any(
        row.get("StatusCode") != "Complete" for row in rows.values()
    ):
        raise RuntimeError("Incomplete CloudWatch metric response")
    points = {key: _points(rows[key], start, end) for key in metrics}
    # A successfully retrieved error series can omit zero-valued buckets.
    # Only infer zero if CloudWatch recorded HTTP traffic in the same bucket.
    errors = dict(points["server_errors"])
    for stamp, count in points["requests"]:
        if count > 0:
            errors.setdefault(stamp, 0)
    points["server_errors"] = [[stamp, count] for stamp, count in sorted(errors.items())]
    return [
        {"id": key, "label": metric.label, "unit": metric.unit, "summary": metric.summary, "points": points[key]}
        for key, metric in metrics.items()
    ]
