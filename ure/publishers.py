"""Topic-specific publisher feeds and searchable blog archives."""

import re
from urllib.parse import urljoin

from . import textutil
from .net import ProviderError
from .providers import NewsFeed

# Use a small topical shortlist per question. Tags are internal routing hints,
# never evidence, and do not get appended to the reader's search.
TOPICS = {
    "tech": "technology tech ai openai chatgpt anthropic gemini nvidia software hardware apple iphone google android startup gadget microsoft tesla meta computing cybersecurity crypto",
    "ng": "nigeria nigerian lagos abuja naira cbn tinubu nollywood afrobeats davido wizkid",
    "africa": "africa african kenya ghana nairobi nigeria nigerian lagos abuja southafrica fintech",
    "finance": "economics economy finance market banking inflation business investing stocks oil bitcoin",
    "science": "science scientific research astronomy biology physics chemistry medicine health environment",
    "space": "space nasa spacex moon satellites astronomy artemis mars",
    "faith": "religion religious faith church christianity theology islam muslim bible catholic",
    "culture": "culture entertainment celebrity celebrities music fashion afrobeats nollywood hollywood film movies streaming album netflix",
    "sport": "sports sport football basketball tennis soccer cricket formula arsenal chelsea nba fifa nfl",
    "climate": "climate environment emissions warming carbon energy",
    "security": "cybersecurity malware breach ransomware phishing",
    "world": "world international global diplomacy geopolitics foreign peace treaty",
    "conflict": "conflict war military ceasefire invasion peace nato attack ukraine israel iran gaza sudan",
    "investigations": "investigations corruption fraud misinformation disinformation accountability",
    "asia": "asia asian china chinese japan japanese taiwan beijing tokyo korea india",
    "mideast": "gaza lebanon israel palestine iran syria saudi qatar yemen",
    "india": "india indian modi delhi mumbai bollywood",
    "social": "tiktok social influencers creators vloggers youtube streamers instagram viral twitch reels shorts dylan newsdaddy",
    "gaming": "gaming games playstation xbox nintendo esports gta minecraft steam",
    "programming": "programming software developers python coding javascript linux rust github browser database",
    "ai": "ai chatgpt openai anthropic gemini claude llm deepseek generative chatbot gpt",
    "apple": "apple iphone ipad macbook macos ios",
    "openai": "openai chatgpt gpt sora",
    "maths": "maths mathematics geometry number algebra mathematician",
    "health": "health medical medicine hospitals vaccine disease drugs therapy publichealth cancer",
    "nature": "nature forests wildlife biodiversity rainforest conservation animals",
    "history": "history archaeology ancient medieval civilizations",
    "philosophy": "philosophy philosophers ethics psychology consciousness",
    "books": "books literature literary poetry reading author",
    "investing": "investing savings portfolio stocks retirement funds investor investing",
    "crypto": "cryptocurrency crypto bitcoin ethereum blockchain stablecoin",
    "football": "football soccer premier uefa fifa afcon epl arsenal liverpool chelsea",
    "arsenal": "arsenal arteta gunners",
    "liverpool": "liverpool anfield",
    "cricket": "cricket ipl ashes bcci",
    "racing": "motorsport racing f1 ferrari verstappen formula",
    "music": "music singer songs album concert afrobeats wizkid davido burna grammy rapper",
    "film": "film movies cinema television actor oscar netflix hollywood nollywood",
    "celebrity": "celebrity celebrities rapper gossip viral hollywood",
    "islam": "islam islamic muslim quran ramadan hajj",
    "catholic": "catholic vatican pope papal",
    "judaism": "jewish judaism synagogue rabbi torah",
    "policy": "government law society rights election politics education migration",
}
TOPICS = {k: textutil.term_set(v) for k, v in TOPICS.items()}


