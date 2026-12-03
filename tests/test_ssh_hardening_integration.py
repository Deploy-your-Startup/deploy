"""Exercise the shipped role and fresh SSH logins on disposable Ubuntu nodes."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
POLICY = "/etc/ssh/sshd_config.d/00-startup-keys-only.conf"


def docker(*args, check=True):
    return subprocess.run(
        ["docker", *args], text=True, capture_output=True, check=check, timeout=180
    )


@pytest.fixture(scope="module")
def node_image(tmp_path_factory):
    if not shutil.which("docker") or docker("info", check=False).returncode:
        if os.environ.get("STARTUP_REQUIRE_DOCKER_TESTS") == "1":
            pytest.fail("Docker is required to exercise the SSH hardening role in CI")
        pytest.skip("Docker is unavailable")
    root = tmp_path_factory.mktemp("ssh-hardening-image")
    (root / "Dockerfile").write_text("""FROM ubuntu:26.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends openssh-server python3 sshpass \\
    && mkdir -p /run/sshd /root/.ssh && chmod 700 /root/.ssh \\
    && printf 'PermitRootLogin prohibit-password\\nPasswordAuthentication yes\\n' > /etc/ssh/sshd_config.d/50-fixture.conf \\
    && ssh-keygen -q -t ed25519 -N '' -f /tmp/test-ssh-key \\
    && cp /tmp/test-ssh-key.pub /root/.ssh/authorized_keys \\
    && useradd --create-home --shell /bin/sh password-user \\
    && printf 'password-user:fixture-password\\n' | chpasswd
COPY systemctl /usr/local/bin/systemctl
RUN chmod 755 /usr/local/bin/systemctl
CMD ["/usr/sbin/sshd", "-D", "-e"]
""")
    # Docker has no systemd. The real sshd still reloads, parses its config,
    # and enforces authentication on the replacement listener.
    (root / "systemctl").write_text("""#!/bin/sh
set -eu
case "$1" in
    show) printf 'LoadState=loaded\\nUnitFileState=enabled\\nActiveState=active\\n' ;;
    reload)
        /usr/sbin/sshd -t
        kill -HUP "$(cat /run/sshd.pid)"
        ;;
    *) exit 2 ;;
esac
""")
    identifier = root / "image-id"
    docker("build", "--iidfile", str(identifier), str(root))
    return identifier.read_text().strip()


@pytest.fixture
def node(node_image):
    identifier = docker("run", "-d", node_image).stdout.strip()
    try:
        yield identifier
    finally:
        docker("rm", "-f", identifier)


def apply(node, tmp_path):
    playbook = tmp_path / "ssh.yml"
    playbook.write_text("- hosts: all\n  gather_facts: false\n  roles: [ssh-hardening]\n")
    ansible = Path(sys.executable).with_name("ansible-playbook")
    return subprocess.run(
        [str(ansible), "-i", node + ",", "-c", "community.docker.docker",
         "-e", "ansible_python_interpreter=/usr/bin/python3", str(playbook)],
        env={**os.environ, "ANSIBLE_ROLES_PATH": str(ROOT / "roles")},
        cwd=tmp_path, text=True, capture_output=True, timeout=90,
    )


def login(node, password=False):
    args = ["ssh", "-oStrictHostKeyChecking=accept-new", "-oConnectTimeout=5",
            "-oConnectionAttempts=4", "-oControlPath=none"]
    if password:
        args = ["sshpass", "-p", "fixture-password", *args,
                "-oPreferredAuthentications=password", "password-user@localhost"]
    else:
        args += ["-oBatchMode=yes", "-i", "/tmp/test-ssh-key", "root@localhost"]
    return docker("exec", node, *args, "true", check=False)


def test_role_preserves_key_login_and_disables_password_login(node, tmp_path):
    # GIVEN a server that accepts both login methods.
    assert login(node).returncode == 0
    assert login(node, password=True).returncode == 0

    # WHEN the operator applies the role twice.
    first = apply(node, tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr
    second = apply(node, tmp_path)
    assert second.returncode == 0, second.stdout + second.stderr

    # THEN fresh key authentication works, passwords fail, and repeat is inert.
    assert login(node).returncode == 0
    denied = login(node, password=True)
    assert denied.returncode != 0
    assert "Permission denied (publickey)" in denied.stderr
    assert "changed=0" in second.stdout


def test_role_rolls_back_drop_in_when_an_earlier_setting_wins(node, tmp_path):
    # GIVEN an earlier setting that wins over the managed drop-in.
    docker("exec", node, "sh", "-c",
           "printf 'PasswordAuthentication yes\\n' > /etc/ssh/sshd_config.d/00-override.conf")

    # WHEN applying the role fails effective configuration validation.
    result = apply(node, tmp_path)
    assert result.returncode != 0
    assert "The SSH policy could not be applied" in result.stdout

    # THEN the failed drop-in is removed and the running policy remains usable.
    assert docker("exec", node, "test", "!", "-e", POLICY).returncode == 0
    assert login(node).returncode == 0
    assert login(node, password=True).returncode == 0
