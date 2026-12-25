# Checking shared Ansible roles

Run the same checks locally and in CI:

```sh
mise run check
```

Global uv selects the interpreter committed in `.python-version`. The check
runtime is locked in `uv.lock`; no project or cloud credentials are needed.
`./make.sh lint` validates YAML, duplicate keys and misplaced task keywords.
`./make.sh test` loads every role and included task file through Ansible and
checks storage placement, teardown guards, secret censorship and Cloud-init
rendering. The restore integration test runs the actual playbook shell scripts
against a disposable Docker database using the role's pinned Postgres image,
with a Kubernetes boundary stand-in; it checks rows, role ownership and
password-free process arguments. Docker-backed checks skip when Docker is
unavailable. CI sets `STARTUP_REQUIRE_DOCKER_TESTS=1`, which turns a skip of the
container E2E and OS-upgrade node checks into a failure.
Set RESTORE_POSTGRES_IMAGE to another installed Postgres image for an
additional compatibility check. These checks do not provision infrastructure or
execute a deployment.

The KPI and Keycloak browser checks also need the pinned Chromium shell once:

```sh
uv sync --locked
uv run --locked playwright install --only-shell chromium
```

The tests install the collections pinned in `requirements.yml` into `.collections/`
and ignore those in `~/.ansible`, so they use the versions projects get. The first
run and every pin change need access to Ansible Galaxy.

`./make.sh test` runs independent scenarios in parallel pytest-xdist workers
against one Docker daemon. After their teardown, it runs the three-server K3s
encryption check, the resource report and VPA checks on a one-server K3s and the
KPI browser tests serially. This leaves Docker network
capacity for K3s and gives Chromium a stable network during navigation. Keycloak
runtime and passkey scenarios also run in this serial phase. They exercise production-mode
Keycloak/PostgreSQL, confidential clients, realm/session isolation, browser login,
passkey enrollment/password fallback, and a real database backup/restore. The
owner/attached-project tests separately run the shipped roles against a file-backed
Kubernetes boundary. Keycloak image pulls require access to `quay.io`; the pinned
Chromium build is downloaded from Playwright. Either phase failing makes the command fail. Grouping only the KPI scenarios on one
worker is insufficient: other workers can still change the host network while
Chromium is navigating. Give every container, image tag and Compose project a unique
name, publish only on loopback ports Docker or the kernel just chose, and filter
Docker queries by your own names or labels, never by shared image IDs. Docker
adds an IPv6 address to the host side of each new container interface about two
seconds after start, and Chromium aborts in-flight requests on that change with
`ERR_NETWORK_CHANGED`. Browser checks therefore wait for those addresses before
starting and before repeating a step that Chromium aborted with that error. The
separate browser phase prevents network changes from the other tests. Run
one scenario serially with `uv run --locked pytest -n0 tests/<file>.py`.

The CLI also provides a syntax-only command:

```sh
startup ansible validate --playbook tests/roles.yml \
  --inventory tests/inventory.ini --roles-path roles
```

Use a static test inventory to avoid provider lookups. The command uses local
files without refreshing shared roles or resolving a Vault password.

The native AppArmor migration checks execute the real k3s role on disposable
Ubuntu nodes and run the shipped probe script against a real PostgreSQL image.
They cover exact-file deletion, custom profiles/symlinks, approval and runtime
guards, reboot ordering, post-reboot SQL failure and interruption recovery.
Kubernetes, reboot and kernel policy loading use external boundary stand-ins;
forced stacking still needs a real Ubuntu 26.04 VM qualification. See
[the native migration](operational-safeguards.md#ubuntu-2604-containerd-apparmor-compatibility).

## CI workflows of this repository

| Workflow | Runs |
| --- | --- |
| `ci-roles.yml` | `./make.sh lint` and all tests, including Markdown links and testing policy, with Docker checks required |
| `ci-pinned-runtime.yml` | the immutable runtime dispatch of the composite actions |

The behaviour these checks protect is described in
[operational safeguards](operational-safeguards.md). Release steps live in
[releasing](releasing.md).
