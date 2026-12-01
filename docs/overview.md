---
type: Architecture
title: zendesk-provider-kog — overview
description: What the blueprint is and how it works — the KOG generation model, how a ZendeskRequest is dispatched and correlated against the Zendesk Requests API with no wrapper service, and the trust boundary.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [kog, dispatch, correlation, pagination, requests]
timestamp: 2026-11-16T00:00:00Z
---

# Overview

zendesk-provider-kog exposes the Zendesk Requests API to Kubernetes without writing an
operator. The `zendesk-kog` chart declares one `RestDefinition`; `oasgen-provider` reads
its embedded OpenAPI subset and generates the `ZendeskRequest` CRD plus a
`ZendeskRequestConfiguration` CRD carrying the auth block, and `rest-dynamic-controller`
reconciles every `ZendeskRequest` against Zendesk at `zendesk.baseUrl`. A Composition, a
portal form or a plain `kubectl apply` can create one.

Three decisions define the blueprint.

**Requests API only, as the customer's end user.** The bearer token is the OAuth access
token of the customer's Zendesk end user (their support contact). A request is filed by,
and visible to, that user only. The Tickets API is never called, and the request body is
an allowlist with no requester or organization fields.

**Fire-once dispatch.** Filing a support request is an action, not a resource to keep in
sync, so the kind uses rest-dynamic-controller's `dispatch` verb instead of
create/update/delete.

**No wrapper service.** Zendesk's request envelope, its custom-field storage of the
correlation token and its cursor pagination are all declared in the `RestDefinition`
(see [Zendesk's shape, declared](#zendesks-shape-declared)).

## What the charts deploy

`zendesk-kog` (`helm/zendesk-kog/templates/`) needs `zendesk.baseUrl` and fails rendering
without it (it never installs nothing and reports success); it renders:

| manifest | kind | role |
|---|---|---|
| `rd-request.yaml` | `RestDefinition` `<release>-request` | input to `oasgen-provider`: generates the `ZendeskRequest` CRD and controller |
| `configmaps.yaml` | `ConfigMap` `<release>-request` | `assets/request.yaml`, with `servers[0].url` set to `zendesk.baseUrl`; the `RestDefinition`'s `oasPath` points at it |

`zendesk-organisations` (`helm/zendesk-organisations/templates/organisations.yaml`)
renders, per entry in `organisations`:

| kind | when | role |
|---|---|---|
| `Namespace` | `createNamespace: true` | the organisation's namespace, kept on uninstall |
| `ZendeskRequestConfiguration` | always | names the organisation's token Secret in that namespace |
| `Webhook` generator + `ExternalSecret` | `tokenRotation: true` | rotate the token with External Secrets Operator |
| `Role` + `RoleBinding` | `requesterGroups` set | `zendeskrequests` get/list/watch/create and `zendeskrequestconfigurations` get/list for those groups |

The generated kinds are documented in [api](./api.md).

## Zendesk's shape, declared

The Requests API does not match a flat CR spec in three ways. Each is handled in
`rd-request.yaml`:

1. **Envelope.** Zendesk expects `{"request": {...}}` with the description as the opening
   comment. The dispatch verb's `requestTransform` builds it from the flat spec:
   `subject` (with `subjectPrefix`), `description` as `comment.body`, `priority`,
   `krateo_reference` and the mapped `kind` as custom fields, plus `ticket_form_id` when
   `ticketFormId` is set.
2. **No external id.** Zendesk Requests have no `external_id`, so the correlation token
   lives in the "Krateo reference" custom field. The correlation observe's per-item
   `responseTransform` projects each Zendesk request onto the OAS `Request` item and reads
   the token back from `custom_fields` (or its `fields` alias) as a flat
   `krateo_reference`. It also derives `html_url`, the end-user page
   `<zendesk.baseUrl>/hc/requests/<id>`, which Zendesk does not return.
3. **Cursor pagination.** The observe sends `page[size]=100` (without it Zendesk answers in
   offset mode, which has no `meta.has_more`), passes `meta.after_cursor` back as
   `page[after]`, stops on `meta.has_more`, and stops at `listMaxPages`.

## Request flow

`rest-dynamic-controller` drives each `ZendeskRequest`:

1. **Held.** While `spec.krateo_reference` is empty, the CR is held and nothing is filed.
2. **Observe.** `GET /api/v2/requests`, walked page by page, looking for an item whose
   `krateo_reference` equals the spec's. Found: the CR is ready and nothing fires; its
   status is projected from the matched item. Every page read and the token absent: the
   dispatch fires.
3. **Dispatch.** `POST /api/v2/requests` with the envelope above. The token is recorded
   only after the POST succeeds, so a failed POST (expired token, 422, 5xx) is retried, and
   a POST whose response was lost is found by the next walk instead of being filed twice.
4. **Delete.** A no-op that releases the finalizer. Zendesk is never called; the request
   stays.

A walk that stops early (the page cap, `has_more` with no cursor, an unreadable
`has_more`) is an error, never absence, so it cannot file a duplicate. Spec drift is
never compared: an agent re-prioritizing the ticket is not drift to undo, and editing the
spec after filing changes nothing in Zendesk. Changing `krateo_reference` files a new
request.

## Trust boundary

- The token is the customer end user's OAuth access token, never an admin, agent, API or
  `client_credentials` token. It reaches rest-dynamic-controller through the
  `ZendeskRequestConfiguration`'s `tokenRef`; neither chart reads, creates or embeds it.
- The `requestTransform` is an allowlist: only subject, description, priority, the
  correlation token, the request kind and the install-time ticket form are sent.
  `requester`, `organization_id`, collaborators and any other property are never sent.
- With `tokenRotation`, External Secrets Operator refreshes the token on the public OAuth
  client; no client secret exists or is used.

The flow diagram lives in [ARCHITECTURE.md](./ARCHITECTURE.md).
