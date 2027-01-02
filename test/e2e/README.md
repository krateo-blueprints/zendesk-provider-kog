# ZendeskRequest end-to-end, against a fake Zendesk

`fake_zendesk.py` stands in for Zendesk's Requests API, `/api/v2/requests`. It serves cursor
pagination, as Zendesk does when `page[size]` is sent, and offset pagination otherwise. It
keeps a log of every call. Its knobs are documented at the top of the file. `cases.py` drives
one ZendeskRequest per case against it and reads the call log, so every POST and page count
is measured, not derived.

Run it on a disposable cluster only, never on a shared one.

```sh
NS=zk-e2e
kubectl create namespace $NS
kubectl -n $NS create configmap fake-zendesk --from-file=fake_zendesk.py=test/e2e/fake_zendesk.py
kubectl -n $NS apply -f test/e2e/fake.yaml
# oasgen-provider (and its CRDs) at the version under test, then this chart. Its Chart.yaml
# carries the CHART_VERSION placeholder, so install a stamped copy:
tmp=$(mktemp -d) && cp -R helm/zendesk-kog "$tmp/zk" && sed -i.bak 's/CHART_VERSION/0.0.0-e2e/g' "$tmp/zk/Chart.yaml"
helm upgrade --install zendesk-kog "$tmp/zk" -n krateo-system \
  --set restDefinitions.request.enabled=true \
  --set restDefinitions.request.queue.fieldId=90000000000003 \
  --set restDefinitions.request.category.fieldId=90000000000004 \
  --set restDefinitions.request.subcategory.fieldId=90000000000005 \
  --set zendesk.baseUrl=http://fake-zendesk.$NS.svc.cluster.local:8080 \
  --set-string 'restDefinitions.request.subjectPrefix=[e2e] '
# A fake bearer for the fake server (not a credential of any real service):
kubectl -n $NS create secret generic zendesk-request-token --from-literal=access_token=fake-token-for-fake-zendesk

KC=<kubeconfig file> CTX=<context> NS=$NS python3 -I test/e2e/cases.py all
```

Each case prints one JSON line with its `checks` and `pass`, and the run exits non-zero if
any case fails.

Like Zendesk, the fake answers **415** to a `GET /api/v2/requests` whose `Accept` header is missing,
empty or names no JSON type, before it checks the token (measured on a Zendesk instance; see the top
of `fake_zendesk.py`). So every case fails against a controller that sends no `Accept`, which is the
point: without this the suite passed while production refused every lookup. The call log records the
`Accept` each request carried.

