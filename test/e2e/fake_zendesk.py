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
    authentication. This one is MEASURED, not documented: on a Zendesk instance (2026-11-22),
    GET /api/v2/requests answered 415 with no Accept, an empty Accept, application/xml or text/html,
    and 401 (auth reached) with */*, application/json, application/json;q=0.9,
    application/problem+json or application/merge-patch+json. A POST with no Accept was not refused
    for it. A client that sends no Accept (Go's net/http adds none) can never list requests, and a
    fake that skipped this proved a RestDefinition production then rejected on every lookup.

Every call is recorded when it arrives, before anything handles it: any method, known or not, and any path, so a call
the fake refuses or doesn't know is in the log too. Only the fake's own /_admin and /healthz reads and posts are left out.
Recorded are (method, path, query, the Accept header sent (null when absent), whether
a bearer token was sent, the POST body)
and read back through /_admin/log, which is how the walk's page-request COUNT is measured.

Request comments (the end-user Requests API), also from Zendesk's published reference:
  - GET /api/v2/requests/{request_id}/comments lists the request's PUBLIC comments (an end user sees
    nothing else), oldest first by default. Cursor pagination when page[size] is sent
    (meta.has_more / meta.after_cursor, as on /api/v2/requests); sort=-created_at (cursor mode) or
    sort_order=desc (offset mode) reverses it. `role` filters agent / end_user. Comment fields:
    id, type, request_id, body, html_body, plain_body, public, author_id, attachments, created_at.
    No `users` side-load is served, because Zendesk documents none for this endpoint.
  - PUT /api/v2/requests/{request_id} takes {"request": {"comment": {"body": ...}, "solved": true}}
    and adds the comment as the token's end user. The fake RECORDS whatever body it gets (it does not
    reject unknown fields, so a test can prove none was sent) and answers 200 with the request.

Deleting and redacting, so that a test which says "nothing was changed here" could fail:
  - DELETE /api/v2/tickets/{id} answers 204 without a body and removes the ticket with its comments (Delete Ticket, for
    agents). A DELIBERATE DEVIATION: the fake obeys an end user's token too, because a wrong call must leave a visible hole
    here and not only a refusal.
  - PUT /api/v2/tickets/{id}/comments/{comment id}/redact and PUT /api/v2/comment_redactions/{comment id} replace the
    comment's text for good. Here the whole text goes, whatever the body asks for. The same deviation for the token.
  - DELETE of a request or of a comment: no such call was found in Zendesk's reference. That it is refused with 404 and
    removes nothing is an ASSUMPTION, not a documented or measured answer. The call is logged like any other.
  - Without a bearer token 401, for an unknown id or path 404; nothing is changed then. Another method the fake has no
    handler for (PATCH, ...) is 501.

Show Request (the end-user Requests API), from Zendesk's published reference:
  - GET /api/v2/requests/{request_id} answers {"request": {...}}. A request the token's user did not
    file is answered 404 RecordNotFound, exactly as one that does not exist (an end user can tell nothing
    about another user's tickets). Audits and ticket metrics are agent/admin-only in Zendesk, so the fake
    serves neither: /api/v2/tickets/... and /api/v2/ticket_audits answer 403, which is what an end
    user's token gets.

Admin hooks (no auth, test only):
  POST /_admin/reset  {"fill": N, "refs": {"<index>": "<token>"}, "final": "absent|null|present",
                       "contradict_at_page": K|null, "ref_field": ID,
                       "force_cursor": false, "lose_post_response": null,
                       "drop_post_connection": false, "refuse_post": null,
                       "revoked_bearer": null, "revoked_on": "post|all", "per_login": false}
  per_login: true keeps the logins apart, as Zendesk does: a request belongs to the bearer token that filed it, other
  tokens neither find it in the list nor read it (404), and its description is its first comment.
  lose_post_response: an HTTP status (e.g. 500). The POST is STORED first, then answered with that
  status, as when Zendesk files a request but the response is lost on the way back. A flat body is
  stored too, carrying its krateo_reference in the reference field, so the request IS findable.
  Used to test fire-once: a retry must observe (and find it) before POSTing again.
  drop_post_connection: true stores the POST the same way, then closes the connection with no
  status line at all: a transport error for the client, not an HTTP error response.
  refuse_post: an HTTP status (e.g. 422). The POST is REFUSED and NOT stored, as when Zendesk
  rejects a request outright: nothing exists to find, so a retry is the right answer.
  options: {"<field id>": ["<tag>", ...]} are the options of a dropdown custom field: a POST that carries another
  value in that field is refused with 422 and stored nowhere, as Zendesk does.
  revoked_bearer: a bearer token value the fake treats as expired: 401, nothing stored. revoked_on
  "post" rejects it on POST only (the token lapses between the lookup and the create); "all" rejects
  every call, lookups included, which is what an expired token looks like. Any other bearer is
  accepted, so rotating the token Secret to a new value is the recovery, as in production.
  force_cursor is a TEST-ONLY DEVIATION from Zendesk: it answers in cursor mode (page size 100)
  even when page[size] is absent, so the controller's walk can be measured against a client that
  cannot send page[size]. Results obtained with it say nothing about real Zendesk.
  "comments": {"<request id>": [{"author_id": N, "body": "...", "public": true}, ...]} seeds the comment
  threads (oldest first) read by GET /api/v2/requests/{id}/comments; "comment_fill": {"<request id>": N}
  seeds N generated end-user/agent comments. "lose_put_response" (an HTTP status) stores a PUT's comment, then
  answers that status; "refuse_put" answers that status and stores nothing.
  "foreign": [<request id>, ...] marks requests as filed by ANOTHER user (Show Request answers 404 for the
  token's user); "overrides": {"<request id>": {"status": ..., "created_at": ..., "updated_at": ...}} sets
  those fields of a seeded request.
  GET /api/v2/organizations/7001/requests is the organisation's list (every 5th request solved, request n changed n minutes
  after the first, requesters differ); any other number is 403. Without page[size] it is one page by offset (count, next_page,
  oldest first unless sort_order=desc), with page[size] a cursor walk. For that list only:
  "list_mixed": <index> makes the request at that position belong to another organisation; "list_no_count": true leaves count out;
  "list_status": <code> refuses with that status (429 with Retry-After); "list_body": <any> answers 200 with that body;
  "list_drop": true closes the connection without an answer.
  GET  /_admin/log    -> list of recorded calls since the last reset
  GET  /_admin/comments -> every stored comment thread
  GET  /_admin/store  -> every stored request
"""
import time, json, socket, sys, threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import re
COMMENTS_PATH = re.compile(r"^/api/v2/requests/([0-9]+)/comments$")
REQUEST_PATH = re.compile(r"^/api/v2/requests/([0-9]+)$")
DELETE_PATH = re.compile(r"^/api/v2/tickets/([0-9]+)(?:\.json)?$")
REDACT_PATH = re.compile(r"^/api/v2/(?:tickets/([0-9]+)/comments/([0-9]+)/redact|comment_redactions/([0-9]+))(?:\.json)?$")
ORG_LIST_PATH = re.compile(r"^/api/v2/organizations/([0-9]+)/requests$")
ORG = 7001   # the made-up organisation of the token's user
LOCK = threading.Lock()
STATE = {}


def accept_ok(value):
    """Zendesk's GET media-type check as measured: any JSON type or */* passes."""
    if value is None:
        return False
    types = [t.split(";")[0].strip().lower() for t in value.split(",")]
    return any(t == "*/*" or "json" in t for t in types if t)


def reset(cfg):
    ref_field = int(cfg.get("ref_field", 90000000000001))
    refs = {int(k): v for k, v in (cfg.get("refs") or {}).items()}
    items = []
    for i in range(int(cfg.get("fill", 0))):
        cf = [{"id": 90000000000002, "value": "request_kind_bug"}]
        if i in refs:
            cf.append({"id": ref_field, "value": refs[i]})
        items.append(_item(1000 + i, f"filler {i}", f"seeded {i}", cf))
    comments = {}
    for rid, thread in (cfg.get("comments") or {}).items():
        for c in thread:
            _add_comment(comments, int(rid), c.get("author_id", END_USER), c.get("body", ""), c.get("public", True))
    for rid, n in (cfg.get("comment_fill") or {}).items():
        for i in range(int(n)):
            _add_comment(comments, int(rid), END_USER if i % 2 == 0 else AGENT, f"comment {i}", True)
    for rid, ov in (cfg.get("overrides") or {}).items():
        for it in items:
            if it["id"] == int(rid):
                it.update(ov)
    STATE.clear()
    STATE.update({"items": items, "log": [], "ref_field": ref_field, "comments": comments, "next_cid": 9000,
                  "lose_put_response": cfg.get("lose_put_response"), "refuse_put": cfg.get("refuse_put"),
                  "final": cfg.get("final", "absent"), "foreign": {int(x) for x in (cfg.get("foreign") or [])},
                  "contradict_at_page": cfg.get("contradict_at_page"),
                  "force_cursor": bool(cfg.get("force_cursor")),
                  "list_mixed": cfg.get("list_mixed"), "list_no_count": bool(cfg.get("list_no_count")),
                  "list_status": cfg.get("list_status"), "list_body": cfg.get("list_body"), "list_drop": bool(cfg.get("list_drop")),
                  "lose_post_response": cfg.get("lose_post_response"),
                  "drop_post_connection": bool(cfg.get("drop_post_connection")),
                  "per_login": bool(cfg.get("per_login")), "login": {},
                  "options": {int(f): list(v) for f, v in (cfg.get("options") or {}).items()},
                  "refuse_post": cfg.get("refuse_post"), "next_id": 5000,
                  "revoked_bearer": cfg.get("revoked_bearer"), "revoked_on": cfg.get("revoked_on", "post")})


END_USER, AGENT = 777, 888
_CLOCK = [1_700_000_000]


def _add_comment(comments, rid, author, body, public):
    """Append one comment to a request's thread (oldest first). Time is synthetic and strictly increasing."""
    _CLOCK[0] += 60
    cid = max((c["id"] for v in comments.values() for c in v), default=8999) + 1   # never an id in use, also after a DELETE
    ts = datetime.fromtimestamp(_CLOCK[0], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    c = {"id": cid, "type": "Comment", "request_id": rid, "body": body, "html_body": f"<p>{body}</p>",
         "plain_body": body, "public": public, "author_id": author, "attachments": [], "created_at": ts}
    comments.setdefault(rid, []).append(c)
    return c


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

    def send(self, code, obj, headers=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(b)

    def parse_request(self):
        """Runs for every request, before the handler for its method is looked up: the one place where calls are logged."""
        if not super().parse_request():
            return False
        path = urlparse(self.path).path
        own = (path.startswith("/_admin/") or path == "/healthz") and self.command in ("GET", "POST")
        if not own:
            with LOCK:
                self.entry = self.new_entry()
                STATE["log"].append(self.entry)
        return True

    def new_entry(self):
        u = urlparse(self.path)
        auth = self.headers.get("Authorization", "")
        rev = STATE.get("revoked_bearer")
        return {"t": time.time(), "method": self.command, "path": u.path, "query": parse_qs(u.query),
                 "accept": self.headers.get("Accept"),
                 "headers": sorted(k.lower() for k in self.headers.keys()),
                 "auth_scheme": auth.split(" ", 1)[0] if auth else None,
                 "token": auth.split(" ", 1)[1] if auth.startswith("Bearer ") else None,
                 "bearer": auth.startswith("Bearer ") and len(auth) > len("Bearer "),
                 "revoked": bool(rev) and auth == f"Bearer {rev}"}

    def record(self, body=None):
        """The address and whether the caller may go on; the call is in the log already, its body is added here."""
        u, entry = urlparse(self.path), self.entry
        if body is not None:
            entry["body"] = body
        if entry["revoked"] and (self.command == "POST" or STATE.get("revoked_on") == "all"):
            return u, False   # answered 401 by the caller, exactly as a missing token is
        return u, entry["bearer"]

    def own(self, rid):
        return not STATE["per_login"] or STATE["login"].get(rid) == self.entry["token"]

    def list_comments(self, rid):
        u, bearer = self.record()
        if not accept_ok(self.headers.get("Accept")):
            return self.send(415, {"error": "Unsupported Media Type"})
        if not bearer:
            return self.send(401, {"error": "Couldn't authenticate you"})
        q = parse_qs(u.query)
        if not self.own(rid) or not any(i["id"] == rid for i in STATE["items"]) and rid not in STATE["comments"]:
            return self.send(404, {"error": "RecordNotFound", "description": "Not found"})
        thread = [c for c in STATE["comments"].get(rid, []) if c["public"]]   # an end user sees public only
        role = q.get("role", [None])[0]
        if role:
            thread = [c for c in thread if (c["author_id"] == AGENT) == (role == "agent")]
        desc = q.get("sort", [""])[0] == "-created_at" or q.get("sort_order", [""])[0] == "desc"
        if desc:
            thread = list(reversed(thread))
        if "page[size]" not in q:
            page = int(q.get("page", ["1"])[0])
            chunk = thread[(page - 1) * 100: page * 100]
            more = page * 100 < len(thread)
            return self.send(200, {"comments": chunk, "count": len(thread),
                                   "next_page": f"https://fake.zendesk.test/api/v2/requests/{rid}/comments.json?page={page + 1}" if more else None,
                                   "previous_page": None})
        size = int(q.get("page[size]", ["100"])[0])
        if not 1 <= size <= 100:
            return self.send(400, {"error": "InvalidPaginationParameter"})
        start = int(q.get("page[after]", ["c0"])[0][1:]) if "page[after]" in q else 0
        chunk = thread[start:start + size]
        end = start + len(chunk)
        meta = {"has_more": end < len(thread), "before_cursor": f"c{start}" if start else None}
        if end < len(thread):
            meta["after_cursor"] = f"c{end}"
        return self.send(200, {"comments": chunk, "meta": meta, "links": {}})

    def show_request(self, rid):
        _, bearer = self.record()
        if not accept_ok(self.headers.get("Accept")):
            return self.send(415, {"error": "Unsupported Media Type"})
        if not bearer:
            return self.send(401, {"error": "Couldn't authenticate you"})
        item = next((i for i in STATE["items"] if i["id"] == rid), None)
        if item is None or rid in STATE["foreign"] or not self.own(rid):
            return self.send(404, {"error": "RecordNotFound", "description": "Not found"})
        return self.send(200, {"request": item})

    def list_organization(self, org):
        """GET /api/v2/organizations/{id}/requests: by offset or by cursor; another organisation is refused with 403."""
        u, bearer = self.record()
        if STATE["list_drop"]:
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        if not accept_ok(self.headers.get("Accept")):
            return self.send(415, {"error": "Unsupported Media Type"})
        if not bearer:
            return self.send(401, {"error": "Couldn't authenticate you"})
        if org != ORG:
            return self.send(403, {"error": "Forbidden", "description": "You do not have access to this organization."})
        if STATE["list_status"]:
            return self.send(int(STATE["list_status"]), {"error": "Refused", "description": "made-up refusal"},
                             {"Retry-After": "5"} if int(STATE["list_status"]) == 429 else None)
        if STATE["list_body"] is not None:
            return self.send(200, STATE["list_body"])
        q = parse_qs(u.query)
        mixed = STATE.get("list_mixed")   # position of the one request that belongs to another organisation
        first = datetime(2026, 12, 1, tzinfo=timezone.utc)
        items = [dict(r, organization_id=ORG + 1 if n == mixed else ORG, status="solved" if n % 5 == 0 else "open",
                      created_at="2026-11-01T00:00:00Z", updated_at=(first + timedelta(minutes=n)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      subject=f"{r['subject']} subject-marker-q7", recipient="address-marker-q7@example.com",
                      requester_id=777 + n % 2)
                 for n, r in enumerate(STATE["items"])]
        if "page[size]" not in q:
            size, page = min(int(q.get("per_page", ["100"])[0]), 100), int(q.get("page", ["1"])[0])
            if q.get("sort_order", ["asc"])[0] == "desc":
                items.reverse()
            more = page * size < len(items)
            body = {"requests": items[(page - 1) * size: page * size], "count": len(items), "previous_page": None,
                    "next_page": f"https://fake.zendesk.test/api/v2/organizations/{org}/requests.json?page={page + 1}" if more else None}
            if STATE["list_no_count"]:
                del body["count"]
            return self.send(200, body)
        size = min(int(q["page[size]"][0]), 100)
        start = int(q.get("page[after]", ["c0"])[0][1:])
        end = min(start + size, len(items))
        meta = {"has_more": end < len(items)}
        if end < len(items):
            meta["after_cursor"] = f"c{end}"
        return self.send(200, {"requests": items[start:end], "meta": meta, "links": {}})

    def do_DELETE(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        with LOCK:
            u, bearer = self.record()
            if not bearer:
                return self.send(401, {"error": "Couldn't authenticate you"})
            m = DELETE_PATH.match(u.path)
            if not m:
                return self.send(404, {"error": "InvalidEndpoint"})
            rid = int(m.group(1))
            if not any(i["id"] == rid for i in STATE["items"]):
                return self.send(404, {"error": "RecordNotFound", "description": "Not found"})
            STATE["items"] = [i for i in STATE["items"] if i["id"] != rid]
            STATE["comments"].pop(rid, None)
            self.send_response(204)
            self.end_headers()

    def redact(self, rid, cid):
        """rid is None when only the comment is named."""
        _, bearer = self.record()
        if not bearer:
            return self.send(401, {"error": "Couldn't authenticate you"})
        for ticket, thread in STATE["comments"].items():
            for c in thread:
                if c["id"] == cid and rid in (None, ticket):
                    c.update(body="[redacted]", plain_body="[redacted]", html_body="<p>[redacted]</p>")
                    return self.send(200, {"comment": c})
        return self.send(404, {"error": "RecordNotFound", "description": "Not found"})

    def do_PUT(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        with LOCK:
            m = REDACT_PATH.match(u.path)
            if m:
                return self.redact(int(m.group(1)) if m.group(1) else None, int(m.group(2) or m.group(3)))
            m = REQUEST_PATH.match(u.path)
            if not m:
                return self.send(404, {"error": "InvalidEndpoint"})
            rid = int(m.group(1))
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = None
            _, bearer = self.record(body)
            if not bearer:
                return self.send(401, {"error": "Couldn't authenticate you"})
            if STATE["refuse_put"]:
                return self.send(int(STATE["refuse_put"]), {"error": "RecordInvalid", "details": "simulated refusal, nothing stored"})
            item = next((i for i in STATE["items"] if i["id"] == rid and self.own(rid)), None)
            r = (body or {}).get("request") if isinstance(body, dict) else None
            text = ((r or {}).get("comment") or {}).get("body") if isinstance(r, dict) else None
            if item is None or not text:
                return self.send(404 if item is None else 422, {"error": "RecordNotFound" if item is None else "RecordInvalid"})
            _add_comment(STATE["comments"], rid, END_USER, text, True)
            if r.get("solved") is True:
                item["status"] = "solved"
            lose = STATE["lose_put_response"]
            if lose:
                return self.send(int(lose), {"error": "simulated lost response"})
            return self.send(200, {"request": item})

    def do_GET(self):
        u = urlparse(self.path)
        with LOCK:
            if u.path == "/_admin/log":
                return self.send(200, STATE["log"])
            if u.path == "/_admin/store":
                return self.send(200, STATE["items"])
            if u.path == "/healthz":
                return self.send(200, {"ok": True})
            if u.path == "/_admin/comments":
                return self.send(200, STATE["comments"])
            m = ORG_LIST_PATH.match(u.path)
            if m:
                return self.list_organization(int(m.group(1)))
            m = COMMENTS_PATH.match(u.path)
            if m:
                return self.list_comments(int(m.group(1)))
            m = REQUEST_PATH.match(u.path)
            if m:
                return self.show_request(int(m.group(1)))
            if u.path.startswith("/api/v2/tickets") or u.path.startswith("/api/v2/ticket_audits"):
                self.record()
                return self.send(403, {"error": "Forbidden", "description": "You do not have access to this page."})
            if u.path != "/api/v2/requests":
                return self.send(404, {"error": "InvalidEndpoint"})
            u, bearer = self.record()
            if not accept_ok(self.headers.get("Accept")):
                # Before authentication, as Zendesk does it.
                return self.send(415, {"error": "Unsupported Media Type"})
            if not bearer:
                return self.send(401, {"error": "Couldn't authenticate you"})
            q = parse_qs(u.query)
            items = [i for i in STATE["items"] if self.own(i["id"])]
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
            for f in r.get("custom_fields") or []:
                if f.get("id") in STATE["options"] and f.get("value") not in STATE["options"][f["id"]]:
                    return self.send(422, {"error": "RecordInvalid", "description": "Record validation errors",
                                           "details": {"base": [{"description": f"{f.get('value')} is not an option of field {f['id']}"}]}})
            rid = STATE["next_id"]
            STATE["next_id"] += 1
            item = _item(rid, r.get("subject") or "(no subject)", r["comment"]["body"],
                         list(r.get("custom_fields") or []))
            if r.get("priority"):
                item["priority"] = r["priority"]
            if STATE["per_login"]:
                STATE["login"][rid] = self.entry["token"]
                _add_comment(STATE["comments"], rid, END_USER, r["comment"]["body"], True)
            STATE["items"].insert(0, item)   # newest first, so a walk must page to older items
            return self.send(201, {"request": item})


if __name__ == "__main__":
    reset({})
    ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 8080), H).serve_forever()
