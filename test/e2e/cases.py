#!/usr/bin/env python3
"""Drive the zendesk-kog plugin-free e2e cases against the fake Zendesk. Fake values only.

Usage: cases.py <case>... | all     (env: KC kubeconfig file, CTX its context, NS the fake's namespace)
See README.md in this directory for the setup.
Each case: reset the fake, apply one ZendeskRequest, wait until it settles, then read the fake's
call log. Page-request counts are MEASURED from that log, never derived.
"""
import json, os, subprocess, sys, time, urllib.request as U

KC, CTX, NS = os.environ["KC"], os.environ["CTX"], os.environ["NS"]
# FORCE_CURSOR=1: the fake's TEST-ONLY deviation (cursor mode without page[size]). Used to measure the
# controller's walk on a release that cannot send page[size]; such results say nothing about Zendesk.
FORCE = os.environ.get("FORCE_CURSOR") == "1"
PORT = 18080
GROUP = "zendesk.ogen.krateo.io"


def k(*args, inp=None, check=True):
    r = subprocess.run(["kubectl", "--kubeconfig", KC, "--context", CTX, *args],
                       input=inp, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit(f"kubectl {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def admin(method, path, body=None):
    req = U.Request(f"http://127.0.0.1:{PORT}{path}", method=method,
                    data=json.dumps(body).encode() if body is not None else None,
                    headers={"Content-Type": "application/json"})
    with U.urlopen(req, timeout=10) as r:
        return json.load(r)


def cr(name, token, orphan=True, **spec):
    # deletion-policy orphan: a ZendeskRequest's Delete never calls Zendesk, so orphan states what
    # deletion does, and it lets a CR held at CreateOutcomeUnknown be deleted between cases (the
    # create-recovery gate otherwise blocks its Delete too; oasgen-provider #740). The token cases
    # run WITHOUT it, because deletability under the default policy is what they measure.
    meta = {"name": name, "namespace": NS}
    if orphan:
        meta["annotations"] = {"krateo.io/deletion-policy": "orphan"}
    body = {"apiVersion": f"{GROUP}/v2", "kind": "ZendeskRequest",
            "metadata": meta,
            "spec": {"configurationRef": {"name": "e2e", "namespace": NS},
                     "subject": f"e2e {name}", "description": f"filed by case {name}",
                     "krateo_reference": token, **spec}}
    k("apply", "-f", "-", inp=json.dumps(body))


def conds(name):
    o = json.loads(k("-n", NS, "get", f"zendeskrequests.{GROUP}", name, "-o", "json"))
    return o, {c["type"]: c for c in (o.get("status") or {}).get("conditions", [])}


def settle(name, want_ready, timeout=240):
    """Wait for Ready=True (want_ready) or for a non-Ready state that has stopped changing."""
    t0, last, stable = time.time(), None, 0
    while time.time() - t0 < timeout:
        o, c = conds(name)
        ready = c.get("Ready", {})
        sig = (ready.get("status"), ready.get("reason"), ready.get("message"),
               (c.get("Synced") or {}).get("message"))
        if want_ready and ready.get("status") == "True":
            return o, c
        stable = stable + 1 if sig == last else 0
        last = sig
        if not want_ready and stable >= 6 and time.time() - t0 > 90:
            return o, c
        time.sleep(5)
    return conds(name)


def calls():
    log = admin("GET", "/_admin/log")
    gets = [e for e in log if e["method"] == "GET"]
    posts = [e for e in log if e["method"] == "POST"]
    return log, gets, posts


def first_walk_pages(gets):
    """Pages in the FIRST walk: requests up to and including the first one without page[after]
    that is followed by another without page[after] (a new walk starts at page 1)."""
    n = 0
    for i, e in enumerate(gets):
        if i and "page[after]" not in e["query"]:
            break
        n += 1
    return n


CASES = {
    # name: (reset config, token, expect_ready, expect_posts, expect_first_walk_pages)
    "p1-found":        ({"fill": 250, "refs": {"5": "tok-p1"}}, "tok-p1", True, 0, 1),
    "p2-found":        ({"fill": 250, "refs": {"150": "tok-p2"}}, "tok-p2", True, 0, 2),
    "absent-final-absent":  ({"fill": 250, "final": "absent"}, "tok-new-a", True, 1, 3),
    "absent-final-null":    ({"fill": 250, "final": "null"}, "tok-new-n", True, 1, 3),
    "absent-final-present": ({"fill": 250, "final": "present"}, "tok-new-p", True, 1, 3),
    "contradiction":   ({"fill": 250, "contradict_at_page": 2}, "tok-contra", False, 0, 2),
    "cap":             ({"fill": 250}, "tok-cap", False, 0, None),   # run with listMaxPages=2
    # Fire-once: Zendesk files the request but the response is lost (500). The controller must not
    # POST again: exactly one POST, then Ready=False, reason CreateOutcomeUnknown (oasgen-provider
    # 0.76.0+, #747). Held LOST_HOLD seconds after settling, so a late retry is counted too.
    "lost-response":   ({"fill": 250, "lose_post_response": 500}, "tok-lost", False, 1, None),
    # The same, as a transport error: stored, then the connection closes with no status line.
    "lost-connection": ({"fill": 250, "drop_post_connection": True}, "tok-drop", False, 1, None),
    # A true refusal: 422 and NOTHING stored. Retrying is right (oasgen-provider's
    # CreateNotCommitted branch); the assertion is that no copy of the request exists anywhere,
    # whatever the number of POSTs (want_posts None = at least one).
    "refused":         ({"fill": 250, "refuse_post": 422}, "tok-refused", False, None, None),
    # The same with 401, an expired or revoked end-user token: Zendesk did nothing. Measured to
    # show which branch a 401 takes (oasgen-provider classifies only 400/422 as refused).
    "unauthorized":    ({"fill": 250, "refuse_post": 401}, "tok-unauth", False, None, None),
    # 403, no rate-limit headers: a permanent denial (oasgen-provider #783 classifies it as
    # AuthorizationDenied, no retry). 401 is a rotation in flight, a different branch.
    "forbidden":       ({"fill": 250, "refuse_post": 403}, "tok-forbid", False, None, None),
}

# Seconds the lost-response case keeps counting POSTs after the CR has settled.
LOST_HOLD = int(os.environ.get("LOST_HOLD", "120"))


def run(name):
    cfg, token, want_ready, want_posts, want_pages = CASES[name]
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {**cfg, "force_cursor": FORCE})
    cr(name, token)
    o, c = settle(name, want_ready)
    lost = cfg.get("lose_post_response") or cfg.get("drop_post_connection")
    if lost:
        time.sleep(LOST_HOLD)
        o, c = conds(name)
    log, gets, posts = calls()
    ready = c.get("Ready", {})
    res = {
        "case": name, "force_cursor": FORCE, "ready": ready.get("status"), "reason": ready.get("reason"),
        "message": (ready.get("message") or "")[:300],
        "gets": len(gets), "posts": len(posts), "first_walk_pages": first_walk_pages(gets),
        "page_size_on_every_get": all(e["query"].get("page[size]") == ["100"] for e in gets),
        "bearer_on_every_call": all(e["bearer"] for e in log),
        "post_bodies": [e.get("body") for e in posts],
        "synced": {kk: (c.get("Synced") or {}).get(kk) for kk in ("status", "reason", "message")},
        "post_codes_note": "fake answers 422 to any body without request.comment.body",
        "status": {kk: v for kk, v in (o.get("status") or {}).items() if kk != "conditions"},
        "annotations": {kk: v for kk, v in o["metadata"].get("annotations", {}).items()
                        if kk.startswith("krateo.io/dispatch")},
    }
    checks = {
        "ready": (ready.get("status") == "True") == want_ready,
        "requester_id": not want_ready or not ready.get("status") == "True" or res["status"].get("requester_id") == 777,
        "posts": len(posts) >= 1 if want_posts is None else len(posts) == want_posts,
        "pages": want_pages is None or res["first_walk_pages"] == want_pages,
        "page_size": res["page_size_on_every_get"],
        "bearer": res["bearer_on_every_call"],
    }
    if want_posts and posts:
        b = (posts[0].get("body") or {}).get("request") or {}
        refs = [f for f in b.get("custom_fields", []) if f.get("id") == 31750115749148]
        checks["envelope"] = bool(refs) and refs[0].get("value") == token and b.get("subject", "").startswith("[e2e] ")
    if want_posts and not posts:
        checks["envelope"] = False
    if cfg.get("refuse_post"):
        stored = admin("GET", "/_admin/store")
        items = stored if isinstance(stored, list) else stored.get("items", [])
        checks["nothing_stored"] = not any(any(f.get("value") == token for f in i.get("custom_fields", [])) for i in items)
    if lost:
        checks["outcome_unknown"] = ready.get("reason") == "CreateOutcomeUnknown"
    if want_ready:
        checks["html_url"] = str(res["status"].get("html_url", "")).endswith(f"/hc/requests/{res['status'].get('id')}")
    res["checks"] = checks
    res["pass"] = all(checks.values())
    print(json.dumps(res))
    return res["pass"]


# ---- token cases: a revoked end-user token, recovered by rotating the token Secret ----
TOKEN_OK = "fake-token-for-fake-zendesk"     # what install.sh puts in the Secret
TOKEN_REVOKED = "fake-token-revoked-e2e"     # the fake answers 401 to this one
TOKEN_HOLD = int(os.environ.get("TOKEN_HOLD", "90"))


def set_token(value):
    k("-n", NS, "apply", "-f", "-", inp=json.dumps({
        "apiVersion": "v1", "kind": "Secret", "metadata": {"name": "zendesk-request-token", "namespace": NS},
        "type": "Opaque", "stringData": {"access_token": value}}))


def stored_copies(token):
    stored = admin("GET", "/_admin/store")
    items = stored if isinstance(stored, list) else stored.get("items", [])
    return sum(any(f.get("value") == token for f in i.get("custom_fields", [])) for i in items)


def delete_default_policy(name, timeout=90):
    """Delete with the DEFAULT deletion policy (no orphan) and time it. Must finish."""
    t0 = time.time()
    r = subprocess.run(["kubectl", "--kubeconfig", KC, "--context", CTX, "-n", NS, "delete",
                        f"zendeskrequests.{GROUP}", name, "--wait=true", f"--timeout={timeout}s"],
                       capture_output=True, text=True)
    gone = "NotFound" in subprocess.run(["kubectl", "--kubeconfig", KC, "--context", CTX, "-n", NS, "get",
                                         f"zendeskrequests.{GROUP}", name], capture_output=True, text=True).stderr
    return {"deleted": r.returncode == 0 and gone, "seconds": round(time.time() - t0, 1)}


def split_posts(log):
    posts = [e for e in log if e["method"] == "POST" and e["path"] == "/api/v2/requests"]
    return [e for e in posts if e.get("revoked")], [e for e in posts if not e.get("revoked")]


def token_case(name):
    """revoked-on-post / revoked-on-all: the token lapses, then is rotated back.
    revoked-delete: the token stays revoked and the CR is deleted mid-failure."""
    on = "all" if name == "revoked-on-all" else "post"
    token = f"tok-{name}"
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    set_token(TOKEN_REVOKED)
    try:
        admin("POST", "/_admin/reset", {"fill": 250, "force_cursor": FORCE,
                                        "revoked_bearer": TOKEN_REVOKED, "revoked_on": on})
        cr(name, token, orphan=False)
        time.sleep(TOKEN_HOLD)
        _, c = conds(name)
        ready = c.get("Ready", {})
        rejected, accepted = split_posts(admin("GET", "/_admin/log"))
        during = {"ready": ready.get("status"), "reason": ready.get("reason"),
                  "message": (ready.get("message") or "")[:300], "rejected_posts": len(rejected),
                  "accepted_posts": len(accepted), "stored": stored_copies(token)}
        checks = {"not_ready_during": ready.get("status") != "True",
                  "not_held_unknown": ready.get("reason") != "CreateOutcomeUnknown",
                  "nothing_stored_during": during["stored"] == 0,
                  # on post: the create is retried (#793); on all: the lookup fails first, so no create
                  "attempts": len(rejected) >= 2 if on == "post" else len(rejected) == 0}
        res = {"case": name, "revoked_on": on, "during": during}
        if name == "revoked-delete":
            res["delete"] = delete_default_policy(name)
            checks["deletable_while_failing"] = res["delete"]["deleted"]
            checks["nothing_stored_after"] = stored_copies(token) == 0
        else:
            set_token(TOKEN_OK)
            t0 = time.time()
            o, c = settle(name, True, timeout=300)
            ready = c.get("Ready", {})
            rejected2, accepted2 = split_posts(admin("GET", "/_admin/log"))
            res["after_rotation"] = {"ready": ready.get("status"), "reason": ready.get("reason"),
                                     "seconds_to_ready": round(time.time() - t0, 1),
                                     "accepted_posts": len(accepted2), "stored": stored_copies(token)}
            checks["ready_after_rotation"] = ready.get("status") == "True"
            checks["exactly_one_copy"] = res["after_rotation"]["stored"] == 1
            checks["one_accepted_post"] = len(accepted2) == 1
            res["delete"] = delete_default_policy(name)
            checks["deletable"] = res["delete"]["deleted"]
    finally:
        set_token(TOKEN_OK)
    res["checks"] = checks
    res["pass"] = all(checks.values())
    print(json.dumps(res))
    return res["pass"]


def controller_resync():
    """(start epoch, resync seconds) of the running request controller, from its own 'Starting.' log line.
    The informer resync is global to the controller, so a re-probe lands on start + n * resync."""
    import datetime as dt
    out = k("-n", "krateo-system", "logs", "deploy/zendesk-kog-request-controller")
    for line in out.splitlines():
        if '"msg":"Starting."' in line:
            j = json.loads(line)
            ts = dt.datetime.fromisoformat(j["timestamp"][:26].rstrip("Z") + "+00:00").timestamp()
            return ts, j["resyncInterval"] / 1e9
    raise SystemExit("controller 'Starting.' line not found")


def forbidden_delete(name):
    """403 (no rate-limit headers) with the default deletion policy: AuthorizationDenied after exactly
    ONE POST before the first resync boundary; the controller re-probes a denied verb at each resync
    (a credential rotation clears a 403 without a spec change), so every later POST must land on a
    resync tick (start + n * resync, +- TOL), at most one per tick, and none in between. The resync is
    set explicitly by the CI install (RESYNC_SECONDS) and checked against what the controller reports."""
    TOL = 5.0
    token = "tok-forbidden-delete"
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"fill": 250, "force_cursor": FORCE, "refuse_post": 403})
    cr(name, token, orphan=False)
    _, c = settle(name, False)
    time.sleep(TOKEN_HOLD)
    _, c = conds(name)
    ready = c.get("Ready", {})
    log, gets, posts = calls()
    now = time.time()
    start, resync = controller_resync()
    want = os.environ.get("RESYNC_SECONDS")
    ptimes = sorted(e["t"] for e in posts)
    ticks = lambda t: round((t - start) / resync)
    off_tick = [round(t - (start + ticks(t) * resync), 1) for t in ptimes[1:]]
    first_boundary = start + (int((ptimes[0] - start) // resync) + 1) * resync if ptimes else None
    before_boundary = sum(1 for t in ptimes if first_boundary and t < first_boundary - TOL)
    elapsed_ticks = [n for n in range(1, 10_000) if ptimes and ptimes[0] + TOL < start + n * resync <= now - TOL]
    res = {"case": name, "ready": ready.get("status"), "reason": ready.get("reason"),
           "message": (ready.get("message") or "")[:300], "posts": len(posts),
           "stored": stored_copies(token), "resync_seconds": resync,
           "post_offsets_from_start": [round(t - start, 1) for t in ptimes],
           "later_post_offsets_from_tick": off_tick, "ticks_elapsed_after_first_post": len(elapsed_ticks)}
    res["delete"] = delete_default_policy(name)
    checks = {"authorization_denied": ready.get("reason") == "AuthorizationDenied",
              "resync_is_the_configured_one": want is not None and resync == float(want),
              "exactly_one_post_before_first_resync": before_boundary == 1,
              "later_posts_on_ticks": all(abs(o) <= TOL for o in off_tick),
              "one_post_per_elapsed_tick": len(ptimes) - 1 == len(elapsed_ticks),
              "nothing_stored": res["stored"] == 0, "deletable": res["delete"]["deleted"]}
    res["checks"] = checks
    res["pass"] = all(checks.values())
    print(json.dumps(res))
    return res["pass"]


def refused_trace(name):
    """422, nothing stored, held a FIXED 150 s: POST times from the fake, and the CR's
    resourceVersion sampled every 2 s, so a re-enqueue between bursts can be tied to a status write.
    A burst boundary is a gap SHORTER than the previous one (the backoff doubles 1,2,4,8,16 s).
    That rule cannot see a restart from a CAPPED backoff (equal gaps): fine for this 150 s hold, as
    the cap (MAX_ERROR_RETRY_INTERVAL, 90 s) is not reached; re-check it before using a longer hold."""
    token = "tok-refused-trace"
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"fill": 250, "force_cursor": FORCE, "refuse_post": 422})
    cr(name, token)
    t0, rvs = time.time(), []
    while time.time() - t0 < 150:
        o = json.loads(k("-n", NS, "get", f"zendeskrequests.{GROUP}", name, "-o", "json", check=False) or "{}")
        rv = (o.get("metadata") or {}).get("resourceVersion")
        if rv and (not rvs or rvs[-1][1] != rv):
            rvs.append((round(time.time() - t0, 1), rv))
        time.sleep(2)
    posts = [e["t"] - t0 for e in admin("GET", "/_admin/log") if e["method"] == "POST" and "t" in e]
    gaps = [round(b - a, 1) for a, b in zip(posts, posts[1:])]
    bursts = 1 + sum(1 for g0, g1 in zip(gaps, gaps[1:]) if g1 < g0 * 0.75) if posts else 0
    res = {"case": name, "posts": len(posts), "bursts": bursts, "post_times": [round(p, 1) for p in posts],
           "gaps": gaps, "rv_changes": rvs, "stored": stored_copies(token)}
    res["checks"] = {"nothing_stored": res["stored"] == 0}
    res["pass"] = all(res["checks"].values())
    print(json.dumps(res))
    return res["pass"]


