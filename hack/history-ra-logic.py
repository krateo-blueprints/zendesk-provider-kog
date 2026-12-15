#!/usr/bin/env python3
"""Deterministic logic-level proof of the ZendeskRequestHistory scope check. No cluster.

Renders the chart's RESTAction (helm template), takes its jq programs verbatim and runs them with the jq
binary against fixtures that stand for what snowplow's resolve dict holds at each step. It proves the
decisions the RESTAction makes, not snowplow's transport (the live e2e proves that):
  - the request path names the ZendeskRequest in the history resource's OWN namespace, built only from
    DNS-1123 characters of spec.requestRef (a "/", "?" or ".." cannot reach another path);
  - when that request does not exist (another namespace's request, a raw ticket id, a typo) the iterator of
    the first audits step is EMPTY, so the audit endpoint is never called (zero audit calls);
  - when it exists, exactly one audit call is made, for the id read from ITS status;
  - paging continues only while has_more with a cursor, and the result carries only at/from/to;
  - the audit filter drops authors, comment bodies and emails.
Usage: hack/history-ra-logic.py <rendered-restaction.yaml | ->   (default: renders the chart itself)
"""
import json, re, subprocess, sys, tempfile, shutil, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def render():
    tmp = tempfile.mkdtemp()
    try:
        d = os.path.join(tmp, "zendesk-kog")
        shutil.copytree(os.path.join(ROOT, "helm/zendesk-kog"), d)
        c = open(os.path.join(d, "Chart.yaml")).read().replace("CHART_VERSION", "0.0.0")
        open(os.path.join(d, "Chart.yaml"), "w").write(c)
        out = subprocess.run(["helm", "template", "zk", d, "--set", "zendesk.baseUrl=https://krateo.zendesk.com",
                              "--set", "restDefinitions.history.enabled=true",
                              "--set", "restDefinitions.history.endpointRef.name=zendesk-agent",
                              "--set", "restDefinitions.history.endpointRef.namespace=krateo-system",
                              "-s", "templates/rd-history.yaml"], capture_output=True, text=True, check=True).stdout
        return out
    finally:
        shutil.rmtree(tmp)


def ra_from(text):
    docs = [x for x in re.split(r"^---\s*$", text, flags=re.M) if "kind: RESTAction" in x]
    assert len(docs) == 1, "expected one RESTAction"
    return subprocess.run(["python3", "-I", "-c", "import sys,json,yaml;print(json.dumps(yaml.safe_load(sys.stdin)))"],
                          input=docs[0], capture_output=True, text=True, check=True).stdout


def jq(prog, data, *args):
    r = subprocess.run(["jq", "-c", *args, prog], input=json.dumps(data), capture_output=True, text=True)
    assert r.returncode == 0, f"jq failed: {r.stderr}\n{prog}"
    return [json.loads(l) for l in r.stdout.splitlines() if l.strip()]


def inner(expr):
    m = re.fullmatch(r"\s*\$\{(.*)\}\s*", expr, flags=re.S)
    return m.group(1) if m else expr


