#!/usr/bin/env python3
"""SupportRules end to end, against the current kubeconfig context (a disposable cluster that has zendesk-kog's kinds):
what the kind refuses and in which words, who may change which object, and that an update, the way back to an
older version and a removed entry keep what the owner wrote.
Usage: support_rules.py <zendesk-organisations-crd chart> <zendesk-organisations chart> <example>   Exit 0 = every row passed."""
import copy, json, os, shutil, subprocess, sys, tempfile, time
import yaml

CRD_CHART, CHART, EXAMPLE = sys.argv[1:4]
OLD = os.environ.get("E2E_BACK_TO", "0.7.0")      # a published version that does not know supportRules
OCI = "oci://ghcr.io/krateo-blueprints/charts/zendesk-organisations"
GROUP, NS, REL = "zendesk.ogen.krateo.io", "zk-rules", "zo-rules"
W = tempfile.mkdtemp()
fails = 0


def run(*a, inp=None):
    return subprocess.run(a, input=inp, capture_output=True, text=True)


def k(*a, inp=None):
    return run("kubectl", *a, inp=inp)


def row(ok, text):
    global fails
    fails += not ok
    print(("PASS " if ok else "FAIL ") + text, flush=True)


def need(r, text):
    row(r.returncode == 0, text + ("" if r.returncode == 0 else ": " + r.stderr.strip()[:600]))


QUEUES = []      # set from the example below


def orgs(*rules, others=(), **more):
    o = {"name": "example", "namespace": NS, "tokenSecretRef": {"name": "zendesk-request-token"}, "requesterGroups": ["desk-people"], **more}
    if rules:
        o["supportRules"] = list(rules)
        o.setdefault("supportQueues", QUEUES)
    path = os.path.join(W, "values.yaml")
    yaml.safe_dump({"organisations": [o, *others]}, open(path, "w"))
    return path


def helm(chart, values, *more):
    return run("helm", "upgrade", "--install", REL, chart, "-n", "krateo-system", "-f", values, *more)


def rules(name):
    r = k("-n", NS, "get", f"supportrules.{GROUP}", name, "-o", "json")
    return json.loads(r.stdout) if r.returncode == 0 else None


OWNED, FREE = {"blueprint": "web-app", "ownerGroups": ["web-app-owners"]}, {"blueprint": "database"}
k("create", "ns", NS)

# ---- without the kind
r = helm(CHART, orgs(OWNED))
row(r.returncode != 0 and "install the chart zendesk-organisations-crd first" in r.stderr, "without the kinds the install is refused and names the chart to install first: " + r.stderr.strip()[-300:])
row(k("-n", NS, "get", f"zendeskrequestconfigurations.{GROUP}", "example").returncode != 0, "and it changed nothing")

# ---- the kind
need(run("helm", "upgrade", "--install", "zo-crd", CRD_CHART, "-n", "krateo-system"), "zendesk-organisations-crd installs")
need(k("wait", "--for=condition=Established", f"crd/supportrules.{GROUP}", f"crd/supportqueues.{GROUP}", "--timeout=60s"), "both kinds are served")
exq, ex = yaml.safe_load_all(open(EXAMPLE))
ex["metadata"]["namespace"] = exq["metadata"]["namespace"] = NS
QUEUES = exq["spec"]["queues"]


def put(change=None, of=None):
    o = copy.deepcopy(of or ex)
    if change:
        change(o)
    return k("apply", "--server-side", "--dry-run=server", "--validate=strict", "--field-manager=t", "-f", "-", inp=json.dumps(o))


need(put(), "the example is accepted")
need(put(lambda o: o.pop("spec")), "an object without a spec is accepted")
need(put(lambda o: o.update(spec={})), "an empty spec is accepted")
need(put(lambda o: (o["spec"].update(defaultQueue=""), o["spec"]["categories"][0].update(queue="", description=""))), "an empty queue, default queue and description are accepted")
need(put(lambda o: o["spec"]["categories"][0].pop("subcategories")), "a category without subcategories is accepted")


