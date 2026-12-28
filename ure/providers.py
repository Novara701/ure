"""Search providers. Each one turns a query into a list of Candidate records."""
import datetime
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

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

    # Search summaries help rank links. They are never evidence.
    snippet: str = ""
    post_text: str = ""  # public API post, never a search preview
    published: str = ""
    observations: list = field(default_factory=list)
    events: list = field(default_factory=list)  # (event date, text) from a dated calendar entry
    abstract_provider: str = ""
    title_confirmed: bool = False
    focus: str = ""
    focus_direction: str = ""

    def key(self):
        if self.doi:
            return "doi:" + self.doi.lower()
        if self.url:
            return "url:" + canonical_url(self.url)
        return "title:" + textutil.normalize_title(self.title)


def canonical_url(url):
    """Ignore referral parameters and page fragments, retaining resource identifiers."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid")]
    return parts.netloc.lower().removeprefix("www.") + (parts.path or "/") + "?" + urlencode(query)


def web_url(value):
    if not isinstance(value, str):
        return ""
    try:
        parts = urlsplit(value)
        if (parts.scheme in ("http", "https") and parts.hostname and parts.username is None
                and parts.port in (None, 80, 443) and "\\" not in parts.netloc):
            return value.strip()
    except ValueError:
        pass
    return ""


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
        if fetcher.s.openalex_key:
            params["api_key"] = fetcher.s.openalex_key
        data = fetcher.get_json(self.base, params, attempts=1)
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
                    provider=self.name, title=title, url=web_url(url), authors=authors, year=w.get("publication_year") or 0,
                    venue=src.get("display_name") or "", publisher=src.get("host_organization_name") or "", doi=doi,
                    oa_url=web_url(oa_url), abstract=_uninvert(w.get("abstract_inverted_index")), kind=w.get("type") or "",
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
            "select": "DOI,title,author,issued,container-title,type,URL,abstract,publisher,subject",
        }
        if fetcher.s.contact_email:
            params["mailto"] = fetcher.s.contact_email
        return self.parse(fetcher.get_json(self.base, params, attempts=1))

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
                    provider=self.name, title=textutil.clean_markup(title), url=web_url(it.get("URL")), authors=authors,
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
        return self.parse(fetcher.get_json(self.api, params, attempts=1))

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

    def references(self, fetcher, title, terms, limit, events=()):
        """Use a relevant article's bibliography as a second route to publisher pages."""
        from bs4 import BeautifulSoup

        data = fetcher.get_json(self.api, {"action": "parse", "page": title, "prop": "text",
                                "disableeditsection": "1", "format": "json", "formatversion": "2"}, attempts=1)
        raw = data.get("parse", {}).get("text", "")
        if not raw or len(raw) > 3_000_000:
            return []
        soup = BeautifulSoup(raw, "html.parser")
        rows = []
        event_terms = [textutil.term_set(entry) - terms for entry in events]
        for link in soup.select("cite a.external.text[href]"):
            url = web_url(link["href"])
            label = link.get_text(" ", strip=True).strip('"“”')
            if not url or len(label) < 12 or textutil.host_of(url) in {"web.archive.org", "doi.org"}:
                continue
            words = textutil.term_set(label)
            if event_terms:
                # Match a specific event, never a date alone, to a publisher's headline.
                matched = max((words & event for event in event_terms), key=len)
                if len(matched) < 3:
                    continue
            else:
                matched = words & terms
                if not matched:
                    continue
            rows.append((len(matched), label, url, sorted(matched)))
        rows.sort(key=lambda r: -r[0])
        seen, out = set(), []
        for _, label, url, matched in rows:
            host = textutil.registered_domain(url)
            if host in seen:
                continue
            seen.add(host)
            out.append(Candidate("Wikipedia references", label[:350], url, publisher=textutil.host_of(url),
                                 kind="web", topics=matched, found_by=["Wikipedia references"]))
            if len(out) >= limit:
                break
        return out

    def full_text(self, fetcher, title):
        params = {
            "action": "query", "format": "json", "formatversion": "2", "prop": "extracts", "explaintext": "1",
            "exsectionformat": "plain", "titles": title, "redirects": "1",
        }
        data = fetcher.get_json(self.api, params, attempts=1)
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


