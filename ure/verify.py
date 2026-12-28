"""Verification labels and the rules behind them. Every label is decided from things the pipeline
actually did: whether the original was retrieved, whether Crossref knows the DOI, whether a passage
that answers the question was found in the retrieved text."""
from . import textutil

STATUSES = ["verified", "partial", "unverified", "inaccessible", "conflicting"]
LABELS = {
    "verified": "Verified",
    "partial": "Partially verified",
    "unverified": "Unverified",
    "inaccessible": "Inaccessible",
    "conflicting": "Conflicting",
}
DEFINITIONS = {
    "verified": "The source and the content it was cited for were both checked.",
    "partial": "The source exists, but some details could not be confirmed.",
    "unverified": "There is not enough evidence to confirm it is genuine or relevant.",
    "inaccessible": "The original could not be retrieved, so nothing was checked.",
    "conflicting": "Other evidence contradicts what this source says.",
}
STRENGTH_LABELS = {
    "strong": "Strongly supported",
    "limited": "Limited evidence",
    "emerging": "Recent evidence",
    "disputed": "Disputed",
}

_TYPE_MAP = {
    "episode": "Episode description", "video": "Video listing",
    "blog": "Blog article", "social": "Public post",
    "article": "Academic publication", "journal-article": "Academic publication",
    "proceedings-article": "Conference paper", "book": "Book", "book-chapter": "Book chapter",
    "monograph": "Book", "edited-book": "Book", "reference-book": "Book", "preprint": "Preprint",
    "posted-content": "Preprint", "dissertation": "Thesis", "report": "Institutional report",
    "report-series": "Institutional report", "dataset": "Dataset", "review": "Academic publication",
    "encyclopedia": "Encyclopedia", "reference": "Event archive", "web": "Web page", "news": "News article", "primary": "Primary text",
}


def classify(cand):
    kind = (cand.kind or "").lower()
    if kind == "social":
        return _TYPE_MAP[kind]
    if cand.provider == "Wikipedia":
        return "Encyclopedia"
    host = textutil.host_of(cand.oa_url or cand.url)
    if host.endswith(".gov") or ".gov." in host or host.endswith(".int"):
        return "Government or intergovernmental publication"
    return _TYPE_MAP.get(kind, "Other publication")


def origin_key(cand):
    """Two sources with the same origin key are treated as one origin when counting independent support."""
    if cand.provider == "Wikipedia":
        return "wikipedia"
    if cand.doi and "/" in cand.doi:
        return "doi:" + cand.doi.split("/", 1)[0] + ":" + (cand.publisher or "").lower()
    return "site:" + textutil.registered_domain(cand.url or cand.oa_url or cand.title)


def decide(original_ok, provider_text_ok, doi_check, supported, provider, reason, encyclopedia=False):
    """Return (status, explanation) before any cross-source comparison."""
    if not original_ok and not provider_text_ok:
        why = reason or "no reason was recorded"
        return "inaccessible", f"The original could not be retrieved ({why}) and the provider supplied no text."
    if not supported:
        return "unverified", "The retrieved text does not contain a passage that answers the question closely enough to cite."
    if encyclopedia and original_ok:
        return "verified", "The article text was retrieved from Wikipedia and the cited passages appear in it."
    if doi_check == "mismatch":
        return "partial", "The text was retrieved, but the DOI record at Crossref describes a different title."
    if original_ok and doi_check == "confirmed":
        return "verified", "The original was retrieved, the cited passages appear in it, and Crossref confirms the DOI."
    if original_ok and doi_check == "n/a":
        return "verified", "The original was retrieved and the cited passages appear in it."
    if original_ok:
        why = "the DOI is not registered at Crossref" if doi_check == "not_found" else "Crossref could not be reached to confirm the DOI"
        return "partial", f"The original was retrieved and the cited passages appear in it, but {why}."
    why = reason or "no reason was recorded"
    return "partial", f"Only the abstract supplied by {provider} was available. The publisher's page could not be retrieved ({why})."
