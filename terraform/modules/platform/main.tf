locals {
  # Both are off unless their variables are set, so a default deploy creates nothing new.
  db_enabled     = var.create_database || var.database.instance_connection_name != ""
  notify_enabled = var.notify_schedule != ""

  required_apis = concat(
    [
      "run.googleapis.com",
      "artifactregistry.googleapis.com",
      "iam.googleapis.com",
      "iamcredentials.googleapis.com",
      "secretmanager.googleapis.com",
      "aiplatform.googleapis.com",
      "cloudresourcemanager.googleapis.com",
      "cloudbuild.googleapis.com", # remote image builds when Docker is not available locally
    ],
    local.db_enabled ? ["sqladmin.googleapis.com"] : [],
    local.notify_enabled ? ["cloudscheduler.googleapis.com"] : [],
  )
}

locals {
  model_env = var.model == "" ? {} : { FINOPS_MODEL = var.model }

  # Optional BigQuery tuning; unset keeps the app defaults.
  tuning_env = merge(
    var.max_bytes_billed == 0 ? {} : { FINOPS_MAX_BYTES_BILLED = tostring(var.max_bytes_billed) },
    var.partition_mode == "" ? {} : { FINOPS_PARTITION_MODE = var.partition_mode },
  )

  # Only set when all three parts are provided; the app ignores a partial default.
  default_connection_env = (
    var.default_connection.project_id != "" && var.default_connection.sa_email != "" && var.default_connection.billing_table != ""
    ? {
      FINOPS_DEFAULT_PROJECT_ID    = var.default_connection.project_id
      FINOPS_DEFAULT_SA_EMAIL      = var.default_connection.sa_email
      FINOPS_DEFAULT_BILLING_TABLE = var.default_connection.billing_table
    }
    : {}
  )

  # Shared Postgres (an instance you already have): the web service and the notification job must see the same data,
  # because findings decisions, budgets and "already notified" state live in the app database. The password is a secret.
  db_connection_name = var.create_database ? google_sql_database_instance.app[0].connection_name : var.database.instance_connection_name

  db_env = local.db_enabled ? {
    DJANGO_DB_NAME = var.database.name
    DJANGO_DB_USER = var.database.user
    DJANGO_DB_HOST = "/cloudsql/${local.db_connection_name}"
  } : {}

  # Settings both the service and the job need (no secrets here).
  shared_env = merge(
    local.default_connection_env,
    local.model_env,
    local.tuning_env,
    local.db_env,
    {
      DJANGO_ALLOWED_HOSTS         = var.allowed_hosts
      DJANGO_CSRF_TRUSTED_ORIGINS  = var.csrf_trusted_origins
      GOOGLE_GENAI_USE_VERTEXAI    = "TRUE"
      GOOGLE_CLOUD_PROJECT         = var.project_id
      GOOGLE_CLOUD_LOCATION        = var.vertex_ai_location
      FINOPS_RECOMMENDER_LOCATIONS = var.recommender_locations
    },
  )

  notify_env = merge(
    {
      FINOPS_NOTIFY_ALLOWED_HOSTS  = var.notify_allowed_hosts
      FINOPS_NOTIFY_MIN_SEVERITY   = var.notify_min_severity
      FINOPS_NOTIFY_INCLUDE_TITLES = var.notify_include_titles ? "true" : "false"
    },
    var.app_url == "" ? {} : { FINOPS_APP_URL = var.app_url },
  )
}

data "google_project" "this" {
  project_id = var.project_id

  depends_on = [google_project_service.required]
}

locals {
  # Cloud Build runs builds as this account (the default Compute Engine service account in newer projects).
  cloud_build_sa_email = (
    var.cloud_build_service_account_email != ""
    ? var.cloud_build_service_account_email
    : "${data.google_project.this.number}-compute@developer.gserviceaccount.com"
  )
  cloud_build_member = "serviceAccount:${local.cloud_build_sa_email}"
}

resource "google_project_service" "required" {
  for_each = var.enable_apis ? toset(local.required_apis) : toset([])

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_service_account" "platform" {
  project      = var.project_id
  account_id   = var.platform_sa_account_id
  display_name = "FinOps Helper platform"
  description  = "Runs the web/agent; impersonates per-customer read-only SAs. No keys."

  depends_on = [google_project_service.required]
}

resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = var.repository_id
  format        = "DOCKER"
  description   = "FinOps Helper container images"

  depends_on = [google_project_service.required]
}

