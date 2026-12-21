"""Turns a question into directions to search. Rule-based: the plan depends on the words of the question
and, for later rounds, on what the first round actually found."""
import datetime
import re
from collections import Counter

from . import textutil

LEAD_INS = [
    (r"^(please\s+)?(can you\s+)?(compare)\s+", "compare"),
    (r"^(what|which)\s+(caused|causes|led to)\s+", "causes"),
    (r"^(why)\s+(did|does|is|are|was|were)\s+", "why"),
    (r"^(how)\s+(does|do|did|is|are|can|could)\s+", "how"),
    (r"^(what|who)\s+(is|are|was|were|does|do|did)\s+", "define"),
    (r"^(please\s+)?(can you\s+)?(investigate|examine|research|explain|describe|discuss|analy[sz]e|look into|find out about|tell me about|tell me)\s+", "investigate"),
]
COMPARE = [
    re.compile(r"\bdifferences?\s+between\s+(.+?)\s+and\s+(.+)", re.I),
    re.compile(r"^(?:compare\s+)?(.+?)\s+(?:vs\.?|versus)\s+(.+)", re.I),
    re.compile(r"^compare\s+(.+?)\s+(?:and|with|to)\s+(.+)", re.I),
]
CURRENT = re.compile(r"\b(latest|current|currently|today|recent|recently|this year|as of|202[4-9])\b", re.I)

LEXICON = {
    "religion": "bible biblical church christian christianity islam islamic quran muslim god theology theological scripture gospel faith prayer pastor bishop sermon hindu buddhist buddhism jewish judaism worship ministry denomination covenant".split(),
    "government": "government parliament assembly senate legislature legislative constitution constitutional election minister ministry policy public administration governance federal state council cabinet democracy regulation agency".split(),
    "law": "law legal court statute legislation judge judicial rights liability contract treaty case ruling tribunal".split(),
    "medicine": "disease health clinical patient treatment therapy drug medical symptoms diagnosis vaccine cancer diabetes infection hospital surgery mental epidemic".split(),
    "science": "physics chemistry biology experiment energy molecule cell species quantum gene climate evolution particle theory laboratory".split(),
    "history": "war empire ancient medieval revolution colonial century dynasty battle independence historical history treaty kingdom".split(),
    "sports": "football soccer club league cup match player coach championship tournament basketball cricket tennis olympic team season goal".split(),
    "technology": "software algorithm network internet computer programming blockchain security encryption database hardware machine learning protocol".split(),
    "economics": "economy economic inflation trade market gdp finance bank currency tax investment unemployment growth price".split(),
    "society": "discrimination inequality culture social gender migration poverty education community identity racism society".split(),
    "environment": "climate environment pollution biodiversity conservation emissions ecosystem forest water energy sustainability".split(),
}
FACETS = {
    "religion": [("Primary texts", "scripture passages text"), ("Interpretation", "interpretation theology commentary"), ("Historical context", "history historical context"), ("Traditions compared", "denominations traditions views")],
    "government": [("Legal framework", "constitution law legislation"), ("Structure and functions", "structure functions powers"), ("History", "history development"), ("Official records", "official report government")],
    "law": [("Statutes", "statute legislation"), ("Case law", "case law court decisions"), ("Commentary", "legal analysis commentary"), ("History", "history development")],
    "medicine": [("Clinical evidence", "clinical trial evidence"), ("Reviews", "systematic review"), ("Epidemiology", "prevalence epidemiology"), ("Guidelines", "guidelines recommendations")],
    "science": [("Mechanisms", "mechanism"), ("Experimental evidence", "experimental evidence study"), ("Reviews", "review"), ("Applications", "applications")],
    "history": [("Causes", "causes origins"), ("Course of events", "events timeline"), ("Consequences", "consequences legacy"), ("Historians' accounts", "historians interpretation")],
    "sports": [("Background", "history"), ("Records and results", "records results statistics"), ("Key figures", "players coaches"), ("Performance analysis", "performance analysis")],
    "technology": [("How it works", "architecture how it works"), ("Development history", "history development"), ("Applications", "applications use cases"), ("Risks and limits", "limitations risks security")],
    "economics": [("Data", "statistics data"), ("Policy", "policy effects"), ("Theory", "theory model"), ("History", "history")],
    "society": [("Definitions", "definition concept"), ("Law and policy", "law policy"), ("Effects", "effects impact"), ("Historical background", "history")],
    "environment": [("Evidence", "evidence measurements"), ("Causes", "causes drivers"), ("Policy", "policy"), ("Impacts", "impacts")],
    "general": [("Overview", "overview"), ("History", "history background"), ("Debates", "debate criticism"), ("Evidence", "study evidence")],
}


