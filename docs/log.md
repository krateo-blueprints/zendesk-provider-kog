---
type: Log
title: zendesk-provider-kog — log
description: Curated chronological history of zendesk-provider-kog — notable changes and decisions, not a generated changelog.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [log, history]
timestamp: 2026-12-17T00:00:00Z
---

# Log

Curated history; release notes live in GitHub Releases.

## 2027-01-02 — 0.9.0: owners can read their service's blueprint

**New, off by default** (`zendesk-organisations`): `organisations[].supportRules[].definitionNamespace` lets the service's
`ownerGroups` read its `CompositionDefinition`, that one object by name, for a page that shows the blueprint
([configuration](./configuration.md#support-rules-categories-and-queues-per-service)). Without the setting nothing changes.

## 2027-01-02 — 0.8.0: categories and support rules per service

**New, off by default** (`zendesk-kog`): `restDefinitions.request.category.fieldId` and `subcategory.fieldId` send
`spec.category` and `spec.subcategory` in two dropdown custom fields of your own, as `queue.fieldId` does for the queue.

**New, off by default** (`zendesk-organisations`): `organisations[].supportRules` gives the owner of a service one object,
`SupportRules`, for the categories people choose from and the queue of each. The chart creates it empty and never writes its
content. `organisations[].supportQueues` lists the queues that exist in the help desk (`SupportQueues`); a rule that names
another one is refused when it is saved ([configuration](./configuration.md#support-rules-categories-and-queues-per-service)).
Both kinds come in a third chart, `zendesk-organisations-crd`, installed first. Without the two settings nothing changes and
the third chart is not needed.

## 2027-01-01 — 0.7.0: set your own Zendesk numbers; copies of closed requests can be deleted after a set time

**Before updating from 0.6.0 or earlier, set your Zendesk numbers yourself** (`zendesk-kog`):
`restDefinitions.request.referenceFieldId` and `requestKind.fieldId`, and `ticketFormId` if your requests use a form of
your own. Earlier versions preset the ids of one Zendesk account.

The three numbers now default to `0`, `0` and `null`; `ticketFormId` accepts `0`, which means the brand's default
form like `null`. Without the two field ids the update is refused and nothing changes:

- `restDefinitions.request.enabled requires restDefinitions.request.referenceFieldId: the id of the "Krateo reference" custom ticket field (end-user visible and editable) on the Zendesk instance`
- `restDefinitions.request.enabled requires restDefinitions.request.requestKind.fieldId: the id of the "Request kind" tagger custom field (required for end users)`

The ticket form is not checked: left unset, new requests use the brand's default form.

**New, off by default** (`zendesk-organisations`): `retention.afterClosed` deletes the cluster's copies of a request (with its
conversation, history and reply objects) a set time after it was closed, for every organisation or for one
(`organisations[].retention.afterClosed`). Nothing in Zendesk is touched. An update deletes nothing: every copy is kept until
somebody writes a period. A period needs Kyverno 1.19 or later with the cleanup controller. See [configuration](./configuration.md#retention-of-the-platforms-copies-of-requests).

Refusal messages of both charts no longer repeat the value they were given.

## 2026-12-31 — a list of an organisation's requests

Optional kind `ZendeskRequestOverview` (`restDefinitions.list`, off by default, byte-identical renders while off): ONE
read-only object per organisation whose status mirrors the organisation's requests as its support contact may see them,
from `GET /api/v2/organizations/{organization_id}/requests` ([api](./api.md#zendeskrequestoverview-zendeskogenkrateioiov1alpha1)).
It reads one page, the 100 requests that changed last, and `status.total` and `status.truncated` say when the
service desk holds more. A request filed from a portal keeps its reference (`items[].reference`).
Only `organisations[].listReaderGroups` can read the list. Nothing to do before updating: no new required value.

## 2026-12-21 — the chart declares the oasgen-provider it needs

`krateo.io/requires-oasgen-provider: ">= 1.17.0"`. Until now only the documentation named versions, so nothing that
installs or tests the chart could read which oasgen-provider generates its kinds. The end-to-end
suite now reads the version from the chart instead of naming its own (it ran 0.98.0), so what is declared is what is
tested. The features the kinds use are older (the newest, `queries` on `correlation.observe`, is first in 0.78.0), but
1.6.0, 1.9.0 and 1.12.0 changed how calls are sent and retried. The measurements on 0.80.0 and 0.82.0 in
[api.md](api.md) are of `ZendeskRequest` alone. Annotations only: the rendered objects don't change.

## 2026-12-19 — read a request's status and timing, as the end user

Optional kind `ZendeskRequestHistory` (`restDefinitions.history`, off by default, byte-identical renders while
off): a read-only `get` on `GET /api/v2/requests/{request_id}` that mirrors the status, `created_at`,
`updated_at`, `due_at` and a derived resolution time. Zendesk gives an end user no status-change history
(Ticket Audits is admin-only, Ticket Metrics agent-only), so there is none; `resolved_at` is the last update at
a solved status. An earlier draft read the audits with an agent credential; it is not carried over, because the
service uses one end-user token. Tests: helm-unittest for both charts, `test/contract/test_history.py`, and the
`history` case of the end-to-end suite. Not run against a real Zendesk.

## 2026-12-17 — read a request's conversation and reply to it, as the end user

Two optional kinds, off by default so every existing render is byte-identical: `ZendeskRequestConversation`
(`restDefinitions.conversation`), a read-only `get` on `GET /api/v2/requests/{request_id}/comments` whose
status mirrors the request's public comments, and `ZendeskRequestReply` (`restDefinitions.reply`), a
`dispatch` on `PUT /api/v2/requests/{request_id}` that adds one public comment and optionally solves the
request. Both use the end-user bearer token the request kind uses: no admin or agent credential, and the
Tickets API is still never called (the 2026-11-22 decision stands).

Decisions: (1) oasgen-provider cannot paginate a `get` verb (pagination is `findby` / `correlation.observe`
only), so the conversation is one Zendesk page of 100, the cap `maxComments` is applied in the
`responseTransform`, and `truncated` is the signal. (2) Zendesk documents no `users` side-load on the
request comment list, so `author_role` is derived (the opening comment's author is the requester) and says
`unknown` when that comment was not read. (3) A comment has no id an end user can set, so the reply's
correlation token is written into the comment as a last line `[krateo-ref: <reference>]`; that line is
visible to agents, and the owner may prefer another trade-off (see `docs/api.md`). (4) Each generated kind
reads its own `<Kind>Configuration`, so `zendesk-organisations` renders one per kind, naming the same Secret.

Tests: helm-unittest for both templates (disabled renders nothing), `test/contract/test_comments_reply.py`
(projection, reply body allowlist, bearer only, against the fake Zendesk, in `charts.yaml`), and the
`conversation`, `reply` and `reply-lost` cases of the kind end-to-end suite. Not run against a real Zendesk.

## 2026-12-05 — ZendeskRequest gains an optional `queue`

A request reaches the right Zendesk group through the end-user visible "Krateo queue" dropdown custom
field: its option tags equal the queue names and Zendesk triggers assign the group from the tag. An end
user cannot set `group_id`, so `spec.queue` (a Zendesk-tag-shaped string, `^[a-z0-9_-]{1,63}$`) is sent in
`custom_fields` on create, and read back from the stored request into `status.queue`. The field id is the
chart value `restDefinitions.request.queue.fieldId`, null by default.

Decision: with `fieldId` null the RestDefinition's `excludedSpecFields: [queue]` leaves `queue` out of the
generated CRD's spec, rather than accepting and ignoring it (the OAS asset always declares it). A CR cannot be inspected at render time, so the choice
is between a value that silently vanishes and a property that does not exist; the CRD is the only
refusal point this chart controls without adding a controller. Create-only, like the other fields.
`status.queue` is the exception: it is declared in `additionalStatusFields` and the read-back schema whether or
not `fieldId` is set (empty when unrouted), because oasgen-provider treats `additionalStatusFields` as
append-only and refuses an upgrade that drops an entry. So switching routing off is an ordinary upgrade; the
e2e proves it in place and on a fresh install.

## 2026-11-28 — values.schema.json default for the request RestDefinition matches values.yaml

`restDefinitions.request.enabled` had `default: false` in `values.schema.json` and `true` in `values.yaml`.
core-provider generates a Composition's CRD from the schema, so a Composition got `false` while
`helm install` got `true`. The schema now says `true` (PUBLISHING.md rule 15). Existing Compositions keep
their stored value until edited; a new Composition now gets the ZendeskRequest RestDefinition.

## 2026-11-22 — one Zendesk provider: this repository is zendesk-provider-kog

The organisation keeps one Zendesk provider. This repository, formerly `krateo-zendesk-kog`, took the
`zendesk-provider-kog` name; GitHub redirects the old one. The earlier repository of that name, which
held admin-side kinds (Ticket, Group, Organization, TicketField) that were never adopted, is archived as
`zendesk-provider-kog-legacy`: an admin credential can reach every customer's tickets, and the service
desk files end-user requests only. The charts keep their published names (`zendesk-kog`,
`zendesk-organisations`) and the API group (`zendesk.ogen.krateo.io`): a rename of either is a migration
on every installed cluster, planned separately. `home` and `sources` name the new repository, as the
chart check requires; the repository gains `LICENSE` (Apache-2.0) and Dependabot for its SHA pins.

## 2026-11-21 — rotation lifetimes measured

The refresh grant grants the lifetimes it requests: 172800 s access and 2592000 s refresh, requested
and granted alike, on a Zendesk instance. The authorization-code grant requests none and returns
Zendesk's 30-minute default (1799 s), so the first token after an authorization is short-lived until
the first rotation. The defaults (`refreshInterval: 24h`, half of a 48 h token) stand.

## 2026-11-21 — the OAuth client is per organisation

Each customer authorizes against its own public OAuth client, and a refresh must use the client the
token was minted with. `zendesk.oauthClientId` (one client for the whole chart, 0.3.1) could not
express two organisations, so it moves to `organisations[].oauthClientId`, required with
`tokenRotation`. The chart-level key is removed; the closed schema now refuses it instead of
ignoring it.

## 2026-11-21 — both charts fail closed instead of installing nothing

At their defaults both charts rendered zero objects and exited 0, which reads exactly like a
working install. `zendesk-kog`'s only definition, `restDefinitions.request`, is now on by default
(the chart then needs `zendesk.baseUrl`), and turning it off fails rendering. An empty
`zendesk-organisations` list fails rendering too. To turn the service desk off, do not install the
charts. Live installs that already set `request.enabled: true`, `zendesk.baseUrl` and at least one
organisation render the same objects as before.

## 2026-11-16 — no wrapper service: ZendeskRequest only, declared in the RestDefinition

The wrapper plugin is gone, and so is everything only it served: the `ZendeskTicket` and `ZendeskWebhook`
kinds, the `/events/zendesk` receiver, the snowplow RESTActions and the endpoint Secret (decided by the maintainers, 2026-11-16:
no proxies; Ticket and Webhook ran nowhere, 057 uses only `ZendeskRequest`, and the service desk reads
those CRs through the Kubernetes API). rest-dynamic-controller now calls `/api/v2/requests` on
`zendesk.baseUrl` directly:

- the dispatch verb's `requestTransform` builds Zendesk's `{"request": …}` envelope from the flat spec,
  as an allowlist (subject with the install-time prefix, description as the opening comment, priority,
  the reference and request-kind custom fields, the ticket form). That is the plugin's `wrapRequest`,
  line for line, minus the pre-call refusals, which became schema (`required`, `enum`, `minLength`) and
  the dispatch verb's own hold on an empty token;
- `correlation.observe.responseTransform` projects each listed request and reads `krateo_reference`
  back out of `custom_fields` / `fields` (the plugin's `flattenRequest`), including `html_url`;
- the walk is cursor pagination with `page[size]=100`, `page[after]` from `meta.after_cursor`, ended by
  `meta.has_more` and capped by `listMaxPages`. Reaching the cap, or `has_more` without a cursor, is an
  error and never "not found", so it can never file a duplicate.

This needs two oasgen-provider changes beyond 0.73.0, found while writing it: static `queries` on
`correlation.observe` (without `page[size]` Zendesk answers in offset mode, which has no `has_more`),
and `requestTransform` applied on dispatch (at 0.73.0 it is accepted and silently not applied, so the
flat spec would be POSTed).

## 2026-11-15 — end-user tokens rotated by External Secrets Operator

Zendesk issues end-user access tokens that expire (30 minutes by default for clients created since
2026-04-30). `zendesk-organisations` gains opt-in `tokenRotation` per organisation: an ESO `Webhook`
generator runs the `refresh_token` grant on the public client, and an `ExternalSecret` merges the new pair
back into the administrator's Secret. Decided over a bespoke refresher service: rotation is ESO's job, and
no credential-handling component is added to this repository. Proven on a disposable GKE cluster with
ESO 2.14 against a Zendesk instance: 6 successful rotations, no rotation on an ESO restart, and the Secret
kept when the ExternalSecret is deleted. The wrapper plugin is to be removed too, once rest-dynamic-controller
can express the ZendeskRequest correlation (transformed correlation items, cursor pagination ending on
`has_more`).

## 2026-11-13 — organisations come from a pinned chart
- New chart `zendesk-organisations`: the organisations a service desk files requests for, one `ZendeskRequestConfiguration` per entry naming its token Secret, optional requester Role. Pinned by the installer after zendesk-kog, never applied by hand; the token Secret is the one object an administrator creates (decided by the maintainers, 2026-11-13). CI now lints and unit-tests every chart (`charts` workflow).

## 2026-11-13 — the plugin pulls the image of its own release (0.2.3)

0.2.1 and 0.2.2 pulled a plugin image that was never published when installed through Krateo,
found by installer on 057 (about 18 minutes of a red umbrella): `values.yaml` held the literal
`plugin.image.tag: "CHART_VERSION"` (the release stamps only Chart.yaml), and the schema carried a
stale `default: "0.1.0"`. Krateo's crdgen copies schema defaults into the generated CR, where an
explicit value beats `values.yaml`, so the plugin pulled `:0.1.0` (NotFound); standalone it pulled
`:CHART_VERSION`. Now the tag is empty by default and the template falls back to the chart's
`appVersion`, which the release stamps from the tag; the schema has no default. Every other schema
default was checked against `values.yaml`: none disagrees.

## 2026-11-13 — provenance stamps, `appVersion`, a non-wedging schema (0.2.2)

From installer's pin review (057):
- **Provenance.** The release stamps the chart with `org.opencontainers.image.revision` (the
  commit), `.source`, `.version` and `.ref.name`, the same four keys as
  krateo-platformops/.github `release-oci.yaml`, so a pin gate reads which commit built the chart
  from the artefact itself. 0.2.0/0.2.1 carry none and were unverifiable.
- **`appVersion`** is the release version (stamped from the tag), no longer the API marker `v2`.
- **`zendesk.baseUrl` is no longer schema-required** (default empty). A required value an umbrella
  chart forgets fails the WHOLE render (every component stops reconciling); empty, only the plugin
  pod refuses to start, naming `ZENDESK_BASE_URL`.
- **`plugin.resources`** is described in the schema (`requests`/`limits`; unknown keys rejected).
- **`requestAuth.*` removed**: no template ever read it. Each customer's
  `ZendeskRequestConfiguration` names its own token Secret.

## 2026-11-13 — `status.html_url`: the request's web page

`ZendeskRequest.status.html_url` is the request's end-user page, `<zendesk.baseUrl>/hc/requests/<id>`.
Zendesk returns only the API URL (`url`), which a person cannot open, so the portal's
service desk ("Open in Zendesk") needs this one. The plugin derives it from a whole positive id
and `ZENDESK_BASE_URL`; with neither it sets nothing rather than a wrong link. Additive: a new
read-only status field, generated into the CRD by oasgen at its first render.

Also, 0.2.0 was proven end to end against a Zendesk instance (file, identity, fire-once lookup,
401 on token expiry, public-client refresh, delete leaves the request in Zendesk): see #9.

## 2026-11-11 — `ZendeskRequest`: support requests as the customer's end user

New kind, off by default. Each customer installation files support requests into
Krateo's Zendesk with a token bound to that customer's own **end user**, through the
**Requests API** only: the Tickets API is agents-only, and an admin or
client_credentials token would reach every customer's tickets. Decisions:

- **`dispatch` + `correlation`, not create/update/delete.** A support request is a
  fire-once action. The natural key is a custom ticket field, "Krateo reference",
  because Zendesk Requests have no `external_id`; the plugin maps it to a flat
  `krateo_reference` because `correlation.echoedAt` is a plain dot path.
- **Request kind and form are install-time.** `spec.kind` maps to the required
  "Request kind" tagger through chart values (never hardcoded), and requests use the
  "Krateo PlatformOps Request" form by default; a missing mapping fails closed at
  render time, at plugin start, and per request (no Zendesk call).
- **Never call Zendesk on delete**, and never forward requester/organization fields
  (allowlisted create body).
- **Token freshness is out of scope** for the chart: Zendesk access tokens expire, and
  how the end-user token is refreshed in the customer cluster is an open decision.

## 2026-08-11 — Documentation Standard adoption

The repo adopts the Krateo Documentation Standard (OKF): the invariant docs bundle
(`index`/`overview`/`usage`/`configuration`/`api`/`examples`/`release`/`log` +
`llms.txt`), a runnable `examples/ticket-quickstart`, and the shared `lint-docs` check
wired into a new `lint.yaml`. The pre-existing `docs/ARCHITECTURE.md` gains OKF
frontmatter (`type: Architecture`) and is retained as the flow-diagram reference. The
README is rewritten to the six canonical sections.

## Initial release — 0.1.0

The blueprint ships whole: a single Helm chart carrying the two `RestDefinition`s
(`ZendeskTicket`, `ZendeskWebhook`), their embedded OpenAPI subsets as ConfigMaps, the
stateless wrapper plugin (envelope flattening + the fail-closed `/events/zendesk`
webhook receiver), the receiver RBAC, and the three snowplow RESTActions. Decisions
worth keeping:

- **A wrapper plugin, not a direct proxy.** The Zendesk envelopes
  (`{"ticket": {…}}`) and the write-only nested comment field break KOG's 1:1
  round-trip requirement, so the OAS assets point at an in-cluster plugin that
  flattens them and exposes a flat, declarative `comment` field.
- **Fail-closed webhook resync.** Ticket events are HMAC-verified against a required
  signing secret and only nudge the matching CR (an annotation patch); the reconcile
  loop stays the single writer of status. `insecureSkipVerify` exists for dev only.
- **The plugin holds no credentials.** Every proxied call forwards the caller's
  `Authorization` header from the `Configuration` Secret or the snowplow Endpoint
  Secret.
- **Live-Zendesk e2e is an open gate.** `helm lint`/`helm template` and the plugin's Go
  unit tests (envelope wrapping, event correlation, HMAC verification, receiver
  handler) pass; the create/update/comment round-trip and webhook-delivery resync have
  not yet been run against a real Zendesk instance.
