"""Choose search endpoints per question, then balance relevance, freshness and variety."""
import datetime
import math
import re
from collections import Counter

from . import comparison, textutil, verify
from .community import Community, DevCommunity, HackerNews, social_url
from .publishers import Publisher, shortlist
from .creators import Podcasts, VideoLink
from .indicators import WorldBank, indicator_codes
from .providers import EuropePMC, GDELT, NewsFeed, Wikisource, Wikipedia, WebSearch, InternetArchive, StackExchange
from .year_review import OnThisDay


def select_providers(providers, an, publisher_limit=9):
    if an.get("publication"):
        return [p for p in providers if isinstance(p, Publisher) and p.name == an["publication"]]
    if an.get("video"):
        return [p for p in providers if isinstance(p, VideoLink) and p.name == an["video"][0]]
    if an.get("episodes") and not an["episodes"]["topic"]:
        return [p for p in providers if isinstance(p, Podcasts)]
    if an.get("review_year"):
        return [p for p in providers if isinstance(p, (Wikipedia, OnThisDay))
                or (isinstance(p, WebSearch) and p.kind == "web" and not isinstance(p, StackExchange))]
    if an.get("discussion") and an.get("platform"):
        # A platform-specific request only needs that index and its shared links.
        name = "x" if an["platform"] == "twitter" else an["platform"]
        return [p for p in providers if isinstance(p, Community) and p.name.lower() == name]
    topic = an["discipline"]
    news = (an["needs_current"] or str(datetime.date.today().year) in an["terms"]
            or (topic in {"news", "sports", "economics"} and not textutil.years_in(an["query"])))
    academic = an.get("papers") or set(an["terms"]) & {"journal", "paper", "study", "trial"}
    selected = []
    editions = shortlist(providers, an, publisher_limit)
    technical = topic == "technology" or bool(set(an["terms"]) & {"linux", "docker", "react", "sql", "git", "rust"})
    for p in providers:
        if isinstance(p, VideoLink):
            continue
        if isinstance(p, Podcasts):
            if an.get("episodes"):
                selected.append(p)
            continue
        if isinstance(p, Publisher):
            if p.name in editions:
                if p.name == "ESPN" and "football" in an["terms"] and "nfl" not in an["terms"]:
                    p = NewsFeed(p.name, p.role, "https://www.espn.com/espn/rss/soccer/news", "football")
                selected.append(p)
            continue
        if isinstance(p, DevCommunity):
            if technical and not textutil.years_in(an["subject"]):
                selected.append(p)
            continue
        if isinstance(p, Community):
            if an["terms"] and (an.get("discussion") or (
                    (news or technical) and not an.get("ranking") and not textutil.years_in(an["subject"])
                    and (technical or not isinstance(p, HackerNews)))):
                selected.append(p)
            continue
        if an.get("discussion") and not isinstance(p, WebSearch):
            continue
        if isinstance(p, InternetArchive) and topic not in {"history", "law", "religion", "government", "society"}:
            continue
        if isinstance(p, StackExchange) and not (set(an["terms"]) & {
                "program", "python", "javascript", "typescript", "java", "sql", "html", "css", "react", "flask",
                "docker", "kubernetes", "git", "compiler", "code", "linux", "django", "nodejs", "php", "rust"}):
            continue
        if isinstance(p, OnThisDay):
            continue
        if an["headlines"] and not an["terms"] and not isinstance(p, NewsFeed):
            continue
        if an["headlines"] and not academic and p.name in ("OpenAlex", "Crossref", "Wikisource", "Europe PMC"):
            continue
        if isinstance(p, EuropePMC) and not academic and topic not in {"medicine", "science", "environment"}:
            continue
        if isinstance(p, Wikisource) and topic not in {"religion", "law", "history", "government", "general"}:
            continue
        if isinstance(p, WorldBank) and not indicator_codes(an["search_text"]):
            continue
        if isinstance(p, (GDELT, NewsFeed)) and not news:
            continue
        if isinstance(p, NewsFeed) and p.name == "BBC News":
            # Each run gets its own endpoint, even when two people search concurrently.
            path = {"sports": "sport", "economics": "news/business"}.get(topic, "news/world")
            category = {"sports": "sports", "economics": "business", "news": "world"}.get(topic, "")
            if topic == "sports":
                for sport in ("football", "cricket", "tennis", "golf"):
                    if sport in an["terms"]:
                        path, category = "sport/" + sport, sport
                        break
            p = NewsFeed(p.name, p.role, f"https://feeds.bbci.co.uk/{path}/rss.xml", category)
        if isinstance(p, NewsFeed) and p.name == "The Guardian":
            path = {"sports": "sport", "economics": "business", "technology": "technology",
                    "science": "science", "environment": "environment"}.get(topic, "world")
            if topic == "sports" and "football" in an["terms"]:
                path = "football"
            p = NewsFeed(p.name, p.role, f"https://www.theguardian.com/{path}/rss",
                         "sports" if path == "sport" else path)
        selected.append(p)
    return selected


