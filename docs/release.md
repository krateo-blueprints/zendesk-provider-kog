---
type: Runbook
title: zendesk-provider-kog — release
description: How zendesk-provider-kog ships — the zendesk-kog, zendesk-organisations and zendesk-organisations-crd Helm charts to GHCR as OCI artifacts, the CI that gates every PR, and how consumers pin a version.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [release, oci, ghcr, helm]
timestamp: 2026-11-16T00:00:00Z
---

# Release

Three Helm charts ship from this repo as OCI artifacts:

- `oci://ghcr.io/krateo-blueprints/charts/zendesk-kog` (`helm/zendesk-kog/`)
- `oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations` (`helm/zendesk-organisations/`)
- `oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations-crd` (`helm/zendesk-organisations-crd/`)

No image is built: the charts contain only Kubernetes manifests.

## The charts (`release-oci.yaml`)

`version` and `appVersion` in each `Chart.yaml` are the literal placeholder
`CHART_VERSION`; nothing is hand-maintained. Pushing a **bare-semver** tag (`0.3.0`, never
`v0.3.0`) runs `.github/workflows/release-oci.yaml`, which:

1. checks that the commit has a successful `charts.yaml` run;
2. calls the shared `release-oci` workflow, which checks the version is a plain `X.Y.Z`,
   checks that every image the charts reference exists, stamps `CHART_VERSION` from the tag,
   adds the provenance annotations (`org.opencontainers.image.revision`, `.source`,
   `.version` and `.ref.name`) and packages every chart under `helm/`;
3. pushes each package to `oci://ghcr.io/krateo-blueprints/charts`. A version already
   published with identical contents is skipped; one published with different contents is
   refused;
4. reads every pushed chart back anonymously, and fails if its visibility does not match the
   repository's (every package must be public);
5. checks that the packages are exactly `zendesk-kog`, `zendesk-organisations` and `zendesk-organisations-crd` at the tag
   version.

All three are published at every tag, so they carry the same version. The charts are not
in the Marketplace index (`index_channel: none`). A manual run of the workflow is a
rehearsal: the dispatch needs a `chart_version` and `dry_run` defaults to true, which builds
and checks everything and pushes nothing. The same tag runs `release-notes.yaml`, the shared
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

Install each chart with an explicit `--version` ([usage](./usage.md)). All charts are
published at every tag, so they share one version per
release; versions published before this change may differ between `zendesk-kog` and `zendesk-organisations`.
