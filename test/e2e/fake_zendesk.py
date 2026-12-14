#!/usr/bin/env python3
"""Fake Zendesk Requests API for the zendesk-kog end-to-end test. Fake values only.

It reproduces the documented contract of GET/POST /api/v2/requests closely enough that a
RestDefinition proven against it is proven against the shapes Zendesk documents. Every response
shape is taken from Zendesk's documentation, NOT from a capture:
  - cursor pagination only when page[size] is sent; otherwise OFFSET mode (next_page /
    previous_page / count, no `meta`), as documented: "If you omit the page[size] parameter,
    offset pagination is used."
  - the end of a cursor walk is signalled by meta.has_more; what after_cursor holds on the
    final page is undocumented, so it is a test knob (absent | null | present).
  - POST takes the {"request": {...}} envelope; a body without comment.body is refused (422).
  - GET refuses a request whose Accept header is missing, empty or names no JSON type: 415, BEFORE
    authentication. This one is MEASURED, not documented: on krateo.zendesk.com (2026-11-22),
    GET /api/v2/requests answered 415 with no Accept, an empty Accept, application/xml or text/html,
    and 401 (auth reached) with */*, application/json, application/json;q=0.9,
    application/problem+json or application/merge-patch+json. A POST with no Accept was not refused
    for it. A client that sends no Accept (Go's net/http adds none) can never list requests, and a
    fake that skipped this proved a RestDefinition production then rejected on every lookup.

Every API call is recorded (method, path, query, the Accept header sent (null when absent), whether
a bearer token was sent, the POST body)
and read back through /_admin/log, which is how the walk's page-request COUNT is measured.

Admin hooks (no auth, test only):
  POST /_admin/reset  {"fill": N, "refs": {"<index>": "<token>"}, "final": "absent|null|present",
                       "contradict_at_page": K|null, "ref_field": ID,
                       "force_cursor": false, "lose_post_response": null,
                       "drop_post_connection": false, "refuse_post": null,
                       "revoked_bearer": null, "revoked_on": "post|all"}
  lose_post_response: an HTTP status (e.g. 500). The POST is STORED first, then answered with that
  status, as when Zendesk files a request but the response is lost on the way back. A flat body is
  stored too, carrying its krateo_reference in the reference field, so the request IS findable.
  Used to test fire-once: a retry must observe (and find it) before POSTing again.
  drop_post_connection: true stores the POST the same way, then closes the connection with no
  status line at all: a transport error for the client, not an HTTP error response.
  refuse_post: an HTTP status (e.g. 422). The POST is REFUSED and NOT stored, as when Zendesk
  rejects a request outright: nothing exists to find, so a retry is the right answer.
  revoked_bearer: a bearer token value the fake treats as expired: 401, nothing stored. revoked_on
  "post" rejects it on POST only (the token lapses between the lookup and the create); "all" rejects
  every call, lookups included, which is what an expired token looks like. Any other bearer is
  accepted, so rotating the token Secret to a new value is the recovery, as in production.
  force_cursor is a TEST-ONLY DEVIATION from Zendesk: it answers in cursor mode (page size 100)
  even when page[size] is absent, so the controller's walk can be measured against a client that
  cannot send page[size]. Results obtained with it say nothing about real Zendesk.
  comments: {"<request id>": N} seeds N public comments for that request (newest id last);
  foreign: [ids] are requests the token's user does NOT own: their comments answer 404, as Zendesk
  answers an end user asking for someone else's request. GET /api/v2/requests/<id>/comments serves the
  documented cursor shape ({"comments": [...], "meta": {"has_more", "after_cursor"}}), honours
  page[size] and sort_order (asc|desc), and carries fields the portal must never see projected
  (email, a name, an attachment) so a projection that leaks them fails the test.
  audits: {"<ticket id>": N} seeds N audits for that ticket (each: one status Change event plus noise a
  projection must drop: author_id, a comment event with a body, a Notification event, an email in `via`).
  GET /api/v2/tickets/<id>/audits is AGENT-ONLY, as in Zendesk: the end-user token (anything but
  AGENT_TOKEN, "fake-agent-token") is answered 403. Cursor pagination as the other endpoints; every call
  is logged with who = "agent" | "other" so a test can count audit calls and prove which credential made them.
  GET  /_admin/log    -> list of recorded calls since the last reset
  GET  /_admin/store  -> every stored request
"""
import re, time, json, socket, sys, threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

