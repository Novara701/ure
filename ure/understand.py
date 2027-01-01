"""Turns a question into directions to search. Rule-based: the plan depends on the words of the question
and, for later rounds, on what the first round actually found."""
import datetime
import re
from collections import Counter

from . import comparison, textutil, year_review
from .creators import episode_request, video_link

LEAD_INS = [
    (r"^(?:where|when|how)\s+(?:did|does|do|was|were)\s+(.+?)\s+(?:come (?:about|from|into being)|originate|begin|start|first appear|invented|discovered)$", "origin"),
    (r"^(?:(?:what (?:is|are)|explain) )?(?:the )?(?:origins?|history) of\s+", "origin"),
    (r"^(?:please\s+)?(?:tell|give|write|narrate)(?: me)? (?:the |a )?(?:story|narrative|history) (?:of|behind|about)\s+", "story"),
    (r"^(please\s+)?(can you\s+)?(compare)\s+", "compare"),
    (r"^(what|which)\s+(caused|causes|led to)\s+", "causes"),
    (r"^(why)\s+(do|did|does|is|are|was|were|can|would)\s+", "why"),
    (r"^(how)\s+(does|do|did|is|are|can|could)\s+", "how"),
    (r"^(what|who)\s+(is|are|was|were|does|do|did)\s+", "define"),
    (r"^(please\s+)?(can you\s+)?(investigate|examine|research|explain|describe|discuss|analy[sz]e|look into|find out about|tell me about|tell me)\s+", "investigate"),
]
COMPARE = [
    re.compile(r"\bdifferences?\s+between\s+(.+?)\s+and\s+(.+)", re.I),
    re.compile(r"^(?:compare\s+)?(.+?)\s+(?:vs\.?|versus)\s+(.+)", re.I),
    re.compile(r"^compare\s+(.+?)\s+(?:and|with|to)\s+(.+)", re.I),
]
CURRENT = re.compile(r"\b(latest|current|currently|today|tonight|yesterday|recent|recently|live|breaking|news|headlines?|this (?:week|month|year|season)|as of)\b", re.I)

