"""scripts/deploy.sh: the pure helpers and the plan-only flow, run with bash against fake gcloud/terraform/curl."""

import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "deploy.sh"
PLAN_ARGS = "--project-id demo-sandbox-0001 --plan-only --invoker-member user:a@example.com"
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")


def bash(code: str, path_dir: Path | None = None, env_extra: dict[str, str] | None = None):
    env = {"PATH": f"{path_dir}:/usr/bin:/bin" if path_dir else "/usr/bin:/bin", "HOME": "/nonexistent"}
    env.update(env_extra or {})
    return subprocess.run(  # noqa: S603
        ["bash", "-c", f"set -euo pipefail; source '{SCRIPT}'; {code}"],  # noqa: S607
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


@pytest.fixture
def fakes(tmp_path):
    """gcloud, terraform, curl and openssl stand-ins that log their calls and change nothing."""
    log = tmp_path / "calls.log"
    scripts = {
        "gcloud": """
            echo "gcloud $*" >> "$LOG"
            case "$*" in
              "config get-value account") echo owner@example.com ;;
              "auth application-default print-access-token") echo fake-token ;;
              *"billing projects describe"*) echo True ;;
              *"projects describe"*) echo "$3" ;;
            esac
        """,
        "terraform": """
            echo "terraform $*" >> "$LOG"
            env | grep -E '^TF_VAR_(grant_cloud_build_roles|cloud_build_service_account_email)=' >> "$LOG" || true
            case "$*" in *"workspace list"*) printf '* default\\n  other-project\\n' ;; esac
            if [ -n "${TF_FAIL_ONCE:-}" ] && [ ! -f "$LOG.failed" ] && [[ "$*" == *plan* ]]; then
              touch "$LOG.failed"; echo "Error: context deadline exceeded"; exit 1
            fi
        """,
        "curl": """
            echo "curl $*" >> "$LOG"
            case "$*" in
              *tokeninfo*) echo '{"email": "owner@example.com"}' ;;
              *testIamPermissions*) echo '{"permissions": ["serviceusage.services.get","serviceusage.services.list",
                "serviceusage.services.enable","iam.serviceAccounts.create","resourcemanager.projects.setIamPolicy",
                "run.services.create","secretmanager.secrets.create","artifactregistry.repositories.create",
                "bigquery.datasets.create","cloudbuild.builds.create"]}' ;;
              *time_total*) printf '0.1' ;;
            esac
        """,
        "openssl": 'echo "c2VjcmV0LXZhbHVl"',
    }
    for name, body in scripts.items():
        f = tmp_path / name
        f.write_text("#!/usr/bin/env bash\n" + textwrap.dedent(body))
        f.chmod(0o755)
    return tmp_path, {"LOG": str(log)}, log


def test_help_and_argument_errors():
    cmd = ["bash", str(SCRIPT), "--help"]
    helped = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
    assert "--project-id" in helped.stdout
    for args, message in [
        ([], "--project-id is required"),
        (["--project-id", "BAD"], "not a valid GCP project ID"),
        (["--project-id", "demo-sandbox-0001", "--nope"], "Unknown option"),
        (["--project-id", "demo-sandbox-0001", "--partition-mode", "x"], "--partition-mode"),
        (["--project-id", "demo-sandbox-0001", "--parallelism", "99"], "--parallelism"),
    ]:
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, check=False)  # noqa: S603,S607
        assert r.returncode != 0 and message in r.stderr


@pytest.mark.parametrize(
    ("value", "ok"),
    [("", True), ("europe-west1", True), ("europe-west1-b,europe-west1-c", True), ("Europe-west1", False),
     ("europe-west1-b, europe-west1-c", False), ("us", False)],
)
def test_locations_format(value, ok):
    r = bash(f"assert_locations_format '{value}'")
    assert (r.returncode == 0) is ok