def cats(f): return lambda o: f(o["spec"]["categories"])
def big(o):
    o["spec"]["categories"] = [{"name": f"c{i:02}" + "n" * 60, "title": f"{i:02}" + "t" * 78, "description": "d" * 200, "queue": "q" * 63, "subcategories": [{"name": f"s{j:02}" + "x" * 60, "title": f"{j:02}" + "t" * 78} for j in range(30)]} for i in range(50)]
need(put(big), "50 full categories with 30 subcategories each are accepted")
bad = {
    "a name twice": (cats(lambda c: c[1].update(name="network")), "uplicate"),
    "a title twice": (cats(lambda c: c[1].update(title="Network")), "Give every category a title of its own"),
    "a subcategory name twice": (cats(lambda c: c[0]["subcategories"][1].update(name="dns")), "uplicate"),
    "a subcategory title twice": (cats(lambda c: c[0]["subcategories"][1].update(title="Name resolution")), "Give every subcategory of a category a title of its own"),
    "a subcategory without a title": (cats(lambda c: c[0]["subcategories"][1].pop("title")), "title: Required"),
    "a subcategory as plain text": (cats(lambda c: c[0].update(subcategories=["dns"])), "subcategories"),
    "no name": (cats(lambda c: c[0].pop("name")), "name"),
    "no title": (cats(lambda c: c[0].pop("title")), "title: Required"),
    "a badly written name": (cats(lambda c: c[0].update(name="Net Work")), "for the name"),
    "a badly written queue": (cats(lambda c: c[0].update(queue="Net Work")), "for the queue"),
    "a badly written default queue": (lambda o: o["spec"].update(defaultQueue="Net Work"), "for the default queue"),
    "a badly written subcategory": (cats(lambda c: c[0]["subcategories"][0].update(name="A b")), "for the name of a subcategory"),
    "a name of 64 characters": (cats(lambda c: c[0].update(name="n" * 64)), "63"),
    "an empty name": (cats(lambda c: c[0].update(name="")), "for the name"),
    "an empty title": (cats(lambda c: c[0].update(title="")), "title"),
    "a title of spaces": (cats(lambda c: c[0].update(title="  ")), "without spaces at its start"),
    "a title of 81 characters": (cats(lambda c: c[0].update(title="t" * 81)), "80"),
    "a description of 201 characters": (cats(lambda c: c[0].update(description="t" * 201)), "200"),
    "51 categories": (lambda o: o["spec"].update(categories=[{"name": f"c{i}", "title": f"t{i}"} for i in range(51)]), "50"),
    "31 subcategories": (cats(lambda c: c[0].update(subcategories=[{"name": f"s{i}", "title": f"t{i}"} for i in range(31)])), "30"),
    "an unknown field": (cats(lambda c: c[0].update(group="x")), "group"),
}
for name, (change, want) in bad.items():
    r = put(change); msg = r.stderr.strip().replace("\n", " ")
    row(r.returncode != 0 and want in msg, f"refused: {name}: {msg[:420]}")
qbad = {
    "a queue name twice": (lambda o: o["spec"]["queues"][1].update(name="general-support"), "uplicate"),
    "a queue title twice": (lambda o: o["spec"]["queues"][1].update(title="General support"), "Give every queue a title of its own"),
    "a queue without a title": (lambda o: o["spec"]["queues"][1].pop("title"), "title: Required"),
    "a badly written queue name": (lambda o: o["spec"]["queues"][1].update(name="Net Work"), "for the name of a queue"),
    "101 queues": (lambda o: o["spec"].update(queues=[{"name": f"q{i}", "title": f"t{i}"} for i in range(101)]), "100"),
}
need(put(of=exq), "the example's list of queues is accepted")
need(put(lambda o: o["spec"].update(queues=[{"name": f"q{i:03}" + "n" * 59, "title": f"{i:03}" + "t" * 77} for i in range(100)]), exq), "100 full queues are accepted")
for name, (change, want) in qbad.items():
    r = put(change, exq); msg = r.stderr.strip().replace("\n", " ")
    row(r.returncode != 0 and want in msg, f"refused: {name}: {msg[:420]}")
def nodes(s, p="spec"):
    yield p, s
    for n, c in (s.get("properties") or {}).items(): yield from nodes(c, p + "." + n)
    if isinstance(s.get("items"), dict): yield from nodes(s["items"], p + "[]")