# Django secret key: the secret container is managed here; the VALUE is added out-of-band
# (gcloud secrets versions add) so it never enters Terraform state or the repo.
resource "google_secret_manager_secret" "django_secret_key" {
  project   = var.project_id
  secret_id = "${var.service_name}-django-secret-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

# Password for the first web login. Container only: set the value out-of-band, never in Terraform.
resource "google_secret_manager_secret" "admin_password" {
  project   = var.project_id
  secret_id = "${var.service_name}-admin-password"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "platform_reads_admin_password" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.admin_password.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.platform.email}"
}

# Minimum roles for the platform SA.
resource "google_project_iam_member" "vertex_user" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.platform.email}"
}

resource "google_project_iam_member" "log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.platform.email}"
}

resource "google_secret_manager_secret_iam_member" "platform_reads_secret_key" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.django_secret_key.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.platform.email}"
}

# Cloud Build identity: the three things `gcloud builds submit --tag` needs, no more. Without them the first build fails
# with "403 ... does not have storage.objects.get access" (VERIFY: exact need per Google's current Cloud Build docs).
# Reading the uploaded source is granted project-wide because the <project>_cloudbuild bucket is created by the first
# build and cannot be named in a binding before that; it lets the account read objects in this project's buckets.
resource "google_project_iam_member" "build_source_reader" {
  count = var.grant_cloud_build_roles ? 1 : 0

  project = var.project_id
  role    = "roles/storage.objectViewer"
  member  = local.cloud_build_member
}

resource "google_project_iam_member" "build_log_writer" {
  count = var.grant_cloud_build_roles ? 1 : 0

  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = local.cloud_build_member
}

# Scoped to the one repository the images go to.
resource "google_artifact_registry_repository_iam_member" "build_image_writer" {
  count = var.grant_cloud_build_roles ? 1 : 0

  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.images.repository_id
  role       = "roles/artifactregistry.writer"
  member     = local.cloud_build_member
}

# The platform SA needs tokenCreator ONLY on each customer read-only SA (granted by the
# customer_onboarding module), never project-wide.

resource "google_cloud_run_v2_service" "app" {
  project             = var.project_id
  location            = var.region
  name                = var.service_name
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account = google_service_account.platform.email

    scaling {
      min_instance_count = 0
      max_instance_count = var.max_instances
    }

    containers {
      image = var.image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      dynamic "env" {
        for_each = merge(local.default_connection_env, local.model_env, local.tuning_env, local.db_env)

        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name  = "DJANGO_ALLOWED_HOSTS"
        value = var.allowed_hosts
      }
      env {
        name  = "DJANGO_CSRF_TRUSTED_ORIGINS"
        value = var.csrf_trusted_origins
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.vertex_ai_location
      }
      env {
        name  = "FINOPS_RECOMMENDER_LOCATIONS"
        value = var.recommender_locations
      }
      env {
        name  = "DJANGO_SUPERUSER_USERNAME"
        value = var.django_superuser_username
      }
      env {
        name = "DJANGO_SECRET_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.django_secret_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "DJANGO_SUPERUSER_PASSWORD"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.admin_password.secret_id
            version = "latest"
          }
        }
      }

      dynamic "env" {
        for_each = local.db_enabled ? [1] : []

        content {
          name = "DJANGO_DB_PASSWORD"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_password[0].secret_id
              version = "latest"
            }
          }
        }
      }

      dynamic "volume_mounts" {
        for_each = local.db_enabled ? [1] : []

        content {
          name       = "cloudsql"
          mount_path = "/cloudsql"
        }
      }
    }

    dynamic "volumes" {
      for_each = local.db_enabled ? [1] : []

      content {
        name = "cloudsql"
        cloud_sql_instance {
          instances = [local.db_connection_name]
        }
      }
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.platform_reads_secret_key,
    google_secret_manager_secret_iam_member.platform_reads_admin_password,
    google_secret_manager_secret_iam_member.platform_reads_db_password,
    google_project_iam_member.cloudsql_client,
    google_secret_manager_secret_version.db_password,
    google_sql_database.app,
    google_sql_user.app,
  ]
}

# Only explicitly listed principals may invoke, unless allow_public_access is turned on.
resource "google_cloud_run_v2_service_iam_member" "invokers" {
  for_each = var.invoker_members

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.app.name
  role     = "roles/run.invoker"
  member   = each.value
}

