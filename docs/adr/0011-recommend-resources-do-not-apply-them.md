# 0011: Recommend resources, do not apply them

## Context

A mail server moved into a startup with guessed limits was killed for exceeding
its memory. Containers without limits in a shared cluster have the same risk:
the namespace default of 1 GiB applies without any message. Deployments stay
green in both cases. Automatic vertical scaling could correct values, but it may
restart single-instance services, follows memory leaks up to its maximum and
knows nothing about a service that has just been added.

## Decision

Owners decide on limits; the `deploy-your-startup` skill and the application
templates tell agents to ask. Every deployment ends with a report from the
`project-namespace` role. It names containers that inherit the shared default,
were `OOMKilled` or cannot start within the quota. The report runs as a handler,
after all services were applied, so application playbooks stay unchanged. It
warns and never fails a deployment.

The optional `vertical-pod-autoscaler` role installs only the VPA recommender.
Without the updater and admission controller, a recommendation reaches a pod
only through a reviewed manifest change.

## Consequences

Existing projects see warnings for services without a memory limit on shared
clusters, including the bundled Postgres, until their owners decide on values.
The report shows the state right after applying manifests: a container that runs
out of memory later appears in the next deployment's report. Guessed but
explicit limits are not detectable here. Automatic scaling needs a new decision.
