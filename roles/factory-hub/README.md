# Private Factory Hub

Opt in from a trusted deployment playbook using a CLI with
`startup factory remote up`. Keep the existing private infrastructure play.
Scope the following play to the exact Tailscale inventory name.

```yaml
- hosts: factory-master-0
  gather_facts: false
  tags: [never, factory-hub]
  vars:
    factory_hub_dedicated: true
  roles:
    - factory-hub
```

Set `network_mode: private` in the environment group variables. Declare
`host: factory-master-0`, `environment: production` and `dedicated: true`
in deployment/factory-hub.yml. From the project root run
`startup factory remote up --dry-run` and then `startup factory remote up`.
Use `--provision` only with a reviewed private infrastructure play that
attaches an inbound firewall **before boot**, joins Tailscale and installs
encrypted k3s. The role itself does not order or remove resources.

The CLI on the controller builds the pinned Hub and checks the private SSH
target. The role inspects namespace ownership before installation. It never
reinstalls the base over an existing runner deployment. Use one ready amd64
node with local-path storage. An attached cluster with other applications is
unsupported. Keep public SSH, Kubernetes and web ingress closed, including
IPv6. Check the provider firewall separately.

The base is a synthetic pilot. To deploy a reviewed Kubernetes runner profile
set `factory_hub_profile: true` and supply deployment/factory-hub-profile.yml
as a project task list. This file owns the project-specific trusted images,
node seccomp policy, controller, offline namespace, worker permissions and
broker. Keep provider material in Vault, use no-log tasks and never send
credentials to jobs. This role does not ship a ready-made image bundle.
It skips the extension when factory-runners exists and checks both deployments
and the baseline deny policy. Repair interrupted extensions explicitly.
A policy check does not prove runtime isolation. Test the actual runner
before relying on isolation. The browser check verifies the signed-in Hub.
Neither check restores prior orders or proves an external model login.