class WebSearch:
    """Common, evidence-free discovery records for search engines and news feeds."""
    kind = "web"
    max_queries = 4

    def parse(self, rows, limit):
        results, seen = [], set()
        for item in rows or []:
            if not isinstance(item, dict):
                continue
            url = web_url(item.get("url"))
            if not isinstance(item.get("title"), str):
                continue
            title = textutil.clean_markup(item["title"])
            preview = item.get("content") or item.get("description")
            if not title or not url or canonical_url(url) in seen:
                continue
            seen.add(canonical_url(url))
            date = item.get("publishedDate") or ""
            try:
                date = datetime.date.fromisoformat(str(date)[:10]).isoformat()
            except ValueError:
                date = ""
            results.append(Candidate(
                self.name, title[:600], url, publisher=textutil.host_of(url), kind=self.kind,
                snippet=textutil.clean_markup(preview)[:1200] if isinstance(preview, str) else "",
                published=date, year=int(date[:4]) if date else 0, found_by=[self.name],
            ))
            if len(results) >= limit:
                break
        return results


class InternetArchive(WebSearch):
    name = "Internet Archive"
    role = "Digitized books, historical documents and public records."
    base = "https://archive.org/advancedsearch.php"
    max_queries = 1
    kind = "book"

    def search(self, fetcher, query, limit):
        words = [w for w in textutil.tokens(query) if w not in textutil.STOP][:8]
        if not words:
            return []
        phrase = " AND ".join(f'"{w}"' for w in words)
        params = {"q": f"(title:({phrase}) OR subject:({phrase})) AND mediatype:texts",
                  "fl[]": ["title", "description", "identifier"], "rows": limit, "output": "json"}
        data = fetcher.get_json(self.base, params, attempts=1)
        rows = []
        for item in data.get("response", {}).get("docs", []):
            slug = item.get("identifier")
            if not isinstance(slug, str) or not slug or "/" in slug:
                continue
            rows.append({"title": item.get("title"), "url": "https://archive.org/details/" + quote(slug, safe=""),
                         "description": item.get("description")})
        return self.parse(rows, limit)


class StackExchange(WebSearch):
    name = "Stack Overflow"
    role = "Programming questions with accepted answers from Stack Overflow."
    base = "https://api.stackexchange.com/2.3/search/advanced"
    max_queries = 1

    def search(self, fetcher, query, limit):
        params = {"q": query, "site": "stackoverflow", "accepted": "true", "pagesize": limit,
                  "sort": "relevance", "order": "desc"}
        data = fetcher.get_json(self.base, params, ttl=3600, attempts=1)
        return self.parse([{"title": item.get("title"), "url": item.get("link")}
                           for item in data.get("items", []) if item.get("accepted_answer_id")], limit)


class Tavily(WebSearch):
    name = "Tavily"
    role = "General web search across publishers and specialist sites."
    base = "https://api.tavily.com/search"
    max_queries = 2

    def search(self, fetcher, query, limit):
        data = fetcher.get_json(self.base, ttl=900, attempts=1,
                                body={"query": query[:400], "max_results": min(limit, 20), "include_answer": False},
                                headers={"Authorization": "Bearer " + fetcher.s.tavily_key})
        return self.parse(data.get("results"), limit)


class Mwmbl(WebSearch):
    name = "Mwmbl"
    role = "Public websites from an independent web index."
    base = "https://api.mwmbl.org/api/v2/search/"

    def search(self, fetcher, query, limit):
        data = fetcher.get_json(self.base, {"q": query}, ttl=1800, attempts=1)
        return self.parse(data.get("results"), limit)


class SearXNG(WebSearch):
    name = "SearXNG"
    role = "Web results from the search engines enabled on the configured instance."

    def search(self, fetcher, query, limit):
        params = {"q": query, "format": "json", "language": "en"}
        data = fetcher.get_json(fetcher.s.searxng_url + "/search", params, ttl=900, attempts=1)
        if data.get("unresponsive_engines") and not data.get("results"):
            raise ProviderError("upstream engines unavailable")
        return self.parse(data.get("results"), limit)


