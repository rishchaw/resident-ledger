# Tenant documents

**Tenant portal.** Sign in and open **My documents**. Choose a readable PDF, JPG or PNG up to 3 MiB (PDFs can contain up to eight pages), then **Upload scan**. The file is linked to the signed-in occupant. The tenant and manager can download it. A tenant can remove their own uploads.

**Manager dashboard.** Unlock the dashboard and choose **Tenant documents**. Select the unit before uploading a contract, cheque or renewal letter. Manager uploads start private. Select **Share this file with the current tenant** to give that occupant read access. Confirm the unit and sharing choice before uploading. Choose **Download** to open an original through the authenticated application. **Remove** withdraws the original and its searchable text.

## If an upload is rejected

The portal accepts PDF, JPG or PNG up to 3 MiB. A PDF can have up to eight pages. A still JPEG or PNG can have up to 24 megapixels (6000 by 4000 pixels). The original is stored as uploaded, and the reader reduces image resolution for OCR.

- An encrypted PDF needs an unlocked copy.
- A PDF with an interactive form, external link or embedded file needs a static export. A local print-to-PDF copy often works. Keep the original separately if it carries a digital signature.
- A scan with no readable text needs a clearer, upright copy. Re-export a damaged PDF or split a long PDF into smaller files before trying again.

## Find a document

Open **Tenant documents** on the manager dashboard. In **Ask about tenant documents**, choose the unit and tenancy filters. A question can narrow the selection.

- **Browse files.** Select **List documents** or ask “What documents do I have?” or “Ano ang mga dokumento ko?” The list includes matching filenames, units, upload dates and tenancy status. It uses the catalog without opening scans or calling a model. An empty selection can mean there are no uploads, the filters exclude them, or the files have been removed.
- **Read one file.** Select **Summarize** beside an upload or ask “What is May Lease.jpg about?” Use the full filename with its extension. If multiple uploads share a name, choose the right row. The shortcut shows topics and up to four quoted passages from that file, with page numbers. It uses extracted text and cannot describe the visual contents of a photograph.
- **Check a clause.** Try “When does the lease for Unit 1A expire?” or “Magkano ang upa sa May Lease.jpg?” Open the citation to verify the wording, amounts and dates against the original. Scan quality and handwriting can affect the text. A missing match does not establish that a clause is absent.

Each question starts a fresh search on the current deployment. The catalog ranks up to 16 candidate files for a general text search. The page shows how many files it read. An exact filename or **Summarize** selects the file before this limit applies. English and Filipino rental terms, common synonyms and limited spelling correction help match the text. The application checks the sources again before returning the result. No external vector database is required. Chat history and generated answers are not saved.

**Optional model-generated answers.** An operator can set `document_rag_model` in that provider’s private Terraform app settings to a supported, already-authorized direct model in Singapore. The default is an empty string. Verify regional availability, model terms, prompt logging, data handling and price before opting in. AWS grants InvokeModel on the selected regional foundation model. GCP enables the Vertex prediction API and grants prediction access to the application identity. The manager must also select the generation checkbox for each request. The model receives the question and short retrieved quotations with unit/status labels. If generation fails or returns invalid citation numbers, the manager receives source excerpts. The application limits generation requests to twelve per hourly window. [Regional Bedrock availability](https://docs.aws.amazon.com/bedrock/latest/userguide/models-region-compatibility.html) · [Vertex regional endpoints](https://cloud.google.com/vertex-ai/generative-ai/docs/learn/locations)

## Move-out and retention

1. Open the tenant’s unit and confirm the occupant before entering the **actual move-out date**. Contract expiry alone does not record a move-out.
2. Select **Record move-out**. The account loses access and the library marks the tenancy as moved out. Managers can filter for former tenants and search their retained documents. A successor receives a new occupant identity and separate credentials. [Account handover](TENANT_ACCESS.md)
3. Files become unavailable at the retention cutoff, even between cleanup runs. A daily private worker removes expired source files and derived text independently of the public portal. The cutoff is 364 days after move-out in Philippine time. Cleanup runs daily at 12:05 a.m. Philippine time to leave room for retries before the first anniversary. Review failed worker executions and retry promptly. Deleting an individual file earlier withdraws it from search immediately.
4. If the move-out request was interrupted, refresh the unit and retry with the same date. Verify the old session is denied before handing over the unit.

## Storage and operations

| Deployment | Source documents and search catalog | Daily physical cleanup |
| --- | --- | --- |
| AWS Singapore | Private S3, provider-managed server-side encryption, public access blocked and HTTPS-only bucket policy | Scheduled EventBridge invocation of a separate Lambda |
| GCP Singapore | Private regional Cloud Storage with uniform IAM, provider-managed encryption and public access prevention | Cloud Scheduler invokes a separate Cloud Run Job |
| Local | Private encrypted vault beside the local database | Schedule `docker compose exec -T app python -m ticketpilot.document_store` on the machine hosting the data |

Application users receive authorized attachment downloads. No public or signed object links are issued. Tenant writes require a valid session and CSRF token. Manager actions require the manager credential. Cloud IAM, local administrator access, exported files and downloaded copies have separate access and retention boundaries. Use encrypted disks for local workloads, keep runtime secrets private, and protect downloaded legal documents in accordance with your building’s records policy. Vault deletion does not delete copies someone already downloaded.

## Payment and contract emails

Use **Rent tracker** to enter manager-verified payment terms, due dates and contract end dates. The reminder runner reads those structured dates. Uploading a contract alone never schedules an email based on an unverified OCR date. The manager’s digest contains the unit, event and date and omits the source document, bank details and amounts. Configure the manager’s private SMTP settings locally and enable the daily task. The payment reminder appears three days before and on its due date, and the lease-end reminder appears 30 days before, seven days before and on the end date. [Reminder setup and dry run](RENT_TRACKER.md#manager-email-reminders)
