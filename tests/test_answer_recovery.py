"""Regression checks for explanatory queries, source discovery and partial reports."""
import json
import unittest
from unittest.mock import Mock

from bs4 import BeautifulSoup

from tests.fixtures import make_context, run_once
from ure import llm, pipeline, report, search, textutil, understand
from ure.net import FetchResult
from ure.providers import Candidate, Mwmbl, Wikipedia
from ure.web import create_app


class ExplanationTests(unittest.TestCase):
    def test_origins_are_distinct_from_the_subject(self):
        q = "how did the christmas colours red and white come about"
        an = understand.analyze(q)
        self.assertEqual(an["intent"], "origin")
        self.assertEqual(set(an["terms"]), {"christmas", "color", "red", "white"})
        plan = understand.plan(an, make_context().settings.modes["standard"])
        queries = [d["queries"][0] for d in plan]
        self.assertIn("christmas colors red white", queries)
        self.assertIn("christmas colors history", queries)
        self.assertIn("christmas colours red white", queries)
        self.assertEqual(understand.analyze("Where did the printing press come from?")["search_text"], "printing press")
        self.assertEqual(understand.analyze("Why do onions make you cry?")["search_text"], "onions cry")
        self.assertEqual(textutil.term_set("behavioural centres"), textutil.term_set("behavioral centers"))
        candy = Candidate("Wikipedia", "Sixlets", abstract="Candies come in red and white colors. A Christmas variation is available.")
        film = Candidate("Crossref", "Three Colours Red, White and Blue")
        article = Candidate("Web", "A history of Christmas colors", snippet="How red and white became traditional.")
        self.assertGreater(search.relevance(article, an), search.relevance(candy, an))
        self.assertFalse(search.relevance(film, an))

    def test_named_followup_uses_actual_reference_text_and_reads_publisher(self):
        ctx = make_context()
        ctx.providers = [Wikipedia(), Mwmbl()]
        passage = "The sky appears blue because the air scatters shorter wavelengths of light."
        wiki = "Rayleigh scattering explains why the sky appears blue in daylight."
        urls = []
        def index(url, params, **kwargs):
            if "wikipedia" in url:
                return {"query": {"pages": [{"title": "Rayleigh scattering", "extract": wiki}]}}
            urls.append(params["q"])
            if "Rayleigh scattering" in params["q"]:
                return {"results": [{"title": "Why Rayleigh scattering makes the sky blue",
                                     "url": "https://lab.example.org/article", "content": "Unverified preview."}]}
            return {}
        ctx.fetcher.get_json = index
        ctx.fetcher.fetch_document = Mock(return_value=FetchResult(True, "", 200, "html", passage))
        rep = ctx.db.get_run(run_once(ctx, "Why is the sky blue?"))["report"]
        self.assertTrue(any("Rayleigh scattering" in q for q in urls))
        self.assertLessEqual(len(urls), Mwmbl.max_queries)
        self.assertIn(passage, [f["text"] for f in rep["findings"]])
        self.assertNotIn("Unverified preview", json.dumps(rep["writeup"]))

    def test_context_keeps_the_antecedent_and_rejects_promotional_text(self):
        first = "Water droplets bend light into different bands of colour."
        next_sentence = "This happens because different wavelengths travel at different speeds."
        text = "Read on to learn why water droplets bend light. " + first + " " + next_sentence
        an = understand.analyze("Why do water droplets bend light?")
        found = pipeline.extract_findings(text, an["terms"], {}, ["d1"], 3, pattern=search.explanation_pattern(an))
        self.assertEqual(found[0]["text"], first + " " + next_sentence)
        self.assertFalse(any("Read on" in f["text"] for f in found))

    def test_redirect_and_article_do_not_count_as_two_sources(self):
        an = understand.analyze("What is the capital of Nigeria?")
        entry = Candidate("Wikipedia", "Abuja", "https://en.wikipedia.org/wiki/Abuja",
                          abstract="Abuja is the capital city of Nigeria.", kind="encyclopedia")
        alias = Candidate("Mwmbl", "Abuja - Wikipedia", "https://en.wikipedia.org/wiki/Capital_of_Nigeria",
                          snippet=entry.abstract, kind="web")
        pool = {c.key(): c for c in [alias, entry]}
        self.assertEqual(search.ranked(pool, set(), an, 2), [entry])

    def test_origin_prefers_documented_history_over_a_description(self):
        an = understand.analyze("How did the black and white pattern come about?")
        example = "Printers first used the black and white pattern in illustrated books [S2]."
        article = {"answer": "The black and white pattern has strong contrast [S1].",
                   "sections": [{"heading": "Print history", "paragraphs": [example]}]}
        llm.focus_lead(article, an)
        self.assertTrue(article["answer"].startswith(example))
        self.assertNotIn("Print history", json.dumps(article))

    def test_rejected_intro_preserves_later_citations(self):
        records = [{"id": "S1", "date": "", "annual_data": [], "passages": ["Wind transports sand."]}]
        result = llm.parse_article("Unsupported opening [S8].\n## Dunes\nWind carries sand [S1].", records)
        self.assertEqual(result["answer"], "Wind carries sand [S1].")
        self.assertNotIn("S8", str(result))

    def test_direct_explanation_can_lead_without_duplication(self):
        an = understand.analyze("Why is the sky blue?")
        fact = "The sky appears blue because air scatters short wavelengths [S2]."
        article = {"answer": "Light travels in waves [S1].",
                   "sections": [{"heading": "Scattering", "paragraphs": [fact]}]}
        llm.focus_lead(article, an)
        self.assertTrue(article["answer"].startswith(fact))
        self.assertEqual(json.dumps(article).count(fact), 1)
        self.assertFalse(article["sections"])


