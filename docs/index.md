---
type: Component
title: zendesk-provider-kog — index
description: The map of the zendesk-provider-kog doc bundle — the Krateo Operator Generator (KOG) blueprint that exposes the Zendesk end-user Requests API as the native ZendeskRequest custom resource, called directly by rest-dynamic-controller.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [kog, zendesk, requests, oasgen-provider, rest-dynamic-controller]
timestamp: 2026-11-16T00:00:00Z
---

# zendesk-provider-kog

zendesk-provider-kog is a **Krateo Operator Generator (KOG) blueprint** for Zendesk
support requests. It turns the Zendesk **Requests API** (`/api/v2/requests`, the end-user
view of a ticket) into one native Kubernetes custom resource, `ZendeskRequest`, with no
operator code: the CRD and its controller are generated from a hand-curated OpenAPI subset
by [`oasgen-provider`](https://github.com/krateo-platformops/oasgen-provider) and reconciled
by
[`rest-dynamic-controller`](https://github.com/krateo-platformops/oasgen-provider/tree/main/go/rest-dynamic-controller),
which calls Zendesk directly.

Three Helm charts ship from this repo:

- `zendesk-kog`: the `ZendeskRequest` `RestDefinition` and its embedded OpenAPI asset (a
  ConfigMap). The request envelope, the custom-field correlation and the cursor pagination
  are declared in the `RestDefinition`.
- `zendesk-organisations`: one `ZendeskRequestConfiguration` per organisation, naming the
  Secret with its end-user token, with optional requester RBAC and optional token rotation
  by External Secrets Operator, and the support rules of its services.
- `zendesk-organisations-crd`: the `SupportRules` and `SupportQueues` kinds, needed only with those support rules.

## The bundle (start here)

- [overview](./overview.md): what the blueprint is, how a request is filed and correlated,
  the trust boundary.
- [usage](./usage.md): prerequisites, install, token Secrets, file a request, day-two
  operations.
- [configuration](./configuration.md): the whole values surface of the charts, including
  token rotation.
- [api](./api.md): the `RestDefinition` input and the generated `ZendeskRequest` and
  `ZendeskRequestConfiguration` custom resources.
- [examples](./examples.md): the runnable samples under `samples/`.
- [release](./release.md): how the charts ship.
- [log](./log.md): curated history.
- [llms.txt](./llms.txt): the version-pinned doc index of this bundle.

## Layout

- `helm/zendesk-kog/`: the request chart. `templates/rd-request.yaml` is the
  `RestDefinition`; `templates/configmaps.yaml` embeds `assets/request.yaml` (run through
  `tpl`, so `servers[0].url` becomes `zendesk.baseUrl`); `values.schema.json` types
  `values.yaml`; `tests/request_test.yaml` is the helm-unittest suite.
- `helm/zendesk-organisations/`: the organisations chart. `templates/organisations.yaml`
  renders the per-organisation objects; `tests/organisations_test.yaml` is its suite.
- `helm/zendesk-organisations-crd/`: the `SupportRules` and `SupportQueues` kinds.
- `samples/`: a `ZendeskRequestConfiguration` and a `ZendeskRequest`; `60-support-rules.yaml` is a `SupportQueues` and a `SupportRules`.
- `docs/ARCHITECTURE.md`: the flow diagram.

## Design notes

- [ARCHITECTURE.md](./ARCHITECTURE.md): the flow diagram, the dispatch and correlation
  steps, and the trust-and-credentials model.
