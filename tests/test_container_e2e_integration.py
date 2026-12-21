"""Exercise the shipped Compose harness and the actual workflow gate."""
import os
from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/actions/container-e2e/run.sh"


@pytest.mark.parametrize("mode,event,author,expected", [
    ("true", "push", "owner", "true"),
    ("true", "pull_request", "owner", "true"),
    ("false", "push", "owner", "false"),
    ("false", "pull_request", "owner", "false"),
    ("false", "workflow_dispatch", "owner", "false"),
    ("true", "workflow_dispatch", "owner", "true"),
    ("typo", "push", "owner", None),
    ("false", "pull_request", "dependabot[bot]", "true"),
    ("true", "pull_request", "dependabot[bot]", "true"),
])
@pytest.mark.parametrize("filename,step_id", [("container-e2e.yml", "mode"), ("verify-service-images.yml", "e2e_mode")])
def test_shared_e2e_mode_executes_the_actual_selection_step(tmp_path, mode, event, author, expected, filename, step_id):
    # GIVEN the shipped workflow and the operator's repository execution policy.
    workflow = yaml.load((ROOT / ".github/workflows" / filename).read_text(), Loader=yaml.BaseLoader)
    step = next(s for s in workflow["jobs"]["prepare"]["steps"] if s.get("id") == step_id)
    output, summary = tmp_path / "output", tmp_path / "summary"
    # WHEN the real selection command runs, before any browser image or test stack.
    result = subprocess.run(["bash", "-e", "-c", step["run"]], env={
        **os.environ, "RUN_E2E": mode, "GITHUB_EVENT_NAME": event,
        "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary),
        "PR_AUTHOR": author, "GITHUB_ACTOR": "owner-rerunning-a-bot-pr",
    }, capture_output=True, text=True)
    # THEN local mode is explicit, Dependabot runs execute CI E2E, and invalid values fail.
    if expected is None:
        assert result.returncode != 0
        assert not output.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert output.read_text() == "run=" + expected + "\n"

        if expected == "false":
            assert "not executed in CI" in summary.read_text()
            assert "does not verify that run" in summary.read_text()


@pytest.mark.parametrize("integration,image,e2e,enabled,expected", [
    ("success", "success", "success", "true", 0),
    ("success", "success", "skipped", "false", 0),
    ("failure", "success", "success", "true", 1),
    ("success", "failure", "success", "true", 1),
    ("success", "success", "failure", "true", 1),
    ("success", "success", "cancelled", "true", 1),
    ("success", "success", "skipped", "true", 1),
    ("success", "success", "failure", "false", 1),
    ("success", "success", "success", "false", 1),
    ("success", "success", "skipped", "typo", 1),
])
def test_gate_blocks_publish_unless_every_required_job_passes(integration, image, e2e, enabled, expected):
    # GIVEN the real reusable workflow and results from the GitHub boundary
    workflow = yaml.load((ROOT / ".github/workflows/verify-service-images.yml").read_text(), Loader=yaml.BaseLoader)
    gate = workflow["jobs"]["checks"]
    assert set(gate["needs"]) == {"prepare", "build", "image", "e2e"}
    # WHEN the exact gate shell executes
    result = subprocess.run(["bash", "-e", "-c", gate["steps"][0]["run"]], env={
        **os.environ, "PREPARE_RESULT": "success", "REUSE": "false", "PROOF_ID": "",
        "INTEGRATION_RESULT": integration, "IMAGE_RESULT": image,
        "E2E_RESULT": e2e, "RUN_E2E": enabled,
    }, capture_output=True)
    # THEN failed, cancelled and unexpectedly skipped checks block deployment
    assert result.returncode == expected


