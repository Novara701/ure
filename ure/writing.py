"""Select report evidence and give readers a useful result even without a hosted writer."""
import datetime
import re
from collections import defaultdict

import requests

from . import chapters, textutil, year_review
from .chapters import PAPERS
from .llm import DEPTH, parse_article


def surrounding_text(text, found, limit=2):
    """Keep short neighboring sentences so results retain their qualifications."""
    if not found:
        return []
    anchors = {f["text"] for f in found}
    sentences = [s for para in text.splitlines() for s in textutil.split_sentences(para)]
    extra = []
    for i, sentence in enumerate(sentences):
        if sentence not in anchors:
            continue
        for j in (i + 1, i - 1):
            if 0 <= j < len(sentences):
                s = sentences[j]
                if (s not in anchors and s not in extra and 40 <= len(s) <= 360
                        and "http" not in s and textutil.readable_ratio(s) >= .72
                        and not re.search(r"^(see also|sister projects|here is more information)|disclaimer", s, re.I)):
                    extra.append(s)
                    if len(extra) == limit:
                        return extra
    return extra


def records_for(sources, findings, mode):
    """Only records with readable evidence can receive a citation."""
    grouped = defaultdict(list)
    for f in findings:
        grouped[f["sid"]].append(f)
    records = []
    for source in sources:
        sid = source["sid"]
        if source["status"] not in {"verified", "partial", "conflicting"}:
            continue
        passages = list(dict.fromkeys(f["text"] for f in grouped[sid]))
        rows = source.get("observations") or []
        if not passages and not rows:
            continue
        annual = [f"{v['year']}: {v['value']} (rounded {_format_number(v['value'])})" for v in rows[:80]]
        if rows:
            lead, detail = _series(source)
            annual.extend("Calculated from the series: " + re.sub(r" \[S\d+\]", "", line)
                          for line in [lead, *detail])
        records.append({
            "id": sid, "title": source["title"][:250], "type": source["type"],
            "date": source.get("published") or str(source.get("year") or ""),
            "publisher": source.get("publisher", "")[:100], "read": source["retrieval"],
            "authors": source.get("authors", [])[:4], "venue": source.get("venue", "")[:150],
            "status": source["status"], "possible_disagreement": any(
                f["strength"] == "disputed" for f in grouped[sid]),
            "passages": passages + source.get("context", []),
            "annual_data": annual,
        })
    return records[:DEPTH[mode][0]]


def _format_number(value):
    if 0 < abs(value) < .01:
        return f"{value:,.4g}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _series(source):
    title = source["title"]
    place, _, indicator = title.partition(": ")
    label = indicator or title
    percent = "%" in label
    currency = "US$" in label
    unit = "%" if percent else ""
    name = re.sub(r"\s*\([^)]*\)$", "", label)
    name = {"Inflation, consumer prices": "Consumer price inflation", "Population, total": "Population"}.get(name, name)
    if indicator:
        name = f"{name} in {place}"

    def fmt(v):
        return ("US$" if currency else "") + _format_number(v) + unit

    values = sorted(source["observations"], key=lambda v: v["year"])
    first, last = values[0], values[-1]
    cite = f" [{source['sid']}]."
    lead = f"{name} was {fmt(last['value'])} in {last['year']}" + cite
    detail = []
    if len(values) > 1:
        before = values[-2]
        delta = last["value"] - before["value"]
        change = "rose" if delta > 0 else "fell"
        points = " percentage point" if abs(delta) == 1 else " percentage points"
        amount = _format_number(abs(delta)) + points if percent else fmt(abs(delta))
        if delta:
            lead = (f"{name} {change} by {amount}, from {fmt(before['value'])} in {before['year']} "
                    f"to {fmt(last['value'])} in {last['year']}" + cite)
        else:
            lead = f"{name} was unchanged at {fmt(last['value'])} in {before['year']} and {last['year']}" + cite
    if len(values) > 2:
        peak = max(values, key=lambda v: v["value"])
        low = min(values, key=lambda v: v["value"])
        if peak["value"] != low["value"]:
            subject = name if name.startswith("GDP") else name[:1].lower() + name[1:]
            detail.append(f"Across the available observations from {first['year']} to {last['year']}, "
                          f"{subject} "
                          f"ranged from {fmt(low['value'])} in {low['year']} to {fmt(peak['value'])} in {peak['year']}" + cite)
    return lead, detail


