"""Real role execution and filesystem migration on disposable Ubuntu nodes.

K3s/systemd/reboot/LSM are external boundaries. Their stand-ins record ordering
and failures; they cannot qualify real forced stacking. A separate scenario runs
the shipped PostgreSQL probe script against a real disposable database.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / 'tests/fixtures/apparmor/cri-containerd.apparmor.d'
POLICY = 'etc/apparmor.d/cri-containerd.apparmor.d'
JOURNAL = 'var/lib/rancher/k3s/.startup-apparmor-migration'


def docker(*args, **kwargs):
    return subprocess.run(['docker', *args], text=True, capture_output=True,
                          check=True, timeout=300, **kwargs)


@pytest.fixture(scope='module')
def migration_image(tmp_path_factory):
    if not shutil.which('docker') or subprocess.run(['docker', 'info'], capture_output=True, timeout=15).returncode:
        if os.environ.get('STARTUP_REQUIRE_DOCKER_TESTS') == '1':
            pytest.fail('Docker is required for native AppArmor migration checks')
        pytest.skip('Docker unavailable')
    build = tmp_path_factory.mktemp('native-apparmor-image')
    (build / 'Dockerfile').write_text('''FROM ubuntu:26.04
RUN apt-get update && apt-get install -y python3 iproute2 apparmor
COPY boundary.py /usr/local/bin/k3s
COPY installer.py /usr/local/bin/curl
RUN chmod 755 /usr/local/bin/curl
RUN chmod 755 /usr/local/bin/k3s && ln -s /usr/local/bin/k3s /usr/local/bin/systemctl && ln -s /usr/local/bin/k3s /usr/local/sbin/shutdown
CMD ["sleep", "infinity"]
''')
    (build / 'installer.py').write_text(r'''#!/usr/bin/python3
print("""echo "$INSTALL_K3S_VERSION" > /node/installed-version
rm -f /node/old-runtime
echo '\"install\"' >> /node/events.jsonl
""")
''')
    (build / 'boundary.py').write_text(r'''#!/usr/bin/python3
import json, pathlib, sys, uuid
root = pathlib.Path('/node')
args = sys.argv[1:]
name = pathlib.Path(sys.argv[0]).name
def event(action):
    with (root / 'events.jsonl').open('a') as log:
        log.write(json.dumps(action) + '\n')
if name == 'systemctl':
    if args[0] == 'cat':
        print('ExecStart=/usr/local/bin/k3s server --cluster-init --tls-san=127.0.0.1 --node-label=type=master')
elif name == 'shutdown':
    assert not (root / 'etc/apparmor.d/cri-containerd.apparmor.d').exists()
    event('reboot')
    (root / 'boot-id').write_text(str(uuid.uuid4()))
    (root / 'sys/kernel/security/apparmor/profiles').write_text('')
else:
    if args == ['--version']:
        if (root / 'no-k3s').exists():
            sys.exit(0)
        version = (root / 'installed-version').read_text().strip() if (root / 'installed-version').exists() else 'v1.36.8+k3s1'
        print('k3s version ' + version + ' (test)')
    elif args == ['ctr', 'version']:
        version = 'v2.3.7-k3s1.36' if (root / 'old-runtime').exists() else 'v2.3.8-k3s1.36'
        print('Client:\n  Version:  ' + version + '\n\nServer:\n  Version:  ' + version + '\n  Revision: test')
    elif 'etcd-snapshot' in args:
        event('snapshot')
    elif args[:3] == ['kubectl', 'get', 'nodes']:
        print('node-a\nnode-b')
    elif args[:3] == ['kubectl', 'get', 'node']:
        print('v1.36.8+k3s1 True')
    elif args[:2] == ['kubectl', 'drain']:
        event('drain')
    elif args[:2] == ['kubectl', 'uncordon']:
        event('uncordon')
    elif args[:3] == ['kubectl', 'create', 'namespace']:
        event('namespace-create')
    elif args[:3] == ['kubectl', 'create', '-f']:
        event('postgres-start')
        (root / 'probe.yml').write_text(pathlib.Path(args[3]).read_text())
        (root / 'sys/kernel/security/apparmor/profiles').write_text('cri-containerd.apparmor.d (enforce)\n')
    elif args[:2] == ['kubectl', 'wait']:
        event('postgres-query')
        if (root / 'fail-postgres').exists():
            sys.exit(1)
    elif args[:3] == ['kubectl', 'delete', 'namespace']:
        event('namespace-delete')
''')
    tag = 'startup-native-aa:' + uuid.uuid4().hex[:12]
    docker('build', '-t', tag, str(build))
    try:
        yield tag
    finally:
        docker('image', 'rm', tag)


@pytest.fixture
def node(migration_image, tmp_path):
    for name, value in {
        POLICY: PROFILE.read_text(),
        'boot-id': 'original-boot',
        'sys/module/apparmor/parameters/enabled': 'Y\n',
        'proc/sys/kernel/apparmor_restrict_unprivileged_unconfined': '1\n',
        'sys/kernel/security/apparmor/profiles': 'cri-containerd.apparmor.d (enforce)\n',
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    (tmp_path / 'var/lib/rancher/k3s').mkdir(parents=True)
    identifier = docker('run', '-d', '-v', f'{tmp_path}:/node', migration_image).stdout.strip()
    docker('exec', identifier, 'sh', '-ec',
           "mkdir -p /var/lib/rancher/k3s/server/db /etc/systemd/system; "
           "echo K3S_TOKEN=local-test-token > /etc/systemd/system/k3s.service.env; "
           "python3 -m http.server 6443 --bind 127.0.0.1 >/tmp/test-api.log 2>&1 &")
    (tmp_path / 'inventory.yml').write_text(yaml.safe_dump({'all': {'hosts': {'sample-master-0': {
        'ansible_connection': 'community.docker.docker', 'ansible_host': identifier,
        'ansible_python_interpreter': '/usr/bin/python3', 'hcloud_ipv4': '127.0.0.1',
    }}}}))
    (tmp_path / 'ansible.cfg').write_text('[defaults]\n')
    try:
        yield tmp_path, identifier
    finally:
        docker('rm', '-f', identifier)


def run_role(node, check=False, **variables):
    root, _ = node
    (root / 'vars.json').write_text(json.dumps({
        'k3s_apparmor_root': '/node', 'k3s_apparmor_boot_time_command': 'cat /node/boot-id',
        'k3s_upgrade': True, 'k3s_apparmor_migrate': True,
        'k3s_upgrade_ready_timeout': 10, **variables,
    }))
    (root / 'play.yml').write_text(yaml.safe_dump([
        {'hosts': 'all', 'gather_facts': False, 'roles': ['k3s']}
    ]))
    return subprocess.run([
        str(Path(sys.executable).parent / 'ansible-playbook'), str(root / 'play.yml'),
        '-i', str(root / 'inventory.yml'), '-e', '@' + str(root / 'vars.json'),
        *(['--check'] if check else []),
    ], text=True, capture_output=True, timeout=120,
       env={**os.environ, 'ANSIBLE_CONFIG': str(root / 'ansible.cfg'),
            'ANSIBLE_ROLES_PATH': str(ROOT / 'roles')})


def events(node):
    path = node[0] / 'events.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_known_hotfix_is_retired_after_fixed_runtime_reboot_and_postgres(node):
    # GIVEN a fixed running k3s with the old override, WHEN explicitly migrating,
    # THEN a reboot clears that override before PostgreSQL verifies native policy.
    result = run_role(node)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = events(node)
    assert calls.index('drain') < calls.index('reboot') < calls.index('postgres-query') < calls.index('uncordon')
    assert not (node[0] / POLICY).exists() and not (node[0] / JOURNAL).exists()
    probe = yaml.safe_load((node[0] / 'probe.yml').read_text())
    assert probe['spec']['nodeName'] == 'sample-master-0'
    assert probe['spec']['securityContext']['appArmorProfile']['type'] == 'RuntimeDefault'
    assert probe['spec']['volumes'] == [{'name': 'data', 'emptyDir': {}}]
    result = run_role(node)
    assert result.returncode == 0, result.stdout + result.stderr
    assert events(node).count('reboot') == 1
    assert events(node).count('postgres-query') == 1


@pytest.mark.parametrize('kind', ['custom', 'symlink'])
def test_custom_policy_and_symlinks_are_never_removed(node, kind):
    # GIVEN an administrator-owned profile, WHEN running maintenance, THEN it is
    # preserved and neither policy migration nor its reboot is triggered.
    path = node[0] / POLICY
    path.unlink()
    if kind == 'symlink':
        (node[0] / 'custom-profile').write_bytes(PROFILE.read_bytes())
        path.symlink_to('../../custom-profile')
    else:
        path.write_text('# custom policy\n')
    original = path.read_bytes()
    result = run_role(node)
    assert result.returncode == 0, result.stdout + result.stderr
    assert path.read_bytes() == original
    assert not events(node)


@pytest.mark.parametrize('variables', [
    {'k3s_apparmor_migrate': False},
    {'k3s_version': 'v1.36.5+k3s1'},
    {'k3s_version': 'v1.36.9-rc1+k3s1'},
])
def test_unapproved_or_unreviewed_migrations_stop_before_mutation(node, variables):
    # GIVEN missing approval or an unverified target, WHEN upgrading, THEN even
    # the snapshot/drain boundary is not reached and the hotfix remains intact.
    result = run_role(node, **variables)
    assert result.returncode != 0
    assert (node[0] / POLICY).read_bytes() == PROFILE.read_bytes()
    assert not events(node)


def test_old_running_runtime_cannot_lose_its_workaround(node):
    # GIVEN an old containerd despite the k3s version string, WHEN migrating,
    # THEN the actual server-version guard stops before file removal or reboot.
    (node[0] / 'old-runtime').touch()
    result = run_role(node)
    assert result.returncode != 0 and 'source-verified fixed build' in result.stdout
    assert (node[0] / POLICY).read_bytes() == PROFILE.read_bytes()
    assert 'reboot' not in events(node)


def test_postgres_failure_blocks_uncordon_and_resume_does_not_reboot_twice(node):
    # GIVEN a failed post-reboot SQL check, WHEN rerun after recovery, THEN the
    # journal resumes verification without another reboot or an early uncordon.
    (node[0] / 'fail-postgres').touch()
    failed = run_role(node)
    assert failed.returncode != 0
    assert (node[0] / JOURNAL).exists()
    assert 'uncordon' not in events(node)
    assert 'namespace-delete' in events(node)
    (node[0] / 'fail-postgres').unlink()
    result = run_role(node)
    assert result.returncode == 0, result.stdout + result.stderr
    assert events(node).count('reboot') == 1
    assert not (node[0] / JOURNAL).exists()
    assert events(node)[-1] == 'uncordon'


def test_normal_infrastructure_preserves_hotfix_and_does_not_reboot(node):
    # GIVEN an ordinary infrastructure rerun, WHEN the default pin has moved,
    # THEN a prior hotfix is not silently removed and k3s is not restarted.
    result = run_role(node, k3s_upgrade=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (node[0] / POLICY).read_bytes() == PROFILE.read_bytes()
    assert not events(node)


def test_probe_executes_postgres_checkpoint_and_clean_shutdown(migration_image):
    # GIVEN the exact shipped probe command and a disposable real PostgreSQL,
    # WHEN its entrypoint drops privileges and starts the database, THEN SQL,
    # CHECKPOINT and fast shutdown all succeed. Docker does not test forced LSM
    # stacking; the manifest's RuntimeDefault is exercised by VM qualification.
    from ansible.parsing.dataloader import DataLoader
    from ansible.template import Templar, trust_as_template
    variables = yaml.safe_load((ROOT / 'roles/k3s/defaults/main.yml').read_text())
    variables.update(k3s_apparmor_probe_namespace='native-aa-test',
                     inventory_hostname='sample-master-0')
    engine = Templar(loader=DataLoader(), variables=variables)
    probe = yaml.safe_load(engine.template(trust_as_template(
        (ROOT / 'roles/k3s/templates/apparmor-probe.yml.j2').read_text())))
    container = probe['spec']['containers'][0]
    name = 'startup-aa-postgres-' + uuid.uuid4().hex[:12]
    try:
        result = docker('run', '--name', name,
                        *[part for env in container['env'] for part in ['-e', env['name'] + '=' + env['value']]],
                        container['image'], *container['command'])
        assert 'CHECKPOINT' in result.stdout
        assert 'server stopped' in result.stdout
    finally:
        docker('rm', '-fv', name)


def test_upgrade_installs_fixed_runtime_before_retiring_hotfix(node):
    # GIVEN an old installed node with the managed workaround, WHEN the real
    # upgrade role runs, THEN its installer completes before any file removal.
    (node[0] / 'installed-version').write_text('v1.36.5+k3s1')
    (node[0] / 'old-runtime').touch()
    result = run_role(node)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = events(node)
    assert calls.index('install') < calls.index('reboot') < calls.index('postgres-query')
    assert not (node[0] / POLICY).exists()


def test_interruption_after_removal_resumes_with_the_required_reboot(node):
    # GIVEN removal completed but the controller stopped before reboot, WHEN
    # rerunning the approved migration, THEN the saved boot ID forces reboot.
    (node[0] / JOURNAL).write_text('original-boot\n')
    (node[0] / POLICY).unlink()
    result = run_role(node)
    assert result.returncode == 0, result.stdout + result.stderr
    assert events(node).count('reboot') == 1
    assert not (node[0] / JOURNAL).exists()


def test_custom_file_appearing_during_interruption_is_preserved(node):
    # GIVEN an interrupted migration and an operator's new profile, WHEN
    # resuming, THEN the file is retained before any further node mutation.
    (node[0] / JOURNAL).write_text('original-boot\n')
    custom = PROFILE.read_bytes() + b'\n# local administrator change\n'
    (node[0] / POLICY).write_bytes(custom)
    result = run_role(node)
    assert result.returncode != 0 and 'Custom profiles' in result.stdout
    assert (node[0] / POLICY).read_bytes() == custom
    assert not events(node)


def test_fresh_ubuntu_installation_cannot_use_an_old_explicit_pin(node):
    # GIVEN a fresh Ubuntu 26.04 node with an old project override, WHEN its
    # actual installation role runs, THEN it stops before invoking installers.
    (node[0] / 'no-k3s').touch()
    (node[0] / POLICY).unlink()
    result = run_role(node, k3s_upgrade=False, k3s_version='v1.36.5+k3s1')
    assert result.returncode != 0 and 'New Ubuntu 26.04 installations require' in result.stdout
    assert not events(node)
    assert not (node[0] / POLICY).exists()