for kind in ("supportrules", "supportqueues"):
    crd = json.loads(k("get", "crd", f"{kind}.{GROUP}", "-o", "json").stdout)
    sp = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]
    bare = [p for p, s in nodes(sp) if not s.get("title") or not s.get("description")]
    row(not bare, f"{kind}: every field has a title and a description {bare}")
    open_ = [p for p, s in nodes(sp) if (s["type"] == "string" and "maxLength" not in s) or (s["type"] == "array" and "maxItems" not in s)]
    row(not open_, f"{kind}: every text and list has a limit {open_}")

# ---- who may do what
need(helm(CHART, orgs(OWNED, FREE)), "zendesk-organisations installs with two services")
row(all((rules(n) or {}).get("spec") == {} for n in ("web-app", "database")), "both objects exist with an empty spec")
SPEC = ex["spec"]


def write(name, *who, spec=None):
    return k("-n", NS, "patch", f"supportrules.{GROUP}", name, "--type=merge", "-p", json.dumps({"spec": spec or SPEC}), *who)


def refused(r, text):
    row(r.returncode != 0 and "orbidden" in r.stderr, text + ("" if "orbidden" in r.stderr else ": " + (r.stderr or r.stdout).strip()[:300]))


owner = ("--as=ana", "--as-group=web-app-owners")
person = ("--as=ben", "--as-group=desk-people")
# the policy is new: wait until it refuses, so that no later row passes only because it is not active yet
def form(name, spec, *who):
    """As the portal's form saves: a JSON patch that replaces the whole spec."""
    return k("-n", NS, "patch", f"supportrules.{GROUP}", name, "--type=json", "-p", json.dumps([{"op": "replace", "path": "/spec", "value": spec}]), *who)


def unknown(r, text, queue):
    row(r.returncode != 0 and "not in the organisation's list of support queues: " + queue + "." in r.stderr, text + ": " + (r.stderr or r.stdout).strip()[:300])


def soon(do, text, limit=30):
    """The API server takes up a changed policy a moment after the update: repeat for at most `limit` seconds, and say how long it took."""
    start = time.time()
    while True:
        r = do()
        if r.returncode == 0 or time.time() - start > limit:
            break
        time.sleep(0.5)
    need(r, f"{text} (after {time.time() - start:.1f} s)")


def until_refused(do, text, queue, limit=30):
    start = time.time()
    while True:
        r = do()
        if r.returncode != 0 or time.time() - start > limit:
            break
        time.sleep(0.5)
    unknown(r, f"{text} (after {time.time() - start:.1f} s)", queue)


for _ in range(30):
    probe = k("-n", NS, "patch", f"supportrules.{GROUP}", "database", "--type=merge", "--dry-run=server", "-p", '{"spec":{"defaultQueue":"no-such-queue"}}')
    if probe.returncode != 0 and "list of support queues" in probe.stderr:
        break
    time.sleep(2)
unknown(probe, "the check of the queues is active", "no-such-queue")
need(form("web-app", SPEC, *owner), "the owner saves the rules of the own service, with known queues, as the form does")
need(write("web-app", *owner), "and by a merge patch")
bad_cat = copy.deepcopy(SPEC); bad_cat["categories"][1]["queue"] = "no-such-queue"
unknown(form("web-app", bad_cat, *owner), "an unknown queue in a category is refused", "no-such-queue")
unknown(form("web-app", {**SPEC, "defaultQueue": "no-such-queue"}, *owner), "an unknown default queue is refused", "no-such-queue")
unknown(form("web-app", {**bad_cat, "defaultQueue": "other"}), "an administrator's too, and every unknown one is named", "other, no-such-queue")
need(form("database", {"defaultQueue": "", "categories": [{"name": "a", "title": "A", "queue": ""}]}), "empty queues mean none and are accepted")
unknown(k("create", "-f", "-", inp=json.dumps({**ex, "metadata": {"name": "by-hand", "namespace": NS}, "spec": {"defaultQueue": "no-such-queue"}})), "an unknown queue is refused at creation too", "no-such-queue")
need(k("-n", NS, "get", f"supportrules.{GROUP}", "web-app", *owner), "the owner reads them")
refused(write("database", *owner), "the owner can't change another service")
refused(k("-n", NS, "delete", f"supportrules.{GROUP}", "web-app", *owner), "the owner can't delete them")
refused(k("-n", NS, "create", "-f", "-", *owner, inp=json.dumps({**ex, "metadata": {"name": "new", "namespace": NS}})), "the owner can't create others")
for kind, n in (("supportrules", "web-app"), ("supportrules", "database"), ("supportqueues", "support-queues")):
    need(k("-n", NS, "get", f"{kind}.{GROUP}", n, *person), f"people who raise requests read {kind}/{n}")
