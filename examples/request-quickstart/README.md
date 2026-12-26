---
type: Example
title: request-quickstart — from install to a filed Zendesk request
description: The shortest path with zendesk-provider-kog — install the chart with the request kind on, create the end user's token Secret and the ZendeskRequestConfiguration, then file one ZendeskRequest and read its Zendesk id back from status.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [example, zendesk, request, configuration]
timestamp: 2026-11-16T00:00:00Z
---

# request-quickstart

A runnable walk-through from a fresh chart install to a support request filed in Zendesk
as the customer's end user. It uses the `krateo-system` namespace; adjust it to your
install namespace throughout.

The two manifests are the repo's `samples/`, colocated for a self-contained run:

- `00-configurations.yaml`: the `ZendeskRequestConfiguration`, whose bearer token is read
  from a Secret;
- `10-request.yaml`: one `ZendeskRequest`.

## Preconditions

- Krateo with the oasgen-provider / rest-dynamic-controller release that ships
  `correlation.observe` `queries` and dispatch `requestTransform` (TODO(version)).
- The chart installed with `restDefinitions.request.enabled=true`,
  `zendesk.baseUrl=https://<subdomain>.zendesk.com` and the ids of your instance's two ticket fields,
  `restDefinitions.request.referenceFieldId` and `restDefinitions.request.requestKind.fieldId`.
- A Secret `zendesk-request-token` holding the END USER's OAuth access token under the key
  `access_token`, created by the administrator (or by `zendesk-organisations` with
  `tokenRotation`). Never an admin, agent or API token.

## Steps

```sh
kubectl apply -f 00-configurations.yaml
kubectl apply -f 10-request.yaml          # krateo_reference is empty: the CR is HELD
uid=$(kubectl -n krateo-system get zendeskrequests.zendesk.ogen.krateo.io cluster-unreachable -o jsonpath='{.metadata.uid}')
kubectl -n krateo-system patch zendeskrequests.zendesk.ogen.krateo.io cluster-unreachable \
  --type merge -p "{\"spec\":{\"krateo_reference\":\"$uid\"}}"
kubectl -n krateo-system get zendeskrequests.zendesk.ogen.krateo.io cluster-unreachable \
  -o jsonpath='{.status.id} {.status.status} {.status.html_url}{"\n"}'
```

The request is filed once. Its id, status and end-user page come back in `status`.
Deleting the CR never calls Zendesk: the request stays there.
