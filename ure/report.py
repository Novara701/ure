"""Build answer-first reports and keep original evidence available for inspection."""
import datetime
import io
import re
from collections import Counter
from xml.sax.saxutils import escape

from . import textutil, verify

_RANK = {"strong": 0, "disputed": 1, "emerging": 2, "limited": 3}


def _pick(fs, cap, per_source=2):
    out, used = [], Counter()
    for f in sorted(fs, key=lambda f: (_RANK.get(f["strength"], 3), -f["score"])):
        if used[f["sid"]] >= per_source:
            continue
        out.append(f)
        used[f["sid"]] += 1
        if len(out) >= cap:
            break
    return out


def _card(f):
    return {
        "fid": f["fid"], "sid": f["sid"], "text": f["text"], "strength": f["strength"],
        "independent": f["independent"], "sources": f["sources"], "direction": f["direction"],
    }


def build(row, an, directions, sources, findings, conflicts, stats, cfg, writeup):
    generated = {"text": writeup["answer"], "model": writeup["model"]} if writeup["model"] else None
    src = {s["sid"]: s for s in sources}
    by_fid = {f["fid"]: f for f in findings}
    now = datetime.datetime.now(datetime.timezone.utc)

    sections = []
    for d in directions:
        fs = [f for f in findings if f["direction"] == d["id"]]
        sections.append({
            "id": d["id"], "label": d["label"], "queries": d["queries"],
            "findings": [_card(f) for f in _pick(fs, cfg["per_direction"])],
            "found": len(fs),
        })

    key, seen = [], []
    for f in _pick(findings, 40, per_source=1):
        t = textutil.term_set(f["text"])
        if any(textutil.jaccard(t, u) > 0.5 for u in seen):
            continue
        key.append(_card(f))
        seen.append(t)
        if len(key) >= 5:
            break

    types = Counter(src[f["sid"]]["type"] for f in findings)
    perspectives = []
    if len(types) >= 2:
        for typ, _ in types.most_common():
            items = [f for f in findings if src[f["sid"]]["type"] == typ]
            items = _pick(items, 3, per_source=1)
            perspectives.append({"type": typ, "findings": [_card(f) for f in items]})

    strong = [f for f in findings if f["strength"] == "strong"]
    seen_c, evidence = [], []
    for f in sorted(strong, key=lambda f: -f["score"]):
        t = textutil.term_set(f["text"])
        if any(textutil.jaccard(t, u) > 0.5 for u in seen_c):
            continue
        seen_c.append(t)
        evidence.append(_card(f))
        if len(evidence) >= 8:
            break
    single = sum(1 for f in findings if f["strength"] in ("limited", "emerging") and f["independent"] <= 1)

    disagreements = []
    for c in conflicts:
        a, b = by_fid[c["a"]], by_fid[c["b"]]
        disagreements.append({"kind": c["kind"], "a": _card(a), "b": _card(b)})

    gaps = []
    for sec in sections:
        if sec["found"] == 0:
            gaps.append(f"No passage answering \"{sec['label']}\" was found in the retrieved sources.")
    for name, n in sorted(stats.get("search_failures", {}).items()):
        gaps.append(f"{name} failed to answer {n} search{'es' if n != 1 else ''}.")
    reasons = Counter()
    for s in sources:
        if s["status"] == "inaccessible":
            reasons[s["reason"]] += 1
    inacc = sum(reasons.values())
    if inacc:
        gaps.append(f"{inacc} source{'s' if inacc != 1 else ''} could not be retrieved at all and contribute nothing to the findings.")
    if stats.get("stopped") and "completed" not in stats["stopped"]:
        gaps.append(f"Searching stopped early because {stats['stopped']}.")
    if not sources:
        gaps.append("No sources were retrieved, so there are no findings.")

    coverage = [
        {"name": name, "searches": stats["searches"].get(name, 0), "failed": stats["search_failures"].get(name, 0),
         "returned": stats["by_provider"].get(name, 0), "selected": stats["selected_by_provider"].get(name, 0)}
        for name in sorted(set(stats["searches"]) | set(stats["search_failures"]))
    ]
    answered = ", ".join(p["name"] for p in coverage if p["searches"])
    dated = [s for s in sources if s.get("published") and s["findings"]]
    freshness = ""
    if an.get("episodes"):
        freshness = "Episode dates refer to catalog listings. A newly listed episode may cover older events."
    elif an.get("review_year"):
        freshness = f"Selected events from {an['review_year']} through {an['through']}. Coverage is not exhaustive."
    elif an["needs_current"]:
        cutoff = (now.date() - datetime.timedelta(days=7)).isoformat()
        if not any(cutoff <= s["published"] <= now.date().isoformat() for s in dated):
            freshness = "No cited passage has a confirmed publication date within the past week. Check the original dates before relying on these results."
        else:
            freshness = "This is a snapshot. Dates refer to publication, and events may have changed since then."
    limitations = [
        ("Citation checks cannot confirm that a source supports every interpretation. Open the linked passages to check important claims."
         if generated else "The evidence brief uses retrieved text and direct calculations."),
        "Labels show what U-R-E could confirm with automatic checks. They do not say whether a claim is true.",
        f"Search providers that answered: {answered}. Coverage depends on their indexes and is not exhaustive.",
        "Search previews and news headlines are discovery aids. Only retrieved passages and direct indicator records are evidence.",
        "Pages that disallow automated access, need a login, or sit behind a paywall are not retrieved. When a provider supplied an abstract, the abstract is used and the source is labelled Partially verified at best.",
        "Disagreement detection compares dates, figures and negation between sentences. It misses disagreements put in other words and can flag ones that are not real.",
        "Independence between sources is estimated from publisher, domain and text overlap.",
    ]

    if an.get("episodes"):
        limitations.append("Episode descriptions are supplied by publishers. They cannot independently confirm an event or the exact words spoken.")
    if an.get("discussion"):
        limitations.append("Public posts are individual reactions. They are excluded from agreement and disagreement checks.")
    counts = Counter(s["status"] for s in sources)
    return {
        "query": row["query"], "mode": row["mode"], "mode_label": cfg["label"],
        "generated_at": now.isoformat(timespec="seconds"),
        "scope": {
            "subject_area": an["discipline"], "intent": an["intent"], "compare": an["compare"],
            "needs_current": an["needs_current"], "freshness": freshness,
            "directions": [{"id": d["id"], "label": d["label"], "queries": d["queries"]} for d in directions],
            "rounds": stats.get("rounds", 0),
        },
        "writeup": writeup, "generated_summary": generated,
        "key_findings": key, "sections": sections, "perspectives": perspectives, "evidence": evidence,
        "single_source": single, "disagreements": disagreements, "gaps": gaps, "limitations": limitations,
        "status_counts": {k: counts.get(k, 0) for k in verify.STATUSES},
        "sources": sources, "findings": [_card(f) for f in findings],
        "method": {
            "coverage": coverage,
            "searches": stats.get("searches", {}), "failures": stats.get("search_failures", {}),
            "results": stats.get("results", 0), "unique": stats.get("unique", 0), "kept": stats.get("kept", 0),
            "fetch_attempts": stats.get("fetch_attempts", 0), "fetch_ok": stats.get("fetch_ok", 0),
            "doi_checks": stats.get("doi_checks", {}), "rounds": stats.get("rounds", 0),
            "elapsed": stats.get("elapsed", 0), "stopped": stats.get("stopped", ""), "model": stats.get("model"),
            "research_seconds": stats.get("research_seconds"), "writing_seconds": stats.get("writing_seconds"),
            "budget": cfg["budget"], "fetch_limit": cfg["fetch"],
        },
    }


