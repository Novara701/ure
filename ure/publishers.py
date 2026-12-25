"""Topic-specific publisher feeds and searchable blog archives."""

import re

from . import textutil
from .net import ProviderError
from .providers import NewsFeed

# Use a small topical shortlist per question. Tags are internal routing hints,
# never evidence, and do not get appended to the reader's search.
TOPICS = {
    "tech": "technology tech ai openai chatgpt anthropic gemini nvidia software hardware apple iphone google android startup gadget microsoft tesla meta computing cybersecurity crypto",
    "ng": "nigeria nigerian lagos abuja naira cbn tinubu nollywood afrobeats",
    "africa": "africa african kenya ghana nairobi nigeria nigerian lagos abuja southafrica fintech",
    "finance": "economics economy finance market banking inflation business investing stocks oil bitcoin",
    "science": "science scientific research astronomy biology physics chemistry medicine health environment",
    "space": "space nasa spacex moon satellites astronomy artemis mars",
    "faith": "religion religious faith church christianity theology islam muslim bible catholic",
    "culture": "culture entertainment celebrity celebrities music fashion afrobeats nollywood hollywood film movies streaming album netflix",
    "sport": "sports sport football basketball tennis soccer cricket formula arsenal chelsea nba fifa nfl",
    "climate": "climate environment emissions warming carbon energy",
    "security": "cybersecurity malware breach ransomware phishing",
    "policy": "government law society rights election politics education migration",
}
TOPICS = {k: textutil.term_set(v) for k, v in TOPICS.items()}


# Only broad categories covered by the whole feed can stand in for a keyword.
CATEGORIES = {
    "tech": "tech technology", "ng": "nigeria nigerian", "africa": "africa african",
    "sport": "sport sports", "space": "space", "faith": "religion religious faith",
    "security": "cybersecurity", "finance": "finance business", "climate": "climate",
    "culture": "culture entertainment", "science": "science scientific",
}


class Publisher(NewsFeed):
    def __init__(self, name, role, url, tags, *, archive=False, blog=False):
        super().__init__(name, role, url)
        self.tags = set(tags.split())
        self.category = " ".join(CATEGORIES.get(tag, "") for tag in tags.split())
        self.archive = archive
        self.kind = "blog" if blog else "news"

    def search(self, fetcher, query, limit):
        named = re.search(r"\b(?:from|on|via) " + re.escape(self.name) + r"\b", query, re.I)
        if named:
            query = query[:named.start()] + " " + query[named.end():]
        # Some publications also support full archive search via WordPress.
        if self.archive and textutil.current_terms(query) - textutil.term_set(self.category):
            api = self.url.removesuffix("feed/") + "wp-json/wp/v2/posts"
            keywords = keywords_for(query)
            try:
                data = fetcher.get_json(api, {"search": keywords, "per_page": min(limit, 10),
                                            "_fields": "title,link,date_gmt,excerpt"}, ttl=600, attempts=1)
            except ProviderError:
                data = []
            rows = [{"url": item.get("link"), "title": (item.get("title") or {}).get("rendered"),
                     "description": (item.get("excerpt") or {}).get("rendered"), "publishedDate": item.get("date_gmt")}
                    for item in data if isinstance(item, dict)]
            result = self.parse(rows, limit)
        else:
            result = []
        if not result:
            result = super().search(fetcher, query, limit)
        for c in result:
            c.publisher = self.name
            if named:
                c.topics.append(self.name)
        return result


def keywords_for(query):
    terms = textutil.current_terms(query)
    return " ".join(w for w in textutil.tokens(query) if textutil.stem(w) in terms)[:200]


