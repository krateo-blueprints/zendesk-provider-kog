#!/usr/bin/env bash
# The retention Role, RoleBinding and policies must be UPDATED IN PLACE by a helm upgrade, never deleted and created again:
# Kyverno's cleanup controller drops a policy for good after ten quick failures (a refused delete), and only a policy change
# or a restart of the controller brings it back (kyverno v1.19.2, pkg/controllers/deleting/controller.go and pkg/utils/controller/run.go),
# so a gap in the right, however short, can end retention silently. This compares the object uids over an upgrade.
# Needs: a cluster with Kyverno (the policies.kyverno.io CRDs), kubectl, helm; run on a disposable machine, not on a laptop.
#   usage: retention_uid_upgrade.sh <path to helm/zendesk-organisations> <namespace of the organisation> <cleanup controller service account> [kyverno namespace]
set -euo pipefail
CHART=${1:?chart}; NS=${2:?namespace}; SA=${3:?cleanup service account}; KNS=${4:-kyverno}
REL=ret-uid-test
vals() { cat <<Y
retention: {afterClosed: $1, schedule: "* * * * *", cleanupController: {serviceAccount: $SA, namespace: $KNS}}
organisations:
- {name: uidtest, namespace: $NS, tokenSecretRef: {name: t}, history: $2, conversation: false, reply: false, requesterGroups: [uid-users]}
Y
}
uids() {
  { kubectl -n "$NS" get role zendesk-retention-uidtest -o jsonpath='role {.metadata.uid}{"\n"}'
    kubectl -n "$NS" get rolebinding zendesk-retention-uidtest -o jsonpath='rolebinding {.metadata.uid}{"\n"}'
    kubectl -n "$NS" get ndpol zendesk-retention-uidtest-request -o jsonpath='policy-request {.metadata.uid}{"\n"}'
    kubectl -n "$NS" get ndpol zendesk-retention-uidtest-history -o jsonpath='policy-history {.metadata.uid}{"\n"}' 2>/dev/null || true; } | sort
}
kubectl get ns "$NS" >/dev/null 2>&1 || kubectl create ns "$NS"
vals 1h true > /tmp/uid-v1.yaml; vals 2h true > /tmp/uid-v2.yaml; vals 3h false > /tmp/uid-v3.yaml
helm upgrade --install "$REL" "$CHART" -n "$NS" -f /tmp/uid-v1.yaml --wait
before=$(uids); echo "$before"
rc=0
for f in v2 v3; do          # v2: another period; v3: another period and the history policy removed (its Role rule changes)
  helm upgrade "$REL" "$CHART" -n "$NS" -f /tmp/uid-$f.yaml --wait
  after=$(uids)
  # the history policy is allowed to disappear in v3; the others must keep their uid
  if [ "$f" = v3 ]; then before_cmp=$(echo "$before" | grep -v policy-history); after_cmp=$after; else before_cmp=$before; after_cmp=$after; fi
  if [ "$before_cmp" = "$after_cmp" ]; then echo "PASS: uids unchanged after upgrade $f"; else echo "FAIL: an object was deleted and created again in upgrade $f"; diff <(echo "$before_cmp") <(echo "$after_cmp") || true; rc=1; fi
done
helm uninstall "$REL" -n "$NS" >/dev/null
exit $rc
