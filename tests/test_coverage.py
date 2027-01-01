"""Regression tests for complete year reviews and non-redundant report chapters."""
import calendar
import datetime as dt
import unittest
from unittest.mock import Mock

from tests.fixtures import make_context, run_once
from tests.test_resilient_reports import record
from ure import chapters, llm, search, textutil, understand, year_review
from ure.providers import Candidate, Wikipedia


class CoverageTests(unittest.TestCase):
    def test_repeated_commentary_and_new_measurements(self):
        records = [record(1, ["4 May 2024 — Workers closed the railway for tunnel repairs."])]
        article = {"answer": "Workers closed the railway on 4 May [S1]. "
                             "Railway tunnel repairs disrupted services for commuters [S1]. "
                             "The disruption to commuter services followed the railway tunnel repairs [S1]. "
                             "The railway tunnel repairs affected 12 commuter services [S1].",
                   "sections": []}
        result = llm._check_chronology(article, records, (5,))
        self.assertIn("disrupted services", result["answer"])
        self.assertNotIn("followed", result["answer"])
        self.assertIn("12 commuter services", result["answer"])

    def test_introductory_month_does_not_override_the_explicit_day(self):
        article = {"kind": "model", "answer": "In January, the line opened [S1].",
                   "sections": [{"heading": "Events", "paragraphs": [
                       "By mid-February, on 12 February the railway closed [S1]. "
                       "On 3 February workers announced repairs [S2]."]}]}
        year_review.organize(article, {"review_year": 2021, "through": "2021-02-28"}, [], "deep")
        self.assertLess(str(article).index("workers announced"), str(article).index("railway closed"))

    def test_undated_commentary_cannot_migrate_between_events(self):
        records = [record(1, ["4 May 2024 — Workers closed the railway for tunnel repairs.",
                              "8 June 2024 — A museum opened with a new sculpture collection."]),
                   record(2, ["The tunnel repairs required additional shifts for railway workers.",
                              "The parliament debated a new budget."])]
        article = {"answer": "Workers closed the railway on 4 May [S1]. "
                             "The railway workers needed extra shifts for the tunnel repairs [S2]. "
                             "The parliament debated a new budget [S2]. "
                             "The museum opened on 15 May [S1]. "
                             "The collection included a sculpture of the railway [S1].",
                   "sections": []}
        result = llm._check_chronology(article, records, (5, 6))
        self.assertIn("extra shifts", result["answer"])
        self.assertNotIn("parliament", result["answer"])
        self.assertNotIn("sculpture", result["answer"])

    def test_monthly_archive_recovers_missing_month_and_filters_publisher_mentions(self):
        ctx = make_context()
        ctx.providers = [Wikipedia()]
        def get_json(url, params, **kwargs):
            if params["action"] == "query":
                if "titles" not in params:
                    return {}
                days = [f"1 {name} – Votes in Norland determined the new members of council for {name}."
                        for name in list(calendar.month_name)[1:] if name != "March"]
                return {"query": {"pages": [{"title": params["titles"], "extract": "\n".join(days)}]}}
            title = params["page"]
            if title == "Norland":
                html = '<table class="infobox"><tr><th>Demonym</th><td>Norlish</td></tr></table>'
            elif title == "Portal:Current events/March 2024":
                html = """<div class="vevent"><span class="dtstart">2024-03-11</span>
                <div class="description"><ul>
                <li>The Norlish parliament agreed on changes to the national transportation system.</li>
                <li>An unrelated festival took place in another country. <a class="external" href="https://example.org">Norland News</a></li>
                </ul></div></div>"""
            else:
                html = ""
            return {"parse": {"title": title, "text": html}}
        ctx.fetcher.get_json = get_json
        result = ctx.db.get_run(run_once(ctx, "What happened in Norland in 2024?"))["report"]
        writeup = result["writeup"]
        self.assertEqual(writeup["missing_months"], [])
        self.assertIn("Norlish parliament", str(writeup))
        self.assertNotIn("unrelated festival", str(writeup))
        self.assertIn("March 2024 Norland", str(result["scope"]["directions"]))
        self.assertTrue(any("Portal:Current events" in r["title"] for r in result["sources"]))

    def test_missing_month_from_writer_uses_verified_entry_only(self):
        an = {"review_year": 2024, "through": "2024-04-15"}
        findings = [{"sid": "S1", "text": "01 February 2024 — A national assembly opened its first public session."},
                    {"sid": "S2", "text": "04 March 2024 — An unconfirmed account.", "strength": "disputed"},
                    {"sid": "S3", "text": "16 April 2024 — A future event."}]
        article = {"kind": "model", "answer": "In January the district opened a new railway [S1].",
                   "sections": [{"heading": "Events", "paragraphs": [
                       "On 12 April the railway opened a station [S2]. On 3 April a new train arrived [S3]."]}]}
        year_review.organize(article, an, findings, "extensive")
        self.assertEqual(article["missing_months"], ["March"])
        self.assertNotIn("unconfirmed account", str(article))
        self.assertNotIn("future event", str(article))
        self.assertNotIn("May", str(article))
        self.assertIn("public session.” [S1]", str(article))
        self.assertLess(str(article).index("new train"), str(article).index("a station"))

    def test_calendar_candidates_win_slots_for_distinct_months(self):
        an = understand.analyze("What happened in 2024?")
        def item(n, month):
            return Candidate("Wikipedia", f"Record {n}", url=f"https://example.org/{n}",
                             events=[(dt.date(2024, month, 3), "A dated item")])
        pool = {"a": item(1, 1), "b": item(2, 1), "c": item(3, 3)}
        self.assertEqual({c.events[0][0].month for c in search.ranked(pool, set(), an, 2)}, {1, 3})

    def test_missing_month_candidate_never_uses_a_different_year(self):
        f = Mock()
        f.get_json.return_value = {"parse": {"title": "Portal:Current events/April 2024",
            "text": '<div class="vevent"><span class="dtstart">2023-04-11</span><div class="description">'
                    '<li>The committee finally submitted the budget to the government.</li></div></div>'}}
        self.assertEqual(year_review.archive_month(f, 2024, 4, dt.date(2024, 12, 31), [], 4), [])


