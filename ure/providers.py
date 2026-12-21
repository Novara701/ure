"""Search providers. Each one turns a query into a list of Candidate records."""
from dataclasses import dataclass, field
from urllib.parse import quote

from . import textutil
from .net import ProviderError


@dataclass
class Candidate:
    provider: str
    title: str
    url: str = ""
    authors: list = field(default_factory=list)
    year: int = 0
    venue: str = ""
    publisher: str = ""
    doi: str = ""
    oa_url: str = ""
    abstract: str = ""
    text_origin: str = "abstract"  # "abstract" from a record, "extract" for encyclopedia text
    kind: str = ""
    topics: list = field(default_factory=list)
    cited_by: int = 0
    found_by: list = field(default_factory=list)
    directions: set = field(default_factory=set)

    def key(self):
        if self.doi:
            return "doi:" + self.doi.lower()
        if self.provider == "Wikipedia":
            return "wiki:" + self.title.lower()
        return "title:" + textutil.normalize_title(self.title)


def clean_doi(value):
    if not value:
        return ""
    v = value.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if v.lower().startswith(prefix):
            v = v[len(prefix):]
    return v.strip()


def _uninvert(index):
    if not index:
        return ""
    slots = {}
    for word, positions in index.items():
        for pos in positions:
            slots[pos] = word
    return " ".join(slots[i] for i in sorted(slots))


class OpenAlex:
    name = "OpenAlex"
    role = "Scholarly publications and their metadata."
    base = "https://api.openalex.org/works"
    select = (
        "id,doi,title,display_name,publication_year,type,cited_by_count,authorships,primary_location,"
        "best_oa_location,open_access,abstract_inverted_index,topics,language"
    )

    def search(self, fetcher, query, limit):
        params = {"search": query, "per-page": limit, "select": self.select}
        if fetcher.s.contact_email:
            params["mailto"] = fetcher.s.contact_email
        data = fetcher.get_json(self.base, params)
        return self.parse(data)

    def parse(self, data):
        out = []
        for w in (data or {}).get("results", []):
            title = (w.get("display_name") or w.get("title") or "").strip()
            if not title:
                continue
            doi = clean_doi(w.get("doi"))
            loc = w.get("primary_location") or {}
            best = w.get("best_oa_location") or {}
            src = loc.get("source") or {}
            authors = []
            for a in (w.get("authorships") or [])[:8]:
                name = ((a or {}).get("author") or {}).get("display_name")
                if name:
                    authors.append(name)
            oa_url = best.get("pdf_url") or best.get("landing_page_url") or (w.get("open_access") or {}).get("oa_url") or ""
            url = loc.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else (w.get("id") or ""))
            out.append(
                Candidate(
                    provider=self.name, title=title, url=url, authors=authors, year=w.get("publication_year") or 0,
                    venue=src.get("display_name") or "", publisher=src.get("host_organization_name") or "", doi=doi,
                    oa_url=oa_url, abstract=_uninvert(w.get("abstract_inverted_index")), kind=w.get("type") or "",
                    topics=[t.get("display_name") for t in (w.get("topics") or []) if t.get("display_name")][:4],
                    cited_by=w.get("cited_by_count") or 0, found_by=[self.name],
                )
            )
        return out


class Crossref:
    name = "Crossref"
    role = "Publication records and DOIs."
    base = "https://api.crossref.org/works"

    def search(self, fetcher, query, limit):
        params = {
            "query": query, "rows": limit,
            "select": "DOI,title,author,issued,container-title,type,URL,abstract,publisher,subject,language",
        }
        if fetcher.s.contact_email:
            params["mailto"] = fetcher.s.contact_email
        return self.parse(fetcher.get_json(self.base, params))

    def parse(self, data):
        out = []
        for it in ((data or {}).get("message") or {}).get("items", []):
            titles = it.get("title") or []
            title = (titles[0] if titles else "").strip()
            if not title:
                continue
            authors = []
            for a in (it.get("author") or [])[:8]:
                name = " ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name") or ""
                if name:
                    authors.append(name)
            parts = ((it.get("issued") or {}).get("date-parts") or [[None]])[0]
            year = parts[0] if parts and parts[0] else 0
            container = it.get("container-title") or []
            out.append(
                Candidate(
                    provider=self.name, title=textutil.clean_markup(title), url=it.get("URL") or "", authors=authors,
                    year=year, venue=container[0] if container else "", publisher=it.get("publisher") or "",
                    doi=clean_doi(it.get("DOI")), abstract=textutil.clean_markup(it.get("abstract") or ""),
                    kind=it.get("type") or "", topics=(it.get("subject") or [])[:4], found_by=[self.name],
                )
            )
        return out


class Wikipedia:
    name = "Wikipedia"
    role = "A first look at an unfamiliar subject."
    api = "https://en.wikipedia.org/w/api.php"

    def search(self, fetcher, query, limit):
        params = {
            "action": "query", "format": "json", "formatversion": "2", "generator": "search", "gsrsearch": query,
            "gsrlimit": min(limit, 10), "prop": "extracts|info", "exintro": "1", "explaintext": "1", "exlimit": "max",
            "inprop": "url", "redirects": "1",
        }
        return self.parse(fetcher.get_json(self.api, params))

    def parse(self, data):
        pages = ((data or {}).get("query") or {}).get("pages") or []
        pages = sorted(pages, key=lambda p: p.get("index", 0))
        out = []
        for p in pages:
            extract = (p.get("extract") or "").strip()
            title = (p.get("title") or "").strip()
            if not title or not extract or "may refer to" in extract[:200]:
                continue
            out.append(
                Candidate(
                    provider=self.name, title=title, url=p.get("fullurl") or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}",
                    publisher="Wikimedia Foundation", abstract=extract, text_origin="extract", kind="encyclopedia",
                    found_by=[self.name],
                )
            )
        return out

    def full_text(self, fetcher, title):
        params = {
            "action": "query", "format": "json", "formatversion": "2", "prop": "extracts", "explaintext": "1",
            "exsectionformat": "plain", "titles": title, "redirects": "1",
        }
        data = fetcher.get_json(self.api, params)
        pages = ((data or {}).get("query") or {}).get("pages") or []
        for p in pages:
            if p.get("extract"):
                return p["extract"][:60000]
        return ""


def crossref_lookup(fetcher, doi):
    """Return the Crossref record for a DOI, or None when Crossref says it does not exist."""
    url = "https://api.crossref.org/works/" + quote(doi, safe="/")
    params = {"mailto": fetcher.s.contact_email} if fetcher.s.contact_email else None
    try:
        data = fetcher.get_json(url, params)
    except ProviderError as e:
        if e.status == 404:
            return None
        raise
    return (data or {}).get("message") or None


def default_providers(settings):
    items = [OpenAlex(), Crossref(), Wikipedia()]
    return [p for p in items if p.name.lower() not in {d.lower() for d in settings.disabled_providers}]
