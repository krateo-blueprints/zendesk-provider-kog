#!/usr/bin/env python3
"""Offline contract test for the ZendeskRequestOverview kind and for every jq program of the chart. Fake values only.

No cluster. It renders the chart with every kind enabled, takes the programs exactly as the RestDefinitions
carry them and runs them with jq. What it proves is the DECLARATION: the address, the read-only verb, the
allowlist, the order, the cut, the organisation guard, and that no program of the chart uses a builtin the
controller's jq sandbox refuses (a clock, input, the environment): a program that does is red here, not
first on a cluster. What it cannot prove is rest-dynamic-controller itself (test/e2e does). jq is the C jq;
the controller runs gojq.

Usage: python3 -I test/contract/test_list.py     (needs helm, jq, PyYAML)
"""
import json, os, re, subprocess, sys
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_comments_reply as base

check = base.check
# Builtins whose answer depends on the clock, the process, the input stream or the environment. The controller's
# jq sandbox refuses them ("non-deterministic"), and a status written from one would change on every pass.
FORBIDDEN = re.compile(r"(?<![A-Za-z0-9_$.])(now|input|inputs|debug|stderr|input_filename|input_line_number|localtime|strflocaltime|env|halt|halt_error)(?![A-Za-z0-9_])|\$ENV|\$__prog_args|\$__loc__")