LOCK = threading.Lock()
AGENT_TOKEN = "fake-agent-token"
STATE = {}


def accept_ok(value):
    """Zendesk's GET media-type check as measured: any JSON type or */* passes."""
    if value is None:
        return False
    types = [t.split(";")[0].strip().lower() for t in value.split(",")]
    return any(t == "*/*" or "json" in t for t in types if t)


def reset(cfg):
    ref_field = int(cfg.get("ref_field", 31750115749148))
    refs = {int(k): v for k, v in (cfg.get("refs") or {}).items()}
    items = []
    for i in range(int(cfg.get("fill", 0))):
        cf = [{"id": 31750395634972, "value": "request_kind_bug"}]
        if i in refs:
            cf.append({"id": ref_field, "value": refs[i]})
        items.append(_item(1000 + i, f"filler {i}", f"seeded {i}", cf))
    STATE.clear()
    STATE.update({"items": items, "log": [], "ref_field": ref_field,
                  "final": cfg.get("final", "absent"),
                  "contradict_at_page": cfg.get("contradict_at_page"),
                  "force_cursor": bool(cfg.get("force_cursor")),
                  "lose_post_response": cfg.get("lose_post_response"),
                  "drop_post_connection": bool(cfg.get("drop_post_connection")),
                  "refuse_post": cfg.get("refuse_post"), "next_id": 5000,
                  "audits": {int(k): int(v) for k, v in (cfg.get("audits") or {}).items()},
                  "comments": {int(k): int(v) for k, v in (cfg.get("comments") or {}).items()},
                  "foreign": [int(x) for x in (cfg.get("foreign") or [])],
                  "revoked_bearer": cfg.get("revoked_bearer"), "revoked_on": cfg.get("revoked_on", "post")})


def _store_lost(body):
    """Store a POST whose response will be lost, as Zendesk would have filed it. Returns its id."""
    r = body.get("request") if isinstance(body.get("request"), dict) else {
        "subject": body.get("subject"), "comment": {"body": body.get("description") or "(flat)"},
        "custom_fields": [{"id": STATE["ref_field"], "value": body.get("krateo_reference")}]}
    rid = STATE["next_id"]
    STATE["next_id"] += 1
    STATE["items"].insert(0, _item(rid, r.get("subject") or "(no subject)", (r.get("comment") or {}).get("body") or "",
                                   list(r.get("custom_fields") or [])))
    return rid


