"""Choose search endpoints per question, then balance relevance, freshness and variety."""
import datetime
import math
from collections import Counter

from . import textutil, verify
from .indicators import WorldBank, indicator_codes
from .providers import EuropePMC, GDELT, NewsFeed, Wikisource


def select_providers(providers, an):
    topic = an["discipline"]
    news = an["needs_current"] or (topic in {"news", "sports", "economics"} and not textutil.years_in(an["query"]))
    academic = set(an["terms"]) & {"journal", "paper", "study", "trial"}
    selected = []
    for p in providers:
        if an["headlines"] and not an["terms"] and not isinstance(p, NewsFeed):
            continue
        if an["headlines"] and not academic and p.name in ("OpenAlex", "Crossref", "Wikisource", "Europe PMC"):
            continue
        if isinstance(p, EuropePMC) and topic not in {"medicine", "science", "environment"}:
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
        selected.append(p)
    return selected


def tasks_for(providers, directions, an, counts, rounds_left=0):
    for direction in directions:
        for query in direction["queries"]:
            for provider in providers:
                cap = getattr(provider, "max_queries", None)
                if (an["needs_current"] or an["discipline"] == "sports") and provider.name in ("OpenAlex", "Crossref"):
                    cap = 1
                if cap is not None and cap >= 4:
                    cap -= min(2, rounds_left)
                if cap is not None and counts[provider.name] >= cap:
                    continue
                counts[provider.name] += 1
                # RSS filtering needs the complete time phrases from the original subject.
                yield provider, direction, an["subject"] if isinstance(provider, NewsFeed) else query


def relevance(cand, an):
    if cand.observations:
        return 2.0
    terms = set(an["terms"])
    title = textutil.term_set(cand.title)
    body = title | textutil.term_set(cand.abstract[:2500] + " " + cand.snippet)
    if cand.kind == "news":
        body |= textutil.term_set(" ".join(cand.topics))
    n = max(len(terms), 1)
    overlap = len(terms & body) / n
    # Headline-only queries can list dated feed entries without fabricating passages.
    if cand.kind == "news" and cand.published and not terms and an["headlines"]:
        overlap = 1
    if not overlap:
        return 0
    score = overlap + .3 * len(terms & title) / n
    score += min(.1, .02 * math.log10(1 + max(cand.cited_by, 0)))
    if score < .34 and not (cand.provider == "Wikipedia" and terms & title):
        return 0
    if an["needs_current"]:
        today = datetime.datetime.now(datetime.timezone.utc).date()
        if cand.published and 0 <= (today - datetime.date.fromisoformat(cand.published)).days <= 7:
            score += .55
        elif cand.year and cand.year < today.year - 1:
            score *= .55
        if cand.kind == "news":
            score += .3
        elif an["headlines"] and not cand.published:
            score *= .6
    return score


def ranked(pool, kept, an, limit, fresh_keys=()):
    """Penalize repeats without discarding useful links if only one index responds."""
    candidates = []
    providers, domains = Counter(), Counter()
    for key, candidate in pool.items():
        domain = verify.origin_key(candidate)
        if key in kept:
            providers[candidate.provider] += 1
            domains[domain] += 1
            continue
        score = relevance(candidate, an)
        if score:
            candidates.append((score, domain, key, candidate))
    chosen = []
    while candidates and len(chosen) < limit:
        def priority(entry):
            score, domain, key, candidate = entry
            penalty = .14 * providers[candidate.provider] + .32 * domains[domain]
            if candidate.kind == "news" and an["headlines"]:
                penalty *= .6
            # Retain the provider's order for equally relevant headlines on the same day.
            return score - penalty, score, candidate.published, key in fresh_keys
        best = max(candidates, key=priority)
        candidates.remove(best)
        _, domain, _, candidate = best
        chosen.append(candidate)
        providers[candidate.provider] += 1
        domains[domain] += 1
    return chosen
