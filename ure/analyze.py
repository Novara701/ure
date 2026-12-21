"""Compares findings across sources. These are heuristics and the report says so: a flagged
disagreement means "look at both", never "this one is wrong"."""
import datetime

from . import textutil


def _terms(f):
    return f["_terms"] if "_terms" in f else textutil.term_set(f["text"])


def cluster(findings, threshold=0.4):
    clusters = []
    for f in sorted(findings, key=lambda x: -x["score"]):
        t = _terms(f)
        for c in clusters:
            if textutil.jaccard(t, c["terms"]) >= threshold:
                c["findings"].append(f)
                c["terms"] |= t
                break
        else:
            clusters.append({"terms": set(t), "findings": [f]})
    return clusters


def independent_groups(source_ids, sources):
    """Group sources that share an origin or repeat each other. Returns the number of independent groups."""
    ids = list(dict.fromkeys(source_ids))
    parent = {i: i for i in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            sa, sb = sources[a], sources[b]
            same_origin = sa["origin"] == sb["origin"]
            repeats = textutil.jaccard(set(sa["shingles"]), set(sb["shingles"])) >= 0.5
            if same_origin or repeats:
                parent[find(a)] = find(b)
    return len({find(i) for i in ids})


def disagreements(findings):
    """Pairs of findings from different sources that share a subject but differ on a date, a figure or polarity."""
    out, seen = [], set()
    items = [(f, _terms(f), textutil.years_in(f["text"]), textutil.figures_in(f["text"]), textutil.has_negation(f["text"])) for f in findings]
    for i, (a, ta, ya, na, pa) in enumerate(items):
        for b, tb, yb, nb, pb in items[i + 1:]:
            if a["sid"] == b["sid"]:
                continue
            shared = ta & tb
            if len(shared) < 4 or textutil.jaccard(ta, tb) < 0.3:
                continue
            kind = None
            if ya and yb and not (ya & yb) and len(ya) <= 3 and len(yb) <= 3:
                kind = "The sources give different dates."
            elif na and nb and not (na & nb) and len(na) <= 2 and len(nb) <= 2:
                kind = "The sources give different figures."
            elif pa != pb and len(shared) >= 5:
                kind = "One source states the opposite of the other."
            if not kind:
                continue
            key = tuple(sorted((a["fid"], b["fid"])))
            if key in seen:
                continue
            seen.add(key)
            out.append({"a": a["fid"], "b": b["fid"], "kind": kind, "shared": sorted(shared)[:6]})
    return out


def strengths(clusters, sources, conflicted_fids, this_year=None):
    """Return {fid: {"strength": ..., "independent": n, "sources": [sids]}} for every finding."""
    this_year = this_year or datetime.date.today().year
    out = {}
    for c in clusters:
        sids = list(dict.fromkeys(f["sid"] for f in c["findings"]))
        ok = [s for s in sids if sources[s]["status"] in ("verified", "partial", "conflicting")]
        n = independent_groups(ok, sources) if ok else 0
        has_verified = any(sources[s]["status"] == "verified" for s in ok)
        years = [sources[s]["year"] for s in sids if sources[s]["year"]]
        recent = bool(years) and all(y >= this_year - 1 for y in years)
        disputed = any(f["fid"] in conflicted_fids for f in c["findings"])
        if disputed:
            label = "disputed"
        elif n >= 2 and has_verified:
            label = "strong"
        elif recent and n <= 2:
            label = "emerging"
        else:
            label = "limited"
        for f in c["findings"]:
            out[f["fid"]] = {"strength": label, "independent": n, "sources": sids}
    return out
