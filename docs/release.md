---
type: Runbook
title: zendesk-provider-kog — release
description: How zendesk-provider-kog ships — the zendesk-kog and zendesk-organisations Helm charts to GHCR as OCI artifacts, the CI that gates every PR, and how consumers pin a version.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [release, oci, ghcr, helm]
timestamp: 2026-11-16T00:00:00Z
---

# Release

Two Helm charts ship from this repo as OCI artifacts:

- `oci://ghcr.io/krateo-blueprints/charts/zendesk-kog` (`helm/zendesk-kog/`)
- `oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations` (`helm/zendesk-organisations/`)

No image is built: the charts contain only Kubernetes manifests.

## The charts (`release-tag.yaml`)

`version` and `appVersion` in each `Chart.yaml` are the literal placeholder
`CHART_VERSION`; nothing is hand-maintained. Pushing a **bare-semver** tag (`0.3.0`, never
`v0.3.0`) runs `.github/workflows/release-tag.yaml`, which:

1. checks that every chart lives at `helm/<chart-name>/` and that its `name` matches the
   directory;
2. selects the charts to publish: those changed under `helm/` since the previous semver
   tag, or every chart when there is no previous tag or a change outside `helm/`;
3. stamps `CHART_VERSION` from the tag and adds the provenance annotations
   `org.opencontainers.image.revision`, `.source`, `.version` and `.ref.name`;
4. packages and pushes each chart to `oci://ghcr.io/<owner>/charts`;
5. warns (without failing) when a pushed chart is not anonymously pullable.

A tag that changes no chart fails. The same tag runs `release-notes.yaml`, the shared
release-notes workflow.

`helm/zendesk-kog/Chart.yaml` records `krateoSupportedVersion: ">= 2.5.1"`.

## PR-time checks

- **`charts.yaml`**: for every chart under `helm/`, stamped as the release stamps it,
  `helm lint --strict`, a `helm template` with a `global` value set, and helm-unittest
  1.2.1 on every chart with a `tests/` directory (at least one is required).
- **`preflight-refs.yaml`**: resolves every chart and image reference in the repo's YAML
  and JSON files anonymously against its registry; also weekly and on demand.
- **`security.yml`**: the shared `krateo-platformops/.github` security workflow on every PR
  and push to `main`.
- **`lint.yaml`**: the shared docs-standard linter
  (`krateo-platformops/.github/.github/workflows/lint-docs.yaml`), which enforces this
  documentation bundle on every PR.

## Version pinning downstream

Install each chart with an explicit `--version` ([usage](./usage.md)). Because only changed
charts are published, `zendesk-kog` and `zendesk-organisations` can sit at different
versions.