need(k("-n", NS, "get", f"supportqueues.{GROUP}", "support-queues", *owner), "the owner reads the list of queues")
for who, text in ((owner, "the owner"), (person, "a person who raises requests")):
    refused(k("-n", NS, "patch", f"supportqueues.{GROUP}", "support-queues", "--type=merge", "-p", '{"spec":{"queues":[]}}', *who), text + " can't change the list of queues")
# an administrator's hand edit would leave the form and the check with two different lists
for what, q in (("another queue", [*QUEUES, {"name": "by-hand", "title": "By hand"}]), ("another title", [{**QUEUES[0], "title": "Renamed"}, *QUEUES[1:]])):
    r = k("-n", NS, "patch", f"supportqueues.{GROUP}", "support-queues", "--type=merge", "-p", json.dumps({"spec": {"queues": q}}))
    row(r.returncode != 0 and "Change supportQueues of the organisation" in r.stderr, f"{what} written into the list by hand is refused and names the place to change: " + (r.stderr or r.stdout).strip()[:300])
need(k("-n", NS, "label", f"supportqueues.{GROUP}", "support-queues", "note=x"), "a change that leaves the list alone passes")
# control for the two rows on the owner: with a right on the list the same person gets through
need(k("-n", NS, "create", "role", "queue-writer", "--verb=get,patch", f"--resource=supportqueues.{GROUP}"), "control: a role that may change the list")
need(k("-n", NS, "create", "rolebinding", "queue-writer", "--role=queue-writer", "--group=web-app-owners"), "control: for the owner's group")
time.sleep(1)
need(k("-n", NS, "label", f"supportqueues.{GROUP}", "support-queues", "note2=x", *owner), "control: now the owner can write it, so the refusals above come from the missing right")
k("-n", NS, "delete", "rolebinding,role", "queue-writer")
# what the portal needs to find the organisations, and nothing more
k("-n", NS, "create", "secret", "generic", "zendesk-request-token", "--from-literal=access_token=made-up")
need(k("-n", NS, "get", f"zendeskrequestconfigurations.{GROUP}", *owner), "the owner lists the organisation's configurations")
need(k("-n", NS, "get", f"zendeskrequestconfigurations.{GROUP}", "example", *owner), "and reads one")
refused(k("-n", NS, "get", "secret", "zendesk-request-token", *owner), "the owner can't read the Secret they name")
refused(k("-n", NS, "label", f"zendeskrequestconfigurations.{GROUP}", "example", "note=x", *owner), "nor change a configuration")
REQUEST = json.dumps({"apiVersion": f"{GROUP}/v2", "kind": "ZendeskRequest", "metadata": {"name": "by-owner", "namespace": NS},
                      "spec": {"configurationRef": {"name": "example", "namespace": NS}, "subject": "s", "description": "d", "krateo_reference": "r"}})
refused(k("create", "--dry-run=server", "-f", "-", *owner, inp=REQUEST), "nor file a request")
need(k("create", "--dry-run=server", "-f", "-", *person, inp=REQUEST), "control: a person who raises requests can, with the same request")
refused(write("web-app", *person), "and can't change them")
refused(k("-n", NS, "get", f"supportrules.{GROUP}", "web-app", "--as=eve", "--as-group=strangers"), "nobody else reads them")
row(k("-n", NS, "get", "role", "support-rules-owner-database").returncode != 0, "a service without owner groups gives nobody a right")
need(write("database", spec={"defaultQueue": "general-support"}), "an administrator changes it")
r = write("web-app", *owner, spec={"defaultQueue": "Not A Queue"})
row(r.returncode != 0 and "default queue" in r.stderr, "the owner's wrong value is refused with the kind's own sentence")

