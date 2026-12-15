#!/usr/bin/env bash
# Live proof of the ZendeskRequestHistory scope check on a kind cluster that already exists (current
# kubeconfig context): oasgen-provider (delegation env) + authn + snowplow + the fake Zendesk + this chart
# with restDefinitions.history.enabled, then `cases.py history`. Throwaway keys only. Every assertion
# exits non-zero.
set -uo pipefail
cd "$(dirname "$0")/../.."
NS=zk-e2e
NS_B=zk-e2e-b
OAS_VERSION=0.98.0
AUTHN_VERSION=0.67.0
SNOWPLOW_VERSION=1.12.93
OCI=oci://ghcr.io/krateo-platformops/charts
export KC="${KUBECONFIG:-$HOME/.kube/config}"
export CTX="$(kubectl config current-context)"
export NS NS_B
fail() { echo "::error::$*"; exit 1; }
K() { kubectl "$@"; }
W=$(mktemp -d)

K create namespace krateo-system; K create namespace "$NS"; K create namespace "$NS_B"
helm upgrade --install oasgen-crds "$OCI/oasgen-provider-crds" --version "$OAS_VERSION" -n krateo-system --wait --timeout 3m || fail "oasgen CRDs"
helm upgrade --install oasgen "$OCI/oasgen-provider" --version "$OAS_VERSION" -n krateo-system \
  -f test/e2e/oasgen-delegation-values.yaml --wait --timeout 5m || fail "oasgen-provider"

echo "== authn $AUTHN_VERSION + snowplow $SNOWPLOW_VERSION"
openssl genrsa -out "$W/private.pem" 2048 2>/dev/null || fail "key"
K -n krateo-system create secret generic authn-jwt-signing-key --from-file=private.pem="$W/private.pem" || fail "jwt key"
helm upgrade --install authn-crds "$OCI/authn-crds" --version "$AUTHN_VERSION" -n krateo-system --wait --timeout 3m || fail "authn CRDs"
helm upgrade --install authn "$OCI/authn" --version "$AUTHN_VERSION" -n krateo-system --wait --timeout 6m || fail "authn"
helm upgrade --install snowplow-crds "$OCI/snowplow-crds" --version "$SNOWPLOW_VERSION" -n krateo-system --wait --timeout 3m || fail "snowplow CRDs"
helm upgrade --install snowplow "$OCI/snowplow" --version "$SNOWPLOW_VERSION" -n krateo-system \
  --set service.type=ClusterIP --set resources.limits.cpu=1 --set resources.limits.memory=1Gi \
  --set resources.requests.cpu=100m --set resources.requests.memory=256Mi \
  --set-string env.OTEL_ENABLED=false --set-string env.LOG_LEVEL=info \
  --set jwt.jwksUrl=http://authn.krateo-system.svc.cluster.local:8082/.well-known/jwks.json \
  --wait --timeout 8m || fail "snowplow"

echo "== fake Zendesk, tokens"
K -n "$NS" create configmap fake-zendesk --from-file=fake_zendesk.py=test/e2e/fake_zendesk.py || fail "fake configmap"
K -n "$NS" apply -f test/e2e/fake.yaml || fail "fake apply"
K -n "$NS" create secret generic zendesk-request-token --from-literal=access_token=fake-token-for-fake-zendesk || fail "end-user token"
# The agent credential lives ONLY in this Endpoint Secret (what the RESTAction's endpointRef names).
K -n krateo-system create secret generic zendesk-agent \
  --from-literal=server-url="http://fake-zendesk.$NS.svc.cluster.local:8080" --from-literal=token=fake-agent-token || fail "agent endpoint"
K -n "$NS" rollout status deploy/fake-zendesk --timeout=180s || fail "fake zendesk not ready"

echo "== zendesk-kog with request + history"
cp -R helm/zendesk-kog "$W/zk" && sed -i 's/CHART_VERSION/0.0.0-e2e/g' "$W/zk/Chart.yaml"
helm upgrade --install zendesk-kog "$W/zk" -n krateo-system \
  --set restDefinitions.request.enabled=true --set restDefinitions.history.enabled=true \
  --set restDefinitions.history.controllerGroup=zendesk-history-controller --set restDefinitions.history.endpointRef.name=zendesk-agent --set restDefinitions.history.endpointRef.namespace=krateo-system \
  --set zendesk.baseUrl="http://fake-zendesk.$NS.svc.cluster.local:8080" || fail "helm install"
for _ in $(seq 1 90); do K -n krateo-system get deploy -o name 2>/dev/null | grep -qi zendeskrequesthistory && break; sleep 4; done
for d in $(K -n krateo-system get deploy -o name | grep -i zendesk); do K -n krateo-system rollout status "$d" --timeout=240s || fail "$d not rolled out"; done

echo "== the history controller's identity: authn mapping (RBAC comes from the chart)"
SA=$(kubectl -n krateo-system get deploy zendesk-kog-history-controller -o jsonpath='{.spec.template.spec.serviceAccountName}')
[ -n "$SA" ] || fail "no history controller ServiceAccount"
cat <<YAML | K apply -f - || fail "identity"
apiVersion: serviceaccount.authn.krateo.io/v1alpha1
kind: ServiceAccount
metadata: {name: zendesk-history-controller, namespace: krateo-system}
spec:
  serviceAccountRef: {namespace: krateo-system, name: "$SA"}
  groups: [zendesk-history-controller]
  displayName: ZendeskRequestHistory controller
YAML

echo "== history case"
python3 -I test/e2e/cases.py history || fail "history case failed"
echo "history e2e passed"
