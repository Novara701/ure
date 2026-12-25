"""Regression tests for conversational requests, year coverage and grounded answers."""
import datetime as dt
import json
import runpy
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from tests.fixtures import make_context, run_once
from ure import llm, report, search, understand, writing, year_review
from ure.providers import Candidate, InternetArchive, StackExchange, Tavily, Wikipedia
from ure.web import create_app

QUESTION = "Everything that happened in 2026, let it be very detailed and encompassing, comprehensive"
CALENDAR = """
== Events ==
=== January ===
January 3
A national library opened its collections to the public for the first time.
January 4 – A new passenger railway linked the country's two largest cities.
=== June ===
12 June – A team of astronomers published the first images from its new telescope.
June 20 – A delegation is scheduled to sign a trade accord with the island.
=== December ===
December 29 – A science museum opened after an extensive refurbishment.
== Scheduled events ==
January 6 – A test flight was announced for the following calendar year.
"""


class LimitTests(unittest.TestCase):
    def test_direct_local_launch_and_public_binding(self):
        app = Mock()
        for host, explicit, expected in [("127.0.0.1", "", 0), ("0.0.0.0", "", 12), ("127.0.0.1", "2", 2)]:
            env = {"URE_RATE_RUNS": explicit, "URE_HOST": host, "URE_TRUST_PROXY": "0"}
            with patch.dict("os.environ", env), patch("ure.web.create_app", return_value=app) as create:
                runpy.run_path(str(Path(__file__).parents[1] / "run.py"), run_name="__main__")
                self.assertEqual(create.call_args.args[0].rate_runs, expected)

    def test_repeated_searches_and_retry_state(self):
        ctx = make_context(rate_runs=0, rate_window=60)
        ctx.start = Mock()
        c = create_app(ctx.settings, ctx).test_client()
        form = BeautifulSoup(c.get("/").data, "html.parser")
        data = {"query": QUESTION, "mode": "deep", "csrf": form.select_one("[name=csrf]")["value"]}
        for _ in range(10):
            self.assertEqual(c.post("/research", data=data).status_code, 303)
        ctx.settings.rate_runs = 1
        with patch("ure.web.time.monotonic", return_value=100):
            self.assertEqual(c.post("/research", data=data).status_code, 303)
        with patch("ure.web.time.monotonic", return_value=142.4):
            r = c.post("/research", data=data)
            self.assertEqual(r.status_code, 429)
            self.assertEqual(r.headers["Retry-After"], "18")
            page = BeautifulSoup(r.data, "html.parser")
            self.assertEqual(page.select_one("#q").get_text(), QUESTION)
            self.assertEqual(page.select_one("[name=mode]:checked")["value"], "deep")
        with patch("ure.web.time.monotonic", return_value=160):
            self.assertEqual(c.post("/research", data=data).status_code, 303)


class AnnualTests(unittest.TestCase):
    def test_review_uses_elapsed_year_and_preserves_named_topics(self):
        an = understand.analyze(QUESTION)
        self.assertEqual(an["review_year"], 2026)
        self.assertFalse(an["needs_current"])
        self.assertEqual(an["query"], QUESTION)
        plans = understand.plan(an, {"directions": 4})
        self.assertEqual(len(plans), 4)
        self.assertNotIn("comprehensive", json.dumps(plans))
        for query in ("What happened in 1999?", "1999 in review", "Give me a comprehensive overview of 1999"):
            self.assertEqual(understand.analyze(query)["review_year"], 1999)
        for query in ("Who won the 2022 World Cup?", "What happened in Ghana in 2022?",
                      "Compare 2023 and 2024", "What happened in July 2023?", "What will happen in 2099?"):
            self.assertNotIn("review_year", understand.analyze(query))
        self.assertEqual(understand.analyze("What is photosynthesis? Please make it detailed")["terms"], ["photosynthesi"])

    def test_two_date_formats_and_no_future_or_scheduled_entries(self):
        dates = list(year_review.dated_lines(CALENDAR, 2025, dt.date(2025, 7, 1)))
        selected = year_review.sample(dates, 8)
        self.assertEqual([(d.month, d.day) for d, _ in selected], [(1, 3), (1, 4), (6, 12)])
        self.assertEqual(list(year_review.dated_lines("February 31 – Invalid date", 2025, dt.date.today())), [])

    def test_on_this_day_references_are_discovery_only(self):
        html = """<title>Historical events in March 2020</title>
        <li class="event"><a class="date">Mar 11</a>Schools in the area changed their opening dates for the first time.
        <a class="ref" href="https://example.org/article" title="Original report">[1]</a></li>
        <li class="event"><a class="date">Mar 20</a>The second event must not be included before the cutoff date.</li>"""
        results = year_review.OnThisDay().parse(html, "https://example.org/march", 2020, 3, dt.date(2020,3,15), 5)
        self.assertEqual(len(results[0].events), 1)
        self.assertNotIn("[1]", results[0].events[0][1])
        self.assertFalse(results[1].events or results[1].abstract)

    def test_full_pipeline_with_only_a_calendar_and_no_usable_writer(self):
        ctx = make_context()
        ctx.providers = [Wikipedia()]
        def response(url, params, **kwargs):
            return {"query": {"pages": [{"title": params["titles"], "extract": CALENDAR}]}}
        ctx.fetcher.get_json = response
        ctx.llm = Mock(enabled=True)
        ctx.llm.write.return_value = {"insufficient": True}
        result = ctx.db.get_run(run_once(ctx, "What happened in 2020?"))["report"]
        self.assertNotIn("past week", result["scope"]["freshness"])
        self.assertEqual(result["writeup"]["kind"], "timeline")
        self.assertIn("library", result["writeup"]["answer"])
        self.assertIn("astronomers", report.render_text(result))
        self.assertIn("[S1]", report.render_markdown(result))
        self.assertNotIn("scheduled to sign", str(result["findings"]))
        self.assertTrue(report.render_pdf(result).startswith(b"%PDF"))
        self.assertIn("2020-12-31", llm.guidance(understand.analyze("2020 in review")))