QUEUE_FIELD = 31750999999001   # the fake's "Krateo queue" field id; install with queue.fieldId=this


def queue_case(name):
    """Needs the chart installed with restDefinitions.request.queue.fieldId=QUEUE_FIELD.
    One CR with spec.queue and one without: the POST body carries the queue custom field only for the
    first, and status.queue reads it back from the stored request's custom_fields."""
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"fill": 20, "force_cursor": FORCE})
    cr("queue-set", "tok-queue-set", queue="openstack-support")
    o, c = settle("queue-set", True)
    cr("queue-none", "tok-queue-none")
    o2, c2 = settle("queue-none", True)
    _, _, posts = calls()

    def fields(token):
        for p in posts:
            r = (p.get("body") or {}).get("request") or {}
            if any(f.get("value") == token for f in r.get("custom_fields", [])):
                return r.get("custom_fields", [])
        return None
    fs, fn = fields("tok-queue-set"), fields("tok-queue-none")
    checks = {
        "ready_set": (c.get("Ready") or {}).get("status") == "True",
        "ready_none": (c2.get("Ready") or {}).get("status") == "True",
        "two_posts": len(posts) == 2,
        "post_carries_queue": fs is not None and {"id": QUEUE_FIELD, "value": "openstack-support"} in fs,
        "post_without_queue_omits_field": fn is not None and all(f.get("id") != QUEUE_FIELD for f in fn),
        "read_back": (o.get("status") or {}).get("queue") == "openstack-support",
        "no_read_back_when_unset": "queue" not in (o2.get("status") or {}),
    }
    res = {"case": name, "post_custom_fields": [fs, fn], "status_queue": [(o.get("status") or {}).get("queue"),
           (o2.get("status") or {}).get("queue")], "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    return res["pass"]


def comments_case(name):
    """The read-only comments kind. Needs the chart installed with restDefinitions.comments.enabled=true.
    Four requests: 120 comments (one page of 100 + has_more), 3 comments (has_more false), a foreign
    request (Zendesk answers 404: the CR must not become Ready and carry no comments), and the whole
    log must show GETs only (the kind never writes to Zendesk) and only the end-user bearer."""
    CG = "zendeskrequestcomments"
    k("-n", NS, "delete", f"{CG}.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"comments": {4242: 120, 4444: 3}, "foreign": [4343]})

    def make(cr_name, rid):
        k("apply", "-f", "-", inp=json.dumps({
            "apiVersion": f"{GROUP}/v1", "kind": "ZendeskRequestComments",
            "metadata": {"name": cr_name, "namespace": NS,
                         "annotations": {"krateo.io/deletion-policy": "orphan"}},
            "spec": {"configurationRef": {"name": "e2e-comments", "namespace": NS}, "request_id": rid}}))

    def get(cr_name):
        o = json.loads(k("-n", NS, "get", f"{CG}.{GROUP}", cr_name, "-o", "json"))
        return o, {c["type"]: c for c in (o.get("status") or {}).get("conditions", [])}

    def wait_ready(cr_name, timeout=240):
        t0 = time.time()
        while time.time() - t0 < timeout:
            o, c = get(cr_name)
            if (c.get("Ready") or {}).get("status") == "True" and (o.get("status") or {}).get("comments") is not None:
                return o, c
            time.sleep(5)
        return get(cr_name)

    make("many", 4242)
    make("few", 4444)
    make("foreign", 4343)
    big, _ = wait_ready("many")
    few, _ = wait_ready("few")
    time.sleep(45)   # let the foreign CR retry a few times so the 404 is the settled answer
    foreign, fc = get("foreign")
    log, gets, posts = calls()
    st = (big.get("status") or {})
    cs = st.get("comments") or []
    blob = json.dumps([big.get("status"), few.get("status"), foreign.get("status")])
    checks = {
        "page_of_100": len(cs) == 100,
        "has_more_true_when_cut": st.get("has_more") is True,
        "newest_first": bool(cs) and cs[0].get("body") == "comment 119",
        "few_complete": len((few.get("status") or {}).get("comments") or []) == 3
                        and (few.get("status") or {}).get("has_more") is False,
        "fields_only": all(set(x) <= {"id", "author_id", "body", "public", "created_at"} for x in cs),
        "no_pii": not any(w in blob for w in ("secret@example.test", "Secret Name", "leak.txt", "html")),
        "foreign_not_ready": (fc.get("Ready") or {}).get("status") != "True",
        "foreign_no_comments": not (foreign.get("status") or {}).get("comments"),
        "read_only_no_posts": len(posts) == 0 and all(e["method"] == "GET" for e in log),
        "bearer_on_every_call": all(e["bearer"] for e in log),
        "page_size_and_sort": all(e["query"].get("page[size]") == ["100"] and e["query"].get("sort_order") == ["desc"]
                                  for e in gets if e["path"].endswith("/comments")),
    }
    res = {"case": name, "n_comments": len(cs), "foreign_ready": (fc.get("Ready") or {}).get("message"),
           "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    k("-n", NS, "delete", f"{CG}.{GROUP}", "--all", "--wait=true", "--timeout=120s", check=False)  # none left to hold the RD finalizer
    return res["pass"]


def history_case(name):
    """The status-history kind against snowplow + authn on kind (test/e2e/history.sh).
    Proves, end to end:
      - REFUSAL: a history resource in namespace B naming the name of a ZendeskRequest that exists only in
        namespace A resolves nothing (no request_id, no changes) and makes ZERO audit calls; so does a
        resource naming a raw ticket id and one naming a name that exists nowhere;
      - the same name in namespace A returns the status changes through the agent credential, audited
        by the id read from ITS ZendeskRequest status, never anything else;
      - paging (250 audits = 3 pages), the cap (maxPages 5: 600 audits => truncated true, 500 changes);
      - the status carries only at/from/to; read-only (no POST/PUT/DELETE after the setup POSTs); the
        end-user token never reaches the audits endpoint, the agent token never reaches anything else."""
    NSB = os.environ["NS_B"]
    HG = "zendeskrequesthistories"
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    k("-n", NS, "apply", "-f", "-", inp=json.dumps({
        "apiVersion": f"{GROUP}/v1alpha1", "kind": "ZendeskRequestConfiguration",
        "metadata": {"name": "e2e", "namespace": NS},
        "spec": {"authentication": {"bearer": {"tokenRef": {"name": "zendesk-request-token", "namespace": NS, "key": "access_token"}}}}}))
    admin("POST", "/_admin/reset", {"fill": 3, "audits": {"5000": 3, "5001": 250, "5002": 600}})

    def make_request(rname, token):
        k("apply", "-f", "-", inp=json.dumps({
            "apiVersion": f"{GROUP}/v2", "kind": "ZendeskRequest",
            "metadata": {"name": rname, "namespace": NS, "annotations": {"krateo.io/deletion-policy": "orphan"}},
            "spec": {"configurationRef": {"name": "e2e", "namespace": NS}, "subject": rname,
                     "description": f"filed for {rname}", "krateo_reference": token}}))
        t0 = time.time()
        while time.time() - t0 < 240:
            o = json.loads(k("-n", NS, "get", f"zendeskrequests.{GROUP}", rname, "-o", "json"))
            if (o.get("status") or {}).get("id"):
                return o["status"]["id"]
            time.sleep(4)
        return None

    ids = {r: make_request(r, f"tok-{r}") for r in ("req-a", "req-big", "req-huge")}

    def history(ns, hname, ref):
        k("apply", "-f", "-", inp=json.dumps({
            "apiVersion": f"{GROUP}/v1", "kind": "ZendeskRequestHistory",
            "metadata": {"name": hname, "namespace": ns}, "spec": {"requestRef": ref}}))

    def state(ns, hname):
        o = json.loads(k("-n", ns, "get", f"{HG}.{GROUP}", hname, "-o", "json"))
        return o, {c["type"]: c for c in (o.get("status") or {}).get("conditions", [])}

    def wait(ns, hname, pred, timeout=300):
        t0 = time.time()
        while time.time() - t0 < timeout:
            o, c = state(ns, hname)
            if (c.get("Ready") or {}).get("status") == "True" and pred(o.get("status") or {}):
                return o
            time.sleep(5)
        return state(ns, hname)[0]

    def audit_calls():
        return [e for e in admin("GET", "/_admin/log") if e["path"].endswith("/audits")]

    # 1. refusals first: nothing may reach Zendesk's audits endpoint
    history(NSB, "b-names-a", "req-a")
    history(NS, "raw-id", str(ids["req-a"]))
    history(NS, "nowhere", "does-not-exist")
    refused = [wait(NSB, "b-names-a", lambda s: True), wait(NS, "raw-id", lambda s: True), wait(NS, "nowhere", lambda s: True)]
    time.sleep(150)   # at least one more resync of each: a refusal must be stable, not a first-read artefact
    refused = [state(NSB, "b-names-a")[0], state(NS, "raw-id")[0], state(NS, "nowhere")[0]]
    calls_after_refusals = audit_calls()

    # 2. the same name in the namespace that owns it
    history(NS, "h-a", "req-a")
    history(NS, "h-big", "req-big")
    history(NS, "h-huge", "req-huge")
    a = wait(NS, "h-a", lambda s: s.get("request_id") == ids["req-a"] and len(s.get("changes") or []) == 3)
    big = wait(NS, "h-big", lambda s: len(s.get("changes") or []) == 250)
    huge = wait(NS, "h-huge", lambda s: len(s.get("changes") or []) == 500)
    time.sleep(20)
    b_again = state(NSB, "b-names-a")[0]
    log = admin("GET", "/_admin/log")
    aud = [e for e in log if e["path"].endswith("/audits")]
    audited_ids = sorted({int(e["path"].split("/")[-2]) for e in aud})
    sa, sbig, shuge = (a.get("status") or {}), (big.get("status") or {}), (huge.get("status") or {})
    blob = json.dumps([sa, sbig, shuge])
    non_get_after_setup = [e for e in log if e["method"] != "GET" and not e["path"].endswith("/requests")]

    def clean(o):
        s = o.get("status") or {}
        return not s.get("request_id") and not s.get("changes")
    checks = {
        "refused_b_names_a_resolves_nothing": clean(refused[0]),
        "refused_raw_ticket_id_resolves_nothing": clean(refused[1]),
        "refused_unknown_name_resolves_nothing": clean(refused[2]),
        "refusals_made_zero_audit_calls": len(calls_after_refusals) == 0,
        "own_namespace_returns_changes": sa.get("request_id") == ids["req-a"] and len(sa.get("changes") or []) == 3
                                         and sa["changes"][0] == {"at": "2026-12-01T10:00:00Z", "from": "", "to": "new"},
        "paged_250_audits_in_three_pages": len(sbig.get("changes") or []) == 250 and sbig.get("truncated") is False,
        "cap_marks_truncated": shuge.get("truncated") is True and len(shuge.get("changes") or []) == 500,
        "only_owned_ids_audited": set(audited_ids) <= {ids["req-a"], ids["req-big"], ids["req-huge"]},
        "agent_credential_on_every_audit_call": bool(aud) and all(e.get("who") == "agent" for e in aud),
        "agent_credential_nowhere_else": all(e.get("who") in (None, "other") for e in log if not e["path"].endswith("/audits")),
        "page_size_100": all(e["query"].get("page[size]") == ["100"] for e in aud),
        "only_at_from_to": all(set(c) == {"at", "from", "to"} for c in (sa.get("changes") or []) + (sbig.get("changes") or [])),
        "no_pii_in_status": not any(w in blob for w in ("private note body", "mail body", "agent@example.test", "888", "777")),
        "read_only_no_writes_to_audits_or_tickets": not non_get_after_setup and all(e["method"] == "GET" for e in aud),
        "b_still_resolves_nothing_after_a_resolved": clean(b_again),
    }
    res = {"case": name, "ids": ids, "audit_calls_after_refusals": len(calls_after_refusals),
           "audited_ids": audited_ids, "n_audit_calls": len(aud), "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    for ns_, n_ in ((NSB, "b-names-a"), (NS, "raw-id"), (NS, "nowhere"), (NS, "h-a"), (NS, "h-big"), (NS, "h-huge")):
        k("-n", ns_, "delete", f"{HG}.{GROUP}", n_, "--wait=true", "--timeout=120s", check=False)
    return res["pass"]


SPECIAL = {"history": history_case, "comments": comments_case, "queue": queue_case, "refused-trace": refused_trace, "revoked-on-post": token_case, "revoked-on-all": token_case,
           "revoked-delete": token_case, "forbidden-delete": forbidden_delete}


if __name__ == "__main__":
    names = list(CASES) + list(SPECIAL) if sys.argv[1:] == ["all"] else sys.argv[1:]
    k("-n", NS, "apply", "-f", "-", inp=json.dumps({
        "apiVersion": f"{GROUP}/v1alpha1", "kind": "ZendeskRequestConfiguration",
        "metadata": {"name": "e2e", "namespace": NS},
        "spec": {"authentication": {"bearer": {"tokenRef": {"name": "zendesk-request-token", "namespace": NS, "key": "access_token"}}}}}))
    # only where the comments kind is installed (the history stack does not install it)
    k("-n", NS, "apply", "-f", "-", check=False, inp=json.dumps({
        "apiVersion": f"{GROUP}/v1alpha1", "kind": "ZendeskRequestCommentsConfiguration",
        "metadata": {"name": "e2e-comments", "namespace": NS},
        "spec": {"authentication": {"bearer": {"tokenRef": {"name": "zendesk-request-token", "namespace": NS, "key": "access_token"}}}}}))
    pf = subprocess.Popen(["kubectl", "--kubeconfig", KC, "--context", CTX, "-n", NS, "port-forward",
                           "svc/fake-zendesk", f"{PORT}:8080"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                admin("GET", "/healthz"); break
            except Exception:
                time.sleep(0.5)
        ok = [SPECIAL[n](n) if n in SPECIAL else run(n) for n in names]
    finally:
        pf.terminate()
    sys.exit(0 if all(ok) else 1)
