variable "document_rag_model" {
  type        = string
  default     = ""
  description = "Optional regional Vertex AI Gemini model ID for manager-approved cited summaries."
  validation {
    condition     = var.document_rag_model == "" || can(regex("^gemini-[a-z0-9.-]{3,70}$", var.document_rag_model))
    error_message = "Choose a Gemini model available in asia-southeast1."
  }
}

resource "google_project_service" "document_generation" {
  count              = var.document_rag_model == "" ? 0 : 1
  project            = var.project_id
  service            = "aiplatform.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_iam_custom_role" "document_generation" {
  count       = var.document_rag_model == "" ? 0 : 1
  project     = var.project_id
  role_id     = "ticketpilotDocumentPrediction"
  title       = "TicketPilot document excerpt prediction"
  permissions = ["aiplatform.endpoints.predict"]
  depends_on  = [google_project_service.document_generation]
}

resource "google_project_iam_member" "document_generation" {
  count   = var.document_rag_model == "" ? 0 : 1
  project = var.project_id
  role    = google_project_iam_custom_role.document_generation[0].name
  member  = "serviceAccount:${google_service_account.runtime.email}"
}