class DepthTests(unittest.TestCase):
    def test_distinct_cases_and_qualifications_survive_repetition_filter(self):
        lead = "The central railway carried 15 million passengers through the northern district [S1]."
        text = ["Through the northern district the central railway carried 15 million passengers [S2].",
                "The central railway carried 18 million passengers through the northern district [S3].",
                "The central railway did not carry 15 million passengers through the northern district [S4]."]
        article = {"answer": lead, "sections": [{"heading": "Comparison", "paragraphs": text}]}
        chapters.remove_repetition(article)
        self.assertEqual(article["sections"][0]["paragraphs"], text[1:])

    def test_deeper_work_uses_different_sources_per_chapter(self):
        data = [record(i, [f"Research trial {i} included sample group {j}." for j in range(6)])
                for i in range(1, 13)]
        an = understand.analyze("Research papers about language acquisition")
        parts = chapters.plan(an, "extensive", data)
        self.assertEqual(len(parts), 6)
        used = [r["id"] for part in parts for r in part.records]
        self.assertCountEqual(used, [r["id"] for r in data])
        self.assertIn("Methods and results", [part.heading for part in parts])

    def test_search_uses_complete_phrases_across_word_forms(self):
        self.assertEqual(textutil.term_set("size sizes sized sizing"), {"size"})
        self.assertEqual(textutil.term_set("running run"), {"run"})
        candidates = [Candidate("OpenAlex", f"Source {i}", abstract=phrase) for i, phrase in
                      enumerate(["changing prices", "changing price", "changing prices"])]
        directions = understand.expansion(understand.analyze("supply shocks"), candidates, set(), 2, 2)
        self.assertEqual(directions[0]["queries"], ["supply shocks changing prices"])
        self.assertNotIn("chang price", str(directions))

    def test_monthly_instructions_are_not_search_topics(self):
        for query in ("Everything that happened in 2025, month by month", "2025 year in review by month",
                      "Give me a month-by-month breakdown of everything that happened in 2025",
                      "Give me a month by month report of 2025", "Show me 2025 month by month",
                      "2025, month by month", "A month-by-month account of 2025"):
            self.assertEqual(understand.analyze(query)["review_year"], 2025)
        self.assertEqual(understand.analyze("Month by month report for Kenya in 2024")["period"],
                         ("Kenya", 2024))
        self.assertEqual(understand.analyze("What happened in Kenya in 2024 month by month?")["period"],
                         ("Kenya", 2024))
        self.assertEqual(year_review.requested_year("last year", dt.date(2027, 1, 1)), 2026)

    def test_not_every_year_is_a_calendar_request(self):
        for question in ("Who won the league in 2024?", "How did markets perform in 2024?",
                         "Research papers about sports in 2024", "What happened in May 2024?"):
            self.assertFalse(understand.analyze(question).get("period"))

    def test_pdf_preserves_names_and_scientific_symbols_in_both_editions(self):
        import io
        from pypdf import PdfReader
        from ure.report import render_pdf

        ctx = make_context()
        rep = ctx.db.get_run(run_once(ctx))["report"]
        rep["query"] = "Vučić & 李明 < Ξcc⁺ − 1"
        for writeup in [None, dict(kind="model", answer="Ξcc⁺ − 1 [S1].", model="internal",
                                   note="", sections=[])]:
            with self.subTest(article=bool(writeup)):
                rep["writeup"] = writeup
                pdf = PdfReader(io.BytesIO(render_pdf(rep)))
                text = " ".join(page.extract_text() for page in pdf.pages)
                self.assertIn(rep["query"], text)
                self.assertNotIn("■", text)
