"""Run the shipped publication command against a local image-transfer boundary."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

# A registry stand-in with two real-world constraints: repository paths must be
# lowercase, and a manifest that was just pushed may not be readable yet. GHCR
# has answered "manifest unknown" for a tag pushed a second earlier.
SKOPEO = '''import json
import os
from pathlib import Path
import sys

source, destination = sys.argv[-2:]
for reference in (source, destination):
    if reference.startswith('docker://'):
        repository = reference.removeprefix('docker://').rsplit(':', 1)[0]
        if repository != repository.lower():
            sys.exit('repository name must be lowercase')
if source.startswith('docker://'):
    sys.exit(f'initializing source {source}: manifest unknown')
with Path(os.environ['COPY_LOG']).open('a') as output:
    output.write(json.dumps(sys.argv[1:]) + '\\n')
'''


def publish(tmp_path: Path, image: str) -> tuple[subprocess.CompletedProcess, list[list[str]]]:
    workflow = yaml.load(
        (ROOT / '.github/workflows/publish-service-images.yml').read_text(),
        Loader=yaml.BaseLoader,
    )
    step = next(item for item in workflow['jobs']['publish']['steps']
                if item.get('name') == 'Publish checked image without rebuilding')
    calls = tmp_path / 'copies.jsonl'
    calls.touch()
    skopeo = tmp_path / 'skopeo'
    skopeo.write_text(f'#!{sys.executable}\n' + SKOPEO)
    skopeo.chmod(0o755)
    # Actions executes the exact Bash command with its resolved image and run number.
    result = subprocess.run(['bash', '--noprofile', '--norc', '-e', '-o', 'pipefail', '-c', step['run']], env={
        **os.environ, 'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'],
        'IMAGE': image, 'TAG': '42', 'RUNNER_TEMP': str(tmp_path), 'COPY_LOG': str(calls),
    }, capture_output=True, text=True, timeout=10)
    return result, [json.loads(line) for line in calls.read_text().splitlines()]


@pytest.mark.parametrize('repository,service', [
    ('ExampleOwner/Journal', 'backend'),
    ('ExampleOwner/Journal', 'frontend'),
    ('exampleowner/journal', 'backend'),
])
def test_publication_uses_lowercase_repository_for_both_image_tags(tmp_path, repository, service):
    # GIVEN the real publication step and a registry boundary that rejects uppercase paths.
    image = f'ghcr.io/{repository}-{service}'

    # WHEN the step publishes the checked image.
    result, copied = publish(tmp_path, image)

    # THEN both tags are pushed from the checked archive to the lowercase image.
    assert result.returncode == 0, result.stderr
    assert [arguments[-2:] for arguments in copied] == [
        [f'oci-archive:{tmp_path}/production-image.tar', f'docker://{image.lower()}:42'],
        [f'oci-archive:{tmp_path}/production-image.tar', f'docker://{image.lower()}:latest'],
    ]
    assert all(arguments[:2] == ['copy', '--all'] for arguments in copied)


def test_publication_never_reads_back_the_tag_it_just_pushed(tmp_path):
    # GIVEN a registry that does not serve a freshly pushed manifest yet.
    image = 'ghcr.io/exampleowner/journal-frontend'

    # WHEN the step publishes the run tag and latest.
    result, copied = publish(tmp_path, image)

    # THEN publishing succeeds because latest comes from the same local archive.
    assert result.returncode == 0, result.stderr
    assert not any(arguments[-2].startswith('docker://') for arguments in copied)