# exports

def _ref_line(s):
    bits = []
    if s.get("authors"):
        bits.append(", ".join(s["authors"][:4]) + (" and others" if len(s["authors"]) > 4 else ""))
    if s.get("published"):
        bits.append(f"({s['published']})")
    elif s.get("year"):
        bits.append(f"({s['year']})")
    bits.append(s["title"].rstrip(".") + ".")
    if s.get("venue"):
        bits.append(s["venue"].rstrip(".") + ".")
    elif s.get("publisher"):
        bits.append(s["publisher"] + ".")
    return " ".join(bits)


def _data_lines(rep):
    for s in rep["sources"]:
        if s.get("observations"):
            values = ", ".join(f"{v['year']}: {v['value']}" for v in s["observations"])
            yield f"{s['title']} [{s['sid']}]. {values}"


def _coverage_lines(rep):
    for row in rep["method"].get("coverage", []):
        yield (f"{row['name']} returned {row['returned']} results. "
               f"Selected sources: {row['selected']}. Failed searches: {row['failed']}.")


def _article_blocks(rep):
    """Keep order, attribution and citations identical in all three download formats."""
    article = rep.get("writeup")
    if article:
        yield "h2", "Answer" if article["kind"] in ("data", "model") else "Evidence brief"
        yield "body", article["answer"]
        for section in article["sections"]:
            yield "h2", section["heading"]
            for paragraph in section["paragraphs"]:
                yield "body", paragraph
        yield "small", article["note"]
    elif rep.get("generated_summary"):
        old = rep["generated_summary"]
        yield "h2", "Summary"
        yield "body", old["text"]
    if rep["scope"].get("freshness"):
        yield "small", rep["scope"]["freshness"]
    if any(s.get("observations") for s in rep["sources"]):
        yield "h2", "Annual data"
        for line in _data_lines(rep):
            yield "body", line
    if rep["findings"]:
        yield "h2", "Supporting passages"
        for source in rep["sources"]:
            findings = [f for f in rep["findings"] if f["sid"] == source["sid"]]
            if not findings:
                continue
            yield "h3", f"{source['sid']}  {source['title']}"
            for f in findings:
                yield "body", f'"{f["text"]}" [{source["sid"]}] ({verify.STRENGTH_LABELS[f["strength"]]})'
            for line in source.get("context", []):
                yield "small", f'Context from {source["sid"]}  "{line}"'