def _clean_subject(q):
    q = re.sub(r"\s+", " ", q).strip().rstrip("?.! ")
    intent = "investigate"
    for pat, name in LEAD_INS:
        m = re.match(pat, q, re.I)
        if m:
            q = q[m.end():].strip()
            intent = name
            break
    return q, intent


def analyze(query):
    original = re.sub(r"\s+", " ", query).strip()
    subject, intent = _clean_subject(original)
    compare = None
    for pat in COMPARE:
        m = pat.search(original.rstrip("?. "))
        if m:
            a, b = m.group(1).strip(" ,"), m.group(2).strip(" ,")
            if a and b:
                compare, intent = [a, b], "compare"
                break
    search_text = " ".join(
        w for w in textutil.tokens(subject) if w not in textutil.STOP and w not in textutil.FILLER and len(w) > 1
    ) or " ".join(textutil.tokens(original))
    terms = textutil.content_terms(subject or original) or textutil.content_terms(original)
    stems = set(terms)
    best, best_hits = "general", 0
    for name, words in LEXICON.items():
        hits = len(stems & {textutil.stem(w) for w in words})
        if hits > best_hits:
            best, best_hits = name, hits
    return {
        "query": original, "subject": subject, "search_text": search_text, "terms": sorted(set(terms)),
        "intent": intent, "discipline": best, "discipline_hits": best_hits, "compare": compare,
        "needs_current": bool(CURRENT.search(original)),
    }


def _direction(idx, label, queries, terms):
    return {"id": f"d{idx}", "label": label, "queries": queries, "terms": sorted(set(terms))}


def plan(an, cfg, exclude=()):
    st = an["search_text"]
    dirs = [_direction(1, "Core question", [st], an["terms"])]
    n = 2
    if an["compare"]:
        for item in an["compare"]:
            words = " ".join(w for w in textutil.tokens(item) if w not in textutil.STOP)
            dirs.append(_direction(n, item.strip().capitalize() if item.islower() else item.strip(), [words], textutil.content_terms(item)))
            n += 1
        both = " ".join(w for w in textutil.tokens(" ".join(an["compare"])) if w not in textutil.STOP)
        dirs.append(_direction(n, "Direct comparison", [f"{both} comparison"], ["comparison", "difference", "compare"]))
        n += 1
    if an["needs_current"]:
        year = datetime.date.today().year
        dirs.append(_direction(n, "Recent developments", [f"{st} {year}", f"{st} recent"], ["recent", "new", str(year)]))
        n += 1
    for label, suffix in FACETS[an["discipline"]]:
        if len(dirs) >= cfg["directions"]:
            break
        dirs.append(_direction(n, label, [f"{st} {suffix}"], textutil.content_terms(suffix)))
        n += 1
    dirs = [d for d in dirs if d["id"] not in set(exclude)]
    return dirs[: cfg["directions"]] if cfg["directions"] < len(dirs) else dirs


def expansion(an, candidates, used_queries, limit, next_index):
    """Pick new directions from what the previous round found: topics that several records share,
    then word pairs that recur across abstracts. Both come from the retrieved records, not a template."""
    qterms = set(an["terms"])
    topic_count = Counter()
    for c in candidates:
        for t in dict.fromkeys(c.topics):
            topic_count[t] += 1
    picks = []
    for topic, n in topic_count.most_common(20):
        if n < 2:
            break
        if set(textutil.content_terms(topic)) <= qterms:
            continue
        picks.append(topic)
    if len(picks) < limit:
        pair_count = Counter()
        for c in candidates:
            toks = textutil.content_terms(c.abstract[:1500])
            seen = set()
            for a, b in zip(toks, toks[1:]):
                if a == b or {a, b} & qterms:
                    continue
                seen.add(f"{a} {b}")
            pair_count.update(seen)
        for pair, n in pair_count.most_common(30):
            if n < 3:
                break
            picks.append(pair)
    out = []
    for concept in picks:
        q = f"{an['search_text']} {concept}".strip()
        if q.lower() in used_queries:
            continue
        out.append(_direction(next_index + len(out), concept[:1].upper() + concept[1:], [q], textutil.content_terms(concept)))
        if len(out) >= limit:
            break
    return out
