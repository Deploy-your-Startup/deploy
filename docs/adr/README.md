# Architecture decision records

Each record states one lasting decision: context, decision and consequences.
Records 0001–0099 belong to this shared repository; projects number their own
records from 0100. Supersede a record with a new one instead of rewriting it.

| ADR | Decision |
| --- | --- |
| [0001](0001-projects-pin-releases-directly.md) | Projects pin releases of this repository directly |
| [0002](0002-reuse-verified-pr-builds.md) | Pushes may reuse a verified, equivalent PR build |
| [0003](0003-ssh-tunnel-instead-of-public-api.md) | The Kubernetes API is closed; access goes through SSH |
| [0004](0004-separate-verification-and-publication.md) | Cancel obsolete verification while protecting application publication |
| [0005](0005-local-or-ci-e2e.md) | Select local or CI browser verification without changing the test suite |
| [0006](0006-one-build-workflow.md) | One service build workflow; the parallel name is a deprecated alias |
| [0007](0007-releases-are-self-contained.md) | Each release is immutable and its references name its own tag |
| [0008](0008-workflow-organization-and-deployment-lock.md) | Remove the legacy alias and share a protected environment deployment lock |
| [0009](0009-one-project-deployment-version.md) | One native project reference configures local and CI deployment |
| [0010](0010-owner-managed-shared-keycloak.md) | The cluster owner manages persistent shared authentication; startups own their realms |
| [0011](0011-recommend-resources-do-not-apply-them.md) | Deployments report resource problems; VPA recommends but never changes pods |
| [0012](0012-native-containerd-apparmor-policy.md) | Retire the exact AppArmor hotfix through an approved reboot and native-policy PostgreSQL verification |
| [0013](0013-service-publication-before-direct-deploy.md) | Publish service images before applying the full project |
| [0014](0014-ssh-policy.md) | Require hybrid SSH key exchange and support pinned host keys in CI |
| [0015](0015-private-factory.md) | Keep the private Factory Hub on a dedicated owner-managed node |
