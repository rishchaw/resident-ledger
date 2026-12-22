# Resident Ledger

[![CI](https://github.com/rishchaw/resident-ledger/actions/workflows/ci.yml/badge.svg)](https://github.com/rishchaw/resident-ledger/actions/workflows/ci.yml)

Resident Ledger brings service requests, rent schedules, lease records and private tenant documents into one workspace for an eight-unit apartment building. Residents use a mobile-friendly English/Filipino portal. Management can follow up on repairs, track due dates and find the page of a scanned agreement that answers a question.

The `TICKETPILOT.cmd` launcher, Python package and cloud resources retain their original identifiers so existing deployments can continue to use the same URLs, records and Terraform state.

<a href="docs/images/tenant-login.png"><img src="docs/images/tenant-login.png" width="840" alt="Resident Ledger tenant sign-in page with English and Filipino language options" /></a>

## Application

- Eight approved tenant accounts with unit-scoped access and manager-assisted password recovery. [Tenant access guide](docs/TENANT_ACCESS.md#help-a-tenant-who-forgot-their-password)
- Private concern tracking, tenant replies and reopening after a resolution.
- A searchable concern queue with quick filters for urgent and new reports. Managers can assign work, post tenant updates and keep separate internal notes.
- Manager-only per-unit rent rates, contract dates and monthly payment timelines, including full and partial payments.
- Configurable SMTP reminder digests for rent due dates, overdue balances and lease milestones.
- Tenant and manager scan uploads with owner-scoped downloads, manager-controlled sharing, credential changes and occupant handover.
- A manager-only document assistant retrieves cited pages across active and former tenancies. A retention worker removes expired scans and their search text. [Document vault guide](docs/TENANT_DOCUMENTS.md)
- Embedded manager charts for CloudWatch and Cloud Monitoring deployment metrics. [Observability](docs/OBSERVABILITY.md#manager-dashboard)
- Versioned writes that reject conflicting updates and preserve concurrent changes.

The rent tracker records payments received outside the application. Email reminders require private SMTP configuration and an enabled scheduler. [Rent and lease guide](docs/RENT_TRACKER.md)

<details>
<summary>View tenant and manager screens</summary>

Screenshots use fictional concerns, leases and payments from the isolated browser test.

**Tenant concern form in Filipino / Taglish**

<a href="docs/images/tenant-mobile.png"><img src="docs/images/tenant-mobile.png" width="358" alt="Mobile tenant concern form in Filipino and Taglish" /></a>

**Manager concern queue**

<a href="docs/images/manager-dashboard.png"><img src="docs/images/manager-dashboard.png" width="840" alt="Manager dashboard with tool navigation, concern counts and queue filters" /></a>

**Manager rent and lease tracker**

<a href="docs/images/rent-tracker.png"><img src="docs/images/rent-tracker.png" width="840" alt="Rent and lease tracker showing a monthly payment timeline" /></a>

</details>

## Video walkthrough

[![Resident Ledger document assistant with a cited lease page](docs/images/resident-ledger-demo.png)](https://github.com/rishchaw/resident-ledger/releases/download/v2.1.0/resident-ledger-demo.mp4)

The captioned v2.1 walkthrough shows an earlier layout. It uses a fictional building and shows tenant uploads, the manager queue, rent schedules, page citations and scan removal.

## Architecture

A shared FastAPI application implements the workflow and authorization rules. Environment-specific adapters supply persistence and cloud entry points.

### AWS deployment

```mermaid
flowchart TB
    Browser["Tenant or manager browser"] --> Endpoint
    subgraph AWS["AWS Singapore · ap-southeast-1"]
        Endpoint["Lambda Function URL"] --> App["Lambda container<br/>Mangum + FastAPI"]
        App --> Store[("DynamoDB<br/>Concerns, sessions and rent records")]
        App -->|"Execution role"| Secrets["SSM Parameter Store<br/>Runtime tokens"]
        Registry["Amazon ECR"] -->|"Image digest"| App
        App -->|Private scans and OCR| Vault[("Private S3 bucket")]
        Schedule["EventBridge daily schedule"] --> Worker["Retention Lambda"] --> Vault
        App -.->|Optional cited summaries| Model["Regional Bedrock model"]
        App --> Logs["Amazon CloudWatch<br/>Logs and metrics"]
    end
    Deploy["Terraform<br/>Bootstrap and app"] -.-> App
    Monitor["Local Prometheus + Grafana"] -.->|"Optional authenticated metrics scrape"| Endpoint
```

The Lambda execution role grants access to DynamoDB and the runtime parameters. [AWS architecture and rationale](docs/ARCHITECTURE_AWS.md)

### GCP deployment

```mermaid
flowchart TB
    Browser["Tenant or manager browser"] --> Endpoint
    subgraph GCP["Google Cloud Singapore · asia-southeast1"]
        Endpoint["Cloud Run HTTPS URL"] --> App["Cloud Run container<br/>Uvicorn + FastAPI"]
        App --> Store[("Firestore<br/>Concerns, sessions and rent records")]
        Secrets["Secret Manager<br/>Runtime tokens"] -->|"Attached service account"| App
        Registry["Artifact Registry"] -->|"Image digest"| App
        App -->|Private scans and OCR| Vault[("Private Cloud Storage bucket")]
        Schedule["Cloud Scheduler"] --> Worker["Retention Cloud Run Job"] --> Vault
        App -.->|Optional cited summaries| Model["Regional Vertex AI model"]
        App --> Logs["Cloud Logging and Cloud Monitoring"]
    end
    Deploy["Terraform<br/>Bootstrap and app"] -.-> App
    Monitor["Local Prometheus + Grafana"] -.->|"Optional authenticated metrics scrape"| Endpoint
```

The Cloud Run service account grants application access to Firestore and Secret Manager. [GCP architecture and rationale](docs/ARCHITECTURE_GCP.md)

### Component comparison

| Component | AWS | GCP | Local |
| --- | --- | --- | --- |
| Application runtime | Lambda container and Function URL | Cloud Run and Uvicorn | Docker Compose or kind |
| Persistent records | DynamoDB | Firestore | SQLite |
| Scans and searchable text | Private S3 + scheduled Lambda | Private Cloud Storage + scheduled Cloud Run Job | Encrypted local vault |
| Runtime identity | IAM execution role | Attached service account | Local fixture configuration |
| Secrets | SSM Parameter Store | Secret Manager | Ignored environment/secret files |
| Images | ECR | Artifact Registry | Docker image store |
| Infrastructure | Separate Terraform bootstrap/application roots | Separate Terraform bootstrap/application roots | Compose and Kustomize |
| Service telemetry | CloudWatch | Cloud Monitoring and Logging | Prometheus and Grafana |

AWS and GCP keep their own records and tenant accounts. The launcher checks that the other provider is paused before deploying or starting a service. Deployments promote validated images by immutable digest. The separate kind deployment runs locally and in CI. [Design decisions](docs/CLOUD_PORTABILITY.md)

## Engineering controls

Tenant access combines Argon2id password verification, revocable server-side sessions, CSRF validation, immutable ownership and private tracking keys. Storage adapters preserve expected-version writes through SQLite conditions, DynamoDB condition expressions and Firestore transactions. [Access model](docs/TENANT_ACCESS.md)

GitHub Actions validates the application/browser workflow, Docker/monitoring/Lambda runtime, the GCP container with a real Firestore emulator, local Kubernetes integration and Terraform configuration. Source exports filter credentials, generated state and local notes. [CI and release process](docs/CI_CD.md) · [Validation evidence](docs/VALIDATION.md)

Dated deployment evidence and workload checks are recorded separately for AWS, GCP, Docker and kind. [Deployment status](docs/DEPLOYMENT_STATUS.md)

## Run locally

From a checkout of this repository, create the Python environment and local configuration.

```bash
python -m venv .venv
# Use .venv/Scripts/python.exe on Windows.
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python scripts/setup_local.py
docker compose --profile local up --build -d
```

Provision the local tenant registry before signing in. The [tenant access guide](docs/TENANT_ACCESS.md) covers unit configuration and local account setup. The application binds to `localhost:8080`, Prometheus to `localhost:9090` and Grafana to `localhost:3000`.

On Windows, `TICKETPILOT.cmd` provides explicit start, stop, status, redeploy and monitoring controls. [Setup and stack guide](docs/STACK_GUIDE.md) · [Operations](docs/OPERATIONS_QUICKSTART.md)

## Technical documentation

| Topic | Reference |
| --- | --- |
| Tenant and manager workflows | [Application behavior](docs/APARTMENT_USE_CASE.md) |
| Scanned contracts, private uploads, search and retention | [Tenant document vault](docs/TENANT_DOCUMENTS.md) |
| Rent rates, lease dates, payment history and email | [Rent and lease tracker](docs/RENT_TRACKER.md) |
| Component entry points and storage adapters | [Codebase map](docs/CODEBASE_USAGE.md) |
| Provider-specific deployment | [AWS](docs/aws/README.txt) · [GCP](docs/gcp/README.txt) |
| Local Kubernetes and persistence | [kind deployment](docs/KUBERNETES.md) |
| HTTP latency method and measured data | [Benchmarks](docs/CLOUD_BENCHMARKS.md) |
| Service metrics, monitoring internals and alert rules | [Observability](docs/OBSERVABILITY.md) |

A separate IT support demonstration at `/demo` includes a NumPy-served classifier, TF-IDF runbook retrieval and an optional Bedrock generation adapter. The apartment workflow uses fixed bilingual intake guidance. Hosted paid generation is disabled. [Retrieval implementation and validation scope](docs/RAG_IMPLEMENTATION.md)
