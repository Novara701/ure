"""Select report evidence and give readers a useful result even without a hosted writer."""
import re
from collections import defaultdict

import requests

from . import textutil
from .llm import DEPTH, parse_article


def surrounding_text(text, found):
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
                    if len(extra) == 2:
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


def _fallback(an, sources, findings, reason):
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

    if not findings or reason == "insufficient":
        article.update(kind="insufficient", answer="The available evidence does not establish an answer to this question.",
                       note="Try narrowing the question, specifying a time period or searching another direction.")
        return article

    # A short, transparent reading guide when no model is available. Keep original wording in the evidence panel.
    available = {f["sid"] for f in findings}
    origins = {s["origin"] for s in sources if s["sid"] in available}
    disputed = [f for f in findings if f["strength"] == "disputed"]
    strong = [f for f in findings if f["strength"] == "strong"]
    if disputed:
        ids = list(dict.fromkeys(f["sid"] for f in disputed))[:3]
        article["answer"] = "The sources contain a possible disagreement. Compare the original statements before drawing a conclusion " + " ".join(f"[{sid}]" for sid in ids) + "."
    elif strong:
        refs = " ".join(f"[{sid}]" for sid in strong[0]["sources"][:3])
        article["answer"] = f"Independent sources report overlapping findings {refs}. Their original wording is available below."
    elif len(origins) == 1:
        article["answer"] = f"Only one independent source supplied relevant text [{findings[0]['sid']}]. The result needs corroboration."
    else:
        article["answer"] = "The retrieved sources cover the question, but the automatic checks found no clear agreement between independent sources."
    return article


def compose(writer, an, mode, sources, findings, log, previous=None):
    if writer.enabled:
        reason = "A cited write-up could not be produced. The source passages remain available."
        records = records_for(sources, findings, mode)
        if records:
            prior = (previous or {}).get("writeup") or {}
            if (prior.get("kind") == "model" and prior.get("model") == writer.label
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
                    return _fallback(an, sources, findings, "insufficient")
                if result:
                    return dict(result, kind="model", model=writer.label,
                                note="Open a citation to check how the source supports the interpretation.")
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
    return _fallback(an, sources, findings, reason)