def tasks_for(providers, directions, an, counts, rounds_left=0):
    profile_search = an.get("ranking") and an["ranking"]["role"] and any(p.name == "Wikipedia" for p in providers)
    for direction in directions:
        for query in (direction["queries"][:1] if an.get("review_year") else direction["queries"]):
            for provider in providers:
                lookup = query
                if an.get("period") and direction.get("calendar") and isinstance(provider, Wikipedia):
                    yield provider, direction, direction["calendar"]
                    counts[provider.name] += 1
                if an.get("review_year"):
                    if isinstance(provider, Wikipedia):
                        lookup = direction["calendar"]
                    elif isinstance(provider, OnThisDay):
                        lookup = direction["archive"]
                        if not lookup:
                            continue
                    if lookup not in direction["queries"]:
                        direction["queries"].append(lookup)
                cap = getattr(provider, "max_queries", None)
                if profile_search and rounds_left == 0:
                    # Leave room to search by names discovered in the reference results.
                    if provider.name in {"Mwmbl", "SearXNG", "Brave", "Wikisource", "OpenAlex", "Crossref"}:
                        cap = 1
                if not an.get("papers") and (an["needs_current"] or an["discipline"] == "sports") and provider.name in ("OpenAlex", "Crossref"):
                    cap = 1
                if cap is not None and cap >= 4:
                    cap -= min(2, rounds_left)
                if cap is not None and counts[provider.name] >= cap:
                    continue
                counts[provider.name] += 1
                # RSS filtering needs the complete time phrases from the original subject.
                if isinstance(provider, Podcasts):
                    lookup = an["query"]
                elif isinstance(provider, (NewsFeed, Community, DevCommunity)):
                    lookup = an["subject"]
                yield provider, direction, lookup


_EXPLANATIONS = {
    "origin": re.compile(r"\b(?:origin\w*|histor\w*|first|populari[sz]\w*|tradition\w*|depict\w*|introduced|dates? back|began|became|century|earliest|evolved)\b", re.I),
    "why": re.compile(r"\b(?:because|due to|caus\w*|reason\w*|result\w*|explains?|leading to|why|when|happens?|produces?)\b", re.I),
    "how": re.compile(r"\b(?:how|works?|process|mechanism|through|using|when|converts?|produces?|by)\b", re.I),
}


def explanation_pattern(an):
    if any(an.get(k) for k in ("needs_current", "discussion", "episodes", "ranking", "publication", "compare")):
        return None
    intent = {"story": "origin", "causes": "why"}.get(an["intent"], an["intent"])
    return _EXPLANATIONS.get(intent)


