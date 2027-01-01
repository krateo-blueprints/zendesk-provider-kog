#!/usr/bin/env python3
"""Offline contract test for the ZendeskRequestHistory kind. Fake values only.

It needs no cluster. It renders the chart with the kind enabled, takes the path and the jq program exactly
as the RestDefinition carries them, and plays the part of rest-dynamic-controller against
test/e2e/fake_zendesk.py: GET the request, run the declared responseTransform. What it proves is the
DECLARATION (the allowlist, the derived times, the read-only verb, the bearer, the refusal of another
user's request). What it cannot prove is rest-dynamic-controller itself; test/e2e/cases.py does that on a
kind cluster. jq is the C jq; the controller runs gojq (the program uses fromdateiso8601 and try/catch, which
both implement identically).

Usage: python3 -I test/contract/test_history.py     (needs helm, jq, PyYAML)
"""
import json, os, sys, urllib.error
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_comments_reply as base   # the fake launcher, helm render and jq helpers

TOKEN = base.TOKEN
check = base.check


def read_history(fake, rd, rid):
    verb = rd["spec"]["resource"]["verbsDescription"][0]
    assert verb["action"] == "get" and verb["method"] == "GET"
    page = fake.call("GET", verb["path"].replace("{request_id}", str(rid)), verb.get("queries") and base.queries(verb))
    return base.jq(verb["responseTransform"]["inline"], page)


def status_of(fake, path, token=TOKEN):
    try:
        fake.call("GET", path, token=token)
        return 200
    except urllib.error.HTTPError as e:
        return e.code


def main():
    docs = base.render("restDefinitions.history.enabled=true")
    rd = docs["t-history"]
    verbs = rd["spec"]["resource"]["verbsDescription"]
    check("declaration: exactly one verb, a get", [v["action"] for v in verbs] == ["get"], verbs)
    oas = yaml.safe_load(docs["cm/t-history"]["data"]["history.yaml"])
    check("oas: parses, names the instance, declares the path parameter", oas["servers"][0]["url"] == "https://example.zendesk.com"
          and any(p["name"] == "request_id" and p["in"] == "path" for p in oas["paths"]["/api/v2/requests/{request_id}"]["get"]["parameters"]))
    props = oas["components"]["schemas"]["RequestHistory"]["properties"]
    check("oas: every status field is in the response schema", all(f in props for f in rd["spec"]["resource"]["additionalStatusFields"]), list(props))
    fake = base.Fake()
    try:
        pii = {"requester_id": 777, "assignee_id": 5, "collaborator_ids": [9], "email_cc_ids": [10], "recipient": "someone@example.com",
               "group_id": 3, "organization_id": 4, "subject": "secret subject", "description": "secret body"}
        fake.admin("POST", "/_admin/reset", {"fill": 4, "foreign": [1003], "overrides": {
            "1000": {"status": "open", "created_at": "2026-01-01T10:00:00Z", "updated_at": "2026-01-01T11:00:00Z", **pii},
            "1001": {"status": "solved", "created_at": "2026-01-01T10:00:00Z", "updated_at": "2026-01-02T12:30:05Z", "custom_status_id": 42, **pii},
            "1002": {"status": "closed", "created_at": "garbage", "updated_at": "2026-01-02T12:30:05Z", **pii},
            "1003": {"status": "open", "created_at": "2026-01-01T10:00:00Z", "updated_at": "2026-01-01T11:00:00Z", **pii}}})
        st = read_history(fake, rd, 1000)
        check("open: status and the two timestamps", (st["status"], st["created_at"], st["updated_at"]) ==
              ("open", "2026-01-01T10:00:00Z", "2026-01-01T11:00:00Z"), st)
        check("open: not solved, no resolution (control for the solved case)",
              st["solved"] is False and st["resolved_at"] is None and st["resolution_seconds"] is None, st)
        st = read_history(fake, rd, 1001)
        check("solved: resolved_at is the last update and the resolution time is derived",
              st["solved"] is True and st["resolved_at"] == "2026-01-02T12:30:05Z" and st["resolution_seconds"] == 95405
              and st["custom_status_id"] == 42, st)
        st = read_history(fake, rd, 1002)
        check("closed with an unparseable timestamp: null resolution time, never an error",
              st["solved"] is True and st["resolution_seconds"] is None, st)
        # the allowlist: the projected object has exactly the declared fields, and none of the seeded personal data
        declared = set(rd["spec"]["resource"]["additionalStatusFields"])
        for rid in (1000, 1001, 1002):
            st = read_history(fake, rd, rid)
            blob = json.dumps(st)
            check(f"allowlist {rid}: only the declared fields", set(st) == declared, set(st) ^ declared)
            check(f"allowlist {rid}: no name, email, subject, body or person id",
                  not any(x in blob for x in ("secret", "someone@", "requester", "assignee", "collaborator")), blob)
        # the refusal of another user's request, with a positive control on the same path shape
        check("refusal: another user's request is answered 404 (control: the user's own is 200)",
              status_of(fake, "/api/v2/requests/1003") == 404 and status_of(fake, "/api/v2/requests/1000") == 200)
        check("refusal: a request that does not exist is answered the same 404",
              status_of(fake, "/api/v2/requests/424242") == 404)
        # the agent-only APIs are not reachable with the end-user token, and the kind never calls them
        check("agent-only: audits and metrics answer 403 to the end-user token (what Zendesk does)",
              status_of(fake, "/api/v2/tickets/1000/audits") == 403 and status_of(fake, "/api/v2/tickets/1000/metrics") == 403
              and status_of(fake, "/api/v2/ticket_audits") == 403)
        log = fake.admin("GET", "/_admin/log")
        mine = [e for e in log if e["path"].startswith("/api/v2/requests/") and e["path"].rsplit("/", 1)[1] in ("1000", "1001", "1002")]
        check("read-only: every call the kind made is a GET with the end-user bearer only",
              bool(mine) and all(e["method"] == "GET" and e["auth_scheme"] == "Bearer" and e["token"] == TOKEN
                                 and not ({"cookie", "x-api-key", "proxy-authorization"} & set(e["headers"])) for e in mine), mine[:1])
        # last, so the unauthenticated probe is not among the calls the kind made
        check("refusal: no bearer is a 401 (control for the 404s above: they are not auth failures)",
              status_of(fake, "/api/v2/requests/1000", token="") == 401)
    finally:
        fake.stop()
    print(f"{sum(base.RESULTS)}/{len(base.RESULTS)} checks passed")
    return 0 if all(base.RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