def _item(rid, subject, description, custom_fields):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"id": rid, "url": f"https://fake.zendesk.test/api/v2/requests/{rid}.json",
            "subject": subject, "description": description, "status": "new", "priority": None,
            "type": None, "requester_id": 777, "organization_id": None, "created_at": now,
            "updated_at": now, "custom_fields": custom_fields, "fields": custom_fields}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def record(self, body=None):
        u = urlparse(self.path)
        auth = self.headers.get("Authorization", "")
        rev = STATE.get("revoked_bearer")
        entry = {"t": time.time(), "method": self.command, "path": u.path, "query": parse_qs(u.query),
                 "accept": self.headers.get("Accept"),
                 "bearer": auth.startswith("Bearer ") and len(auth) > len("Bearer "),
                 "revoked": bool(rev) and auth == f"Bearer {rev}"}
        if body is not None:
            entry["body"] = body
        STATE["log"].append(entry)
        if entry["revoked"] and (self.command == "POST" or STATE.get("revoked_on") == "all"):
            return u, False   # answered 401 by the caller, exactly as a missing token is
        return u, entry["bearer"]

    def do_GET(self):
        u = urlparse(self.path)
        with LOCK:
            if u.path == "/_admin/log":
                return self.send(200, STATE["log"])
            if u.path == "/_admin/store":
                return self.send(200, STATE["items"])
            if u.path == "/healthz":
                return self.send(200, {"ok": True})
            ma = re.fullmatch(r"/api/v2/tickets/(\d+)/audits", u.path)
            if ma:
                return self.audits(int(ma.group(1)))
            m = re.fullmatch(r"/api/v2/requests/(\d+)/comments", u.path)
            if m:
                return self.comments(int(m.group(1)))
            if u.path != "/api/v2/requests":
                return self.send(404, {"error": "InvalidEndpoint"})
            u, bearer = self.record()
            if not accept_ok(self.headers.get("Accept")):
                # Before authentication, as Zendesk does it.
                return self.send(415, {"error": "Unsupported Media Type"})
            if not bearer:
                return self.send(401, {"error": "Couldn't authenticate you"})
            q = parse_qs(u.query)
            items = STATE["items"]
            if "page[size]" not in q and not STATE["force_cursor"]:
                # OFFSET mode, as documented when page[size] is omitted.
                page = int(q.get("page", ["1"])[0])
                chunk = items[(page - 1) * 100: page * 100]
                more = page * 100 < len(items)
                return self.send(200, {
                    "requests": chunk, "count": len(items),
                    "next_page": f"https://fake.zendesk.test/api/v2/requests.json?page={page + 1}" if more else None,
                    "previous_page": None if page == 1 else f"https://fake.zendesk.test/api/v2/requests.json?page={page - 1}"})
            size = int(q.get("page[size]", ["100"])[0])
            if not 1 <= size <= 100:
                return self.send(400, {"error": "InvalidPaginationParameter"})
            start = int(q.get("page[after]", ["c0"])[0][1:]) if "page[after]" in q else 0
            chunk = items[start:start + size]
            end = start + len(chunk)
            more = end < len(items)
            page_no = start // size + 1
            meta = {"has_more": more, "before_cursor": f"c{start}" if start else None}
            if STATE["contradict_at_page"] == page_no:
                meta["has_more"] = True          # says "more" but gives no cursor
            elif more:
                meta["after_cursor"] = f"c{end}"
            elif STATE["final"] == "null":
                meta["after_cursor"] = None
            elif STATE["final"] == "present":
                meta["after_cursor"] = f"c{end}"  # stale cursor on the last page
            return self.send(200, {"requests": chunk, "meta": meta, "links": {}})

    def audits(self, tid):
        u, bearer = self.record()
        STATE["log"][-1]["who"] = "agent" if self.headers.get("Authorization") == f"Bearer {AGENT_TOKEN}" else "other"
        if not accept_ok(self.headers.get("Accept")):
            return self.send(415, {"error": "Unsupported Media Type"})
        if not bearer:
            return self.send(401, {"error": "Couldn't authenticate you"})
        if STATE["log"][-1]["who"] != "agent":
            return self.send(403, {"error": "Forbidden", "description": "You do not have access to this page"})
        total = STATE["audits"].get(tid)
        if total is None:
            return self.send(404, {"error": "RecordNotFound"})
        flow = ["new", "open", "pending", "open", "solved"]
        allc = []
        for i in range(total):
            frm, to = (None, "new") if i == 0 else (flow[(i - 1) % 5], flow[i % 5])
            ev = [{"id": 1, "type": "Create" if i == 0 else "Change", "field_name": "status",
                   "value": to, "previous_value": frm},
                  {"id": 2, "type": "Comment", "body": "private note body", "public": False, "author_id": 888},
                  {"id": 3, "type": "Notification", "recipients": [777], "body": "mail body"}]
            allc.append({"id": 7000 + i, "ticket_id": tid, "author_id": 888, "created_at": f"2026-12-01T10:{i % 60:02d}:00Z",
                         "via": {"channel": "web", "source": {"from": {"address": "agent@example.test"}}}, "events": ev})
        q = parse_qs(u.query)
        size = int(q.get("page[size]", ["100"])[0])
        start = int(q["page[after]"][0][1:]) if "page[after]" in q else 0
        chunk = allc[start:start + size]
        end = start + len(chunk)
        meta = {"has_more": end < total}
        if end < total:
            meta["after_cursor"] = f"c{end}"
        return self.send(200, {"audits": chunk, "meta": meta, "links": {}})

    def comments(self, rid):
        u, bearer = self.record()
        if not accept_ok(self.headers.get("Accept")):
            return self.send(415, {"error": "Unsupported Media Type"})
        if not bearer:
            return self.send(401, {"error": "Couldn't authenticate you"})
        if rid in STATE["foreign"] or rid not in STATE["comments"]:
            return self.send(404, {"error": "RecordNotFound", "description": "Not found"})
        q = parse_qs(u.query)
        total = STATE["comments"][rid]
        allc = [{"id": 9000 + i, "author_id": 777 if i % 2 == 0 else 888, "body": f"c{i}",
                 "plain_body": f"comment {i}", "html_body": f"<p>comment {i}</p>", "public": True,
                 "created_at": f"2026-12-01T10:{i % 60:02d}:00Z", "via": {"channel": "web"},
                 "author": {"name": "Secret Name", "email": "secret@example.test"},
                 "attachments": [{"file_name": "leak.txt"}]} for i in range(total)]
        if q.get("sort_order", ["asc"])[0] == "desc":
            allc.reverse()
        if "page[size]" not in q:
            return self.send(200, {"comments": allc, "next_page": None, "previous_page": None, "count": total})
        size = int(q["page[size]"][0])
        if not 1 <= size <= 100:
            return self.send(400, {"error": "InvalidPaginationParameter"})
        start = int(q["page[after]"][0][1:]) if "page[after]" in q else 0
        chunk = allc[start:start + size]
        end = start + len(chunk)
        meta = {"has_more": end < total}
        if end < total:
            meta["after_cursor"] = f"c{end}"
        return self.send(200, {"comments": chunk, "meta": meta, "links": {}})

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        with LOCK:
            if u.path == "/_admin/reset":
                reset(json.loads(raw or b"{}"))
                return self.send(200, {"ok": True})
            if u.path != "/api/v2/requests":
                return self.send(404, {"error": "InvalidEndpoint"})
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = None
            _, bearer = self.record(body)
            if not bearer:
                return self.send(401, {"error": "Couldn't authenticate you"})
            if STATE["refuse_post"]:
                return self.send(int(STATE["refuse_post"]), {"error": "RecordInvalid", "details": "simulated refusal, nothing stored"})
            if STATE["drop_post_connection"] and isinstance(body, dict):
                _store_lost(body)
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return
            lose = STATE["lose_post_response"]
            if lose and isinstance(body, dict):
                rid = _store_lost(body)
                return self.send(int(lose), {"error": "simulated lost response", "stored_id": rid})
            r = (body or {}).get("request") if isinstance(body, dict) else None
            if not isinstance(r, dict) or not ((r.get("comment") or {}).get("body")):
                return self.send(422, {"error": "RecordInvalid",
                                       "description": "Record validation errors",
                                       "details": {"base": [{"description": "Description: cannot be blank"}]}})
            rid = STATE["next_id"]
            STATE["next_id"] += 1
            item = _item(rid, r.get("subject") or "(no subject)", r["comment"]["body"],
                         list(r.get("custom_fields") or []))
            if r.get("priority"):
                item["priority"] = r["priority"]
            STATE["items"].insert(0, item)   # newest first, so a walk must page to older items
            return self.send(201, {"request": item})


if __name__ == "__main__":
    reset({})
    ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 8080), H).serve_forever()
