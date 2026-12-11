from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from botocore.exceptions import ClientError
import pytest

from ticketpilot import observability_aws as metrics


START = datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc)
END = START + timedelta(hours=1)


@pytest.fixture
def cloudwatch(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "tenant-portal")
    monkeypatch.setenv("AWS_REGION", "ap-southeast-1")
    monkeypatch.setenv("OBSERVABILITY_RETENTION_FUNCTION", "tenant-retention")
    client = Mock()
    monkeypatch.setattr(metrics, "_client", lambda region: client)
    rows = {key: {"Id": key, "StatusCode": "Complete", "Timestamps": [], "Values": []}
            for key in (metrics.PORTAL_METRICS | metrics.RETENTION_METRICS)}
    client.get_metric_data.return_value = {"MetricDataResults": list(rows.values())}
    return client, rows


def test_cloudwatch_uses_only_known_lambda_functions_and_disambiguates_errors(cloudwatch):
    client, rows = cloudwatch
    invocation = START + timedelta(minutes=5)
    healthy = START + timedelta(minutes=10)
    rows["server_errors"].update(Timestamps=[invocation, START, END], Values=[2, 0, 999])
    rows["requests"].update(Timestamps=[invocation, healthy], Values=[4, 3])
    rows["function_errors"].update(Timestamps=[invocation], Values=[1])
    series = {item["id"]: item for item in metrics.collect(START, END, 300)}
    call = client.get_metric_data.call_args.kwargs
    assert call["StartTime"] == START
    assert call["EndTime"] == END
    assert client.get_metric_data.call_count == 1
    queries = {query["Id"]: query["MetricStat"] for query in call["MetricDataQueries"]}
    assert queries["server_errors"]["Metric"] == {
        "Namespace": "AWS/Lambda", "MetricName": "Url5xxCount",
        "Dimensions": [{"Name": "FunctionName", "Value": "tenant-portal"}],
    }
    assert queries["function_errors"]["Metric"]["MetricName"] == "Errors"
    assert queries["retention_errors"]["Metric"]["Dimensions"] == [
        {"Name": "FunctionName", "Value": "tenant-retention"},
    ]
    assert queries["duration_p95"]["Stat"] == "p95"
    assert series["duration_p95"]["summary"] == "peak"
    assert series["throttles"]["points"] == []
    assert series["server_errors"]["points"] == [
        [int(START.timestamp()), 0], [int(invocation.timestamp()), 2], [int(healthy.timestamp()), 0],
    ]
    assert series["function_errors"]["points"] == [[int(invocation.timestamp()), 1]]


def test_missing_or_partial_cloudwatch_result_is_unavailable(cloudwatch):
    _, rows = cloudwatch
    rows["requests"]["StatusCode"] = "PartialData"
    with pytest.raises(RuntimeError, match="Incomplete"):
        metrics.collect(START, END, 300)


def test_failed_cloudwatch_read_does_not_return_provider_detail(cloudwatch):
    client, _ = cloudwatch
    client.get_metric_data.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "private provider detail"}}, "GetMetricData",
    )
    with pytest.raises(RuntimeError, match="^CloudWatch metrics are unavailable$"):
        metrics.collect(START, END, 300)
