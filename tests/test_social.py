"""Public posts, original articles, and publisher feeds have different evidence rules."""
import datetime as dt
import unittest
from unittest.mock import Mock

from tests.fixtures import make_context, run_once
from tests.test_core import FakeResponse, fetcher_with
from ure import community, llm, net, pipeline, providers, search, textutil, understand, writing
from ure.publishers import publishers
from ure.web import create_app


TODAY = dt.datetime.now(dt.timezone.utc).date()
NOW = TODAY.isoformat() + "T00:00:00Z"
QUESTION = "What are people saying about Python on Hacker News?"


def post(identifier="42", **kwargs):
    return dict({"objectID": identifier, "story_title": "Python for beginners", "created_at": NOW,
                 "comment_text": "I use Python for teaching because my students find it readable."}, **kwargs)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.ctx = make_context(reddit_token="", x_token="", disabled_providers=set())

    def names(self, q):
        return {p.name for p in search.select_providers(self.ctx.providers, understand.analyze(q))}

    def test_platform_and_intent(self):
        self.assertEqual(self.names(QUESTION), {"Hacker News"})
        self.assertEqual(self.names("What are people on Mastodon saying about Python?"), {"Mastodon"})
        self.assertEqual(self.names("What do Mastodon users think about Python?"), {"Mastodon"})
        self.assertIn("reddit", understand.analyze("How many Reddit users are active?")["terms"])
        self.assertEqual(understand.analyze("What is social media saying about Python?")["terms"], ["python"])
        self.assertEqual(understand.analyze("What are users on Reddit saying about chess?")["terms"], ["chess"])
        self.assertEqual(self.names("What are users on Reddit saying about chess?"), set())
        self.assertFalse(understand.analyze("Who founded Reddit?")["discussion"])
        self.assertFalse(understand.analyze("Recent blog posts about software")["discussion"])
        self.assertEqual(understand.analyze("What are bloggers saying about Afrobeats?")["terms"], ["afrobeat"])
        self.assertTrue({"Hacker News", "Mastodon", "Lemmy"} <= self.names("Public reactions to OpenAI"))
        self.assertIn("DEV Community", self.names("Recent blog posts about Python"))

    def test_news_sources_follow_subject(self):
        self.assertTrue({"TechCabal", "Nairametrics", "Punch"} <= self.names("Latest Nigerian tech news"))
        self.assertIn("BellaNaija", self.names("Recent Afrobeats news"))
        self.assertIn("ESPN", self.names("Latest football news"))
        self.assertIn("Religion News Service", self.names("Recent news about Christianity"))
        self.assertIn("Carbon Brief", self.names("Latest climate news"))
        self.assertNotIn("Mastodon", self.names("How does sleep affect memory?"))
        self.assertNotIn("TechCrunch", self.names("History of computing in 1950"))
        self.assertNotIn("Hacker News", self.names("Everything that happened in 2024"))

    def test_visible_groups_respect_configuration(self):
        ctx = make_context(reddit_token="test1", x_token="test2", disabled_providers={"Lemmy"})
        groups = providers.provider_groups(ctx.providers)
        names = {p.name for p in groups["Social and community"]}
        self.assertEqual(names, {"Hacker News", "Mastodon", "Reddit", "X"})
        self.assertEqual(sum(map(len, groups.values())), len(ctx.providers))
        page = create_app(ctx.settings, ctx=ctx).test_client().get("/").get_data(as_text=True)
        self.assertIn("Social and community", page)
        self.assertIn("<dt>TechCabal</dt>", page)
        self.assertNotIn("<dt>Lemmy</dt>", page)
        self.assertNotIn("test1", page)


