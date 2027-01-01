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
        "posts": len(posts) >= 1 if want_posts is None else len(posts) == want_posts,
        "pages": want_pages is None or res["first_walk_pages"] == want_pages,
        "page_size": res["page_size_on_every_get"],
        "bearer": res["bearer_on_every_call"],
    }
    if want_posts and posts:
        b = (posts[0].get("body") or {}).get("request") or {}
        refs = [f for f in b.get("custom_fields", []) if f.get("id") == 90000000000001]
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


QUEUE_FIELD = 90000000000003   # the fake's "Krateo queue" field id; install with queue.fieldId=this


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



CATEGORY_FIELD, SUBCATEGORY_FIELD = 90000000000004, 90000000000005   # install with category.fieldId / subcategory.fieldId = these


def category_case(name):
    """Needs the chart installed with queue, category and subcategory field ids. Four CRs: all three values, a category
    alone, none, and a category the dropdown does not have, which is refused and stored nowhere."""
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"fill": 20, "force_cursor": FORCE,
                                    "options": {str(CATEGORY_FIELD): ["network", "content"], str(SUBCATEGORY_FIELD): ["dns"]}})
    want = {"cat-all": {"queue": "network-support", "category": "network", "subcategory": "dns"},
            "cat-only": {"category": "content"}, "cat-none": {}}
    ids = {QUEUE_FIELD: "queue", CATEGORY_FIELD: "category", SUBCATEGORY_FIELD: "subcategory"}
    checks = {}
    for n, values in want.items():
        cr(n, "tok-" + n, **values)
        o, c = settle(n, True)
        checks[n + "_ready"] = (c.get("Ready") or {}).get("status") == "True"
    cr("cat-unknown", "tok-cat-unknown", category="no-such-category")
    o, c = settle("cat-unknown", False)
    _, _, posts = calls()
    sent = {}
    for p in posts:
        fields = ((p.get("body") or {}).get("request") or {}).get("custom_fields", [])
        for n in [*want, "cat-unknown"]:
            if any(f.get("value") == "tok-" + n for f in fields):
                sent.setdefault(n, []).append({ids[f["id"]]: f["value"] for f in fields if f.get("id") in ids})

    def ticket(n):
        stored = admin("GET", "/_admin/store")
        for i in stored if isinstance(stored, list) else stored.get("items", []):
            if any(f.get("value") == "tok-" + n for f in i.get("custom_fields", [])):
                return {ids[f["id"]]: f["value"] for f in i["custom_fields"] if f.get("id") in ids}
    for n, values in want.items():
        checks[n + "_sent_once"] = sent.get(n) == [values]
        checks[n + "_in_the_ticket"] = ticket(n) == values   # status does not show the two fields: the ticket is the proof
    checks["unknown_was_sent"] = bool(sent.get("cat-unknown")) and sent["cat-unknown"][0] == {"category": "no-such-category"}
    checks["unknown_not_ready"] = (c.get("Ready") or {}).get("status") != "True"
    checks["unknown_not_stored"] = stored_copies("tok-cat-unknown") == 0
    k("-n", NS, "delete", f"zendeskrequests.{GROUP}", "--all", "--wait=true", check=False)
    res = {"case": name, "sent": sent, "unknown": {t: [x.get("reason"), x.get("message")] for t, x in c.items()},
           "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    return res["pass"]


# ---- the conversation and reply kinds (chart installed with restDefinitions.conversation / .reply enabled) ----
CRED_HEADERS = {"cookie", "x-api-key", "proxy-authorization"}
WIRE_REQUEST = 1000   # the fake's first seeded request id


def ensure_configuration(kind):
    """The kind's own Configuration, naming the same end-user token Secret as ZendeskRequestConfiguration.
    The CRD is generated by oasgen-provider after the chart is installed, so retry until it is served."""
    body = json.dumps({"apiVersion": f"{GROUP}/v1alpha1", "kind": kind, "metadata": {"name": "e2e", "namespace": NS},
                       "spec": {"authentication": {"bearer": {"tokenRef": {"name": "zendesk-request-token", "namespace": NS,
                                                                           "key": "access_token"}}}}})
    for _ in range(60):
        r = subprocess.run(["kubectl", "--kubeconfig", KC, "--context", CTX, "-n", NS, "apply", "-f", "-"],
                           input=body, capture_output=True, text=True)
        if r.returncode == 0:
            return
        time.sleep(5)
    raise SystemExit(f"{kind}: {r.stderr.strip()}")


def kind_cr(plural, name, body, orphan=True):
    meta = {"name": name, "namespace": NS}
    if orphan:
        meta["annotations"] = {"krateo.io/deletion-policy": "orphan"}
    kind = {"zendeskrequestconversations": "ZendeskRequestConversation", "zendeskrequestreplies": "ZendeskRequestReply",
            "zendeskrequesthistories": "ZendeskRequestHistory"}[plural]
    ensure_configuration(kind + "Configuration")
    k("apply", "-f", "-", inp=json.dumps({"apiVersion": f"{GROUP}/v1alpha1", "kind": kind, "metadata": meta,
                                          "spec": {"configurationRef": {"name": "e2e", "namespace": NS}, **body}}))


def kind_get(plural, name):
    o = json.loads(k("-n", NS, "get", f"{plural}.{GROUP}", name, "-o", "json"))
    return o, {c["type"]: c for c in (o.get("status") or {}).get("conditions", [])}


def kind_settle(plural, name, want_ready=True, timeout=240):
    t0, last, stable = time.time(), None, 0
    while time.time() - t0 < timeout:
        o, c = kind_get(plural, name)
        r = c.get("Ready", {})
        if want_ready and r.get("status") == "True":
            return o, c
        sig = (r.get("status"), r.get("reason"), r.get("message"))
        stable = stable + 1 if sig == last else 0
        last = sig
        if not want_ready and stable >= 6 and time.time() - t0 > 60:
            return o, c
        time.sleep(5)
    return kind_get(plural, name)


def only_end_user_credential(log):
    return all(e["auth_scheme"] == "Bearer" and e["token"] == TOKEN_OK
               and not (CRED_HEADERS & set(e["headers"])) for e in log if e["path"].startswith("/api/v2/requests"))


def crd_plurals(case_checks):
    for plural in ("zendeskrequestconversations", "zendeskrequestreplies", "zendeskrequesthistories"):
        r = subprocess.run(["kubectl", "--kubeconfig", KC, "--context", CTX, "get", "crd", f"{plural}.{GROUP}"],
                           capture_output=True, text=True)
        case_checks[f"crd_{plural}"] = r.returncode == 0


def conversation_case(name):
    """A ZendeskRequestConversation mirrors the request's public comments into status, read as the end user."""
    k("-n", NS, "delete", f"zendeskrequestconversations.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"fill": 3, "comments": {str(WIRE_REQUEST): [
        {"author_id": 777, "body": "My printer is on fire"},
        {"author_id": 888, "body": "Have you tried turning it off?"},
        {"author_id": 888, "body": "internal note", "public": False},
        {"author_id": 777, "body": "Yes."}]}})
    kind_cr("zendeskrequestconversations", "conv", {"request_id": WIRE_REQUEST})
    o, c = kind_settle("zendeskrequestconversations", "conv")
    log, gets, posts = calls()
    cl = [e for e in log if e["path"].endswith("/comments")]
    st = o.get("status") or {}
    cm = st.get("comments") or []
    checks = {
        "ready": (c.get("Ready") or {}).get("status") == "True",
        "bodies": [x.get("body") for x in cm] == ["My printer is on fire", "Have you tried turning it off?", "Yes."],
        "roles": [x.get("author_role") for x in cm] == ["requester", "other", "requester"],
        "fields": all(set(x) == {"id", "author_id", "author_role", "body", "created_at"} for x in cm),
        "count": st.get("comment_count") == 3 and st.get("truncated") is False,
        "page_size_and_sort": bool(cl) and all(e["query"].get("page[size]") == ["100"] and e["query"].get("sort") == ["-created_at"] for e in cl),
        "read_only": all(e["method"] == "GET" for e in log if e["path"].startswith("/api/v2/requests")),
        "end_user_bearer_only": bool(log) and only_end_user_credential(log),
    }
    crd_plurals(checks)
    # Its controller re-reads the comments on every resync; the history case that follows asserts that nothing reads them. Deleting never calls Zendesk.
    k("-n", NS, "delete", f"zendeskrequestconversations.{GROUP}", "--all", "--wait=true", check=False)
    res = {"case": name, "status": st, "comment_gets": len(cl), "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    return res["pass"]


def reply_case(name):
    """A ZendeskRequestReply sends ONE public comment as the end user: the PUT body is the allowlist, the
    credential is the end-user bearer only, and nothing is re-sent after Ready (held across a resync)."""
    k("-n", NS, "delete", f"zendeskrequestreplies.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"fill": 3, "comments": {str(WIRE_REQUEST): [{"author_id": 777, "body": "opening"}]}})
    kind_cr("zendeskrequestreplies", "reply", {"request_id": WIRE_REQUEST, "body": "Thanks, that fixed it.",
                                                "solved": True, "reference": "e2e-reply-0001"})
    o, c = kind_settle("zendeskrequestreplies", "reply")
    resync = float(os.environ.get("RESYNC_SECONDS", "120"))
    time.sleep(resync + 15)   # one full resync after Ready: an observe that cannot find the reply would re-PUT
    log = admin("GET", "/_admin/log")
    puts = [e for e in log if e["method"] == "PUT"]
    b = (puts[0].get("body") if puts else None) or {}
    r = b.get("request") or {}
    thread = admin("GET", "/_admin/comments").get(str(WIRE_REQUEST), [])
    o, c = kind_get("zendeskrequestreplies", "reply")
    st = o.get("status") or {}
    checks = {
        "ready": (c.get("Ready") or {}).get("status") == "True",
        "exactly_one_put": len(puts) == 1,
        "put_path": bool(puts) and puts[0]["path"] == f"/api/v2/requests/{WIRE_REQUEST}",
        "body_top_level_only_request": set(b) == {"request"},
        "body_request_only_comment_and_solved": set(r) == {"comment", "solved"} and r.get("solved") is True,
        "body_comment_only_body": set(r.get("comment") or {}) == {"body"},
        "body_text": (r.get("comment") or {}).get("body") == "Thanks, that fixed it.\n\n[krateo-ref: e2e-reply-0001]",
        "one_comment_stored": sum(1 for x in thread if "e2e-reply-0001" in x["body"]) == 1,
        "status_id": isinstance(st.get("id"), int),
        "end_user_bearer_only": bool(log) and only_end_user_credential(log),
        "no_post": not any(e["method"] == "POST" for e in log),
    }
    crd_plurals(checks)
    res = {"case": name, "puts": len(puts), "put_body": b, "status": st, "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    return res["pass"]


def reply_lost_case(name):
    """The PUT is stored by Zendesk but answered 500 (the response is lost). Measured, not assumed: how many PUTs
    follow, and what the CR reports. The assertion is the fire-once bound, never a second comment."""
    k("-n", NS, "delete", f"zendeskrequestreplies.{GROUP}", "--all", "--wait=true", check=False)
    admin("POST", "/_admin/reset", {"fill": 3, "lose_put_response": 500,
                                    "comments": {str(WIRE_REQUEST): [{"author_id": 777, "body": "opening"}]}})
    kind_cr("zendeskrequestreplies", "reply-lost", {"request_id": WIRE_REQUEST, "body": "lost ack", "reference": "e2e-reply-lost"})
    kind_settle("zendeskrequestreplies", "reply-lost", want_ready=False)
    time.sleep(LOST_HOLD)
    o, c = kind_get("zendeskrequestreplies", "reply-lost")
    ready = c.get("Ready", {})
    log = admin("GET", "/_admin/log")
    puts = [e for e in log if e["method"] == "PUT"]
    thread = admin("GET", "/_admin/comments").get(str(WIRE_REQUEST), [])
    copies = sum(1 for x in thread if "e2e-reply-lost" in x["body"])
    checks = {"exactly_one_put": len(puts) == 1, "exactly_one_comment": copies == 1,
              "ready_or_outcome_unknown": ready.get("status") == "True" or ready.get("reason") == "CreateOutcomeUnknown"}
    res = {"case": name, "ready": ready.get("status"), "reason": ready.get("reason"),
           "message": (ready.get("message") or "")[:300], "puts": len(puts), "copies": copies,
           "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    return res["pass"]


LIST_NS = "zk-list"          # where ci.sh installs zendesk-organisations, whose chart makes the list object
SUBJECT_MARK, ADDRESS_MARK = "subject-marker-q7", "address-marker-q7"


class ListCase:
    """What both list cases share. The object under test is the chart's own, `all-requests` in LIST_NS."""

    def __init__(self, name):
        self.name, self.checks, self.seen = name, {}, {}
        self.resync = float(os.environ.get("RESYNC_SECONDS", "120"))

    def get(self, obj="all-requests"):
        o = json.loads(k("-n", LIST_NS, "get", f"zendeskrequestoverviews.{GROUP}", obj, "-o", "json"))
        st = o.get("status") or {}
        return o, st, {c["type"]: c for c in st.get("conditions", [])}

    @staticmethod
    def text(c):
        return " | ".join(f"{t}={c[t].get('status')} {c[t].get('reason') or ''} {c[t].get('message') or ''}" for t in ("Ready", "Synced") if t in c)

    def until(self, cond, obj="all-requests", timeout=None):
        """Poll until cond(object, status, conditions); the last reading either way."""
        t0 = time.time()
        while True:
            r = self.get(obj)
            if cond(*r) or time.time() - t0 > (timeout or 2 * self.resync + 60):
                return r
            time.sleep(3)

    def calls(self, org=7001):
        return [e for e in admin("GET", "/_admin/log") if e["path"] == f"/api/v2/organizations/{org}/requests"]

    def numbers(self, st):
        return (st.get("count"), st.get("total"), st.get("truncated"), len(st.get("items") or []))

    def read(self, want, **cfg):
        """Reset the fake and wait for the status that belongs to it."""
        admin("POST", "/_admin/reset", cfg)
        r = self.until(lambda o, st, c: self.numbers(st) == want and (c.get("Ready") or {}).get("status") == "True")
        self.seen.setdefault("read", []).append([cfg, self.numbers(r[1]), (r[2].get("Ready") or {}).get("status")])
        return r, self.numbers(r[1]) == want and (r[2].get("Ready") or {}).get("status") == "True"

    def refused(self, key, word, **cfg):
        """An answer that is not a list: the CR is not Ready, says why, and the previous list stays."""
        before = {f: self.get()[1].get(f) for f in ("items", "count", "total", "truncated")}
        admin("POST", "/_admin/reset", {"fill": 7, **cfg})
        o, st, c = self.until(lambda o, st, c: (c.get("Ready") or {}).get("status") != "True" and word in self.text(c))
        self.seen[key] = self.text(c)[:300]
        self.checks[f"{key}: asked"] = bool(self.calls())
        self.checks[f"{key}: not Ready, says why"] = (c.get("Ready") or {}).get("status") != "True" and word in self.text(c)
        self.checks[f"{key}: the previous list stays"] = bool(before["items"]) and {f: st.get(f) for f in before} == before

    def unchanged(self, key):
        """No write while the answer stays the same, over at least one further read."""
        version, n = self.get()[0]["metadata"]["resourceVersion"], len(self.calls())
        time.sleep(self.resync + 20)
        self.checks[f"{key}: read again, nothing written"] = len(self.calls()) > n and self.get()[0]["metadata"]["resourceVersion"] == version

    def make(self, obj, org):
        k("apply", "-f", "-", inp=json.dumps({"apiVersion": f"{GROUP}/v1alpha1", "kind": "ZendeskRequestOverview",
            "metadata": {"name": obj, "namespace": LIST_NS},
            "spec": {"configurationRef": {"name": "example", "namespace": LIST_NS}, "organization_id": org}}))

    def done(self):
        res = {"case": self.name, "checks": self.checks, "seen": self.seen, "pass": bool(self.checks) and all(self.checks.values())}
        print(json.dumps(res))
        for n in sorted(n for n, ok in self.checks.items() if not ok):
            print(f"RED {self.name}: {n}")
        return res["pass"]


def list_case(name):
    """ZendeskRequestOverview: one page, the requests that changed last, and honest numbers."""
    t = ListCase(name)
    (o, st, c), ok = t.read((3, 3, False, 3), fill=3)
    t.checks["3 requests: all listed"] = ok
    t.checks["items hold exactly the documented fields"] = all(
        set(i) | {"priority"} == {"id", "subject", "status", "priority", "createdAt", "updatedAt", "fromPortal"} for i in st.get("items") or [{}])

    # the portal's reference: a plain token is kept, a free text is left out with everything else in place, nothing for the others
    admin("POST", "/_admin/reset", {"fill": 4, "refs": {"0": "zr-1767200000", "1": "please call me back", "2": "x" * 129}})
    want = {"1000": (True, "zr-1767200000"), "1001": (True, None), "1002": (True, None), "1003": (False, None)}
    rows = lambda st: {i["id"]: (i.get("fromPortal"), i.get("reference")) for i in st.get("items") or []}
    o, st, c = t.until(lambda o, st, c: rows(st) == want and (c.get("Ready") or {}).get("status") == "True")
    t.seen["reference"] = rows(st)
    t.checks["reference: kept, left out, or not there, and Ready"] = rows(st) == want and (c.get("Ready") or {}).get("status") == "True"
    t.checks["reference: the rows without one have their other fields"] = len(st.get("items") or []) == 4 and all(
        i.get("subject") and i.get("status") and i.get("createdAt") and i.get("updatedAt") for i in st["items"])

    (o, st, c), ok = t.read((100, 250, True, 100), fill=250)
    t.checks["250 requests: 100 listed, total 250, truncated"] = ok
    # request n changed n minutes after the first, so the page must hold 1150..1249, open ones first
    t.checks["250 requests: the 100 that changed last"] = {i["id"] for i in st.get("items") or []} == {str(1000 + n) for n in range(150, 250)}
    solved = [i["status"] == "solved" for i in st.get("items") or []]
    t.checks["unresolved first"] = len(set(solved)) == 2 and solved == sorted(solved)
    calls = t.calls()
    t.checks["one page a read, newest change first"] = bool(calls) and all(
        e["query"] == {"per_page": ["100"], "sort_by": ["updated_at"], "sort_order": ["desc"]} for e in calls)
    t.unchanged("250 requests")

    (o, st, c), ok = t.read((100, None, True, 100), fill=250, list_no_count=True)
    t.checks["250 requests, no count in the answer: total not given, truncated"] = ok
    t.unchanged("no count")

    # nobody but the reader groups, and they only read
    def person(group, *args):
        return subprocess.run(["kubectl", "--kubeconfig", KC, "--context", CTX, "-n", LIST_NS, "--as=somebody", f"--as-group={group}",
                               "--as-group=system:authenticated", *args], capture_output=True, text=True)
    plural = f"zendeskrequestoverviews.{GROUP}"
    r = person("desk-admins", "get", plural, "all-requests", "-o", "name")
    t.checks["rights: a reader group reads the list (control)"] = r.returncode == 0 and "all-requests" in r.stdout
    for group in ("desk-people", "nobody-in-particular"):
        r = person(group, "get", plural, "all-requests")
        t.checks[f"rights: {group} is refused"] = r.returncode != 0 and "Forbidden" in r.stderr
    r = person("desk-people", "get", f"zendeskrequests.{GROUP}")
    t.checks["rights: desk-people has its other rights (control)"] = r.returncode == 0
    t.checks["rights: a reader group cannot write"] = all(
        person("desk-admins", "auth", "can-i", v, plural).stdout.strip() == "no" for v in ("create", "update", "patch", "delete"))

    # no good answer: never an empty list
    t.refused("no answer", "", list_drop=True)
    t.refused("401", "401", revoked_bearer=os.environ.get("LIST_TOKEN", "fake-token-for-fake-zendesk"), revoked_on="all")
    for code in (403, 429, 500):
        t.refused(str(code), str(code), list_status=code)
    t.refused("an error body with status 200", "UnexpectedAnswer", list_body={"error": "x"})
    t.refused("requests of two organisations", "OrganizationNotVerified", list_mixed=2)
    (o, st, c), ok = t.read((7, 7, False, 7), fill=7)
    t.checks["recovers by itself"] = ok

    # a new object that is refused has no list at all, not an empty one
    t.make("foreign", 9999)
    o, st, c = t.until(lambda o, st, c: "403" in t.text(c), obj="foreign")
    t.seen["foreign"] = t.text(c)[:300]
    t.checks["another organisation: asked, refused, no items field"] = bool(t.calls(9999)) and "403" in t.text(c) and "items" not in st
    k("-n", LIST_NS, "delete", plural, "foreign", "--wait=true", "--timeout=120s", check=False)

    (o, st, c), ok = t.read((0, 0, False, 0), fill=0)
    t.checks["0 requests: an empty list, Ready"] = ok and st.get("items") == []
    (o, st, c), ok = t.read((3, 3, False, 3), fill=3)
    t.checks["list filled again"] = ok
    t.checks["only GET"] = all(e["method"] == "GET" for e in admin("GET", "/_admin/log") if "/organizations/" in e["path"])

    # what the service desk says about people stays out of the object, and out of the events and the logs altogether
    def places():
        logs = "".join(k("-n", "krateo-system", "logs", d, "--all-containers", "--tail=-1") for d in
                       k("-n", "krateo-system", "get", "pods", "-o", "name").split() if "zendesk" in d)
        return k("get", "events", "-A", "-o", "json"), logs
    events, logs = places()
    whole = json.dumps(o)
    t.checks["marks: the search sees the object, the events and the logs (control)"] = SUBJECT_MARK in whole and '"kind": "Event"' in events and len(logs) > 200
    t.checks["marks: no address or requester in the object"] = ADDRESS_MARK not in whole and "requester" not in json.dumps(o.get("status"))
    t.checks["marks: no subject or address in events or logs"] = not any(m in x for m in (SUBJECT_MARK, ADDRESS_MARK) for x in (events, logs))
    k("create", "-f", "-", inp=json.dumps({"apiVersion": "v1", "kind": "Event", "metadata": {"name": "planted-mark", "namespace": LIST_NS},
        "involvedObject": {"kind": "ZendeskRequestOverview", "namespace": LIST_NS, "name": "all-requests"}, "type": "Normal", "reason": "Planted", "message": SUBJECT_MARK}))
    t.checks["marks: a planted event is found by the same search"] = SUBJECT_MARK in places()[0]
    k("-n", LIST_NS, "delete", "event", "planted-mark", check=False)
    return t.done()


def history_case(name):
    """A ZendeskRequestHistory mirrors a request's status and timestamps into status, read as the end user. Another
    user's request answers 404: its CR is not Ready and carries nothing (the own-request CR is the positive control)."""
    for plural in ("zendeskrequesthistories", "zendeskrequestconversations"):
        k("-n", NS, "delete", f"{plural}.{GROUP}", "--all", "--wait=true", check=False)
    pii = {"requester_id": 777, "assignee_id": 5, "collaborator_ids": [9], "recipient": "someone@example.com",
           "subject": "secret subject", "description": "secret body"}
    admin("POST", "/_admin/reset", {"fill": 3, "foreign": [WIRE_REQUEST + 1], "overrides": {
        str(WIRE_REQUEST): {"status": "solved", "created_at": "2026-01-01T10:00:00Z", "updated_at": "2026-01-01T12:00:00Z", **pii},
        str(WIRE_REQUEST + 1): {"status": "open", **pii}}})
    kind_cr("zendeskrequesthistories", "hist", {"request_id": WIRE_REQUEST})
    kind_cr("zendeskrequesthistories", "hist-foreign", {"request_id": WIRE_REQUEST + 1})
    o, c = kind_settle("zendeskrequesthistories", "hist")
    of, cf = kind_settle("zendeskrequesthistories", "hist-foreign", want_ready=False)
    log = admin("GET", "/_admin/log")
    st, stf = o.get("status") or {}, of.get("status") or {}
    shown = {k2: v for k2, v in st.items() if k2 != "conditions"}
    shown_f = {k2: v for k2, v in stf.items() if k2 != "conditions"}
    calls_ = [e for e in log if e["path"].startswith("/api/v2/")]
    checks = {
        "ready": (c.get("Ready") or {}).get("status") == "True",
        "fields": (shown.get("status"), shown.get("created_at"), shown.get("updated_at"), shown.get("solved"),
                   shown.get("resolution_seconds")) == ("solved", "2026-01-01T10:00:00Z", "2026-01-01T12:00:00Z", True, 7200),
        "no_personal_data": not any(x in json.dumps(st) for x in ("secret", "someone@", "requester_id", "assignee", "collaborator")),
        "foreign_not_ready": (cf.get("Ready") or {}).get("status") != "True",
        "foreign_carries_nothing": not any(k2 in shown_f for k2 in ("status", "created_at", "updated_at", "solved", "resolved_at")),
        "foreign_got_404": any(e["path"] == f"/api/v2/requests/{WIRE_REQUEST + 1}" for e in log),
        "only_show_request": bool(calls_) and all(e["method"] == "GET" and e["path"].startswith("/api/v2/requests/") and not e["path"].endswith("/comments") for e in calls_),
        "end_user_bearer_only": bool(log) and only_end_user_credential(log),
    }
    crd_plurals(checks)
    # The two CRs would keep re-reading their request on every resync; a later case counts every GET the fake
    # sees (cap: page[size] on each), so remove them. Deleting never calls Zendesk.
    k("-n", NS, "delete", f"zendeskrequesthistories.{GROUP}", "--all", "--wait=true", check=False)
    res = {"case": name, "status": shown, "foreign_status": shown_f, "calls": sorted({f"{e['method']} {e['path']}" for e in calls_}),
           "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    return res["pass"]


def same_reference_case(name):
    """Two organisations with two logins file a request with the SAME reference: each gets and reads only its own ticket.
    Control: a third organisation that shares the first one's login finds the first one's ticket and files nothing."""
    logins = {"zk-login-a": "login-a", "zk-login-b": "login-b", "zk-login-shared": "login-a"}
    kinds = ("zendeskrequestconversations", "zendeskrequests")

    def put(ns, kind, name_, spec, version="v1alpha1"):
        body = json.dumps({"apiVersion": f"{GROUP}/{version}", "kind": kind, "spec": spec,
                           "metadata": {"name": name_, "namespace": ns, "annotations": {"krateo.io/deletion-policy": "orphan"}}})
        k("apply", "-f", "-", inp=body)

    def wait(ns, plural, name_, ready=True):
        for _ in range(48 if ready else 12):
            o = json.loads(k("-n", ns, "get", f"{plural}.{GROUP}", name_, "-o", "json"))
            if any(c["type"] == "Ready" and c["status"] == "True" for c in (o.get("status") or {}).get("conditions", [])):
                return True, o["status"]
            time.sleep(5)
        return False, o.get("status") or {}
    admin("POST", "/_admin/reset", {"fill": 0, "per_login": True, "force_cursor": FORCE})
    ensure_configuration("ZendeskRequestConversationConfiguration")   # waits until the kind is served
    got = {}
    for ns, login in logins.items():
        k("create", "namespace", ns, check=False)
        k("-n", ns, "create", "secret", "generic", "zendesk-request-token", f"--from-literal=access_token={login}", check=False)
        for kind in ("ZendeskRequestConfiguration", "ZendeskRequestConversationConfiguration"):
            put(ns, kind, "e2e", {"authentication": {"bearer": {"tokenRef": {"name": "zendesk-request-token", "namespace": ns, "key": "access_token"}}}})
        ref = {"configurationRef": {"name": "e2e", "namespace": ns}}
        put(ns, "ZendeskRequest", "same", {**ref, "subject": f"title of {ns}", "description": f"text of {ns}", "krateo_reference": "tok-same"}, "v2")
        ok, st = wait(ns, "zendeskrequests", "same")
        got[ns] = {"ready": ok, "id": st.get("id")}
        if ok:
            put(ns, "ZendeskRequestConversation", "same", {**ref, "request_id": int(st["id"])})
            ok, cs = wait(ns, "zendeskrequestconversations", "same")
            got[ns].update(read=ok, comments=[c.get("body") for c in cs.get("comments") or []])
    a, b, shared = (got[n] for n in logins)
    if b["ready"]:   # the first organisation asks for the other one's ticket by its number
        put("zk-login-a", "ZendeskRequestConversation", "not-mine", {"configurationRef": {"name": "e2e", "namespace": "zk-login-a"}, "request_id": int(b["id"])})
        foreign_ready, foreign = wait("zk-login-a", "zendeskrequestconversations", "not-mine", ready=False)
    else:
        foreign_ready, foreign = True, {}
    titles = {str(i["id"]): i["subject"] for i in admin("GET", "/_admin/store")}
    _, _, posts = calls()
    checks = {
        "each_ready": a["ready"] and b["ready"],
        "two_tickets": a["id"] != b["id"],
        "own_title": all(titles.get(str(got[n]["id"]), "").endswith(f"title of {n}") for n in ("zk-login-a", "zk-login-b")),
        "own_comments": all(got[n].get("comments") == [f"text of {n}"] for n in ("zk-login-a", "zk-login-b")),
        "each_filed_once": [p["token"] for p in posts] == ["login-a", "login-b"],
        "other_number_reads_nothing": not foreign_ready and not foreign.get("comments"),
        "control_shared_login_gets_the_other_ticket": shared["id"] == a["id"] and shared.get("comments") == ["text of zk-login-a"],
    }
    for ns in logins:   # their controllers re-read on every resync, and later cases count the calls
        for plural in kinds:
            k("-n", ns, "delete", f"{plural}.{GROUP}", "--all", "--wait=true", check=False)
    res = {"case": name, "got": got, "titles": titles, "checks": checks, "pass": all(checks.values())}
    print(json.dumps(res))
    return res["pass"]


SPECIAL = {"queue": queue_case, "category": category_case, "refused-trace": refused_trace, "revoked-on-post": token_case, "revoked-on-all": token_case,
           "revoked-delete": token_case, "forbidden-delete": forbidden_delete,
           "conversation": conversation_case, "history": history_case, "reply": reply_case, "reply-lost": reply_lost_case, "same-reference": same_reference_case}


if __name__ == "__main__":
    names = list(CASES) + list(SPECIAL) if sys.argv[1:] == ["all"] else sys.argv[1:]
    k("-n", NS, "apply", "-f", "-", inp=json.dumps({
        "apiVersion": f"{GROUP}/v1alpha1", "kind": "ZendeskRequestConfiguration",
        "metadata": {"name": "e2e", "namespace": NS},
        "spec": {"authentication": {"bearer": {"tokenRef": {"name": "zendesk-request-token", "namespace": NS, "key": "access_token"}}}}}))
    pf = subprocess.Popen(["kubectl", "--kubeconfig", KC, "--context", CTX, "-n", NS, "port-forward",
                           "svc/fake-zendesk", f"{PORT}:8080"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                admin("GET", "/healthz"); break
            except Exception:
                time.sleep(0.5)
        # The list case needs restDefinitions.list.enabled, so it is not part of "all": ci.sh runs it by name.
        special = {**SPECIAL, "list": list_case}
        ok = [special[n](n) if n in special else run(n) for n in names]
    finally:
        pf.terminate()
    sys.exit(0 if all(ok) else 1)
