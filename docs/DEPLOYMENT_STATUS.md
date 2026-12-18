# Deployment status

December 18, 2026 checkpoint. AWS Singapore is serving Resident Ledger with the updated scan reader, tenant vault, manager-assisted password recovery and embedded CloudWatch metrics. The two known GCP URLs continued to return HTTP 503 after the recorded pause. Authenticated status commands refresh these observations.

| Environment | Accepted configuration | Recorded validation | Retained state |
| --- | --- | --- | --- |
| AWS Singapore | Lambda, Function URL, private S3, EventBridge retention, DynamoDB, SSM and ECR | Live manager-only upload, byte-identical download, cited search and deletion passed with a fictional PDF. The separate retention worker returned successfully and its schedule was enabled. | Portal health HTTP 200. |
| GCP Singapore | Cloud Run, Firestore, Secret Manager and Artifact Registry | Eight native accounts and live protected tenant/manager workflow passed. Independent exact-ID Firestore reads confirmed two synthetic concerns, both cleaned up. | Manual scaling, zero instances and HTTP 503 at both recorded URLs. |
| Local Compose | SQLite application with optional Prometheus/Grafana | Browser workflow and monitoring acceptance recorded. | Stopped with persistent volumes retained. |
| Local kind | App, Prometheus, Grafana and a fictional SQLite PVC | Hosted CI exercised deployment, privacy, monitoring and restart persistence. | Owned demonstration cluster cleaned up. |

## Accepted application images

| Provider | Image digest |
| --- | --- |
| AWS | `sha256:3ac817570d07e3a6747d299acdf34b0a02fc323df517ffcb803b2965dea170c4` |
| GCP | `sha256:36361c401d556b44c608be7694afcd784399316e27e601f9a165d833f4209472` |

GCP revision `ticketpilot-apartments-00002-s9x` was Ready with 100% traffic during hosted acceptance. Its enabled configuration used 1 vCPU, 512 MiB and automatic min0/max1. The subsequent pause changed only the existing service's scaling configuration. Image, database, eight accounts, secrets and Terraform state were retained.

The December 10 release passed 513 local Python tests, real scan OCR, a fictional Chrome workflow, AWS Lambda emulation and Terraform validation. GCP’s container passed the Firestore emulator workflow. That hosted deployment retains its previous image while the updated GCP Terraform and container source are available in the repository. [Release CI](https://github.com/rishchaw/resident-ledger/actions/runs/48489001700)

The December 11 recovery release passed 521 local Python tests, the fictional mobile tenant and manager Chrome workflow, and Lambda emulation. Terraform updated the portal and retention Lambda to the same image digest. Live checks confirmed HTTP 200, both recovery screens and manager-only access to the recovery directory. End-to-end redemption used fictional local accounts. [Release CI](https://github.com/rishchaw/resident-ledger/actions/runs/48703817079)

The December 11 manager observability release passed 540 local Python tests, the Chrome manager workflow and the Lambda image check. The live AWS manager endpoint returned sample data for all nine CloudWatch series in the 24-hour view and denied anonymous requests. The GCP collector returned all six historical series through Cloud Monitoring. The paused GCP deployment retains its previous image.

The December 18 scan reader update passed 546 local Python tests and Lambda emulation. The live AWS manager portal accepted a fictional 4032 by 3024 image-only PDF with a passive opening view and an empty form dictionary. OCR returned the expected cited text, the downloaded original matched byte for byte, and deletion removed it from search. The Terraform plan updated the portal and retention Lambda images.

## Validation and release evidence

The November 19 full local regression passed 453 tests. All five hosted CI jobs passed for source `af4ec96` in [run 44530000339](https://github.com/rishchaw/resident-ledger/actions/runs/44530000339). Later commits have their own CI results in the repository's Actions history. [Validation matrix](VALIDATION.md) · [CI workflow](CI_CD.md)

The GCP public-endpoint baseline completed 60 measured requests with no measured failures. Warm-up policy, configuration, raw samples and measurement limits are recorded in [benchmarks](CLOUD_BENCHMARKS.md).

The optional live Bedrock trial returned an account-verification HTTP 403 and exercised retrieval fallback. Hosted paid generation remains disabled. [Retrieval and optional generation](RAG_IMPLEMENTATION.md)

## Operations

Run `TICKETPILOT.cmd` from the standalone checkout for explicit provider status, start, stop, redeploy and monitoring actions. The shared lifecycle guard checks the other provider before enabling a deployment. CLI authentication and private Terraform records are required for fresh authenticated observations.

A paused service retains billable storage and supporting resources. The GCP $10 budget is an alert target. AWS email-budget provisioning remains optional and requires an explicit recipient. [Operations guide](OPERATIONS_QUICKSTART.md) · [Provider lifecycle](PROVIDER_OPERATIONS.md)
