---
type: Architecture
title: zendesk-provider-kog — architecture
description: The flow diagram of the KOG blueprint — the generated ZendeskRequest CR, rest-dynamic-controller calling the Zendesk Requests API directly, and External Secrets Operator rotating the end-user token — plus the dispatch and correlation steps and the trust-and-credentials model.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [architecture, dispatch, correlation, credentials, external-secrets]
timestamp: 2026-11-16T00:00:00Z
---

# Architecture

```
   +-----------------------+   RestDefinition <release>-request (templates/rd-request.yaml)
   |    oasgen-provider    | <- ConfigMap <release>-request (assets/request.yaml)
   +-----------------------+
              |  generates the ZendeskRequest + ZendeskRequestConfiguration CRDs
              v
   +-----------------------+        +---------------------------------+
   |  ZendeskRequest CR    | -----> |  ZendeskRequestConfiguration    |
   |  (organisation ns)    |  ref   |  bearer.tokenRef -> Secret      |
   +-----------------------+        +---------------------------------+
              ^                                      |
              | status                               | end-user access token
              |                                      v
   +--------------------------------------------------------------+
   |                   rest-dynamic-controller                    |
   +--------------------------------------------------------------+
              |  observe: GET  /api/v2/requests?page[size]=100[&page[after]=...]
              |  dispatch: POST /api/v2/requests {"request": {...}}   (only when absent)
              v
   +--------------------------------------------------------------+
   |              Zendesk instance (zendesk.baseUrl)              |
   +--------------------------------------------------------------+
              ^
              |  POST /oauth/tokens (refresh_token grant, public client)
   +--------------------------------------------------------------+
   |  External Secrets Operator (zendesk-organisations,           |
   |  tokenRotation: true): Webhook generator + ExternalSecret    |
   |  write the new access/refresh pair back into the Secret      |
   +--------------------------------------------------------------+
```

## Dispatch and correlation (request)

1. Held: an empty `spec.krateo_reference` holds the CR; nothing is filed.
2. Observe: `GET /api/v2/requests` in cursor mode (`page[size]=100`, token `page[after]`
   from `meta.after_cursor`, end on `meta.has_more`, at most `listMaxPages` pages). Each
   item goes through the per-item `responseTransform`, which reads `krateo_reference` from
   the "Krateo reference" custom field. A match makes the CR ready, with status projected
   from that item.
3. Dispatch: when every page was read and the token is absent,
   `POST /api/v2/requests` with the body built by `requestTransform`. The token is
   recorded only after the POST succeeds.
4. Delete: releases the finalizer without calling Zendesk.

A walk that stops early (page cap, `has_more` with no cursor, unreadable `has_more`) is an
error, never absence.

## Trust and credentials

- rest-dynamic-controller authenticates with the bearer token named by the
  `ZendeskRequestConfiguration` (`spec.authentication.bearer.tokenRef`): the customer end
  user's OAuth access token, never an admin, agent, API or `client_credentials` token.
- Neither chart creates, reads or embeds the token Secret; an administrator creates it
  once per organisation, in the organisation's namespace.
- The request body is an allowlist (subject, description, priority, correlation token,
  request kind, install-time ticket form); requester and organization fields are never
  sent.
- Token rotation uses the public OAuth client's `refresh_token` grant; no client secret
  exists or is used. The `ExternalSecret` merges into the administrator's Secret and
  retains it on deletion.
