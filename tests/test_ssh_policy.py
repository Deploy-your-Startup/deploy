"""Run the deployment shell policy against the actual OpenSSH client."""

import os
from pathlib import Path
import subprocess

import pytest

POLICY = Path(__file__).resolve().parents[1] / '.github/actions/deploy/ssh-policy.sh'


def policy(tmp_path, mode='required', pins='false'):
    return subprocess.run(
        ['bash', '-c', '''source "$1"
        python3 -c 'import os, shlex, subprocess
args = shlex.split(os.environ["ANSIBLE_SSH_ARGS"])
subprocess.run(["ssh", "-F", "/dev/null", "-G", *args, "example.invalid"], check=True)' ''', 'policy', str(POLICY)],
        cwd=tmp_path, capture_output=True, text=True,
        env={**os.environ, 'RUNNER_TEMP': str(tmp_path), 'STARTUP_SSH_PQ': mode,
             'STARTUP_SSH_REQUIRE_PINS': pins},
    )


def test_required_and_pinned(tmp_path):
    # GIVEN a project with an independently supplied trust file.
    (tmp_path / 'ssh_known_hosts').write_text('# test fixture\n')
    # WHEN OpenSSH evaluates the options exported to Ansible.
    result = policy(tmp_path)
    assert result.returncode == 0, result.stderr
    # THEN no classical fallback or implicit host enrollment is enabled.
    line = next(s for s in result.stdout.splitlines() if s.startswith('kexalgorithms '))
    assert set(line.split()[1].split(',')) <= {
        'mlkem768x25519-sha256', 'sntrup761x25519-sha512', 'sntrup761x25519-sha512@openssh.com'}
    assert 'stricthostkeychecking true' in result.stdout or 'stricthostkeychecking yes' in result.stdout
    assert 'globalknownhostsfile /dev/null' in result.stdout


@pytest.mark.parametrize('mode,pins', [('unknown', 'false'), ('required', 'true')])
def test_invalid_or_missing_trust_fails_closed(tmp_path, mode, pins):
    assert policy(tmp_path, mode, pins).returncode != 0


def test_first_bootstrap_warns(tmp_path):
    result = policy(tmp_path, 'preferred')
    assert result.returncode == 0
    assert 'Classical key exchange is possible' in result.stdout
    assert 'First connection trusts new SSH hosts' in result.stdout


def test_real_ssh_negotiation_and_host_rejection(tmp_path):
    """GIVEN a disposable SSH target, WHEN CI connects, THEN only safe labels persist."""
    import shutil
    import time

    if not shutil.which('docker') or subprocess.run(['docker', 'info'], capture_output=True).returncode:
        if os.getenv('STARTUP_REQUIRE_DOCKER_TESTS') == '1':
            pytest.fail('Docker required')
        pytest.skip('requires Docker')

    def run(*cmd, **kwargs):
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=True, **kwargs)

    for name in ('client', 'host'):
        run('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(tmp_path / name))
    container = run('docker', 'run', '-d', '--rm', '-p', '127.0.0.1::22',
                    'alpine:3.22', 'sleep', '240').stdout.strip()
    try:
        for name in ('client.pub', 'host'):
            run('docker', 'cp', str(tmp_path / name), f'{container}:/tmp/{name}')
        run('docker', 'exec', container, 'sh', '-ec', '''
            apk add --no-cache openssh-server
            passwd -d root
            mkdir -p /root/.ssh
            cp /tmp/client.pub /root/.ssh/authorized_keys
            chmod 600 /tmp/host /root/.ssh/authorized_keys
            /usr/sbin/sshd -h /tmp/host -o PasswordAuthentication=no -o PermitRootLogin=prohibit-password
        ''')
        port = run('docker', 'port', container, '22/tcp').stdout.strip().split(':')[-1]
        summary = tmp_path / 'summary'
        env = {**os.environ, 'RUNNER_TEMP': str(tmp_path), 'GITHUB_STEP_SUMMARY': str(summary),
               'STARTUP_SSH_PQ': 'required', 'STARTUP_SSH_REQUIRE_PINS': 'true'}

        def connect(pin):
            key = (tmp_path / pin).read_text()
            (tmp_path / 'ssh_known_hosts').write_text(f'[127.0.0.1]:{port} {key}')
            return subprocess.run(['bash', '-ec', '''
                source "$1"
                export ANSIBLE_SSH_COMMON_ARGS="-F none -S none -o BatchMode=yes -o IdentitiesOnly=yes"
                ansible all -i 127.0.0.1, -c ssh -u root --private-key "$PWD/client" \
                    -e "ansible_port=$2" -m raw -a true
            ''', 'policy', str(POLICY), port], cwd=tmp_path, env=env,
                capture_output=True, text=True, timeout=25)

        assert connect('host.pub').returncode == 0
        for _ in range(50):
            if summary.exists() and 'SSH negotiated' in summary.read_text():
                break
            time.sleep(0.1)
        report = summary.read_text()
        assert 'SSH negotiated' in report and '127.0.0.1' not in report and 'SHA256:' not in report
        assert connect('client.pub').returncode != 0
    finally:
        run('docker', 'rm', '-f', container)


def test_ssh_variables_are_resolved_by_workflows():
    # The runner rejects the vars context when loading a composite action.
    assert 'vars.' not in POLICY.with_name('action.yml').read_text()
    workflows = POLICY.parents[2] / 'workflows'
    callers = [path.read_text() for path in workflows.glob('*.yml')
               if '/actions/deploy@' in path.read_text()]
    assert callers
    for workflow in callers:
        step = workflow.split('/actions/deploy@', 1)[1].split('        with:', 1)[0]
        assert "STARTUP_SSH_PQ: ${{ vars.STARTUP_SSH_PQ || 'required' }}" in step
        assert "STARTUP_SSH_REQUIRE_PINS: ${{ vars.STARTUP_SSH_REQUIRE_PINS || 'false' }}" in step
