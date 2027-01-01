#!/usr/bin/env python3
"""SupportRules end to end, against the current kubeconfig context (a disposable cluster that has zendesk-kog's kinds):
what the kind refuses and in which words, who may change which object, and that an update, the way back to an
older version and a removed entry keep what the owner wrote.
Usage: support_rules.py <zendesk-organisations-crd chart> <zendesk-organisations chart> <example>   Exit 0 = every row passed."""
import copy, json, os, shutil, subprocess, sys, tempfile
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


def orgs(*rules, **more):
    o = {"name": "example", "namespace": NS, "tokenSecretRef": {"name": "zendesk-request-token"}, "requesterGroups": ["desk-people"], **more}
    if rules:
        o["supportRules"] = list(rules)
    path = os.path.join(W, "values.yaml")
    yaml.safe_dump({"organisations": [o]}, open(path, "w"))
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
row(r.returncode != 0 and "install the chart zendesk-organisations-crd first" in r.stderr, "without the kind the install is refused and names the chart to install first: " + r.stderr.strip()[-300:])
row(k("-n", NS, "get", f"zendeskrequestconfigurations.{GROUP}", "example").returncode != 0, "and it changed nothing")

# ---- the kind
need(run("helm", "upgrade", "--install", "zo-crd", CRD_CHART, "-n", "krateo-system"), "zendesk-organisations-crd installs")
need(k("wait", "--for=condition=Established", f"crd/supportrules.{GROUP}", "--timeout=60s"), "the kind is served")
ex = yaml.safe_load(open(EXAMPLE))
ex["metadata"]["namespace"] = NS


def put(change=None):
    o = copy.deepcopy(ex)
    if change:
        change(o)
    return k("apply", "--server-side", "--dry-run=server", "--validate=strict", "--field-manager=t", "-f", "-", inp=json.dumps(o))


need(put(), "the example is accepted")
need(put(lambda o: o.pop("spec")), "an object without a spec is accepted")
need(put(lambda o: o.update(spec={})), "an empty spec is accepted")


def cats(f): return lambda o: f(o["spec"]["categories"])
def big(o):
    o["spec"]["categories"] = [{"name": f"c{i:02}" + "n" * 60, "title": f"{i:02}" + "t" * 78, "description": "d" * 200, "queue": "q" * 63, "subcategories": [f"s{j:02}" + "x" * 60 for j in range(30)]} for i in range(50)]
need(put(big), "50 full categories with 30 subcategories each are accepted")
bad = {
    "a name twice": (cats(lambda c: c[1].update(name="network")), "uplicate"),
    "a title twice": (cats(lambda c: c[1].update(title="Network")), "Give every category a title of its own"),
    "a subcategory twice": (cats(lambda c: c[0].update(subcategories=["dns", "dns"])), "uplicate"),
    "no name": (cats(lambda c: c[0].pop("name")), "name"),
    "no title": (cats(lambda c: c[0].pop("title")), "title: Required"),
    "a badly written name": (cats(lambda c: c[0].update(name="Net Work")), "for the name"),
    "a badly written queue": (cats(lambda c: c[0].update(queue="Net Work")), "for the queue"),
    "a badly written default queue": (lambda o: o["spec"].update(defaultQueue="Net Work"), "for the default queue"),
    "a badly written subcategory": (cats(lambda c: c[0].update(subcategories=["A b"])), "for each subcategory"),
    "a name of 64 characters": (cats(lambda c: c[0].update(name="n" * 64)), "63"),
    "an empty queue": (cats(lambda c: c[0].update(queue="")), "for the queue"),
    "a title of spaces": (cats(lambda c: c[0].update(title="  ")), "without spaces at its start"),
    "a title of 81 characters": (cats(lambda c: c[0].update(title="t" * 81)), "80"),
    "a description of 201 characters": (cats(lambda c: c[0].update(description="t" * 201)), "200"),
    "51 categories": (lambda o: o["spec"].update(categories=[{"name": f"c{i}", "title": f"t{i}"} for i in range(51)]), "50"),
    "31 subcategories": (cats(lambda c: c[0].update(subcategories=[f"s{i}" for i in range(31)])), "30"),
    "an unknown field": (cats(lambda c: c[0].update(group="x")), "group"),
}
for name, (change, want) in bad.items():
    r = put(change); msg = r.stderr.strip().replace("\n", " ")
    row(r.returncode != 0 and want in msg, f"refused: {name}: {msg[:420]}")
