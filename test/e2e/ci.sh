#!/usr/bin/env bash
# CI driver for the e2e suite on a kind cluster that already exists (current kubeconfig context).
# Sequence: oasgen-provider -> this chart (queue.fieldId set) -> fake Zendesk -> all cases but `cap`
# -> listMaxPages=2 + `cap` -> queue.fieldId=null proof. Every assertion exits non-zero.
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT=$PWD
NS=zk-e2e
# The version under test is the minimum the chart declares: a floor nobody has run is not a floor.
OAS_VERSION=$(sed -nE 's/^ *krateo\.io\/requires-oasgen-provider: *">= ([0-9]+\.[0-9]+\.[0-9]+)" *$/\1/p' helm/zendesk-kog/Chart.yaml)
OAS_VERSION=${E2E_OAS_VERSION:-$OAS_VERSION}   # another version, to prove the charts on it
OCI=oci://ghcr.io/krateo-platformops/charts
export KC="${KUBECONFIG:-$HOME/.kube/config}"
export CTX="$(kubectl config current-context)"
export NS
fail() { echo "::error::$*"; exit 1; }
[ -n "$OAS_VERSION" ] || fail "helm/zendesk-kog/Chart.yaml declares no krateo.io/requires-oasgen-provider (>= X.Y.Z)"
K() { kubectl "$@"; }

W=$(mktemp -d)
echo "== oasgen-provider $OAS_VERSION"
K create namespace krateo-system
K create namespace "$NS"
helm upgrade --install oasgen-crds "$OCI/oasgen-provider-crds" --version "$OAS_VERSION" -n krateo-system --wait --timeout 3m || fail "oasgen CRDs"
# The generated controllers resync on a fixed interval; set it explicitly so the 403 re-probe timing the
# forbidden-delete case asserts cannot drift with a default.
export RESYNC_SECONDS=120
echo "resync interval: ${RESYNC_SECONDS}s (rdc.env.REST_CONTROLLER_RESYNC_INTERVAL)"
helm upgrade --install oasgen "$OCI/oasgen-provider" --version "$OAS_VERSION" -n krateo-system \
  --set-string "rdc.env.REST_CONTROLLER_RESYNC_INTERVAL=${RESYNC_SECONDS}s" --wait --timeout 5m || fail "oasgen-provider"

K -n "$NS" create configmap fake-zendesk --from-file=fake_zendesk.py=test/e2e/fake_zendesk.py || fail "fake configmap"
K -n "$NS" apply -f test/e2e/fake.yaml || fail "fake apply"
K -n "$NS" create secret generic zendesk-request-token --from-literal=access_token=fake-token-for-fake-zendesk || fail "fake token"
K -n "$NS" rollout status deploy/fake-zendesk --timeout=180s || fail "fake zendesk not ready"

