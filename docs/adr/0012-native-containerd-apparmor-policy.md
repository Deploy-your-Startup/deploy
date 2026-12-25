# 0012: Use native containerd AppArmor policy and reboot for hotfix retirement

## Context

Ubuntu forced profile stacking prevents PostgreSQL processes from signalling
peers when the default containerd profile lacks the exact stacked-peer rules.
The reviewed stable k3s releases now embed the upstream fix. A persistent
backported profile can mask later native security improvements. containerd
skips generating a profile whose name is already loaded in the kernel.

## Decision

Pin new installations to the fixed release on the stable Kubernetes 1.37 minor
line; the fixed 1.36 release remains an accepted explicit target. Stop
distributing the temporary profile. Retire only the byte-identical
managed hotfix through an explicitly approved serial k3s upgrade, after checking
the running fixed containerd server. Preserve custom profiles and symlinks.

Remove the known override on disk, then reboot the node rather than unload an
in-use profile. Record the original boot identity so interrupted runs resume
verification without repeating a completed reboot. Before uncordoning, run a
node-pinned RuntimeDefault PostgreSQL checkpoint/query/shutdown probe and verify
AppArmor enforcement and forced stacking. Require the reviewed runtime before
an Ubuntu 26.04 OS upgrade begins on any selected node.

## Consequences

The runtime supplies and maintains the policy. Migration adds an explicit node
reboot and ephemeral image pull; ordinary infrastructure runs do neither.
Docker scenarios test orchestration and real PostgreSQL, but cannot qualify the
Ubuntu host kernel. A disposable real Ubuntu 26.04 VM and application-specific
post-maintenance checks remain required before production rollout. See
[operational safeguards](../operational-safeguards.md#ubuntu-2604-containerd-apparmor-compatibility).
