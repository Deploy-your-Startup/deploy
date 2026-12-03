"""Run the shipped publication command against a local image-transfer boundary."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('repository,service', [
    ('ExampleOwner/Journal', 'backend'),
    ('ExampleOwner/Journal', 'frontend'),
    ('exampleowner/journal', 'backend'),
])
def test_publication_uses_lowercase_repository_for_both_image_tags(tmp_path, repository, service):
    # GIVEN the real publication step and a registry boundary that rejects uppercase paths.
    workflow = yaml.load(
        (ROOT / '.github/workflows/publish-service-images.yml').read_text(),
        Loader=yaml.BaseLoader,
    )
    step = next(item for item in workflow['jobs']['publish']['steps']
                if item.get('name') == 'Publish checked image without rebuilding')
    calls = tmp_path / 'copies.jsonl'
    skopeo = tmp_path / 'skopeo'
    skopeo.write_text(f'#!{sys.executable}\n' + '''import json
import os
from pathlib import Path
import sys

for reference in sys.argv[-2:]:
    if reference.startswith('docker://'):
        repository = reference.removeprefix('docker://').rsplit(':', 1)[0]
        if repository != repository.lower():
            sys.exit('repository name must be lowercase')
with Path(os.environ['COPY_LOG']).open('a') as output:
    output.write(json.dumps(sys.argv[1:]) + '\\n')
''')
    skopeo.chmod(0o755)
    image = f'ghcr.io/{repository}-{service}'

    # WHEN Actions executes the exact Bash command with its resolved image and run number.
    result = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c', step['run']], env={
        **os.environ, 'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'],
        'IMAGE': image, 'TAG': '42', 'RUNNER_TEMP': str(tmp_path), 'COPY_LOG': str(calls),
    }, capture_output=True, text=True, timeout=10)

    # THEN the checked archive is published once and latest points to that same lowercase image.
    assert result.returncode == 0, result.stderr
    copied = [json.loads(line) for line in calls.read_text().splitlines()]
    assert [arguments[-2:] for arguments in copied] == [
        [f'oci-archive:{tmp_path}/production-image.tar', f'docker://{image.lower()}:42'],
        [f'docker://{image.lower()}:42', f'docker://{image.lower()}:latest'],
    ]
    assert all(arguments[:2] == ['copy', '--all'] for arguments in copied)
