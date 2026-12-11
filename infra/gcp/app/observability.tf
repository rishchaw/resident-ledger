resource "google_project_service" "manager_observability" {
  project            = var.project_id
  service            = "monitoring.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_iam_custom_role" "manager_observability" {
  project     = var.project_id
  role_id     = "ticketpilotMetricsRead"
  title       = "TicketPilot metric time series reader"
  permissions = ["monitoring.timeSeries.list"]
  depends_on  = [google_project_service.manager_observability]
}

resource "google_project_iam_member" "manager_observability" {
  project = var.project_id
  role    = google_project_iam_custom_role.manager_observability.name
  member  = "serviceAccount:${google_service_account.runtime.email}"
}