# ---- what the owner wrote stays
before = rules("web-app")
row(before is not None and before.get("spec") == SPEC, "the written rules are stored as sent")


def same(text):
    now = rules("web-app")
    row(now is not None and now.get("spec") == SPEC and now["metadata"]["uid"] == before["metadata"]["uid"], text)


need(helm(CHART, orgs(OWNED, FREE, {"blueprint": "queue-service"}, conversation=False)), "an update that adds a service")
same("keeps the rules")
row(rules("queue-service") is not None, "and creates the new object")
need(helm(CHART, orgs(OWNED, FREE, supportQueues=[*QUEUES, {"name": "extra", "title": "Extra"}])), "an update that adds a queue")
same("keeps the rules")
soon(lambda: k("-n", NS, "patch", f"supportrules.{GROUP}", "web-app", "--type=merge", "--dry-run=server", "-p", '{"spec":{"defaultQueue":"extra"}}', *owner), "and the new queue can be used")
unknown(form("web-app", {**SPEC, "defaultQueue": "no-such-queue"}, *owner), "while an unknown one is still refused", "no-such-queue")

# ---- another organisation: its list does not count here, and its first objects get past an active policy
OTHER = [{"name": f"other{i}", "namespace": f"zk-rules-{i}", "createNamespace": True, "tokenSecretRef": {"name": "t"},
          "supportQueues": [{"name": "only-there", "title": "Only there"}], "supportRules": [{"blueprint": "web-app"}]} for i in range(15)]
r = helm(CHART, orgs(OWNED, FREE, others=OTHER))
need(r, "15 more organisations in one update, while the check is active")
unknown(form("web-app", {**SPEC, "defaultQueue": "only-there"}, *owner), "another organisation's queue does not count", "only-there")
soon(lambda: k("-n", "zk-rules-3", "patch", f"supportrules.{GROUP}", "web-app", "--type=merge", "-p", '{"spec":{"defaultQueue":"only-there"}}'), "it counts in its own organisation")

# ---- a queue leaves the list while a rule names it, and the list is missing
need(helm(CHART, orgs(OWNED, FREE, supportQueues=[q for q in QUEUES if q["name"] != "network-support"])), "a queue that a rule names is taken off the list")
same("keeps the rules")
until_refused(lambda: k("-n", NS, "patch", f"supportrules.{GROUP}", "database", "--type=merge", "--dry-run=server", "-p", '{"spec":{"defaultQueue":"network-support"}}'), "a new rule can't name it any more", "network-support")
need(k("-n", NS, "get", f"supportrules.{GROUP}", "web-app", *person), "people still read the rule that names it")
need(k("-n", NS, "label", f"supportrules.{GROUP}", "web-app", "note=x"), "a change that leaves the rules alone still passes")
unknown(form("web-app", {**SPEC, "defaultQueue": ""}, *owner), "the next change of the rules has to drop that queue", "network-support")
need(k("-n", NS, "delete", f"supportqueues.{GROUP}", "support-queues"), "the list is deleted by hand")
time.sleep(3)
unknown(form("web-app", {**SPEC, "defaultQueue": "no-such-queue"}, *owner), "the check holds without the object: it carries the queues itself", "no-such-queue, network-support")
need(helm(CHART, orgs(OWNED, FREE)), "the next update")
row(k("-n", NS, "get", f"supportqueues.{GROUP}", "support-queues").returncode == 0, "brings the list back")
time.sleep(3)
same("keeps the rules")
need(helm(OCI, orgs(), "--version", OLD), f"the way back to {OLD}")
same("keeps the rules")
row(k("-n", NS, "get", "role", "support-rules-owner-web-app").returncode != 0, "and takes the owner's right away")
need(helm(CHART, orgs(OWNED, FREE)), "the update from there")
same("finds them again")
time.sleep(5)
need(write("web-app", *owner), "and the owner can change them again")
need(helm(CHART, orgs(FREE)), "an entry is removed")
same("its rules stay")
refused(write("web-app", *owner), "its owner has no right any more")

