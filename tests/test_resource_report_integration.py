"""Deploy through the real roles into real K3s and read the resource report."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from test_role_safety import load

ROOT = Path(__file__).resolve().parents[1]
BUSYBOX = "busybox:1.37.0"


def docker(*args, check=True):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180)
    if check and result.returncode:
        pytest.fail(f"Docker {' '.join(args[:2])} failed\n{result.stderr}")
    return result


def workload(name, command, resources=None):
    container = {"name": name, "image": BUSYBOX, "command": ["sh", "-c", command]}
    if resources:
        container["resources"] = resources
    return {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": name, "namespace": "sample"},
        "spec": {
            "replicas": 1, "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"labels": {"app": name}},
                "spec": {"terminationGracePeriodSeconds": 0, "containers": [container]},
            },
        },
    }


def wait_for(read, timeout, problem):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = read()
        if value:
            return value
        time.sleep(3)
    pytest.fail(problem())


@pytest.fixture
def cluster(tmp_path):
    if not shutil.which("docker") or docker("info", check=False).returncode:
        if os.environ.get("STARTUP_REQUIRE_DOCKER_TESTS") == "1":
            pytest.fail("Docker is required for the resource report integration in CI")
        pytest.skip("Docker is required for the resource report integration")
    version = load("roles/k3s/defaults/main.yml")["k3s_version"]
    server = f"resources-{uuid4().hex[:10]}"
    docker(
        "run", "--detach", "--privileged", "--name", server, "--publish", "127.0.0.1::6443",
        f"rancher/k3s:{version.replace('+', '-')}", "server", "--snapshotter=native",
        "--disable=traefik,servicelb,local-storage",
    )

    def get(*args):
        result = docker("exec", server, "kubectl", "get", *args, "-o", "json", check=False)
        return json.loads(result.stdout) if result.returncode == 0 else None

    try:
        config = wait_for(
            lambda: docker("exec", server, "cat", "/etc/rancher/k3s/k3s.yaml", check=False).stdout,
            120, lambda: docker("logs", "--tail=40", server, check=False).stderr,
        )
        wait_for(lambda: (get("nodes") or {}).get("items"), 120, lambda: "K3s registered no node")
        port = docker("port", server, "6443/tcp").stdout.strip().rsplit(":", 1)[1]
        kubeconfig = tmp_path / "kubeconfig"
        kubeconfig.write_text(config.replace(":6443", f":{port}"))
        kubeconfig.chmod(0o600)

        def deploy(*definitions, application=False, **variables):
            # Same shape as the application playbooks: roles are imported with
            # tags, services follow, and nothing mentions the report.
            playbook = tmp_path / "playbook.yml"
            service = {"kubernetes.core.k8s": {"state": "present", "definition": "{{ item }}"},
                       "loop": list(definitions), "loop_control": {"label": "{{ item.metadata.name }}"},
                       "tags": "backend"}
            if application:
                tasks = tmp_path / "roles/backend/tasks"
                tasks.mkdir(parents=True, exist_ok=True)
                (tasks / "main.yml").write_text(yaml.safe_dump([service]))
                service = {"include_role": {"name": "backend"}, "tags": "backend"}
            playbook.write_text(yaml.safe_dump([{
                "hosts": "localhost", "connection": "local", "gather_facts": False,
                "run_once": True,
                "tasks": [
                    {"import_role": {"name": "project-namespace"}, "tags": "always"},
                    service,
                ],
            }]))
            settings = {
                "project_name": "sample", "k8s_namespace": "sample",
                "startup_namespace_policy": True, **variables,
            }
            result = subprocess.run(
                ["ansible-playbook", "-i", "localhost,", str(playbook), "--tags", "backend",
                 "--extra-vars", json.dumps(settings)],
                cwd=tmp_path, capture_output=True, text=True, check=False, timeout=600,
                env={**os.environ, "ANSIBLE_ROLES_PATH": str(ROOT / "roles"),
                     "K8S_AUTH_KUBECONFIG": str(kubeconfig), "ANSIBLE_NOCOLOR": "1",
                     "ANSIBLE_PYTHON_INTERPRETER": sys.executable},
            )
            assert result.returncode == 0, result.stdout + result.stderr
            return result.stdout

        yield deploy, get
    finally:
        docker("rm", "--force", "--volumes", server, check=False)


def test_report_names_inherited_limits_oom_kills_and_exhausted_quota(cluster):
    deploy, get = cluster
    # GIVEN a service without limits and one with an explicit, confirmed limit.
    limits = {"requests": {"cpu": "10m", "memory": "16Mi"}, "limits": {"cpu": "100m", "memory": "32Mi"}}
    undecided = workload("undecided", "sleep 3600")
    decided = workload("decided", "sleep 3600", limits)
    # WHEN both are deployed for the first time.
    output = deploy(undecided, decided)
    # THEN only the undecided one is reported, with the limit the cluster applies.
    assert "Deployment/undecided container undecided sets no memory limit" in output
    assert "shared-cluster default of 1Gi" in output
    assert "Deployment/decided" not in output
    pods = wait_for(
        lambda: (get("pods", "-n", "sample", "-l", "app=undecided") or {}).get("items"),
        60, lambda: "The undecided pod was not created",
    )
    assert pods[0]["spec"]["containers"][0]["resources"]["limits"]["memory"] == "1Gi"

    # GIVEN a service that needs more memory than its limit and one above the quota.
    deploy(
        workload("mailserver", "sleep 2; tail /dev/zero", limits),
        workload("oversized", "sleep 3600", {"limits": {"memory": "8Gi"}, "requests": {"memory": "16Mi"}}),
    )

    def was_killed():
        pods = (get("pods", "-n", "sample", "-l", "app=mailserver") or {}).get("items") or []
        states = [c for pod in pods for c in pod["status"].get("containerStatuses", [])]
        return any(
            (status.get(key) or {}).get("terminated", {}).get("reason") == "OOMKilled"
            for status in states for key in ("state", "lastState")
        )

    wait_for(was_killed, 120, lambda: json.dumps(get("pods", "-n", "sample")))
    # WHEN the project deploys again.
    output = deploy(decided)
    # THEN the report explains both failures although the deployment succeeded.
    assert "container mailserver was OOMKilled" in output
    assert "Deployment/oversized cannot start all pods" in output
    assert "exceeded quota: startup-budget" in output


def test_vpa_recommends_without_changing_the_running_pod(cluster):
    deploy, get = cluster
    # K3s registers its bundled metrics-server a few seconds after the node.
    wait_for(lambda: get("apiservice", "v1beta1.metrics.k8s.io"), 120,
             lambda: "K3s did not register metrics-server")
    resources = {"requests": {"cpu": "10m", "memory": "16Mi"}, "limits": {"cpu": "100m", "memory": "64Mi"}}
    # GIVEN a single-instance service that even asks for automatic updates.
    autoscaler = {
        "apiVersion": "autoscaling.k8s.io/v1", "kind": "VerticalPodAutoscaler",
        "metadata": {"name": "mailserver", "namespace": "sample"},
        "spec": {
            "targetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "mailserver"},
            "updatePolicy": {"updateMode": "Recreate", "minReplicas": 1},
        },
    }
    # WHEN the cluster owner enables the role in the same deployment.
    output = deploy(workload("mailserver", "sleep 3600", resources), autoscaler,
                    vertical_pod_autoscaler_enabled=True)
    assert "No container resource problems found." in output
    pod = wait_for(
        lambda: [p for p in (get("pods", "-n", "sample", "-l", "app=mailserver") or {}).get("items", [])
                 if p["status"]["phase"] == "Running"],
        90, lambda: "The mail server did not start",
    )[0]

    def recommendation():
        status = (get("vpa", "mailserver", "-n", "sample") or {}).get("status", {})
        return status.get("recommendation", {}).get("containerRecommendations")

    # THEN a recommendation based on real usage metrics appears.
    recommended = wait_for(recommendation, 360, lambda: json.dumps(get("vpa", "-A")))
    assert recommended[0]["containerName"] == "mailserver"
    assert {"cpu", "memory"} <= recommended[0]["target"].keys()
    # AND nothing that could change pods is installed, so the pod is untouched.
    installed = [d["metadata"]["name"] for d in get("deployments", "-n", "vertical-pod-autoscaler")["items"]]
    assert len(installed) == 1 and "recommender" in installed[0]
    webhooks = get("mutatingwebhookconfigurations")["items"]
    assert not [w for w in webhooks if "vpa" in w["metadata"]["name"]]
    time.sleep(70)  # One updater interval: an installed updater would act by now.
    after = get("pod", pod["metadata"]["name"], "-n", "sample")
    assert after["metadata"]["uid"] == pod["metadata"]["uid"]
    assert after["spec"]["containers"][0]["resources"] == resources
    assert after["status"]["containerStatuses"][0]["restartCount"] == 0


def test_service_deploy_requires_current_generation_available(cluster):
    deploy, get = cluster
    # GIVEN a generated service role and a successful first rollout
    deploy(workload("backend", "sleep 3600"), application=True)
    assert get("deployment", "backend", "-n", "sample")["status"]["availableReplicas"] == 1
    # WHEN its replacement cannot start but the previous replica still serves
    broken = workload("backend", "exit 1")
    # THEN applying the manifest alone cannot report success
    with pytest.raises(AssertionError, match="Require completed application rollouts"):
        deploy(broken, application=True, startup_rollout_retries=1)