def main():
    text = open(sys.argv[1]).read() if len(sys.argv) > 1 and sys.argv[1] != "-" else render()
    ra = json.loads(ra_from(text))
    api = {a["name"]: a for a in ra["spec"]["api"]}
    fails = []

    def check(name, cond, detail=""):
        print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            fails.append(name)

    # --- the request path -------------------------------------------------------------------------
    path = inner(api["request"]["path"])
    def req_path(ns, ref):
        return jq(path, {"namespace": ns, "spec": {"requestRef": ref}})[0]
    check("request path is the history resource's own namespace + the named ZendeskRequest",
          req_path("tenant-a", "my-request") == "/apis/zendesk.ogen.krateo.io/v2/namespaces/tenant-a/zendeskrequests/my-request")
    for evil in ["../../../secrets/x", "a/b", "a?b=c", "x#y", "name/../../../api/v1/secrets", "%2e%2e", "A_B"]:
        p = req_path("tenant-a", evil)
        tail = p.split("/zendeskrequests/", 1)[1]
        check(f"requestRef {evil!r} cannot leave the request path", p.startswith("/apis/zendesk.ogen.krateo.io/v2/namespaces/tenant-a/zendeskrequests/")
              and not re.search(r"[/?#%_A-Z]", tail), p)
    check("a namespace extra cannot add a path segment", req_path("tenant-a/../kube-system", "r").startswith(
          "/apis/zendesk.ogen.krateo.io/v2/namespaces/tenant-a..kube-system/zendeskrequests/"))
    check("an absent requestRef names no object", req_path("tenant-a", "").endswith("/zendeskrequests/"))

    # --- the request step's filter: it sees the resolve dict, the raw response under the step's name -----
    rf = api["request"]["filter"]
    check("request filter reads the id from the ZendeskRequest's status",
          jq(rf, {"extras": {}, "request": {"kind": "ZendeskRequest", "status": {"id": 4242}}})[0] == {"id": 4242})
    check("request filter: a ZendeskRequest without status.id gives null",
          jq(rf, {"extras": {}, "request": {"kind": "ZendeskRequest", "status": {}}})[0] == {"id": None})
    check("request filter: a 404 Status object gives null",
          jq(rf, {"extras": {}, "request": {"kind": "Status", "code": 404, "reason": "NotFound"}})[0] == {"id": None})
    check("request filter: a spec.status-lookalike cannot spoof the id",
          jq(rf, {"extras": {"status": {"id": 1}, "spec": {"status": {"id": 2}}}, "request": {"spec": {"status": {"id": 3}}}})[0] == {"id": None})

    # --- the scope gate: what runs after the request step -------------------------------------------
    it1 = api["audits1"]["dependsOn"]["iterator"]
    gate = {
        "own request found (status.id from ITS ZendeskRequest)": ({"request": {"id": 4242}}, 1),
        "ANOTHER namespace's request name: not found in this namespace (404 stored as nothing)": ({}, 0),
        "404 stored as null": ({"request": None}, 0),
        "404 stored as an error object": ({"request": {"error": "Not Found", "code": 404}}, 0),
        "found but id not yet projected (status.id null)": ({"request": {"id": None}}, 0),
        "raw ticket id given as requestRef (no such ZendeskRequest)": ({"request": {"message": "zendeskrequests \"4242\" not found"}}, 0),
        "a string id is not a ticket id": ({"request": {"id": "4242"}}, 0),
        "a negative id": ({"request": {"id": -5}}, 0),
        "a fractional id": ({"request": {"id": 4242.5}}, 0),
    }
    for name, (dict_, want) in gate.items():
        got = jq(it1, dict_)[0]
        check(f"audit calls for: {name} = {want}", len(got) == want, str(got))
    got = jq(it1, {"request": {"id": 4242}})[0]
    check("the audited id is the one read from the ZendeskRequest's status", got == [{"id": 4242, "cursor": ""}], str(got))
    aud_path = inner(api["audits1"]["path"])
    check("first audit page: no cursor parameter",
          jq(aud_path, {"id": 4242, "cursor": ""})[0] == "/api/v2/tickets/4242/audits?page[size]=100")
    check("later audit page carries the (encoded) cursor",
          jq(aud_path, {"id": 4242, "cursor": "a b&c"})[0] == "/api/v2/tickets/4242/audits?page[size]=100&page[after]=a%20b%26c")

    # --- paging -----------------------------------------------------------------------------------
    page = {"audits": [{"id": 1, "ticket_id": 4242, "author_id": 888, "created_at": "2026-12-01T10:00:00Z",
                        "via": {"source": {"from": {"address": "agent@example.test"}}},
                        "events": [{"type": "Create", "field_name": "status", "value": "new", "previous_value": None},
                                   {"type": "Comment", "body": "private note body", "author_id": 888},
                                   {"type": "Notification", "recipients": [777], "body": "mail body"}]},
                       {"id": 2, "ticket_id": 4242, "author_id": 888, "created_at": "2026-12-01T10:05:00Z",
                        "events": [{"type": "Change", "field_name": "status", "value": "pending", "previous_value": "new"},
                                   {"type": "Change", "field_name": "priority", "value": "high", "previous_value": "low"}]}],
            "meta": {"has_more": True, "after_cursor": "c2"}}
    flt = api["audits1"]["filter"]
    out = jq(flt, {"extras": {}, "request": {"id": 4242}, "audits1": page})[0]
    check("audit filter keeps only status changes as at/from/to", out["changes"] == [
        {"at": "2026-12-01T10:00:00Z", "from": "", "to": "new"},
        {"at": "2026-12-01T10:05:00Z", "from": "new", "to": "pending"}], str(out["changes"]))
    blob = json.dumps(out)
    check("audit filter drops author, comment body, notification and email", not any(
        w in blob for w in ("888", "private note", "mail body", "agent@example.test", "777", "priority", "high")), blob)
    check("a cut page reports its cursor", out["has_more"] is True and out["cursor"] == "c2" and out["id"] == 4242, str(out))
    it2 = api["audits2"]["dependsOn"]["iterator"]
    check("next page is read while has_more with a cursor (one iteration: an object)", jq(it2, {"audits1": out})[0] == [{"id": 4242, "cursor": "c2"}])
    check("next page is read while has_more with a cursor (list result)", jq(it2, {"audits1": [out]})[0] == [{"id": 4242, "cursor": "c2"}])
    last = dict(out, has_more=False, cursor="")
    check("no further page once has_more is false", jq(it2, {"audits1": last})[0] == [])
    check("no further page for has_more without a cursor", jq(it2, {"audits1": dict(out, cursor="")})[0] == [])
    check("no further page when the first step never ran", jq(it2, {})[0] == [])

    # --- the composed status ------------------------------------------------------------------------
    top = ra["spec"]["filter"]
    n = len(api) - 1
    d = {"request": {"id": 4242}, "audits1": dict(out, has_more=True), "audits2": last}
    res = jq(top, d)[0]
    check("status carries request_id and changes of every page, in order", res["request_id"] == 4242 and len(res["changes"]) == 4, str(res))
    check("not truncated when the last page read ended", res["truncated"] is False, str(res))
    dn = {"request": {"id": 4242}, f"audits{n}": dict(out, has_more=True)}
    check("a list result (several iterations) is read the same", jq(top, {"request": {"id": 1}, "audits1": [dict(out, has_more=False)]})[0]["changes"] == out["changes"])
    check("truncated when the page cap cut the read", jq(top, dn)[0]["truncated"] is True)
    res0 = jq(top, {})[0]
    check("refused request: no id, no changes, nothing reads as a history", res0["request_id"] is None and res0["changes"] == [], str(res0))

    print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all checks passed'}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
