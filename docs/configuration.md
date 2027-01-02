---
type: Configuration
title: zendesk-provider-kog — configuration
description: The whole values surface of the charts — the Zendesk target and the ZendeskRequest RestDefinition of zendesk-kog, and the organisations, requester RBAC and External Secrets Operator token rotation of zendesk-organisations.
resource: oci://ghcr.io/krateo-blueprints/charts/zendesk-kog
tags: [values, helm, requests, organisations, token-rotation]
timestamp: 2026-12-17T00:00:00Z
---

# Configuration

`zendesk-kog` is configured by `helm/zendesk-kog/values.yaml`, typed by
`helm/zendesk-kog/values.schema.json`. The tables below group the surface; every default
matches `values.yaml`. The `zendesk-organisations` chart is covered in
[its own section](#organisations-the-zendesk-organisations-chart).

## Zendesk target

| key | default | effect |
|---|---|---|
| `zendesk.baseUrl` | `""` | Base URL of the Zendesk instance, scheme and host only, no path and no trailing slash (`https://<subdomain>.zendesk.com`). It becomes the OAS `servers[0].url`, so rest-dynamic-controller calls the Requests API here directly, and it prefixes each request's `status.html_url` (`<baseUrl>/hc/requests/<id>`). Not schema-required on purpose (a forgotten required value fails a whole umbrella render); with `restDefinitions.request.enabled` it must match `^https?://[^/?#]+$` or rendering fails, naming the value. |

## RestDefinitions (`restDefinitions.*`)

Which `RestDefinition`s `oasgen-provider` receives. `request` (on by default, mapped to
`assets/request.yaml`) is the only one the chart cannot do without; `conversation` and `reply` are
optional and off by default (mapped to `assets/conversation.yaml` and `assets/reply.yaml`).

| key | default | effect |
|---|---|---|
| `restDefinitions.request.enabled` | `true` | emit the `ZendeskRequest` `RestDefinition` and its ConfigMap. It is the chart's only definition, so `false` fails rendering rather than install nothing; to turn the service desk off, do not install the chart. |
| `restDefinitions.request.kind` | `ZendeskRequest` | generated Kind. |
| `restDefinitions.request.referenceFieldId` | `0` (required) | id of the "Krateo reference" custom ticket field (Text, "Customers can edit") holding the correlation token; it belongs to your instance, so there is no default. It must be visible and editable to end users, or Zendesk silently discards the value and the request cannot be correlated. `0` fails rendering. |
| `restDefinitions.request.queue.fieldId` | `null` | numeric id of the end-user visible "Krateo queue" dropdown custom field, whose option tags equal the queue names (e.g. `openstack-support`); a Zendesk trigger assigns the group from the tag. Set: `spec.queue` is accepted and sent as that field's value on create, and read back into `status.queue`. `null`: the CRD has no `spec.queue` property, so a CR cannot set it (`status.queue` stays declared, empty). Switching between set and null is an ordinary upgrade. |
| `restDefinitions.request.category.fieldId` | `null` | numeric id of an end-user visible dropdown custom field for the category, on the form the requests use. Set: `spec.category` is accepted and sent on create as the option's tag, and Zendesk refuses a tag the dropdown does not have; `null`: the CRD has no `spec.category`. It is not read back into `status`: to see that Zendesk kept it (the field must be on the request's form and editable by end users), look at the ticket. |
| `restDefinitions.request.subcategory.fieldId` | `null` | the same for the subcategory. Every value needs a custom field of its own: the same id twice fails rendering. |
| `restDefinitions.request.ticketFormId` | `null` | ticket form to file requests with. `null` or `0` sends no `ticket_form_id` (the brand's default form). On an instance with custom ticket forms a custom field is applied only if it is on the request's form. `ticket_form_id` is enterprise-only, and Zendesk applies it for end users only when the form is end-user visible. Install-time only; a CR cannot set it. |
| `restDefinitions.request.subjectPrefix` | `""` | prepended to every request subject, e.g. `"[e2e] "` on test installs so their tickets are recognisable in the agents' queue. JSON-escaped into the `requestTransform`. |
| `restDefinitions.request.requestKind.fieldId` | `0` (required) | the "Request kind" tagger (dropdown) custom field, required for end users. `spec.kind` is sent in it. `0` or unset fails rendering. |
| `restDefinitions.request.requestKind.values.bug` | `request_kind_bug` | tag value sent for `spec.kind: Bug` (the default). |
| `restDefinitions.request.requestKind.values.feature` | `request_kind_feature` | tag value sent for `spec.kind: FeatureRequest`. Rendering fails if either value is empty. |
| `restDefinitions.request.listMaxPages` | `50` | pages (100 requests each) the correlation walk reads to find a token, in `[1, 1000]` (rest-dynamic-controller's bound; outside it rendering fails). Reaching it is an error, never "not found". |

### Reading and answering a request (`conversation`, `history`, `reply`; all off by default)

With all `false`, which is the default, the chart renders exactly what it did before they existed.

| key | default | effect |
|---|---|---|
| `restDefinitions.conversation.enabled` | `false` | emit the `ZendeskRequestConversation` `RestDefinition` and its ConfigMap: a read-only kind that mirrors one request's public comments into `status` ([api](./api.md#zendeskrequestconversation-zendeskogenkrateioiov1alpha1)). Needs `zendesk.baseUrl`. |
| `restDefinitions.conversation.kind` | `ZendeskRequestConversation` | generated Kind. |
| `restDefinitions.conversation.maxComments` | `50` | the last N public comments kept in status, in `[1, 100]`. A `get` verb reads one Zendesk page (100), so the cap cannot exceed it; `status.truncated` says when comments were dropped. Outside the range rendering fails. |
| `restDefinitions.history.enabled` | `false` | emit the `ZendeskRequestHistory` `RestDefinition` and its ConfigMap: a read-only kind that mirrors one request's status and timestamps (created, last update, solved, resolution time) into `status` ([api](./api.md#zendeskrequesthistory-zendeskogenkrateioiov1alpha1)). Needs `zendesk.baseUrl`. |
| `restDefinitions.history.kind` | `ZendeskRequestHistory` | generated Kind. |
| `restDefinitions.list.enabled` | `false` | emit the `ZendeskRequestOverview` `RestDefinition` and its ConfigMap: ONE read-only object per organisation that mirrors the organisation's requests, as its support contact may see them ([api](./api.md#zendeskrequestoverview-zendeskogenkrateioiov1alpha1)). Needs `zendesk.baseUrl`. |
| `restDefinitions.list.kind` | `ZendeskRequestOverview` | generated Kind. |
| `restDefinitions.list.maxItems` | `200` | the most requests kept in status, in `[1, 1000]`; unresolved first, then the most recently updated. One page is read, the 100 requests that changed last, so at most 100 are listed; `status.total` says how many the service desk holds. |
| `restDefinitions.reply.enabled` | `false` | emit the `ZendeskRequestReply` `RestDefinition` and its ConfigMap: a fire-once dispatch that adds one public comment as the end user. Needs `zendesk.baseUrl`. |
| `restDefinitions.reply.kind` | `ZendeskRequestReply` | generated Kind. |
| `restDefinitions.reply.listMaxPages` | `5` | pages (100 comments each, newest first) the correlation walk reads to find a reply's reference, in `[1, 1000]`. Reaching it is an error, never "not found". |

Each kind is generated on its own, so each needs a `<Kind>Configuration` per organisation
(`ZendeskRequestConversationConfiguration`, `ZendeskRequestHistoryConfiguration`, `ZendeskRequestReplyConfiguration`) naming the **same** token
Secret: one end-user token, no new credential. Give every organisation a help desk login of its own and never share one: requests are found among those of the login, so two organisations with one login would find each other's. `zendesk-organisations` renders them
(`organisations[].conversation` / `.reply`, below).

## End-user request tokens

There is no `zendesk-kog` value for them. Each organisation's `ZendeskRequestConfiguration`
names its own Secret (`spec.authentication.bearer.tokenRef`: name, namespace, key) holding
that organisation's end-user OAuth access token (authorization-code grant, scope
`requests:read requests:write`). Never an admin, agent, API or `client_credentials` token,
never an OAuth client secret. `zendesk-kog` never creates, reads or names these Secrets.

## Organisations: the `zendesk-organisations` chart

An organisation's `ZendeskRequestConfiguration` comes from a second chart in this
repository, `oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations`, installed
**after** `zendesk-kog` (the Configuration kind is generated by oasgen-provider from
zendesk-kog's `RestDefinition`). Its values are `helm/zendesk-organisations/values.yaml`,
typed by a closed `values.schema.json` (unknown keys are rejected).

| key | default | effect |
|---|---|---|
| `organisations` | `[]` | one `ZendeskRequestConfiguration` per entry. Empty fails rendering rather than install nothing; to turn the service desk off, do not install the chart. |
| `organisations[].name` | — | the Configuration's name (DNS-1123 label, at most 63 characters). |
| `organisations[].namespace` | — | the organisation's namespace, where its `ZendeskRequest`s live (DNS-1123 label). |
| `organisations[].createNamespace` | `false` | render the namespace, kept on uninstall (`helm.sh/resource-policy: keep`). |
| `organisations[].tokenSecretRef` | — | `{name, key}` (key default `access_token`): the Secret **in that namespace** holding the organisation's end-user token. The chart names it only. |
| `organisations[].requesterGroups` | `[]` | a `Role` + `RoleBinding` `zendesk-requester-<name>` in the namespace: `zendeskrequests` get/list/watch/create, `zendeskrequestconfigurations` get/list. Leave empty where the namespace's own RBAC grants it (a tenant namespace from krateo-selfservice-blueprint >= 0.2.63). |
| `organisations[].conversation` | `false` | also render a `ZendeskRequestConversationConfiguration` named like the organisation, with the **same** `tokenRef`, and, with `requesterGroups`, the Role rules `zendeskrequestconversations` get/list/watch/create and `zendeskrequestconversationconfigurations` get/list. Set it only where `zendesk-kog` enables `restDefinitions.conversation`. |
| `organisations[].reply` | `false` | the same for `ZendeskRequestReplyConfiguration`, `zendeskrequestreplies` and `zendeskrequestreplyconfigurations`. Set it only where `zendesk-kog` enables `restDefinitions.reply`. |
| `organisations[].history` | `false` | the same for `ZendeskRequestHistoryConfiguration`, `zendeskrequesthistories` and `zendeskrequesthistoryconfigurations`. Set it only where `zendesk-kog` enables `restDefinitions.history`. |
| `organisations[].list` | `false` | also render a `ZendeskRequestOverviewConfiguration`, the one `ZendeskRequestOverview` object `all-requests` (read-only) and its own `Role` + `RoleBinding` `zendesk-list-reader-<name>` for `listReaderGroups`. Needs `organizationId` and `listReaderGroups`; `requesterGroups` gets nothing of this kind. Set it only where `zendesk-kog` enables `restDefinitions.list`. |
| `organisations[].listReaderGroups` | — | required with `list`; the groups that read the list object (`zendeskrequestoverviews` get/list/watch, `zendeskrequestoverviewconfigurations` get/list): the organisation's administrators. The list holds every request of the organisation the contact may see, also those sent by mail. |
| `organisations[].organizationId` | — | the organisation's number in the service desk; required with `list`. It goes into the path of the call, so a login of another organisation is refused. |
| `organisations[].displayName` | `name` | the organisation's name as the portal shows it (annotation `zendesk.krateo.io/organization` on the list object). |
| `organisations[].supportQueues` | `[]` | `{name, title}` each: the queues that exist in the help desk, the only ones the organisation's support rules may name ([below](#support-rules-categories-and-queues-per-service)). At most 100. Needs the chart `zendesk-organisations-crd`. |
| `organisations[].supportRules` | `[]` | the services whose support categories and queues can be edited in this organisation ([below](#support-rules-categories-and-queues-per-service)). Needs the chart `zendesk-organisations-crd`; without it the install or update stops before it changes anything. |
| `organisations[].supportRules[].blueprint` | — | the name of the service's blueprint (its `CompositionDefinition`), a DNS-1123 label. It becomes the object's name; twice in one namespace fails rendering. |
| `organisations[].supportRules[].ownerGroups` | `[]` | groups that may read and change this one object. Empty: only administrators can change it. |
| `organisations[].supportRules[].definitionNamespace` | `""` | the namespace of the service's `CompositionDefinition`. Set, `ownerGroups` may also read that one object, for a page that shows the blueprint. Empty: no right on it. |
| `organisations[].tokenRotation` | `false` | rotate this organisation's token with External Secrets Operator ([below](#token-rotation-external-secrets-operator)). |
| `organisations[].oauthClientId` | — | the identifier of the **public** OAuth client this organisation's token was authorized with; required with `tokenRotation`. One client per customer: a refresh must use the client the token was minted with. No client secret exists or is used. |
| `resourceGroup` | `zendesk.ogen.krateo.io` | zendesk-kog's `resourceGroup`. |
| `configurationVersion` | `v1alpha1` | the served `ZendeskRequestConfiguration` version. |
| `zendesk.baseUrl` | `""` | the instance URL, `https` with no path; required by token rotation. |
| `tokenRotation.refreshInterval` | `24h` | how often ESO rotates, a whole number of `s`, `m` or `h`; at most half of `accessTokenExpiresIn`, so one missed run never lets the token lapse. |
| `tokenRotation.accessTokenExpiresIn` | `172800` | requested access-token lifetime in seconds, in `[300, 172800]` (48 h is Zendesk's maximum). |
| `tokenRotation.refreshTokenExpiresIn` | `2592000` | requested refresh-token lifetime in seconds, in `[604800, 7776000]` and not shorter than `accessTokenExpiresIn`; renewed on every rotation. |

The schema declares no `required` (a template check runs only when the chart is rendered,
never for a disabled subchart): an empty list fails rendering, an incomplete entry fails
rendering with a message naming it, and the same `namespace/name`
listed twice fails too. The token Secret is the one object an administrator creates, once
per organisation:

```bash
kubectl create secret generic zendesk-request-token -n <organisation-namespace> \
  --from-file=access_token=/dev/stdin   # paste the end-user access token, then Ctrl-D
```

### Support rules: categories and queues per service

The form in the portal needs a portal version that includes it; until then, change the object through the API.

A `SupportRules` object holds, for one service, the categories people choose from when they ask for help and the support
queue each category goes to. A `SupportQueues` object holds the queues of the help desk, one list per organisation. Install
the chart that brings both kinds first, then name the queues and the services:

```console
$ helm install zendesk-organisations-crd oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations-crd \
    --version <version> --namespace krateo-system
```

```yaml
organisations:
  - name: example
    namespace: zendesk-example
    tokenSecretRef: {name: zendesk-request-token}
    requesterGroups: [people]
    supportQueues:
      - {name: general-support, title: General support}
      - {name: network-support, title: Network support}
    supportRules:
      - blueprint: web-app
        ownerGroups: [web-app-owners]
```

- **Rules: the chart creates the object with an empty `spec` and never writes its content.** An update keeps what the owner wrote.
- **Rules are never deleted by the chart**: they stay when their entry or the chart is removed, and when you go back to an older version. Delete an object by hand when nobody needs it any more. Before you go back to a version older than 0.8.0, take `supportRules` and `supportQueues` out of the values: those versions refuse the keys.
- **Queues: an administrator adds or removes one in one place, `organisations[].supportQueues`** in the chart's values. The chart writes the list into the object `support-queues`, and that is what the portal shows. A change made in the object itself is refused with a message that names the value. If someone deletes the object, the check goes on working and the next update of the chart creates it again; until then the portal has no list to show.
- **A queue that is not in the list is refused when the rule is saved**, with a message that names it, in the portal and through the API: the chart installs a `ValidatingAdmissionPolicy` per organisation that carries the same queues. Another organisation's queues do not count. Without `supportQueues` no rule can name a queue; rules without queues are still accepted. A change of the list takes effect a few seconds after the update, so a new queue can be refused for that moment. The portal's form shows a sentence of its own for a refused queue, in English and Italian: it is not in the list, and if it was added just now, save again in a moment. The message of the check stands in the details of the refusal.
- **When a queue leaves the list while a rule still names it, nothing is changed for you** and nothing refuses the removal: the rule stays as it is. The client that files a request passes over such a queue (see below), and the owner's next change of the rule has to drop it. The portal doesn't leave it out silently: it marks the queue when the owner opens the form, and the owner chooses another one before saving.
- **The list must match the help desk.** Nothing compares the two; Zendesk refuses a request with a queue, category or subcategory its dropdown does not have.
- **Rights.** `ownerGroups` get `get`, `update` and `patch` on their own `SupportRules` object, never `create` or `delete`, `get` on the list, and `get` and `list` on the organisation's `ZendeskRequestConfiguration` objects, by which the portal finds the organisations. Those hold the name of the token's Secret, not the token. `requesterGroups` get `get` on both kinds, by name.
- **Reading the blueprint.** With `supportRules[].definitionNamespace`, `ownerGroups` also get `get` on the service's `CompositionDefinition` in that namespace: that one object, by name, no `list` and no change. It shows the chart's address and version and the names of Secrets, not their content. If the namespace or the object doesn't exist, the update succeeds and the owners can read nothing; when the namespace is created later, the next update of the chart adds the right. Versions before 0.9.0 refuse the key: take it out before you go back.
- **The queue for a request**: the category's `queue`; without one, `defaultQueue`; without that, the queue the service itself names; without that, none. An empty text and a queue that is not in the list count as none. The client that files the request (the portal) reads the rules and writes `spec.queue`, `spec.category` and `spec.subcategory`; this chart does not route.
- Both kinds are always in the group `zendesk.ogen.krateo.io`, whatever `resourceGroup` says: they are not generated.

The fields and their limits are in [api](./api.md#supportrules-and-supportqueues-zendeskogenkrateioiov1alpha1), filled examples in `samples/60-support-rules.yaml`.

### Token rotation (External Secrets Operator)

With `tokenRotation: true` on an organisation, the chart renders in its namespace:

- a `Webhook` generator (`generators.external-secrets.io/v1alpha1`)
  `zendesk-token-refresh-<name>` calling `POST <zendesk.baseUrl>/oauth/tokens` with the
  `refresh_token` grant on the public client, the configured lifetimes, and the refresh
  token read from the token Secret itself;
- an `ExternalSecret` (`external-secrets.io/v1`) `zendesk-token-rotation-<name>` that
  writes the new access token (under `tokenSecretRef.key`) and refresh token (under
  `refresh_token`) back into that Secret every `tokenRotation.refreshInterval`, with
  `creationPolicy: Merge`, `deletionPolicy: Retain` and `template.mergePolicy: Replace`.

Requirements: External Secrets Operator 2.x with its CRDs; a token Secret that also holds
`refresh_token` and carries the label `external-secrets.io/type=webhook` (ESO refuses to
read an unlabelled Secret):

```bash
kubectl create secret generic zendesk-request-token -n <organisation-namespace> \
  --from-env-file=/dev/stdin   # type access_token=<token> and refresh_token=<token> lines, then Ctrl-D
kubectl label secret zendesk-request-token -n <organisation-namespace> \
  external-secrets.io/type=webhook
```

Zendesk invalidates the previous pair on every refresh. Because the `ExternalSecret` merges
into the administrator's Secret and retains it, deleting it (or uninstalling the chart)
leaves the Secret and its tokens in place.

### Retention of the platform's copies of requests

A `ZendeskRequest` and, where an organisation uses them, its conversation, history and reply objects are copies kept on the platform. By default all of them are kept. Once you write a period, `zendesk-organisations` deletes them that long after the request was **closed**. A solved request can still be reopened, so it stays. An end user is given no closing time: the time is counted from the request's last change, which for a closed request is the closing.

| Setting | Meaning |
|---|---|
| `retention.afterClosed` | Whole hours, for example `8760h` (12 months). `"0"`, the default, keeps copies for ever. Written as a string; an empty string is refused. |
| `organisations[].retention.afterClosed` | The same, for one organisation; overrides the setting above. |
| `retention.schedule` | Cron expression of the clean-up, default `17 3 * * *`. |
| `retention.requestVersion`, `retention.resourceVersion`, `retention.cleanupController` | The served version of the request kind (`v2`) and of the other copy kinds (`v1alpha1`), and the service account (default `kyverno/kyverno-cleanup-controller`) that is given the rights below. |

**Before you write a period**, count what the first clean-up would delete: every copy that is already past it goes then, and a deleted copy can't be brought back. This only reads, and prints namespace, kind and number, or nothing when no copy is due (name only the kinds that are installed, and put your own period in `hours`):

```sh
kubectl get zendeskrequests.zendesk.ogen.krateo.io,zendeskrequestconversations.zendesk.ogen.krateo.io,zendeskrequesthistories.zendesk.ogen.krateo.io,zendeskrequestreplies.zendesk.ogen.krateo.io -A -o json |
  jq -r --argjson hours 8760 '(now - $hours * 3600 | floor | todate) as $before | .items
    | (map(select(.kind == "ZendeskRequest" and .status.status == "closed" and .status.updated_at != null and .status.updated_at < $before) | "\(.metadata.namespace)/\(.status.id)")) as $due
    | map(select("\(.metadata.namespace)/\(if .kind == "ZendeskRequest" then .status.id else .spec.request_id end)" as $k | $due | index($k)))
    | group_by([.metadata.namespace, .kind]) | .[] | "\(.[0].metadata.namespace) \(.[0].kind) \(length)"'
```

How it works, once a period is set: per organisation, in its namespace, one Kyverno `NamespacedDeletingPolicy` per copy kind (`policies.kyverno.io/v1beta1`; it needs Kyverno with the cleanup controller), and a `Role` that gives the cleanup controller exactly `list` and `delete` on those kinds in that namespace.

- **Nothing at Zendesk is touched.** None of the kinds has a delete verb: deleting a copy only releases its finalizer and never calls Zendesk, and a test keeps it so. Zendesk keeps its own by its own rules, set in Zendesk.
- **The other copies go with their request.** A conversation, history or reply object is deleted only when a request copy with its `spec.request_id`, in the same namespace, exists and is closed past the period. The request copy is deleted after them, in a later run.
- **Nothing is deleted when something is missing or unreadable**: a status, a time, the request copy, the right to list.
- **A copy whose refresh is broken keeps the last status it read**: if the request was not closed then, the copy stays until the refresh works again.
- **The list of an organisation's requests is not a copy of one request** (`ZendeskRequestOverview`): retention doesn't act on it. It shows what the service desk answers, closed requests included, and is rewritten at every read.
- **A copy without a request copy stays.** To see how many there are, per namespace (name only the kinds that are installed):

```sh
kubectl get zendeskrequests.zendesk.ogen.krateo.io,zendeskrequestconversations.zendesk.ogen.krateo.io,zendeskrequesthistories.zendesk.ogen.krateo.io,zendeskrequestreplies.zendesk.ogen.krateo.io -A -o json |
  jq -r '.items | (map(select(.kind == "ZendeskRequest") | "\(.metadata.namespace)/\(.status.id)")) as $requests
    | map(select(.kind != "ZendeskRequest") | select("\(.metadata.namespace)/\(.spec.request_id)" as $k | $requests | index($k) | not) | .metadata.namespace)
    | group_by(.) | .[] | "\(.[0]) \(length)"'
```
- **Supported: Kyverno 1.19 or later** with the cleanup controller (`policies.kyverno.io/v1beta1` `NamespacedDeletingPolicy`). Without the kind the install or update stops before it changes anything, with a message that names the missing kind and this setting. With `"0"` Kyverno is not needed.
- **After you switch a period on, check that the clean-up runs.** `LAST_RUN` moves with every run of `retention.schedule`; look again after the next one, and whenever you change the schedule or update Kyverno. If it doesn't move, read the log of Kyverno's cleanup controller, remove the cause, then restart the cleanup controller.

```sh
kubectl get namespaceddeletingpolicies.policies.kyverno.io -A -o custom-columns=NAMESPACE:.metadata.namespace,NAME:.metadata.name,LAST_RUN:.status.lastExecutionTime
```

- **Upgrading from 0.6.0 or earlier:** nothing to do. Every copy is kept, as before, until you write a period.

## Group and logging

| key | default | effect |
|---|---|---|
| `resourceGroup` | `zendesk.ogen.krateo.io` | Kubernetes API group the generated CRDs register under: `ZendeskRequest` at `<group>/v2` (oasgen-provider takes the version from the OAS `info.version`), `ZendeskRequestConfiguration` at `<group>/v1alpha1`. |

## Invariants

- **`zendesk.baseUrl` is scheme and host only.** The OAS paths already start with
  `/api/v2`, and `html_url` appends `/hc/requests/<id>`; a path or trailing slash fails
  rendering.
- **The "Krateo reference" field must be end-user visible and editable, and on the form.**
  Otherwise Zendesk silently discards the token and the request cannot be correlated.
- **A user with more than `listMaxPages` × 100 requests cannot be proven absent.** The walk
  reaches the cap before it ends and reports an error, so nothing new is filed for that
  user until the cap is raised.
- **`zendesk-organisations.resourceGroup` and `configurationVersion` must match
  zendesk-kog's** generated group and Configuration version.