class Brave(WebSearch):
    name = "Brave"
    role = "General web results from Brave Search."
    base = "https://api.search.brave.com/res/v1/web/search"
    max_queries = 2

    def search(self, fetcher, query, limit):
        params = {"q": query, "count": min(limit, 20), "search_lang": "en", "country": "ALL"}
        data = fetcher.get_json(self.base, params, ttl=900, attempts=1, interval=1,
                                headers={"X-Subscription-Token": fetcher.s.brave_key})
        return self.parse((data.get("web") or {}).get("results"), limit)


class GDELT(WebSearch):
    name = "GDELT"
    role = "Recent English-language reporting from international news outlets."
    base = "https://api.gdeltproject.org/api/v2/doc/doc"
    kind = "news"
    max_queries = 1

    def search(self, fetcher, query, limit):
        words = [w for w in textutil.tokens(query) if len(w) > 2 and w not in ("news", "latest", "today", "recent")]
        if not words:
            return []
        params = {"query": " ".join(words[:6]) + " sourcelang:english", "format": "json", "mode": "artlist",
                  "timespan": "7d", "maxrecords": max(10, limit), "sort": "datedesc"}
        data = fetcher.get_json(self.base, params, ttl=300, attempts=1, interval=5)
        # GDELT's seendate is a discovery timestamp, not the publication date.
        return self.parse(data.get("articles"), limit)


class NewsFeed(WebSearch):
    kind = "news"
    max_queries = 1

    def __init__(self, name, role, url, category=""):
        self.name, self.role, self.url, self.category = name, role, url, category

    def search(self, fetcher, query, limit):
        items = fetcher.get_feed(self.url)
        terms = textutil.current_terms(query) - textutil.term_set(self.category)
        rows = []
        for item in items:
            try:
                raw = item["pubDate"]
                stamp = (datetime.datetime.fromisoformat(raw) if raw[:4].isdigit()
                         else parsedate_to_datetime(raw))
                stamp = stamp.astimezone(datetime.timezone.utc)
                if stamp.date() > datetime.datetime.now(datetime.timezone.utc).date():
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
            title, desc = item["title"], textutil.clean_markup(item["description"])
            hits = len(terms & textutil.discovery_terms(title + " " + desc))
            if terms and not hits:
                continue
            rows.append((hits, stamp, {"title": title, "url": item["link"], "description": desc,
                                       "publishedDate": stamp.date().isoformat()}))
        rows.sort(key=lambda row: row[:2], reverse=True)
        results = self.parse([row[2] for row in rows], limit)
        for c in results:
            c.publisher = self.name
            c.topics = [self.category] if self.category else []
        return results


class Wikisource(WebSearch):
    name = "Wikisource"
    role = "Primary texts, including historical, religious and legal documents."
    kind = "primary"
    base = "https://en.wikisource.org/w/api.php"
    max_queries = 2

    def search(self, fetcher, query, limit):
        params = {"action": "query", "format": "json", "list": "search", "srsearch": query,
                  "srlimit": limit, "srnamespace": 0, "srprop": "snippet"}
        data = fetcher.get_json(self.base, params, attempts=1)
        rows = []
        for item in (data.get("query") or {}).get("search", []):
            title = item.get("title")
            if title:
                rows.append({"title": title, "url": "https://en.wikisource.org/wiki/" + quote(title.replace(" ", "_")),
                             "content": item.get("snippet")})
        return self.parse(rows, limit)

    def full_text(self, fetcher, title):
        params = {"action": "query", "format": "json", "formatversion": "2", "prop": "extracts",
                  "explaintext": 1, "exsectionformat": "plain", "titles": title, "redirects": 1}
        data = fetcher.get_json(self.base, params, attempts=1)
        for page in (data.get("query") or {}).get("pages", []):
            if page.get("extract"):
                return page["extract"][:60000]
        return ""