@pytest.mark.parametrize("exit_code", [0, 7])
def test_compose_harness_preserves_reports_exit_status_and_cleans_stack(tmp_path, exit_code):
    # GIVEN a real Compose stack whose test process writes a browser report
    docker = subprocess.run(["docker", "info"], capture_output=True)
    if docker.returncode:
        if os.environ.get("STARTUP_REQUIRE_DOCKER_TESTS"):
            pytest.fail("Docker is required in CI")
        pytest.skip("Docker unavailable")
    (tmp_path / "compose.yml").write_text("""services:
  test:
    image: ${E2E_IMAGE}
    # This standalone fixture needs no service discovery or private network.
    network_mode: bridge
    environment:
      SHARD_INDEX: ${SHARD_INDEX}
      SHARD_TOTAL: ${SHARD_TOTAL}
    command: [sh, -c, 'mkdir /reports; echo "$$SHARD_INDEX/$$SHARD_TOTAL" > /reports/result.txt; exit EXIT_CODE']
""".replace("EXIT_CODE", str(exit_code)))
    subprocess.run(["docker", "pull", "busybox:1.37"], check=True, capture_output=True, timeout=120)
    output = tmp_path / "reports"
    # WHEN the actual harness runs, including its EXIT trap
    result = subprocess.run(["bash", str(SCRIPT), str(tmp_path), str(output)],
        env={**os.environ, "E2E_IMAGE": "busybox:1.37", "SHARD_INDEX": "2", "SHARD_TOTAL": "2"},
        text=True, capture_output=True, timeout=120)
    # THEN reports survive success and failure and the test status is unchanged
    assert result.returncode == exit_code, result.stdout + result.stderr
    assert (output / "result.txt").read_text().strip() == "2/2"
    assert (output / "compose.log").exists()
    assert "Removed" in result.stderr


def test_invalid_shard_fails_before_starting_any_stack(tmp_path):
    # GIVEN a shard index outside its declared total
    # WHEN the real script runs without even a Compose file
    result = subprocess.run(["bash", str(SCRIPT), str(tmp_path), str(tmp_path / "reports")],
        env={**os.environ, "E2E_IMAGE": "unused", "SHARD_INDEX": "3", "SHARD_TOTAL": "2"},
        text=True, capture_output=True)
    # THEN validation gives a clear failure before any containers start
    assert result.returncode == 2
    assert "1 <= SHARD_INDEX" in result.stderr
    assert not (tmp_path / "reports").exists()


@pytest.mark.parametrize("services,success", [
    ('[{"service":"backend"},{"service":"frontend","run_tests":false,"require_coverage":false}]', True),
    ('[{"service":"backend"},{"service":"backend"}]', False),
    ('[{"service":"../backend"}]', False),
    ('[{"service":"backend","run_tests":"false"}]', False),
    ('[{"service":"backend","run_tests":false}]', False),
    ('[]', False),
])
def test_service_matrix_validates_real_caller_configuration(tmp_path, services, success):
    # GIVEN the real workflow and a caller's JSON service definitions
    import json
    workflow = yaml.load((ROOT / ".github/workflows/verify-service-images.yml").read_text(), Loader=yaml.BaseLoader)
    step = workflow["jobs"]["prepare"]["steps"][0]
    output = tmp_path / "output"
    defaults = {"service": "backend", "run_tests": True, "run_lint": True,
                "require_coverage": True, "coverage_measured_from": "Integration",
                "platforms": "linux/amd64", "additional_build_context": ""}
    # WHEN GitHub's exact matrix resolution shell runs locally
    result = subprocess.run(["bash", "-e", "-c", step["run"]],
        env={**os.environ, "SERVICES": services, "DEFAULTS": json.dumps(defaults), "GITHUB_OUTPUT": str(output)},
        capture_output=True, text=True)
    # THEN invalid matrices stop before building, while overrides preserve defaults
    assert (result.returncode == 0) is success, result.stderr
    if success:
        outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
        matrix = json.loads(outputs["matrix"])
        assert matrix["include"][0]["require_coverage"] is True
        assert matrix["include"][1]["run_tests"] is False
        assert matrix["include"][1]["run_lint"] is True
        # The lint contract gate runs once when any service lints.
        assert outputs["lint"] == "true"


def test_service_matrix_without_lint_skips_the_contract_gate(tmp_path):
    # GIVEN a caller whose services all opt out of lint
    import json
    workflow = yaml.load((ROOT / ".github/workflows/verify-service-images.yml").read_text(), Loader=yaml.BaseLoader)
    step = workflow["jobs"]["prepare"]["steps"][0]
    output = tmp_path / "output"
    defaults = {"service": "backend", "run_tests": True, "run_lint": False,
                "require_coverage": False, "coverage_measured_from": "",
                "platforms": "linux/amd64", "additional_build_context": ""}
    # WHEN the matrix resolution runs
    result = subprocess.run(["bash", "-e", "-c", step["run"]],
        env={**os.environ, "SERVICES": '[{"service":"backend"}]', "DEFAULTS": json.dumps(defaults), "GITHUB_OUTPUT": str(output)},
        capture_output=True, text=True)
    # THEN the lint contract gate is not requested
    assert result.returncode == 0, result.stderr
    assert "lint=false" in output.read_text().splitlines()