cp -R helm/zendesk-kog "$W/zk" && sed -i 's/CHART_VERSION/0.0.0-e2e/g' "$W/zk/Chart.yaml"
install() {
  helm upgrade --install zendesk-kog "$W/zk" -n krateo-system \
    --set restDefinitions.request.enabled=true \
    --set restDefinitions.conversation.enabled=true \
    --set restDefinitions.reply.enabled=true \
    --set restDefinitions.history.enabled=true \
    --set zendesk.baseUrl="http://fake-zendesk.$NS.svc.cluster.local:8080" \
    --set-string 'restDefinitions.request.subjectPrefix=[e2e] ' "$@"
}
crd_has_queue() {
  K get crd zendeskrequests.zendesk.ogen.krateo.io -o json 2>/dev/null | python3 -c '
import sys,json
d=json.load(sys.stdin)
v=d["spec"]["versions"][0]
print("yes" if "queue" in v["schema"]["openAPIV3Schema"]["properties"]["spec"]["properties"] else "no")' 2>/dev/null
}
wait_crd() {
  for _ in $(seq 1 90); do [ "$(crd_has_queue)" = "$1" ] && return 0; sleep 4; done
  echo "CRD never reached queue=$1"; return 1
}
# Every CRD of the group is served: its names are accepted and it is established. A CRD can exist and never be served.
crds_served() {
  for _ in $(seq 1 45); do
    K get crd -o json | python3 -c '
import sys, json
n, bad = 0, []
for d in json.load(sys.stdin)["items"]:
    if d["spec"]["group"] != "zendesk.ogen.krateo.io": continue
    n += 1
    c = {x["type"]: x for x in d.get("status", {}).get("conditions", [])}
    for t in ("NamesAccepted", "Established"):
        if c.get(t, {}).get("status") != "True": bad.append("%s %s=%s %s" % (d["metadata"]["name"], t, c.get(t, {}).get("status"), c.get(t, {}).get("message")))
print("\n".join(bad) or "%d CRDs of the group, all accepted and established" % n)
sys.exit(1 if bad or n < int(sys.argv[1]) else 0)' "$1" > "$W/crds.txt" && { cat "$W/crds.txt"; return 0; }
    sleep 4
  done
  cat "$W/crds.txt"; return 1
}
wait_rdc() {
  for _ in $(seq 1 90); do K -n krateo-system get deploy -o name 2>/dev/null | grep -qi zendeskrequest && break; sleep 4; done
  K -n krateo-system get deploy | grep -i zendesk
  for d in $(K -n krateo-system get deploy -o name | grep -i zendesk); do
    K -n krateo-system rollout status "$d" --timeout=240s || return 1
  done
}

echo "== install, queue.fieldId=31750999999001"
install --set restDefinitions.request.queue.fieldId=31750999999001 || fail "helm install"
wait_crd yes || fail "CRD has no queue with fieldId set"
for crd in zendeskrequestconversations zendeskrequestreplies zendeskrequesthistories zendeskrequestconversationconfigurations zendeskrequestreplyconfigurations zendeskrequesthistoryconfigurations; do
  for _ in $(seq 1 90); do K get crd "$crd.zendesk.ogen.krateo.io" >/dev/null 2>&1 && break; sleep 4; done
  K get crd "$crd.zendesk.ogen.krateo.io" >/dev/null 2>&1 || fail "CRD $crd was not generated"
done
crds_served 8 || fail "a CRD of the group is not served"
wait_rdc || fail "request controller not rolled out"

# the list kind is off unless asked for
if K get crd zendeskrequestoverviews.zendesk.ogen.krateo.io >/dev/null 2>&1 || [ -n "$(K -n krateo-system get restdefinitions.ogen.krateo.io -o name | grep -e '-list$')" ]; then
  fail "the list kind exists although restDefinitions.list.enabled was not set"
fi

# every case but cap, derived from cases.py itself so a new case is never silently skipped
NAMES=$(python3 -I - <<PY
import re
src = open("$ROOT/test/e2e/cases.py").read()
import runpy, os
os.environ.setdefault("KC", "x"); os.environ.setdefault("CTX", "x"); os.environ.setdefault("NS", "x")
m = runpy.run_path("$ROOT/test/e2e/cases.py", run_name="not_main")
print(" ".join(n for n in list(m["CASES"]) + list(m["SPECIAL"]) if n != "cap"))
PY
)
[ -n "$NAMES" ] || fail "no case names"
echo "== e2e cases: $NAMES"
rc=0
python3 -I test/e2e/cases.py $NAMES || { echo "::error::main cases failed"; rc=1; }

echo "== cap case, listMaxPages=2"
install --set restDefinitions.request.queue.fieldId=31750999999001 --set restDefinitions.request.listMaxPages=2 || fail "helm upgrade listMaxPages"
sleep 20; wait_rdc || fail "controller not rolled out after listMaxPages"
python3 -I test/e2e/cases.py cap || { echo "::error::cap case failed"; rc=1; }

