---
type: API
title: zendesk-provider-kog — API
description: The CRDs this blueprint contributes — the RestDefinition input to oasgen-provider and the generated ZendeskRequest custom resource with its ZendeskRequestConfiguration — and the Zendesk Requests API operations rest-dynamic-controller calls.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [restdefinition, crd, zendeskrequest, conversation, reply, dispatch, correlation]
timestamp: 2026-12-17T00:00:00Z
---

# API

This is a KOG blueprint: it ships a **`RestDefinition`** that `oasgen-provider` turns into
**generated CRDs** (`ZendeskRequest` and `ZendeskRequestConfiguration`) reconciled by
`rest-dynamic-controller`, which calls the Zendesk Requests API directly. This page
documents both layers and the Zendesk operations involved.

## The `RestDefinition` input

`RestDefinition` (`ogen.krateo.io/v1alpha1`) is the generation input. The chart renders
one, `helm/zendesk-kog/templates/rd-request.yaml`, when `restDefinitions.request.enabled`.

### `<release>-request`

```yaml
apiVersion: ogen.krateo.io/v1alpha1
kind: RestDefinition
spec:
  oasPath: configmap://<namespace>/<release>-request/request.yaml
  resourceGroup: zendesk.ogen.krateo.io             # values.resourceGroup
  resource:
    kind: ZendeskRequest                              # values.restDefinitions.request.kind
    additionalStatusFields: [id, status, priority, url, html_url, created_at, updated_at, queue]
    verbsDescription:
      - action: dispatch                              # fire-once; no create/update/get/delete
        method: POST
        path: /api/v2/requests
        requestTransform:
          inline: <flat spec -> {"request": {...}}>
        correlation:
          fromSpec: krateo_reference
          echoedAt: .krateo_reference
          observe:
            method: GET
            path: /api/v2/requests
            itemsPath: requests
            queries:
              - {name: "page[size]", value: "100"}
            pagination:
              type: continuationToken
              continuationToken:
                request:  {tokenIn: query, tokenPath: "page[after]"}
                response: {tokenIn: body, tokenPath: meta.after_cursor, hasMorePath: meta.has_more}
                maxPages: 50                          # values.restDefinitions.request.listMaxPages
            responseTransform:
              inline: <each Zendesk request -> the OAS Request item>
```

Key fields:

- **`oasPath`**: a `configmap://` reference to `assets/request.yaml`, embedded by
  `templates/configmaps.yaml`. Its `servers[0].url` is `zendesk.baseUrl`.
- **`requestTransform`** (dispatch): builds Zendesk's Create Request envelope from the flat
  spec. It is an allowlist:

  ```text
  {request: {
     subject:        <subjectPrefix> + .subject           (only when subject is non-empty)
     comment:        {body: .description}
     priority:       .priority                            (only when set)
     custom_fields:  [{id: <referenceFieldId>,     value: .krateo_reference},
                      {id: <requestKind.fieldId>,  value: <tag mapped from .kind, default Bug>}]
                      + {id: <queue.fieldId>,      value: .queue}   (only when queue.fieldId is set AND the CR has queue)
                      + the same for category and subcategory
     ticket_form_id: <ticketFormId>                       (only when ticketFormId is not null)
  }}
  ```

  `requester`, `organization_id`, collaborators and any other property are never sent.
- **`correlation.observe`**: walks `GET /api/v2/requests` in cursor mode. `page[size]=100`
  is a static query because Zendesk uses cursor pagination only when it is sent. The next
  page's `page[after]` comes from `meta.after_cursor`; `meta.has_more` is the end signal
  (false ends the walk whatever `after_cursor` holds); `maxPages` caps the walk. Reaching
  the cap, `has_more` with no cursor, or an unreadable `has_more` is an error, never
  absence.
- **`correlation.observe.responseTransform`**: applied to each item. It keeps `id`, `url`,
  `subject`, `description`, `status`, `priority`, `type`, `created_at`, `updated_at`; adds
  `krateo_reference` from the custom field with id `referenceFieldId` (in `custom_fields`
  or `fields`; omitted when null or empty); adds `queue` the same way from the field with id
  `queue.fieldId` (only when `queue.fieldId` is set); and adds `html_url`
  (`<zendesk.baseUrl>/hc/requests/<id>`) when `id` is a positive whole number.