LEXICON = {
    "religion": "bible biblical church christian christianity islam islamic quran muslim god theology theological scripture gospel faith prayer pastor bishop sermon torah psalm testament catholic protestant orthodox mosque sunnah hadith koran hindu hinduism buddhist buddhism jewish judaism worship ministry denomination covenant".split(),
    "government": "government parliament assembly senate legislature legislative constitution constitutional election minister ministry policy public administration governance federal state council cabinet democracy regulation agency".split(),
    "law": "law legal court statute legislation judge judicial rights liability contract treaty case ruling tribunal".split(),
    "medicine": "disease health clinical patient treatment therapy drug medical symptoms diagnosis vaccine cancer diabetes infection hospital surgery mental epidemic sleep nutrition brain psychology dementia anxiety".split(),
    "science": "physics chemistry biology experiment energy molecule cell species quantum gene climate evolution particle theory laboratory".split(),
    "history": "war empire ancient medieval revolution colonial century dynasty battle independence historical history treaty kingdom".split(),
    "sports": "football soccer golf club league cup match player coach championship tournament basketball cricket tennis olympic olympics team season goal sport score fixture standings nba nfl epl uefa fifa afcon arsenal chelsea liverpool rugby baseball formula".split(),
    "technology": "technology tech ai artificial intelligence chatbot openai chatgpt programming python javascript smartphones startup software algorithm network internet computer programming blockchain security encryption database hardware machine learning protocol".split(),
    "economics": "business economy economic inflation trade market gdp finance bank currency tax investment unemployment growth price stock share sp500 earnings bond dividend portfolio revenue fiscal monetary naira exchange forex financial investing cryptocurrency bitcoin".split(),
    "news": "news headline breaking update journalism journalist".split(),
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
    "news": [("Official statements", "official statement"), ("Reporting", "reports"), ("Background", "background")],
    "sports": [("Records and results", "results scores"), ("Background", "history"), ("Key figures", "players coaches"), ("Performance analysis", "performance analysis")],
    "technology": [("How it works", "architecture how it works"), ("Development history", "history development"), ("Applications", "applications use cases"), ("Risks and limits", "limitations risks security")],
    "economics": [("Data", "statistics data"), ("Official reports", "official report"), ("Market analysis", "market analysis"), ("History", "history")],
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
            q = m[1] if name == "origin" and m.lastindex else q[m.end():].strip()
            intent = name
            break
    return q, intent


def analyze(query):
    original = re.sub(r"\s+", " ", query).strip()
    # Keep writing preferences for the author, away from provider queries and passage matching.
    topic = re.split(
        r"[,;.!?]\s*(?:(?:please|and)\s+)*(?:let it be|make (?:it|this)|(?:give|write) (?:me )?a "
        r"|be |explain in |in (?:great )?detail|very detailed|comprehensive\b)",
        original, maxsplit=1, flags=re.I,
    )[0]
    topic = re.sub(r"\s+(?:in (?:great |full )?detail|in depth|comprehensively|please)[.!?]*$", "", topic, flags=re.I)
    topic = re.sub(
        r"^(?:please )?(?:give me |write |provide )?(?:a |an )?(?:detailed|comprehensive|in[- ]depth) "
        r"(?:report|analysis|overview|account|summary) (?:on|of|about) ", "", topic, flags=re.I,
    )
    topic = re.sub(r"^(?:please )?(?:can|could|would) you (?:please )?", "", topic, flags=re.I)
    papers = bool(re.search(r"\b(?:research papers?|peer[- ]reviewed|academic (?:literature|papers?|research)|"
                            r"journal articles?|literature review|scientific studies|meta-analysis)\b", topic, re.I))
    if papers:
        topic = re.sub(r"^(?:(?:find|show|give|write|summari[sz]e|review|list|discuss|provide)(?: me)? )?"
                       r"(?:(?:a|the|an|recent|published|detailed|comprehensive|peer[- ]reviewed|academic|scientific|"
                       r"research|journal) )*(?:papers?|studies|articles?|literature review|literature|research) "
                       r"(?:on|of|about|into|regarding) ", "", topic, flags=re.I)
    # Distinguish a request for reactions from a factual question about a platform.
    blogs = bool(re.search(r"\b(?:blogs?|bloggers?|blog posts?)\b", topic, re.I))
    platform_re = r"Hacker News|Reddit|Mastodon|Lemmy|X|Twitter|Bluesky|TikTok|YouTube"
    platform = re.search(rf"\b(?:on|from) ({platform_re})\b", topic, re.I)
    platform_users = re.search(rf"\b({platform_re}) (?=users?\b)", topic, re.I)
    cleaned = topic
    if platform_users and not platform:
        platform = platform_users
        cleaned = topic[:platform.start()] + topic[platform.end():]
    cleaned = re.sub(rf"\b(?:on|from) (?:social media|{platform_re})\b", "", cleaned, flags=re.I)
    cleaned = " ".join(cleaned.split())
    trending = re.search(r"\btrending on (?:social media|" + platform_re + r") (?:about|for|in)\b", topic, re.I)
    discussion = not blogs and bool(trending or re.search(
        r"\b(?:what (?:are|do|did|have) (?:people|users|fans|developers|traders|everyone|folks) "
        r"(?:online )?(?:say|saying|think|thinking|said)|how (?:are|did) (?:people|users|fans) (?:react|reacting)"
        r"|social media (?:saying|talking)|(?:public|online|social media|community|fan) (?:reactions?|discussion|sentiment|opinion|response)"
        r"|(?:posts?|comments?|discussions?|reactions?) (?:from|on|about|to))\b", cleaned, re.I))
    if trending:
        topic = topic[trending.end():].strip()
    elif discussion:
        topic = re.sub(r"^.*?\b(?:saying|talking|say|think|thinking|said|reactions?|reacting|react|discussions?|sentiment|opinion|response|posts?|comments?)\s+(?:online\s+)?(?:about|to|of|on|around|regarding|over)\s+", "", cleaned, flags=re.I)
    if blogs:
        topic = re.sub(r"^(?:(?:show|find|search|give) (?:me )?)?(?:popular |recent |latest )?blogs?(?: posts?)? (?:on|about|covering) ", "", topic, flags=re.I)
        topic = re.sub(r"^what (?:are|do) bloggers (?:saying|say|think) (?:about|of) ", "", topic, flags=re.I)
    video = video_link(original)
    episodes = None if video else episode_request(original)
    if video or episodes:
        discussion = False
    subject, intent = _clean_subject(topic or original)
    if episodes:
        subject = episodes["topic"] or episodes["show"] or subject
    today = datetime.date.today()
    if not (video or episodes or discussion or papers):
        subject = year_review.review_subject(subject)
    review = None if video or episodes else year_review.requested_year(subject, today)
    if review:
        return {"query": original, "subject": str(review), "search_text": f"{review} world events",
                "terms": [str(review)], "intent": "year_review", "discipline": "history",
                "discipline_hits": 0, "compare": None, "ranking": None, "headlines": False,
                "story": True, "needs_current": False, "review_year": review,
                "through": min(today, datetime.date(review, 12, 31)).isoformat()}
    period = None if video or episodes or discussion else year_review.named_period(subject, today)
    if period and (papers or (intent != "investigate" and not re.search(
            r"\b(?:happened|events|timeline|year in review|recap)\b", subject, re.I))):
        period = None
    if period:
        subject = f"{period[0]} {period[1]}"
        intent = "timeline"
    subject = re.sub(r"^(?:everything that |what )?happened (?:in |to |during )?", "", subject, flags=re.I) or subject
    subject = re.sub(r"^everything (?:you (?:need to )?know )?about (?:the )?", "", subject, flags=re.I) or subject
    story = intent in {"story", "origin"} or bool(re.search(r"\b(?:story of|chronology|timeline|narrative|tell the story)\b", original, re.I))
    compare = None
    for pat in COMPARE:
        m = pat.search(topic.rstrip("?. "))
        if m:
            a, b = m.group(1).strip(" ,"), m.group(2).strip(" ,")
            if a and b:
                compare, intent = [a, b], "compare"
                break
    # Preserve common financial and geographic names that tokenization would split.
    subject = re.sub(r"\bU\.S\.(?:A\.)?", "United States", subject, flags=re.I)
    subject = re.sub(r"\bUS\b", "United States", subject)
    search_text = " ".join(
        w.removesuffix("'s") for w in textutil.tokens(subject) if w not in textutil.STOP and w not in textutil.FILLER and len(w) > 1
    ) or " ".join(textutil.tokens(original))
    terms = textutil.content_terms(subject or original) or textutil.content_terms(original)
    stems = set(terms)
    best, best_hits = "general", 0
    for name, words in LEXICON.items():
        hits = len(stems & {textutil.stem(w) for w in words})
        if hits > best_hits:
            best, best_hits = name, hits
    current = bool(CURRENT.search(original)) or (discussion and not textutil.years_in(original))
    if best == "economics" and not textutil.years_in(original) and stems & {"price", "rate", "quote"}:
        current = True
    if best == "sports" and stems & {"score", "fixture", "standing"} and not textutil.years_in(original):
        current = True
    if period:
        current = False
    if current:
        terms = textutil.current_terms(subject)
    if intent == "origin" and best == "general":
        best = "history"
    # Keep the original wording for the writer. Remove question scaffolding only
    # when there is a meaningful subject left to search for.
    if intent in {"why", "how", "causes"} and not current:
        shorter = re.sub(r"\b(?:makes? (?:me|us|you|people)|works?|happens?)\b", "", subject, flags=re.I)
        if len(textutil.term_set(shorter)) >= 2 or re.search(r"\bworks?$", subject, re.I):
            terms = textutil.content_terms(shorter) or terms
            search_text = " ".join(w for w in search_text.split() if textutil.stem(w) in terms) or search_text
    return {
        "query": original, "subject": subject, "search_text": search_text, "terms": sorted(set(terms)),
        "intent": intent, "discipline": best, "discipline_hits": best_hits, "compare": compare,
        "video": video, "episodes": episodes, "papers": papers,
        "period": period,
        "story": story, "needs_current": current, "discussion": discussion, "blogs": blogs,
        "platform": platform[1].lower() if platform and discussion else "",
        "ranking": comparison.criterion(original, subject) if not (compare or episodes or video) else None,
        "headlines": current and (not terms or bool(stems & {"news", "headline", "break", "update"})),
    }


def _direction(idx, label, queries, terms):
    return {"id": f"d{idx}", "label": label, "queries": queries, "terms": sorted(set(terms))}


def plan(an, cfg, exclude=()):
    if an.get("review_year"):
        dirs = year_review.directions(an["review_year"], cfg["directions"], datetime.date.fromisoformat(an["through"]))
        return [d for d in dirs if d["id"] not in exclude]
    if an.get("video"):
        return [_direction(1, "Public video listing", [an["video"][1]], [])]
    if an.get("episodes") and not an["episodes"]["topic"]:
        return [_direction(1, "Published episode notes", [an["episodes"]["show"]], an["terms"])]
    st = an["search_text"]
    canonical = textutil.alternate_spelling(st)
    dirs = [_direction(1, "Core question", [canonical], an["terms"])]
    if an.get("publication") or (an.get("discussion") and an.get("platform")):
        return dirs
    if an["headlines"] and not an["terms"]:
        return dirs
    n = 2
    if an.get("period"):
        topic, year = an["period"]
        dirs[0]["calendar"] = f"{year} in {topic}"
        for label, keywords in [("Chronology", "timeline major events"), ("Year in review", "year in review"),
                                ("Public affairs", "politics government"), ("Business and society", "economy society"),
                                ("Culture and sport", "culture sports"), ("Science and environment", "science environment")]:
            dirs.append(_direction(n, label, [f"{canonical} {keywords}"], textutil.content_terms(keywords)))
            n += 1
    if an.get("papers"):
        for label, keywords in [("Research reviews", "systematic review"), ("Original studies", "empirical study")]:
            dirs.append(_direction(n, label, [f"{canonical} {keywords}"], textutil.content_terms(keywords)))
            n += 1
    if an["intent"] in {"origin", "why", "how", "causes", "story"} and not (
            an["needs_current"] or an.get("ranking") or an.get("discussion") or an.get("episodes")):
        variants = []
        if an["intent"] in {"origin", "story"}:
            focus = " ".join(canonical.split()[:2]) if len(canonical.split()) >= 4 else canonical
            variants.extend([("Historical background", f"{focus} history"),
                             ("Early accounts", f"origins of {canonical}")])
        else:
            wording = " ".join(textutil.tokens(an["query"]))[:240]
            variants.append(("Question in context", wording))
        if st != canonical:
            variants.append(("Original spelling", st))
        for label, query in variants:
            if query != canonical:
                dirs.append(_direction(n, label, [query], textutil.content_terms(query)))
                n += 1
    if an["compare"]:
        for item in an["compare"]:
            words = " ".join(w for w in textutil.tokens(item) if w not in textutil.STOP)
            dirs.append(_direction(n, item.strip().capitalize() if item.islower() else item.strip(), [words], textutil.content_terms(item)))
            n += 1
        both = " ".join(w for w in textutil.tokens(" ".join(an["compare"])) if w not in textutil.STOP)
        dirs.append(_direction(n, "Direct comparison", [f"{both} comparison"], ["comparison", "difference", "compare"]))
        n += 1
    if (an["intent"] in {"why", "how", "causes", "investigate"} and not an["compare"]
            and not an.get("ranking") and len(st.split()) >= 4):
        # Ask for the concepts directly rather than appending more words to a long question.
        words = [w for w in st.split() if w not in {
            "affect", "affects", "impact", "impacts", "effect", "effects", "happen", "happened",
            "causes", "cause", "role", "relationship", "connection", "influence", "influences",
            "important", "main", "key", "work", "works", "everything", "understand", "know",
        }]
        if 2 <= len(words) < len(st.split()):
            dirs.append(_direction(n, "Key concepts", [" ".join(words)], textutil.content_terms(" ".join(words))))
            n += 1
    if an["needs_current"]:
        year = str(datetime.date.today().year)
        recent = " ".join(w for w in st.split() if w != year) + " " + year
        if recent == st:
            recent = f"{st} updates"
        dirs.append(_direction(n, "Recent developments", [recent], ["recent", "new", year]))
        n += 1
    if an.get("ranking"):
        for label, query in comparison.facets(an["ranking"]):
            dirs.append(_direction(n, label, [query], textutil.content_terms(query)))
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
    then word pairs that recur across abstracts or search previews."""
    qterms = set(an["terms"])
    topic_count = Counter()
    for c in candidates:
        # Reference topics are internal match keys, not searchable display phrases.
        if c.provider == "Wikipedia references":
            continue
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
        originals = {}
        for c in candidates:
            # Count inflections together but send only phrases that actually occurred.
            tokens = textutil.tokens((c.abstract or c.snippet)[:1500])
            seen = set()
            for a, b in zip(tokens, tokens[1:]):
                key = textutil.stem(a), textutil.stem(b)
                if (len(textutil.content_terms(f"{a} {b}")) != 2 or key[0] == key[1]
                        or set(key) & qterms):
                    continue
                originals.setdefault(key, Counter())[f"{a} {b}"] += 1
                seen.add(key)
            pair_count.update(sorted(seen))
        for pair, n in pair_count.most_common(30):
            if n < 3:
                break
            picks.append(originals[pair].most_common(1)[0][0])
    out = []
    for concept in picks:
        q = f"{an['search_text']} {concept}".strip()
        if q.lower() in used_queries:
            continue
        out.append(_direction(next_index + len(out), concept[:1].upper() + concept[1:], [q], textutil.content_terms(concept)))
        if len(out) >= limit:
            break
    return out