class EuropePMC:
    name = "Europe PMC"
    role = "Life science and medical research, including journal abstracts and preprints."
    base = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    max_queries = 2

    def search(self, fetcher, query, limit):
        data = fetcher.get_json(self.base, {"query": query, "format": "json", "resultType": "core", "pageSize": limit})
        return self.parse(data)

    def parse(self, data):
        out = []
        for item in ((data or {}).get("resultList") or {}).get("result", []):
            if not isinstance(item.get("title"), str):
                continue
            title = textutil.clean_markup(item["title"])
            if not title or not item.get("source") or not item.get("id"):
                continue
            doi = clean_doi(item.get("doi"))
            link = f"https://europepmc.org/article/{quote(item['source'], safe='')}/{quote(str(item['id']), safe='')}"
            pmc = item.get("pmcid") or ""
            year = str(item.get("pubYear") or "")
            out.append(Candidate(
                self.name, title, f"https://doi.org/{doi}" if doi else link, doi=doi,
                oa_url=f"https://pmc.ncbi.nlm.nih.gov/articles/{pmc}/" if pmc.startswith("PMC") else "",
                venue=((item.get("journalInfo") or {}).get("journal") or {}).get("title") or "",
                authors=[a.strip() for a in (item.get("authorString") or "").split(",") if a.strip()][:8],
                year=int(year) if year.isdigit() else 0, abstract=textutil.clean_markup(item.get("abstractText") or ""),
                kind="preprint" if item["source"] == "PPR" else "article", found_by=[self.name],
            ))
        return out


def provider_groups(providers):
    from .community import Community, DevCommunity
    from .creators import Podcasts, VideoLink
    from .publishers import Publisher
    beats = {
        "Nigeria and Africa": {"ng", "africa"},
        "Technology and online culture": {"tech", "ai", "apple", "google", "programming", "openai", "social", "security", "gaming"},
        "Science, health and climate": {"science", "health", "nature", "climate", "space"},
        "Business and finance": {"finance", "crypto", "investing"},
        "Sports": {"sport", "football", "arsenal", "liverpool", "cricket", "racing"},
        "Religion and ideas": {"religion", "faith", "islam", "catholic", "judaism", "philosophy", "history"},
        "Arts and entertainment": {"film", "culture", "music", "celebrity"},
    }
    groups = {name: [] for name in ("Web and reference", "Research and data", "Creators and video links",
                                   "Social and community", "News and public affairs", *beats)}
    for p in providers:
        if isinstance(p, (Podcasts, VideoLink)):
            group = "Creators and video links"
        elif isinstance(p, Community):
            group = "Social and community"
        elif isinstance(p, Publisher):
            group = next((label for label, tags in beats.items() if tags & p.tags), "News and public affairs")
        elif isinstance(p, DevCommunity):
            group = "Technology and online culture"
        elif isinstance(p, (NewsFeed, GDELT)):
            group = "News and public affairs"
        elif isinstance(p, (OpenAlex, Crossref, EuropePMC)) or p.name == "World Bank":
            group = "Research and data"
        else:
            group = "Web and reference"
        groups[group].append(p)
    return {name: sorted(items, key=lambda p: p.name.casefold()) for name, items in groups.items() if items}


def default_providers(settings):
    from . import community, publishers
    from .creators import Podcasts, VideoLink
    from .indicators import WorldBank
    from .year_review import OnThisDay

    items = [
        Mwmbl(), OpenAlex(), Crossref(), Wikipedia(), EuropePMC(), Wikisource(), WorldBank(), GDELT(),
        NewsFeed("BBC News", "World, sports and business headlines from BBC feeds.", "https://feeds.bbci.co.uk/news/world/rss.xml"),
        OnThisDay(), InternetArchive(), StackExchange(),
        NewsFeed("The Guardian", "World news and international affairs.", "https://www.theguardian.com/world/rss"),
        NewsFeed("UN News", "United Nations reporting on international affairs and humanitarian issues.", "https://news.un.org/feed/subscribe/en/news/all/rss.xml"),
        NewsFeed("France 24", "International news from France 24.", "https://www.france24.com/en/rss"),
        NewsFeed("Al Jazeera", "International headlines from Al Jazeera.", "https://www.aljazeera.com/xml/rss/all.xml"),
    ]
    items.extend([Podcasts(), VideoLink("TikTok"), VideoLink("YouTube")])
    items.extend(community.providers(settings))
    items.extend(publishers.publishers())
    if settings.tavily_key:
        items.append(Tavily())
    if settings.brave_key:
        items.append(Brave())
    if settings.searxng_url:
        items.append(SearXNG())
    disabled = {d.lower() for d in settings.disabled_providers}
    return [p for p in items if p.name.lower() not in disabled]