| Case | Fake | Expected |
|---|---|---|
| `p1-found`, `p2-found` | the reference on page 1 / page 2 | Ready, 0 POSTs, 1 / 2 pages walked |
| `absent-final-*` | not found; the last page ends `absent` / `null` / `present` | Ready, 1 POST, 3 pages |
| `contradiction` | page 2 contradicts page 1 | not Ready, 0 POSTs |
| `cap` | more pages than `listMaxPages` (install with `listMaxPages=2`) | not Ready, 0 POSTs |
| `lost-response` | the POST is filed, then answered 500 | **exactly 1 POST**, still 1 after `LOST_HOLD` s (default 120), Ready=False `CreateOutcomeUnknown` |
| `lost-connection` | the POST is filed, then the connection closes with no response | the same as `lost-response`, reached through a transport error |
| `queue` | two CRs, one with `spec.queue: openstack-support`, one without (the chart installed with `queue.fieldId=90000000000003`, the id `cases.py` expects) | both Ready; exactly 2 POSTs; the first carries `{id: 90000000000003, value: openstack-support}` in `custom_fields`, the second has no such entry; `status.queue` reads back `openstack-support` for the first and is absent for the second |
| `category` | four CRs: queue, category and subcategory; a category alone; none; a category the dropdown does not have (the chart installed with `category.fieldId=90000000000004`, `subcategory.fieldId=90000000000005`) | the first three Ready, each filed once with exactly the values it has, checked in the stored ticket (`status` does not show category and subcategory); the fourth is refused (422), not Ready and **not stored** |
| `conversation` | a thread of 3 public comments and 1 private, request 1000 (chart installed with `restDefinitions.conversation.enabled`) | a `ZendeskRequestConversation` Ready; `status.comments` holds the 3 public comments, oldest first, with roles `requester` / `other` / `requester`; every call a GET with `page[size]=100` and `sort=-created_at`; only the end-user bearer; the CRD plurals are `zendeskrequestconversations` and `zendeskrequestreplies` |
| `reply` | request 1000 (chart installed with `restDefinitions.reply.enabled`) | a `ZendeskRequestReply` with `solved: true` Ready; **exactly one** PUT whose body is `{"request": {"comment": {"body": ...}, "solved": true}}` and nothing else, the comment text ending in `[krateo-ref: <reference>]`; one comment stored; still one PUT a full resync after Ready; only the end-user bearer; no POST |
| `same-reference` | two organisations with two logins file a request with the same reference | each gets, and reads, only its own ticket; control: a third organisation with the first one's login gets the first one's ticket |
| `reply-lost` | the PUT is stored, then answered 500 | **exactly 1 PUT and 1 comment** after `LOST_HOLD` s; Ready=True (found by its reference) or Ready=False `CreateOutcomeUnknown`; the outcome is printed |
| `refused` | 422, and nothing stored | not Ready, at least one POST (retrying a true refusal is right), and **no copy of the request stored** |
| `unauthorized` | 401 (an expired token), and nothing stored | as `refused`; also records which branch a 401 takes |
| `forbidden` | 403 with no rate-limit headers, and nothing stored | as `refused`; records the AuthorizationDenied branch (oasgen-provider #783) |
| `revoked-on-post` | the token Secret holds a revoked token; the fake 401s it on POST only; after 90 s the Secret is rotated back | retried while revoked (>= 2 rejected POSTs), never `CreateOutcomeUnknown`, nothing stored; after the rotation: Ready, exactly 1 copy, 1 accepted POST; then deletes under the **default** policy |
| `revoked-on-all` | the same, with the token rejected on every call (what an expired token looks like) | as above, except the lookup fails first, so no POST is sent while revoked |
| `revoked-delete` | the token stays revoked; the CR is deleted after 90 s | the delete completes under the default policy (no orphan), and nothing is stored |
| `forbidden-delete` | 403 with no rate-limit headers, default deletion policy | `AuthorizationDenied`; exactly 1 POST before the first resync boundary, then one re-probe POST per controller resync tick (start + n x `REST_CONTROLLER_RESYNC_INTERVAL`), never in between (a credential rotation clears a 403 at the next resync); nothing stored; the CR deletes. Needs `RESYNC_SECONDS` in the environment, equal to the interval the install set (`rdc.env.REST_CONTROLLER_RESYNC_INTERVAL` on oasgen-provider; CI uses 120 s) |
| `list` (needs `restDefinitions.list.enabled` and `zendesk-organisations`; not in `all`) | an organisation's list, one page: 3, 250 and 0 requests, an answer without `count`, no answer, 401, 403, 429, 500, an error body, two organisations in one answer, another organisation's number | the 100 that changed last, `total` 250, `truncated`; unchanged over a read; every bad answer leaves the previous list and a CR that is not Ready; only the reader groups read it, nobody writes; only GET; no subject in events or logs, no address anywhere. `ci.sh` also checks that the kind does not exist while the flag is off |

`support_rules.py <zendesk-organisations-crd chart> <zendesk-organisations chart> <example>` (run by `ci.sh` after the list case)
checks the kinds `SupportRules` and `SupportQueues`: what they refuse and in which words, who may change which object, that a
queue outside the organisation's list is refused, that an owner reads the own blueprint's record and no other, and that an
update, the way back to 0.7.0 and a removed entry keep what the owner wrote.

The token cases rotate the `zendesk-request-token` Secret between two fake values, so they also
prove the controller picks up a rotated token. They always restore the original value.

A `lost-response` or `lost-connection` CR that stays at `CreateOutcomeUnknown` is the expected
outcome, not a failure. ZendeskRequest is correlation-only, with no `get` and no `findby`, so the
controller cannot prove the request exists, and it does not try again (oasgen-provider #740/#747,
0.76.0+).

**Recovery.** Clear the `krateo.io/external-create-pending` annotation only after confirming that
Zendesk holds a request carrying the CR's `krateo_reference`. The next reconcile's correlation walk
then finds the reference and adopts the request: it exists, so nothing is POSTed. Two conditions
make that safe:
- **The reference identifies the request exactly.** It is a value Krateo generated and Zendesk
  echoes back. For a kind addressed by a findby on non-unique fields, clearing the annotation can
  create a duplicate; github-provider-kog measured that on an Issue. Do not apply this recovery
  to such kinds.
- **The walk must reach the request's page.** That needs `page[size]` sent on every page
  (oasgen-provider #719). Without it Zendesk answers in offset mode, the walk sees only page one,
  and a request beyond it is not found, so the next pass POSTs again.

The `conversation`, `reply` and `reply-lost` cases use the chart installed with both optional kinds
enabled (`ci.sh` does). The fake also serves `GET /api/v2/requests/{id}/comments` (public comments only,
cursor and offset modes, `sort=-created_at`) and `PUT /api/v2/requests/{id}`, and records the PUT body and
the request headers, so the allowlist and the credential are asserted from what reached the server.
`test/contract/test_comments_reply.py` runs the same declarations against the fake with no cluster.

`FORCE_CURSOR=1` sets the fake's test-only deviation, cursor mode without `page[size]`. It
measures the walk on a release that cannot send `page[size]`, and says nothing about real
Zendesk.

## The lost-create probe

`probe_lost.py [lose|drop] [seconds]` runs one lost create on its own and records, every 10 s,
the POSTs the fake received next to the CR's Ready reason and its `krateo.io/*` create markers.
At the end it groups the controller's log entries for that CR by `queuedAt`, so a fresh Create
pass is told apart from a retry inside one pass. A create resumed after an ambiguous observe
(oasgen-provider #777) then shows as its own `queuedAt` group, not as a failed fire-once fix.
Expected on a fixed release: 1 POST, then `CreateOutcomeUnknown`, and `external-create-failed`
never equal to `external-create-pending`.

```sh
KC=<kubeconfig file> CTX=<context> NS=$NS python3 -I test/e2e/probe_lost.py lose 180
```
