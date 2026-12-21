# Deploy Your Startup — shared deployment foundation

This repository contains the shared deploy workflows, composite actions, and
Ansible roles that Deploy Your Startup projects call directly and pin to a
release.

It combines the reusable GitHub Actions logic with the shared deployment assets
so projects can reuse one deployment foundation for each new startup. Workflows
and infrastructure remain in the user's own accounts and are open to
customization. Services provide their own build, lint and test commands, keeping
shared deployment independent of application languages.

**Harness Engineering for startups: Speed, Control and Scalability.**
Build quickly with reusable agent instructions, tools and automated checks,
while keeping ownership and room to grow.

Part of [Deploy Your Startup](https://deploy-your-startup.com). For your first
application, follow the [CLI quickstart](https://github.com/Deploy-your-Startup/cli#your-first-startup).
Contributor conventions live in [AGENTS.md](AGENTS.md); lasting design
decisions are recorded in [docs/adr](docs/adr/README.md).

## Private Factory Hub

The optional [Factory Hub role](roles/factory-hub/README.md) deploys a private
Hub to a dedicated single-node cluster through the operator CLI.

## Shared Keycloak authentication

Projects may opt into a shared Keycloak installation managed by the cluster
owner. Each startup gets its own realm and confidential client by default;
application deployment reuses the server and never upgrades it implicitly.
Authentication uses separate persistent storage and retained credentials.

The [Keycloak role](roles/keycloak/README.md) covers installation, explicit
owner updates, TLS, diagnostics, backup and recovery. The
[client role](roles/keycloak-client/README.md) configures realms, PKCE clients,
optional passkeys and declared session policies. The
[OAuth2 Proxy role](roles/oauth2-proxy/README.md#keycloak) consumes the generated
client credentials without changing the existing Auth0 defaults.

Adoption requires a release and a reviewed project deployment pin, followed by
explicit project configuration; merging these roles enables no production
service automatically. See [role distribution](docs/role-distribution.md) and
[the authentication decision](docs/adr/0010-owner-managed-shared-keycloak.md).

## Hetzner Inference for a backend

A backend can use its own Inference Token and monthly spending cap. From the
application repository, run the following with a version of the
[Startup CLI](https://github.com/Deploy-your-Startup/cli) that includes
`startup hetzner inference setup`. Pass `--dry-run` to preview the setup.

```bash
startup hetzner inference setup --environment production \
  --name sample-app-production --cost-cap 1.00
```

The CLI uses the read/write Hetzner Cloud credential for that environment,
then stores the new Inference Token in `deployment/group_vars/production.yml`
as the encrypted field `backend_hetzner_inference_token`. The amount is
EUR per calendar month before VAT. Use a distinct token name for each
application and environment. Requests Hetzner has already accepted can
take total usage above the cap.
[Hetzner limits](https://docs.hetzner.com/ai/inference-api/api-usage/limits/)

Add the field to the existing backend Secret template and keep the backend's
existing Secret reference. For example, with a Secret using `data`:

```yaml
data:
  HETZNER_INFERENCE_TOKEN: "{{ backend_hetzner_inference_token | b64encode }}"
```

Configure the backend to use `https://inference.hetzner.com/v1` and a model
from the Hetzner catalog. The backend authenticates with the Inference Token.
[API compatibility](https://docs.hetzner.com/ai/inference-api/api-usage/compatibility/)

## Available Workflows

### Generic Service Build and Deploy
- **File**: `.github/workflows/build-and-deploy-service.yml`
- **Type**: Reusable workflow
- **Features**:
  - Generic workflow for building and deploying any service
  - Configurable service name
  - Optional testing and linting through `./make.sh test` and `./make.sh lint`
  - Optional container E2E gate: `run_e2e`, `e2e_shards` (1–8, default 1) and
    `e2e_directory` (default `e2e_tests`)
  - Pull requests build and check without pushing images or deploying
  - Optional multi-platform support (amd64/arm64)
  - Standardized Docker image building and pushing
  - Deployment to configured environments

Version 2 removes `build-and-deploy-service-parallel.yml`. Before adopting v2,
rename that path to `build-and-deploy-service.yml` in any existing caller.
The old pinned releases remain available. Repository-only checks use the `ci-`
filename prefix; they are not reusable application workflows.

Service preparation also selects the E2E mode and validates the shard matrix;
the browser runner needs no additional preparation job. Standalone container
E2E callers keep their own preparation step. Disabled service E2E starts no
browser jobs; Dependabot PRs still require E2E.

Projects can set `preflight_script: scripts/check-project.sh` to run a lightweight
Bash check from the repository root in the existing preparation job, after
checkout and before build reuse is considered. It runs on PRs, pushes and manual
runs, including reused builds. A missing script or nonzero exit blocks the
verification gate and publication. Scripts must return nonzero on failed checks
(for example with `set -euo pipefail`). The default is empty, preserving existing
callers. No deployment secrets are passed to the preparation job.

Integration checks and the production image build run concurrently. With
`run_e2e: true`, browser checks also run before the required-checks gate. A
failed, cancelled or unexpectedly skipped check prevents publication and
deployment. Pull requests never publish or deploy. The production image is
exported as an OCI archive and published after the gate without rebuilding it.
Build caches are scoped per service and target. Browser shards load their
images locally and share a separate BuildKit cache. Only shard one exports
layers. Cache export failures do not bypass or block browser tests.

Verification and publication use separate concurrency groups. A new automatic
run cancels superseded verification for the same workflow, ref, environment and
application. Running publication, direct deployment and infrastructure share a
non-cancelling `startup-deploy-<environment>` lock across workflows and refs in
the consumer repository. The lock covers all services and the final health check.
Infrastructure waits happen before that lock; a nonblocking recheck inside it
fails if newer infrastructure is queued, running or failed. This prevents waiting
for a provisioning job that needs the very same lock.

After acquiring the lock, build and direct-deploy pushes skip mutation if a newer
push to their own workflow and branch exists. Manual redeployment may select a
historical revision. Freshness API failures block deployment. Already-started
deployment finishes when another push arrives. Separate repositories sharing a
cluster still need operator coordination.

The main service workflow path remains the same. Required checks appear under
`verify / Required checks`; update any branch rules that require the old job
name when adopting this revision. See [deployment scheduling](docs/deployment-scheduling.md)
for adoption and verification limits.

For an application with several services, supply `service: app` (the workflow's
concurrency/artifact prefix) and `services` as a JSON array, for example
`[{"service":"backend"},{"service":"frontend","run_tests":false,"require_coverage":false}]`.
Each entry inherits the common inputs and may override its test, lint, coverage,
platform and additional-context settings. Selected services build in parallel. One
browser suite gates publication of all of them. This avoids rebuilding and
rerunning the same browser suite separately for frontend and backend changes.

For independent service directories, a PR that changes only one directory checks
only that service. Pushes also require a successful deployment of the exact
parent on the same branch and workflow at the same shared revision. A missing
baseline, shared files, additional build contexts or manual runs select every
service. Set `reuse_pr_build: false` for coupled services that must always run
together. The selected matrix is part of the PR evidence. The browser gate and
project preflight still cover the application.

Infrastructure readiness runs in the existing verification gate before the
deployment lock. A configured health check runs in the publish job for one
service or after all deployments for multiple services. An empty `health_url`
starts no health runner and leaves live health unverified.

On push, direct Deploy waits up to one hour outside the deployment lock for
the same commit's matching `build-and-deploy-*.yml` workflows. Configuration
changes alone require no new image. Retry unsuccessful service workflows
before retrying Deploy. Manual deployments use the existing images.
The project namespace role waits for selected backend and frontend Deployment
rollouts. Set `startup_rollout_services` to the application role names that
match your Kubernetes Deployments if customizing a template. For public
projects run `startup verify` to check Actions, DNS, TLS and application health.
See [deployment order and limits](docs/adr/0013-service-publication-before-direct-deploy.md).


Run all tests locally. `run_e2e: false` skips the additional CI browser
run; `run_e2e: true` enables it. Dependabot PRs always run E2E in CI. See the [testing decision](docs/adr/0005-local-or-ci-e2e.md).

The E2E directory supplies two small files:

- `Dockerfile`, built with the **repository root** as its context. It contains
  the project's test tools and application dependencies, separate from the
  production image. Each shard builds into its runner's Docker daemon.
  The job summary includes the build time, and the workflow retains test reports
  and failure diagnostics.
- `compose.yml`, with a `test` service using `${E2E_IMAGE}` and the local
  dependencies it needs. Do not publish fixed host ports or use external/shared
  volumes. Each shard receives its own Compose project and database.

The test service receives `SHARD_INDEX` and `SHARD_TOTAL` through Compose. Its
project-owned command translates these into the test runner's options and
writes diagnostics and any coverage to `/reports`. The shared harness knows
no application language or browser framework. It preserves reports on failure
and removes the disposable stack afterwards. Application test commands must
return nonzero on failure. Use one worker per shard until tests support multiple
isolated databases. E2E artifacts are separate from integration coverage; their
percentages are not added or averaged.

When the project command runs multiple test suites, distribute each suite
explicitly: forward the shard selection to every shardable suite, or assign
whole suites to specific shards. Running an unsharded secondary suite on every
runner duplicates work. Keep the default single shard until measured elapsed
time and total runner minutes justify additional isolated stacks.

Include application, E2E, Docker context and workflow paths in the caller's
triggers. For multi-service applications, every deployable service must wait
for the E2E gate; a separate unconnected E2E workflow does not block deployment.

See the [E2E execution guide](docs/e2e-execution.md) for triggers, skips and direct deployment exceptions.

### Container E2E
- **File**: `.github/workflows/container-e2e.yml`
- **Type**: Reusable workflow (`workflow_call`)
- **Features**:
  - Runs the same `Dockerfile`/`compose.yml` harness without a production build
  - Used by callers that deploy elsewhere, such as Cloudflare Pages; make the
    deploy job depend on it

### Deployment
- **File**: `.github/workflows/deploy.yml`
- **Type**: Reusable workflow (`workflow_call`)
- **Triggers**: Called by the project's own workflow; define push/manual triggers there
- **Features**:
  - Can be reused in other workflows
  - Deploys the services configured in the project playbook
  - Validates playbook syntax with the pinned startup CLI before server access
  - Optional `health_url`: require HTTP 2xx from a public HTTPS endpoint after deployment

### Infrastructure Deployment
- **File**: `.github/workflows/deploy-infrastructure.yml`
- **Type**: Reusable workflow and standalone workflow
- **Triggers**: Manual workflow dispatch
- **Features**:
  - Can be reused in other workflows
  - Deploys infrastructure changes via Ansible under the shared environment lock
  - Optional `health_url` for checking an existing application after maintenance;
    leave empty for first provisioning before an application exists

### Cloudflare Pages
- **File**: `.github/workflows/deploy-pages.yml`
- **Type**: Reusable workflow (`workflow_call`)
- **Features**:
  - Builds a static site and publishes it with Wrangler
  - Optional `environment`: store `CLOUDFLARE_API_TOKEN` and
    `CLOUDFLARE_ACCOUNT_ID` as secrets of an environment limited to `main`;
    they then override the caller's secrets and other branches cannot read
    them. Recommended for public repositories.

## Custom Actions

### Deploy Action
- **Location**: `.github/actions/deploy/action.yml`
- **Purpose**: Standardized deployment mechanism using Ansible
- **Features**:
  - Environment selection
  - Service-specific deployment
  - Vault integration for secrets management
  - SSH key management for secure deployments

### Join Tailnet Action
- **Location**: `.github/actions/join-tailnet/action.yml`
- **Purpose**: Put the runner on the tailnet for projects in private network mode
- **Features**:
  - No-op unless `network_mode: private` (environment file overrides `all.yml`)
  - Reads the CI OAuth client from the vault and masks it
  - Used by the Deploy Action; see "Private Network Mode" below

### Export Shared Roles Action
- **Location**: `.github/actions/export-shared-roles/action.yml`
- **Purpose**: Copy the bundled shared roles into `deployment/.shared-roles`
- **Features**:
  - Exports `roles/`, `ansible.cfg`, `requirements.yml`, both inventories and
    the shared playbooks (`backup-`, `restore-`, `update-vms-`, `os-upgrade-`,
    `k3s-upgrade-` and `dns-playbook.yml`)
  - Uses the project's pinned `shared-roles.ref` commit when it exists
  - Keeps CI secret-free for shared roles access

### Docker Test Action
- **Location**: `.github/actions/docker-test/action.yml`
- **Purpose**: Build Docker image for testing and run tests inside the container
- **Features**:
  - Builds Docker image up to the test stage
  - Runs tests in a container with database connection
  - Uses make.sh script for test execution
  - Copies `coverage/cobertura.xml` out of the test container and returns
    `coverage_file` when `./make.sh test` wrote it

### Coverage Report Action
- **Location**: `.github/actions/coverage-report/action.yml`
- **Purpose**: Show test coverage per service without knowing the service's language
- **Features**:
  - Reads only Cobertura XML, the file a service's `./make.sh test` may write to
    `<service>/coverage/cobertura.xml`
  - Adds line and branch rates to the job summary and keeps one pull request
    comment per service up to date
  - Shows the supplied `measured_from` test suites beside each service;
    reports without this label show `Not specified`
  - Optional by default; `required: true` fails on missing or invalid reports.
    No percentage threshold is enforced
  - Uses a small Python script in this repository; no third-party action or
    external coverage service

### Docker Build and Push

The generic service workflow calls `docker/build-push-action` directly. Configure
`platforms` (for example `linux/amd64,linux/arm64`) on the reusable workflow;
there is no separate bundled Docker build/push action.

### Wait for Infrastructure Action
- **Location**: `.github/actions/wait-for-infrastructure/action.yml`
- **Purpose**: Wait for an active infrastructure run before deploying services

### Setup Environment Action
- **Location**: `.github/actions/setup-environment/action.yml`
- **Purpose**: Sets up the CI environment for build and deployment
- **Features**:
  - Repository checkout
  - Environment preparation

### Internal actions of the build workflow

These are called by `build-and-deploy-service.yml`; projects do not
call them directly.

- `pin-ci-runtime`: resolves the immutable revision of the calling reusable
  workflow and loads the shared test, coverage and browser actions from it
- `verified-build`: records, selects and restores PR build evidence; see
  [verified PR builds](docs/verified-pr-builds.md)
- `container-e2e`: runs one E2E shard in its own Compose project

## Service Requirements

For a service to work with these workflows, it needs to include:

1. **Dockerfile** with the following:
   - A `test` stage/target for running tests
   - A production build stage for the final image

2. **make.sh** script with the following commands:
   - `test` command when `run_tests: true`
   - `coverage` command when `require_coverage: true` (see
     [Coverage harness contract](#coverage-harness-contract))
   - `lint` command when `run_lint: true` (checks only, no changes)
   - `format` command for local formatting and fixes
   - `run` command for starting the service
   - The script must be executable, use `set -e` and be located at the root of
     the service directory

Example minimal Dockerfile structure:
```dockerfile
FROM base-image:version as builder
# Build steps...

FROM builder as test
# Copy test files
COPY . .
# Setup for testing
RUN npm install
# Tests will be executed by calling make.sh test

FROM builder as production
# Final production image setup
...
# Start the service when container runs
CMD ["./make.sh", "run"]
```

Example make.sh script:
```bash
#!/bin/bash
set -e

case "$1" in
  test)
    echo "Running tests..."
    npm test
    ;;
  lint)
    npm run format:check
    npm run lint
    ;;
  format)
    npm run format
    npm run lint:fix
    ;;
  run)
    echo "Starting service..."
    node server.js
    ;;
  *)
    echo "Unknown command: $1"
    exit 1
    ;;
esac
```

## Usage in Your Projects

Projects call this public repository directly and pin one release: the
single external reference in `.github/workflows/startup.yml` configures
local operations and CI. Other project workflows call that local entry. Merging here changes no project; `startup update` moves a project to
the latest release as a reviewable change, and `startup ansible setup_ansible`
refreshes the local checkout. Do not hand-edit `deployment/.shared-roles`.
Projects that used a per-owner `deploy-your-startup` copy switch once with
`startup migrate deploy`.

In the examples below, replace `<commit-sha>` with the commit of a release of
this repository. A job that calls `build-and-deploy-service.yml` must grant the
permissions its nested jobs request, as shown: GitHub does not extend them to a
reusable workflow of another owner, and the run fails to start without them.
Avoid `@main`: a moving reference changes production CI without review. See [releasing and pinning](docs/releasing.md).
Enable `run_lint` only after the service implements `./make.sh lint`; it defaults
to false. Caller workflows need a `pull_request` trigger for checks before merge.
With `run_lint`, the workflow also runs `startup lint-contract` from the CLI
pinned in `deployment/pyproject.toml`. It fails on a `make.sh` without `set -e`,
`lint` without `format`, `uvx` calls, missing `.python-version`, an unpinned
ty, Django without `django-stubs`, `uv`/`python` in `mise.toml`, Git hooks, or
a service workflow without `pull_request` and `run_lint`. Older CLI pins only
warn; update the pin to enforce the contract.

To use these workflows in your projects, reference them in your repository's workflow files:

### Using the generic service workflow:

```yaml
name: Build and Deploy Frontend

on:
  push:
    branches: [main]
    paths:
      - frontend/**
      - .github/workflows/build-and-deploy-frontend.yml
  pull_request:
    paths:
      - frontend/**
      - .github/workflows/build-and-deploy-frontend.yml
  workflow_dispatch:

jobs:
  build-and-deploy:
    uses: Deploy-your-Startup/deploy/.github/workflows/build-and-deploy-service.yml@<commit-sha>
    permissions:
      contents: read
      actions: read
      pull-requests: write
      packages: write
      id-token: write
    with:
      service: frontend
      environment: production
      run_tests: true
      run_lint: true
      platforms: linux/amd64,linux/arm64
    secrets:
      VAULT_PASSWORD: ${{ secrets.VAULT_PASSWORD }}
```

### Reusing the deploy workflow:

```yaml
name: Custom Deployment Pipeline

on:
  workflow_dispatch:
    inputs:
      custom_param:
        description: 'Custom parameter'
        required: true
        type: string

jobs:
  pre-deploy:
    runs-on: ubuntu-latest
    steps:
      - name: Custom pre-deployment task
        env:
          CUSTOM_PARAM: ${{ inputs.custom_param }}
        run: |
          printf 'Running custom pre-deployment task: %s\n' "$CUSTOM_PARAM"
  
  deploy:
    needs: pre-deploy
    uses: Deploy-your-Startup/deploy/.github/workflows/deploy.yml@<commit-sha>
    with:
      environment: production
    secrets:
      VAULT_PASSWORD: ${{ secrets.VAULT_PASSWORD }}
```

### Deploying infrastructure as part of another workflow:

```yaml
name: Complete Deployment

on:
  workflow_dispatch:

jobs:
  deploy-infrastructure:
    uses: Deploy-your-Startup/deploy/.github/workflows/deploy-infrastructure.yml@<commit-sha>
    with:
      environment: production
    secrets:
      VAULT_PASSWORD: ${{ secrets.VAULT_PASSWORD }}
      
  deploy-services:
    needs: deploy-infrastructure
    uses: Deploy-your-Startup/deploy/.github/workflows/build-and-deploy-service.yml@<commit-sha>
    permissions:
      contents: read
      actions: read
      pull-requests: write
      packages: write
      id-token: write
    with:
      service: backend
      environment: production
    secrets:
      VAULT_PASSWORD: ${{ secrets.VAULT_PASSWORD }}
```

## Required Secrets

The following secrets need to be configured in your repository:

- `GITHUB_TOKEN`: Automatically provided by GitHub, used for container registry authentication
- `VAULT_PASSWORD`: Required for accessing deployment secrets in Ansible vault.
  The workflows pass it to the CLI as the `STARTUP_VAULT_PASSWORD` environment
  variable; the CLI reads it from there or, locally, from macOS Keychain.
- `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`: only for `deploy-pages.yml`

All other deployment secrets stay in the project's Ansible Vault.

## Project Structure Requirements

To use these workflows effectively, your project should follow this structure:

```
your-project/
├── backend/            # Backend service code with Dockerfile
├── frontend/           # Frontend service code with Dockerfile 
├── auth-proxy/         # Auth proxy service with Dockerfile
├── ai/                 # AI service with Dockerfile
└── deployment/         # Ansible deployment scripts
    ├── pyproject.toml   # Deployment dependencies (uv)
    ├── uv.lock          # Locked versions
    ├── playbook.yml     # Project-specific deployment
    └── group_vars/      # Public settings and encrypted secrets
```

## Shared infrastructure roles

New k3s installations default to `v1.37.4+k3s1`, including the native
containerd AppArmor fix for Ubuntu 26.04 PostgreSQL startup. Existing nodes are
upgraded only on request. The exact previously installed static hotfix has an
explicit, reboot-verified migration; custom profiles are preserved. See
[native policy migration](docs/operational-safeguards.md#ubuntu-2604-containerd-apparmor-compatibility).

The [weekly dependency audit](docs/role-dependencies.md) compares role defaults
and Ansible collections with stable upstream releases and maintains one review
issue. It never changes pins or deploys infrastructure.

Projects load shared roles from their pinned `.shared-roles` checkout:

| Role | Purpose and configuration |
| --- | --- |
| `postgres` | Local database; configure database credentials and storage placement in project group_vars. |
| `cert-manager` | TLS certificates; configure the ACME solver and operator contact. |
| [`vertical-pod-autoscaler`](roles/vertical-pod-autoscaler/README.md) | Optional usage-based resource recommendations, enabled by the cluster owner; never changes pods. |
| [`keycloak`](roles/keycloak/README.md) | Cluster-owner-managed authentication with separate storage, explicit upgrades and backups. |
| [`keycloak-client`](roles/keycloak-client/README.md) | Per-startup realms and confidential clients, optional passkeys and session policy. |
| [`oauth2-proxy`](roles/oauth2-proxy/README.md) | OIDC reverse proxy; set `base_domain`, `auth_domain`, `auth_audience`, and Vault values `oauth2_proxy_client_id`, `oauth2_proxy_client_secret`, `oauth2_proxy_cookie_secret`. Guard the project's role import/include with `oauth2_proxy_enabled \| default(false)`. |
| [`kpis`](roles/kpis/README.md) | Self-hosted, cookieless KPI tracking (Umami); set `base_domain`, `project_name`, `kpis_website_id`, and Vault values `kpis_db_password`, `kpis_app_secret`, `kpis_admin_password`. Guard the project's role import/include with `kpis_enabled \| default(false)`. |

oauth2-proxy defaults to an API subdomain and a namespace-local backend.
Configure `oauth2_proxy_host` and `oauth2_proxy_upstream` for another topology.
`oauth_enabled` is the old application-template toggle; a later template phase
will rename it. The shared role does not define a toggle default.

## Private Network Mode

`network_mode: private` in a project's `group_vars` takes the cluster off the
internet. The servers keep running on Hetzner, but every public port except
Tailscale's UDP 41641 is closed; the site, SSH and the Kubernetes API are only
reachable from devices on your tailnet. Nothing changes for how you work:
`startup ansible …`, `kubectl --context …` and the pipelines keep doing what
they did, over the tailnet instead of the public IP.

### How it fits together

| Piece | Public mode | Private mode |
|---|---|---|
| Firewall (`hetzner-firewall`) | 22, 80, 443, 6443 open | only UDP 41641 open |
| Inventory (`inventory.hcloud.yml`) | `ansible_host` = public IP | servers labelled `network=private` → MagicDNS name |
| New servers (`hetzner-server`) | – | join the tailnet on first boot via cloud-init |
| Existing servers (`tailscale` role) | only with `tailscale_enabled: true` | join over SSH, report `tailscale_ipv4` |
| Pipelines (`actions/deploy`) | unchanged | runner joins the tailnet as `tag:ci` first |
| `startup ansible kubeconfig` | `https://<public-ip>:6443` | `https://<node>:6443` (the node name is in k3s' certificate) |
| TLS (`cert-manager`) | `http01` or `dns01` | `dns01` required |
| DNS (project playbook) | `hetzner-dns` → public IP | `hetzner-dns` → tailnet IP (100.x), imported after the join |

A load balancer is refused in private mode: it is a public endpoint that cloud
firewalls do not cover.

### One-time tailnet setup

1. Tailnet policy — tags, and who may reach them:

   ```jsonc
   "tagOwners": {
     "tag:server": ["autogroup:admin"],
     "tag:ci":     ["autogroup:admin"],
   },
   "grants": [
     { "src": ["autogroup:admin"], "dst": ["tag:server"], "ip": ["*"] },
     { "src": ["tag:ci"], "dst": ["tag:server"], "ip": ["tcp:22", "tcp:6443"] },
   ],
   ```

2. Two OAuth clients (admin console → Settings → Trust credentials → Credential →
   OAuth), both with **Keys → Auth Keys → Write**: one tagged `tag:server` for the
   nodes, one tagged `tag:ci` for the pipelines. OAuth secrets do not expire,
   unlike auth keys. Descriptions accept only letters, digits and spaces.

3. Vault them from the project's `deployment/` directory. Run the command first,
   then generate the credential and paste into the hidden prompts — copying the
   command after the secret would put the command text into the vault. Paths
   are absolute on purpose: a relative `--create-in` resolves against the
   directory of the `-r` file, not the current one.

   ```bash
   read -rs "?Server client secret: " s && printf '%s' "$s" | startup secrets update -r "$PWD/group_vars/production.yml" --field-stdin tailscale_auth_key --create-in "$PWD/group_vars/production.yml"; unset s
   ```

   ```bash
   read -rs "?CI client ID: " id && echo && read -rs "?CI client secret: " sec && echo && printf '%s' "$id" | startup secrets update -r "$PWD/group_vars/production.yml" --field-stdin tailscale_ci_oauth_client_id --create-in "$PWD/group_vars/production.yml" && printf '%s' "$sec" | startup secrets update -r "$PWD/group_vars/production.yml" --field-stdin tailscale_ci_oauth_secret --create-in "$PWD/group_vars/production.yml"; unset id sec
   ```

### Switching an existing project

Two runs, so a broken tailnet can never lock you out:

1. `tailscale_enabled: true`, `cert_manager_solver: dns01` → `startup ansible infrastructure`.
   The nodes join over the still-open public SSH. Check `tailscale status` on
   your machine lists them.
2. `network_mode: private` → `startup ansible infrastructure`. Labels flip, the
   inventory switches to the tailnet, the firewall closes. Then
   `startup ansible kubeconfig` to point your context at the tailnet.

Going back is the same run with `network_mode: public`: the provisioning play
only talks to the Hetzner API, so it reopens the firewall even when SSH is
unreachable.

A server that is deleted and recreated leaves a stale device of the same name in
the tailnet, and the new one would join as `<name>-1`. The `tailscale` role
fails on that instead of letting the inventory reach the dead device — remove the
old device in the admin console.

## Backup and restore

`backup-playbook.yml` and `restore-playbook.yml` run from `.shared-roles/`
through the CLI:

```bash
startup ansible backup --working-directory deployment --environment production
startup ansible restore --help
```

Backup writes the database dump and media archive to
`~/Backups/<project>/<timestamp>/` on the operator's machine with owner-only
permissions. Restore selects the latest matching artifacts unless
`--backup-dir`, `--db-file` or `--media-file` choose them, and requires `--yes`.
Back up every startup on a cluster, attached ones included, before `update-vms`,
k3s or OS upgrades. Verify a restore into a disposable database before relying
on a backup.

## Dependabot Configuration

Dependabot updates GitHub Actions in this repository weekly. Application
dependency updates belong in the generated project repositories.

## Extending the Workflows

To add workflows for new service types, follow the pattern in the existing workflows with appropriate customizations for build, test, and deployment steps.

## Shared-cluster ownership

Shared-cluster bootstrap assigns each startup a dedicated namespace. The
`project-namespace` role registers an owner identity in `kube-system`, validates
it for attached projects, and rejects namespaces already owned by another
startup. Optional namespace policies provide LimitRange defaults, ResourceQuota
budgets and NetworkPolicy boundaries. They require an enabled network-policy
controller. Quotas do not reserve capacity or enforce local-volume disk limits.

The cluster owner provisions nodes and manages upgrades. Attached projects must
find cert-manager, the required DNS webhook and Gateway API CRDs already
installed; they never install or upgrade those components. The CLI rejects
cluster-changing operations from attached projects. Administrative SSH access
remains part of the current deployment contract, so this is for mutually trusted
applications under one operator. Local Postgres and media volumes are not highly
available; back up each startup separately before cluster maintenance.

The guards that keep routine runs from damaging servers, data or DNS are listed
in [operational safeguards](docs/operational-safeguards.md).

## Container resources

Every deployment ends with a resource report. It warns about containers that

- set no memory limit and silently get the shared-cluster default
  (`startup_container_default_memory_limit`, 1 GiB),
- were `OOMKilled`, or
- cannot start because the namespace quota (`startup_namespace_quota`) is used up.

The report never fails a deployment. It shows the state right after applying the
manifests; a later memory kill appears in the next report. For usage-based
suggestions, enable the optional
[Vertical Pod Autoscaler role](roles/vertical-pod-autoscaler/README.md). It only
recommends values and never restarts or changes pods.

## Ubuntu LTS release upgrades

The shared `os-upgrade-playbook.yml` and `os-upgrade` role support
`startup ansible os-upgrade`. The default is a preview; execution requires
`--execute`, `--backup-confirmed` and an HTTPS `--health-url`. See the
[CLI operation guide](https://github.com/Deploy-your-Startup/cli#ubuntu-lts-release-upgrades)
for prerequisites, backups, downtime and recovery. This requires releases of
both the CLI and shared roles containing the feature, followed by sync and
review of the project's immutable role pin.

The role permits reviewed consecutive LTS paths (initially 24.04 → 26.04),
checks Ubuntu's normal release offer and upgrades one node at a time. Future
LTS support extends `roles/os-upgrade/defaults/main.yml` after compatibility
qualification; the generic driver and CLI remain the same. No development
release is forced and changing `hetzner_os_image` does not upgrade existing nodes.

Run `mise run test` with Docker available to exercise the complete real
playbook against disposable Ubuntu nodes. Package management, file operations
and async execution are real; release upgrades, kernel reboots and k3s are
simulated system boundaries. Without Docker these node checks skip locally;
CI requires them. Before adding a supported path or releasing it for production,
also qualify a real disposable k3s deployment, including release availability,
SSH/reboot recovery, storage, networking and application HTTPS checks. Local
integration success alone is not live release compatibility.

## Immutable runtime in Actions

The project entry selects a self-contained release whose workflows, actions
and roles use the same revision. Local CLI operations read that entry and
verify clean Git checkouts or compare exports against that commit, without
separate committed pin or checksum files. Legacy callers retain the previous
`shared-roles.ref` / `shared-roles.sha256` contract for rollback. See
[releasing and pinning](docs/releasing.md).

## Coverage harness contract

Services keep normal local `./make.sh test` runs unmeasured. `./make.sh coverage`
runs measured integration tests and writes `coverage/cobertura.xml` with paths
relative to the service. The reusable build workflow accepts
`require_coverage: true` alongside `run_tests: true`; it calls the coverage verb,
requires a valid Cobertura report, and publishes a summary, PR comment and
`coverage-<service>` artifact. Existing callers remain optional by default.
Browser coverage is enabled explicitly by the application's E2E harness.

Set `coverage_measured_from: Integration` on a reusable build workflow caller
to label the measured test suites. Direct callers of the `coverage-report`
action use `measured_from`, for example `Integration + E2E` for combined data,
`E2E`, `Unit` or `Component`. This label applies to every report supplied in
that action call; use separate calls when reports measure different suites.
The reporter does not infer test types from Cobertura or the report title.
Only label suites whose execution contributed to the coverage data. A combined
report measures the union of covered code, not the sum of suite percentages.

## Contributing

Run `mise run check` with Docker available. The checks, including the KPI
browser checks against real Umami, OAuth2 Proxy and Traefik images, are
described in [checking shared roles](docs/role-checks.md).

## Deployment SSH security

See [SSH policy and host verification](docs/adr/0014-ssh-policy.md) before upgrading older servers.