class BroaderSearchTests(unittest.TestCase):
    def test_fact_outranks_ambiguous_word_matches(self):
        an = understand.analyze("What is the capital of Nigeria?")
        fact = "Abuja is the capital city of Nigeria."
        entry = Candidate("Wikipedia", "Abuja", abstract=fact, kind="encyclopedia")
        other = Candidate("OpenAlex", "Capital structure in Nigeria")
        self.assertGreater(search.relevance(entry, an), search.relevance(other, an))
        ctx = make_context()
        ctx.providers = [Wikipedia()]
        ctx.fetcher.get_json = Mock(return_value={"query": {"pages": [{"title": "Abuja", "extract": fact}]}})
        rep = ctx.db.get_run(run_once(ctx, an["query"], "quick"))["report"]
        self.assertIn("Abuja", rep["writeup"]["answer"])
        self.assertIn("[S1]", rep["writeup"]["answer"])
        self.assertFalse(writing._direct_fact(an, [{"sid":"S1", "status":"partial"}],
                                             [{"sid":"S1", "text":fact}]))
        self.assertFalse(search.relevance(Candidate("Example", "Other results for 2021"),
                                          understand.analyze("Nigeria in 2021")))

    def test_provider_routing_and_secrets(self):
        providers = make_context(tavily_key="secret-test").providers
        def names(q):
            return {p.name for p in search.select_providers(providers, understand.analyze(q))}
        self.assertIn("Stack Overflow", names("How do I sort a Python list?"))
        self.assertNotIn("Stack Overflow", names("What is photosynthesis?"))
        self.assertIn("Internet Archive", names("History of the printing press"))
        self.assertIn("Tavily", names("What is photosynthesis?"))
        f = Mock()
        f.s.tavily_key = "secret-test"
        f.get_json.return_value = {"results":[{"title":"Test", "url":"https://example.org", "content":"Preview"}]}
        c = Tavily().search(f, "new question", 5)[0]
        self.assertEqual(c.abstract, "")
        self.assertNotIn("secret-test", str(f.get_json.call_args.kwargs["body"]))
        self.assertEqual(f.get_json.call_args.kwargs["headers"]["Authorization"], "Bearer secret-test")
        f.get_json.return_value = {"response":{"docs":[{"title":"Test", "identifier":"record"}]}}
        self.assertEqual(InternetArchive().search(f, "history", 3)[0].url, "https://archive.org/details/record")
        f.get_json.return_value = {"items":[{"accepted_answer_id":7, "title":"Test", "link":"https://stackoverflow.com/questions/1"}]}
        self.assertEqual(len(StackExchange().search(f, "python", 3)), 1)

    def test_year_publisher_links_are_about_events_not_just_the_year(self):
        f = Mock()
        f.get_json.return_value = {"parse": {"text": """<cite>
            <a class="external text" href="https://press.test/a">Space telescope reveals distant planets</a>
            <a class="external text" href="https://store.test/b">Buy tickets for 2020</a></cite>"""}}
        refs = Wikipedia().references(f, "2020", {"2020"}, 6, ["A new space telescope observed distant planets."])
        self.assertEqual([r.url for r in refs], ["https://press.test/a"])
        an = understand.analyze("What happened in 2020?")
        self.assertGreater(search.relevance(refs[0], an), 0)
        self.assertFalse(search.relevance(Candidate("Index", "2020 Sports Event Calendar - Bet on upcoming events"), an))

    def test_follow_publisher_references_without_citing_link_text(self):
        f = Mock()
        f.get_json.return_value = {"parse":{"text":"""<cite>
          <a class="external text" href="https://one.test/a">A detailed history of Abuja</a>
          <a class="external text" href="javascript:alert(1)">Another history of Abuja</a>
          <a class="external text" href="https://two.test/b">An unrelated record</a></cite>"""}}
        refs = Wikipedia().references(f, "Abuja", {"abuja"}, 6)
        self.assertEqual([r.url for r in refs], ["https://one.test/a"])
        self.assertFalse(refs[0].abstract)
        self.assertNotEqual(refs[0].provider, "Wikipedia")