# Opt-in only. Anyone can then reach the URL; Django's login is the gate (roles, lockout, per-user limits).
resource "google_cloud_run_v2_service_iam_member" "public" {
  count = var.allow_public_access ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.app.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# --- GitHub Actions -> Artifact Registry via Workload Identity Federation (no keys) ---

locals {
  wif_enabled = var.enable_github_wif && var.github_repository != null
}

resource "google_iam_workload_identity_pool" "github" {
  count = local.wif_enabled ? 1 : 0

  project                   = var.project_id
  workload_identity_pool_id = "${var.service_name}-github"
  display_name              = "GitHub Actions"

  depends_on = [google_project_service.required]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  count = local.wif_enabled ? 1 : 0

  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }

  # Hard gate: only this repository, only this ref.
  attribute_condition = "assertion.repository == \"${var.github_repository}\" && assertion.ref == \"${var.github_allowed_ref}\""

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account" "deployer" {
  count = local.wif_enabled ? 1 : 0

  project      = var.project_id
  account_id   = "${var.service_name}-gh-push"
  display_name = "GitHub Actions image publisher"
  description  = "Impersonated by GitHub Actions via WIF; can only push to the Artifact Registry repo."
}

resource "google_service_account_iam_member" "github_wif" {
  count = local.wif_enabled ? 1 : 0

  service_account_id = google_service_account.deployer[0].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github[0].name}/attribute.repository/${var.github_repository}"
}

resource "google_artifact_registry_repository_iam_member" "deployer_writer" {
  count = local.wif_enabled ? 1 : 0

  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.images.repository_id
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.deployer[0].email}"
}

# --- Optional shared database: a new Cloud SQL for PostgreSQL instance (create_database) or one you already have ---