@pytest.mark.parametrize("shards,success", [("1", True), ("2", True), ("8", True), ("0", False), ("9", False), ("1.5", False)])
@pytest.mark.parametrize("filename,step_id", [("container-e2e.yml", "matrix"), ("verify-service-images.yml", "e2e_matrix")])
def test_browser_matrix_runs_without_an_image_transfer_dependency(tmp_path, shards, success, filename, step_id):
    # GIVEN the reusable workflow with a caller-provided shard count
    import json
    workflow = yaml.load((ROOT / ".github/workflows" / filename).read_text(), Loader=yaml.BaseLoader)
    prepare = workflow["jobs"]["prepare"]
    output = tmp_path / "output"
    step = next(s for s in prepare["steps"] if s.get("id") == step_id)
    # WHEN its actual matrix preparation script executes
    result = subprocess.run(["bash", "-e", "-c", step["run"]],
        env={**os.environ, "SHARDS": shards, "GITHUB_OUTPUT": str(output)}, capture_output=True, text=True)
    # THEN every requested shard can build and test directly, without waiting for an image artifact
    assert (result.returncode == 0) is success, result.stderr
    if success:
        assert json.loads(output.read_text().removeprefix("value=")) == list(range(1, int(shards) + 1))
    runner = yaml.load((ROOT / ".github/workflows/container-e2e-shards.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(runner["jobs"]) == {"test"}
    steps = runner["jobs"]["test"]["steps"]
    build = next(step for step in steps if step.get("name") == "Build browser image on this runner")
    assert build["uses"].startswith("docker/build-push-action@")
    assert build["env"]["DOCKER_BUILD_RECORD_UPLOAD"] == "false"
    args = build["with"]
    assert args["file"] == "${{ inputs.directory }}/Dockerfile"
    assert args["tags"] == "startup-e2e:${{ github.run_id }}"
    assert args["load"] == "true" and args["push"] == "false"
    assert args["cache-from"] == "type=gha,scope=browser-${{ inputs.artifact_prefix }}"
    assert "matrix.shard == 1" in args["cache-to"] and "ignore-error=true" in args["cache-to"]
    assert not any(step.get("uses", "").startswith("actions/download-artifact@") for step in steps)


def test_service_and_standalone_callers_share_the_validated_browser_runner():
    # GIVEN both public entrypoints and their real workflow definitions.
    workflows = ROOT / ".github/workflows"
    service = yaml.load((workflows / "verify-service-images.yml").read_text(), Loader=yaml.BaseLoader)["jobs"]
    standalone = yaml.load((workflows / "container-e2e.yml").read_text(), Loader=yaml.BaseLoader)["jobs"]
    # WHEN the scheduler routes prepared shards to the shared runner.
    assert service["e2e"]["uses"] == standalone["test"]["uses"] == "./.github/workflows/container-e2e-shards.yml"
    assert service["e2e"]["if"] == "needs.prepare.outputs.reuse != 'true' && needs.prepare.outputs.e2e_run == 'true'"
    assert service["e2e"]["with"]["matrix"] == "${{ needs.prepare.outputs.e2e_matrix }}"
    assert service["checks"]["steps"][0]["env"]["RUN_E2E"] == "${{ needs.prepare.outputs.e2e_run }}"
    assert service["prepare"]["outputs"]["e2e_run"] == "${{ steps.e2e_mode.outputs.run }}"
    assert service["prepare"]["outputs"]["e2e_matrix"] == "${{ steps.e2e_matrix.outputs.value }}"
    assert standalone["test"]["if"] == "needs.prepare.outputs.run == 'true'"
    assert standalone["test"]["with"]["matrix"] == "${{ needs.prepare.outputs.matrix }}"
    # THEN both paths execute identical selection/validation commands, without another service runner.
    for standalone_id, service_id in [("matrix", "e2e_matrix"), ("mode", "e2e_mode")]:
        first = next(s for s in standalone["prepare"]["steps"] if s.get("id") == standalone_id)
        second = next(s for s in service["prepare"]["steps"] if s.get("id") == service_id)
        assert first["run"] == second["run"]
