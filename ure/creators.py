"""Search public episode descriptions and inspect public video links without fetching media."""
import datetime as dt
import re
from urllib.parse import parse_qs, urlsplit

from . import textutil
from .providers import Candidate, web_url

# Fixed catalog IDs avoid namesakes and unofficial reposts. No audio or video is downloaded.
SHOWS = {
    "Dylan Page": (1812201864, ("Dylan Page", "Dylan.Page", "News Daddy", "NewsDaddy")),
    "The Philip DeFranco Show": (1278424954, ("Philip DeFranco", "PhillyD")),
    "The Diary Of A CEO": (1291423644, ("Diary of a CEO", "Steven Bartlett")),
    "Waveform": (1474429475, ("Marques Brownlee", "MKBHD", "Waveform podcast")),
    "What Now? with Trevor Noah": (1710609544, ("Trevor Noah",)),
    "The Rest Is Politics": (1611374685, ("The Rest Is Politics",)),
    "Today, Explained": (1346207297, ("Today, Explained",)),
    "The Daily": (1200361736, ("The Daily podcast", "New York Times' The Daily")),
    "Global News Podcast": (135067274, ("BBC Global News Podcast",)),
    "99% Invisible": (394775318, ("99% Invisible",)),
    "The Joe Rogan Experience": (360084272, ("Joe Rogan", "JRE podcast")),
}


def episode_request(query):
    """Separate who to look up from what their coverage should be about."""
    show = ""
    for name, (_, aliases) in SHOWS.items():
        match = re.search(r"(?<!\w)(?:" + "|".join(map(re.escape, aliases)) + r")(?!\w)", query, re.I)
        if match:
            show = name
            break
    if show:
        if not re.search(r"\b(?:say|said|saying|discuss\w*|report\w*|cover\w*|video\w*|news|latest|recent|podcasts?|episodes?|talk\w*|posts?|on|about|update\w*|stories)\b", query, re.I):
            return None
        rest = query[match.end():].strip(" '’?:,.-")
        topic = re.split(r"\b(?:about|on|regarding|covering)\s+", rest, flags=re.I)[-1]
        if not topic or topic.lower() in {"today", "this week", "yesterday"}:
            topic = re.split(r"\s+(?:from|by|according to)\s*$", query[:match.start()].strip(), flags=re.I)[0]
    elif re.search(r"\bpodcasts? (?:episodes? )?(?:about|on|covering)\b", query, re.I):
        topic = re.split(r"\b(?:about|on|covering)\s+", query, flags=re.I)[-1]
    else:
        return None
    remove = textutil.term_set("say said saying cover covered discuss discussed reporting reported talk talking talks "
                               "stories podcast episode video show post highlight week day month yesterday recent latest news")
    terms = textutil.current_terms(topic) - remove
    words = [w for w in textutil.tokens(topic) if textutil.stem(w) in terms]
    return {"show": show, "topic": " ".join(words)[:180]}


def video_link(query):
    """Only accept canonical public video identifiers. Discard trackers and unrelated URLs."""
    for value in re.findall(r"https://[^\s<>]+", query):
        url = web_url(value.rstrip(".,!?)]"))
        if not url:
            continue
        parsed = urlsplit(url)
        host = parsed.hostname.removeprefix("www.")
        if host == "tiktok.com" and re.fullmatch(r"/@[\w.]{1,40}/video/\d{10,24}/?", parsed.path):
            return ("TikTok", "https://www.tiktok.com" + parsed.path.rstrip("/"))
        if host in {"youtube.com", "youtu.be"}:
            identifier = (parse_qs(parsed.query).get("v") or [""])[0] if parsed.path == "/watch" else ""
            if host == "youtu.be" or parsed.path.startswith("/shorts/"):
                identifier = parsed.path.strip("/").split("/")[-1]
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", identifier):
                return ("YouTube", "https://www.youtube.com/watch?v=" + identifier)
    return None


