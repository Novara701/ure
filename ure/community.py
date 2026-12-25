"""Public discussion search. Separate posts from the documents they point to."""
import datetime as dt
import re

from . import textutil
from .providers import Candidate, WebSearch, canonical_url, web_url
from .publishers import keywords_for


# Raw social text can only support an attributed reaction. Shared links go
# through the usual guarded document reader and get their own publication date.
SOCIAL_DOMAINS = {"x.com", "twitter.com", "reddit.com", "redd.it", "mastodon.social", "lemmy.world",
                  "bsky.app", "facebook.com", "instagram.com", "tiktok.com", "threads.net", "t.co"}


def social_url(url):
    return textutil.registered_domain(url) in SOCIAL_DOMAINS or textutil.host_of(url) == "news.ycombinator.com"


def _date(stamp):
    try:
        if isinstance(stamp, (float, int)):
            return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).date()
        return dt.date.fromisoformat(str(stamp)[:10])
    except (OSError, ValueError, OverflowError):
        return None


def _tag(query):
    words = keywords_for(query).split()
    return next((w for w in words if w.isalnum() and not w.isdigit()), "")


class Community:
    max_queries = 1

    def search(self, fetcher, query, limit):
        query = keywords_for(query)
        if not query:
            return []
        today = dt.datetime.now(dt.timezone.utc).date()
        out, seen = [], set()
        for link, title, post_url, body, stamp in self.entries(fetcher, query, limit):
            date = _date(stamp)
            if not date or date > today:
                continue
            url = web_url(link)
            title = textutil.clean_markup(title)[:300] if isinstance(title, str) else ""
            if url and title and not social_url(url) and canonical_url(url) not in seen:
                seen.add(canonical_url(url))
                out.append(Candidate(self.name, title, url, publisher=textutil.host_of(url),
                                     kind="web", found_by=[self.name]))
            post_url = web_url(post_url)
            body = textutil.clean_markup(body) if isinstance(body, str) else ""
            body = re.sub(r"https?://\S+|\[S\d+\]", "", body, flags=re.I).strip()
            if post_url and len(body) >= 30 and canonical_url(post_url) not in seen:
                seen.add(canonical_url(post_url))
                out.append(Candidate(self.name, title or body[:110], post_url, publisher=self.name,
                                     year=date.year, published=date.isoformat(), kind="social",
                                     post_text=body[:1200], found_by=[self.name]))
            if len(out) >= 2 * limit:
                break
        return out


class HackerNews(Community):
    name = "Hacker News"
    role = "Technology articles and public discussions indexed by Algolia."

    def entries(self, fetcher, query, limit):
        data = fetcher.get_json("https://hn.algolia.com/api/v1/search_by_date",
                                {"query": query, "hitsPerPage": min(40, 3 * limit), "tags": "(story,comment)"},
                                ttl=0, attempts=1)
        for item in data.get("hits", []):
            identifier = str(item.get("objectID", ""))
            if not identifier.isdecimal():
                continue
            link = item.get("url") or item.get("story_url")
            title = item.get("title") or item.get("story_title")
            yield (link, title, "https://news.ycombinator.com/item?id=" + identifier,
                   item.get("comment_text") or item.get("story_text"), item.get("created_at"))


class Mastodon(Community):
    name = "Mastodon"
    role = "Public hashtag posts visible on mastodon.social."

    def entries(self, fetcher, query, limit):
        tag = _tag(query)
        if not tag:
            return
        data = fetcher.get_json("https://mastodon.social/api/v1/timelines/tag/" + tag,
                                {"limit": min(40, 3 * limit)}, ttl=0, attempts=1)
        for item in data:
            if (item.get("visibility") != "public" or item.get("reblog") or item.get("sensitive")
                    or item.get("spoiler_text") or item.get("language") not in (None, "en")):
                continue
            card = item.get("card") or {}
            yield card.get("url"), card.get("title"), item.get("url"), item.get("content"), item.get("created_at")


class Lemmy(Community):
    name = "Lemmy"
    role = "Public posts and shared stories indexed by lemmy.world."

    def entries(self, fetcher, query, limit):
        data = fetcher.get_json("https://lemmy.world/api/v3/search",
                                {"q": query, "type_": "Posts", "sort": "New", "limit": min(30, 2 * limit)},
                                ttl=0, attempts=1)
        for row in data.get("posts", []):
            item = row.get("post") or {}
            if any(item.get(k) for k in ("deleted", "removed", "nsfw")) or (row.get("community") or {}).get("nsfw"):
                continue
            yield item.get("url"), item.get("name"), item.get("ap_id"), item.get("body"), item.get("published")


class Reddit(Community):
    name = "Reddit"
    role = "Public discussions and shared articles via the configured Reddit API."

    def entries(self, fetcher, query, limit):
        data = fetcher.get_json("https://oauth.reddit.com/search",
                                {"q": query, "limit": limit, "sort": "new", "raw_json": 1},
                                headers={"Authorization": "Bearer " + fetcher.s.reddit_token}, ttl=0, attempts=1)
        for row in data.get("data", {}).get("children", []):
            item = row.get("data") or {}
            path = item.get("permalink") or ""
            if (item.get("over_18") or item.get("removed_by_category") or item.get("subreddit_type") != "public"
                    or not path.startswith("/r/") or item.get("author") == "[deleted]"):
                continue
            yield (item.get("url_overridden_by_dest"), item.get("title"), "https://www.reddit.com" + path,
                   item.get("selftext"), item.get("created_utc"))


class XSearch(Community):
    name = "X"
    role = "Recent public posts from X via the configured search API."

    def entries(self, fetcher, query, limit):
        data = fetcher.get_json("https://api.x.com/2/tweets/search/recent",
                                {"query": query + " lang:en -is:retweet", "max_results": max(10, limit),
                                 "tweet.fields": "created_at,entities,possibly_sensitive"},
                                headers={"Authorization": "Bearer " + fetcher.s.x_token}, ttl=0, attempts=1)
        for item in data.get("data", []):
            if not str(item.get("id", "")).isdecimal() or item.get("possibly_sensitive"):
                continue
            links = item.get("entities", {}).get("urls") or [{}]
            yield (links[0].get("expanded_url"), links[0].get("title"), "https://x.com/i/status/" + str(item["id"]),
                   item.get("text"), item.get("created_at"))


class DevCommunity(WebSearch):
    name = "DEV Community"
    role = "Programming tutorials and blog posts on DEV."
    kind = "blog"
    max_queries = 1

    def search(self, fetcher, query, limit):
        tag = _tag(query)
        if not tag:
            return []
        data = fetcher.get_json("https://dev.to/api/articles", {"tag": tag, "per_page": min(30, 2*limit)},
                                ttl=600, attempts=1)
        return self.parse([{"title": r.get("title"), "url": r.get("url"), "description": r.get("description"),
                            "publishedDate": r.get("published_at")} for r in data], limit)


def providers(settings):
    result = [Mastodon(), Lemmy(), HackerNews(), DevCommunity()]
    if settings.reddit_token:
        result.append(Reddit())
    if settings.x_token:
        result.append(XSearch())
    return result