def _timeline(an, findings, reason, mode="standard"):
    """Build a dated reading edition if no usable narrative is available."""
    entries = defaultdict(list)
    for f in findings:
        date, sep, body = f["text"].partition(" — ")
        if not sep or f.get("strength") == "disputed" or re.search(r"\[S\d+\]", body):
            continue
        try:
            day = datetime.datetime.strptime(date, "%d %B %Y").date()
        except ValueError:
            continue
        if day.year != an["review_year"] or day.isoformat() > an["through"]:
            continue
        # Keep the archive's own wording and cite it explicitly.
        entries[day.month].append((day, body, f["sid"]))
    if not entries:
        return None
    months = sorted(entries)
    picks = []
    for month in months:
        seen = set()
        for item in sorted(entries[month]):
            if item[0] in seen:
                continue
            picks.append(item)
            seen.add(item[0])
            if len(seen) == {"quick": 1, "standard": 2, "deep": 3, "extensive": 5}[mode]:
                break

    def excerpt(item):
        day, body, sid = item
        return f'{day.day} {day:%B} {day.year} — “{body}” [{sid}].'

    sections = []
    for quarter in range(4):
        rows = [excerpt(p) for p in picks[1:] if (p[0].month - 1) // 3 == quarter]
        if rows:
            sections.append({"heading": ("January to March", "April to June", "July to September",
                                          "October to December")[quarter], "paragraphs": rows})
    return {"answer": excerpt(picks[0]), "kind": "timeline", "sections": sections, "model": None,
            "note": reason + " This timeline quotes selected dated entries from the retrieved records."}


def _direct_fact(an, sources, findings):
    """Prefer an explicit definition or relation to a generic count of sources."""
    if an["intent"] != "define" or an.get("ranking") or an.get("needs_current"):
        return ""
    terms = set(an["terms"])
    if not terms:
        return ""
    by_id = {s["sid"]: s for s in sources}
    for f in findings:
        source = by_id[f["sid"]]
        if source["status"] != "verified" or f.get("strength") == "disputed":
            continue
        text = re.sub(r"\s*\(\s*\)", "", f["text"])
        if len(text) > 360 or not terms <= textutil.term_set(text) or re.search(r"\[S\d+\]", text):
            continue
        # Do not infer facts from a title. The relation must occur in the evidence itself.
        match = re.match(r"^(.{1,80}?) (is|are|was|were) (.{3,})", text)
        if not match:
            continue
        name, _, predicate = match.groups()
        if terms == textutil.term_set(name) or (predicate.lower().startswith("the ") and
                terms <= textutil.term_set(predicate.split(",")[0]) and name == source["title"]):
            return f'“{text}” [{f["sid"]}].'
    return ""


POST_NOTE = "These public posts reflect individual views. They cannot establish a consensus or verify factual claims."


def _reactions(an, sources, findings):
    posts = {s["sid"]: s["publisher"] for s in sources if s["type"] == "Public post"}
    replies = []
    for f in findings:
        sid = f["sid"]
        if sid not in posts:
            continue
        sentences = textutil.split_sentences(f["text"]) or [f["text"]]
        terms = set(an["terms"])
        excerpt = max(sentences, key=lambda s: len(terms & textutil.term_set(s)))
        if len(excerpt.split()) > 24:
            excerpt = " ".join(excerpt.split()[:24]) + "…"
        replies.append(f'One {posts[sid]} post reads “{excerpt}” [{sid}].')
    if not replies:
        platform = an.get("platform", "")
        names = {"x": "X", "twitter": "X", "hacker news": "Hacker News"}
        where = " on " + names.get(platform, platform.title()) if platform else ""
        return {"answer": f"No matching public posts were available{where}.", "kind": "insufficient",
                "note": "This does not mean nobody discussed the topic. Check the sources and provider coverage below.",
                "sections": [], "model": None}
    sections = [{"heading": "Other reactions", "paragraphs": replies[1:]}] if len(replies) > 1 else []
    return {"answer": replies[0], "kind": "brief", "note": POST_NOTE, "sections": sections, "model": None}


EPISODE_NOTE = "These are published episode descriptions. The recordings were not reviewed."


def _creator_brief(an, sources, findings):
    if an.get("video"):
        if not sources:
            return {"kind": "insufficient", "answer": "No public video listing was available.",
                    "note": "A video link alone cannot establish what was said.", "sections": [], "model": None}
        s = sources[0]
        author = " by " + s["authors"][0] if s["authors"] else ""
        title = f' “{s["title"]}”' if s["title"] != "TikTok video listing" else ""
        return {"kind": "brief", "answer": f'{s["provider"]} returned a public video listing{title}{author} [{s["sid"]}].',
                "note": "Only the listing was available. The video was not watched or transcribed.",
                "sections": [], "model": None}

    notes = {f["sid"]: f["text"] for f in findings}
    entries = []
    for source in sources:
        if source["type"] != "Episode description" or source["sid"] not in notes:
            continue
        sid = source["sid"]
        words = notes[sid].split()
        excerpt = " ".join(words[:23]) + ("…" if len(words) > 23 else "")
        entries.append(f'{source["publisher"]} describes the episode as “{excerpt}” [{sid}].')
    if not entries:
        return {"kind": "insufficient", "answer": "No matching episode descriptions were available.",
                "note": "Other reporting on this subject cannot establish what a particular creator said.",
                "sections": [], "model": None}
    sections = [{"heading": "Other episodes", "paragraphs": entries[1:]}] if len(entries) > 1 else []
    return {"kind": "brief", "answer": entries[0], "note": EPISODE_NOTE, "sections": sections, "model": None}


def _evidence_brief(an, sources, findings, reason, mode):
    """Use only attributable passages, even when the writer declines to draw a conclusion."""
    from .search import explanation_pattern

    pattern = explanation_pattern(an)
    terms = set(an["terms"])
    by_id = {s["sid"]: s for s in sources if s["status"] in {"verified", "partial", "conflicting"}}
    pair = re.search(r"\b(\w+) and (\w+)\b", an["subject"], re.I)
    linked = textutil.term_set(pair[0]) & terms if pair else set()
    choices = []
    for f in findings:
        source = by_id.get(f["sid"])
        text = f["text"].strip()
        if (not source or source.get("type") in {"Public post", "Episode description", "Video listing"}
                or re.search(r"\[S\d+\]|https?://|[<>]", text) or text.endswith("?")):
            continue
        words = textutil.term_set(text)
        matched = terms & words
        if terms and not matched and not an.get("ranking"):
            continue
        title = textutil.term_set(source["title"])
        quality = len(matched) / max(1, len(terms))
        if len(linked) == 2:
            if linked <= words:
                quality += 2
            elif (an["intent"] == "origin" and len(terms - linked) >= 2
                  and not (terms - linked) <= (words | title) and not linked <= title):
                # A single homonym alongside the broad topic is weak evidence for a relationship.
                continue
        if re.match(r"^(?:it|this|they|these|that|he|she|their|its|those|however|also|such)\b", text, re.I):
            quality -= 1.5
        if an["intent"] in {"how", "why", "causes", "define"} and re.search(
                r"\b(?:because|due to|result(?:s|ing)? from|caused by|occurs? when|is the|are the)\b", text, re.I):
            quality += 1.0
        if an.get("papers") and source.get("type") in PAPERS:
            quality += .55
        if pattern and pattern.search(text):
            quality += .65
        if terms and terms <= (title | words):
            quality += .4
        if source["status"] == "verified":
            quality += .3
        if f.get("strength") == "strong":
            quality += .25
        if f.get("strength") == "disputed":
            quality -= .5
        if an["needs_current"] and source.get("published"):
            quality += .25
        choices.append((quality, f.get("score", 0), source, text, words))

    # Keep the first passage self-contained. An opening like "It was ..." is
    # unreadable without its reference, even if the sentence matched a keyword.
    sections = defaultdict(list)
    seen, origins, counts = [], set(), defaultdict(int)
    answer = ""
    cap = {"quick": 3, "standard": 7, "deep": 12, "extensive": 18}[mode]
    ranked = sorted(choices, key=lambda item: item[:2], reverse=True)
    for alternate in (False, True):
        for quality, _, source, text, words in ranked:
            sid = source["sid"]
            origin = source.get("origin") or sid
            if (not alternate and origin in origins) or counts[sid] >= (3 if mode in {"deep", "extensive"} else 2):
                continue
            if any(textutil.jaccard(words, other) > .47 for other in seen):
                continue
            if answer and quality < .65:
                continue
            origins.add(origin)
            counts[sid] += 1
            seen.append(words)
            quote = f'“{text}” [{sid}].'
            if not answer:
                answer = quote
            else:
                if source.get("type") in PAPERS:
                    group = "Studies and research findings"
                elif re.search(r"\b(?:century|introduced|first|began|became|originated|\d{4})\b", text, re.I):
                    group = "Historical context"
                elif re.search(r"\b(?:because|result\w*|caus\w*|process|through|when|leads? to)\b", text, re.I):
                    group = "How it happens"
                else:
                    group = "Related findings"
                name = source.get("publisher") or source.get("venue") or source["title"]
                name = re.sub(r"\[S\d+\]", "", name[:100])
                if source.get("retrieval", "").startswith("Abstract"):
                    name += " (abstract)"
                sections[group].append(f'{name} · {quote}')
            if len(seen) == cap:
                break
        if len(seen) == cap:
            break

    if not answer:
        topic = an["search_text"][:160]
        suffix = {"origin": "earliest records", "story": "timeline", "why": "causes",
                  "how": "how it works", "causes": "underlying causes", "define": "definition"}.get(
                      an["intent"], "primary sources")
        if an["needs_current"]:
            suffix = "latest official release"
        suggested = f"{topic} {suffix}"
        if sources:
            noun = "source" if len(sources) == 1 else "sources"
            answer = f"The search found {len(sources)} possible {noun} for “{topic}”. "
            answer += "The listings below are leads only. No readable passage could substantiate an answer."
        else:
            answer = f"The search returned no usable sources for “{topic}”."
        return {"kind": "insufficient", "model": None, "answer": answer, "sections": [],
                "suggested_query": suggested, "note": f'Try searching for “{suggested}” or add a name, place or date.'}

    notes = []
    if any(f.get("strength") == "disputed" for f in findings):
        notes.append("Some passages may conflict. Compare the accounts in the Evidence section.")
    if reason == "insufficient":
        notes.append("These passages provide context, but they do not establish a definitive answer.")
    elif reason:
        notes.append(reason)
    return {"kind": "partial", "model": None, "answer": answer,
            "sections": [{"heading": heading, "paragraphs": lines} for heading, lines in sections.items()],
            "note": " ".join(notes)}


def _fallback(an, sources, findings, reason, mode="standard"):
    if an.get("episodes") or an.get("video"):
        return _creator_brief(an, sources, findings)
    if an.get("discussion"):
        return _reactions(an, sources, findings)
    data = [s for s in sources if s.get("observations")]
    article = {"answer": "", "sections": [], "model": None, "kind": "brief", "note": reason}
    if data:
        article["kind"] = "data"
        leads, details = [], []
        for source in data:
            lead, detail = _series(source)
            leads.append(lead)
            details.extend(detail)
        article["answer"] = " ".join(leads[:2])
        if leads[2:]:
            article["sections"].append({"heading": "Other indicators", "paragraphs": leads[2:]})
        if details:
            article["sections"].append({"heading": "The longer trend", "paragraphs": details})
        article["note"] = "Calculated from the available annual observations. Figures are rounded for display."
        if an["intent"] in {"why", "causes"}:
            article["note"] += " The figures alone cannot establish what caused the change."
        return article

    if an.get("review_year"):
        explanation = "A full narrative could not be supported." if reason == "insufficient" else reason
        timeline = _timeline(an, findings, explanation, mode)
        if timeline:
            return timeline
    fact = _direct_fact(an, sources, findings)
    if fact:
        article.update(kind="fact", answer=fact, note="Direct quotation from the cited source.")
        return article
    return _evidence_brief(an, sources, findings, reason, mode)


def compose(writer, an, mode, sources, findings, log, previous=None):
    article = _compose(writer, an, mode, sources, findings, log, previous)
    if article["kind"] == "model" and not (an.get("discussion") or an.get("episodes")):
        chapters.remove_repetition(article)
    if an.get("review_year") or (an.get("period") and an.get("through")):
        year_review.organize(article, an, findings, mode)
    return article


def _compose(writer, an, mode, sources, findings, log, previous):
    if an.get("video") or (an.get("episodes") and not any(s["type"] == "Episode description" for s in sources)):
        return _creator_brief(an, sources, findings)
    if an.get("discussion") and not any(s["type"] == "Public post" for s in sources):
        return _reactions(an, sources, findings)
    if writer.enabled:
        reason = "A cited write-up could not be produced. The source passages remain available."
        records = records_for(sources, findings, mode)
        if records:
            prior = (previous or {}).get("writeup") or {}
            if (prior.get("kind") == "model" and prior.get("model") == writer.label
                    and prior.get("edition") == 5 and not an.get("review_year") and not prior.get("incomplete")
                    and prior.get("sections") and not an["needs_current"]
                    and records == records_for(previous["sources"], previous["findings"], mode)
                    and [(s["sid"], s.get("url")) for s in sources]
                    == [(s["sid"], s.get("url")) for s in previous["sources"]]):
                # Apply the current citation rules even when the writer can be skipped.
                lines = [prior["answer"]]
                for part in prior["sections"]:
                    lines.extend(["## " + part["heading"], *part["paragraphs"]])
                checked = parse_article("\n".join(lines), records)
                if checked and checked["sections"]:
                    log("The sources and evidence are unchanged. Reusing your recent cited answer.")
                    return dict(prior, **checked, reused=True)
            try:
                result = writer.write(an, mode, records)
                if result and result.get("insufficient"):
                    return _fallback(an, sources, findings, "insufficient", mode)
                if result:
                    note = "Open a citation to check how the source supports the interpretation."
                    if an.get("episodes"):
                        note = EPISODE_NOTE
                    elif an.get("discussion"):
                        if not any(r["type"] == "Public post" and f'[{r["id"]}]' in result["answer"] for r in records):
                            return _reactions(an, sources, findings)
                        note = POST_NOTE
                    if result.get("chapters"):
                        log(f"Completed {result['completed']} of {result['chapters']} planned chapters.")
                    if result.get("retried"):
                        log("Recovered a cited report on the second writing attempt.")
                    if result.get("incomplete"):
                        note = "Part of the report could not be completed. Only finished, cited passages are shown. " + note
                    return dict(result, kind="model", edition=5, model=writer.label, note=note)
                log("The writer returned no usable cited answer. Showing the available evidence.")
            except requests.Timeout:
                reason = "The writing service timed out. The retrieved evidence is still available below."
                log(reason)
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status == 429:
                    reason = "The writing service is rate limited. The retrieved evidence is still available below."
                elif status in (401, 403):
                    reason = "The writing service declined access. The server operator can check the model and API key."
                log(f"The writing service declined the request (HTTP {status}).")
            except Exception as exc:
                # Do not expose request bodies, provider error messages or credentials.
                log(f"The writing service could not complete the report ({type(exc).__name__}).")
    else:
        reason = "The hosted writer is not configured. This brief shows the available evidence."
    return _fallback(an, sources, findings, reason, mode)