def publishers():
    return [
        Publisher("TechCrunch", "Startups, companies and technology.", "https://techcrunch.com/feed/", "tech", archive=True, blog=True),
        Publisher("The Verge", "Technology, devices and digital culture.", "https://www.theverge.com/rss/index.xml", "tech"),
        Publisher("Ars Technica", "Computing, engineering and science.", "https://feeds.arstechnica.com/arstechnica/index", "tech science"),
        Publisher("WIRED", "Technology and society.", "https://www.wired.com/feed/rss", "tech security"),
        Publisher("MIT Technology Review", "Research and emerging technologies.", "https://www.technologyreview.com/feed/", "tech science"),
        Publisher("KrebsOnSecurity", "Independent security reporting.", "https://krebsonsecurity.com/feed/", "security", blog=True),
        Publisher("Google Blog", "Google product announcements.", "https://blog.google/rss/", "google", blog=True),
        Publisher("TechCabal", "African technology and startups.", "https://techcabal.com/feed/", "africa tech", blog=True),
        Publisher("Nairametrics", "Nigerian markets, companies and policy.", "https://nairametrics.com/feed/", "ng finance"),
        Publisher("Premium Times", "Nigerian politics and public affairs.", "https://www.premiumtimesng.com/feed", "ng policy"),
        Publisher("Punch", "Nigerian current affairs and sports.", "https://punchng.com/feed/", "ng"),
        Publisher("BellaNaija", "Nigerian entertainment and lifestyle.", "https://www.bellanaija.com/feed/", "ng culture", blog=True),
        Publisher("CNBC", "Business, markets and economic news.", "https://www.cnbc.com/id/100003114/device/rss/rss.html", "finance"),
        Publisher("ESPN", "Sports results and reporting.", "https://www.espn.com/espn/rss/news", "sport"),
        Publisher("NASA", "Spaceflight, missions and Earth science.", "https://www.nasa.gov/feed/", "space"),
        Publisher("Science News", "Reporting on research discoveries.", "https://www.sciencenews.org/feed", "science"),
        Publisher("ScienceDaily", "University and research institution releases.", "https://www.sciencedaily.com/rss/top/science.xml", "science"),
        Publisher("Carbon Brief", "Climate science and energy policy.", "https://www.carbonbrief.org/feed/", "climate"),
        Publisher("Religion News Service", "Religion and public life.", "https://religionnews.com/feed/", "faith"),
        Publisher("Christianity Today", "Christian news and perspectives.", "https://www.christianitytoday.com/feed/", "faith"),
        Publisher("The Gospel Coalition", "Christian commentary and theology.", "https://www.thegospelcoalition.org/feed/", "faith", blog=True),
        Publisher("Variety", "Film, television and entertainment.", "https://variety.com/feed/", "culture"),
        Publisher("Rolling Stone", "Music news and artists.", "https://www.rollingstone.com/music/music-news/feed/", "culture"),
        Publisher("The Conversation", "Articles written by researchers.", "https://theconversation.com/global/articles.atom", "policy science"),
        Publisher("Global Voices", "Local perspectives on international events.", "https://globalvoices.org/feed/", "policy", blog=True),
        Publisher("The Atlantic", "Politics, culture and essays.", "https://www.theatlantic.com/feed/all/", "policy culture"),
    ]


def shortlist(providers, an):
    terms = set(an["terms"]) | textutil.term_set(an["discipline"])
    topics = {k for k, words in TOPICS.items() if terms & words}
    if "google" in terms:
        topics.add("google")
    if not an["needs_current"] and textutil.years_in(an["subject"]):
        return set()
    # Daily feeds are a poor match for timeless medical and academic questions.
    current = an["needs_current"] or an.get("discussion") or an.get("blogs")
    if not current and an["discipline"] in {"medicine", "history"}:
        return set()
    matches = []
    for p in providers:
        if not isinstance(p, Publisher):
            continue
        named = bool(re.search(r"\b" + re.escape(p.name) + r"\b", an["query"], re.I))
        if not named and not (topics & p.tags):
            continue
        if named:
            matches.append((10, p))
            continue
        if ("ng" in p.tags and "ng" not in topics) or ("africa" in p.tags and "africa" not in topics):
            continue
        if p.name == "TechCabal" and not topics & {"tech", "finance"}:
            continue
        if "ng" in p.tags and "culture" in p.tags and "culture" not in topics:
            continue
        score = 2 * len(topics & p.tags) + len(topics & p.tags & {"ng", "africa", "space", "security", "google"})
        matches.append((score, p))
    matches.sort(key=lambda row: -row[0])
    return {p.name for _, p in matches[:6 if current else 3]}
