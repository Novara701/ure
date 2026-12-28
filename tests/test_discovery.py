"""Offline checks for web discovery and structured evidence."""
import datetime
import unittest
from email.utils import format_datetime
from unittest.mock import Mock

from tests.fixtures import make_context, run_once
from tests.test_core import FakeResponse, fetcher_with
from ure import pipeline, report, search, textutil, understand
from ure.indicators import WorldBank, countries, indicator_codes
from ure.net import FetchResult, ProviderError
from ure.providers import Brave, Candidate, Crossref, EuropePMC, GDELT, Mwmbl, NewsFeed, SearXNG, Wikisource
from ure.web import create_app


class DiscoveryTests(unittest.TestCase):
    def test_routing(self):
        providers = make_context().providers
        for query, expected in [
            ("How does sleep affect memory?", "Europe PMC"),
            ("Christian theology and faith", "Wikisource"),
            ("What is the US unemployment rate?", "World Bank"),
            ("Arsenal score today", "GDELT"),
            ("History of steam engines", "Mwmbl"),
        ]:
            selected = search.select_providers(providers, understand.analyze(query))
            self.assertIn(expected, [p.name for p in selected])
        self.assertNotIn("GDELT", [p.name for p in search.select_providers(providers, understand.analyze("medieval history"))])
        self.assertEqual(understand.analyze("latest football news")["terms"], ["football"])
        self.assertIn("new", understand.analyze("New Zealand news")["terms"])
        self.assertIn("sp500", understand.analyze("S&P 500 news")["terms"])
        self.assertIn("nigeria", understand.analyze("Nigeria’s GDP")["terms"])

    def test_news_routing_for_business_and_historical_questions(self):
        providers = make_context().providers
        an = understand.analyze("Top business headlines this week")
        self.assertEqual(an["terms"], ["business"])
        bbc = next(p for p in search.select_providers(providers, an) if p.name == "BBC News")
        self.assertIn("/news/business/", bbc.url)
        f = Mock()
        f.get_feed.return_value = [{"title": "Stocks climb", "link": "https://example.org/stocks",
                                    "description": "", "pubDate": "Mon, 21 Dec 2026 11:00:00 GMT"}]
        self.assertEqual(bbc.search(f, an["subject"], 5)[0].title, "Stocks climb")
        old = search.select_providers(providers, understand.analyze("Who won the 1998 World Cup?"))
        self.assertFalse(any(isinstance(p, (GDELT, NewsFeed)) for p in old))

    def test_optional_providers_and_disable(self):
        ctx = make_context(brave_key="", searxng_url="")
        self.assertFalse({"SearXNG", "Brave"} & {p.name for p in ctx.providers})
        ctx = make_context(brave_key="test", searxng_url="https://search.example.org", disabled_providers={"mwMBL", "BBC News"})
        names = {p.name for p in ctx.providers}
        self.assertTrue({"SearXNG", "Brave"} <= names)
        self.assertFalse({"Mwmbl", "BBC News"} & names)

    def test_web_providers_preserve_urls_and_keep_snippets_out_of_evidence(self):
        f = Mock()
        f.s.brave_key = "test"
        f.s.searxng_url = "https://search.example.org"
        rows = [{"url": "https://example.org/a", "title": "<b>Example</b>", "content": "Preview"}]
        for p in (Brave(), SearXNG(), Mwmbl()):
            f.get_json.return_value = {"web": {"results": rows}, "results": rows}
            c = p.search(f, "query", 3)[0]
            self.assertEqual(c.title, "Example")
            self.assertEqual(c.abstract, "")
            self.assertEqual(c.snippet, "Preview")
            if isinstance(p, Brave):
                self.assertEqual(f.get_json.call_args.kwargs["headers"]["X-Subscription-Token"], "test")
                self.assertNotIn("test", str(f.get_json.call_args.args))
            if isinstance(p, SearXNG):
                self.assertEqual(f.get_json.call_args.args[0], "https://search.example.org/search")

    def test_url_dedup_and_distinct_stories_with_the_same_title(self):
        rows = [{"title": "Headline", "url": u} for u in (
            "https://www.example.org/a?id=42&utm_source=feed", "https://example.org/a?id=42#p",
            "https://example.org/a?id=43", "javascript:bad", "file:///tmp/a", "https://name:pwd@example.org",
            "https://example.org:bad/path", "https://[invalid")]
        got = Mwmbl().parse(rows, 10)
        self.assertEqual(len(got), 2)
        pool = {}
        pipeline._merge(pool, got[0], "d1")
        pipeline._merge(pool, Brave().parse(rows[1:2], 1)[0], "d2")
        self.assertEqual(len(pool), 1)
        self.assertEqual(got[0].found_by, ["Mwmbl", "Brave"])
        self.assertEqual(got[0].directions, {"d1", "d2"})

    def test_crossref_only_requests_supported_fields(self):
        f = Mock()
        f.get_json.return_value = {}
        Crossref().search(f, "research", 3)
        self.assertNotIn("language", f.get_json.call_args.args[1]["select"].split(","))

    def test_europe_pmc_abstract_and_open_copy(self):
        got = EuropePMC().parse({"resultList": {"result": [
            {"source": "MED", "id": "99", "title": "Test paper", "pubYear": "2024", "authorString": "A, B",
             "doi": "https://doi.org/10.1/a", "pmcid": "PMC42", "abstractText": "<p>Test abstract</p>"}]}})
        self.assertEqual(got[0].doi, "10.1/a")
        self.assertEqual(got[0].abstract, "Test abstract")
        self.assertIn("/PMC42/", got[0].oa_url)
        self.assertEqual(got[0].authors, ["A", "B"])
        self.assertEqual(got[0].year, 2024)

    def test_provider_limits_and_no_retry_on_throttling(self):
        f = fetcher_with([("https://api.gdeltproject.org/", FakeResponse(429))])
        with self.assertRaises(ProviderError):
            GDELT().search(f, "football", 8)
        with self.assertRaisesRegex(ProviderError, "temporarily rate limited"):
            GDELT().search(f, "basketball", 8)
        self.assertEqual(len(f.session.requested), 1)
        self.assertEqual(len(NewsFeed("feed", "", "").parse([], 1)), 0)

    def test_rss_parser_ignores_markup_and_rejects_doctype(self):
        url = "https://example.org/feed"
        rss = b"<rss><channel><item><title>Report</title><link>https://example.org/page</link></item></channel></rss>"
        f = fetcher_with([("https://example.org/robots.txt", FakeResponse(404)), (url, FakeResponse(200, body=rss))])
        self.assertEqual(f.get_feed(url)[0]["title"], "Report")
        f = fetcher_with([("https://example.org/robots.txt", FakeResponse(404)), (url, FakeResponse(200, body=b"<!DOCTYPE rss>" + rss))])
        with self.assertRaises(ProviderError):
            f.get_feed(url)

    def test_article_text_omits_external_link_announcements(self):
        html = """<article><p>Local authorities have confirmed the dates in the
        <a>new report<span>, external</span></a>.</p></article>"""
        _, paras = textutil.html_to_paragraphs(html)
        self.assertEqual(paras, ["Local authorities have confirmed the dates in the new report."])

    def test_fresh_stories_and_domain_diversity(self):
        an = understand.analyze("latest football news")
        pool = {}
        for host, path in (("one.test", "a"), ("one.test", "b"), ("two.test", "c")):
            c = Candidate("BBC News", "Football report", f"https://{host}/{path}", kind="news",
                          published=datetime.date.today().isoformat())
            pool[c.key()] = c
        old = Candidate("Crossref", "Football report", "https://old.test", year=2000)
        pool[old.key()] = old
        chosen = search.ranked(pool, set(), an, 2)
        self.assertEqual({textutil.host_of(c.url) for c in chosen}, {"one.test", "two.test"})

    def test_publication_date_comes_from_page_not_discovery_timestamp(self):
        f = Mock()
        f.get_json.return_value = {"articles": [{"title": "News", "url": "https://example.org/x", "seendate": "20251201T000000Z"}]}
        self.assertEqual(GDELT().search(f, "topic", 1)[0].published, "")
        meta = {}
        textutil.html_to_paragraphs('<meta property="article:published_time" content="2025-01-01">', meta)
        self.assertEqual(meta["published"], "2025-01-01")


