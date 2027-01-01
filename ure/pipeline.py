"""Runs one piece of research end to end. Every event it emits describes something that happened."""
import calendar
import datetime
import logging
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import analyze, comparison, report as report_mod, search, textutil, understand, verify, writing, year_review
from .net import ProviderError
from .publishers import requested_publication
from .providers import Wikipedia, Wikisource, crossref_lookup

log = logging.getLogger("ure")
_stats_lock = threading.Lock()
_PROMO = re.compile(r"^(?:read on\b|click here\b|did you (?:ever )?(?:know|wonder)\b|"
                    r"to (?:help explain|save you)\b|sign up\b|subscribe\b|in this article\b)", re.I)


class Events:
    def __init__(self, db, run_id):
        self.db, self.run_id = db, run_id

    def stage(self, key, label):
        self.db.set_status(self.run_id, "running", stage=label)
        self.db.add_event(self.run_id, "stage", {"key": key, "label": label})

    def log(self, text):
        self.db.add_event(self.run_id, "log", {"text": text})

    def emit(self, kind, **payload):
        self.db.add_event(self.run_id, kind, payload)


def _title_match(a, b):
    ta, tb = textutil.term_set(a), textutil.term_set(b)
    if not ta or not tb:
        return False
    j = textutil.jaccard(ta, tb)
    return j >= 0.6 or len(ta & tb) / min(len(ta), len(tb)) >= 0.85


def _merge(pool, cand, direction_id):
    if cand.abstract and not cand.abstract_provider:
        cand.abstract_provider = cand.provider
    k = cand.key()
    cur = pool.get(k)
    if cur is None:
        cand.directions.add(direction_id)
        pool[k] = cand
        return True
    if cand.events and not cur.events:
        cand.directions.update(cur.directions)
        cand.directions.add(direction_id)
        pool[k] = cand
        return True
    if cur.doi and "Crossref" in (cur.provider, cand.provider) and _title_match(cur.title, cand.title):
        cur.title_confirmed = True
    if cand.focus and not cur.focus:
        cur.focus, cur.focus_direction = cand.focus, cand.focus_direction
    # Prefer primary API text over a search listing of the same URL.
    if cand.kind in ("primary", "encyclopedia", "news", "blog", "social") and cur.kind == "web":
        cur.provider, cur.title, cur.kind = cand.provider, cand.title, cand.kind
        cur.text_origin = cand.text_origin
        if cand.kind == "social":
            cur.post_text, cur.published, cur.year = cand.post_text, cand.published, cand.year
        cur.publisher = cand.publisher or cur.publisher
    if not cur.abstract and cand.abstract:
        cur.abstract_provider = cand.abstract_provider
    for p in cand.found_by:
        if p not in cur.found_by:
            cur.found_by.append(p)
    cur.directions.add(direction_id)
    for attr in ("abstract", "url", "oa_url", "doi", "venue", "publisher", "year", "snippet", "published", "authors"):
        if not getattr(cur, attr) and getattr(cand, attr):
            setattr(cur, attr, getattr(cand, attr))
    cur.cited_by = max(cur.cited_by, cand.cited_by)
    cur.topics = cur.topics or cand.topics
    return False