class PartialReportTests(unittest.TestCase):
    def test_writer_declines_but_real_evidence_comes_first_in_report_and_exports(self):
        ctx = make_context(llm=Mock(enabled=True))
        ctx.llm.write.return_value = {"insufficient": True}
        client = create_app(ctx.settings, ctx).test_client()
        client.get("/")
        rid = run_once(ctx, uid=client.get_cookie("ure_uid").value)
        rep = ctx.db.get_run(rid)["report"]
        article = rep["writeup"]
        self.assertEqual(article["kind"], "partial")
        self.assertIn("[S", article["answer"])
        self.assertTrue(any(f["text"] in article["answer"] for f in rep["findings"]))
        self.assertIn("definitive", article["note"])
        for rendered in (report.render_text(rep), report.render_markdown(rep)):
            self.assertLess(rendered.index(article["answer"]), rendered.index(article["note"]))
        soup = BeautifulSoup(client.get("/r/" + rid).data, "html.parser")
        self.assertTrue(soup.select_one(".lead-answer [data-sid]"))
        self.assertIn("definitive", soup.select_one(".writer-note").text)

    def test_unreadable_links_remain_leads_with_a_new_search(self):
        ctx = make_context()
        ctx.providers = [Mwmbl()]
        ctx.fetcher.get_json = Mock(return_value={"results": [{"title": "History of glassmaking",
            "content": "This unverified preview must never become an answer.", "url": "https://example.org/x"}]})
        client = create_app(ctx.settings, ctx).test_client()
        client.get("/")
        rid = run_once(ctx, "Where did glassmaking originate?", uid=client.get_cookie("ure_uid").value)
        article = ctx.db.get_run(rid)["report"]["writeup"]
        self.assertNotIn("unverified preview", json.dumps(article))
        self.assertNotIn("[S", article["answer"])
        self.assertIn("glassmaking", article["suggested_query"])
        soup = BeautifulSoup(client.get("/r/" + rid).data, "html.parser")
        self.assertEqual(soup.select_one('.writeup input[name=query]')["value"], article["suggested_query"])