def run_jq(program, value):
    r = subprocess.run(["jq", "-c", program], input=json.dumps(value), capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def programs(doc):
    out = []
    def walk(o, where):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("responseTransform", "requestTransform") and isinstance(v, dict) and v.get("inline"):
                    out.append((where + "." + k, v["inline"]))
                else:
                    walk(v, where + "." + k)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{where}[{i}]")
    walk(doc["spec"]["resource"], doc["metadata"]["name"])
    return out


def req(i, status="solved", org=7001, updated=None, **extra):
    return {"id": 1000 + i, "subject": f"s{i}", "description": "secret body", "status": status, "priority": "normal",
            "created_at": "2026-11-01T00:00:00Z", "updated_at": updated or f"2026-12-{(i % 27) + 1:02d}T10:00:00Z",
            "organization_id": org, "requester_id": 5, "collaborator_ids": [9], "recipient": "someone@example.com",
            "via": {"channel": "email"}, "ticket_form_id": 31750463383196, **extra}


def main():
    docs = base.render("restDefinitions.list.enabled=true", "restDefinitions.history.enabled=true",
                       "restDefinitions.conversation.enabled=true", "restDefinitions.reply.enabled=true")
    rd = docs["t-list"]
    verbs = rd["spec"]["resource"]["verbsDescription"]
    check("declaration: exactly one verb, a get, on the address that names the organisation",
          [(v["action"], v["method"], v["path"]) for v in verbs] == [("get", "GET", "/api/v2/organizations/{organization_id}/requests")], verbs)
    oas = yaml.safe_load(docs["cm/t-list"]["data"]["list.yaml"])
    check("oas: the path parameter is declared, and the path has no other verb",
          any(p["name"] == "organization_id" and p["in"] == "path" for p in oas["paths"]["/api/v2/organizations/{organization_id}/requests"]["get"]["parameters"])
          and list(oas["paths"]["/api/v2/organizations/{organization_id}/requests"]) == ["get"])
    props = oas["components"]["schemas"]["RequestList"]["properties"]
    check("oas: every status field is in the response schema, and there is no clock field",
          all(f in props for f in rd["spec"]["resource"]["additionalStatusFields"]) and "readAt" not in props, list(props))
    prog = verbs[0]["responseTransform"]["inline"]

    # no program of the chart uses a non-deterministic builtin
    allp = [p for d in docs.values() if d.get("kind") == "RestDefinition" for p in programs(d)]
    check("no non-deterministic builtin in any program of the chart (%d programs)" % len(allp), len(allp) >= 4
          and not [n for n, p in allp if FORBIDDEN.search(p)], [n for n, p in allp if FORBIDDEN.search(p)])
    check("planted: the detector sees a clock, input and the environment (it must, or the check above proves nothing)",
          all(FORBIDDEN.search(x) for x in ("now as $n | .", ".a | input", "$ENV.HOME", "[.[] | localtime]")))
    check("planted: the detector leaves a field called 'now_x' and fromdateiso8601 alone",
          not FORBIDDEN.search(".now_x | fromdateiso8601"))

    # 250 requests, the OLDEST the only unresolved one: it is first, and the cut keeps 200
    body = {"requests": [req(i, "solved", updated=f"2026-{12 - (i // 28):02d}-{(i % 28) + 1:02d}T10:00:00Z") for i in range(249)] + [req(249, "open", updated="2025-01-01T00:00:00Z")],
            "meta": {"has_more": False, "after_cursor": "x"}}
    body["requests"] = [body["requests"][(k * 37 + 11) % 250] for k in range(250)]  # NOT in date order: the vendor promises no order
    check("planted input: the 250 requests arrive in neither date order", [r["updated_at"] for r in body["requests"]] not in (sorted(r["updated_at"] for r in body["requests"]), sorted((r["updated_at"] for r in body["requests"]), reverse=True)))
    rc, out, err = run_jq(prog, body)
    st = json.loads(out) if rc == 0 else {}
    check("250 requests: count 200, truncated, the old open request is first", rc == 0 and st["count"] == 200 and st["total"] == 250 and st["truncated"] is True
          and len(st["items"]) == 200 and st["items"][0]["id"] == "1249" and st["items"][0]["status"] == "open", err or out[:200])
    check("250 requests: after the open one, newest update first",
          [i["updatedAt"] for i in st["items"][1:]] == sorted([i["updatedAt"] for i in st["items"][1:]], reverse=True))
    declared = set(rd["spec"]["resource"]["additionalStatusFields"])
    check("status has exactly the declared fields", set(st) == declared, set(st) ^ declared)
    blob = json.dumps(st)
    check("allowlist: no body, requester, collaborator or address", not any(x in blob for x in ("secret", "someone@", "requester", "collaborator")), blob[:200])
    # determinism: same input, same bytes, twice
    rc2, out2, _ = run_jq(prog, body)
    check("deterministic: the same body gives the same output byte for byte", out == out2 and rc2 == 0)
    # small, resolved, field mapping
    small = {"requests": [req(1, "solved", updated="2026-12-02T10:00:00Z", custom_fields=[{"id": 31750115749148, "value": "ref-1"}]),
                          req(2, "open", updated="2026-12-01T10:00:00Z")], "meta": {"has_more": False}}
    st = json.loads(run_jq(prog, small)[1])
    check("order: unresolved first although older", [i["id"] for i in st["items"]] == ["1002", "1001"] and st["truncated"] is False, st)
    one = st["items"][1]
    check("fields: exactly the documented ones, and they are what the OAS declares",
          set(one) == {"id", "subject", "status", "priority", "createdAt", "updatedAt", "fromPortal", "reference"} == set(oas["components"]["schemas"]["RequestListItem"]["properties"]), one)
    check("fromPortal: true with the portal's reference, false without", one["fromPortal"] is True and st["items"][0]["fromPortal"] is False, st)
    check("reference: kept as it is; a request that is not from the portal has no such field", one.get("reference") == "ref-1" and "reference" not in st["items"][0], st)
    # the field can be edited at the service desk: anything but a plain token is left out as a whole, and nothing else changes
    def row(value, where="custom_fields", program=prog):
        rc, out, err = run_jq(program, {"requests": [req(1, "open", **{where: [{"id": 31750115749148, "value": value}]})]})
        return json.loads(out)["items"][0] if rc == 0 else {"failed": err}
    pattern = oas["components"]["schemas"]["RequestListItem"]["properties"]["reference"]["pattern"]
    check("reference: the schema's pattern is the program's", pattern == "^[A-Za-z0-9._-]{1,128}$" and prog.count("[A-Za-z0-9._-]{1,128}") == 1, pattern)
    rest = {k: v for k, v in row("x").items() if k != "reference"}
    good = ["zr-1767200000", "7b1f6c1e-1d1a-4a43-9d4e-5f1c2f7a9a01", "a", "x" * 128]
    for where in ("custom_fields", "fields"):
        check(f"reference: a plain token in {where} is kept (the portal's form, a uid, 1 and 128 characters)",
              [row(v, where) for v in good] == [dict(rest, reference=v) for v in good], [row(v, where) for v in good])
    bad = {"spaces": "please call me back", "a line break": "zr-1\nzr-2", "a line break at the end": "zr-1\n", "129 characters": "x" * 129,
           "an address": "someone@example.com", "a number": 42, "true": True, "a list": ["zr-1"], "an object": {"a": "zr-1"}}
    for name, v in bad.items():
        check(f"reference: {name} is left out, every other field stays, fromPortal stays true", row(v) == rest and rest["fromPortal"] is True, row(v))
    for name, v in (("null", None), ("empty", "")):
        check(f"reference: {name}: no reference, not from the portal", row(v) == dict(rest, fromPortal=False), row(v))
    loose = re.sub(r'test\("[^"]*"\)', "true", prog)
    check("PLANTED: without the pattern the checks above see the free text", loose != prog
          and all(row(bad[n], program=loose) != rest for n in ("spaces", "a line break", "a line break at the end", "129 characters")))
    # what one page costs in the object: subjects of 60 characters, every request from the portal
    many = json.loads(run_jq(prog, {"requests": [req(i, custom_fields=[{"id": 31750115749148, "value": f"zr-{1767200000 + i}"}], subject="s" * 60) for i in range(100)]})[1])
    size = lambda s: len(json.dumps(s, separators=(",", ":")))
    without = dict(many, items=[{k: v for k, v in i.items() if k != "reference"} for i in many["items"]])
    longest = dict(many, items=[dict(i, reference="x" * 128) for i in many["items"]])
    check(f"status size, 100 rows: {size(many)} bytes, without references {size(without)}, with the longest ones {size(longest)}", size(longest) < 50000)
    # total and truncated follow what the service desk says, not only what was read
    page = [req(i) for i in range(100)]
    for name, body, want in (
            ("one page of 100, count 250, a next page", {"requests": page, "count": 250, "next_page": "https://x/2"}, (100, 250, True)),
            ("a next page but no count: the number is not known", {"requests": page, "next_page": "https://x/2"}, (100, None, True)),
            ("a next page and a count that contradicts it", {"requests": page, "count": 100, "next_page": "https://x/2"}, (100, None, True)),
            ("a count above what came, no next page", {"requests": page, "count": 101, "next_page": None}, (100, 101, True)),
            ("exactly one full page", {"requests": page, "count": 100, "next_page": None}, (100, 100, False)),
            ("everything on one page", {"requests": page[:3], "count": 3, "next_page": None}, (3, 3, False)),
            ("no count at all, no next page", {"requests": page[:3]}, (3, 3, False)),
            ("an empty list", {"requests": [], "count": 0, "next_page": None}, (0, 0, False))):
        rc, out, err = run_jq(prog, body)
        got = json.loads(out) if rc == 0 else {}
        check(f"total: {name}", rc == 0 and (got["count"], got["total"], got["truncated"]) == want and len(got["items"]) == want[0], err or out[-120:])
    # old resolved requests are NOT dropped (the list mirrors the service desk)
    st = json.loads(run_jq(prog, {"requests": [req(1, "closed", updated="2019-01-01T00:00:00Z")], "meta": {"has_more": False}})[1])
    check("an old resolved request stays listed", st["count"] == 1, st)
    # empty collection read completely: an empty list, not a failure
    rc, out, err = run_jq(prog, {"requests": [], "meta": {"has_more": False}})
    st = json.loads(out) if rc == 0 else {}
    check("0 requests: items [] count 0 truncated false (an empty list, apart from never read)", rc == 0 and st == {"items": [], "count": 0, "total": 0, "truncated": False}, err or out)
    # more pages the walk did not read: truncated
    st = json.loads(run_jq(prog, {"requests": [req(1)], "meta": {"has_more": True}})[1])
    check("has_more still true: truncated, total not known", st["truncated"] is True and st["total"] is None)
    # the guard
    for name, bad in (("two organisations", [req(1, org=7001), req(2, org=7002)]), ("a request without an organisation", [req(1, org=7001), req(2, org=None)])):
        rc, out, err = run_jq(prog, {"requests": bad, "meta": {"has_more": False}})
        check(f"guard: {name} -> the program fails with OrganizationNotVerified and writes nothing", rc != 0 and out == "" and "OrganizationNotVerified" in err, err)
    # an answer that holds no list of requests is NOT "0 requests": the program fails and writes nothing
    for name, bad in (("an empty object", {}), ("requests null", {"requests": None}), ("requests a string", {"requests": "x"}),
                      ("requests an object", {"requests": {"a": 1}}), ("an element null", {"requests": [req(1), None]}),
                      ("an element not an object", {"requests": [req(1), 5]}), ("an error body", {"error": "Forbidden", "description": "x"}),
                      ("a string body", "oops"), ("a null body", None)):
        rc, out, err = run_jq(prog, bad)
        check(f"unexpected answer: {name} -> the program fails with UnexpectedAnswer and writes nothing", rc != 0 and out == ""
              and ("UnexpectedAnswer" in err), err)
    # equal updated_at: id is the last sort key, so the input order does not matter
    same = [req(i, "solved", updated="2026-12-02T10:00:00Z") for i in (5, 3, 9, 1)] + [req(i, "open", updated="2026-12-02T10:00:00Z") for i in (8, 2)]
    a = run_jq(prog, {"requests": same, "meta": {"has_more": False}})
    b = run_jq(prog, {"requests": list(reversed(same)), "meta": {"has_more": False}})
    ids = [i["id"] for i in json.loads(a[1])["items"]]
    check("equal updated_at: output byte-identical for swapped input order, open first, then by id", a[0] == 0 and a[1] == b[1]
          and ids == ["1002", "1008", "1001", "1003", "1005", "1009"], ids)
    # the stand-in-free control for the guard: one organisation passes
    check("guard control: one organisation, many requests, passes", run_jq(prog, {"requests": [req(1), req(2), req(3)], "meta": {"has_more": False}})[0] == 0)
    check("declaration: one page, the requests that changed last (Zendesk's own order is oldest first), and no pagination",
          {q["name"]: q["value"] for q in verbs[0]["queries"]} == {"per_page": "100", "sort_by": "updated_at", "sort_order": "desc"}
          and "pagination" not in verbs[0], verbs[0])
    walked = base.render("restDefinitions.list.enabled=true", "restDefinitions.list.paginate=true")["t-list"]["spec"]["resource"]["verbsDescription"][0]
    check("declaration: with paginate the walk is in cursor mode, asks for no order, and runs the same program",
          [q["name"] for q in walked["queries"]] == ["page[size]"] and walked["itemsPath"] == "requests" and "pagination" in walked
          and walked["responseTransform"]["inline"] == prog, walked.get("queries"))
    print(f"{sum(base.RESULTS)}/{len(base.RESULTS)} checks passed")
    return 0 if all(base.RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
