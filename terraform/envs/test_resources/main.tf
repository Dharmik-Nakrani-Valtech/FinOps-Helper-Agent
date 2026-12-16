# Small, cheap, clearly labelled resources so every FinOps Helper tab has live data to show.
# Separate state and lifecycle from the real setup: `terraform destroy` here removes only these.
# Cost is small but not zero (VM, disks, a reserved IP, a bucket). See README.md.
terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
  # Slow networks (VPN, proxy, corporate firewall) can exceed the 120 s default per HTTP request.
  request_timeout = "300s"
  zone            = var.zone
}

locals {
  labels = {
    purpose = "finops-helper-test"
    env     = "demo"
    team    = "finops"
  }

  required_apis = toset(concat(
    var.create_vm || var.create_idle_disk || var.create_idle_ip ? ["compute.googleapis.com"] : [],
    var.create_bucket ? ["storage.googleapis.com"] : [],
    var.create_cloud_run ? ["run.googleapis.com"] : [],
    var.create_bigquery_dataset ? ["bigquery.googleapis.com"] : [],
  ))

  cpu_load_script = <<-SCRIPT
    #!/bin/sh
    # 30 s of busy loop, then 30 s of rest, forever: a visible but modest CPU pattern.
    while true; do
      timeout 30 sh -c 'while :; do :; done'
      sleep 30
    done
  SCRIPT
}

resource "google_project_service" "required" {
  for_each = local.required_apis

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# ---- VM (own tiny network, no external IP, dedicated service account with no roles)

resource "google_compute_network" "demo" {
  count = var.create_vm ? 1 : 0

  name                    = "finops-demo-net"
  auto_create_subnetworks = false

  depends_on = [google_project_service.required]
}

resource "google_compute_subnetwork" "demo" {
  count = var.create_vm ? 1 : 0

  name          = "finops-demo-subnet"
  region        = var.region
  network       = google_compute_network.demo[0].id
  ip_cidr_range = "10.10.0.0/24"
}

resource "google_service_account" "vm" {
  count = var.create_vm ? 1 : 0

  account_id   = "finops-demo-vm"
  display_name = "FinOps Helper demo VM (no roles)"
}

resource "google_compute_instance" "demo" {
  count = var.create_vm ? 1 : 0

  name         = "finops-demo-vm"
  machine_type = "e2-micro"
  zone         = var.zone
  labels       = local.labels

  allow_stopping_for_update = true
  deletion_protection       = false

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 10
      type  = "pd-standard"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.demo[0].id
    # no access_config block: no external IP
  }

  service_account {
    email  = google_service_account.vm[0].email
    scopes = ["cloud-platform"]
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  metadata_startup_script = var.generate_cpu_load ? local.cpu_load_script : null
}

# ---- Unattached resources (idle-resource recommendation candidates)

resource "google_compute_disk" "idle" {
  count = var.create_idle_disk ? 1 : 0

  name   = "finops-demo-idle-disk"
  zone   = var.zone
  type   = "pd-standard"
  size   = 10
  labels = local.labels

  depends_on = [google_project_service.required]
}

resource "google_compute_address" "idle" {
  count = var.create_idle_ip ? 1 : 0

  name         = "finops-demo-idle-ip"
  region       = var.region
  address_type = "EXTERNAL"
  labels       = local.labels

  depends_on = [google_project_service.required]
}

# ---- Storage, Cloud Run, BigQuery (more resource types, and bucket size for the Metrics tab)

resource "google_storage_bucket" "demo" {
  count = var.create_bucket ? 1 : 0

  name                        = "${var.project_id}-finops-demo"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = true
  labels                      = local.labels

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket_object" "sample" {
  count = var.create_bucket ? 3 : 0

  name    = "sample/data-${count.index}.txt"
  bucket  = google_storage_bucket.demo[0].name
  content = join("", [for n in range(300) : "finops helper demo data ${count.index} line ${n}\n"])
}

resource "google_cloud_run_v2_service" "demo" {
  count = var.create_cloud_run ? 1 : 0

  name                = "finops-demo-hello"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  deletion_protection = false
  labels              = local.labels

  template {
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_bigquery_dataset" "demo" {
  count = var.create_bigquery_dataset ? 1 : 0

  dataset_id                 = "finops_demo"
  location                   = "EU"
  friendly_name              = "FinOps Helper demo dataset"
  delete_contents_on_destroy = true
  labels                     = local.labels

  depends_on = [google_project_service.required]
}