# Only broad categories covered by the whole feed can stand in for a keyword.
CATEGORIES = {
    "world": "world international", "gaming": "gaming", "music": "music", "film": "film",
    "health": "health", "football": "football soccer", "cricket": "cricket", "arsenal": "arsenal",
    "liverpool": "liverpool", "investing": "investing", "crypto": "crypto cryptocurrency",
    "ai": "ai", "islam": "islam islamic muslim", "catholic": "catholic", "judaism": "jewish",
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
        focus = textutil.current_terms(query) - textutil.term_set(self.category)
        if self.archive and focus:
            api = urljoin(self.url, "/wp-json/wp/v2/posts")
            keywords = " ".join(w for w in keywords_for(query).split() if textutil.stem(w) in focus)[:160]
            try:
                data = fetcher.get_json(api, {"search": keywords, "per_page": min(limit, 10),
                                            "_fields": "title,link,date_gmt,excerpt"}, ttl=600, attempts=1)
            except ProviderError:
                data = []
            rows = [{"url": item.get("link"), "title": (item.get("title") or {}).get("rendered"),
                     "description": (item.get("excerpt") or {}).get("rendered"), "publishedDate": item.get("date_gmt")}
                    for item in data if isinstance(item, dict)]
            result = [c for c in self.parse(rows, limit)
                      if focus & textutil.discovery_terms(c.title + " " + c.snippet)]
        else:
            result = []
        if not result:
            result = super().search(fetcher, query, limit)
        for c in result:
            c.publisher = self.name
            if not c.topics and self.category:
                c.topics = [self.category]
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
        Publisher("Nairametrics", "Nigerian markets, companies and policy.", "https://nairametrics.com/feed/", "ng finance", archive=True),
        Publisher("Premium Times", "Nigerian politics and public affairs.", "https://www.premiumtimesng.com/feed", "ng policy", archive=True),
        Publisher("Punch", "Nigerian current affairs and sports.", "https://punchng.com/feed/", "ng"),
        Publisher("BellaNaija", "Nigerian entertainment and lifestyle.", "https://www.bellanaija.com/feed/", "ng culture", blog=True, archive=True),
        Publisher("CNBC", "Business, markets and economic news.", "https://www.cnbc.com/id/100003114/device/rss/rss.html", "finance"),
        Publisher("ESPN", "Sports results and reporting.", "https://www.espn.com/espn/rss/news", "sport"),
        Publisher("NASA", "Spaceflight, missions and Earth science.", "https://www.nasa.gov/feed/", "space", archive=True),
        Publisher("Science News", "Reporting on research discoveries.", "https://www.sciencenews.org/feed", "science"),
        Publisher("ScienceDaily", "University and research institution releases.", "https://www.sciencedaily.com/rss/top/science.xml", "science"),
        Publisher("Carbon Brief", "Climate science and energy policy.", "https://www.carbonbrief.org/feed/", "climate"),
        Publisher("Religion News Service", "Religion and public life.", "https://religionnews.com/feed/", "faith"),
        Publisher("Christianity Today", "Christian news and perspectives.", "https://www.christianitytoday.com/feed/", "faith"),
        Publisher("The Gospel Coalition", "Christian commentary and theology.", "https://www.thegospelcoalition.org/feed/", "faith", blog=True),
        Publisher("Variety", "Film, television and entertainment.", "https://variety.com/feed/", "culture"),
        Publisher("Rolling Stone", "Music news and artists.", "https://www.rollingstone.com/music/music-news/feed/", "culture", archive=True),
        Publisher("The Conversation", "Articles written by researchers.", "https://theconversation.com/global/articles.atom", "policy science"),
        Publisher("Global Voices", "Local perspectives on international events.", "https://globalvoices.org/feed/", "policy", blog=True),
        Publisher("The Atlantic", "Politics, culture and essays.", "https://www.theatlantic.com/feed/all/", "policy culture"),
        Publisher("Linda Ikeji's Blog", "Nigerian celebrity news and commentary.", "https://www.lindaikejisblog.com/feed", "ng culture", blog=True),
        Publisher("YabaLeftOnline", "Nigerian entertainment and pop culture.", "https://www.yabaleftonline.ng/feed/", "ng culture", blog=True, archive=True),
        Publisher("Gistlover", "Nigerian celebrity and entertainment commentary.", "https://www.gistlover.com/feed/", "ng culture", blog=True, archive=True),
        Publisher("NotJustOk", "Afrobeats and African music.", "https://notjustok.com/feed/", "ng music", blog=True, archive=True),
        Publisher("SaharaReporters", "Investigative news and politics in Nigeria.", "https://saharareporters.com/rss.xml", "ng policy"),
        Publisher("Vanguard", "Nigerian current affairs, business and sports.", "https://www.vanguardngr.com/feed/", "ng"),
        Publisher("Channels Television", "Nigerian news and politics.", "https://www.channelstv.com/feed/", "ng policy", archive=True),
        Publisher("BusinessDay", "The Nigerian economy and business.", "https://businessday.ng/feed/", "ng finance"),
        Publisher("TechNext", "African technology and startups.", "https://technext24.com/feed/", "africa tech", blog=True),
        Publisher("Disrupt Africa", "African startup funding and innovation.", "https://disruptafrica.com/feed/", "africa tech"),
        Publisher("African Arguments", "African politics and public affairs.", "https://africanarguments.org/feed/", "africa policy", blog=True),
        Publisher("Rest of World", "Technology outside Western markets.", "https://restofworld.org/feed/", "tech policy"),
        Publisher("Bellingcat", "Open-source investigations and conflict reporting.", "https://www.bellingcat.com/feed/", "investigations conflict"),
        Publisher("ProPublica", "Investigative journalism and accountability.", "https://www.propublica.org/feeds/propublica/main", "investigations policy"),
        Publisher("NPR", "Public radio news and reporting.", "https://feeds.npr.org/1001/rss.xml", "world policy"),
        Publisher("PBS NewsHour", "International and US politics.", "https://www.pbs.org/newshour/feeds/rss/world", "world policy"),
        Publisher("The Independent", "World news and current affairs.", "https://www.independent.co.uk/news/world/rss", "world conflict"),
        Publisher("Sky News", "International news.", "https://feeds.skynews.com/feeds/rss/world.xml", "world conflict"),
        Publisher("Global News", "Canadian and world reporting.", "https://globalnews.ca/world/feed/", "world"),
        Publisher("Foreign Policy", "International relations and diplomacy.", "https://foreignpolicy.com/feed/", "world conflict"),
        Publisher("Euronews", "European and global affairs.", "https://www.euronews.com/rss?level=theme&name=news", "world"),
        Publisher("The Diplomat", "Asia-Pacific affairs and security.", "https://thediplomat.com/feed/", "asia conflict"),
        Publisher("Al-Monitor", "Middle East reporting.", "https://www.al-monitor.com/rss", "mideast"),
        Publisher("Middle East Eye", "Politics in the Middle East and North Africa.", "https://www.middleeasteye.net/rss", "mideast"),
        Publisher("India Today", "Indian news and current affairs.", "https://www.indiatoday.in/rss/home", "india"),
        Publisher("The Indian Express", "Reporting on India and South Asia.", "https://indianexpress.com/feed/", "india"),
        Publisher("South China Morning Post", "News from China and East Asia.", "https://www.scmp.com/rss/91/feed", "asia"),
        Publisher("The Hindu", "Indian current affairs.", "https://www.thehindu.com/news/national/feeder/default.rss", "india"),
        Publisher("404 Media", "Investigative technology journalism.", "https://www.404media.co/rss/", "tech security"),
        Publisher("Simon Willison", "Independent writing on software and AI tools.", "https://simonwillison.net/atom/everything/", "ai programming", blog=True),
        Publisher("Daring Fireball", "John Gruber on Apple, design and software.", "https://daringfireball.net/feeds/main", "apple", blog=True),
        Publisher("Stratechery", "Ben Thompson on technology and business strategy.", "https://stratechery.com/feed/", "tech finance", blog=True),
        Publisher("One Useful Thing", "Ethan Mollick on AI and work.", "https://www.oneusefulthing.org/feed", "ai", blog=True),
        Publisher("Platformer", "Casey Newton on platforms and AI.", "https://www.platformer.news/rss/", "ai social", blog=True),
        Publisher("The Pragmatic Engineer", "Gergely Orosz on software engineering.", "https://newsletter.pragmaticengineer.com/feed", "programming", blog=True),
        Publisher("The Rundown AI", "AI tools and industry news.", "https://www.therundown.ai/feed", "ai", blog=True),
        Publisher("Hugging Face Blog", "Machine learning releases and research.", "https://huggingface.co/blog/feed.xml", "ai", blog=True),
        Publisher("OpenAI News", "Announcements and research from OpenAI.", "https://openai.com/news/rss.xml", "openai", blog=True),
        Publisher("Google DeepMind", "Machine learning research and announcements.", "https://deepmind.google/blog/rss.xml", "ai", blog=True),
        Publisher("Cloudflare Blog", "Networking, security and infrastructure.", "https://blog.cloudflare.com/rss/", "security programming", blog=True),
        Publisher("GitHub Blog", "Software development and open source.", "https://github.blog/feed/", "programming", blog=True),
        Publisher("MIT News", "University research and engineering.", "https://news.mit.edu/rss/feed", "science"),
        Publisher("Quanta Magazine", "Mathematics, physics and life sciences.", "https://www.quantamagazine.org/feed/", "science maths", archive=True),
        Publisher("Space.com", "Spaceflight and astronomy.", "https://www.space.com/feeds/all", "space"),
        Publisher("Universe Today", "Astronomy and space missions.", "https://www.universetoday.com/feed/", "space", blog=True),
        Publisher("Scientific American", "Reporting on science and society.", "https://www.scientificamerican.com/platform/syndication/rss/", "science"),
        Publisher("STAT", "Health, medicine and policy news.", "https://www.statnews.com/feed/", "health"),
        Publisher("KFF Health News", "Health policy reporting.", "https://kffhealthnews.org/feed/", "health"),
        Publisher("Yale Climate Connections", "Climate reporting and research.", "https://yaleclimateconnections.org/feed/", "climate"),
        Publisher("Grist", "Climate, energy and environmental policy.", "https://grist.org/feed/", "climate"),
        Publisher("Mongabay", "Conservation, biodiversity and forests.", "https://news.mongabay.com/feed/", "climate nature"),
        Publisher("World History Encyclopedia", "Historical people, events and civilizations.", "https://www.worldhistory.org/rss/", "history"),
        Publisher("Aeon", "Essays on philosophy, society and science.", "https://aeon.co/feed.rss", "philosophy culture"),
        Publisher("Psyche", "Psychology, philosophy and wellbeing.", "https://psyche.co/feed", "philosophy health"),
        Publisher("The Marginalian", "Maria Popova on literature, art and ideas.", "https://www.themarginalian.org/feed/", "philosophy books", blog=True),
        Publisher("Marginal Revolution", "Tyler Cowen and Alex Tabarrok on economics.", "https://marginalrevolution.com/feed", "finance", blog=True),
        Publisher("A Wealth of Common Sense", "Ben Carlson on markets and investing.", "https://awealthofcommonsense.com/feed/", "finance investing", blog=True),
        Publisher("Of Dollars And Data", "Nick Maggiulli on investing and personal finance.", "https://ofdollarsanddata.com/feed/", "investing", blog=True),
        Publisher("The Big Picture", "Barry Ritholtz on economics and markets.", "https://ritholtz.com/feed/", "finance investing", blog=True),
        Publisher("CoinDesk", "Cryptocurrency and digital assets.", "https://www.coindesk.com/arc/outboundfeeds/rss/", "crypto"),
        Publisher("Cointelegraph", "Digital currency and blockchain reporting.", "https://cointelegraph.com/rss", "crypto"),
        Publisher("Inside Climate News", "Climate investigations.", "https://insideclimatenews.org/feed/", "climate"),
        Publisher("Sky Sports", "Football reporting and results.", "https://www.skysports.com/rss/12040", "sport"),
        Publisher("Arseblog", "Independent Arsenal coverage.", "https://arseblog.com/feed/", "arsenal", blog=True),
        Publisher("This Is Anfield", "Liverpool news and commentary.", "https://www.thisisanfield.com/feed/", "liverpool", blog=True, archive=True),
        Publisher("SoccerNet Nigeria", "Nigerian football news.", "https://soccernet.ng/feed", "ng football"),
        Publisher("Complete Sports", "Nigerian sports and football reporting.", "https://www.completesports.com/feed/", "ng sport"),
        Publisher("ESPNcricinfo", "Cricket news and match coverage.", "https://www.espncricinfo.com/rss/content/story/feeds/0.xml", "cricket"),
        Publisher("Motorsport.com", "Formula 1 and motorsport.", "https://www.motorsport.com/rss/f1/news/", "racing"),
        Publisher("Billboard", "Music news and charts.", "https://www.billboard.com/feed/", "music", archive=True),
        Publisher("Pitchfork", "Music journalism and reviews.", "https://pitchfork.com/feed/feed-news/rss", "music"),
        Publisher("Deadline", "Film and television industry news.", "https://deadline.com/feed/", "film"),
        Publisher("The Hollywood Reporter", "Cinema, television and entertainment.", "https://www.hollywoodreporter.com/feed/", "film"),
        Publisher("The Shade Room", "Celebrity news and social media commentary.", "https://theshaderoom.com/feed/", "celebrity social", blog=True),
        Publisher("Tubefilter", "YouTube creators and online video news.", "https://www.tubefilter.com/feed/", "social"),
        Publisher("Social Media Today", "Social networks and platform developments.", "https://www.socialmediatoday.com/feeds/news/", "social"),
        Publisher("Dexerto", "Online creators, streaming and gaming.", "https://www.dexerto.com/feed/", "social gaming"),
        Publisher("Eurogamer", "Games and industry coverage.", "https://www.eurogamer.net/feed", "gaming"),
        Publisher("Kotaku", "Video games and gaming culture.", "https://kotaku.com/rss", "gaming"),
        Publisher("MuslimMatters", "Muslim viewpoints and commentary.", "https://muslimmatters.org/feed/", "islam", blog=True),
        Publisher("Catholic News Agency", "Catholic reporting and Vatican affairs.", "https://www.catholicnewsagency.com/rss/news.xml", "catholic"),
        Publisher("Jewish Telegraphic Agency", "Jewish communities and world news.", "https://www.jta.org/feed", "judaism", archive=True),
        Publisher("Christian Post", "Christian news and commentary.", "https://www.christianpost.com/rss", "faith"),
    ]