need(helm(CHART, orgs(OWNED, FREE)), "the entry comes back")
same("its rules are untouched")

# ---- the same name in two namespaces, one of them without any queue; removing one organisation leaves the other's check
def twin(x, *queues):
    return {"name": "twin", "namespace": f"zk-twin-{x}", "tokenSecretRef": {"name": "t"},
            "supportQueues": [{"name": q, "title": q.capitalize()} for q in queues], "supportRules": [{"blueprint": "web-app"}]}


def in_twin(x, q):
    # never stored: a save that got in before the new check is active would make every repeat an unchanged one, which passes
    return k("-n", f"zk-twin-{x}", "patch", f"supportrules.{GROUP}", "web-app", "--type=merge", "--dry-run=server", "-p", json.dumps({"spec": {"defaultQueue": q}}))


for x in "ab":   # namespaces that exist already, as an administrator's own do
    k("create", "ns", f"zk-twin-{x}")
need(helm(CHART, orgs(OWNED, FREE, others=[twin("a", "only-a"), twin("b")])), "two organisations with the same name in two namespaces, one without queues")
until_refused(lambda: in_twin("b", "only-a"), "no queues at all: every queue is refused", "only-a")
need(in_twin("b", ""), "no queues at all: an empty queue is accepted")
need(in_twin("a", "only-a"), "the other one's own queue is accepted")
until_refused(lambda: in_twin("a", "no-such-queue"), "and an unknown one is refused there", "no-such-queue")
need(helm(CHART, orgs(OWNED, FREE, others=[twin("b")])), "the first of the two is removed")
soon(lambda: in_twin("a", "no-such-queue"), "control: its check is gone, so the refusals above come from the check")
unknown(in_twin("b", "only-a"), "the other one's check is still there", "only-a")
same("keeps the rules")

# ---- the owner reads the blueprint's record, that one and no other
CD, REC = "compositiondefinitions.core.krateo.io", "zk-records"
READS = {**OWNED, "definitionNamespace": REC}
SECOND = {"name": "second", "namespace": "zk-rules-second", "createNamespace": True, "tokenSecretRef": {"name": "t"},
          "supportRules": [{"blueprint": "web-app", "ownerGroups": ["second-owners"], "definitionNamespace": REC}]}
DB_ONLY = {**FREE, "definitionNamespace": REC}


def record(name, *who, ns=REC):
    return k("-n", ns, "get", CD, name, *who)


def readers():
    r = k("get", "role,rolebinding", "-A", "-o", "json")
    return sorted({(i["metadata"]["namespace"], i["metadata"]["name"]) for i in json.loads(r.stdout)["items"] if ".support-rules-owner-" in i["metadata"]["name"]}) if r.returncode == 0 else r.stderr


if k("get", "crd", CD).returncode != 0:      # a stand-in where core-provider isn't installed
    need(k("create", "-f", "-", inp=json.dumps({"apiVersion": "apiextensions.k8s.io/v1", "kind": "CustomResourceDefinition", "metadata": {"name": CD},
        "spec": {"group": "core.krateo.io", "scope": "Namespaced", "names": {"kind": "CompositionDefinition", "plural": "compositiondefinitions", "singular": "compositiondefinition"},
                 "versions": [{"name": "v1alpha1", "served": True, "storage": True, "schema": {"openAPIV3Schema": {"type": "object", "x-kubernetes-preserve-unknown-fields": True}}}]}})), "a stand-in for the kind of the records")
    need(k("wait", "--for=condition=Established", f"crd/{CD}", "--timeout=60s"), "it is served")
