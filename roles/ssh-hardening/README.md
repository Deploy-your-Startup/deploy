# Disable SSH password authentication

Use this role in an explicitly selected maintenance play for Ubuntu nodes.
It disables password and keyboard-interactive SSH authentication. It checks
the effective global configuration before reloading `ssh.service` and restores
the managed drop-in if the validation or reload fails. The role leaves existing
public keys and SSH algorithm preferences in place.

On a shared cluster, run from the owner's project and account for every
attached application. Before applying the role, check how the operators and
deployment jobs log in, confirm a fresh key-only connection for each intended
access path, and verify that the provider console is available. If the server
uses `Match` blocks, check the effective settings for those users and source
addresses with `sshd -T -C`. Keep an existing session open until a fresh
key-only connection succeeds after the reload.

```yaml
- name: Disable password authentication on the cluster nodes
  hosts: hcloud
  gather_facts: false
  serial: 1
  become: true
  tasks:
    - name: Apply the SSH authentication policy explicitly
      ansible.builtin.import_role:
        name: ssh-hardening
      tags: [never, ssh-hardening]
```

In the owner project's playbook, the example can be selected with
`startup ansible deploy --working-directory deployment --environment production --service ssh-hardening`.
The project's existing `always` tasks still run. If a reviewed rollback is
needed after a successful reload, restore the previous drop-in or remove the
new file, validate with `sshd -t`, and reload `ssh.service` from the open
session or provider console.

See the [Ubuntu OpenSSH guide](https://ubuntu.com/server/docs/service-openssh/)
for drop-in precedence and configuration validation.
