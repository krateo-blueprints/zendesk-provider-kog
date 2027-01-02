# zendesk-provider-kog

## What is this

Krateo Operator Generator (KOG) blueprint for **Zendesk support requests**. It exposes
the Zendesk **Requests API** (`/api/v2/requests`, the end-user view of a ticket) as one
native Kubernetes custom resource, `ZendeskRequest`, generated from a hand-curated
OpenAPI subset by
[`oasgen-provider`](https://github.com/krateo-platformops/oasgen-provider) and
reconciled by
[`rest-dynamic-controller`](https://github.com/krateo-platformops/oasgen-provider/tree/main/go/rest-dynamic-controller).
There is no operator code and no wrapper service: rest-dynamic-controller calls Zendesk
directly at `zendesk.baseUrl`.

A `ZendeskRequest` files a support request **as the customer's own end user**. The
bearer token is that end user's OAuth access token, so the request is filed by, and
visible to, that user only. The Tickets API is never called.

Everything Zendesk needs that a flat spec does not give is declared in the
`RestDefinition` (`helm/zendesk-kog/templates/rd-request.yaml`):

- the dispatch verb's `requestTransform` wraps the flat spec into Zendesk's
  `{"request":{...}}` envelope;
- the correlation observe walks the user's requests with cursor pagination and reads
  the correlation token back from the "Krateo reference" custom field with a per-item
  `responseTransform`.

Details in [docs/overview.md](./docs/overview.md) and
[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md).

| Piece | Purpose |
|---|---|
| `helm/zendesk-kog/` | Helm chart: the `ZendeskRequest` `RestDefinition`, its OAS asset (ConfigMap), `values.schema.json`, helm-unittest tests. Renders nothing until `restDefinitions.request.enabled=true`. |
| `helm/zendesk-kog/assets/request.yaml` | The hand-curated Zendesk Requests OpenAPI subset; `servers[0].url` is `zendesk.baseUrl`. |
| `helm/zendesk-organisations/` | Helm chart: one `ZendeskRequestConfiguration` per organisation, naming its token Secret (never holding it), optional requester RBAC, and optional token rotation with External Secrets Operator. Install it after zendesk-kog. See [configuration](docs/configuration.md#organisations-the-zendesk-organisations-chart). |
| `helm/zendesk-organisations-crd/` | Helm chart: the `SupportRules` and `SupportQueues` kinds, the support categories and queues of a service. Needed only with `organisations[].supportRules` or `.supportQueues`; install it before zendesk-organisations. |
| `samples/` | A `ZendeskRequestConfiguration` and a `ZendeskRequest`; optionally a `ZendeskRequestConversation`, a `ZendeskRequestReply` and a `SupportRules`. |

### Removed in this release

The wrapper plugin (the Go service under `plugin/`, its image, Deployment and the
`/events/zendesk` webhook receiver) is gone, together with the `ZendeskTicket` and
`ZendeskWebhook` kinds, the snowplow RESTActions (`tickets-view`, `ticket-comments`,
`ticket-route`), the endpoint Secret, the `auth`, `plugin`, `snowplow` and `routing`
values, `examples/ticket-quickstart`, and `samples/10-ticket.yaml` /
`samples/20-webhook.yaml`. The chart now ships `ZendeskRequest` only.

## Install

```sh
# 1. prerequisites: Krateo >= 2.5.1 with the oasgen-provider / rest-dynamic-controller
#    release that ships correlation.observe `queries` and dispatch `requestTransform`
#    (TODO(version)); see docs/usage.md
# 2. the request kind
helm install zendesk oci://ghcr.io/krateo-blueprints/charts/zendesk-kog \
  --version <version> --namespace krateo-system \
  --set restDefinitions.request.enabled=true \
  --set zendesk.baseUrl=https://<subdomain>.zendesk.com
# 3. per organisation: an administrator creates the token Secret, then
#    zendesk-organisations renders its ZendeskRequestConfiguration
helm install zendesk-organisations oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations \
  --version <version> --namespace krateo-system -f organisations.yaml
# 4. file a request
kubectl apply -f samples/30-request.yaml
```

Full walk-through: [docs/usage.md](./docs/usage.md).

## Configure

Everything is `helm/zendesk-kog/values.yaml`, typed by
`helm/zendesk-kog/values.schema.json`. The headline knobs:

- `zendesk.baseUrl`: the Zendesk instance rest-dynamic-controller calls, scheme and
  host only. It is not schema-required, so a parent chart that forgets it does not
  fail its whole render; instead `rd-request.yaml` fails rendering, naming the value,
  when `restDefinitions.request.enabled` is true.
- `restDefinitions.request.enabled`: emit the `ZendeskRequest` RestDefinition and its
  ConfigMap (off by default).
- `restDefinitions.request.referenceFieldId`, `requestKind`, `ticketFormId`: the
  Zendesk custom fields and ticket form requests are filed with. The two field ids
  belong to your instance and have no default; without them rendering fails.
  `ticketFormId` is optional (`null` or `0` = the brand's default form).
- `restDefinitions.request.subjectPrefix`, `listMaxPages`: subject prefix and the
  correlation walk's page cap.
- `resourceGroup`: the generated API group.

The full surface with defaults and invariants is in
[docs/configuration.md](./docs/configuration.md).

### Support requests as the customer's end user (`ZendeskRequest`)

- **Token.** Each organisation's `ZendeskRequestConfiguration` names its own Secret
  (`spec.authentication.bearer.tokenRef`) holding an **end-user OAuth access token**
  (authorization-code grant, scope `requests:read requests:write`). Neither chart
  reads or creates that Secret. `zendesk-organisations` can rotate it with External
  Secrets Operator (`tokenRotation: true`).
- **Natural key.** Zendesk Requests have no `external_id`, so the correlation token
  `spec.krateo_reference` (for example the CR's `metadata.uid`) is stored in the
  custom ticket field **"Krateo reference"**, which must be visible and editable to
  end users.
- **Request kind.** `spec.kind` (`Bug` | `FeatureRequest`, default `Bug`) is sent in
  the "Request kind" tagger field as the tag value mapped in
  `restDefinitions.request.requestKind`.
- **Fire-once.** The kind is a rest-dynamic-controller `dispatch` resource: the token
  is looked up in the user's requests, and only an absent token files a request. Spec
  drift is never compared, and deleting the CR never calls Zendesk (the request
  stays). See [docs/api.md](./docs/api.md#zendeskrequest-zendeskogenkrateoiov2).

### Read a request's conversation and reply (optional, off by default)

Two more kinds run as the same end user, with the same bearer token, once enabled with
`restDefinitions.conversation.enabled` and `restDefinitions.reply.enabled`:

- `ZendeskRequestConversation`: one CR per request (`spec.request_id`), a read-only `get` whose `status`
  mirrors the request's public comments (id, author id and role, body, created_at), the last
  `maxComments` (default 50, at most 100) of them.
- `ZendeskRequestHistory` (`restDefinitions.history.enabled`): a read-only `get` whose `status` mirrors the
  request's current status and timestamps and the resolution time. Zendesk's audit and metrics APIs are not
  open to end users, so there is no change-by-change history ([docs/api.md](./docs/api.md)).
- `ZendeskRequestReply`: a fire-once `PUT` that adds one public comment (optionally solving the request),
  sent once per `spec.reference`. The body is an allowlist: the comment text and `solved`, nothing else.

Each needs its own `<Kind>Configuration` naming the same token Secret
(`zendesk-organisations`: `organisations[].conversation` / `.history` / `.reply`). Details, the delivery guarantee and
what the portal calls: [docs/api.md](./docs/api.md).

## Examples

- [samples/00-configurations.yaml](./samples/00-configurations.yaml): a
  `ZendeskRequestConfiguration` pointing at an end-user token Secret.
- [samples/30-request.yaml](./samples/30-request.yaml): a `ZendeskRequest`, held until
  its `krateo_reference` is set.
- [samples/40-conversation.yaml](./samples/40-conversation.yaml) and
  [samples/50-reply.yaml](./samples/50-reply.yaml): the optional conversation and reply kinds.

See [docs/examples.md](./docs/examples.md).

## Docs

The full documentation bundle follows the Krateo Documentation Standard:

- [docs/index.md](./docs/index.md): the map of the bundle.
- [docs/overview.md](./docs/overview.md): the KOG model and the request flow.
- [docs/usage.md](./docs/usage.md): install and day-two operations.
- [docs/configuration.md](./docs/configuration.md): the whole values surface of the charts.
- [docs/api.md](./docs/api.md): the RestDefinition and the generated CRDs.
- [docs/examples.md](./docs/examples.md): the runnable samples.
- [docs/release.md](./docs/release.md): how the charts ship.
- [docs/log.md](./docs/log.md): curated history.
- [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md): the flow diagram.
- [docs/llms.txt](./docs/llms.txt): the version-pinned doc index.

## Develop & release

- **Charts.** The three charts under `helm/` carry
  `CHART_VERSION` placeholders. `.github/workflows/charts.yaml` runs
  `helm lint --strict`, a `helm template` with a `global` value, and helm-unittest
  (`helm/*/tests/`) on every PR and push to `main`, then `test/contract/test_comments_reply.py`, an
  offline contract test of the conversation and reply kinds against the fake Zendesk.
- **Release.** A bare-semver tag runs `release-oci.yaml`, which calls the shared `release-oci`
  workflow: it stamps the placeholders and pushes the three charts to
  `oci://ghcr.io/krateo-blueprints/charts/<chart>`.
- **CI.** `lint.yaml` runs the shared docs-standard linter, `security.yml` the shared
  security workflow, `preflight-refs.yaml` resolves every chart and image reference
  against its registry.

See [docs/release.md](./docs/release.md) for the release runbook.