echo "== list case, restDefinitions.list.enabled"
list_install() {
  install --set restDefinitions.request.queue.fieldId=31750999999001 --set restDefinitions.list.enabled=true "$@" || fail "helm upgrade list"
  for crd in zendeskrequestoverviews zendeskrequestoverviewconfigurations; do
    for _ in $(seq 1 90); do K get crd "$crd.zendesk.ogen.krateo.io" >/dev/null 2>&1 && break; sleep 4; done
    K get crd "$crd.zendesk.ogen.krateo.io" >/dev/null 2>&1 || fail "CRD $crd was not generated"
  done
  crds_served 10 || fail "a CRD of the group is not served, with the list kind"
  wait_rdc || fail "controllers not rolled out with the list kind"
}
list_install
# the second chart, as an organisation is set up: it makes the Configuration, the list object and its Role
K create namespace zk-list || fail "namespace zk-list"
K -n zk-list create secret generic zendesk-request-token --from-literal=access_token=fake-token-for-fake-zendesk || fail "fake token, zk-list"
cp -R helm/zendesk-organisations "$W/zo" && sed -i 's/CHART_VERSION/0.0.0-e2e/g' "$W/zo/Chart.yaml"
cat > "$W/organisations.yaml" <<YAML
retention: {afterClosed: "0"}   # its policies need Kyverno, which this cluster has not
organisations:
  - name: example
    namespace: zk-list
    tokenSecretRef: {name: zendesk-request-token}
    requesterGroups: [desk-people]
    list: true
    organizationId: 7001
    displayName: Example
    listReaderGroups: [desk-admins]
YAML
helm upgrade --install zendesk-organisations "$W/zo" -n krateo-system -f "$W/organisations.yaml" || fail "helm install zendesk-organisations"
python3 -I test/e2e/cases.py list || { echo "::error::list case failed"; rc=1; }

# LIST_PAGES_OAS=X.Y.Z (1.25.0 or later): also read every page, on that oasgen-provider. Not part of the default run,
# which stays on the version the chart declares.
if [ -n "${LIST_PAGES_OAS:-}" ]; then
  echo "== list-pages case, oasgen-provider $LIST_PAGES_OAS"
  helm upgrade --install oasgen-crds "$OCI/oasgen-provider-crds" --version "$LIST_PAGES_OAS" -n krateo-system --wait --timeout 3m || fail "oasgen CRDs $LIST_PAGES_OAS"
  helm upgrade --install oasgen "$OCI/oasgen-provider" --version "$LIST_PAGES_OAS" -n krateo-system \
    --set-string "rdc.env.REST_CONTROLLER_RESYNC_INTERVAL=${RESYNC_SECONDS}s" --wait --timeout 5m || fail "oasgen-provider $LIST_PAGES_OAS"
  list_install --set restDefinitions.list.paginate=true --set restDefinitions.list.maxPages=4
  python3 -I test/e2e/cases.py list-pages || { echo "::error::list-pages case failed"; rc=1; }
fi
helm uninstall zendesk-organisations -n krateo-system --wait --timeout 3m || fail "helm uninstall zendesk-organisations"
[ -z "$(K get zendeskrequestoverviews.zendesk.ogen.krateo.io -A -o name)" ] || fail "a list object is left after the uninstall"

