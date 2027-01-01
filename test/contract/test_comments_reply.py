#!/usr/bin/env python3
"""Offline contract test for the ZendeskRequestConversation and ZendeskRequestReply kinds. Fake values only.

It needs no cluster. It renders the chart with both kinds enabled, takes the jq programs, queries and
pagination exactly as the RestDefinitions carry them, and plays the part of rest-dynamic-controller
against test/e2e/fake_zendesk.py: GET the comments with the declared queries, PUT the reply built by the
declared requestTransform, walk the declared observe. What it proves is the DECLARATION (the projection,
the request body allowlist, the bearer header, the correlation). What it cannot prove is
rest-dynamic-controller itself; test/e2e/cases.py does that on a kind cluster. jq is the C jq; the
controller runs gojq. The programs use no feature on which the two differ, and the e2e confirms it.

Usage: python3 -I test/contract/test_comments_reply.py     (needs helm, jq, PyYAML)
Exit status 0 only if every check holds.
"""
import json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request as U
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TOKEN = "fake-token-for-fake-zendesk"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  <-- {detail}"))


def render(*sets):
    """helm template of a stamped copy of the chart (as charts.yaml stamps it), returns {kind/name: doc}."""
    tmp = tempfile.mkdtemp()
    try:
        dst = os.path.join(tmp, "zk")
        shutil.copytree(os.path.join(ROOT, "helm", "zendesk-kog"), dst)
        cp = os.path.join(dst, "Chart.yaml")
        text = open(cp).read().replace("CHART_VERSION", "0.0.0")
        open(cp, "w").write(text)
        args = ["helm", "template", "t", dst, "-f", os.path.join(dst, "ci", "render-values.yaml")]
        for s in sets:
            args += ["--set", s]
        r = subprocess.run(args, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit("helm template failed: " + r.stderr)
        out = r.stdout
    finally:
        shutil.rmtree(tmp)
    docs = {}
    for d in yaml.safe_load_all(out):
        if d and d.get("kind") in ("RestDefinition", "ConfigMap"):
            docs[d["metadata"]["name"] if d["kind"] == "RestDefinition" else "cm/" + d["metadata"]["name"]] = d
    return docs


def jq(program, value):
    r = subprocess.run(["jq", "-c", program], input=json.dumps(value), capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"jq failed: {r.stderr}\n{program}")
    return json.loads(r.stdout)


class Fake:
    def __init__(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]; s.close()
        self.p = subprocess.Popen([sys.executable, "-I", os.path.join(ROOT, "test", "e2e", "fake_zendesk.py"), str(self.port)])
        for _ in range(50):
            try:
                self.admin("GET", "/healthz"); return
            except Exception:
                time.sleep(0.2)
        raise SystemExit("fake did not start")

    def admin(self, method, path, body=None):
        req = U.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                        data=json.dumps(body).encode() if body is not None else None,
                        headers={"Content-Type": "application/json"})
        with U.urlopen(req, timeout=10) as r:
            return json.load(r)

    def call(self, method, path, query=None, body=None, token=TOKEN):
        qs = ("?" + "&".join(f"{U.quote(k, safe='')}={U.quote(str(v), safe='')}" for k, v in query)) if query else ""
        # what rest-dynamic-controller sends: Accept JSON, the end user's bearer, a JSON body on writes
        h = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        if body is not None:
            h["Content-Type"] = "application/json"
        req = U.Request(f"http://127.0.0.1:{self.port}{path}{qs}", method=method, headers=h,
                        data=json.dumps(body).encode() if body is not None else None)
        with U.urlopen(req, timeout=10) as r:
            return json.load(r)

    def stop(self):
        self.p.terminate()


def queries(verb_obj):
    return [(q["name"], q["value"]) for q in verb_obj.get("queries", [])]


def read_comments(fake, rd, rid):
    """The get verb: one GET with the declared queries, then the declared responseTransform."""
    verb = rd["spec"]["resource"]["verbsDescription"][0]
    assert verb["action"] == "get"
    page = fake.call("GET", verb["path"].replace("{request_id}", str(rid)), queries(verb))
    return jq(verb["responseTransform"]["inline"], page)


def observe_reply(fake, rd, rid, reference):
    """The dispatch's correlation observe: walk the declared pagination; return (matches, pages)."""
    verb = rd["spec"]["resource"]["verbsDescription"][0]
    corr = verb["correlation"]
    obs = corr["observe"]
    pg = obs["pagination"]["continuationToken"]
    path = obs["path"].replace("{request_id}", str(rid))
    matches, pages, after = [], 0, None
    while True:
        q = queries(obs) + ([(pg["request"]["tokenPath"], after)] if after else [])
        page = fake.call("GET", path, q)
        pages += 1
        for item in page[obs["itemsPath"]]:
            it = jq(obs["responseTransform"]["inline"], item)
            if it.get(corr["echoedAt"].lstrip(".")) == reference:
                matches.append(it)
        meta = page["meta"]
        if not meta.get("has_more"):
            return matches, pages
        if pages >= pg["maxPages"]:
            raise SystemExit("page cap reached: an error, never absence")
        after = meta["after_cursor"]