def requested_publication(query, providers):
    """Route explicit requests to the named outlet without searching for its name as a keyword."""
    for p in providers:
        if not isinstance(p, Publisher):
            continue
        names = [p.name]
        if p.name == "Linda Ikeji's Blog":
            names += ["Linda Ikeji", "Linda Ikeji’s Blog"]
        name = "(?:" + "|".join(map(re.escape, names)) + ")"
        match = re.search(r"\b(?:from|via|published by|reported by) " + name + r"(?=\s|[.?!,]|$)", query, re.I)
        if match:
            topic = query[:match.start()] + " " + query[match.end():]
        else:
            match = re.match(r"(?:what (?:did|does|has|is) )?" + name +
                             r" (?:say|said|report|reported|write|written|writing|saying|reporting|cover|coverage) (?:on|about|of) (.+)", query, re.I)
            if not match:
                continue
            topic = match[1]
        skip = textutil.term_set("articles stories blog posts show coverage give read updates headlines")
        terms = textutil.current_terms(topic) - skip
        return p.name, " ".join(w for w in textutil.tokens(topic) if textutil.stem(w) in terms)
    return None


REGIONAL = {"ng", "africa", "asia", "india", "mideast"}
BROAD = {"policy", "sport", "culture", "science", "tech", "finance", "faith", "world", "climate"}


