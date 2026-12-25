# 0013 — Publish service images before applying the full project

## Context

A first push schedules independent service and configuration workflows.
Applying a Deployment referencing latest can succeed before an image exists.
A lock serializes writers but cannot establish which one runs first.

## Decision

The direct deployment waits outside the environment lock for the matching
build-and-deploy-* push workflows to finish successfully. Use the checked-out
caller filters and Git history to distinguish configuration-only pushes from
runs that GitHub has yet to list. Require all push callers on branch creation.
Filter by branch and commit, fail on API errors or unsuccessful conclusions,
and bound the wait to one hour. Manual redeployments keep their existing path.
Service publication never waits for the direct deployment.

The project namespace handler checks the selected application roles after
the play applies the manifests. Require the current generation and all desired
replicas updated and available. A previous healthy replica cannot satisfy this
check during a failed update.

## Consequences

The gate targets the maintained templates' literal, directory and wildcard
patterns. Custom workflows with different names or filter syntax need review.
Missing runs (including GitHub path filtering limits) can time out. Re-run
failed builds before retrying direct deployment. Existing pinned projects
adopt this with startup update. Kubernetes availability cannot prove public
DNS, certificate issuance or HTTP health. Use health_url when configured and
startup verify for public first deployments.