def test_json_array_and_invoker_shape():
    assert bash("json_array user:a@example.com serviceAccount:b@x.iam.gserviceaccount.com").stdout == (
        '["user:a@example.com","serviceAccount:b@x.iam.gserviceaccount.com"]'
    )
    assert bash("json_array").stdout == "[]"


def test_a_tfvars_file_is_refused(tmp_path):
    (tmp_path / "terraform.tfvars").write_text('project_id = "old-project"\n')
    r = bash(f"TF_DIR='{tmp_path}'; assert_no_tfvars_override")
    assert r.returncode != 0 and "terraform.tfvars" in r.stderr and "project_id" in r.stderr
    assert bash(f"TF_DIR='{tmp_path / 'empty'}'; assert_no_tfvars_override").returncode == 0


def test_secret_value_goes_to_gcloud_on_stdin_and_is_never_printed(fakes):
    path, env, log = fakes
    (path / "gcloud").write_text(
        '#!/usr/bin/env bash\necho "gcloud $*" >> "$LOG"\ncase "$*" in *"versions list"*) ;; '
        '*"versions add"*) cat > "$LOG.stdin" ;; esac\n'
    )
    r = bash("PROJECT_ID=demo-sandbox-0001; add_secret_version_if_missing the-secret", path, env)
    assert r.returncode == 0 and "c2VjcmV0LXZhbHVl" not in r.stdout + r.stderr
    assert (Path(str(log) + ".stdin")).read_text() == "c2VjcmV0LXZhbHVl"  # no trailing newline
    assert "--data-file=-" in log.read_text()


def test_plan_only_makes_no_changes_and_selects_a_workspace(fakes):
    path, env, log = fakes
    r = bash("main --project-id demo-sandbox-0001 --plan-only --invoker-member user:a@example.com", path, env)
    calls = log.read_text()
    assert r.returncode == 0, r.stderr
    assert "Dry run finished" in r.stdout
    assert "workspace new demo-sandbox-0001" in calls and "terraform -chdir=" in calls and " plan " in calls
    assert " apply" not in calls and "builds submit" not in calls and "secrets versions add" not in calls


def test_plan_is_retried_after_a_network_timeout(fakes, monkeypatch):
    path, env, log = fakes
    r = bash(f"sleep() {{ :; }}; main {PLAN_ARGS}", path, {**env, "TF_FAIL_ONCE": "1"})
    assert r.returncode == 0, r.stderr
    assert "Retrying in 20 seconds" in r.stderr and log.read_text().count(" plan ") == 2


def test_a_non_recommender_role_is_rejected(fakes):
    path, env, _ = fakes
    r = bash(f"main {PLAN_ARGS} --recommender-role roles/owner", path, env)
    assert r.returncode != 0 and "not a read-only recommender viewer role" in r.stderr


def _full_run(fakes, *extra):
    path, env, log = fakes
    base = "--project-id demo-sandbox-0001 --auto-approve --skip-build --invoker-member user:a@example.com"
    args = " ".join([base, *extra])
    return bash(f"sleep() {{ :; }}; main {args}", path, env), log.read_text()


def test_stage_one_creates_the_build_roles_before_the_build(fakes):
    r, calls = _full_run(fakes)
    assert r.returncode == 0, r.stderr
    stage1 = next(line for line in calls.splitlines() if "-target=module.platform.google_secret_manager_secret" in line)
    for target in ("google_project_iam_member.build_source_reader", "google_project_iam_member.build_log_writer",
                   "google_artifact_registry_repository_iam_member.build_image_writer"):
        assert f"-target=module.platform.{target}" in stage1
    assert "TF_VAR_grant_cloud_build_roles" not in calls  # on by default: Terraform's own default applies


def test_build_role_options_reach_terraform(fakes):
    account = "b@p-0001.iam.gserviceaccount.com"
    r, calls = _full_run(fakes, "--skip-cloud-build-roles", "--cloud-build-service-account", account)
    assert r.returncode == 0, r.stderr
    assert "TF_VAR_grant_cloud_build_roles=false" in calls
    assert f"TF_VAR_cloud_build_service_account_email={account}" in calls