class ResearchFlowTests(unittest.TestCase):
    def test_snippets_are_never_reported_if_page_is_inaccessible(self):
        ctx = make_context()
        ctx.providers = [Mwmbl()]
        line = "Football clubs around the world have started a new season with high expectations."
        ctx.fetcher.get_json = Mock(return_value={"results": [{"title": "Football clubs", "url": "https://example.org/story", "content": line}]})
        rep = ctx.db.get_run(run_once(ctx, "Football clubs", mode="quick"))["report"]
        self.assertEqual(rep["sources"][0]["status"], "inaccessible")
        self.assertFalse(rep["findings"])
        self.assertNotIn(line, report.render_markdown(rep))

    def test_wikisource_full_text_is_read_before_verification(self):
        ctx = make_context()
        ctx.providers = [Wikisource()]
        line = "Church leadership is the subject of this historical manuscript in the test collection."
        ctx.fetcher.get_json = Mock(side_effect=[
            {"query": {"search": [{"title": "Church leadership", "snippet": "Synthetic preview"}]}},
            {"query": {"pages": [{"extract": line}]}}])
        rep = ctx.db.get_run(run_once(ctx, "church leadership", mode="quick"))["report"]
        self.assertEqual(rep["key_findings"][0]["text"], line)
        self.assertEqual(rep["sources"][0]["status"], "verified")

    def test_broad_news_uses_actual_headlines_for_article_matching(self):
        ctx = make_context()
        ctx.providers = [NewsFeed("BBC News", "", "")]
        stamp = format_datetime(datetime.datetime.now(datetime.timezone.utc))
        ctx.fetcher.get_feed = Mock(return_value=[{"title": "Team wins tournament", "pubDate": stamp,
            "description": "Preview", "link": "https://example.org/match"}])
        text = "The team wins the international tournament after a close final at the new stadium."
        ctx.fetcher.fetch_document = Mock(return_value=FetchResult(True, text=text, kind="html"))
        rep = ctx.db.get_run(run_once(ctx, "Latest football news", mode="quick"))["report"]
        self.assertIn("/sport/football/", ctx.fetcher.get_feed.call_args.args[0])
        self.assertEqual(rep["key_findings"][0]["text"], text)
        self.assertEqual(rep["method"]["coverage"][0]["selected"], 1)
        self.assertIn("snapshot", rep["scope"]["freshness"])
        self.assertEqual(rep["sources"][0]["publisher"], "BBC News")

    def test_world_bank_metadata_and_annual_series_in_report_and_exports(self):
        ctx = make_context()
        ctx.providers = [WorldBank()]
        place = {"name": "Nigeria", "id": "NGA"}
        ctx.fetcher.get_json = Mock(side_effect=[[{}, [place]], [{}, [
            {"country": {"value": "Nigeria"}, "countryiso3code": "NGA", "indicator": {"id": "FP.CPI.TOTL.ZG", "value": "Inflation (%)"},
             "value": value, "date": year} for value, year in [(0, "2020"), (None, "2021"), (3.25, "2022")]]]])
        app = create_app(ctx.settings, ctx)
        client = app.test_client()
        client.get("/")
        rid = run_once(ctx, "Inflation in Nigeria 2020 to 2022", "quick", uid=client.get_cookie("ure_uid").value)
        rep = ctx.db.get_run(rid)["report"]
        series = rep["sources"][0]
        self.assertEqual(series["observations"], [{"year": 2022, "value": 3.25}, {"year": 2020, "value": 0}])
        self.assertEqual(series["status"], "verified")
        self.assertIn("date=2020%3A2022", series["url"])
        self.assertEqual(rep["findings"], [])
        self.assertIn("2022: 3.25", report.render_markdown(rep))
        self.assertIn("2020: 0", report.render_text(rep))
        page = client.get("/r/" + rid).get_data(as_text=True)
        self.assertIn("3.25", page)
        self.assertIn("Provider coverage", page)

    def test_country_match_and_specific_indicator(self):
        self.assertEqual(countries("South Sudan and Nigeria", [{"name":"Sudan", "id":"SDN"},
            {"name":"South Sudan", "id":"SSD"}, {"name":"Nigeria", "id":"NGA"}]), ["SSD","NGA"])
        self.assertEqual(indicator_codes("GDP per capita and inflation"), ["NY.GDP.PCAP.CD","FP.CPI.TOTL.ZG"])

    def test_news_failure_and_undated_results_are_visible(self):
        ctx = make_context()
        ctx.providers = [GDELT(), Mwmbl()]
        def json(url, *args, **kwargs):
            if url == GDELT.base:
                raise ProviderError("HTTP 429", 429)
            return {"results": [{"title": "Arsenal news", "url": "https://example.org/news"}]}
        ctx.fetcher.get_json = json
        rep = ctx.db.get_run(run_once(ctx, "Arsenal news", mode="quick"))["report"]
        self.assertIn("No cited passage", rep["scope"]["freshness"])
        self.assertEqual(rep["method"]["failures"], {"GDELT": 1})
        self.assertIn(rep["scope"]["freshness"], report.render_text(rep))
        self.assertIn("Provider coverage", report.render_markdown(rep))
        self.assertNotIn("OpenAlex", " ".join(rep["limitations"]))

    def test_later_round_can_use_capacity_after_full_first_round(self):
        ctx = make_context()
        ctx.providers = [Mwmbl()]
        ctx.settings.modes["deep"].update(fetch=6)
        def results(url, params, **kwargs):
            suffix = "expanded" if "ocean" in params["q"] else "initial"
            return {"results": [{"url": f"https://example.org/{suffix}/{n}", "title": "Coral reef studies",
                                 "content": "Global ocean warming patterns"} for n in range(6)]}
        ctx.fetcher.get_json = results
        rep = ctx.db.get_run(run_once(ctx, "coral reef", mode="deep"))["report"]
        self.assertEqual(rep["method"]["rounds"], 2)
        self.assertEqual(rep["method"]["searches"]["Mwmbl"], 4)
        self.assertEqual(len(rep["sources"]), 6)
        self.assertTrue(any("/expanded/" in s["url"] for s in rep["sources"]))
        self.assertFalse(rep["findings"])

    def test_headlines_only_use_feeds(self):
        an = understand.analyze("What is the latest news?")
        self.assertEqual(search.select_providers([Mwmbl(), GDELT()], an), [])
        selected = search.select_providers(make_context().providers, an)
        self.assertTrue(all(isinstance(p, NewsFeed) for p in selected))
        self.assertTrue({"BBC News", "Al Jazeera", "The Guardian", "UN News", "France 24", "NPR", "Sky News"}
                        <= {p.name for p in selected})

    def test_malformed_web_record_does_not_discard_good_results(self):
        rows = [{"title": [1], "url": "https://example.org/invalid"},
                {"title": "Valid", "url": "https://example.org/valid", "content": [1]}]
        got = Mwmbl().parse(rows, 10)
        self.assertEqual([(c.title, c.snippet) for c in got], [("Valid", "")])
