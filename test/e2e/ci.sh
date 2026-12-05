#!/usr/bin/env bash
# CI driver for the e2e suite on a kind cluster that already exists (current kubeconfig context).
# Sequence: oasgen-provider -> this chart (queue.fieldId set) -> fake Zendesk -> all cases but `cap`
# -> listMaxPages=2 + `cap` -> queue.fieldId=null proof. Every assertion exits non-zero.
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT=$PWD
NS=zk-e2e
OAS_VERSION=0.98.0
OCI=oci://ghcr.io/krateo-platformops/charts
export KC="${KUBECONFIG:-$HOME/.kube/config}"
export CTX="$(kubectl config current-context)"
export NS
fail() { echo "::error::$*"; exit 1; }
K() { kubectl "$@"; }

W=$(mktemp -d)
echo "== oasgen-provider $OAS_VERSION"
K create namespace krateo-system
K create namespace "$NS"
helm upgrade --install oasgen-crds "$OCI/oasgen-provider-crds" --version "$OAS_VERSION" -n krateo-system --wait --timeout 3m || fail "oasgen CRDs"
helm upgrade --install oasgen "$OCI/oasgen-provider" --version "$OAS_VERSION" -n krateo-system --wait --timeout 5m || fail "oasgen-provider"

K -n "$NS" create configmap fake-zendesk --from-file=fake_zendesk.py=test/e2e/fake_zendesk.py || fail "fake configmap"
K -n "$NS" apply -f test/e2e/fake.yaml || fail "fake apply"
K -n "$NS" create secret generic zendesk-request-token --from-literal=access_token=fake-token-for-fake-zendesk || fail "fake token"
K -n "$NS" rollout status deploy/fake-zendesk --timeout=180s || fail "fake zendesk not ready"

cp -R helm/zendesk-kog "$W/zk" && sed -i 's/CHART_VERSION/0.0.0-e2e/g' "$W/zk/Chart.yaml"
install() {
  helm upgrade --install zendesk-kog "$W/zk" -n krateo-system \
    --set restDefinitions.request.enabled=true \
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
wait_rdc || fail "request controller not rolled out"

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

# oasgen-provider refuses to drop an entry from additionalStatusFields once the CRD exists (append-only:
# "existing entries cannot be removed"), and an in-place upgrade from fieldId set to null removes `queue`
# from it. So the null render is proven on a fresh install: uninstall the release, wait for oasgen to drop
# the generated CRD, install with queue.fieldId=null.
echo "== null fieldId proof: fresh install with queue.fieldId=null"
K delete zendeskrequests.zendesk.ogen.krateo.io -A --all --wait=true --timeout=180s || true
helm uninstall zendesk-kog -n krateo-system --wait --timeout 3m || fail "helm uninstall"
for _ in $(seq 1 60); do K get crd zendeskrequests.zendesk.ogen.krateo.io >/dev/null 2>&1 || break; sleep 4; done
K get crd zendeskrequests.zendesk.ogen.krateo.io >/dev/null 2>&1 && fail "CRD still present after uninstall"
install --set restDefinitions.request.queue.fieldId=null || fail "helm install null fieldId"
wait_crd no || fail "CRD has queue with fieldId=null"
wait_rdc || fail "request controller not rolled out with fieldId=null"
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
echo "---- (a) kubectl apply --validate=strict (must be rejected)"
out=$(K apply --validate=strict -f "$W/cr-queue.yaml" 2>&1); ec=$?
echo "$out"; echo "exit=$ec"
{ [ $ec -ne 0 ] && echo "$out" | grep -q queue; } || { echo "::error::(a) strict client apply was not rejected for queue"; rc=1; }
echo "---- (a2) server-side apply, strict field validation (must be rejected)"
out=$(K apply --server-side --field-manager=probe --validate=strict -f "$W/cr-queue.yaml" 2>&1); ec=$?
echo "$out"; echo "exit=$ec"
{ [ $ec -ne 0 ] && echo "$out" | grep -q queue; } || { echo "::error::(a2) strict server-side apply was not rejected for queue"; rc=1; }
K -n "$NS" get zendeskrequests.zendesk.ogen.krateo.io null-queue >/dev/null 2>&1 && { echo "::error::CR exists after rejected strict applies"; rc=1; }
echo "---- (b) kubectl apply --validate=false (must succeed, queue pruned)"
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
echo "RC=$rc"
exit $rc
