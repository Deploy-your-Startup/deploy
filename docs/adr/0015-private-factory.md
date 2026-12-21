# 0015 · Owner-managed private Factory Hub

The existing private infrastructure play owns the firewall, network, host,
Tailscale join and encrypted k3s. The optional factory-hub role runs only on
the selected private node. It delegates the existing pinned image build and
installation to the operator CLI. The operator supplies a reviewed task file
when a private runner profile is required. The role verifies the expected
controller, reader and namespace baseline on repeated deployments.

The first supported topology is a dedicated single-node cluster. The pilot
imports node-local images and uses a node-local seccomp profile, fixed
namespaces, local storage and privileged controller operations. It cannot
safely be treated as an ordinary application attachment. A future shared
cluster deployment needs owner-managed prerequisites, scoped permissions,
placement on prepared nodes, storage and resource budgets, an authenticated
private entry point and real cross-workload isolation tests. It must not
reconfigure the owner's firewall, k3s, other namespaces or storage.

A fresh deployment creates new storage. Restoring prior orders and prior
application state is a separate recovery operation.