def extract_findings(text, qterms, dterms, source_dirs, limit, *, pattern=None, title=""):
    qterms = set(qterms)
    if not qterms:
        return []
    need = min(2, len(qterms))
    title_terms = textutil.term_set(title) & qterms if pattern else set()
    scored = []
    for para in text.split("\n"):
        sentences = textutil.split_sentences(para)
        for i, s in enumerate(sentences):
            if not (24 <= len(s) <= 420) or not (s[0].isupper() or s[0].isdigit()):
                continue
            if "http" in s or textutil.readable_ratio(s) < 0.75:
                continue
            if pattern and (s.endswith("?") or _PROMO.search(s)):
                continue
            ts = textutil.term_set(s)
            q = len(ts & qterms)
            explains = pattern and pattern.search(s)
            contextual = q < need or q / len(qterms) < 0.4
            if contextual:
                # A mechanism or historical detail may use a pronoun. Keep
                # its antecedent with it and cite only contiguous source text.
                if not explains or not i:
                    continue
                prev = sentences[i-1]
                pair = prev + " " + s
                combined = (textutil.term_set(prev) | ts) & qterms
                if (len(pair) > 420 or "http" in prev or not prev[0].isupper() or _PROMO.search(prev)
                        or not qterms & textutil.term_set(prev)
                        or len(combined) < need or len(combined | title_terms) < len(qterms) * .6):
                    continue
                s, ts, q = pair, textutil.term_set(pair), len(combined)
            best_dir, best_hits = source_dirs[0], -1
            for did in source_dirs:
                hits = len(ts & dterms.get(did, set()))
                if hits > best_hits:
                    best_dir, best_hits = did, hits
            score = (q / len(qterms)) * 2 + 0.5 * min(max(best_hits, 0), 2) + (0.2 if 80 <= len(s) <= 280 else 0)
            if explains:
                score += .9
            scored.append((score, s, best_dir, ts))
    if not scored and len(qterms) >= 3:
        # A subject and its explanation can occur in adjacent sentences. Require both to match.
        for para in text.splitlines():
            sentences = textutil.split_sentences(para)
            for a, b in zip(sentences, sentences[1:]):
                pair = a + " " + b
                if not 50 <= len(pair) <= 420 or "http" in pair or textutil.readable_ratio(pair) < .75:
                    continue
                left, right = qterms & textutil.term_set(a), qterms & textutil.term_set(b)
                hits = len(left | right)
                if left and right and hits >= max(2, len(qterms) * .6):
                    scored.append((hits / len(qterms), pair, source_dirs[0], textutil.term_set(pair)))
    scored.sort(key=lambda x: -x[0])
    chosen, seen = [], []
    for score, s, did, ts in scored:
        if any(textutil.jaccard(ts, u) > 0.7 for u in seen):
            continue
        chosen.append({"text": s, "score": round(score, 3), "direction": did})
        seen.append(ts)
        if len(chosen) >= limit:
            break
    return chosen


class Work:
    def __init__(self, cand, sid, wiki_rank):
        self.cand, self.sid, self.wiki_rank = cand, sid, wiki_rank
        self.findings = []
        self.shingles = set()
        self.data = {}


def run(ctx, run_id, retry_from=None):
    ev = Events(ctx.db, run_id)
    try:
        if retry_from is not None:
            _rewrite(ctx, run_id, ev, retry_from)
        else:
            _run(ctx, run_id, ev)
    except Exception:
        log.exception("research run failed: %s", run_id)
        ctx.db.set_status(run_id, "error", error="Something went wrong while running this research. Try again.")
        ev.emit("failed", message="Something went wrong while running this research. Try again.")


def _rewrite(ctx, run_id, ev, parent):
    """Write a new report from the owner's original evidence snapshot."""
    started = time.monotonic()
    db = ctx.db
    rep = parent["report"].copy()
    an = understand.analyze(parent["query"])
    collected = rep["generated_at"][:10]
    if an.get("period") and any(re.match(r"^\d{1,2} \w+ \d{4} — ", f["text"]) for f in rep["findings"]):
        an["review_year"] = an["period"][1]
    if an.get("review_year"):
        an["through"] = min(collected, f"{an['review_year']}-12-31")
    db.set_plan(run_id, parent.get("plan") or [])
    for source in rep["sources"]:
        db.save_source(run_id, source["sid"], source)
    ev.stage("writing", "Writing from the saved sources and checking citations")
    article = writing.compose(ctx.llm, an, parent["mode"], rep["sources"], rep["findings"], ev.log)
    comparison.illustrate(article, an.get("ranking"), rep["sources"], rep["findings"])
    rep["writeup"] = article
    rep["generated_summary"] = ({"text": article["answer"], "model": article["model"]} if article["model"] else None)
    notice = f"Written from sources saved on {collected}."
    freshness = rep["scope"].get("freshness", "").removeprefix(notice).strip()
    rep["scope"] = dict(rep["scope"], freshness=f"{notice} {freshness}".strip())
    rep["limitations"] = list(rep["limitations"])
    if article["model"]:
        rep["limitations"][0] = "Open the cited passages to check important claims and interpretations."
    elapsed = round(time.monotonic() - started, 1)
    rep["method"] = dict(rep["method"], research_seconds=0, writing_seconds=elapsed,
                         elapsed=elapsed, model=article["model"])
    db.save_report(run_id, rep, rep["method"])
    db.set_status(run_id, "done", stage="Finished")
    ev.emit("done")


