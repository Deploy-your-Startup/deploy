# Reusing a verified PR build

The service workflow can reuse production images from a successful
pull-request run after a push. It compares the tracked Git tree, complete caller
inputs, resolved service matrix, calling workflow identity and immutable shared
CI runtime revision. Squash, merge and equivalent direct-push commits can reuse
the same result even when their commit SHAs differ.

Direct pushes to the deployment branch remain supported. Branch protection and
an up-to-date-branch rule are not prerequisites. Without matching evidence the
normal build, configured integration/lint/coverage checks and enabled E2E suite
all run before publication. Required checks remains the deployment gate.

## Controls and compatibility

`reuse_pr_build` defaults to `true` in
`build-and-deploy-service.yml`. Set it to `false` to force fresh builds
and checks, including after a dependency or base-image security update. Manual
`workflow_dispatch` runs always execute fresh checks, regardless of this input.

Both Django and Vue application templates already call this build workflow;
there are no portfolio names, account-specific settings or per-project patches
in this mechanism. Cloudflare Pages workflows do not reuse PR evidence; their
existing checks remain unchanged.

The first PR after adoption runs in full and creates the evidence for its push.
An existing project must pin a release containing this feature: run
`startup update` and review the new workflow references and role pin. Do not
confuse it with `startup template update` (Copier).

Jobs selecting or restoring evidence require `actions: read`, `contents: read`
and `pull-requests: read` to recover the merged PR associated with its commit. PR jobs
need no registry-write credentials or deployment secrets for reuse. The normal
post-gate publication job retains its existing registry/deployment permissions.

## Evidence and failure behavior

Each image job uploads an immutable OCI archive with one-day retention.
Only the successful required-checks job records the source, configuration and
the exact artifact IDs and SHA-256 digests for **every** service. A push accepts
that record only after the entire PR workflow has completed successfully.
The trusted loader pins shared test, coverage and browser actions to the same
commit as the reusable workflow, including callers that reference a moving ref.

Selection validates the source merge against GitHub's original base and head,
reconstructs its tree with Git, verifies the workflow/runtime identity, and checks
all referenced images. It does not trust an image tag or a JSON assertion alone.
Evidence expires after one day. A single service can use one tracked
top-level directory such as `frontend=./frontend`. The Git tree includes
that directory. Other additional contexts, fork PRs, unknown runtimes,
missing metadata and incomplete reruns keep the full pipeline. An evidence lookup API failure also falls back to full checks.

Resolving the shared workflow revision is required even for fresh checks. If
Actions metadata is missing, ambiguous or unavailable, the runtime loader stops
before loading any shared action. It never falls back to `main`; correct the
metadata access and rerun the workflow.

The publish job revalidates the selected evidence and checks the downloaded ZIP
against GitHub's immutable artifact digest before passing the OCI archive to
the image transfer tool. It does not execute files from the PR archive. If an
artifact disappears, changes or fails verification **after** selection, the job
fails before registry login/publication; rerun manually for fresh checks. No
failed, cancelled or unexpectedly skipped fresh checks authorize deployment.

The publish job pushes the run tag and `latest` from the same OCI archive and
never reads a tag back from the registry, which may not serve a just-pushed
manifest yet. Fresh image artifacts are named per run attempt, so a failed
deploy needs **Re-run all jobs**; **Re-run failed jobs** finds no artifact.

Images and checks must depend on tracked source and the declared workflow
inputs. Branch-name/commit-derived build behavior, mutable external build
contexts and fresh upstream dependency resolution are not represented by a Git
tree. Use fresh checks for those requirements. Build reuse deliberately retains
the previously checked image; it does not claim that upstream tags or external
services are unchanged. New validation requirements should advance the shared
workflow revision, which invalidates earlier evidence.

## Cost and verification

Reuse saves repeated builds and test setup, but adds artifact storage and image
transfer, with one-day retention. The prepare/gate/publish jobs still execute.
The push run's preparation summary shows whether it reused a PR run or why
it ran full checks. GitHub and Git errors appear as fixed categories.
Measure representative rounded job minutes and storage before claiming savings.
Superseded PR runs are cancelled per workflow/ref/environment/service. Running
production workflows are not interrupted by a newer push.

`tests/test_verified_build_integration.py` exercises real Git histories, the
shipped selector, recorder, restore process and gate shell against a local HTTP
stand-in for GitHub. It covers successful reuse, direct pushes, mismatched
configuration, failed runs and corrupt/missing evidence. This is not evidence
of a successful hosted Actions rollout or a production deployment. Keep the
existing application's required browser scenarios enabled and verify the first
PR, matching push and direct push in a consumer before declaring adoption done.