def dispatch_reply(fake, rd, rid, spec):
    """The dispatch verb: requestTransform over the flat spec (minus the path parameter), then the PUT."""
    verb = rd["spec"]["resource"]["verbsDescription"][0]
    assert verb["action"] == "dispatch" and verb["method"] == "PUT"
    body = jq(verb["requestTransform"]["inline"], spec)
    fake.call("PUT", verb["path"].replace("{request_id}", str(rid)), body=body)
    return body


def main():
    docs = render("restDefinitions.conversation.enabled=true", "restDefinitions.reply.enabled=true")
    comments_rd, reply_rd = docs["t-conversation"], docs["t-reply"]

    # ---- the OAS assets parse, and carry what oasgen-provider's generation checks look for ----------
    # (a document that does not parse reaches the cluster as a RestDefinition that never becomes Ready)
    oas = {n: yaml.safe_load(docs["cm/t-" + n]["data"][n + ".yaml"]) for n in ("conversation", "reply")}
    check("oas: both documents parse as YAML and name the instance", all(
        d["servers"][0]["url"] == "https://example.zendesk.com" and "bearerAuth" in d["components"]["securitySchemes"]
        for d in oas.values()))
    for rd, name in ((comments_rd, "conversation"), (reply_rd, "reply")):
        doc = oas[name]
        verb = rd["spec"]["resource"]["verbsDescription"][0]
        op = doc["paths"][verb["path"]][verb["method"].lower()]
        check(f"oas: {name} verb {verb['method']} {verb['path']} is declared with its path parameter",
              any(p["name"] == "request_id" and p["in"] == "path" and p["required"] for p in op["parameters"]), op)
    schemas = oas["conversation"]["components"]["schemas"]["RequestComments"]["properties"]
    check("oas: conversation status fields exist in the response schema",
          all(f in schemas for f in comments_rd["spec"]["resource"]["additionalStatusFields"]), list(schemas))
    rs = oas["reply"]["components"]["schemas"]
    corr = reply_rd["spec"]["resource"]["verbsDescription"][0]["correlation"]
    check("oas: reply fromSpec is a body property and echoedAt an item property",
          corr["fromSpec"] in rs["ReplyInput"]["properties"] and corr["echoedAt"].lstrip(".") in rs["ReplyComment"]["properties"])
    check("oas: reply status fields exist on the comment item",
          all(f in rs["ReplyComment"]["properties"] for f in reply_rd["spec"]["resource"]["additionalStatusFields"]))
    check("oas: reply body requires body and reference", set(rs["ReplyInput"]["required"]) == {"body", "reference"})
    fake = Fake()
    try:
        # ---- the comments projection ------------------------------------------------------------
        fake.admin("POST", "/_admin/reset", {"fill": 3, "comments": {"1000": [
            {"author_id": 777, "body": "My printer is on fire"},
            {"author_id": 888, "body": "Have you tried turning it off?"},
            {"author_id": 888, "body": "internal note", "public": False},
            {"author_id": 777, "body": "Yes.\n\n[krateo-ref: r-1]"}]}})
        st = read_comments(fake, comments_rd, 1000)
        check("comments: public only, oldest first", [c["body"] for c in st["comments"]] ==
              ["My printer is on fire", "Have you tried turning it off?", "Yes."], st)
        check("comments: author role requester/other/requester",
              [c["author_role"] for c in st["comments"]] == ["requester", "other", "requester"], st)
        check("comments: id, author_id and created_at are projected, nothing else",
              all(set(c) == {"id", "author_id", "author_role", "body", "created_at"} for c in st["comments"]), st)
        check("comments: count, not truncated", st["comment_count"] == 3 and st["truncated"] is False, st)
        check("comments: the reply reference line is stripped from the body",
              "krateo-ref" not in json.dumps(st), st)

        # ---- the cap, and a thread longer than one page ----------------------------------------
        fake.admin("POST", "/_admin/reset", {"fill": 3, "comment_fill": {"1000": 120}})
        st = read_comments(fake, comments_rd, 1000)
        check("comments: capped at the last 50, truncated", st["comment_count"] == 50 and st["truncated"] is True, st["comment_count"])
        check("comments: the 50 are the NEWEST, oldest first",
              st["comments"][0]["body"] == "comment 70" and st["comments"][-1]["body"] == "comment 119",
              [st["comments"][0]["body"], st["comments"][-1]["body"]])
        check("comments: role is unknown when the opening comment was not read",
              {c["author_role"] for c in st["comments"]} == {"unknown"})
        small = render("restDefinitions.conversation.enabled=true", "restDefinitions.conversation.maxComments=5")["t-conversation"]
        st = read_comments(fake, small, 1000)
        check("comments: maxComments is a value", st["comment_count"] == 5 and st["comments"][-1]["body"] == "comment 119", st["comment_count"])
        fake.admin("POST", "/_admin/reset", {"fill": 3, "comment_fill": {"1000": 7}})
        st = read_comments(fake, small, 1000)
        check("comments: more than the cap but one page: truncated, roles still known",
              st["truncated"] is True and {c["author_role"] for c in st["comments"]} == {"requester", "other"}, st)
        # the transform itself keeps public comments only, whatever the server sent
        raw = {"comments": [{"id": 1, "author_id": 7, "body": "a", "public": True, "created_at": "2026-01-01T00:00:01Z"},
                            {"id": 2, "author_id": 8, "body": "secret", "public": False, "created_at": "2026-01-01T00:00:02Z"}],
               "meta": {"has_more": False}}
        out = jq(comments_rd["spec"]["resource"]["verbsDescription"][0]["responseTransform"]["inline"], raw)
        check("comments: a non-public comment is dropped by the transform too", [c["id"] for c in out["comments"]] == [1], out)

        # ---- the reply: body allowlist, correlation, at-most-once ------------------------------
        fake.admin("POST", "/_admin/reset", {"fill": 3, "comments": {"1000": [{"author_id": 777, "body": "opening"}]}})
        spec = {"body": "Thanks, that fixed it.", "reference": "uid-0001", "configurationRef": {"name": "x", "namespace": "y"}}
        m, _ = observe_reply(fake, reply_rd, 1000, "uid-0001")
        check("reply: absent before it is sent", m == [], m)
        sent = dispatch_reply(fake, reply_rd, 1000, spec)
        m, _ = observe_reply(fake, reply_rd, 1000, "uid-0001")
        check("reply: found by its reference after it is sent (so it is never sent again)", len(m) == 1 and "id" in m[0], m)
        put = [e for e in fake.admin("GET", "/_admin/log") if e["method"] == "PUT"]
        check("reply: exactly one PUT", len(put) == 1, len(put))
        b = put[0]["body"]
        check("reply: body allowlist - top level is only `request`", set(b) == {"request"}, b)
        check("reply: body allowlist - request is only `comment` (solved omitted unless true)", set(b["request"]) == {"comment"}, b)
        check("reply: body allowlist - comment is only `body`", set(b["request"]["comment"]) == {"body"}, b)
        check("reply: comment text is the reply plus the reference line",
              b["request"]["comment"]["body"] == "Thanks, that fixed it.\n\n[krateo-ref: uid-0001]", b)
        check("reply: the PUT went to the request's own path", put[0]["path"] == "/api/v2/requests/1000", put[0]["path"])
        st = read_comments(fake, comments_rd, 1000)
        check("reply: the conversation shows it, without the reference line",
              st["comments"][-1]["body"] == "Thanks, that fixed it.", st["comments"][-1])
        spec2 = {"body": "Closing this.", "reference": "uid-0002", "solved": True}
        dispatch_reply(fake, reply_rd, 1000, spec2)
        dispatch_reply(fake, reply_rd, 1000, {"body": "again", "reference": "uid-0003", "solved": False})
        put = [e for e in fake.admin("GET", "/_admin/log") if e["method"] == "PUT"]
        b2, b3 = put[1]["body"], put[2]["body"]
        check("reply: solved:true is sent with the comment, nothing else added",
              set(b2["request"]) == {"comment", "solved"} and b2["request"]["solved"] is True and set(b2["request"]["comment"]) == {"body"}, b2)
        check("reply: solved:false is not sent", set(b3["request"]) == {"comment"}, b3)
        # nothing outside the spec's three fields can reach the body, however the spec is dressed
        wide = {"body": "x", "reference": "uid-0004", "requester": {"name": "evil"}, "status": "closed",
                "additional_collaborators": ["a@example.com"], "public": False, "author_id": 1}
        wb = jq(reply_rd["spec"]["resource"]["verbsDescription"][0]["requestTransform"]["inline"], wide)
        check("reply: extra spec properties never reach the body", set(wb) == {"request"} and set(wb["request"]) == {"comment"} and set(wb["request"]["comment"]) == {"body"}, wb)

        # ---- the credential: the end user's bearer, and nothing else ---------------------------
        log = fake.admin("GET", "/_admin/log")
        check("auth: every call carries the end-user bearer token and no other credential header",
              all(e["auth_scheme"] == "Bearer" and e["token"] == TOKEN and
                  not ({"cookie", "x-api-key", "proxy-authorization"} & set(e["headers"])) for e in log), log[:1])
        check("auth: a call without the bearer is refused (the fake would 401)",
              _status(fake, None) == 401)
    finally:
        fake.stop()
    ok = all(RESULTS)
    print(f"{sum(RESULTS)}/{len(RESULTS)} checks passed")
    return 0 if ok else 1


def _status(fake, token):
    req = U.Request(f"http://127.0.0.1:{fake.port}/api/v2/requests/1000/comments", headers={"Accept": "application/json"})
    try:
        U.urlopen(req, timeout=10)
    except urllib.error.HTTPError as e:
        return e.code
    return 200


if __name__ == "__main__":
    sys.exit(main())
