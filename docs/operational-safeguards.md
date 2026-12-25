# Operational safeguards

What the shared roles do to keep routine runs from damaging a deployment.
Pinned versions live in each role's `defaults/main.yml`; this page describes
behaviour, not version numbers.

## Versions and upgrades

- New k3s installations use `k3s_version`; cert-manager uses
  `cert_manager_chart_version`. Existing clusters keep their versions until an
  explicit `startup ansible k3s-upgrade` or `cert-manager-upgrade`.
- Gateway API CRDs already managed by the cluster are preserved. An absent
  Gateway API is installed at `gateway_api_version`; a partial installation
  stops before overwriting any CRDs.
- Optional Hetzner charts (cloud controller, CSI, cert-manager DNS webhook) are
  pinned. They require provider-specific verification when enabled.
- Kubernetes modules use a pinned Python client in `/opt/startup-ansible`,
  leaving the distribution Python environment untouched.
- Changing `hetzner_os_image` affects only newly created servers. In-place
  release upgrades go through `startup ansible os-upgrade`; see the README.

## Ubuntu 26.04 containerd AppArmor compatibility

The stable [k3s v1.37.4+k3s1](https://github.com/k3s-io/k3s/releases/tag/v1.37.4%2Bk3s1)
release embeds [containerd v2.3.8-k3s1](https://github.com/k3s-io/k3s/blob/v1.37.4%2Bk3s1/go.mod),
whose [AppArmor source](https://github.com/k3s-io/containerd/blob/v2.3.8-k3s1/contrib/apparmor/template.go)
contains the exact `signal` and `ptrace` permissions for
`cri-containerd.apparmor.d//&unconfined` from
[the 2.3 backport](https://github.com/containerd/containerd/pull/14590).
[k3s v1.36.8+k3s1](https://github.com/k3s-io/k3s/releases/tag/v1.36.8%2Bk3s1)
with [containerd v2.3.8-k3s1.36](https://github.com/k3s-io/containerd/blob/v2.3.8-k3s1.36/contrib/apparmor/template.go)
is also source-verified for nodes staying on the 1.36 minor line; pass it
explicitly with `--k3s-version`. The default is the 1.37 minor line. A new default
never upgrades an installed node implicitly; existing project overrides remain
unchanged. A fresh Ubuntu 26.04 installation refuses an old explicit project
override instead of installing an unfixed runtime. Upgrade consecutive
Kubernetes minors only: nodes older than 1.36 need an explicit 1.36 step first.

This release no longer installs the temporary static profile or imports the
`containerd-apparmor` role. Before an Ubuntu 26.04 OS upgrade, fleet preflight
requires the reviewed running containerd server on **every** selected node.
Upgrade k3s and complete hotfix migration first. Keeping the old static policy
would also mask newer upstream hardening.

### Retiring an existing hotfix

The migration belongs to the explicit, serial k3s upgrade, not package updates
or normal infrastructure runs. First qualify it on a disposable Ubuntu 26.04
VM, verify application/database/media and cluster-state backups, a provider
recovery snapshot and a maintenance window covering every attached startup.
A single-node cluster has downtime. After adopting the reviewed deploy release,
run from the cluster owner's project, only with approval to reboot its nodes:

```sh
STARTUP_K3S_APPARMOR_MIGRATE=1 startup ansible k3s-upgrade \
  --working-directory deployment --environment production \
  --k3s-version v1.37.4+k3s1
```

The controller environment switch is necessary because shared playbooks do not
load project `group_vars`. It is off by default. It authorizes the extra reboot
and an ephemeral `postgres:18.6` check; it does not change application data.
The runtime image must be available to each node. A custom PostgreSQL image can
be supplied through `k3s_apparmor_postgres_image` in a reviewed custom playbook.

Only the regular, non-symlink file `/etc/apparmor.d/cri-containerd.apparmor.d`
with SHA256 `4399de54951e362baa46b46bc513814250637cc20f782eafdb3d768330ddb19e`
is eligible. A different file is preserved and reported for the administrator
to update through their own policy management. A custom profile is never
assumed to contain the native fix. An interrupted migration also refuses a
replacement custom file. No AppArmor or sysctl hardening setting is disabled.

The ordered path snapshots/drains as usual, installs the fixed k3s release,
checks the **running containerd server**, rechecks file identity, records the
boot ID and removes only that exact file. It then reboots the node before
uncordoning. A [plain daemon restart cannot replace an already loaded name](https://github.com/k3s-io/containerd/blob/v2.3.8-k3s1/contrib/apparmor/apparmor.go),
and unloading an in-use profile could unconfine surviving tasks; the reboot
avoids both. Fixed containerd generates the native policy at pod creation.
The disposable, node-pinned RuntimeDefault PostgreSQL probe runs its real gosu
entrypoint, `CHECKPOINT; SELECT 1;` and a clean fast shutdown. The role also
requires the native profile to be enforcing and forced stacking to remain `1`,
with the static file absent. The uniquely named check namespace and manifest
are cleaned up; no application namespace or database is modified.

`/var/lib/rancher/k3s/.startup-apparmor-migration` retains the original boot ID
until verification succeeds. Rerunning the same approved command resumes an
interruption after file removal and avoids repeating a completed reboot. A
failed check stops before uncordoning/advancing the fleet. Inspect the failed
node and journal before recovery; do not delete the marker to bypass a failure.
Afterward run real application SQL, restart the application's PostgreSQL pod
under its existing storage policy, and verify application readiness/HTTPS for
all attached startups. The ephemeral probe does not establish application health.

Docker integration checks verify real Ansible execution, filesystem guards,
interruption recovery and the real PostgreSQL probe script. Reboot, Kubernetes
and kernel enforcement there are external boundary stand-ins. On real single-node
Ubuntu 26.04 hosts (amd64 and arm64), the equivalent manual sequence was checked:
upgrade to v1.37.4+k3s1, removal of the exact hotfix file, then a reboot. With
forced stacking still `1`, the native profile was enforcing and application
PostgreSQL 15 and 18 started and completed `CHECKPOINT` without AppArmor denials.
**Real Ubuntu 26.04 VM qualification of the automated migration itself is still
outstanding**; these checks do not prove another production rollout.

## Servers

- `hetzner-server` creates servers with `force: true`, which lets the module
  resize a server by stopping it. A preflight refuses any run whose
  `server_type` differs from a running server. Pass `-e allow_server_resize=true`
  for one run only when the resize is intended; a rejected resize leaves the
  server stopped.
- Lowering `master_count` needs `allow_master_teardown`. Surplus workers are
  preserved unless the CLI is called with `--allow-worker-teardown`, which asks
  for confirmation (`--yes` confirms it for automation). Failed drains stop
  deletion; unmanaged pods or emptyDir data block a drain until resolved.

## Secrets

- Kubernetes Secrets are applied with task output and diffs censored. k3s
  installation tokens are passed through the environment in censored tasks.
- Ansible 15 also masks decrypted Vault values in its output as `$REDACTED$`.
  Keep `no_log: true` on tasks that handle secrets: masking only matches the
  exact value, not the Base64 copies in Secret manifests or values read from the
  environment. Projects get this masking once their locked CLI ships Ansible 15.
- New K3s clusters encrypt Kubernetes Secrets at rest with `secretbox`. New
  servers inherit the cluster's setting. Existing servers keep their configuration. To enable
  encryption on an existing cluster, verify a backup and its matching server
  token before following the [K3s migration procedure](https://docs.k3s.io/cli/secrets-encrypt#enable-secrets-encryption-on-an-existing-cluster).
- Tailscale OAuth secrets are exchanged on the controller. New nodes receive
  distinct single-use auth keys that expire after ten minutes; already joined
  nodes request none. A supplied `tskey-auth-` key keeps its own expiry and reuse
  policy; prefer OAuth for repeatable provisioning. Nodes provisioned before this
  exchange may still hold OAuth secrets in Cloud-init state.

## Data

- Projects may override the Postgres image; apply only patch updates within the
  existing major. Backups run once per cluster and are stored with owner-only
  permissions.
- Postgres records its storage node on the PV and constrains scheduling to that
  node. Existing placement is adopted. New multi-node databases require
  `postgres_storage_node`; conflicting placement or an absent data node stops the
  deployment. This is local storage without failover: node replacement needs a
  verified backup and restore.

## Network and DNS

- DNS zones are resolved with a pinned Public Suffix List, including suffixes
  such as `co.uk`. Existing delegated zones are preferred; `dns_zone_overrides`
  selects an explicit zone. Invalid domains or unrelated overrides stop before
  any DNS write.
- SSH accepts new host keys and rejects changed ones. The public Kubernetes API
  is closed by default (`firewall_api_source_ips: []`); clients reach it through
  the SSH tunnel from `startup ansible kubeconfig`. SSH stays public for hosted
  CI runners; restrict `firewall_ssh_source_ips` for fixed runners.
- Set `cert_manager_acme_email` to an operator-owned address if ACME contact
  notifications are wanted. No maintainer address is supplied.
