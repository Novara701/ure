"""Small, dependency-light text helpers used across the pipeline."""
import html as htmllib
import io
import re
from urllib.parse import urlparse

STOP = frozenset(
    """a about above after again against all also am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has have having he
    her here hers him his how i if in into is it its just me more most my no nor not now of off on once only or
    other our out over own same she should so some such than that the their theirs them then there these they this
    those through to too under until up very was we were what when where which while who whom why will with would
    you your yours""".split()
)
FILLER = frozenset(
    """please investigate examine research explain describe discuss analyze analyse tell find look give show
    information about regarding""".split()
)

_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)?", re.U)
_ABBR = {
    "dr", "mr", "mrs", "ms", "prof", "sr", "jr", "st", "vs", "etc", "e.g", "i.e", "fig", "no", "vol", "al",
    "inc", "ltd", "co", "u.s", "u.k", "approx", "ca", "fl", "diod", "cf", "pp", "ed", "eds",
}
_YEAR = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})\b")
_NUMBER = re.compile(r"\b\d[\d,]*(?:\.\d+)?%?")
NEGATIONS = {"not", "no", "never", "none", "neither", "nor", "cannot", "without", "fails", "failed", "denied", "denies"}


def tokens(text):
    text = re.sub(r"\bS\s*&\s*P\s*500\b", "SP500", text or "", flags=re.I)
    return [w.lower().replace("\u2019", "'") for w in _WORD.findall(text or "")]


_SPELLINGS = {
    british + suffix: american + suffix
    for british, american in (("colour", "color"), ("behaviour", "behavior"), ("favour", "favor"),
                              ("neighbour", "neighbor"), ("centre", "center"), ("theatre", "theater"),
                              ("organisation", "organization"), ("defence", "defense"), ("labour", "labor"))
    for suffix in ("", "s", "ed", "ing", "al")
}


def alternate_spelling(text):
    return " ".join(_SPELLINGS.get(w, w) for w in text.split())


def stem(w):
    w = w.removesuffix("'s")
    w = _SPELLINGS.get(w, w)
    if w in {"news", "tennis", "economics", "series", "physics", "analysis", "business", "christmas", "crisis"}:
        return w
    if w in {"crises", "analyses"}:
        return {"crises": "crisis", "analyses": "analysis"}[w]
    if w.endswith(("ized", "izing", "izes", "ised", "ising", "ises")) and len(w) >= 5:
        return w[:-3] + "e" if w.endswith("ing") else w[:-1]
    if len(w) > 5 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 5 and w.endswith("ing"):
        base = w[:-3]
        if len(base) > 3 and base[-1] == base[-2] and base[-1] in "bdgmnprt":
            return base[:-1]
        return base
    if len(w) > 4 and w.endswith("ed"):
        return w[:-2]
    if len(w) > 4 and w.endswith("es") and w[-3] in "sxz":
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def content_terms(text):
    out = []
    for w in tokens(text):
        if w in STOP or w in FILLER:
            continue
        if w.isdigit() and len(w) != 4:
            continue
        if len(w) < 2:
            continue
        out.append(stem(w))
    return out


TIME_TERMS = frozenset(content_terms("recent latest today news current currently tonight yesterday headlines live updates breaking"))


def current_terms(text):
    """Keep the subject of a news request without requiring relative time phrases."""
    subject = re.sub(r"\b(?:this (?:week|month|year|season)|as of)\b", " ", text, flags=re.I)
    terms = set(content_terms(subject))
    if terms & {"news", "headline"}:
        terms -= {"top", "biggest", "major"}
    return terms - TIME_TERMS


def term_set(text):
    return set(content_terms(text))


def discovery_terms(text):
    """Match common variants in news indexes without rewriting quoted material."""
    terms = term_set(text)
    for group in ({"nigeria", "nigerian"}, {"africa", "african"}, {"tech", "technology"},
                  {"economy", "economic"}, {"soccer", "football"}):
        if group & terms:
            terms.update(group)
    if terms & {"fintech", "cybersecurity", "startup", "software", "smartphone", "semiconductor"}:
        terms.update(("tech", "technology"))
    return terms