def followup_query(articles, an):
    """Search a named concept found in relevant reference text, keeping the question's qualifiers."""
    terms = set(an["terms"])
    pattern = explanation_pattern(an)
    if not pattern or len(terms) < 2:
        return None
    for c in articles:
        name = c.title.partition(" (")[0]
        if not re.fullmatch(r"[\w '-]{3,70}", name) or len(name.split()) > 5:
            continue
        if not textutil.term_set(name) - terms or relevance(c, an) < 1.4:
            continue
        passages = textutil.split_sentences(c.abstract[:2000])
        if not any(pattern.search(s) and len(terms & textutil.term_set(s)) >= max(2, len(terms) * .5)
                   for s in passages):
            continue
        # Only the title and original topic words become queries. No snippets or generated claims.
        extra = [w for w in an["search_text"].split() if textutil.stem(w) not in textutil.term_set(name)]
        query = " ".join([name, *extra[-2:]])
        return c, query + (" history" if an["intent"] == "origin" else "")
    return None


def relevance(cand, an):
    if cand.kind == "video":
        return 4.0 if an.get("video") else 0
    if cand.kind == "episode":
        return 3.4 if an.get("episodes") else 0
    if cand.observations:
        return 2.0
    if an.get("period") and cand.text_origin == "year":
        return 5.0
    if an.get("period") and cand.provider == "Wikipedia references" and len(cand.topics) >= 3:
        return 2.1
    terms = set(an["terms"])
    title = textutil.term_set(cand.title)
    body = title | textutil.term_set(cand.abstract[:2500] + " " + cand.snippet)
    if cand.kind == "social":
        if not an.get("discussion") or not cand.post_text or not cand.published:
            return 0
        # The post itself must mention the topic. A thread title is insufficient.
        post_terms = textutil.term_set(cand.post_text)
        if not terms or len(terms & post_terms) / len(terms) < .6:
            return 0
        years = textutil.years_in(an["subject"])
        if years and cand.published[:4] not in years:
            return 0
        if an["needs_current"] and not years:
            age = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.date.fromisoformat(cand.published)).days
            if not 0 <= age <= 14:
                return 0
        # Prefer discussions centered on the topic over passing mentions.
        early = textutil.term_set(cand.post_text[:110])
        return (2.1 + len(terms & post_terms) / len(terms)
                + .4 * len(terms & title) / len(terms) + .3 * len(terms & early) / len(terms))
    if cand.kind in {"web", "news", "blog"} and social_url(cand.url):
        return 0
    if cand.kind in {"news", "blog"}:
        body |= textutil.term_set(" ".join(cand.topics))
    if an["headlines"]:
        title = textutil.discovery_terms(cand.title)
        body |= title | textutil.discovery_terms(cand.snippet)
        # A story about a different country or subject should not win on freshness alone.
        requirements = terms - textutil.years_in(an["subject"])
        if len(requirements) == 2 and not requirements <= body:
            return 0
        if len(requirements) >= 2 and not requirements & title:
            # A local publisher may also cover foreign stories. Don't infer
            # a geographic connection from the outlet alone.
            places = requirements & {"nigeria", "nigerian", "africa", "african"}
            if places and not places & textutil.discovery_terms(cand.snippet + " " + cand.abstract[:500]):
                return 0
    if an.get("review_year"):
        if cand.events or cand.text_origin == "year":
            return 5.0
        if title & {"ticket", "bet", "betting", "bett", "odds", "upcom", "sale", "register", "calendar"}:
            return 0
        if cand.provider == "Wikipedia references" and len(cand.topics) >= 3:
            return 2.1
        if cand.provider == "On This Day":
            return 1.8
        # A bare year in a result is insufficient for a retrospective.
        if terms & body and title & textutil.term_set("timeline highlights review recap milestones breakthroughs"):
            return 1.3
        return 0
    spec = an.get("ranking")
    if spec:
        if cand.focus:
            return 3.5 if cand.provider == "Wikipedia" else 2.5
        if spec["role"] and cand.provider == "Wikipedia":
            # Only selected biographies or a direct article about the ranking.
            if spec["metric"] not in cand.title.lower():
                return 0
        specific = terms - comparison.BROAD - textutil.term_set(spec["metric"])
        if specific and not specific & body:
            return 0
        if spec["role"] and spec["ancient"] and not comparison.ANTIQUITY.search(cand.title + " " + cand.abstract[:500] + " " + cand.snippet):
            return 0
        if spec["role"] and not (body & set(spec["indicators"]) or spec["metric"] in cand.title.lower()):
            return 0
    if an["intent"] == "define" and terms and cand.abstract:
        # A definition in the opening carries more weight than matching words scattered through a title.
        lead = textutil.split_sentences(cand.abstract[:600])[:2]
        for sentence in lead:
            if not terms <= textutil.term_set(sentence):
                continue
            parts = re.split(r"\b(?:is|are|was|were)\b", sentence, maxsplit=1, flags=re.I)
            if len(parts) == 2 and (textutil.term_set(parts[0]) == terms or
                    (parts[1].strip().lower().startswith("the ") and terms <= textutil.term_set(parts[1].split(",")[0]))):
                return 3.0
    n = max(len(terms), 1)
    overlap = len(terms & body) / n
    # Headline-only queries can list dated feed entries without fabricating passages.
    if cand.kind in {"news", "blog"} and cand.published and not terms and an["headlines"]:
        overlap = 1
    subjects = terms - textutil.years_in(an["query"])
    if not overlap or (subjects and not subjects & body):
        return 0
    if len(subjects) == 1 and not an.get("ranking"):
        # A common noun appearing only as an acronym is usually a different entity.
        # Keep deliberate acronym queries and names with a matching normal spelling.
        word = next(iter(subjects))
        def spellings(value):
            return [w for w in re.findall(r"\b[A-Za-z]{3,}\b", value) if textutil.stem(w.lower()) == word]
        asked = spellings(an["query"])
        mentions = spellings(cand.title + " " + (cand.abstract[:900] or cand.snippet))
        if (asked and len(word) >= 4 and not any(w.isupper() for w in asked) and mentions and all(w.isupper() for w in mentions)
                and re.search(r"[a-z]", cand.title) and any(w.lower().endswith("s") for w in asked)):
            return 0
    score = overlap + .3 * len(terms & title) / n
    pattern = explanation_pattern(an)
    if pattern and subjects:
        # A list containing the right words is a poor match for an explanation.
        # Prefer the subject in a title or opening, and terms used together.
        words = [w for w in textutil.content_terms(an["search_text"]) if w in subjects]
        lead = textutil.term_set(cand.abstract[:280] + " " + cand.snippet[:200])
        # A source found by name can explain the specific link without
        # mentioning the umbrella topic in its title. Still require a qualifier.
        if cand.focus and textutil.term_set(cand.focus) <= title and (subjects - textutil.term_set(cand.focus)) & body:
            return 1.5 + overlap
        if (re.search(r"\b(?:studio album|feature film|television series|motion picture|video game|song by)\b",
                      cand.abstract[:220], re.I) or re.search(r"\((?:song|film|album|video game)\)", cand.title, re.I)):
            if not subjects & {"song", "album", "film", "movie", "music", "television", "game"}:
                score *= .35
        if an["intent"] == "origin" and len(words) >= 3:
            anchors = set(words[:2]) if words[0] in {"name", "word", "term", "idea", "tradition", "custom"} else {words[0]}
            if not anchors & (title | lead):
                return 0
            if set(words[:2]) <= title:
                score += .75
        if len(subjects) > 1 and len(body & subjects) == 1 and not title <= subjects:
            return 0
        if title == subjects:
            score += .55
        if not title & subjects and not lead & subjects:
            return 0
        if pattern.search(cand.title):
            score += .45
        passages = textutil.split_sentences(cand.abstract[:2000] or cand.snippet)
        if any(pattern.search(s) and len(textutil.term_set(s) & terms) >= min(n, max(2, n * .5))
               for s in passages):
            score += .55
            # A named subject can explain a phenomenon even when the name
            # wasn't in the question. Require a match in the introduction.
            if not title & subjects and lead & subjects and overlap >= .7:
                score += .55
        if len(cand.directions) > 1 and overlap >= .5:
            score += .12
        if not pattern.search(cand.title + " " + (cand.abstract[:1500] or cand.snippet)):
            score *= .4 if not title & subjects else .7
    if cand.kind == "blog" and an.get("blogs"):
        score += .65
    if an.get("papers") and cand.provider in {"OpenAlex", "Crossref", "Europe PMC"} and overlap >= .5:
        score += .45 + .5 * bool(cand.abstract)
    if an.get("period") and str(an["period"][1]) in body:
        score += .35
    if cand.provider == "Wikipedia references":
        score += .18
    if comparison.subject_terms(cand.title, an.get("compare")):
        score = max(score, .65)
    score += min(.1, .02 * math.log10(1 + max(cand.cited_by, 0)))
    if score < .34 and not (cand.provider == "Wikipedia" and terms & title):
        return 0
    if an["needs_current"]:
        today = datetime.datetime.now(datetime.timezone.utc).date()
        if cand.published and 0 <= (today - datetime.date.fromisoformat(cand.published)).days <= 7:
            score += .55
        elif cand.year and cand.year < today.year - 1:
            score *= .55
        if cand.kind in {"news", "blog"}:
            score += .3
        elif an["headlines"] and not cand.published:
            score *= .6
    return score