def clean(value):
    value = textutil.clean_markup(value) if isinstance(value, str) else ""
    return re.sub(r"https?://\S+|\[S\d+\]", "", value, flags=re.I).strip()


class VideoLink:
    max_queries = 1

    def __init__(self, platform):
        self.name = platform
        self.role = f"Public title and creator for a supplied {platform} video URL. No transcript or platform-wide search."

    def search(self, fetcher, query, limit):
        video = video_link(query)
        if not video or video[0] != self.name:
            return []
        url = video[1]
        endpoint = {"TikTok": "https://www.tiktok.com/oembed", "YouTube": "https://www.youtube.com/oembed"}[self.name]
        record = fetcher.get_json(endpoint, {"url": url, "format": "json"}, attempts=1, ttl=0)
        title, author = clean(record.get("title"))[:280], clean(record.get("author_name"))[:100]
        if not title and not author:
            # Some TikTok oEmbed responses contain only the embed ID and HTML.
            # Never display or execute that HTML, or infer any video content.
            if self.name != "TikTok" or str(record.get("embed_product_id")) != url.rsplit("/", 1)[1]:
                return []
            title = "TikTok video listing"
        return [Candidate(self.name, title or f"{self.name} video", url, kind="video", publisher=self.name,
                          authors=[author] if author else [], found_by=[self.name])]


class Podcasts:
    name = "Apple Podcasts"
    role = ("Search public episode descriptions by topic or show, including Dylan Page (News Daddy), "
            "Philip DeFranco, Steven Bartlett, Marques Brownlee (MKBHD), Trevor Noah and Joe Rogan.")
    max_queries = 1

    def search(self, fetcher, query, limit):
        request = episode_request(query)
        if not request:
            return []
        show, topic = request["show"], request["topic"]
        if show and not topic:
            endpoint = "lookup"
            params = {"id": str(SHOWS[show][0]), "limit": 100}
        elif topic:
            endpoint, params = "search", {"term": f"{show} {topic}".strip(), "limit": 50}
        else:
            return []
        data = fetcher.get_json("https://itunes.apple.com/" + endpoint,
                                {**params, "entity": "podcastEpisode"}, ttl=900, attempts=1)
        terms = textutil.current_terms(topic)
        today = dt.datetime.now(dt.timezone.utc).date()
        dated = bool(re.search(r"\b(?:latest|recent|this week|today)\b", query, re.I))
        matches, seen, titles = [], set(), set()
        for row in data.get("results", []):
            if row.get("kind") != "podcast-episode" or (show and str(row.get("collectionId")) != str(SHOWS[show][0])):
                continue
            url = web_url(row.get("trackViewUrl"))
            if not url or urlsplit(url).hostname != "podcasts.apple.com" or url in seen:
                continue
            try:
                day = dt.date.fromisoformat(str(row.get("releaseDate"))[:10])
            except ValueError:
                continue
            window = 0 if re.search(r"\btoday\b", query, re.I) else (6 if "this week" in query.lower() else 13)
            if day > today or (dated and (today - day).days > window):
                continue
            title = clean(row.get("trackName"))
            publisher = clean(row.get("collectionName"))[:120]
            body = clean(row.get("description") or row.get("shortDescription"))[:1800]
            key = (publisher.casefold(), title.casefold())
            if not title or not publisher or len(body) < 40 or body.casefold() in seen or key in titles:
                continue
            hits = len(terms & textutil.discovery_terms(body))
            if terms and hits / len(terms) < .6:
                continue
            seen.add(url)
            seen.add(body.casefold())
            titles.add(key)
            candidate = Candidate(self.name, title[:300], url, kind="episode", publisher=publisher,
                                  post_text=body, year=day.year, published=day.isoformat(), found_by=[self.name])
            matches.append((hits, day, candidate))
        matches.sort(key=lambda item: item[:2], reverse=True)
        return [c for _, _, c in matches[:min(6, limit)]]
