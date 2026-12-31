#!/usr/bin/env python3
"""No name of the generated kinds appears twice. No cluster.

Kubernetes keeps kind and list kind of one API group in one set of names, and plural, singular and short names in another. A CRD
whose name is taken is stored but never served (NamesAccepted=False). The list kind isn't written anywhere in this chart: it is the
kind followed by "List", so a kind called ZendeskRequestList takes the list kind of ZendeskRequest.
This renders the chart with every kind switched on, adds the <Kind>Configuration oasgen-provider generates beside each, and looks for
a name that two of them claim. The end-to-end suite reads NamesAccepted and Established from a real API server.

Usage: python3 -I test/contract/test_names.py     (needs helm, PyYAML)
"""
import os, re, sys
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_comments_reply as base


def plural(word):
    """What oasgen-provider's inflection library makes of the words used here."""
    return word[:-1] + "ies" if re.search(r"[^aeiou]y$", word) else word + "es" if re.search(r"(s|x|z|ch|sh)$", word) else word + "s"


def clashes(kinds):
    """[(name, first kind, second kind)] over the kinds of one group."""
    found, taken = [], {}
    for kind in kinds:
        low = kind.lower()
        for space, names in (("kind", {kind, kind + "List"}), ("resource", {low, plural(low)})):
            for name in sorted(names):
                if (space, name) in taken:
                    found.append((name, taken[space, name], kind))
                taken.setdefault((space, name), kind)
    return found


def main():
    switches = yaml.safe_load(open(os.path.join(base.ROOT, "helm", "zendesk-kog", "values.yaml")))["restDefinitions"]
    docs = base.render(*[f"restDefinitions.{n}.enabled=true" for n in switches])
    rds = [d["spec"] for d in docs.values() if d["kind"] == "RestDefinition"]
    base.check("every kind of the chart is rendered", len(rds) == len(switches) >= 5, [r["resource"]["kind"] for r in rds])
    base.check("all in one API group", len({r["resourceGroup"] for r in rds}) == 1, rds)
    kinds = [k for r in rds for k in (r["resource"]["kind"], r["resource"]["kind"] + "Configuration")]
    base.check("names: none appears twice (list kinds counted)", clashes(kinds) == [], clashes(kinds))
    planted = [k.replace("ZendeskRequestOverview", "ZendeskRequestList") for k in kinds]
    base.check("PLANTED: a kind named ZendeskRequestList is found, for its reason", planted != kinds
               and [c[0] for c in clashes(planted)] == ["ZendeskRequestList"], clashes(planted))
    base.check("PLANTED: the same kind twice is found", "ZendeskRequest" in [c[0] for c in clashes(kinds + ["ZendeskRequest"])])
    print(f"{sum(base.RESULTS)}/{len(base.RESULTS)} checks passed")
    return 0 if all(base.RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
