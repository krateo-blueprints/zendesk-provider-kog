---
type: ExampleIndex
title: zendesk-provider-kog — examples
description: Index of the runnable samples under samples/.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [examples, zendesk, requests]
timestamp: 2026-11-16T00:00:00Z
---

# Examples

The runnable manifests live in `samples/`. Both assume the `krateo-system` namespace and a
`zendesk-kog` install with `restDefinitions.request.enabled=true` and `zendesk.baseUrl` set
([usage](./usage.md)).

- [samples/00-configurations.yaml](../samples/00-configurations.yaml): a
  `ZendeskRequestConfiguration` (`zendesk-end-user`) whose bearer token is the
  `access_token` key of the Secret `zendesk-request-token`. The `zendesk-organisations`
  chart renders the same object per organisation.
- [samples/30-request.yaml](../samples/30-request.yaml): a `ZendeskRequest`
  (`cluster-unreachable`, `kind: Bug`, `priority: high`) with an empty `krateo_reference`,
  so it is held until you patch in a unique token such as its own `metadata.uid`.

## Walk-throughs

- [request-quickstart](../examples/request-quickstart/README.md): from install to a filed
  request, using the two samples above.
