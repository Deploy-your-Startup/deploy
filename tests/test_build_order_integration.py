"""Run the push gate against Git history and a local GitHub CLI boundary."""
import json
import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / '.github/actions/wait-for-builds/wait.rb'


@pytest.fixture
def push(tmp_path):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path, text=True).strip()

    git('init', '-q')
    workflows = tmp_path / '.github/workflows'
    workflows.mkdir(parents=True)
    (workflows / 'build-and-deploy-app.yml').write_text(
        "on:\n  push:\n    branches: [main]\n    paths: ['app/**', 'package*.json']\n")
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'initial')
    first = git('rev-parse', 'HEAD')
    gh = tmp_path / 'gh'
    gh.write_text("""#!/bin/sh
echo "$@" >> calls
test "$RESULT" != denied || exit 1
if [ "$RESULT" = delayed ]; then
  case $(wc -l < calls | tr -d ' ') in
    1) echo '{"workflow_runs":[]}'; exit;;
    2) echo '{"workflow_runs":[{"run_number":1,"status":"queued"}]}'; exit;;
  esac
  RESULT=success
fi
printf '{"workflow_runs":[{"run_number":1,"status":"completed","conclusion":"%s"}]}' "$RESULT"
""")
    gh.chmod(0o755)

    def invoke(result, change=None):
        if change:
            (tmp_path / change).write_text('change')
            git('add', change)
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'change')
        event = tmp_path / 'event'
        event.write_text(json.dumps({'before': first if change else '0' * 40}))
        return subprocess.run(['ruby', str(SCRIPT)], cwd=tmp_path, text=True,
            capture_output=True, timeout=10, env={**os.environ, 'PATH': f"{tmp_path}:{os.environ['PATH']}",
            'RESULT': result, 'GITHUB_EVENT_PATH': str(event), 'GITHUB_SHA': git('rev-parse', 'HEAD'),
            'GITHUB_REF_NAME': 'main', 'GITHUB_REPOSITORY': 'owner/app', 'POLL_SECONDS': '0.01'})
    return invoke


def test_first_push_waits_for_late_registration_and_publication(push, tmp_path):
    # GIVEN an initial push where the image run is not yet listed
    # WHEN direct deployment reaches the gate before publication
    result = push('delayed')
    # THEN only the matching successful push unblocks it
    assert result.returncode == 0, result.stderr
    calls = (tmp_path / 'calls').read_text().splitlines()
    assert len(calls) == 3
    assert all('build-and-deploy-app.yml/runs' in c and 'event=push' in c
               and 'branch=main' in c and 'head_sha=' in c for c in calls)


@pytest.mark.parametrize('outcome', ['failure', 'cancelled', 'denied', 'skipped'])
def test_combined_push_fails_closed(push, outcome):
    # GIVEN a matching build on a subsequent push
    # WHEN the build fails or its status is unreadable
    # THEN the direct application deployment must not run
    assert push(outcome, 'package.json').returncode != 0


def test_config_only_change_needs_no_build(push, tmp_path):
    # GIVEN path-filtered builds, WHEN only configuration changes
    # THEN no build API access is required
    assert push('denied', 'config').returncode == 0
    assert not (tmp_path / 'calls').exists()