# New instance. Public IPv4 with NO authorized networks and TLS required: nothing can connect over the internet, only
# through Cloud SQL's connector, which Cloud Run uses (connector_enforcement). No VPC or private service access is needed.
# VERIFY (Google docs): that connector_enforcement = REQUIRED accepts Cloud Run's built-in Cloud SQL connection, and the
# supported POSTGRES_* versions and edition/tier pairings.
resource "google_sql_database_instance" "app" {
  count = var.create_database ? 1 : 0

  project             = var.project_id
  region              = var.region
  name                = "${var.service_name}-db"
  database_version    = var.database_version
  deletion_protection = var.database_deletion_protection

  settings {
    edition                     = "ENTERPRISE"
    tier                        = var.database_tier
    availability_type           = var.database_availability
    disk_size                   = var.database_disk_gb
    disk_autoresize             = true
    deletion_protection_enabled = var.database_deletion_protection
    connector_enforcement       = "REQUIRED"

    ip_configuration {
      ipv4_enabled = true
      ssl_mode     = "ENCRYPTED_ONLY"
    }

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      start_time                     = "02:00"
      transaction_log_retention_days = 7

      backup_retention_settings {
        retained_backups = 7
      }
    }

    maintenance_window {
      day          = 7
      hour         = 3
      update_track = "stable"
    }
  }

  lifecycle {
    precondition {
      condition     = var.database.instance_connection_name == ""
      error_message = "Set either create_database = true or database.instance_connection_name (an existing instance), not both."
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_sql_database" "app" {
  count = var.create_database ? 1 : 0

  project  = var.project_id
  instance = google_sql_database_instance.app[0].name
  name     = var.database.name
}

# The password is generated while Terraform runs and handed straight to the database user and to Secret Manager as
# write-only values: it is never in the plan, the state or any output (needs Terraform 1.11+). To rotate it, raise
# database_password_version and apply; then restart the web service and re-run the job so they read the new version.
ephemeral "random_password" "db" {
  count = var.create_database ? 1 : 0

  length  = 32
  special = false
}

resource "google_sql_user" "app" {
  count = var.create_database ? 1 : 0

  project             = var.project_id
  instance            = google_sql_database_instance.app[0].name
  name                = var.database.user
  password_wo         = ephemeral.random_password.db[0].result
  password_wo_version = var.database_password_version
}

resource "google_secret_manager_secret_version" "db_password" {
  count = var.create_database ? 1 : 0

  secret                 = google_secret_manager_secret.db_password[0].id
  secret_data_wo         = ephemeral.random_password.db[0].result
  secret_data_wo_version = var.database_password_version
}

# The container always exists. With create_database the value is written by the resource above; with an instance you
# already have, add the value out-of-band (gcloud secrets versions add), never in Terraform.
resource "google_secret_manager_secret" "db_password" {
  count = local.db_enabled ? 1 : 0

  project   = var.project_id
  secret_id = "${var.service_name}-db-password"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "platform_reads_db_password" {
  count = local.db_enabled ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.db_password[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.platform.email}"
}

# Lets the platform SA open connections to Cloud SQL instances in this project (roles/cloudsql.client).
# VERIFY: whether a condition can limit it to the one instance.
resource "google_project_iam_member" "cloudsql_client" {
  count = local.db_enabled ? 1 : 0

  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.platform.email}"
}

# --- Optional scheduled notifications: Cloud Scheduler -> Cloud Run job (same image) -> `notify_findings --send` ---

# Container only: add the chat webhook URL out-of-band. The job reads it; the web service does not.
resource "google_secret_manager_secret" "notify_webhook" {
  count = local.notify_enabled ? 1 : 0

  project   = var.project_id
  secret_id = "${var.service_name}-notify-webhook"

  replication {
    auto {}
  }

  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_iam_member" "platform_reads_notify_webhook" {
  count = local.notify_enabled ? 1 : 0

  project   = var.project_id
  secret_id = google_secret_manager_secret.notify_webhook[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.platform.email}"
}

# The scheduler's own identity: it may start this one job and nothing else.
resource "google_service_account" "notify_scheduler" {
  count = local.notify_enabled ? 1 : 0

  project      = var.project_id
  account_id   = substr("${var.service_name}-sched", 0, 30)
  display_name = "FinOps Helper notification scheduler"
  description  = "Used by Cloud Scheduler to start the notification job. Can run that one job only."

  depends_on = [google_project_service.required]
}

resource "google_cloud_run_v2_job" "notify" {
  count = local.notify_enabled ? 1 : 0

  project             = var.project_id
  location            = var.region
  name                = "${var.service_name}-notify"
  deletion_protection = false

  template {
    task_count = 1

    template {
      service_account = google_service_account.platform.email
      max_retries     = 0 # a retry after a delivered message could send it twice
      timeout         = "600s"

      containers {
        image   = var.image
        command = ["python"]
        args    = ["web/manage.py", "notify_findings", "--send"]

        resources {
          limits = {
            cpu    = "1"
            memory = "1Gi"
          }
        }

        dynamic "env" {
          for_each = merge(local.shared_env, local.notify_env)

          content {
            name  = env.key
            value = env.value
          }
        }
        env {
          name = "DJANGO_SECRET_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.django_secret_key.secret_id
              version = "latest"
            }
          }
        }
        env {
          name = "FINOPS_NOTIFY_WEBHOOK_URL"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.notify_webhook[0].secret_id
              version = "latest"
            }
          }
        }

        dynamic "env" {
          for_each = local.db_enabled ? [1] : []

          content {
            name = "DJANGO_DB_PASSWORD"
            value_source {
              secret_key_ref {
                secret  = google_secret_manager_secret.db_password[0].secret_id
                version = "latest"
              }
            }
          }
        }

        dynamic "volume_mounts" {
          for_each = local.db_enabled ? [1] : []

          content {
            name       = "cloudsql"
            mount_path = "/cloudsql"
          }
        }
      }

      dynamic "volumes" {
        for_each = local.db_enabled ? [1] : []

        content {
          name = "cloudsql"
          cloud_sql_instance {
            instances = [local.db_connection_name]
          }
        }
      }
    }
  }

  lifecycle {
    # Without a shared database each run would start from an empty one: nothing remembered, so every finding would be
    # announced as new every time, and budgets and accepted risks set in the web app would not exist for the job.
    precondition {
      condition     = local.db_enabled
      error_message = "Scheduled notifications need the shared database: set create_database = true (a new Cloud SQL for PostgreSQL instance) or database.instance_connection_name (an existing one), or leave notify_schedule empty."
    }
    precondition {
      condition     = var.notify_allowed_hosts != ""
      error_message = "Set notify_allowed_hosts (the webhook's domain, for example hooks.slack.com); nothing is sent without an allow-list."
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.platform_reads_secret_key,
    google_secret_manager_secret_iam_member.platform_reads_notify_webhook,
    google_secret_manager_secret_iam_member.platform_reads_db_password,
    google_project_iam_member.cloudsql_client,
    google_secret_manager_secret_version.db_password,
    google_sql_database.app,
    google_sql_user.app,
  ]
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_runs_notify" {
  count = local.notify_enabled ? 1 : 0

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_job.notify[0].name
  role     = "roles/run.invoker" # VERIFY: includes run.jobs.run per Google's current role reference
  member   = "serviceAccount:${google_service_account.notify_scheduler[0].email}"
}

resource "google_cloud_scheduler_job" "notify" {
  count = local.notify_enabled ? 1 : 0

  project          = var.project_id
  region           = var.region # VERIFY: Cloud Scheduler must be available in this region
  name             = "${var.service_name}-notify"
  description      = "Starts the FinOps Helper notification job (new findings and budget alerts)."
  schedule         = var.notify_schedule
  time_zone        = var.notify_time_zone
  attempt_deadline = "180s"

  retry_config {
    retry_count = 0
  }

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.notify[0].name}:run"

    oauth_token {
      service_account_email = google_service_account.notify_scheduler[0].email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [google_cloud_run_v2_job_iam_member.scheduler_runs_notify]
}
