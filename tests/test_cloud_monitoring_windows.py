"""Rate windows must retain multiple observations at a five-minute cloud scrape."""
import json
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name,uid,panels", [("ticketpilot.json", "ticketpilot-aws", 10), ("apartments.json", "ticketpilot-apartments", 6)])
def test_provisioned_dashboard_rate_windows_support_300_second_scrapes(name, uid, panels):
    dashboard = json.loads((ROOT / "monitoring/grafana/dashboards" / name).read_text(encoding="utf-8"))
    assert dashboard["uid"] == uid and len(dashboard["panels"]) == panels
    rate_queries = [target["expr"] for panel in dashboard["panels"] for target in panel.get("targets", [])
                    if "rate(" in target.get("expr", "")]
    assert rate_queries
    assert all("[15m]" in query and "[5m]" not in query for query in rate_queries)


def test_server_error_alert_rate_window_supports_300_second_scrapes():
    import yaml
    document = yaml.safe_load((ROOT / "monitoring/prometheus/alerts.yml").read_text(encoding="utf-8"))
    rules = [rule for group in document["groups"] for rule in group["rules"]]
    alert = next(rule for rule in rules if rule["alert"] == "TicketPilotServerErrors")
    assert alert["expr"].count("[15m]") == 2 and "[5m]" not in alert["expr"]
    assert alert["for"] == "5m"


def test_resource_dashboard_uses_the_restart_aware_cpu_fixture():
    dashboard = json.loads((ROOT / "monitoring/grafana/dashboards/resources.json").read_text(encoding="utf-8"))
    fixture = json.loads((ROOT / "monitoring/prometheus/resources.test.yml").read_text(encoding="utf-8"))
    panel = next(panel for panel in dashboard["panels"] if panel["title"] == "Application process CPU")
    expression = panel["targets"][0]["expr"].replace("$application", ".*")
    assert expression == fixture["tests"][0]["promql_expr_test"][0]["expr"]


def test_service_error_ratio_matches_the_numerically_tested_expression():
    dashboard = json.loads((ROOT / "monitoring/grafana/dashboards/service-health.json").read_text(encoding="utf-8"))
    fixture = json.loads((ROOT / "monitoring/prometheus/dashboards.test.yml").read_text(encoding="utf-8"))
    panel = next(p for p in dashboard["panels"] if p["title"] == "HTTP server-error ratio (15m)")
    expression = panel["targets"][0]["expr"].replace("$application", "aws-test")
    assert expression == fixture["tests"][0]["promql_expr_test"][0]["expr"]