need(helm(CHART, orgs(READS, FREE)), "a namespace that doesn't exist doesn't break the update")
row(readers() == [], f"and gives nobody a right: {readers()}")
same("keeps the rules")
need(write("web-app", *owner), "the owner's other rights are there")
k("create", "ns", REC)
need(helm(CHART, orgs(READS, FREE)), "the next update, now that the namespace exists")
row(readers() == [(REC, f"{NS}.support-rules-owner-web-app")], f"adds the right: {readers()}")
time.sleep(1)
r = record("web-app", *owner)
row(r.returncode != 0 and "NotFound" in r.stderr, "a record that isn't there: not found, and nothing else breaks: " + r.stderr.strip()[:200])
refused(record("web-app", "--as=eve", "--as-group=strangers"), "control: somebody without the right is refused, not told that it's missing")
for ns in (REC, NS):
    for n in ("web-app", "database"):
        need(k("-n", ns, "create", "-f", "-", inp=json.dumps({"apiVersion": "core.krateo.io/v1alpha1", "kind": "CompositionDefinition", "metadata": {"name": n},
            "spec": {"chart": {"url": "oci://registry.example.invalid/" + n, "version": "0.0.1"}}})), f"the record {ns}/{n}")
need(record("web-app", *owner), "the owner reads the own blueprint's record")
refused(record("database", *owner), "the owner can't read another record in the same namespace")
refused(record("web-app", *owner, ns=NS), "nor one with the same name in another namespace")
refused(k("-n", REC, "get", CD, *owner), "nor list them")
refused(k("-n", REC, "label", CD, "web-app", "note=x", *owner), "nor change the own one")
refused(k("-n", REC, "delete", CD, "web-app", *owner), "nor delete it")
refused(record("web-app", *person), "people who raise requests get no right on it")
need(helm(CHART, orgs(READS, DB_ONLY, others=[SECOND])), "a second organisation with owners of its own, the same blueprint and the same namespace; a service without owners")
row(readers() == sorted([(REC, f"{NS}.support-rules-owner-web-app"), (REC, "zk-rules-second.support-rules-owner-web-app")]), f"each organisation has its own, the service without owners none: {readers()}")
time.sleep(1)
need(record("web-app", *owner), "the first one's owner still reads it")
need(record("web-app", "--as=sam", "--as-group=second-owners"), "the second one's owner too")
need(helm(CHART, orgs(OWNED, FREE)), "the setting is taken out")
row(readers() == [], f"the rights are gone: {readers()}")
time.sleep(1)
refused(record("web-app", *owner), "the owner can't read the record any more")
need(helm(CHART, orgs(READS, FREE)), "the setting comes back")
need(k("delete", "ns", REC, "--timeout=120s"), "the namespace is deleted")
need(helm(CHART, orgs(READS, FREE)), "an update after that succeeds")
row(readers() == [], f"and leaves the right out: {readers()}")
same("keeps the rules")

# control: a chart that writes a spec would overwrite the owner's, so the rows above can turn red
bad = os.path.join(W, "bad")
shutil.copytree(CHART, bad)
t = os.path.join(bad, "templates", "support-rules.yaml")
s = open(t).read()
mark = "spec: {}\n"
assert s.count(mark) == 1
open(t, "w").write(s.replace(mark, mark.replace("{}", "{defaultQueue: network-support}")))
r = helm(bad, orgs(OWNED, FREE))
row((rules("database") or {}).get("spec", {}).get("defaultQueue") == "network-support" or "conflict" in r.stderr, "control: a chart that writes a spec overwrites what was written (Helm 3) or is refused for it (Helm 4), so these checks can fail")

need(k("get", "validatingadmissionpolicy", f"{NS}.example.support-rules", f"{NS}.example.support-queues"), "the organisation's two checks are there")
need(run("helm", "uninstall", REL, "-n", "krateo-system", "--wait", "--timeout", "3m"), "zendesk-organisations is removed")
need(run("helm", "uninstall", "zo-crd", "-n", "krateo-system", "--wait", "--timeout", "3m"), "zendesk-organisations-crd is removed")
row(k("get", "validatingadmissionpolicy", f"{NS}.example.support-rules", "--ignore-not-found", "-o", "name").stdout == "" and k("get", "validatingadmissionpolicy", f"{NS}.example.support-queues").returncode != 0, "the check went with zendesk-organisations")
row(rules("web-app") is not None and rules("database") is not None, "the kind and the rules are still there")
print(f"RESULT fails={fails}")
sys.exit(1 if fails else 0)
