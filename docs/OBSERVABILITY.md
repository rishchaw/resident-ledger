# Observability

Five provisioned Grafana dashboards contain 80 panels. Prometheus scrapes the selected application and the two local monitoring services. Open Grafana at http://localhost:3000 and Prometheus at http://localhost:9090. The normal provider monitor-start command selects AWS or GCP.

| Dashboard | Panels | Measurements |
| --- | --- | --- |
| TicketPilot Service Health | 22 | Scrape health and coverage, HTTP traffic, status mix, server-error ratio, p50/p95/p99 latency, slow responses, templated routes, access rejections, rate limits, conflicts and IT retrieval/provider activity |
| TicketPilot Monitoring Health | 32 | Scrape freshness/volume, active alerts, Prometheus ingestion/storage/query/rule health, Grafana HTTP/datasource performance, database connections/waits and Go runtime/FD pressure |
| TicketPilot Resource Usage | 10 | Application and local process CPU, resident memory, scrape health and process uptime |
| TicketPilot Apartment Operations | 6 | Observed concern/reply/manager events and apartment API performance |
| TicketPilot AWS Operations | 10 | Existing API/AI diagnostics and optional CloudWatch exporter measurements |

Dashboard header links connect the service, monitoring and resource views. The application endpoint selector filters retained AWS/GCP/local history.

## Collection

The application exposes bearer-protected metrics. The normal cloud monitoring path scrapes every 300 seconds. Local application monitoring scrapes every 15 seconds. Shared local Prometheus/Grafana jobs scrape every 15 seconds with job-specific metric allowlists. These retain process, runtime and selected operational families.

Application labels use HTTP method, templated route, status and bounded operation/outcome values. Metrics exclude concern text, tenant identities, tracking keys, passwords and session values. Internal monitoring uses handler, status, datasource type and other operational labels.

## Reading the measurements

- HTTP rates and histogram estimates describe the observed application processes. Serverless process replacement or alternating environments affect counter continuity. Native cloud metrics provide the service-wide view.
- Successful scrapes over 24 hours means successful recorded attempts divided by recorded attempts. The adjacent sample count describes coverage. Periods while local monitoring is off are outside this denominator.
- Latency percentiles are histogram estimates of server processing. Low traffic makes tail percentiles imprecise. The 500 ms slow-response panel is an inspection threshold.
- Error ratios require observed traffic. Empty latency or ratio panels indicate insufficient observations. AI provider panels populate after explicitly enabled generation attempts.
- Authentication failures count HTTP 401/403 responses, including normal anonymous-access checks. HTTP 429 panels see application responses; platform-level throttling requires native cloud monitoring.
- Workflow counters cover events observed by the running process. The manager portal reads persisted concerns. Grafana database panels inspect Grafana's own local database.
- CPU at 100% means one CPU core. Resident memory describes the process. Application CPU is suppressed when a process-start change is observed in the rate window.
- Prometheus storage charts show blocks, WAL and head chunks separately. The retention setting primarily governs historical blocks. Query-stage means use summary sum/count, while histogram percentiles use bucket metrics.

## Alert evaluation

Twelve warning rules are evaluated in local Prometheus. View current pending/firing instances at http://localhost:9090/alerts. Notification delivery requires a separately configured receiver.

The rules cover application scrape failures and server errors, optional AWS exporter/Lambda errors, local monitoring scrape failures, failed Prometheus reloads, rule evaluation failures/missed iterations, WAL corruption, compaction failures, FD utilization above 80% and Grafana datasource server errors with measured traffic. Hold times and thresholds are defined in monitoring/prometheus/alerts.yml and should be reviewed against operational requirements.

## Validation

CI runs Prometheus configuration/rule checks and numerical fixtures for CPU continuity, HTTP error ratios and alert conditions. Fixtures include process replacement, healthy values, zero traffic and absent metrics. Container and kind validators check provisioning of all five dashboards. Dashboard fixtures remain isolated from live telemetry.

The operational views follow [Google SRE monitoring guidance](https://sre.google/sre-book/monitoring-distributed-systems/) and [Prometheus instrumentation guidance](https://prometheus.io/docs/practices/instrumentation/).
