"""Runs one piece of research end to end. Every event it emits describes something that happened."""
import datetime
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import analyze, report as report_mod, textutil, understand, verify
from .net import ProviderError
from .providers import Wikipedia, crossref_lookup

log = logging.getLogger("ure")
_stats_lock = threading.Lock()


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


def _coverage(cand, qterms):
    if not qterms:
        return 0.0
    body = textutil.term_set(cand.title + " " + cand.abstract[:2500])
    title = textutil.term_set(cand.title)
    cov = len(qterms & body) / len(qterms)
    bonus = 0.3 * len(qterms & title) / len(qterms)
    cite = min(0.1, 0.02 * math.log10(1 + max(cand.cited_by, 0)))
    return cov + bonus + cite


def _interleave(lists):
    out, i = [], 0
    while any(i < len(l) for l in lists):
        for l in lists:
            if i < len(l):
                out.append(l[i])
        i += 1
    return out


def _merge(pool, cand, direction_id):
    k = cand.key()
    cur = pool.get(k)
    if cur is None:
        cand.directions.add(direction_id)
        pool[k] = cand
        return True
    for p in cand.found_by:
        if p not in cur.found_by:
            cur.found_by.append(p)
    cur.directions.add(direction_id)
    for attr in ("abstract", "url", "oa_url", "doi", "venue", "publisher", "year"):
        if not getattr(cur, attr) and getattr(cand, attr):
            setattr(cur, attr, getattr(cand, attr))
    cur.cited_by = max(cur.cited_by, cand.cited_by)
    cur.topics = cur.topics or cand.topics
    return False


def extract_findings(text, qterms, dterms, source_dirs, limit):
    qterms = set(qterms)
    if not qterms:
        return []
    need = min(2, len(qterms))
    scored = []
    for para in text.split("\n"):
        for s in textutil.split_sentences(para):
            if not (50 <= len(s) <= 420) or not (s[0].isupper() or s[0].isdigit()):
                continue
            if "http" in s or textutil.readable_ratio(s) < 0.75:
                continue
            ts = textutil.term_set(s)
            q = len(ts & qterms)
            if q < need or q / len(qterms) < 0.4:
                continue
            best_dir, best_hits = source_dirs[0], -1
            for did in source_dirs:
                hits = len(ts & dterms.get(did, set()))
                if hits > best_hits:
                    best_dir, best_hits = did, hits
            score = (q / len(qterms)) * 2 + 0.5 * min(max(best_hits, 0), 2) + (0.2 if 80 <= len(s) <= 280 else 0)
            scored.append((score, s, best_dir, ts))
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


def run(ctx, run_id):
    ev = Events(ctx.db, run_id)
    try:
        _run(ctx, run_id, ev)
    except Exception:
        log.exception("research run failed: %s", run_id)
        ctx.db.set_status(run_id, "error", error="Something went wrong while running this research. Try again.")
        ev.emit("failed", message="Something went wrong while running this research. Try again.")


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
    ev.log(f"Subject area, estimated from keywords: {an['discipline']}.")
    if an["compare"]:
        ev.log("The question compares two things, so each is searched on its own as well as together.")

    ev.stage("planning", "Planning search directions")
    directions = understand.plan(an, cfg, row.get("exclude") or [])
    if not directions:
        directions = understand.plan(an, cfg, [])
    db.set_plan(run_id, directions)
    ev.emit("plan", directions=[{"id": d["id"], "label": d["label"], "queries": d["queries"]} for d in directions])

    providers = ctx.providers
    pool, kept, works = {}, set(), []
    used_queries = set()
    qterms = set(an["terms"])
    wiki = next((p for p in providers if isinstance(p, Wikipedia)), None)
    wiki_seen = 0
    round_dirs = directions
    all_dirs = list(directions)

    for rnd in range(1, cfg["rounds"] + 1):
        if time.monotonic() > deadline:
            stats["stopped"] = "the time budget for this research ended"
            break
        if rnd > 1:
            ev.stage("expanding", "Following up on what the first round found")
            round_dirs = understand.expansion(an, list(pool.values()), used_queries, min(3, cfg["directions"]), len(all_dirs) + 1)
            if not round_dirs:
                stats["stopped"] = "the first round did not point to new directions"
                ev.log("The first round did not point to any new directions, so searching stops here.")
                break
            all_dirs.extend(round_dirs)
            ev.emit("plan", directions=[{"id": d["id"], "label": d["label"], "queries": d["queries"]} for d in all_dirs])
        stats["rounds"] = rnd
        ev.stage("searching", f"Searching {', '.join(p.name for p in providers)}")

        tasks = [(p, d, q) for d in round_dirs for q in d["queries"] for p in providers]
        for _, _, q in tasks:
            used_queries.add(q.lower())
        round_new = []
        with ThreadPoolExecutor(max_workers=max(1, min(s.workers, len(tasks)))) as ex:
            futs = {ex.submit(p.search, ctx.fetcher, q, cfg["per_query"]): (p, d, q) for p, d, q in tasks}
            for fut in as_completed(futs):
                p, d, q = futs[fut]
                try:
                    cands = fut.result()
                except Exception as e:
                    reason = str(e) if isinstance(e, ProviderError) else type(e).__name__
                    stats["search_failures"][p.name] = stats["search_failures"].get(p.name, 0) + 1
                    ev.log(f"{p.name} did not answer for \"{q}\" ({reason}). Continuing with the other providers.")
                    continue
                stats["searches"][p.name] = stats["searches"].get(p.name, 0) + 1
                stats["results"] += len(cands)
                fresh = 0
                for c in cands:
                    if _merge(pool, c, d["id"]):
                        fresh += 1
                        round_new.append(c)
                ev.log(f"{p.name} returned {len(cands)} result{'' if len(cands) == 1 else 's'} for \"{q}\".")
        stats["unique"] = len(pool)

        if rnd == 1 and sum(stats["searches"].values()) == 0:
            msg = "None of the search providers answered. Check the connection and try again."
            db.set_status(run_id, "error", error=msg)
            ev.emit("failed", message=msg)
            return

        # choose what to retrieve
        remaining = cfg["fetch"] - len(kept)
        by_provider = {}
        for c in round_new:
            if c.key() in kept:
                continue
            cov = _coverage(c, qterms)
            if c.provider != "Wikipedia" and cov < 0.34:
                continue
            by_provider.setdefault(c.provider, []).append((cov, c))
        ranked = [[c for _, c in sorted(v, key=lambda x: -x[0])] for v in by_provider.values()]
        chosen = _interleave(ranked)[: max(remaining, 0)]
        skipped = len(round_new) - len(chosen)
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
            list(ex.map(lambda w: _process(ctx, run_id, ev, w, qterms, dterms, cfg, deadline, wiki, stats), new_works))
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
    conflicts = analyze.disagreements(findings)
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
    clusters = analyze.cluster(findings)
    strength = analyze.strengths(clusters, meta, conflicted)
    for f in findings:
        f.update(strength.get(f["fid"], {"strength": "limited", "independent": 1, "sources": [f["sid"]]}))

    sources = [w.data for w in works]
    for w in works:
        w.data["findings"] = [f["fid"] for f in findings if f["sid"] == w.sid]
        db.save_source(run_id, w.sid, _public(w.data))

    generated = None
    if ctx.llm.enabled and findings:
        ev.stage("writing", "Writing the summary")
        top = sorted(findings, key=lambda f: (f["strength"] != "strong", -f["score"]))[:12]
        try:
            text = ctx.llm.summarize(row["query"], [{"sid": f["sid"], "text": f["text"]} for f in top])
            if text:
                generated = {"text": text, "model": ctx.llm.label}
                stats["model"] = ctx.llm.label
            else:
                ev.log("The language model returned nothing that cited a source, so its text was discarded.")
        except Exception as e:
            ev.log(f"The language model did not answer ({type(e).__name__}). The report uses retrieved passages only.")
    ev.stage("writing", "Assembling the report")
    stats["elapsed"] = round(time.monotonic() - started, 1)
    stats["fetch_note"] = "Pages that disallow automated access or need a login are not retrieved."
    rep = report_mod.build(row, an, all_dirs, sources, findings, conflicts, stats, cfg, generated)
    db.save_report(run_id, rep, stats)
    db.set_status(run_id, "done", stage="Finished")
    ev.emit("done")


