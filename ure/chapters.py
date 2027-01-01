"""Allocate whole, citable passages to distinct parts of a long report."""
import calendar
import re
from dataclasses import dataclass

from . import textutil


@dataclass
class Chapter:
    heading: str
    assignment: str
    records: list
    months: tuple = ()


PAPERS = {"Academic publication", "Conference paper", "Preprint", "Thesis", "Institutional report"}
_DATE = re.compile(r"^\d{1,2} ([A-Za-z]+) (\d{4}) — ")
_SECTIONS = [
    ("Main findings", "Answer the precise question, then explain the core process, actors and context. "
     "Leave specific studies, detailed examples and longer-term implications to later chapters."),
    ("Evidence and interpretation", "Investigate the strongest empirical or historical evidence. Compare "
     "specific studies, methods, populations, dates and findings when available. Distinguish abstracts from full texts."),
    ("Cases and turning points", "Develop concrete cases, decisions or turning points. Trace what happened, "
     "who was involved and what changed. Focus on real examples rather than repeating definitions."),
    ("Consequences and open questions", "Examine consequences, competing explanations, exceptions and limits. "
     "End with the most important unresolved issue, without restating the introduction."),
    ("Contrasting explanations", "Compare different interpretations, rival explanations and boundary conditions. "
     "Explain which observations distinguish them, without implying a debate when the sources agree."),
    ("Practical implications", "Trace documented effects for specific groups, places or institutions. "
     "Evaluate the scale and duration of those effects with measured examples when available."),
]
_CUES = [
    r"\b(?:because|means|origin\w*|process|began|first|refers to|defined|consists?|through)\b",
    r"\b(?:findings?|trial|study|studies|analysis|sample|participants|research|observed|estimated|evidence|results?)\b",
    r"\b(?:example|case|introduced|launched|announced|became|during|following|\d{4})\b",
    r"\b(?:however|affects?|changes?|impact|consequences?|causes?|limited|limits?|risk|uncertain\w*|debate|future|despite)\b",
    r"\b(?:contrast|alternative|compared|versus|difference|despite|conflict|variation|dispute|whereas)\b",
    r"\b(?:economic|costs?|community|population|outcomes?|policy|practice|measured|effect|consequences?)\b",
]


def compact(records, terms, *, part=0, budget=14000, per_source=4):
    """Rank passages within sources and round-robin across them before adding detail."""
    pattern = re.compile(_CUES[part], re.I)
    options = []
    for index, record in enumerate(records):
        def score(line):
            return len(terms & textutil.term_set(line)) / max(len(terms), 1) + .65 * bool(pattern.search(line))
        # Never split an individual passage or a qualification mid-sentence.
        passages = sorted(dict.fromkeys(record["passages"]), key=score, reverse=True)[:per_source]
        if any(_DATE.match(p) for p in passages):
            passages.sort(key=record["passages"].index)
        rank = max((score(p) for p in passages), default=0) + .25 * (record["status"] == "verified")
        if record["annual_data"] or (part == 1 and record["type"] in PAPERS):
            rank += 1
        if part == 3 and record.get("possible_disagreement"):
            rank += .4
        options.append((rank, index, record, passages))
    selected = {}
    for depth in range(per_source):
        for _, _, r, lines in sorted(options, key=lambda item: -item[0]):
            sid = r["id"]
            if depth == 0:
                cost = len(str({k: v for k, v in r.items() if k != "passages"}))
                if cost + len(lines[0] if lines else "") > budget:
                    continue
                budget -= cost
                selected[sid] = dict(r, passages=[])
            if sid in selected and depth < len(lines) and len(lines[depth]) <= budget:
                selected[sid]["passages"].append(lines[depth])
                budget -= len(lines[depth])
    return [r for r in selected.values() if r["passages"] or r["annual_data"]]