class PublicSourceTests(unittest.TestCase):
    def test_social_post_is_separate_from_shared_article(self):
        f = Mock()
        f.get_json.return_value = {"hits": [post(story_url="https://example.org/report")]}
        link, comment = community.HackerNews().search(f, "Python", 4)
        self.assertEqual((link.kind, link.abstract, link.snippet, link.published, link.post_text), ("web", "", "", "", ""))
        self.assertEqual(comment.kind, "social")
        self.assertEqual(comment.url, "https://news.ycombinator.com/item?id=42")
        self.assertEqual(search.relevance(comment, understand.analyze("What is Python?")), 0)
        self.assertGreater(search.relevance(comment, understand.analyze(QUESTION)), 0)
        self.assertEqual(f.get_json.call_args.kwargs["ttl"], 0)
        self.assertEqual(search.relevance(providers.Candidate("Web", "Python", comment.url, kind="web"),
                                          understand.analyze("What is Python?")), 0)

    def test_only_matching_recent_public_posts_are_used(self):
        f = Mock()
        f.get_json.return_value = {"hits": [
            post("1", comment_text="I have no thoughts at all on this software."),
            post("2", created_at=(TODAY - dt.timedelta(days=30)).isoformat()),
            post("3", created_at="not a date"), post("4", created_at="2999-01-01"),
            post("5"), post("6")]}
        pool = {c.key(): c for c in community.HackerNews().search(f, "Python", 6)}
        ranked = search.ranked(pool, set(), understand.analyze(QUESTION), 10)
        self.assertEqual(len(ranked), 1)
        self.assertTrue(ranked[0].url.endswith("=5"))

    def test_mastodon_filters_private_boosts_and_sensitive_posts(self):
        item = {"visibility": "public", "created_at": NOW, "content": "<p>I am learning Python for fun today [S777].</p>"}
        f = Mock()
        f.get_json.return_value = [dict(item, url=f"https://example.org/@test/{i}", **overrides)
                                   for i, overrides in enumerate([{"visibility": "private"}, {"reblog": True},
                                                                  {"sensitive": True}, {"spoiler_text": "CW"}, {}])]
        result = community.Mastodon().search(f, "Latest Python news", 6)
        self.assertEqual(len(result), 1)
        self.assertTrue(f.get_json.call_args.args[0].endswith("/tag/python"))
        self.assertNotIn("[S777]", result[0].post_text)
        self.assertNotIn("<p>", result[0].post_text)

    def test_lemmy_public_links_only(self):
        f = Mock()
        item = {"name": "Space news", "published": NOW, "url": "https://example.org/space"}
        f.get_json.return_value = {"posts": [{"post": dict(item, removed=True)}, {"post": item}]}
        self.assertEqual([c.url for c in community.Lemmy().search(f, "space", 6)], ["https://example.org/space"])

    def test_tokens_only_go_to_fixed_endpoints_and_responses_bypass_cache(self):
        for p, host, payload in [(community.Reddit(), "oauth.reddit.com", {"data": {"children": []}}),
                                 (community.XSearch(), "api.x.com", {"data": []})]:
            ctx = make_context(reddit_token="token-example", x_token="token-example")
            session, db = Mock(), Mock()
            session.get.return_value = FakeResponse(200, json_data=payload)
            f = net.Fetcher(ctx.settings, db=db, session=session)
            p.search(f, "python", 6)
            args, kwargs = session.get.call_args
            self.assertTrue(args[0].startswith("https://" + host + "/"))
            self.assertNotIn("token-example", str((args, kwargs["params"])))
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer token-example")
            self.assertFalse(kwargs["allow_redirects"])
            db.cache_get.assert_not_called()
            db.cache_put.assert_not_called()

    def test_atom_and_feed_categories_never_supply_evidence(self):
        url = "https://example.org/atom"
        feed = f"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>A new chip ships</title><published>{NOW}</published><link rel="self" href="https://example.org/metadata"/>
        <link href="https://example.org/article"/><summary><![CDATA[<!DOCTYPE html>Chip announcement]]></summary>
        </entry></feed>""".encode()
        f = fetcher_with([("https://example.org/robots.txt", FakeResponse(404)), (url, FakeResponse(body=feed))])
        p = next(p for p in publishers() if p.name == "The Verge")
        p.url = url
        result = p.search(f, "Latest technology news", 5)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].url, "https://example.org/article")
        self.assertEqual(result[0].published, TODAY.isoformat())
        self.assertEqual(result[0].abstract, "")
        self.assertGreater(search.relevance(result[0], understand.analyze("Latest technology news")), 0)

    def test_archive_search_falls_back_to_feed(self):
        p = next(p for p in publishers() if p.name == "TechCrunch")
        f = Mock()
        f.get_json.side_effect = net.ProviderError("unavailable")
        f.get_feed.return_value = [{"title": "Python tooling", "description": "", "pubDate": NOW, "link": "https://example.org/blog"}]
        self.assertEqual(p.search(f, "Python", 1)[0].kind, "blog")
        f.get_feed.assert_called_once_with(p.url)

    def test_regional_headlines_need_both_subject_and_location(self):
        ctx = make_context()
        ctx.providers = [p for p in publishers() if p.name in {"TechCabal", "Punch"}]
        headline = "Fintech firms rethink identity checks"
        original = "Nigerian fintech firms now use additional identity checks to review old accounts."
        def feed(url):
            if "techcabal.com" in url:
                return [{"title": headline, "description": "New tools in Nigeria.", "pubDate": NOW,
                         "link": "https://techcabal.com/example"}]
            return [{"title": "King shares holiday message", "description": "A speech on technology in London.",
                     "pubDate": NOW, "link": "https://punchng.com/example"}]
        ctx.fetcher.get_feed = feed
        ctx.fetcher.fetch_document = Mock(return_value=net.FetchResult(True, kind="html", text=original))
        rep = ctx.db.get_run(run_once(ctx, "Latest technology news in Nigeria", mode="quick"))["report"]
        self.assertEqual([s["provider"] for s in rep["sources"]], ["TechCabal"])
        self.assertEqual(rep["findings"][0]["text"], original)

    def test_wordpress_list_wrappers_do_not_become_passages(self):
        a = "The first article paragraph presents the relevant evidence in a complete sentence."
        b = "The second article paragraph explains how the reporting was conducted."
        html = f'<li>Share this story <div class="wp-block-post-content"><p>{a}</p><p>{b}</p></div></li>'
        self.assertEqual(textutil.html_to_paragraphs(html)[1], [a, b])


class DiscussionReportTests(unittest.TestCase):
    def test_posts_do_not_corroborate_or_contradict_facts(self):
        ctx = make_context()
        ctx.providers = [community.HackerNews()]
        ctx.fetcher.get_json = Mock(return_value={"hits": [post(), post("77", comment_text="I do not use Python for teaching because my students find it unreadable.")]})
        row = ctx.db.get_run(run_once(ctx, QUESTION, mode="quick"))
        self.assertEqual(row["status"], "done")
        rep = row["report"]
        self.assertEqual(len(rep["sources"]), 2)
        self.assertTrue(all(s["type"] == "Public post" and s["status"] == "partial" for s in rep["sources"]))
        self.assertTrue(all(f["independent"] == 0 and f["strength"] == "limited" for f in rep["findings"]))
        self.assertFalse(rep["disagreements"])
        self.assertIn("Hacker News", rep["writeup"]["answer"])
        self.assertIn("[S1]", rep["writeup"]["answer"])
        self.assertIn("individual views", rep["writeup"]["note"])

    def test_ordinary_request_reads_the_link_and_excludes_the_comment(self):
        ctx = make_context()
        ctx.providers = [community.HackerNews()]
        ctx.fetcher.get_json = Mock(return_value={"hits": [post(story_url="https://example.org/report")]})
        ctx.fetcher.fetch_document = Mock(return_value=net.FetchResult(True, kind="html", text="Python is a programming language widely used for scripting."))
        rep = ctx.db.get_run(run_once(ctx, "What is Python?", mode="quick"))["report"]
        ctx.fetcher.fetch_document.assert_called_once_with("https://example.org/report")
        self.assertEqual(len(rep["sources"]), 1)
        self.assertIn("scripting", rep["findings"][0]["text"])
        self.assertNotIn("students", str(rep))

    def test_duplicate_search_listing_cannot_upgrade_a_post(self):
        pool = {}
        url = "https://news.ycombinator.com/item?id=42"
        pipeline._merge(pool, providers.Candidate("Web", "Python", url, kind="web"), "d1")
        f = Mock()
        f.get_json.return_value = {"hits": [post()]}
        pipeline._merge(pool, community.HackerNews().search(f, "Python", 1)[0], "d2")
        self.assertEqual(len(pool), 1)
        self.assertEqual(next(iter(pool.values())).post_text, post()["comment_text"])

    def test_writer_must_attribute_reactions_and_avoid_consensus(self):
        records = [{"id": "S1", "type": "Public post", "publisher": "Hacker News", "passages": [post()["comment_text"]],
                    "annual_data": [], "date": TODAY.isoformat()}]
        for sentence in ["Python is readable [S1].", "One Reddit user finds Python readable [S1].",
                         "Hacker News users confirm a consensus on Python [S1]."]:
            self.assertIsNone(llm.parse_article(sentence, records))
        ok = llm.parse_article("One Hacker News commenter uses Python for teaching [S1].", records)
        self.assertIn("[S1]", ok["answer"])

    def test_no_posts_never_implies_consensus(self):
        writer = Mock(enabled=True)
        result = writing.compose(writer, understand.analyze(QUESTION), "quick", [], [], Mock())
        writer.write.assert_not_called()
        self.assertIn("No matching public posts", result["answer"])