def render_markdown(rep):
    L = [f"# {rep['query']}", "", f"{rep['mode_label']}, {rep['generated_at'][:10]}. {len(rep['sources'])} sources selected.", ""]
    for kind, line in _article_blocks(rep):
        L += [{"h2": "## ", "h3": "### "}.get(kind, "") + line, ""]
    L += ["## Possible disagreements", ""]
    if rep["disagreements"]:
        for d in rep["disagreements"]:
            L += [f"- {d['kind']}", f"  - \"{d['a']['text']}\" [{d['a']['sid']}]", f"  - \"{d['b']['text']}\" [{d['b']['sid']}]"]
    else:
        L.append("None were flagged by the automatic comparison. That does not prove there are none.")
    if rep["method"].get("coverage"):
        L += ["", "## Provider coverage", ""] + [f"- {line}" for line in _coverage_lines(rep)]
    L += ["", "## Gaps and limitations", ""] + [f"- {g}" for g in rep["gaps"]] + [f"- {x}" for x in rep["limitations"]]
    L += ["", "## Sources", ""]
    for s in rep["sources"]:
        L.append(f"**{s['sid']}** [{verify.LABELS[s['status']]}] {_ref_line(s)}")
        if s.get("doi"):
            L.append(f"  DOI: https://doi.org/{s['doi']}")
        if s.get("url"):
            L.append(f"  URL: {s['url']}")
        L.append(f"  Retrieved {s['retrieved_at'][:10]}. {s['reason']}")
        L.append("")
    return "\n".join(L).strip() + "\n"


def render_text(rep):
    lines = []
    for line in render_markdown(rep).splitlines():
        line = re.sub(r"^#{1,3}\s+", "", line).replace("**", "")
        if line.startswith("_Written") and line.endswith("._"):
            line = line[1:-1]
        lines.append(line)
    return "\n".join(lines) + "\n"


def pdf_available():
    try:
        import reportlab  # noqa: F401
        return True
    except ImportError:
        return False


def _safe(s):
    table = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2026": "...", "\u00a0": " "}
    for k, v in table.items():
        s = s.replace(k, v)
    return s.encode("cp1252", "replace").decode("cp1252")


def render_pdf(rep):
    if (rep.get("writeup") or {}).get("kind") in {"model", "timeline", "fact"}:
        from .pdf import render_article
        return render_article(rep, _ref_line)

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontName="Times-Roman", fontSize=11, leading=15, spaceAfter=6)
    small = ParagraphStyle("s", parent=body, fontName="Helvetica", fontSize=9, leading=12, textColor="#4B5563")
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontName="Helvetica-Bold", fontSize=18, leading=22)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=13, leading=16, spaceBefore=12)
    h3 = ParagraphStyle("h3", parent=ss["Heading3"], fontName="Helvetica-Bold", fontSize=11, leading=14, spaceBefore=8)

    def P(text, style=body):
        return Paragraph(escape(_safe(text)), style)

    story = [P(rep["query"], h1), P(f"{rep['mode_label']}, {rep['generated_at'][:10]}. {len(rep['sources'])} sources selected.", small)]
    for kind, line in _article_blocks(rep):
        story.append(P(line, {"h2": h2, "h3": h3, "small": small}.get(kind, body)))
    story.append(P("Possible disagreements", h2))
    if rep["disagreements"]:
        for d in rep["disagreements"]:
            story += [P(d["kind"], small), P(f"\"{d['a']['text']}\" [{d['a']['sid']}]"), P(f"\"{d['b']['text']}\" [{d['b']['sid']}]")]
    else:
        story.append(P("None were flagged by the automatic comparison. That does not prove there are none.", small))
    if rep["method"].get("coverage"):
        story.append(P("Provider coverage", h2))
        story.extend(P(line, small) for line in _coverage_lines(rep))
    story.append(P("Gaps and limitations", h2))
    for x in rep["gaps"] + rep["limitations"]:
        story.append(P(x))
    story.append(P("Sources", h2))
    for s in rep["sources"]:
        story.append(P(f"{s['sid']} [{verify.LABELS[s['status']]}] {_ref_line(s)}", body))
        link = (f"https://doi.org/{s['doi']}" if s.get("doi") else s.get("url") or "")
        story.append(P(f"{link}  Retrieved {s['retrieved_at'][:10]}. {s['reason']}", small))
        story.append(Spacer(1, 2))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                      title=_safe(rep["query"])[:120]).build(story)
    return buf.getvalue()
