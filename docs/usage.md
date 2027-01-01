---
type: Usage
title: zendesk-provider-kog — usage
description: How to run the blueprint — prerequisites, install zendesk-kog, create each organisation's end-user token Secret, render its ZendeskRequestConfiguration with zendesk-organisations, file a ZendeskRequest, and the day-two operations.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [install, helm, zendesk, requests, token-rotation]
timestamp: 2026-12-17T00:00:00Z
---

# Usage

## Prerequisites

- A Kubernetes cluster with **Krateo** installed (`krateoSupportedVersion >= 2.5.1`, see
  `helm/zendesk-kog/Chart.yaml`), including
  [`oasgen-provider`](https://github.com/krateo-platformops/oasgen-provider) and
  [`rest-dynamic-controller`](https://github.com/krateo-platformops/oasgen-provider/tree/main/go/rest-dynamic-controller)
  at 1.17.0 or later. The chart declares it (`krateo.io/requires-oasgen-provider` in
  `helm/zendesk-kog/Chart.yaml`), with the reason.
- A Zendesk instance with:
  - a **"Krateo reference"** custom ticket field (Text, visible and editable to end users);
  - a **"Request kind"** tagger custom field with one tag value for bugs and one for
    feature requests;
  - optionally a ticket form carrying both fields (enterprise-only; it must be visible to
    end users).
- Per organisation, an **end-user OAuth access token** for its support contact
  (authorization-code grant, scope `requests:read requests:write`). Never an admin, agent,
  API or `client_credentials` token.
- For the list of all requests of an organisation (`organisations[].list`): the support contact may see the
  organisation's requests. In Zendesk, open the contact's profile and set **Access** to **Can view tickets from user's
  org**. Do it for every organisation when its contact is set up; with "own tickets only" the list holds only the
  contact's own requests.
- For token rotation: External Secrets Operator 2.x with its CRDs, and the identifier of
  the public OAuth client the tokens were authorized with.

The examples below use the `krateo-system` namespace; adjust to your install namespace.

## 1. Install zendesk-kog

```console
$ helm install zendesk oci://ghcr.io/krateo-blueprints/charts/zendesk-kog \
    --version <version> --namespace krateo-system \
    --set restDefinitions.request.enabled=true \
    --set zendesk.baseUrl=https://<subdomain>.zendesk.com \
    --set restDefinitions.request.referenceFieldId=<field-id> \
    --set restDefinitions.request.requestKind.fieldId=<field-id>
```

Or from a checkout: `helm install zendesk ./helm/zendesk-kog -n krateo-system --set …`.
This renders the `<release>-request` `RestDefinition` and its ConfigMap;
`oasgen-provider` then generates the `ZendeskRequest` and `ZendeskRequestConfiguration`
CRDs. The two field ids have no default. Also check
`restDefinitions.request.requestKind.values.{bug,feature}` against your field's option tags, and set
`ticketFormId` if requests must use a form other than the brand's default. The full value surface
is in [configuration](./configuration.md).

## 2. Create the token Secret

An administrator creates one Secret per organisation, in the organisation's namespace:

```console
$ kubectl create secret generic zendesk-request-token -n <organisation-namespace> \
    --from-file=access_token=/dev/stdin   # paste the end-user access token, then Ctrl-D
```

With token rotation the Secret also holds `refresh_token` and carries the label
`external-secrets.io/type=webhook`; see
[token rotation](./configuration.md#token-rotation-external-secrets-operator).

## 3. Render the ZendeskRequestConfiguration

Install `zendesk-organisations` after `zendesk-kog`, with one entry per organisation:

```yaml
# organisations.yaml
organisations:
  - name: acme
    namespace: tenant-acme
    tokenSecretRef: {name: zendesk-request-token, key: access_token}
    requesterGroups: [acme-admins]   # optional
    tokenRotation: true              # optional
    oauthClientId: <public-client-id>  # with tokenRotation: this customer's own public client
zendesk:                             # needed by tokenRotation only
  baseUrl: https://<subdomain>.zendesk.com
```

```console
$ helm install zendesk-organisations oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations \
    --version <version> --namespace krateo-system -f organisations.yaml
```

Without the chart, `samples/00-configurations.yaml` shows the same Configuration as a
plain manifest.

## 4. File a request

```console
$ kubectl apply -f samples/30-request.yaml
```

The sample is created with an empty `spec.krateo_reference`, so it is held and nothing is
filed. Set the token to a value unique per request, for example the CR's own uid:

```console
$ uid=$(kubectl get zendeskrequest cluster-unreachable -n krateo-system -o jsonpath='{.metadata.uid}')
$ kubectl patch zendeskrequest cluster-unreachable -n krateo-system --type merge \
    -p "{\"spec\":{\"krateo_reference\":\"$uid\"}}"
```

rest-dynamic-controller walks the user's requests, does not find the token, and files the
request. On the next observe it finds it and projects `status.id`, `status.status`,
`status.html_url` and the other status fields.

## 5. Read the conversation and reply (optional)

Enable the two optional kinds on `zendesk-kog` and ask `zendesk-organisations` for their Configurations:

```console
$ helm upgrade zendesk oci://ghcr.io/krateo-blueprints/charts/zendesk-kog --reuse-values \
    --version <version> --namespace krateo-system \
    --set restDefinitions.conversation.enabled=true --set restDefinitions.reply.enabled=true
# organisations.yaml: conversation: true and reply: true on the organisation, then helm upgrade
$ kubectl apply -f samples/40-conversation.yaml -f samples/50-reply.yaml   # set request_id to your request's id
$ kubectl get zendeskrequestconversation cluster-unreachable -n krateo-system -o jsonpath='{.status.comments}'
```

`request_id` is the `status.id` of the `ZendeskRequest`. Both kinds use the same end-user token as the
request kind, never an admin or agent token. A reply is sent once per `spec.reference`
([the delivery guarantee](./api.md#zendeskrequestreply-zendeskogenkrateoiov1alpha1)); the comment ends
with a line `[krateo-ref: <reference>]`.

## Day-two operations

- **Match a list row with its own request.** `status.items[].reference` of the `ZendeskRequestOverview` equals `spec.krateo_reference` of
  the `ZendeskRequest`, so the two are known to be one request before the `ZendeskRequest` has its number. Once it has
  `status.id`, compare that with `items[].id`: the reference is a field people can edit in Zendesk, the number is not.
- **Watch requests.** `kubectl get zendeskrequests -A` lists them; `status.html_url` is
  the request's end-user page in Zendesk. For per-request logging
  of one request, annotate that custom resource, not the chart:
  `kubectl annotate zendeskrequest <name> krateo.io/connector-verbose=true`, and remove it with
  `krateo.io/connector-verbose-` when done. The annotation is read from the custom resource the
  controller reconciles; a `verbose` value on the `RestDefinition` was never read (the chart no longer has it).
- **Spec edits.** Only `krateo_reference` matters after filing. Editing other fields
  changes nothing in Zendesk; changing `krateo_reference` files a new request.
- **Delete.** Deleting a `ZendeskRequest` never calls Zendesk; the request stays there.
- **Rotate tokens.** With `tokenRotation: true`, External Secrets Operator refreshes each
  organisation's token every `tokenRotation.refreshInterval` and writes the new pair into
  the same Secret. Without it, replace the Secret's `access_token` before it expires.
- **Conversation freshness.** `status.comments` refreshes on the controller's resync, so an agent's reply
  shows within minutes, not seconds. A thread over 100 public comments shows only the newest `maxComments`
  and `status.truncated: true`.
- **Many requests per user.** A token user with more than `listMaxPages` × 100 requests
  makes the walk reach its cap, which is an error; raise
  `restDefinitions.request.listMaxPages` (at most 1000).