def nodes(s, p="spec"):
    yield p, s
    for n, c in (s.get("properties") or {}).items(): yield from nodes(c, p + "." + n)
    if isinstance(s.get("items"), dict): yield from nodes(s["items"], p + "[]")
crd = json.load(os.popen(f"kubectl get crd supportrules.{GROUP} -o json")); sp = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]
bare = [p for p, s in nodes(sp) if not s.get("title") or not s.get("description")]
row(not bare, f"every field has a title and a description {bare}")
open_ = [p for p, s in nodes(sp) if (s["type"] == "string" and "maxLength" not in s) or (s["type"] == "array" and "maxItems" not in s)]
row(not open_, f"every text and list has a limit {open_}")

# ---- who may do what
need(helm(CHART, orgs(OWNED, FREE)), "zendesk-organisations installs with two services")
row(all(rules(n) is not None and "spec" not in rules(n) for n in ("web-app", "database")), "both objects exist and are empty")
SPEC = ex["spec"]


def write(name, *who, spec=None):
    return k("-n", NS, "patch", f"supportrules.{GROUP}", name, "--type=merge", "-p", json.dumps({"spec": spec or SPEC}), *who)


def refused(r, text):
    row(r.returncode != 0 and "orbidden" in r.stderr, text + ("" if "orbidden" in r.stderr else ": " + (r.stderr or r.stdout).strip()[:300]))


owner = ("--as=ana", "--as-group=web-app-owners")
person = ("--as=ben", "--as-group=desk-people")
need(write("web-app", *owner), "the owner changes the rules of the own service")
need(k("-n", NS, "get", f"supportrules.{GROUP}", "web-app", *owner), "the owner reads them")
refused(write("database", *owner), "the owner can't change another service")
refused(k("-n", NS, "delete", f"supportrules.{GROUP}", "web-app", *owner), "the owner can't delete them")
refused(k("-n", NS, "create", "-f", "-", *owner, inp=json.dumps({**ex, "metadata": {"name": "new", "namespace": NS}})), "the owner can't create others")
need(k("-n", NS, "get", f"supportrules.{GROUP}", *person), "people who raise requests read all rules of the organisation")
refused(write("web-app", *person), "and can't change them")
refused(k("-n", NS, "get", f"supportrules.{GROUP}", "web-app", "--as=eve", "--as-group=strangers"), "nobody else reads them")
row(k("-n", NS, "get", "role", "support-rules-owner-database").returncode != 0, "a service without owner groups gives nobody a right")
need(write("database", spec={"defaultQueue": "database-support"}), "an administrator changes it")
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
need(helm(OCI, orgs(), "--version", OLD), f"the way back to {OLD}")
same("keeps the rules")
row(k("-n", NS, "get", "role", "support-rules-owner-web-app").returncode != 0, "and takes the owner's right away")
need(helm(CHART, orgs(OWNED, FREE)), "the update from there")
same("finds them again")
need(write("web-app", *owner), "and the owner can change them again")
need(helm(CHART, orgs(FREE)), "an entry is removed")
same("its rules stay")
refused(write("web-app", *owner), "its owner has no right any more")

# control: a chart that writes a spec would overwrite the owner's, so the rows above can turn red
bad = os.path.join(W, "bad")
shutil.copytree(CHART, bad)
t = os.path.join(bad, "templates", "support-rules.yaml")
s = open(t).read()
mark = "    helm.sh/resource-policy: keep\n"
assert s.count(mark) == 1
open(t, "w").write(s.replace(mark, mark + "spec: {defaultQueue: from-the-chart}\n"))
need(helm(bad, orgs(OWNED, FREE)), "control: a chart that writes a spec installs")
row((rules("database") or {}).get("spec", {}).get("defaultQueue") == "from-the-chart", "control: it overwrites what was written, so these checks can fail")

need(run("helm", "uninstall", REL, "-n", "krateo-system", "--wait", "--timeout", "3m"), "zendesk-organisations is removed")
need(run("helm", "uninstall", "zo-crd", "-n", "krateo-system", "--wait", "--timeout", "3m"), "zendesk-organisations-crd is removed")
row(rules("web-app") is not None and rules("database") is not None, "the kind and the rules are still there")
print(f"RESULT fails={fails}")
sys.exit(1 if fails else 0)
