resource "google_storage_bucket" "documents" {
  project                     = var.project_id
  name                        = "${var.project_id}-ticketpilot-documents"
  location                    = var.region
  storage_class               = "STANDARD"
  labels                      = local.labels
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  soft_delete_policy {
    retention_duration_seconds = 0
  }
  versioning {
    enabled = false
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_storage_bucket_iam_member" "documents" {
  bucket = google_storage_bucket.documents.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_service_account" "retention" {
  project      = var.project_id
  account_id   = "ticketpilot-retention"
  display_name = "TicketPilot private document retention worker"
}

resource "google_storage_bucket_iam_member" "retention" {
  bucket = google_storage_bucket.documents.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.retention.email}"
}

resource "google_cloud_run_v2_job" "retention" {
  project             = var.project_id
  location            = var.region
  name                = "ticketpilot-retention"
  labels              = local.labels
  deletion_protection = true
  template {
    parallelism = 1
    task_count  = 1
    template {
      service_account = google_service_account.retention.email
      max_retries     = 2
      timeout         = "300s"
      containers {
        image   = var.image_uri
        command = ["python", "-m", "ticketpilot.document_store"]
        env {
          name  = "STORAGE_MODE"
          value = "firestore"
        }
        env {
          name  = "GOOGLE_CLOUD_PROJECT"
          value = var.project_id
        }
        env {
          name  = "DOCUMENT_BUCKET"
          value = google_storage_bucket.documents.name
        }
        resources {
          limits = { cpu = "1", memory = "512Mi" }
        }
      }
    }
  }
  depends_on = [google_storage_bucket_iam_member.retention]
}

resource "google_service_account" "scheduler" {
  project      = var.project_id
  account_id   = "ticketpilot-scheduler"
  display_name = "TicketPilot scheduled job caller"
}

resource "google_cloud_run_v2_job_iam_member" "retention" {
  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.retention.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_cloud_scheduler_job" "retention" {
  project          = var.project_id
  region           = var.region
  name             = "ticketpilot-document-retention"
  schedule         = "5 0 * * *"
  time_zone        = "Asia/Manila"
  attempt_deadline = "60s"
  retry_config {
    retry_count = 3
  }
  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.retention.name}:run"
    oauth_token {
      service_account_email = google_service_account.scheduler.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }
  depends_on = [google_cloud_run_v2_job_iam_member.retention]
}