def _periods(an, records, count):
    months = {}
    for r in records:
        for line in r["passages"]:
            m = _DATE.match(line)
            if m and int(m[2]) == an["review_year"] and m[1] in calendar.month_name:
                month = list(calendar.month_name).index(m[1])
                months.setdefault(month, {}).setdefault(r["id"], []).append(line)
    if len(months) < count:
        return []
    keys = list(range(1, int(an["through"][5:7]) + 1))
    count = min(count, len(keys))
    parts = []
    for i in range(count):
        period = keys[i*len(keys)//count:(i+1)*len(keys)//count]
        dates = {}
        for month in period:
            for sid, lines in months.get(month, {}).items():
                dates.setdefault(sid, []).extend(lines)
        if not dates:
            continue
        evidence = [dict(r, passages=dates[r["id"]]) for r in records if r["id"] in dates]
        # Bring original reporting into the chapter that mentions its event.
        anchors = [textutil.term_set(p.split(" — ", 1)[-1]) - set(an["terms"])
                   for lines in dates.values() for p in lines]
        for r in records:
            if r["id"] in dates or any(_DATE.match(p) for p in r["passages"]):
                continue
            relevant = []
            for p in r["passages"]:
                terms = textutil.term_set(p) - set(an["terms"])
                if any(len(terms & a) >= 4 or (len(terms & a) >= 3 and len(a) <= 12) for a in anchors):
                    relevant.append(p)
            if relevant:
                evidence.append(dict(r, passages=relevant[:3]))
        label = " to ".join(dict.fromkeys(calendar.month_name[m] for m in (period[0], period[-1])))
        task = (f"Cover {label} of {an['review_year']} only. Tell a chronological account of distinct events "
                "across the supplied months. Give dates, actors, actions, outcomes and their significance where "
                "supported. Do not turn the chapter into a list. Do not infer a causal link from proximity.")
        parts.append(Chapter(label, task, compact(evidence, set(an["terms"]), budget=20000, per_source=20),
                             months=tuple(period)))
    return parts


def plan(an, mode, records):
    """Sparse questions and specialized formats do not benefit from artificial subdivision."""
    if mode == "quick" or any(an.get(k) for k in ("discussion", "episodes", "video")):
        return []
    size = len({p for r in records for p in r["passages"]})
    if size < 8 or re.search(r"\b(?:briefly|in short|one paragraph|short answer|one sentence)\b", an["query"], re.I):
        return []
    explanatory = an.get("intent") in {"how", "why", "causes", "origin", "story"}
    if mode == "standard" and (size < 20 or not (explanatory or an.get("papers") or an.get("review_year")
            or re.search(r"\b(?:detailed|in depth|comprehensive|extensive)\b", an["query"], re.I))):
        return []
    count = min({"standard": 2, "deep": 3, "extensive": 4}[mode], max(2, size // 5))
    if an.get("review_year"):
        if mode == "extensive" and size >= 36:
            count = 6
        elif mode == "deep" and size >= 24:
            count = 4
        elif mode == "standard" and size >= 24:
            count = 3
        return _periods(an, records, count)
    if an.get("ranking"):
        return []
    parts = [0, 1, 2, 3] if count == 4 else ([0, 1, 3] if count == 3 else [0, 1])
    if mode == "extensive" and len(records) >= 10 and size >= 50:
        parts = [0, 1, 2, 4, 5, 3]
    # Distribute evidence across distinct assignments before borrowing context.
    buckets = {i: [] for i in parts}
    for record in records:
        def priority(i):
            hits = sum(bool(re.search(_CUES[i], p, re.I)) for p in record["passages"])
            return (hits / max(1, len(record["passages"])) + .35 * (i == 1 and record["type"] in PAPERS)
                    - .45 * len(buckets[i]))
        # Start with the strongest ranked source in the direct answer.
        target = 0 if record is records[0] else max(parts, key=priority)
        buckets[target].append(record)
    chapters = []
    for i in parts:
        pool = list(buckets[i])
        # Only borrow context for sparse chapters. Never give every chapter the
        # same lead source when distinct lines of evidence are available.
        for r in records:
            if sum(len(item["passages"]) for item in pool) >= 5:
                break
            if r not in pool:
                pool.append(r)
        selection = compact(pool, set(an["terms"]), part=i, budget=18000, per_source=6)
        heading, assignment = _SECTIONS[i]
        if an.get("papers") and i < 4:
            heading, assignment = [
                ("Principal findings", "Synthesize the main findings. Explain the study populations and the process under investigation. State the scope of the evidence."),
                ("Methods and results", "Compare individual studies, samples, controls, outcomes and effect sizes. Explain the importance of design differences and avoid generalizing beyond the participants."),
                ("Differences between studies", "Examine where studies diverge, which conditions change the result and what alternative explanations were tested."),
                ("Limitations and implications", "Discuss the strength of inference, possible confounders and the implications for further research. Differentiate demonstrated outcomes from hypotheses.")
            ][i]
        elif an.get("intent") in {"origin", "story"}:
            if i == 0:
                heading = "Early accounts"
                assignment = ("Start with the earliest documented examples relevant to the exact question. "
                              "Explain the sequence of events. Distinguish early evidence from later popularization.")
            elif i == 1:
                heading = "How it spread"
                assignment = ("Trace later changes, influences and popularization, with dates, people and examples. "
                              "Distinguish evidence of how it spread from claims about a single inventor.")
        chapters.append(Chapter(heading, assignment, selection))
    return chapters


def _dated_extracts(part):
    """Fill a missing interval with explicitly attributed entries, never guessed events."""
    selected = {}
    for record in part.records:
        for text in record["passages"]:
            date = _DATE.match(text)
            if not date or re.search(r"\[S\d+\]|https?://|[<>]", text):
                continue
            lines = selected.setdefault(date[1], [])
            if len(lines) < 2:
                day, body = text.split(" — ", 1)
                lines.append(f'{day} · “{body}” [{record["id"]}].')
    return [line for month in part.months for line in selected.get(calendar.month_name[month], [])]


def combine(parts, results):
    """Assemble checked chapters in plan order, regardless of completion order."""
    answer, sections = "", []
    incomplete = False

    for part, result in zip(parts, results):
        if not result or not result.get("answer"):
            incomplete = True
            if part.months:
                lines = _dated_extracts(part)
                if lines:
                    sections.append({"heading": part.heading + " · source excerpts", "paragraphs": lines})
            continue
        incomplete |= bool(result.get("incomplete"))
        lead = result["answer"]
        if lead:
            if not answer:
                sentences = re.split(r"(?<=\]\.)\s+", lead)
                answer = " ".join(sentences[:2])
                if len(sentences) > 2:
                    sections.append({"heading": part.heading, "paragraphs": [" ".join(sentences[2:])]})
            else:
                sections.append({"heading": part.heading, "paragraphs": [lead]})
        for section in result["sections"]:
            paragraphs = section["paragraphs"]
            if paragraphs:
                title = section["heading"]
                if title in {"Further analysis", "Analysis"} or part.months:
                    title = part.heading
                if sections and sections[-1]["heading"] == title:
                    sections[-1]["paragraphs"].extend(paragraphs)
                else:
                    sections.append({"heading": title, "paragraphs": paragraphs})
    if answer:
        for section in sections:
            paragraphs = []
            for paragraph in section["paragraphs"]:
                sentences = re.split(r"(?<=\]\.)\s+", paragraph)
                paragraphs.extend(" ".join(sentences[i:i+3]) for i in range(0, len(sentences), 3))
            section["paragraphs"] = paragraphs
        return {"answer": answer, "sections": sections, "incomplete": incomplete,
                "chapters": len(parts), "completed": sum(bool(r and r.get("answer")) for r in results)}


def focus_relationship(an, records):
    """Anchor an origin story to the requested pair and its documented examples."""
    pair = re.search(r"\b(\w+) and (\w+)\b", an.get("subject", ""), re.I)
    if not pair or an.get("intent") != "origin" or an.get("compare"):
        return records
    linked = textutil.term_set(pair[0])
    if len(linked) != 2 or not linked <= set(an["terms"]):
        return records
    exact = re.compile(rf"\b{re.escape(pair[1])}[ -]and[ -]{re.escape(pair[2])}\b", re.I)
    alternatives = re.compile(rf"\b(?:{re.escape(pair[1])}[ -]and[ -]\w+|\w+[ -]and[ -]{re.escape(pair[2])})\b", re.I)
    anchors = [p for r in records for p in r["passages"] if exact.search(p)]
    if len(anchors) < 2:
        return records
    names = {word for line in anchors for word in re.findall(r"\b[A-Z][a-z]{3,}\b", line[1:])}
    names = {n for n in names if textutil.term_set(n) - set(an["terms"])}
    focused = []
    for record in records:
        passages = []
        for line in record["passages"]:
            if exact.search(line):
                passages.insert(0, line)
            elif not alternatives.search(line):
                shared = names.intersection(re.findall(r"\b[A-Z][a-z]{3,}\b", line))
                if ((shared and (linked & textutil.term_set(line) or re.search(_CUES[2], line, re.I)))
                        or (linked <= textutil.term_set(line) and re.search(_CUES[0], line, re.I))):
                    passages.append(line)
        if passages:
            title = record["title"]
            focused.append(dict(record, passages=passages, title="" if alternatives.search(title) else title))
    return sorted(focused, key=lambda r: -sum(bool(exact.search(p)) for p in r["passages"]))


def remove_repetition(article):
    """Prefer the first supported claim unless a later version adds evidence or qualification."""
    seen = []
    def distinct(text):
        fresh = []
        for sentence in re.split(r"(?<=\]\.)\s+", text):
            claim = re.sub(r"\[S\d+\]", "", sentence)
            words = textutil.term_set(claim)
            modifiers = set(textutil.tokens(claim)) & (textutil.NEGATIONS | {
                "may", "might", "could", "only", "estimated", "about", "before", "after", "more", "less",
                "increased", "decreased", "higher", "lower", "possible", "unlikely"})
            numbers = set(re.findall(r"\d+(?:[.,]\d+)*%?", claim))
            if not words:
                continue
            duplicate = False
            for old, qualifiers, figures in seen:
                if modifiers != qualifiers or numbers != figures:
                    continue
                shared = len(old & words)
                if words == old or (shared >= 5 and shared >= .78 * len(words)
                                   and shared >= .58 * len(old)):
                    duplicate = True
                    break
            if not duplicate:
                seen.append((words, modifiers, numbers))
                fresh.append(sentence)
        return " ".join(fresh)
    article["answer"] = distinct(article["answer"]) or article["answer"]
    sections = []
    for section in article["sections"]:
        paragraphs = list(filter(None, (distinct(p) for p in section["paragraphs"])))
        if paragraphs:
            sections.append(dict(section, paragraphs=paragraphs))
    article["sections"] = sections