def split_sentences(text):
    text = re.sub(r"\s+", " ", text or "").strip()
    out, start = [], 0
    for m in re.finditer(r"[.!?][\"'\u201d\u2019)\]]*\s+(?=[\"'\u201c\u2018(\[]?[A-Z0-9])", text):
        end = m.end()
        chunk = text[start:end].strip()
        last = chunk.rstrip(".!?\"'\u201d\u2019)] ").rsplit(" ", 1)[-1].lower().strip("(.")
        if last in _ABBR or re.fullmatch(r"[a-z]", last or "x"):
            continue
        out.append(chunk)
        start = end
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out


def years_in(text):
    return set(_YEAR.findall(text or ""))


def figures_in(text):
    found = set()
    for raw in _NUMBER.findall(text or ""):
        if re.fullmatch(r"(1[0-9]{3}|20[0-9]{2})", raw):
            continue
        found.add(raw.replace(",", ""))
    return found


def has_negation(text):
    for t in tokens(text):
        if t in NEGATIONS or t.endswith("n't"):
            return True
    return False


def shingles(text, n=5):
    toks = tokens(text)
    if len(toks) < n:
        return {" ".join(toks)} if toks else set()
    return {" ".join(toks[i:i + n]) for i in range(len(toks) - n + 1)}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def normalize_title(title):
    return " ".join(sorted(term_set(title)))


def title_similarity(a, b):
    return jaccard(term_set(a), term_set(b))


def clean_markup(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = htmllib.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"^(abstract|summary)[:.\s]+", "", text, flags=re.I)


def host_of(url):
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def registered_domain(url_or_host):
    host = host_of(url_or_host) if "/" in url_or_host else url_or_host.lower()
    host = host[4:] if host.startswith("www.") else host
    parts = host.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in {"co", "com", "org", "gov", "ac", "edu", "net"}:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def html_to_paragraphs(raw, metadata=None):
    """Return (title, paragraphs) from HTML bytes or text."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(raw, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if metadata is not None:
        for selector in ('meta[property="article:published_time"]', 'meta[itemprop="datePublished"]',
                         'meta[name="datePublished"]', 'time[itemprop="datePublished"]'):
            tag = soup.select_one(selector)
            if tag:
                metadata["published"] = tag.get("content") or tag.get("datetime") or ""
                if metadata["published"]:
                    break
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "iframe", "button"]):
        tag.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    # A WordPress post can be wrapped in a list item with the navigation,
    # byline, summary and share buttons. Keep the article paragraphs alone.
    bodies = soup.select('.wp-block-post-content, [itemprop="articleBody"], .entry-content')
    if len(bodies) == 1 and len(bodies[0].find_all("p", limit=2)) == 2:
        root = bodies[0]
    # Some publishers add a screen-reader announcement to external links.
    for label in root.select("a span"):
        if label.get_text(strip=True).lower() in {", external", ", external link"}:
            label.decompose()
    seen, paras = set(), []
    for el in root.find_all(["p", "li", "blockquote"]):
        if el.name != "p" and el.find("p"):
            continue
        if el.name == "li" and el.find("a") and len(el.find("a").get_text(strip=True)) > len(el.get_text(strip=True)) * .55:
            continue
        txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        txt = re.sub(r" +([,.!?;)])", r"\1", txt).replace("( ", "(")
        if re.search(r"^(?:sign (?:up|in) |subscribe |accept (?:all )?cookies|get .{1,60} sent straight to )", txt, re.I):
            continue
        if len(txt) >= 50 and txt not in seen:
            seen.add(txt)
            paras.append(txt)
    return title, paras


def pdf_to_text(raw, max_pages=12):
    """Return text from PDF bytes, or raise RuntimeError with a plain reason."""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError("PDF reading is not installed on this server")
    try:
        reader = PdfReader(io.BytesIO(raw))
        chunks = []
        for page in reader.pages[:max_pages]:
            chunks.append(page.extract_text() or "")
    except Exception:
        raise RuntimeError("the PDF could not be read")
    text = "\n".join(chunks)
    text = re.sub(r"-\n(?=[a-z])", "", text)
    text = re.sub(r"\n{2,}", "\u0000", text)
    text = re.sub(r"\s*\n\s*", " ", text)
    text = text.replace("\u0000", "\n")
    return text


def readable_ratio(s):
    if not s:
        return 0.0
    letters = sum(1 for c in s if c.isalpha() or c == " ")
    return letters / len(s)