crd_status_has_queue() {
  K get crd zendeskrequests.zendesk.ogen.krateo.io -o json | python3 -c '
import sys,json
d=json.load(sys.stdin)
v=d["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]
print("yes" if "queue" in (v.get("status",{}).get("properties",{})) else "no")'
}
# The queue.fieldId=null assertions, run twice: after an in-place upgrade and on a fresh install.
null_proof() {
  [ "$(crd_status_has_queue)" = yes ] || { echo "::error::[$1] status.queue is not declared on the CRD"; rc=1; }
  cat > "$W/cr-queue.yaml" <<YAML
  apiVersion: zendesk.ogen.krateo.io/v2
  kind: ZendeskRequest
  metadata: {name: null-queue, namespace: $NS, annotations: {krateo.io/deletion-policy: orphan}}
  spec:
    configurationRef: {name: e2e, namespace: $NS}
    subject: null fieldId probe
    description: spec.queue set while queue.fieldId is null
    queue: openstack-support
YAML
  echo "---- [$1] (a) kubectl apply --validate=strict (must be rejected)"
  out=$(K apply --validate=strict -f "$W/cr-queue.yaml" 2>&1); ec=$?
  echo "$out"; echo "exit=$ec"
  { [ $ec -ne 0 ] && echo "$out" | grep -q queue; } || { echo "::error::(a) strict client apply was not rejected for queue"; rc=1; }
  echo "---- [$1] (a2) server-side apply, strict field validation (must be rejected)"
  out=$(K apply --server-side --field-manager=probe --validate=strict -f "$W/cr-queue.yaml" 2>&1); ec=$?
  echo "$out"; echo "exit=$ec"
  { [ $ec -ne 0 ] && echo "$out" | grep -q queue; } || { echo "::error::(a2) strict server-side apply was not rejected for queue"; rc=1; }
  K -n "$NS" get zendeskrequests.zendesk.ogen.krateo.io null-queue >/dev/null 2>&1 && { echo "::error::CR exists after rejected strict applies"; rc=1; }
  echo "---- [$1] (b) kubectl apply --validate=false (must succeed, queue pruned)"
  out=$(K apply --validate=false -f "$W/cr-queue.yaml" 2>&1); ec=$?
  echo "$out"; echo "exit=$ec"
  [ $ec -eq 0 ] || { echo "::error::(b) non-strict apply failed"; rc=1; }
  echo "stored spec:"
  K -n "$NS" get zendeskrequests.zendesk.ogen.krateo.io null-queue -o jsonpath='{.spec}'; echo
  python3 -I - "$(K -n "$NS" get zendeskrequests.zendesk.ogen.krateo.io null-queue -o json)" <<'PY' || { echo "::error::(b) stored spec check failed"; rc=1; }
import sys, json
spec = json.loads(sys.argv[1])["spec"]
print("queue in stored spec:", "queue" in spec)
sys.exit(1 if "queue" in spec else 0)
PY
  K -n "$NS" delete zendeskrequests.zendesk.ogen.krateo.io null-queue --wait=false
}

echo "== null fieldId: IN-PLACE upgrade from fieldId set to null (must succeed)"
install --set restDefinitions.request.queue.fieldId=null || fail "in-place helm upgrade to null fieldId was refused"
wait_crd no || fail "CRD still has spec.queue after the in-place upgrade to null"
wait_rdc || fail "request controller not rolled out after the in-place upgrade to null"
null_proof upgrade

echo "== null fieldId: fresh install"
K delete zendeskrequests.zendesk.ogen.krateo.io -A --all --wait=true --timeout=180s || true
K delete zendeskrequestconversations.zendesk.ogen.krateo.io,zendeskrequestreplies.zendesk.ogen.krateo.io,zendeskrequesthistories.zendesk.ogen.krateo.io -A --all --wait=true --timeout=180s || true
helm uninstall zendesk-kog -n krateo-system --wait --timeout 3m || fail "helm uninstall"
for _ in $(seq 1 60); do K get crd zendeskrequests.zendesk.ogen.krateo.io >/dev/null 2>&1 || break; sleep 4; done
K get crd zendeskrequests.zendesk.ogen.krateo.io >/dev/null 2>&1 && fail "CRD still present after uninstall"
install --set restDefinitions.request.queue.fieldId=null || fail "helm install null fieldId"
wait_crd no || fail "CRD has queue with fieldId=null"
wait_rdc || fail "request controller not rolled out with fieldId=null"
null_proof fresh
echo "RC=$rc"
exit $rc