def _run(ctx, run_id, ev):
    s, db = ctx.settings, ctx.db
    row = db.get_run(run_id)
    cfg = s.modes[row["mode"]]
    started = time.monotonic()
    deadline = started + cfg["budget"]
    stats = {
        "searches": {}, "search_failures": {}, "results": 0, "unique": 0, "kept": 0, "fetch_attempts": 0, "fetch_ok": 0,
        "doi_checks": {"confirmed": 0, "mismatch": 0, "not_found": 0, "unchecked": 0}, "rounds": 0,
        "stopped": "", "model": None,
    }

    ev.stage("understanding", "Reading the question")
    an = understand.analyze(row["query"])
    if an.get("period"):
        year = an["period"][1]
        an["through"] = min(datetime.date.today(), datetime.date(year, 12, 31)).isoformat()
    if not (an.get("video") or an.get("episodes") or an.get("review_year")):
        publication = requested_publication(row["query"], ctx.providers)
        if publication:
            name, topic = publication
            an = understand.analyze(topic or "latest news")
            an.update(query=row["query"], publication=name, needs_current=an["needs_current"] or bool(understand.CURRENT.search(row["query"])))
    ev.log(f"Subject area, estimated from keywords: {an['discipline']}.")
    if an["compare"]:
        ev.log("The question compares two things, so each is searched on its own as well as together.")

    ev.stage("planning", "Planning search directions")
    directions = understand.plan(an, cfg, row.get("exclude") or [])
    if not directions:
        directions = understand.plan(an, cfg, [])
    db.set_plan(run_id, directions)
    ev.emit("plan", directions=[{"id": d["id"], "label": d["label"], "queries": d["queries"]} for d in directions])

    feed_limit = {"quick": 6, "standard": 10, "deep": 14, "extensive": 18}[row["mode"]]
    providers = search.select_providers(ctx.providers, an, feed_limit)
    if not providers:
        msg = "No search providers are enabled for this question. Check the server settings."
        if an.get("platform"):
            msg = "This platform is unavailable on this server. See the enabled search providers or ask about public reactions across platforms."
        if an.get("platform") in {"tiktok", "youtube"}:
            msg = "Platform-wide video search is unavailable. Paste a public video URL to check its listing, or ask about a creator’s podcast coverage."
        db.set_status(run_id, "error", error=msg)
        ev.emit("failed", message=msg)
        return
    requested = Counter()
    stats["by_provider"] = {}
    pool, kept, works = {}, set(), []
    used_queries = set()
    qterms = set(an["terms"])
    readers = {p.name: p for p in providers if isinstance(p, (Wikipedia, Wikisource))}
    wiki_seen = 0
    next_dirs = directions
    all_dirs = list(directions)

    for rnd in range(1, cfg["rounds"] + 1):
        if time.monotonic() > deadline:
            stats["stopped"] = "the time budget for this research ended"
            break
        rounds_left = cfg["rounds"] - rnd
        if not next_dirs:
            stats["stopped"] = "the previous round did not point to new directions"
            break
        tasks = list(search.tasks_for(providers, next_dirs, an, requested, rounds_left))
        if not tasks:
            stats["stopped"] = "the enabled providers reached their search limits"
            break
        if rnd > 1:
            ev.stage("expanding", "Following up on what the previous round found")
            all_dirs.extend(d for d in next_dirs if any(d == used for _, used, _ in tasks))
            ev.emit("plan", directions=[{"id": d["id"], "label": d["label"], "queries": d["queries"]} for d in all_dirs])
        fresh_keys = set()
        stats["rounds"] = rnd
        names = list(dict.fromkeys(p.name for p, _, _ in tasks))
        ev.stage("searching", f"Searching {', '.join(names)}")
        used_queries.update(q.lower() for _, _, q in tasks)

        if an.get("review_year"):
            db.set_plan(run_id, directions)

        def lookup(provider, query):
            if time.monotonic() >= deadline:
                raise ProviderError("time budget reached")
            if isinstance(provider, Wikipedia) and (an.get("review_year") or
                    (an.get("period") and query == f"{an['period'][1]} in {an['period'][0]}")):
                size = {"quick": 12, "standard": 36, "deep": 60, "extensive": 96}[row["mode"]]
                return year_review.wikipedia(ctx.fetcher, query, datetime.date.fromisoformat(an["through"]),
                                             size if query.isdigit() or an.get("period") else max(6, size // 3))
            results = provider.search(ctx.fetcher, query, cfg["per_query"])
            if not an.get("discussion"):
                results = [c for c in results if c.kind != "social"]
            return results

        def collect(futs, by_name=False, origin=None, related_name=""):
            # Requests run concurrently. Merge in plan order so latency cannot change citation IDs.
            for fut, (p, d, q) in futs.items():
                provider_name = origin or p.name
                try:
                    cands = fut.result()
                except Exception as e:
                    reason = str(e) if isinstance(e, ProviderError) else type(e).__name__
                    stats["search_failures"][provider_name] = stats["search_failures"].get(provider_name, 0) + 1
                    ev.log(f"{provider_name} did not answer for \"{q}\" ({reason}). Continuing with the other providers.")
                    continue
                stats["searches"][provider_name] = stats["searches"].get(provider_name, 0) + 1
                stats["results"] += len(cands)
                stats["by_provider"][provider_name] = stats["by_provider"].get(provider_name, 0) + len(cands)
                returned = len(cands)
                if by_name:
                    name = q.strip('"')
                    cands = [c for c in cands if comparison.match_followup(c, name)][:1]
                    for c in cands:
                        c.focus, c.focus_direction = name, d["id"]
                if related_name:
                    for c in cands:
                        if (textutil.term_set(related_name) <= textutil.term_set(c.title)
                                and search.explanation_pattern(an).search(c.title + " " + c.snippet)):
                            c.focus, c.focus_direction = related_name, d["id"]
                for c in cands:
                    if _merge(pool, c, d["id"]):
                        fresh_keys.add(c.key())
                ev.log(f"{provider_name} returned {returned} result{'' if returned == 1 else 's'} for \"{q}\".")

        with ThreadPoolExecutor(max_workers=max(1, min(s.workers, len(tasks)))) as ex:
            def submit(batch):
                return {ex.submit(lookup, p, q): (p, d, q) for p, d, q in batch}

            # Reserve the last broad web lookup for a concept discovered in
            # reference text. This stays within the existing request caps.
            deferred = []
            if (rnd == 1 and row["mode"] != "quick" and qterms and search.explanation_pattern(an)
                    and any(isinstance(p, Wikipedia) for p, _, _ in tasks)):
                for p in providers:
                    options = [t for t in tasks if t[0] is p and p.name in {"Mwmbl", "SearXNG", "Tavily", "Brave"}]
                    if len(options) >= 3:
                        deferred.append(options[-1])
            pending = submit(t for t in tasks if t not in deferred)
            if rnd == 1 and an.get("ranking") and an["ranking"]["role"]:
                # Start name searches as soon as reference results arrive, while wider searches run.
                profiles = {f: task for f, task in pending.items() if isinstance(task[0], Wikipedia)}
                collect(profiles)
                pending = {f: task for f, task in pending.items() if f not in profiles}
                leads = comparison.followups(pool, directions, an["ranking"])
                extra = list(search.name_searches(leads, providers, requested, directions)) if row["mode"] != "quick" else []
                if extra:
                    ev.stage("searching", "Checking other sources for " + ", ".join(c.focus for c in leads))
                    db.set_plan(run_id, directions)
                    ev.emit("plan", directions=directions)
                    used_queries.update(q.lower() for _, _, q in extra)
                    collect(submit(extra), by_name=True)
            if (rnd == 1 and row["mode"] != "quick"
                    and not an.get("ranking") and not an["needs_current"] and qterms
                    and "Wikipedia" in readers):
                wiki_tasks = [f for f, (p, _, _) in pending.items() if isinstance(p, Wikipedia)]
                if wiki_tasks:
                    explanatory = search.explanation_pattern(an)
                    collect({f: pending.pop(f) for f in (wiki_tasks if explanatory else wiki_tasks[:1])})
                    articles = [c for c in pool.values() if c.provider == "Wikipedia" and search.relevance(c, an) >= .65]
                    articles.sort(key=lambda c: -search.relevance(c, an))
                    followup = search.followup_query(articles, an) if deferred else None
                    related_name = ""
                    if followup and followup[1].lower() not in used_queries:
                        lead, related = followup
                        related_name = lead.title.partition(" (")[0]
                        direction = next(d for d in directions if d["id"] in lead.directions)
                        direction["queries"].append(related)
                        used_queries.add(related.lower())
                        db.set_plan(run_id, directions)
                        ev.emit("plan", directions=directions)
                        deferred = [(p, direction, related) for p, _, _ in deferred]
                    related_tasks = submit(deferred)
                    links = {}
                    if explanatory and len(articles) > 2:
                        # Look up references for both a related entity and the main subject.
                        words = textutil.content_terms(an["search_text"])
                        articles[1:] = sorted(articles[1:], key=lambda c: (
                            textutil.content_terms(c.title)[:1] != words[:1],
                            -len(set(words[:2]) & textutil.term_set(c.title)),
                            -len(c.directions)))
                    for article in articles[:2 if explanatory else 1]:
                        if time.monotonic() >= deadline:
                            break
                        direction = next(d for d in directions if d["id"] in article.directions)
                        ev.log(f"Checking publisher links cited by {article.title}.")
                        events = []
                        if an.get("review_year") or article.events:
                            events = article.abstract.splitlines() + [entry for _, entry in article.events]
                        limit = min(18, cfg["fetch"] // 2) if events else 8
                        refs = ex.submit(readers["Wikipedia"].references, ctx.fetcher, article.title, qterms, limit, events)
                        links[refs] = (readers["Wikipedia"], direction, "References in " + article.title)
                    collect(links, origin="Wikipedia references")
                    collect(related_tasks, related_name=related_name)
            collect(pending)

            if rnd == 1 and "Wikipedia" in readers and (an.get("review_year") or an.get("period")):
                through = datetime.date.fromisoformat(an["through"])
                coverage = Counter(day.month for c in pool.values() for day, _ in c.events
                                   if day.year == through.year and day <= through)
                minimum = {"quick": 1, "standard": 2, "deep": 3, "extensive": 5}[row["mode"]]
                missing = sorted((m for m in range(1, through.month + 1) if coverage[m] < minimum),
                                 key=lambda m: coverage[m])
                if missing and time.monotonic() < deadline:
                    subject = an["period"][0] if an.get("period") else ""
                    names = []
                    if subject:
                        try:
                            names = year_review.topic_names(ctx.fetcher, subject)
                        except Exception:
                            names = [subject]
                    direction = directions[0]
                    ev.stage("searching", "Checking monthly archives for " +
                             ", ".join(calendar.month_name[m] for m in missing))
                    def month_search(month):
                        if time.monotonic() >= deadline:
                            raise ProviderError("time budget reached")
                        return year_review.archive_month(ctx.fetcher, through.year, month, through,
                                                         names, max(3, minimum))
                    monthly = {}
                    for month in missing:
                        query = f"{calendar.month_name[month]} {through.year} {subject}".strip()
                        direction["queries"].append(query)
                        monthly[ex.submit(month_search, month)] = (readers["Wikipedia"], direction, query)
                    db.set_plan(run_id, directions)
                    collect(monthly)
        stats["unique"] = len(pool)

        if rnd == 1 and sum(stats["searches"].values()) == 0:
            msg = "None of the search providers answered. Check the connection and try again."
            db.set_status(run_id, "error", error=msg)
            ev.emit("failed", message=msg)
            return

        # choose what to retrieve
        remaining = cfg["fetch"] - len(kept)
        # Keep some capacity for a deeper search. Earlier candidates remain eligible.
        next_dirs = []
        if rounds_left and remaining >= 3 and not an.get("review_year"):
            relevant = [c for c in pool.values() if search.relevance(c, an)]
            next_id = max(int(d["id"][1:]) for d in all_dirs) + 1
            next_dirs = understand.expansion(an, relevant, used_queries, min(3, cfg["directions"]), next_id)
        reserve = max(1, int(remaining * .3)) if next_dirs else 0
        chosen = search.ranked(pool, kept, an, remaining - reserve, fresh_keys)
        skipped = len(pool) - len(kept) - len(chosen)
        left_out = f" {skipped} left out as off topic or over the limit for this mode." if skipped else ""
        ev.log(f"Keeping {len(chosen)} source{'' if len(chosen) == 1 else 's'} to retrieve.{left_out}")
        if not chosen:
            if rnd == 1:
                stats["stopped"] = "no results were close enough to the question"
            else:
                stats["stopped"] = "the extra round found nothing new that was relevant"
            break

        new_works = []
        for c in chosen:
            kept.add(c.key())
            sid = f"S{len(works) + 1}"
            rank = wiki_seen if c.provider == "Wikipedia" else -1
            if c.provider == "Wikipedia":
                wiki_seen += 1
            w = Work(c, sid, rank)
            works.append(w)
            new_works.append(w)
            ev.emit("source", sid=sid, title=c.title, provider=" and ".join(c.found_by), year=c.year or None,
                    type=verify.classify(c))
        stats["kept"] = len(works)

        ev.stage("retrieving", "Retrieving and checking sources")
        dterms = {d["id"]: set(d["terms"]) for d in all_dirs}
        with ThreadPoolExecutor(max_workers=max(1, min(s.workers, len(new_works)))) as ex:
            list(ex.map(lambda w: _process(ctx, run_id, ev, w, qterms, dterms, cfg, deadline, readers, stats, an), new_works))
        if rnd < cfg["rounds"] and len(kept) >= cfg["fetch"]:
            stats["stopped"] = "the source limit was reached"
            break
        if rnd < cfg["rounds"] and len(new_works) < 2:
            stats["stopped"] = "the round added fewer than two new sources"
            break
    else:
        stats["stopped"] = stats["stopped"] or "all planned rounds were completed"

    if not works:
        stats["stopped"] = stats["stopped"] or "no usable sources were found"

    # analysis across sources
    ev.stage("analyzing", "Comparing sources")
    findings = []
    for w in works:
        for f in sorted(w.findings, key=lambda x: -x["score"]):
            findings.append(f)
    for i, f in enumerate(findings, 1):
        f["fid"] = f"F{i}"
    by_fid = {f["fid"]: f for f in findings}
    meta = {w.sid: {"status": w.data["status"], "year": w.cand.year, "origin": w.data["origin"], "shingles": w.shingles} for w in works}
    # A reaction is evidence of what was said, never independent corroboration.
    posts = {w.sid for w in works if w.cand.kind in {"social", "episode", "video"}}
    factual = [f for f in findings if f["sid"] not in posts]
    conflicts = analyze.disagreements(factual)
    conflicted = set()
    for c in conflicts:
        conflicted.update((c["a"], c["b"]))
        for mine, other in ((c["a"], c["b"]), (c["b"], c["a"])):
            sid, osid = by_fid[mine]["sid"], by_fid[other]["sid"]
            data = next(w.data for w in works if w.sid == sid)
            if data["status"] in ("verified", "partial", "unverified"):
                data["status_before"] = data["status"]
                data["status"] = "conflicting"
                data["reason"] = f"Flagged by an automatic comparison against {osid}. {c['kind']} Read both before relying on either."
                meta[sid]["status"] = "conflicting"
                db.save_source(run_id, sid, _public(data))
                ev.emit("update", sid=sid, status="conflicting", reason=data["reason"])
    if conflicts:
        ev.log(f"The comparison flagged {len(conflicts)} possible disagreement{'s' if len(conflicts) != 1 else ''} between sources.")
    else:
        ev.log("The comparison flagged no disagreements. That does not prove there are none.")
    clusters = analyze.cluster(factual)
    strength = analyze.strengths(clusters, meta, conflicted)
    for f in findings:
        f.update(strength.get(f["fid"], {"strength": "limited", "independent": 0 if f["sid"] in posts else 1, "sources": [f["sid"]]}))

    sources = [w.data for w in works]
    stats["selected_by_provider"] = dict(Counter(name for s in sources for name in s["found_by"]))
    for w in works:
        w.data["findings"] = [f["fid"] for f in findings if f["sid"] == w.sid]
        db.save_source(run_id, w.sid, _public(w.data))

    writing_started = time.monotonic()
    if ctx.settings.run_timeout:
        an["write_deadline"] = started + ctx.settings.run_timeout
    stats["research_seconds"] = round(writing_started - started, 1)
    ev.stage("writing", "Writing the answer and checking citations" if ctx.llm.enabled else "Reviewing the evidence")
    if an.get("period") and any(w.cand.events for w in works):
        an["review_year"] = an["period"][1]
    previous = db.recent_report(row) if ctx.llm.enabled and not an["needs_current"] and not row.get("parent_id") else None
    writeup = writing.compose(ctx.llm, an, row["mode"], sources, findings, ev.log, previous)
    comparison.illustrate(writeup, an.get("ranking"), sources, findings)
    stats["model"] = writeup["model"]
    stats["writing_seconds"] = round(time.monotonic() - writing_started, 1)
    ev.stage("writing", "Assembling the report")
    stats["elapsed"] = round(time.monotonic() - started, 1)
    stats["fetch_note"] = "Pages that disallow automated access or need a login are not retrieved."
    rep = report_mod.build(row, an, all_dirs, sources, findings, conflicts, stats, cfg, writeup)
    db.save_report(run_id, rep, stats)
    db.set_status(run_id, "done", stage="Finished")
    ev.emit("done")


def _public(data):
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _process(ctx, run_id, ev, w, qterms, dterms, cfg, deadline, readers, stats, an):
    c = w.cand
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    text, original_ok, reason, retrieval = "", False, "", "nothing retrieved"
    provider_text = c.abstract or ""
    fetcher = ctx.fetcher
    try:
        if c.kind in {"social", "episode"}:
            text = c.post_text
            retrieval = "Published episode notes" if c.kind == "episode" else f"Public post from {c.provider}"
        elif c.kind == "video":
            retrieval = f"Public {c.provider} listing"
        elif c.events or c.text_origin == "year":
            text = "\n".join(f"{day:%d %B %Y} — {entry}" for day, entry in c.events)
            if c.abstract:
                text = (c.abstract + "\n" + text).strip()
            original_ok = True
            retrieval = f"Dated entries from {c.provider}"
        elif c.observations:
            original_ok = True
            retrieval = "World Bank annual indicator data"
        elif c.provider == "Wikipedia":
            wiki = readers.get("Wikipedia")
            text = provider_text
            original_ok = bool(text)
            retrieval = "Wikipedia article text"
            full_limit = cfg["wiki_full"] + (2 if search.explanation_pattern(an) else 0)
            if wiki and (c.focus or 0 <= w.wiki_rank < full_limit) and time.monotonic() < deadline:
                try:
                    full = wiki.full_text(fetcher, c.title)
                    if full:
                        text = full
                except Exception:
                    pass
        else:
            if c.provider == "Wikisource" and c.provider in readers and time.monotonic() < deadline:
                try:
                    text = readers[c.provider].full_text(fetcher, c.title)
                    if text:
                        original_ok, retrieval = True, "Wikisource document text"
                except ProviderError as exc:
                    reason = str(exc)
            urls = [u for u in dict.fromkeys([c.oa_url, c.url]) if u and not original_ok]
            for u in urls:
                if time.monotonic() > deadline:
                    reason = "the time budget for this research ended"
                    break
                with _stats_lock:
                    stats["fetch_attempts"] += 1
                r = fetcher.fetch_document(u)
                if r.ok:
                    with _stats_lock:
                        stats["fetch_ok"] += 1
                    text, original_ok = r.text, True
                    if r.published and not c.published:
                        try:
                            c.published = datetime.date.fromisoformat(r.published[:10]).isoformat()
                            c.year = int(c.published[:4])
                        except ValueError:
                            pass
                    retrieval = {"pdf": "Original PDF", "html": "Original page", "text": "Original text"}.get(r.kind, "Original")
                    break
                reason = r.reason
            if not original_ok and provider_text:
                text = provider_text
                retrieval = f"Abstract supplied by {c.abstract_provider or c.provider}"
            if not original_ok and not urls and not reason:
                reason = "no address was available"
        doi_check = "n/a"
        if c.doi:
            if c.provider == "Crossref" or c.title_confirmed:
                doi_check = "confirmed"
            elif time.monotonic() >= deadline or "crossref" in {x.lower() for x in ctx.settings.disabled_providers}:
                doi_check = "unchecked"
            else:
                try:
                    rec = crossref_lookup(fetcher, c.doi)
                    if rec is None:
                        doi_check = "not_found"
                    else:
                        titles = rec.get("title") or [""]
                        doi_check = "confirmed" if _title_match(c.title, titles[0]) else "mismatch"
                except Exception:
                    doi_check = "unchecked"
            with _stats_lock:
                stats["doi_checks"][doi_check] = stats["doi_checks"].get(doi_check, 0) + 1
        limit = (8 if cfg["fetch"] >= 28 else 5 if cfg["fetch"] >= 16 else 3) if original_ok else 3
        passage_terms = qterms
        if c.kind in {"news", "blog"}:
            # A specialist outlet supplies context, while the original must still
            # match the remaining subject and supply the quoted passage.
            remaining = qterms - textutil.term_set(" ".join(c.topics))
            if not remaining or (an["headlines"] and remaining <= textutil.discovery_terms(text[:5000])):
                passage_terms = textutil.term_set(c.title)
        if c.kind == "video":
            found = []
        elif c.kind in {"social", "episode"}:
            found = [{"text": text, "score": 1.0, "direction": sorted(c.directions)[0]}]
        elif c.events or c.text_origin == "year":
            found = [{"text": line, "score": 3.0, "direction": sorted(c.directions)[0]}
                     for line in text.splitlines()]
        elif an.get("review_year") or (an.get("period") and c.provider == "Wikipedia references" and c.topics):
            # Only use original articles, never the calendar's link text as evidence.
            anchor = set(c.topics) if c.provider == "Wikipedia references" else textutil.term_set(c.title) - qterms
            found = extract_findings(text, anchor, dterms, sorted(c.directions), limit) if text else []
            if c.provider not in {"On This Day", "Wikipedia references"}:
                found = [f for f in found if str(an["review_year"]) in f["text"]]
        elif an.get("ranking") and c.focus:
            found = comparison.passages(text, c.focus, an["ranking"], c.focus_direction, 5 if original_ok else 2)
        elif c.focus and c.provider != "Wikipedia" and search.explanation_pattern(an):
            name = textutil.term_set(c.focus)
            found = extract_findings(text, qterms | name, dterms, [c.focus_direction], limit * 2,
                                     pattern=search.explanation_pattern(an), title=c.title)
            found = [f for f in found if name & textutil.term_set(f["text"])
                     and (qterms - name) & textutil.term_set(f["text"])][:limit]
        else:
            found = extract_findings(text, passage_terms, dterms, sorted(c.directions) or ["d1"], limit,
                                     pattern=search.explanation_pattern(an), title=c.title) if text else []
            if not found and text and c.kind in {"news", "blog"} and an["headlines"] and passage_terms != qterms:
                # Headlines can be figurative. Prefer opening passages that
                # mention the actual subject in a topic-matched article.
                anchors = (passage_terms | qterms) & textutil.term_set(text[:3000])
                for sentence in textutil.split_sentences(text[:3000]):
                    words = textutil.term_set(sentence)
                    if (50 <= len(sentence) <= 360 and sentence in text and "http" not in sentence
                            and words & anchors and textutil.discovery_terms(sentence) & qterms):
                        found.append({"text": sentence, "score": 1.0, "direction": sorted(c.directions)[0]})
                        if len(found) == limit:
                            break
            if an["intent"] == "define" and c.provider == "Wikipedia" and provider_text:
                # Short, directly matching introductions can otherwise be displaced by longer tangents.
                lead = extract_findings(provider_text, passage_terms, dterms, sorted(c.directions), limit)
                if lead and qterms <= textutil.term_set(lead[0]["text"]):
                    found = ([lead[0]] + [f for f in found if f["text"] != lead[0]["text"]])[:limit]
            if not found and text and an.get("compare"):
                side = comparison.subject_terms(c.title, an["compare"])
                if side:
                    found = extract_findings(text, side, dterms, sorted(c.directions) or ["d1"], limit)
        if (not found and original_ok and c.doi and doi_check != "mismatch" and provider_text
                and len(qterms & textutil.term_set(provider_text)) >= .6 * len(qterms)
                and not an.get("review_year") and not an.get("ranking")):
            # A publisher landing page can load successfully without containing
            # the paper. Retain a matching indexed abstract with accurate attribution.
            found = extract_findings(provider_text, passage_terms, dterms, sorted(c.directions), 3)
            if found:
                text, original_ok = provider_text, False
                retrieval = f"Abstract supplied by {c.abstract_provider or c.provider}"
                reason = "the publisher page did not contain the matching passage"
        if c.published and c.kind == "news":
            for finding in found:
                finding["score"] += .35
        status, why = verify.decide(
            original_ok, bool(provider_text), doi_check, bool(found), c.abstract_provider or c.provider,
            reason, encyclopedia=(c.provider == "Wikipedia"),
        )
        if c.kind == "episode":
            status, why = "partial", "The publisher’s episode description was retrieved. The recording and its claims were not verified."
        if c.kind == "video":
            status, why = "partial", "Only the public listing was returned. Video content was not reviewed."
        if c.kind == "social":
            status, why = "partial", f"{c.provider} returned this public post. Its claims have not been independently verified."
        if c.observations:
            status, why = "verified", "These annual values were returned directly by the World Bank indicator API."
    except Exception:
        log.exception("processing failed for %s", c.title)
        found, status, why, doi_check = [], "inaccessible", "An unexpected error stopped the check on this source.", "unchecked"
    w.shingles = textutil.shingles(text[:3000]) if text else set()
    for f in found:
        f["sid"] = w.sid
    w.findings = found
    w.data = {
        "sid": w.sid, "title": c.title, "focus": c.focus, "authors": c.authors, "year": c.year or None, "venue": c.venue,
        "publisher": c.publisher, "doi": c.doi, "url": c.url, "oa_url": c.oa_url, "provider": c.provider,
        "published": c.published, "observations": c.observations,
        "found_by": c.found_by, "type": verify.classify(c), "origin": verify.origin_key(c), "status": status,
        "reason": why, "retrieval": retrieval, "doi_check": doi_check, "retrieved_at": now, "directions": sorted(c.directions),
        "findings": [], "context": writing.surrounding_text(text, found, 4 if cfg["fetch"] >= 16 else 2) if ctx.llm.enabled and c.kind not in {"social", "episode", "video"} and not an.get("review_year") else [],
    }
    ctx.db.save_source(ev.run_id, w.sid, _public(w.data))
    ev.emit("update", sid=w.sid, status=status, reason=why)