Requires the oasgen-provider / rest-dynamic-controller release that ships both
`queries` on `correlation.observe` and `requestTransform` applied on dispatch:
TODO(version). Pagination and the per-item `responseTransform` on `correlation.observe`
arrived in 0.73.0.

## Generated custom resources

`oasgen-provider` reads the `RestDefinition` and generates the `ZendeskRequest` CRD at
`zendesk.ogen.krateo.io/v2` (the version is the OAS asset's `info.version`) and a
`ZendeskRequestConfiguration` CRD carrying the auth block at
`zendesk.ogen.krateo.io/v1alpha1`. The generated schemas come from
`helm/zendesk-kog/assets/request.yaml`.

### `ZendeskRequest` (`zendesk.ogen.krateo.io/v2`)

Spec fields (`RequestInput` in `assets/request.yaml`, plus `configurationRef`):

| field | type | notes |
|---|---|---|
| `configurationRef` | object `{name, namespace}` | the `ZendeskRequestConfiguration` carrying the end-user bearer token |
| `subject` | string (**required**) | request subject line; `subjectPrefix` is prepended |
| `description` | string (**required**, min length 1) | problem description, sent as the first comment |
| `priority` | enum `low`/`normal`/`high`/`urgent` | applied by Zendesk only when the Priority field is editable by end users; otherwise discarded |
| `kind` | enum `Bug`/`FeatureRequest`, default `Bug` | sent in the "Request kind" custom field as the tag mapped in `restDefinitions.request.requestKind.values` |
| `queue` | string, pattern `^[a-z0-9_-]{1,63}$` | **only present on the CRD when `restDefinitions.request.queue.fieldId` is set.** The support queue, sent on create in the "Krateo queue" dropdown custom field; the value is the option's tag (e.g. `openstack-support`), and a Zendesk trigger assigns the group from it, because an end user cannot set `group_id`. Optional; create-only (never compared or re-sent, like every field but `krateo_reference`). An unknown tag is refused by Zendesk |
| `category`, `subcategory` | string, pattern `^[a-z0-9_-]{1,63}$` | **each only present on the CRD when `restDefinitions.request.category.fieldId` / `subcategory.fieldId` is set.** Sent on create in the dropdown custom field with that id, as the option's tag; optional, create-only and refused by Zendesk when unknown, like `queue` |
| `krateo_reference` | string | correlation token, unique per request (e.g. the CR's `metadata.uid`). While empty the CR is held and nothing is filed. Changing it files a **new** request |

Read-only, surfaced in `status` (projected from the matched list item): `id` (int64),
`status` (`new`/`open`/`pending`/`hold`/`solved`/`closed`), `priority` (current; agents may
change it after creation), `url` (API URL), `queue` (the tag read back from the custom field; always declared, empty when `queue.fieldId` is null), `html_url` (the request's end-user page,
`<zendesk.baseUrl>/hc/requests/<id>`), `created_at`, `updated_at`.

Behaviour:

- **Observe** walks the token user's requests for `spec.krateo_reference`: found means
  ready, with status projected from the matched item; every page read and absent means
  the dispatch fires.
- **Fire-once** (oasgen-provider >= 0.80.0, measured end to end on 2026-11-17). The `201` response
  body is not read. What happens when a POST fails depends on whether Zendesk could have filed it:
  - **refused before filing** (400, 422): retried directly; nothing exists in Zendesk, so no
    duplicate is possible. The retries come in bursts of 6 (1 + 5, backing off 1 to 16 s), and a
    new burst starts 15 to 75 s after the last one, on 0.80.0 and 0.82.0 alike: a refusal is not a
    durable stop (oasgen-provider #808);
  - **reached Zendesk with no usable answer** (5xx, or the connection dropped): **not sent again**.
    The CR stays `Ready=False`, reason `CreateOutcomeUnknown`, because this kind has no lookup that
    can prove whether the request was filed. See "Held at CreateOutcomeUnknown" below.
  - **401** (an expired or rotating end-user token): on **0.82.0 and later** it is retried until
    the token works, nothing is filed meanwhile, and the CR stays deletable. Rotating the token
    Secret is the whole recovery: measured, the request was filed within 4.5 minutes of the
    rotation, exactly once. A token rejected on every call fails the lookup first
    (`ObserveFailed`) and recovers the same way. On 0.80.0 and 0.81.0 a 401 on the create held the
    CR at `CreateOutcomeUnknown` instead; recover those as below.
  - **403** (the token is not permitted): `AuthorizationDenied`, nothing filed, the CR stays
    deletable (oasgen-provider >= 0.81.0). On 0.82.0 the create is re-sent on a later pass despite
    the denial (measured: a second attempt 82 s later; reported to oasgen-provider).
- **Held at CreateOutcomeUnknown.** Look in Zendesk for a request carrying the CR's `krateo_reference`.
  If there is one, clear the `krateo.io/external-create-pending` annotation, and the next pass (within
  3 minutes, the controller's resync) finds it and the CR becomes Ready. If there is none (a 401), fix
  the token, then clear the annotation, and the request is filed on the next pass. **A CR held there
  cannot be deleted** until the annotation is cleared, unless it carries
  `krateo.io/deletion-policy: orphan`. That policy states what a ZendeskRequest's Delete does anyway:
  Zendesk is never called.
- **Held without a token.** An empty `krateo_reference` holds the CR; nothing is filed.
- **Queue without a configured field.** With `queue.fieldId` null (the default) the generated CRD has
  no `queue` property, so a CR that sets `spec.queue` is rejected by strict field validation
  (`kubectl apply`) or has the field pruned by the API server; it never reaches Zendesk and is never
  half-honoured. Set `queue.fieldId` to the "Krateo queue" field's id to enable it. Enabling or
  changing the id after CRs exist does not file or alter anything for them. Switching routing off is an ordinary
  `helm upgrade`: only `spec.queue` leaves the CRD, `status.queue` stays declared (empty). `category` and
  `subcategory` behave the same way, each with its own field id, and have no status field.
- **No drift.** Spec fields other than `krateo_reference` are never compared or re-sent, so
  editing `subject`, `kind` or `priority` after filing changes nothing in Zendesk.
- **Delete** is a no-op that releases the finalizer: Zendesk is never called, and the
  request remains. (Zendesk end users cannot delete requests.)

There are no requester, organization, assignee or group fields: the requester is always
the token's end user.

### `ZendeskRequestConfiguration` (`zendesk.ogen.krateo.io/v1alpha1`)

Generated from the OAS `bearerAuth` (http/bearer) scheme. It carries the authentication
block the `ZendeskRequest` references (`samples/00-configurations.yaml`):

```yaml
apiVersion: zendesk.ogen.krateo.io/v1alpha1
kind: ZendeskRequestConfiguration
spec:
  authentication:
    bearer:
      tokenRef: {name: zendesk-request-token, namespace: krateo-system, key: access_token}
```

The `zendesk-organisations` chart renders one per organisation
([configuration](./configuration.md#organisations-the-zendesk-organisations-chart)).

## The conversation and reply kinds (optional, off by default)

Two more `RestDefinition`s ship in `zendesk-kog`, each behind its own value and rendering nothing
until enabled, so an existing install renders byte-identically. Both run as the same end user, with the
same end-user bearer token as `ZendeskRequest`, and never call the Tickets API. Because oasgen-provider
generates one `<Kind>Configuration` per kind and a generated controller reads the Configuration of the kind
it serves, each kind has a Configuration of its own that names the same token Secret; `zendesk-organisations`
renders it with `organisations[].conversation` / `.reply` (see [configuration](./configuration.md)).

### `ZendeskRequestConversation` (`zendesk.ogen.krateo.io/v1alpha1`)

`restDefinitions.conversation.enabled`. One CR per Zendesk request; its status mirrors the request's public
comments.

```yaml
apiVersion: zendesk.ogen.krateo.io/v1alpha1
kind: ZendeskRequestConversation
metadata: {name: cluster-unreachable, namespace: tenant-acme}
spec:
  configurationRef: {name: acme, namespace: tenant-acme}   # a ZendeskRequestConversationConfiguration
  request_id: 4242                                          # the Zendesk request id = ZendeskRequest status.id
status:
  comment_count: 3
  truncated: false
  comments:                                                 # oldest first, public only, the last N
    - {id: 9001, author_id: 777, author_role: requester, body: "The API server of prod-eu-1 times out.", created_at: "2026-12-17T09:40:00Z"}
    - {id: 9002, author_id: 888, author_role: other,     body: "Is the VPN up?",                         created_at: "2026-12-17T09:52:00Z"}
    - {id: 9003, author_id: 777, author_role: requester, body: "Yes.",                                  created_at: "2026-12-17T09:58:00Z"}
```

RestDefinition: a single read-only `get` verb, `GET /api/v2/requests/{request_id}/comments` with the static
queries `page[size]=100` and `sort=-created_at`, and a `responseTransform` that keeps public comments, orders
them, keeps the last `restDefinitions.conversation.maxComments` (default 50, range 1 to 100) and returns them
oldest first. There is no create, update or delete verb: the controller only reads, on every resync
(minutes, not seconds), and deleting the CR never calls Zendesk. `spec.request_id` is the OAS path parameter,
so it is the CR's key; editing it afterwards is refused (`SpecChangeNoUpdateVerb`): create a new CR.

- `author_role` is **derived**: `requester` is the author of the request's opening comment; `other` is
  anyone else (an agent, or a collaborator the requester cc'd, which cannot be told apart); `unknown` when
  the thread is longer than the one page read, so the opening comment was not seen. Zendesk's reference
  documents no `users` side-load on this endpoint (it appears only under Show Request), so the controller
  cannot read an agent flag from there. `author_id` is always present.
- `truncated` is true when the request has more public comments than `comments` holds, because of the cap or
  because it exceeds one page (100).
- A reply sent by `ZendeskRequestReply` carries a last line `[krateo-ref: <reference>]`; the projection
  removes it from `body`.

**oasgen-provider constraint behind the cap.** The cap is a single page because a `get` verb cannot
paginate: in oasgen-provider's `docs/api.md` the per-verb table lists `identifiersMatchPolicy`, `pagination`
as "`findby` only (CEL-enforced)", and `correlation.observe` is the only other place a walk is declared
(dispatch section). A `findby` returns the one item that matches, not a projected list, so it cannot carry a
comment list either. Hence one page of 100, the cap applied in jq, `truncated` as the honest signal.

### `ZendeskRequestHistory` (`zendesk.ogen.krateo.io/v1alpha1`)

`restDefinitions.history.enabled`. One CR per Zendesk request; its status mirrors the request's current
status and timestamps, read as the same end user. Read-only: one `get` verb, nothing is written to Zendesk.

```yaml
apiVersion: zendesk.ogen.krateo.io/v1alpha1
kind: ZendeskRequestHistory
metadata: {name: cluster-unreachable-history, namespace: tenant-acme}
spec:
  configurationRef: {name: acme, namespace: tenant-acme}   # a ZendeskRequestHistoryConfiguration
  request_id: 4242
status:
  status: solved
  custom_status_id: null
  created_at: "2026-12-17T09:40:00Z"
  updated_at: "2026-12-17T14:10:00Z"
  due_at: null
  solved: true
  resolved_at: "2026-12-17T14:10:00Z"
  resolution_seconds: 16200
```

RestDefinition: `GET /api/v2/requests/{request_id}` (Show Request) and a `responseTransform` that keeps an
allowlist of the status and the timestamps and derives the last three fields. No requester, assignee,
collaborator, subject, description, custom field, attachment or HTML reaches status. A request the token's
user did not file is answered 404, exactly as one that does not exist: the CR is never Ready and carries
nothing.

What an end-user token can read, from Zendesk's published reference:

- Show Request and List Comments are "Allowed For: End Users"
  (<https://developer.zendesk.com/api-reference/ticketing/tickets/ticket-requests/>). A request has `status`
  (`new`, `open`, `pending`, `hold`, `solved`, `closed`), `custom_status_id`, `created_at`, `updated_at` ("When
  this record last got updated") and `due_at` (tasks only). It has **no** solved timestamp and no first-reply
  timestamp.
- Ticket Audits, the only API that records each status change, is not open to end users: the
  reference's one "Allowed For" line on that page reads "Admins"
  (<https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_audits/>). Ticket Metrics, which holds
  the reply and resolution times, is "Allowed For: Agents"
  (<https://developer.zendesk.com/api-reference/ticketing/tickets/ticket_metrics/>). Neither is reachable with an
  end-user token, so **there is no status-change history** (when the status changed, and to what) to read.
- `resolved_at` is therefore `updated_at` when the status is `solved` or `closed`, and `resolution_seconds` the
  distance from `created_at`. A later change to a solved request (a comment, the automatic close) moves
  `resolved_at`; it is the last update at a solved status, not Zendesk's solved time.
- The time to the first agent reply is not in this kind: it is not on the request. It is the `created_at`
  of the first comment whose `author_role` is `other` in a `ZendeskRequestConversation` of the same request.


### `ZendeskRequestOverview` (`zendesk.ogen.krateo.io/v1alpha1`)

`restDefinitions.list.enabled`. ONE CR per organisation; its status mirrors the organisation's requests as its support
contact may see them, whatever channel they came in by. Read-only: one `get` verb, nothing is written to Zendesk.

```yaml
apiVersion: zendesk.ogen.krateo.io/v1alpha1
kind: ZendeskRequestOverview
metadata: {name: all-requests, namespace: tenant-example}
spec:
  configurationRef: {name: example, namespace: tenant-example}   # a ZendeskRequestOverviewConfiguration
  organization_id: 7001                                          # the path parameter
status:
  count: 2            # requests in items
  total: 2            # requests the service desk holds; null: more than were read, number not given
  truncated: false    # true: the service desk holds more than items
  items:
    - {id: "1042", subject: "Volume stuck", status: open, priority: high, createdAt: "2026-12-12T08:01:10Z", updatedAt: "2026-12-12T10:44:31Z", fromPortal: false}
    - {id: "1051", subject: "More quota", status: solved, priority: null, createdAt: "2026-12-10T09:00:00Z", updatedAt: "2026-12-11T09:30:00Z", fromPortal: true, reference: "zr-1765357200"}
```

| Field of an item | Why it is kept |
|---|---|
| `id` | names the request to a person, and links it to a `ZendeskRequest` with the same `status.id` |
| `subject` | tells a person which request it is |
| `status`, `priority` | shown, filtered and counted |
| `createdAt`, `updatedAt` | shown, sorted by, and counted per period |
| `fromPortal` | whether it was filed from a portal (it carries the "Krateo reference") |
| `reference` | optional: that reference, so a row and its own `ZendeskRequest` (`spec.krateo_reference`) are known to be one request, also before the `ZendeskRequest` has its `status.id`. Only a value that matches `^[A-Za-z0-9._-]{1,128}$`; any other is left out as a whole, and `fromPortal` stays true |

No description, comment, requester, collaborator, address, channel or form is kept.

**What is read.** `GET /api/v2/organizations/{organization_id}/requests`. ONE page: `per_page=100`,
`sort_by=updated_at`, `sort_order=desc`, so the 100 requests that changed last (without an order Zendesk sends the oldest
first). `total` is Zendesk's `count`; `truncated` is true when Zendesk names a next page, or holds more than are kept.
Unresolved requests come first, then the most recently updated, equal times by id, and the list is cut at
`restDefinitions.list.maxItems` (200). With more than 100 requests, an unresolved one that has not changed for a long time can
be missing from the list; `total` and `truncated` say that there are more.

**What the contact may see** is a setting in Zendesk, not of this kind: see the support contact's access in
[usage](./usage.md#prerequisites). Zendesk answers for the brand in the address only.

**Who reads it**: only the groups in `organisations[].listReaderGroups`. `requesterGroups` has no rule on this kind.

**When there is no good answer** the previous list stays and the CR is not Ready; it never turns into an empty list:
- the call is refused, fails or gets no answer. The organisation number is in the path, so Zendesk itself refuses a
  login of another organisation (403);
- `UnexpectedAnswer`: the answer holds no list of requests. Only an array, even an empty one, is a list;
- `OrganizationNotVerified`: the requests carry more than one organisation number, or one has none.

A CR that was never read has no `items` at all, which is not the same as `items: []`.

The list mirrors the service desk: what is deleted there disappears at the next read. The same answer gives the same
status byte for byte, so a read that changes nothing writes nothing, and the status carries no time of reading.

### `ZendeskRequestReply` (`zendesk.ogen.krateo.io/v1alpha1`)

`restDefinitions.reply.enabled`. One CR sends one public comment, optionally marking the request solved.

```yaml
apiVersion: zendesk.ogen.krateo.io/v1alpha1
kind: ZendeskRequestReply
metadata: {name: cluster-unreachable-thanks, namespace: tenant-acme}
spec:
  configurationRef: {name: acme, namespace: tenant-acme}   # a ZendeskRequestReplyConfiguration
  request_id: 4242
  body: "Thanks, the cluster is reachable again."
  solved: true                                              # optional; sent only when true
  reference: 7b1f6c1e-1d1a-4a43-9d4e-5f1c2f7a9a01           # required, 1-64 of A-Za-z0-9._-, unique per reply
status:                                                     # projected from the matched comment
  id: 9004
  author_id: 777
  created_at: "2026-12-17T10:05:00Z"
```

| field | type | notes |
|---|---|---|
| `configurationRef` | object `{name, namespace}` | the `ZendeskRequestReplyConfiguration` carrying the end-user bearer token |
| `request_id` | integer (**required**) | the Zendesk request to comment on (path parameter) |
| `body` | string (**required**, min length 1) | the reply text, one public comment |
| `solved` | boolean | also mark the request solved. Sent only when `true`. Zendesk allows it only when the request's `can_be_solved_by_me` is true |
| `reference` | string (**required**, `^[A-Za-z0-9._-]{1,64}$`) | correlation token (a UUID, or the CR's `metadata.uid`). Changing it sends a **new** comment |

RestDefinition: a `dispatch` verb, `PUT /api/v2/requests/{request_id}`, whose `requestTransform` is an
allowlist:

```text
{request: {
   comment: {body: <.body> + "\n\n[krateo-ref: " + <.reference> + "]"},
   solved:  true                                        (only when .solved is true)
}}
```

Nothing else is sent: not `requester`, `additional_collaborators`, `status`, nor the `public` flag (a request
comment from an end user is public). The correlation is `fromSpec: reference`, `echoedAt: .reference`, with an
observe walking `GET /api/v2/requests/{request_id}/comments` (`page[size]=100`, `sort=-created_at`, cursor
pagination, `maxPages` = `restDefinitions.reply.listMaxPages`, default 5), whose per-item `responseTransform`
reads the reference back from the last line of the comment text.

**Why the reference is in the comment.** Zendesk gives an end user no id to set on a comment (the
"Krateo reference" custom field the request kind uses belongs to the ticket, not to a comment), so the text is
the only place that comes back on a listed comment. The cost is visible: agents see a last line
`[krateo-ref: <reference>]` under the customer's reply. The alternatives are a correlation on the comment text
itself (no marker, but two identical replies, such as "Thanks", would be one reply, and any whitespace
normalisation by Zendesk would make a comment unfindable) or no correlation, which a `dispatch` verb does not
allow. The marker is the owner's decision to keep or change.

**Delivery guarantee, exactly.** The natural key is `(request_id, reference)`.

- Sent **at most once** per key by the controller. Observe runs first: a comment carrying the reference found
  in the newest `listMaxPages` x 100 comments means Ready and nothing fires; every page read and absent means
  the PUT fires; a walk that stops early (cap reached, `has_more` without a cursor) is an error, never
  absence. After a successful PUT the controller records `krateo.io/dispatched-token` and never sends the
  token again, even if the comment is not found.
- A **refused** PUT (400, 422, and 401 on 0.82.0 and later) stored nothing and is retried; that cannot
  duplicate. A PUT that **reached Zendesk with no usable answer** (5xx, a dropped connection) is **not sent
  again**: the CR stays `Ready=False`, reason `CreateOutcomeUnknown`, exactly as for `ZendeskRequest`
  (see "Held at CreateOutcomeUnknown" above): if the comment exists, clear the
  `krateo.io/external-create-pending` annotation and the next observe finds it by its reference; if it does
  not, the same step sends it.
- Therefore a duplicate comment needs a human or a client: two CRs with **different** references are two
  replies by design; two CRs with the **same** reference on the same request are one reply (the second finds
  the first's comment and never sends).
- If Zendesk altered the last line of a comment, the reply would be sent but never found: the CR goes
  `Unavailable`, reason `DispatchedButNotObserved`, after 5 checks and nothing is re-sent. Not observed on a
  real Zendesk (this change was built without calling one); the CI end-to-end measures the loop against the
  fake.
- Deleting the CR never calls Zendesk: the comment stays (end users cannot delete comments).

### What the portal calls

All through the Kubernetes API, as the signed-in user (RBAC: `zendesk-organisations` `requesterGroups` adds
the rules when `conversation` / `reply` are set):

1. **Read the conversation.** Create once per request, `ZendeskRequestConversation` with
   `spec.request_id: <ZendeskRequest status.id>` (the sample uses the request's id in its name), then
   `GET /apis/zendesk.ogen.krateo.io/v1alpha1/namespaces/<ns>/zendeskrequestconversations/<name>` and read
   `status.comments`, `status.comment_count`, `status.truncated`. Status refreshes on the controller's resync,
   so a new agent reply shows within minutes.
2. **Reply.** `POST /apis/zendesk.ogen.krateo.io/v1alpha1/namespaces/<ns>/zendeskrequestreplies` with
   `spec.request_id`, `spec.body`, optional `spec.solved`, and a client-generated UUID in `spec.reference`.
   Poll the CR until `Ready=True` (`status.id` is the comment id). Generate a new UUID for each new reply.

### `SupportRules` and `SupportQueues` (`zendesk.ogen.krateo.io/v1alpha1`)

Not generated and read by no controller: the chart `zendesk-organisations-crd` brings the kinds. `zendesk-organisations` creates
one empty `SupportRules` per service (`organisations[].supportRules`), the service's owner fills it in, and the client that
files a request reads it. `metadata.name` is the name of the service's blueprint (the label
`krateo.io/composition-definition-name` on its orders), the namespace is the organisation's. `spec` and everything in it is
optional unless marked.

| `SupportRules` field | type | notes |
|---|---|---|
| `defaultQueue` | string, `^([a-z0-9_-]{1,63})?$` | for requests whose category has no queue; empty: the queue the service itself names |
| `categories` | list, at most 50, one per `name` | what people choose from, in this order |
| `categories[].name` | string (**required**), `^[a-z0-9_-]{1,63}$` | the option's tag in the help desk, sent as `spec.category` |
| `categories[].title` | string (**required**), 1 to 80 characters | what people see; each title once, no spaces at its start or end |
| `categories[].description` | string, at most 200 characters | helps people choose |
| `categories[].queue` | string, `^([a-z0-9_-]{1,63})?$` | sent as `spec.queue`; empty: `defaultQueue` |
| `categories[].subcategories` | list, at most 30, one per `name` | finer choices, in this order |
| `categories[].subcategories[].name`, `.title` | as for a category, both **required** | the option's tag, sent as `spec.subcategory`, and what people see; each title once in its category |

`SupportQueues` is one object per organisation, always named `support-queues`, written by the chart from
`organisations[].supportQueues`:

| `SupportQueues` field | type | notes |
|---|---|---|
| `queues` | list, at most 100, one per `name` | the queues that exist in the help desk |
| `queues[].name` | string (**required**), `^[a-z0-9_-]{1,63}$` | the option's tag in the queue dropdown |
| `queues[].title` | string (**required**), 1 to 80 characters | what people see; each title once |

## Zendesk operations

The request OAS asset declares two operations on `/api/v2/requests`, both authenticated with the
end user's bearer token:

| operation | method | used by |
|---|---|---|
| `createRequest` | POST | the dispatch verb |
| `listRequests` | GET | the correlation observe (`RequestPage`: `requests`, `meta.has_more`, `meta.after_cursor`, `meta.before_cursor`) |

The Tickets API is never called.

The optional kinds add (each in its own OAS asset, same bearer scheme):

| operation | method | used by |
|---|---|---|
| `listRequestComments` | GET `/api/v2/requests/{request_id}/comments` | the conversation kind's `get`; the reply kind's correlation observe |
| `showRequestHistory` | GET `/api/v2/requests/{request_id}` | the history kind's `get` |
| `updateRequest` | PUT `/api/v2/requests/{request_id}` | the reply kind's dispatch |

What was relied on, from Zendesk's published Requests reference
(<https://developer.zendesk.com/api-reference/ticketing/tickets/ticket-requests/>): "End users can only see
public comments and certain fields of a ticket." The List Comments endpoint takes `role`
(`agent` or `end_user`, "If not specified it does not filter") and `since`; "By default, comments are sorted
by creation date in ascending order", and under cursor pagination `sort` takes `created_at` or
`-created_at`; cursor pagination is the recommended mode. A comment has `id`, `type`, `request_id`, `body`,
`html_body`, `plain_body`, `public`, `author_id`, `attachments`, `created_at`. Update Request "Updates a
request with a comment or collaborators (cc's)" and "can't be used to update other request attributes";
its writable properties are `comment`, `solved` and `additional_collaborators`; it needs the
`requests:write` scope and the example body is `{"request": {"comment": {"body": "Thanks!"}}}`; "End users
can mark requests as solved only if the request's `can_be_solved_by_me` property is true."

Not documented for this endpoint, so relied on as unverified against a real instance: `page[size]` and the
`meta.has_more` / `meta.after_cursor` envelope on the comment list (documented for List Requests and
Zendesk's cursor pagination in general), and a `users` side-load (not used).