def ranked(pool, kept, an, limit, fresh_keys=()):
    """Penalize repeats without discarding useful links if only one index responds."""
    candidates = []
    providers, domains = Counter(), Counter()
    explanatory = explanation_pattern(an)
    # Web indexes can list redirects under the destination article's title.
    # Do not let a redirect count as a second independent source.
    wiki_titles = {c.title.casefold() for c in pool.values() if c.provider == "Wikipedia"}
    for key, candidate in pool.items():
        domain = verify.origin_key(candidate)
        if key in kept:
            providers[candidate.provider] += 1
            domains[domain] += 1
            continue
        if (candidate.kind == "web" and textutil.host_of(candidate.url) == "en.wikipedia.org"
                and candidate.title.casefold().removesuffix(" - wikipedia") in wiki_titles):
            continue
        score = relevance(candidate, an)
        if score:
            candidates.append((score, domain, key, candidate))
    social_left = min(5, max(1, limit // 2)) - sum(1 for k in kept if pool[k].kind == "social")
    chosen = []
    # Cover months before giving another slot to a redundant calendar or headline.
    covered = {day.month for k in kept for day, _ in pool[k].events}
    post_bodies = {pool[k].post_text.casefold() for k in kept if pool[k].kind == "social"}
    while candidates and len(chosen) < limit:
        def priority(entry):
            score, domain, key, candidate = entry
            penalty = .14 * providers[candidate.provider] + .32 * domains[domain]
            if explanatory:
                penalty = min(.48, penalty)
            if candidate.kind == "news" and an["headlines"]:
                penalty *= .6
            # Retain the provider's order for equally relevant headlines on the same day.
            new_months = {day.month for day, _ in candidate.events} - covered
            return len(new_months), score - penalty, score, candidate.published, key in fresh_keys
        best = max(candidates, key=priority)
        candidates.remove(best)
        _, domain, _, candidate = best
        if candidate.kind == "social":
            if social_left <= 0 or candidate.post_text.casefold() in post_bodies:
                continue
            post_bodies.add(candidate.post_text.casefold())
            social_left -= 1
        chosen.append(candidate)
        covered.update(day.month for day, _ in candidate.events)
        providers[candidate.provider] += 1
        domains[domain] += 1
    return chosen


def name_searches(leads, providers, counts, directions):
    for lead in leads:
        direction = next(d for d in directions if d["id"] == lead.focus_direction)
        for p in providers:
            if p.name not in {"Mwmbl", "SearXNG", "Brave", "Wikisource"} or counts[p.name] >= p.max_queries:
                continue
            counts[p.name] += 1
            query = f'"{lead.focus}"' if isinstance(p, Wikisource) else lead.focus
            if query not in direction["queries"]:
                direction["queries"].append(query)
            yield p, direction, query
