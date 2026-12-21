# 0014. Require hybrid key exchange on deployment runners

Hosted runners change frequently. A working SSH login alone cannot establish
the key exchange or authenticate a previously unknown host. Apply an explicit
OpenSSH allowlist to the Ansible SSH transport and its file transfers. Record
only recognized algorithm labels from fresh SSH negotiations in the job summary.
Multiplexed connections can reuse an earlier handshake.

Use the repository or environment variable `STARTUP_SSH_PQ` to choose
`required` (default, ML-KEM or SNTRUP with X25519), `mlkem-only`, or
`preferred` (OpenSSH defaults, permits classical fallback). Upgrade older
clients and servers before enforcing a narrower list. An incompatible endpoint
will fail the connection. Custom transports and direct Kubernetes API clients
are outside this policy.

For existing servers, obtain host keys independently through a trusted provider
console. Put verified OpenSSH known_hosts entries for every inventory endpoint
in `deployment/ssh_known_hosts`. Use hashed host names to avoid publishing
addresses. Set `STARTUP_SSH_REQUIRE_PINS=true` to reject a missing file.
With no file and no requirement, first provisioning accepts new hosts and warns.
This leaves the first connection exposed to impersonation on fresh runners.
Never trust an unauthenticated scan by itself. Verify a replacement key out of
band before changing the file. SSH signatures and key exchange are independent.
