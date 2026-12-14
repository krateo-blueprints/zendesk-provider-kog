---
type: API
title: zendesk-provider-kog — API
description: The CRDs this blueprint contributes — the RestDefinition input to oasgen-provider and the generated ZendeskRequest custom resource with its ZendeskRequestConfiguration — and the Zendesk Requests API operations rest-dynamic-controller calls.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [restdefinition, crd, zendeskrequest, dispatch, correlation]
timestamp: 2026-11-16T00:00:00Z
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
    additionalStatusFields: [id, status, priority, url, html_url, created_at, updated_at, queue, requester_id]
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

## The comments kind (read-only replies)

`restDefinitions.comments.enabled` (default `false`) adds a second `RestDefinition`,
`<release>-comments`, that generates `ZendeskRequestComments` (`zendesk.ogen.krateo.io/v1`) and its
`ZendeskRequestCommentsConfiguration` (`v1alpha1`, rendered by `zendesk-organisations` with
`commentsConfiguration: true`, naming the same end-user token Secret).

- Verb: one `get`, `GET /api/v2/requests/{request_id}/comments?page[size]=100&sort_order=desc`, with
  the same end-user token. No create, update, delete or dispatch: Zendesk is never written to, and
  Zendesk itself answers 404 for a request the token's user does not own (the CR then is not Ready
  and carries no comments).
- Spec: `request_id` (integer), the `ZendeskRequest`'s `status.id`.
- Status: `comments[]` with `id`, `author_id`, `body` (plain text), `public`, `created_at`, newest
  first, and `has_more` (true when the request has more comments than the one page read). No name,
  email, attachment or html is projected; compare `author_id` with the requester's id to tell the
  requester's replies from the agents'.
- Pagination: one page of up to `pageSize` (default and maximum 100). The generated controller's `get`
  verb cannot walk pages, so a longer thread is reported through `has_more` (older comments are
  not shown), never silently cut.
- RBAC (`zendesk-organisations`, `commentsConfiguration: true` with `requesterGroups`):
  `zendeskrequestcomments` get/list/watch/create and `zendeskrequestcommentsconfigurations` get/list.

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
  `helm upgrade`: only `spec.queue` leaves the CRD, `status.queue` stays declared (empty).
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

## Zendesk operations

The OAS asset declares two operations on `/api/v2/requests`, both authenticated with the
end user's bearer token:

| operation | method | used by |
|---|---|---|
| `createRequest` | POST | the dispatch verb |
| `listRequests` | GET | the correlation observe (`RequestPage`: `requests`, `meta.has_more`, `meta.after_cursor`, `meta.before_cursor`) |

The Tickets API is never called.
