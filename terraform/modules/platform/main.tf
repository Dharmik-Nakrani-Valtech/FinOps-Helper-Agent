locals {
  required_apis = [
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "secretmanager.googleapis.com",
    "aiplatform.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudbuild.googleapis.com", # remote image builds when Docker is not available locally
  ]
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
        for_each = merge(local.default_connection_env, local.model_env, local.tuning_env)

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
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.platform_reads_secret_key,
    google_secret_manager_secret_iam_member.platform_reads_admin_password,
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