def shortlist(providers, an, limit=9):
    terms = set(an["terms"])
    topics = {k for k, words in TOPICS.items() if terms & words}
    if an["discipline"] != "news":
        topics.update(k for k in BROAD if textutil.term_set(an["discipline"]) & TOPICS[k])
    if "google" in terms:
        topics.add("google")
    if an["headlines"] and not terms:
        topics.add("world")
    current = an["needs_current"] or an.get("discussion") or an.get("blogs")
    if not current and (textutil.years_in(an["subject"]) or an["discipline"] in {"medicine", "history"}):
        return set()
    matches = []
    for p in providers:
        if not isinstance(p, Publisher):
            continue
        common = topics & p.tags
        named = re.search(r"\b" + re.escape(p.name.removesuffix("'s Blog")) + r"\b", an["query"], re.I)
        if named:
            matches.append((100, p))
            continue
        if not common or (p.tags & REGIONAL and not common & REGIONAL):
            continue
        if "ng" in common and "ng" in p.tags and topics & {"culture", "music", "sport", "football", "tech"}:
            if "tech" not in topics and p.tags & {"finance", "policy"} and not common & {"finance", "policy"}:
                continue
        # A local specialist must match the subject as well as the country.
        if p.tags & REGIONAL and p.tags - REGIONAL and not common - REGIONAL:
            if p.tags - REGIONAL not in ({"finance"}, {"policy"}):
                continue
        score = 4 * len(common) + 3 * len(common - BROAD) + 2 * len(common & REGIONAL)
        if p.tags & {"ng", "finance"} == {"ng", "finance"} and "tech" in topics:
            score += 3
        if p.kind == "blog" and an.get("blogs"):
            score += 5
        if p.archive and not an["headlines"]:
            score += 1
        matches.append((score, p))
    matches.sort(key=lambda row: -row[0])
    return {p.name for _, p in matches[:limit if current else min(limit, 5)]}
