#!/usr/bin/env python3
"""One lost-create probe, with the controller's own view beside the vendor's. Fake values only.

Usage: probe_lost.py [lose|drop] [seconds]   (env: KC kubeconfig, CTX context, NS fake namespace;
                                              RDC_NS/RDC_DEPLOY: the ZendeskRequest controller,
                                              default krateo-system/zendesk-kog-request-controller)
Resets the fake with 20 requests and a lost POST response (lose: stored, then 500; drop: stored,
then the connection closes), applies one ZendeskRequest, and every 10 s records:
  - the POSTs the fake received (the vendor's count);
  - Ready's reason and every krateo.io/* annotation on the CR (the runtime's create markers).
At the end it reads the controller's log for that CR and groups its handler entries by op= and
queuedAt, so a fresh Create pass (one queuedAt) is told apart from a retry inside one pass.
Prints one JSON object. Expected on a fixed release: 1 POST, then CreateOutcomeUnknown, and
external-create-failed never equal to external-create-pending.
"""
import collections, json, os, subprocess, sys, time, urllib.request as U

KC, CTX, NS = os.environ["KC"], os.environ["CTX"], os.environ["NS"]
RDC_NS = os.environ.get("RDC_NS", "krateo-system")
RDC = os.environ.get("RDC_DEPLOY", "zendesk-kog-request-controller")
MODE = sys.argv[1] if len(sys.argv) > 1 else "lose"
SECS = int(sys.argv[2]) if len(sys.argv) > 2 else 180
PORT, GROUP, NAME = 18083, "zendesk.ogen.krateo.io", "probe-lost-" + MODE


def k(*a, inp=None, check=True):
    r = subprocess.run(["kubectl", "--kubeconfig", KC, "--context", CTX, *a], input=inp, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(f"kubectl {' '.join(a)}: {r.stderr.strip()}")
    return r.stdout


def admin(method, path, body=None):
    req = U.Request(f"http://127.0.0.1:{PORT}{path}", method=method, headers={"Content-Type": "application/json"},
                    data=json.dumps(body).encode() if body is not None else None)
    with U.urlopen(req, timeout=10) as r:
        return json.load(r)


def main():
    pf = subprocess.Popen(["kubectl", "--kubeconfig", KC, "--context", CTX, "-n", NS, "port-forward", "svc/fake-zendesk",
                           f"{PORT}:8080"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                admin("GET", "/healthz"); break
            except Exception:
                time.sleep(0.5)
        k("-n", NS, "delete", f"zendeskrequests.{GROUP}", NAME, "--ignore-not-found", "--wait=true", check=False)
        cfg = {"fill": 20, "lose_post_response": 500} if MODE == "lose" else {"fill": 20, "drop_post_connection": True}
        admin("POST", "/_admin/reset", cfg)
        start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        k("apply", "-f", "-", inp=json.dumps({
            "apiVersion": f"{GROUP}/v2", "kind": "ZendeskRequest", "metadata": {"name": NAME, "namespace": NS,
                                                                                           "annotations": {"krateo.io/deletion-policy": "orphan"}},
            "spec": {"configurationRef": {"name": "e2e", "namespace": NS}, "subject": f"e2e {NAME}",
                     "description": f"probe of a lost create response ({MODE})", "krateo_reference": "tok-" + NAME}}))
        timeline = []
        for t in range(10, SECS + 1, 10):
            time.sleep(10)
            posts = sum(1 for e in admin("GET", "/_admin/log") if e["method"] == "POST")
            o = json.loads(k("-n", NS, "get", f"zendeskrequests.{GROUP}", NAME, "-o", "json"))
            ann = {a.split("/")[-1]: v for a, v in (o["metadata"].get("annotations") or {}).items() if a.startswith("krateo.io/")}
            ready = {c["type"]: c.get("reason") for c in (o.get("status") or {}).get("conditions", [])}.get("Ready")
            timeline.append({"t": t, "posts": posts, "ready": ready, "markers": ann})
        log = k("-n", RDC_NS, "logs", f"deploy/{RDC}", f"--since-time={start}", check=False)
        passes = collections.defaultdict(collections.Counter)
        for line in log.splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("name") != NAME:
                continue
            passes[d.get("queuedAt", "-")][f'{d.get("op") or d.get("event") or "-"}:{d.get("msg", "")}'] += 1
        last = timeline[-1]
        m = last["markers"]
        result = {
            "mode": MODE, "posts": last["posts"], "ready": last["ready"],
            "failed_equals_pending": bool(m.get("external-create-failed")) and m.get("external-create-failed") == m.get("external-create-pending"),
            "passes": {q: dict(c) for q, c in sorted(passes.items())},
            "timeline": timeline,
        }
        result["pass"] = result["posts"] == 1 and result["ready"] == "CreateOutcomeUnknown" and not result["failed_equals_pending"]
        print(json.dumps(result, indent=1))
        return 0 if result["pass"] else 1
    finally:
        pf.terminate()


if __name__ == "__main__":
    sys.exit(main())
