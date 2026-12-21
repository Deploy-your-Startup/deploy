"""Reuse immutable PR artifacts only after verifying their source, runtime and run.

The GitHub API is the trust boundary. A cache lookup never decides which checks
are required: the reusable workflow supplies its complete configuration. Lookup
failures run the normal pipeline; restore failures stop before publication.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
import zipfile

SCHEMA = 1
MAX_AGE = timedelta(days=1)
MAX_PROOF_BYTES = 1024 * 1024
MAX_IMAGE_BYTES = 16 * 1024 ** 3


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        redirected = super().redirect_request(request, response, code, message, headers, url)
        if urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(request.full_url).netloc:
            redirected.remove_header('Authorization')
        return redirected


class InvalidEvidence(ValueError):
    """A rejection with a fixed message safe to show in Actions."""


def api(path, destination=None, limit=MAX_PROOF_BYTES):
    base = os.environ.get('GITHUB_API_URL', 'https://api.github.com').rstrip('/')
    request = urllib.request.Request(base + '/repos/' + os.environ['GITHUB_REPOSITORY'] + '/' + path,
                                     headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                                              'Accept': 'application/vnd.github+json',
                                              'X-GitHub-Api-Version': '2022-11-28'})
    with urllib.request.build_opener(SafeRedirect()).open(request, timeout=30) as response:
        if destination is None:
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError('API response exceeds limit')
            return json.loads(data)
        digest = hashlib.sha256()
        size = 0
        with destination.open('wb') as output:
            while block := response.read(1024 * 1024):
                size += len(block)
                if size > limit:
                    raise ValueError('Artifact exceeds limit')
                digest.update(block)
                output.write(block)
        return 'sha256:' + digest.hexdigest()


def output(**values):
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        for key, value in values.items():
            stream.write(f'{key}={value}\n')


def git(*arguments):
    return subprocess.check_output(['git', *arguments], cwd=os.environ['GITHUB_WORKSPACE'], text=True).strip()


def runtime_matches(run, revision):
    expected = os.environ['BUILD_SHARED_REPOSITORY'] + '/.github/workflows/build-and-deploy-service.yml@'
    refs = [item for item in run.get('referenced_workflows', []) if item['path'].startswith(expected)]
    return len(refs) == 1 and refs[0]['sha'] == revision


def changed_services(run, matrix):
    """Only narrow independent contexts with a known base. Never skip a missed deploy."""
    services = matrix['include']
    event = os.environ['GITHUB_EVENT_NAME']
    if len(services) < 2 or event not in ('pull_request', 'push'):
        return matrix
    payload = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_bytes())
    base = git('rev-parse', 'HEAD^1')
    if event == 'pull_request':
        if base != payload['pull_request']['base']['sha']:
            return matrix
    else:
        if payload['before'] != base or payload['forced'] or os.environ['GITHUB_RUN_ATTEMPT'] != '1':
            return matrix
        # A failed, superseded or manual predecessor requires a complete rollout.
        query = urllib.parse.urlencode({'branch': run['head_branch'], 'per_page': 2})
        runs = api(f"actions/workflows/{run['workflow_id']}/runs?{query}")['workflow_runs']
        if len(runs) != 2 or runs[0]['id'] != run['id']:
            return matrix
        previous = runs[1]
        if (previous['event'] != 'push' or previous['head_branch'] != run['head_branch']
                or previous['head_sha'] != base or previous['conclusion'] != 'success'
                or not runtime_matches(previous, os.environ['BUILD_REVISION'])):
            return matrix
        jobs = api(f"actions/runs/{previous['id']}/jobs?per_page=100")['jobs']
        if not any(step['name'] == 'Deploy service' and step['conclusion'] == 'success'
                   for job in jobs for step in job.get('steps', [])):
            return matrix
    paths = subprocess.check_output(['git', 'diff', '--no-renames', '--name-only', '-z', base, 'HEAD'],
                                    cwd=os.environ['GITHUB_WORKSPACE']).decode().split('\0')[:-1]
    roots = {path.partition('/')[0] if '/' in path else None for path in paths}
    if not roots or not roots < {item['service'] for item in services}:
        return matrix
    return {'include': [item for item in services if item['service'] in roots]}


def identity():
    configuration = json.loads(os.environ['BUILD_CONFIGURATION'])
    matrix = json.loads(os.environ['BUILD_MATRIX'])
    revision = os.environ['BUILD_REVISION']
    if not configuration.get('reuse_pr_build', True) or not re.fullmatch('[0-9a-f]{40}', revision):
        return None, None, None
    # A single local directory is covered by the same tree. External sources,
    # symlinks and coupled service matrices still require fresh checks.
    services = matrix['include']
    if any(item['additional_build_context'] for item in services):
        local = re.fullmatch(r'[A-Za-z0-9_-]+=\./([A-Za-z0-9_-]+)', services[0]['additional_build_context'])
        if len(services) != 1 or not local or git('cat-file', '-t', 'HEAD:' + local[1]) != 'tree':
            return None, None, None
    run = api('actions/runs/' + str(int(os.environ['GITHUB_RUN_ID'])))
    if not runtime_matches(run, revision):
        return None, None, None
    if os.environ['BUILD_MODE'] == 'prepare':
        try:
            selected = changed_services(run, matrix)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            selected = matrix
        if selected != matrix:
            matrix = selected
            output(matrix=json.dumps(matrix))
            print('Changed services:', ', '.join(item['service'] for item in matrix['include']))
    value = {
        'schema': SCHEMA, 'repository': os.environ['GITHUB_REPOSITORY'],
        'tree': git('rev-parse', 'HEAD^{tree}'), 'runtime': revision,
        'configuration': configuration, 'matrix': matrix,
        'workflow_id': run['workflow_id'], 'workflow_path': run['path'].split('@')[0],
    }
    key = hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return value, key, run


def artifact(artifact_id, run_id, name, expected_digest=None):
    item = api('actions/artifacts/' + str(int(artifact_id)))
    if (item['expired'] or item['name'] != name or item['workflow_run']['id'] != run_id
            or not re.fullmatch('sha256:[0-9a-f]{64}', item.get('digest', ''))
            or (expected_digest is not None and item['digest'] != expected_digest)):
        raise InvalidEvidence('An artifact was expired or did not match its recorded identity')
    return item


def download(item, destination, limit):
    digest = api(f"actions/artifacts/{int(item['id'])}/zip", destination, limit)
    if digest != item['digest']:
        raise InvalidEvidence('An artifact download did not match its recorded digest')


def validate(proof_id, expected, key):
    metadata = api('actions/artifacts/' + str(int(proof_id)))
    run_id = metadata['workflow_run']['id']
    metadata = artifact(proof_id, run_id, 'verified-pr-' + key)
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / 'proof.zip'
        download(metadata, archive, MAX_PROOF_BYTES)
        with zipfile.ZipFile(archive) as zipped:
            if zipped.namelist() != ['proof.json'] or zipped.getinfo('proof.json').file_size > MAX_PROOF_BYTES:
                raise InvalidEvidence('The proof archive had an invalid format')
            proof = json.loads(zipped.read('proof.json'))
    if proof['identity'] != expected or proof['run_id'] != run_id:
        raise InvalidEvidence('The proof did not match this source and configuration')
    run = api('actions/runs/' + str(int(run_id)))
    created = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
    if (run['event'] != 'pull_request' or run['status'] != 'completed' or run['conclusion'] != 'success'
            or run['run_attempt'] != proof['attempt'] or run['workflow_id'] != expected['workflow_id']
            or run['path'].split('@')[0] != expected['workflow_path']
            or run['repository']['full_name'] != expected['repository']
            or run['head_repository']['full_name'] != expected['repository']
            or not timedelta(0) <= datetime.now(timezone.utc) - created <= MAX_AGE
            or not runtime_matches(run, expected['runtime'])):
        raise InvalidEvidence('The PR run was outdated or did not meet reuse requirements')
    source_sha = proof['source_sha']
    if not re.fullmatch('[0-9a-f]{40}', source_sha):
        raise InvalidEvidence('The proof contained an invalid source commit')
    commit = api('git/commits/' + source_sha)
    # GitHub commonly clears run.pull_requests after merging/deleting the branch.
    # Recover the closed PR through its run-bound head commit, not a proof-supplied number.
    if not re.fullmatch('[0-9a-f]{40}', run['head_sha']):
        raise InvalidEvidence('GitHub returned an invalid PR head')
    pulls = run.get('pull_requests') or api(f"commits/{run['head_sha']}/pulls?per_page=100")
    parents = [parent['sha'] for parent in commit['parents']]
    matching = {(pull['base']['sha'], pull['head']['sha']) for pull in pulls
                if [pull['base']['sha'], pull['head']['sha']] == parents
                and pull['head']['sha'] == run['head_sha']}
    if len(matching) != 1:
        raise InvalidEvidence('GitHub did not identify the original PR merge')
    base, head = matching.pop()
    if (not all(re.fullmatch('[0-9a-f]{40}', sha) for sha in (base, head))
            or head != run['head_sha'] or commit['tree']['sha'] != expected['tree']
            or [parent['sha'] for parent in commit['parents']] != [base, head]):
        raise InvalidEvidence('The proof did not point to the checked PR source')
    # The proof itself is untrusted. Reconstruct the merge tree from GitHub's
    # recorded base/head; never accept an arbitrary commit supplied in a JSON file.
    comparison = api(f'compare/{base}...{head}')
    ancestor = comparison['merge_base_commit']['sha']
    if not re.fullmatch('[0-9a-f]{40}', ancestor):
        raise InvalidEvidence('GitHub returned an invalid merge base')
    git('fetch', '--quiet', '--no-tags', '--depth=1', 'origin', base, head, ancestor)
    reconstructed = git('merge-tree', '--write-tree', '--merge-base=' + ancestor, base, head).splitlines()[0]
    if reconstructed != expected['tree']:
        raise InvalidEvidence('The reconstructed PR merge tree differed from the push')
    services = {item['service'] for item in expected['matrix']['include']}
    if set(proof['images']) != services:
        raise InvalidEvidence('The proof did not cover all service images')
    for service, item in proof['images'].items():
        artifact(item['id'], run_id, f"{service}-production-image-{proof['attempt']}", item['digest'])
    return proof


def report_selection(message):
    print(message)
    if os.environ['GITHUB_EVENT_NAME'] == 'push' and os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
            summary.write(f'PR build reuse: {message}\n')


def prepare():
    output(reuse='false', record='false')
    try:
        expected, key, _ = identity()
        if expected is None:
            report_selection('Full checks because reuse is disabled or the runtime or build context is ineligible.')
            return
        output(key=key)
        if os.environ['GITHUB_EVENT_NAME'] != 'push':
            print('Full checks: PR and manual runs execute fresh checks.')
            return
        query = urllib.parse.urlencode({'name': 'verified-pr-' + key, 'per_page': 100})
        candidates = api('actions/artifacts?' + query)['artifacts']
        if not candidates:
            report_selection('Full checks because no evidence matched the current tree, runtime and configuration.')
            return
        rejections = set()
        for item in candidates:
            try:
                proof = validate(item['id'], expected, key)
            except InvalidEvidence as error:
                rejections.add(str(error))
                continue
            except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, subprocess.SubprocessError):
                # External exception text can contain signed URLs.
                rejections.add('Evidence or GitHub metadata could not be read')
                continue
            output(reuse='true', proof_id=item['id'])
            report_selection(f"Reused verified PR run {int(proof['run_id'])} for tree {expected['tree']}.")
            return
        report_selection('Full checks because evidence could not be verified. ' + '. '.join(sorted(rejections)) + '.')
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # API errors, unavailable artifacts and direct pushes must not bypass tests.
        report_selection('Full checks because the evidence lookup failed.')


def record():
    output(record='false')
    try:
        expected, key, run = identity()
        if expected is None or os.environ['GITHUB_EVENT_NAME'] != 'pull_request':
            return
        run_id = int(os.environ['GITHUB_RUN_ID'])
        attempt = int(os.environ['GITHUB_RUN_ATTEMPT'])
        if run['head_repository']['full_name'] != expected['repository']:
            return  # Forks keep their full checks, without becoming reusable evidence.
        items = api(f'actions/runs/{run_id}/artifacts?per_page=100')['artifacts']
        images = {}
        for service in expected['matrix']['include']:
            name = f"{service['service']}-production-image-{attempt}"
            matches = [item for item in items if item['name'] == name]
            if len(matches) != 1:
                raise ValueError('Image missing (including partial reruns)')
            item = artifact(matches[0]['id'], run_id, name)
            images[service['service']] = {'id': item['id'], 'digest': item['digest']}
        proof = {'identity': expected, 'source_sha': git('rev-parse', 'HEAD'),
                 'run_id': run_id, 'attempt': attempt, 'images': images}
        directory = Path(os.environ['RUNNER_TEMP']) / 'verified-build'
        directory.mkdir(exist_ok=True)
        (directory / 'proof.json').write_text(json.dumps(proof, sort_keys=True))
        output(key=key, record='true')
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print('Checks passed; reusable evidence unavailable. A push will run full checks.')


def restore():
    expected, key, _ = identity()
    if expected is None:
        raise ValueError('Reuse no longer eligible')
    proof = validate(os.environ['BUILD_PROOF_ID'], expected, key)
    service = os.environ['BUILD_SERVICE']
    item = proof['images'][service]
    metadata = artifact(item['id'], proof['run_id'], f"{service}-production-image-{proof['attempt']}", item['digest'])
    with tempfile.TemporaryDirectory(dir=os.environ['RUNNER_TEMP']) as directory:
        archive = Path(directory) / 'image.zip'
        download(metadata, archive, MAX_IMAGE_BYTES)
        with zipfile.ZipFile(archive) as zipped:
            if (zipped.namelist() != ['production-image.tar']
                    or zipped.getinfo('production-image.tar').file_size > MAX_IMAGE_BYTES):
                raise ValueError('Unexpected image archive contents')
            # Never extract paths, permissions or symlinks supplied by a PR artifact.
            with zipped.open('production-image.tar') as source, (Path(directory) / 'image.tar').open('wb') as target:
                shutil.copyfileobj(source, target)
        (Path(directory) / 'image.tar').replace(Path(os.environ['RUNNER_TEMP']) / 'production-image.tar')
    print(f"Restored verified image for {service} from PR run {proof['run_id']}.")


if __name__ == '__main__':
    {'prepare': prepare, 'record': record, 'restore': restore}[os.environ['BUILD_MODE']]()
