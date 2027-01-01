#!/usr/bin/env python3
"""The fake Zendesk itself: a DELETE of a ticket deletes it, a redaction redacts, and every call is logged, whatever its method or path.

Other tests say "nothing was changed at the service desk" from this log and this store. That is worth something only
if such a call would have been logged and would have left a mark. No cluster, no helm.

Usage: python3 -I test/contract/test_fake_zendesk.py     (needs PyYAML, for the shared launcher)
"""
import http.client, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_comments_reply as base

check = base.check


def main():
    fake = base.Fake()
    try:
        def call(method, path, token=base.TOKEN, body=None):
            c = http.client.HTTPConnection("127.0.0.1", fake.port, timeout=10)
            h = {"Accept": "application/json"}
            if token:
                h["Authorization"] = "Bearer " + token
            c.request(method, path, body=None if body is None else json.dumps(body), headers=h)
            r = c.getresponse(); raw = r.read(); c.close()
            return r.status, raw
        admin = lambda path: json.loads(call("GET", path, token=None)[1])
        ids = lambda: sorted(i["id"] for i in admin("/_admin/store"))
        threads = lambda: {int(k): [c["id"] for c in v] for k, v in admin("/_admin/comments").items()}
        log = lambda: [(e["method"], e["path"]) for e in admin("/_admin/log")]
        base_cfg = {"fill": 4, "comment_fill": {"1000": 2, "1001": 2, "1002": 3}}
        call("POST", "/_admin/reset", token=None, body=base_cfg)
        check("start: four tickets, three threads, an empty log", ids() == [1000, 1001, 1002, 1003] and len(threads()) == 3 and log() == [], [ids(), threads(), log()])

        before = threads()
        check("DELETE of a ticket answers 204 without a body", call("DELETE", "/api/v2/tickets/1000") == (204, b""))
        check("the ticket and its comments are gone, the others stay", ids() == [1001, 1002, 1003] and threads() == {k: v for k, v in before.items() if k != 1000}, [ids(), threads()])
        check("it can't be read any more", call("GET", "/api/v2/requests/1000")[0] == 404)
        a, b, c = before[1002]
        texts = lambda: {x["id"]: x["body"] for v in admin("/_admin/comments").values() for x in v}
        kept = (ids(), threads(), texts())
        check("DELETE of a request or of a comment is refused and removes nothing (our assumption)",
              [call("DELETE", x)[0] for x in ("/api/v2/requests/1001", f"/api/v2/requests/1002/comments/{a}", f"/api/v2/tickets/1002/comments/{a}")] == [404] * 3
              and (ids(), threads(), texts()) == kept, [ids(), threads()])
        check("without a token 401: DELETE and both redactions", [call("DELETE", "/api/v2/tickets/1002", token=None)[0]]
              + [call("PUT", x, token=None, body={})[0] for x in (f"/api/v2/tickets/1002/comments/{a}/redact", f"/api/v2/comment_redactions/{a}")] == [401] * 3)
        check("an unknown ticket, comment or address is 404", [call("DELETE", x)[0] for x in ("/api/v2/tickets/1", "/api/v2/users/5")]
              + [call("PUT", x, body={})[0] for x in ("/api/v2/comment_redactions/1", f"/api/v2/tickets/1001/comments/{a}/redact")] == [404] * 4)
        check("a refused call changes nothing", (ids(), threads(), texts()) == kept, [ids(), threads(), texts()])
        check("a redaction under the ticket's address replaces that comment's text only", call("PUT", f"/api/v2/tickets/1002/comments/{a}/redact", body={"text": "x"})[0] == 200
              and texts() == {**kept[2], a: "[redacted]"}, texts())
        check("... and under the comment's own address", call("PUT", f"/api/v2/comment_redactions/{b}", body={})[0] == 200
              and texts() == {**kept[2], a: "[redacted]", b: "[redacted]"}, texts())
        call("PUT", "/api/v2/requests/1002", body={"request": {"comment": {"body": "new"}}})
        check("a comment added after a delete gets a number of its own", len(set(threads()[1002])) == 4, threads())

        call("POST", "/_admin/reset", token=None, body=base_cfg)
        odd = [("DELETE", "/api/v2/tickets/1000"), ("DELETE", "/api/v2/users/5"), ("DELETE", "/_admin/log"), ("PATCH", "/api/v2/tickets/1001"), ("PURGE", "/anything"),
               ("DELETE", "/api/v2/requests/1001/comments/9002"), ("PUT", "/api/v2/comment_redactions/9002"), ("PUT", "/api/v2/tickets/1001"), ("POST", "/api/v2/tickets/destroy_many"), ("GET", "/api/v2/users/me"), ("GET", "/api/v2/requests"), ("GET", "/api/v2/tickets/1001")]
        codes = [call(*x)[0] for x in odd]
        call("DELETE", "/api/v2/requests/1001", token=None)
        call("PUT", "/api/v2/tickets/1001/comments/9002/redact", token=None)
        call("GET", "/healthz", token=None)
        check("every call is logged once, in order: unknown methods, unknown addresses and refused ones too", log() == odd + [("DELETE", "/api/v2/requests/1001"), ("PUT", "/api/v2/tickets/1001/comments/9002/redact")], [log(), codes])
        check("a method without a handler is 501 and still logged", codes[3:5] == [501, 501], codes)
        check("the fake's own reads are not in the log", not any(p in ("/healthz", "/_admin/store", "/_admin/comments") for _, p in log()))
    finally:
        fake.p.kill()
    ok = all(base.RESULTS)
    print("fake zendesk: %d checks, %s" % (len(base.RESULTS), "all passed" if ok else "FAILED"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