def _public(data):
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _process(ctx, run_id, ev, w, qterms, dterms, cfg, deadline, wiki, stats):
    c = w.cand
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    text, original_ok, reason, retrieval = "", False, "", "nothing retrieved"
    provider_text = c.abstract or ""
    fetcher = ctx.fetcher
    try:
        if c.provider == "Wikipedia":
            text = provider_text
            original_ok = bool(text)
            retrieval = "Wikipedia article text"
            if wiki and 0 <= w.wiki_rank < cfg["wiki_full"] and time.monotonic() < deadline:
                try:
                    full = wiki.full_text(fetcher, c.title)
                    if full:
                        text = full
                except Exception:
                    pass
        else:
            urls = [u for u in dict.fromkeys([c.oa_url, c.url]) if u]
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
                    retrieval = {"pdf": "Original PDF", "html": "Original page", "text": "Original text"}.get(r.kind, "Original")
                    break
                reason = r.reason
            if not original_ok and provider_text:
                text = provider_text
                retrieval = f"Abstract supplied by {c.found_by[0] if c.found_by else c.provider}"
            if not urls and not reason:
                reason = "no address was available"
        doi_check = "n/a"
        if c.doi:
            if c.provider == "Crossref":
                doi_check = "confirmed"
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
        limit = 3 if original_ok else 2
        found = extract_findings(text, qterms, dterms, sorted(c.directions) or ["d1"], limit) if text else []
        status, why = verify.decide(
            original_ok, bool(provider_text), doi_check, bool(found), c.found_by[0] if c.found_by else c.provider,
            reason, encyclopedia=(c.provider == "Wikipedia"),
        )
    except Exception:
        log.exception("processing failed for %s", c.title)
        found, status, why, doi_check = [], "inaccessible", "An unexpected error stopped the check on this source.", "unchecked"
    w.shingles = textutil.shingles(text[:3000]) if text else set()
    for f in found:
        f["sid"] = w.sid
    w.findings = found
    w.data = {
        "sid": w.sid, "title": c.title, "authors": c.authors, "year": c.year or None, "venue": c.venue,
        "publisher": c.publisher, "doi": c.doi, "url": c.url, "oa_url": c.oa_url, "provider": c.provider,
        "found_by": c.found_by, "type": verify.classify(c), "origin": verify.origin_key(c), "status": status,
        "reason": why, "retrieval": retrieval, "doi_check": doi_check, "retrieved_at": now, "directions": sorted(c.directions),
        "findings": [],
    }
    ctx.db.save_source(ev.run_id, w.sid, _public(w.data))
    ev.emit("update", sid=w.sid, status=status, reason=why)
