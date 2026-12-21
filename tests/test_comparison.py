"""Ranking, grounded follow-up searches and fast repeated reports."""
import io
import unittest
from unittest.mock import patch

from tests.fixtures import run_once
from tests.test_writing import example_writer, hosted
from ure import comparison, llm, pipeline, report, search, textutil, understand
from ure.config import BASE_MODES
from ure.providers import Candidate


class RankingTests(unittest.TestCase):
    def test_search_for_evidence_instead_of_background(self):
        an = understand.analyze("Who is the strongest warrior in the ancient world?")
        dirs = understand.plan(an, BASE_MODES["standard"])
        self.assertTrue(any("strength" in d["queries"][0] for d in dirs))
        self.assertFalse(search.relevance(Candidate("Crossref", "Women in the ancient world"), an))
        self.assertFalse(search.relevance(Candidate("Crossref", "Ancient warrior pottery"), an))
        self.assertIn("criterion", llm.guidance(an))
        self.assertIsNone(understand.analyze("How does strength training work?")["ranking"])

    def test_uneven_comparisons_keep_sources_about_the_shorter_name(self):
        an = understand.analyze("Compare coffee and Japanese green tea")
        self.assertGreater(search.relevance(Candidate("Mwmbl", "Coffee"), an), 0)
        self.assertEqual(comparison.subject_terms("Coffee", an["compare"]), {"coffee"})
        self.assertFalse(comparison.subject_terms("Tea", an["compare"]))

    def test_discovery_is_driven_by_provider_results(self):
        spec = understand.analyze("Who is the fastest runner in history?")["ranking"]
        bio = Candidate("Wikipedia", "Example Runner", abstract=(
            "Example Runner is an athlete who won a race in her home town. "
            "She set a national speed record in the final sprint."))
        game = Candidate("Wikipedia", "Example Hero", abstract=(
            "He is a video game runner who can sprint at incredible speed."))
        for c in (game, bio):
            c.directions.add("d2")
        pool = {c.key(): c for c in (game, bio)}
        leads = comparison.followups(pool, [{"id": "d2", "label": "Results"}], spec)
        self.assertEqual(leads, [bio])
        self.assertEqual(bio.focus, "Example Runner")
        found = comparison.passages(bio.abstract, bio.focus, spec, "d2")
        self.assertTrue(any("sprint" in f["text"] for f in found))
        self.assertTrue(all(f["text"] in bio.abstract for f in found))
        self.assertFalse(comparison.passages("The athlete won a race at record speed.", bio.focus, spec, "d2"))
        self.assertFalse(comparison.passages("Example Runner attended a local school throughout her childhood.", bio.focus, spec, "d2"))

    def test_do_not_give_credit_to_a_wrong_title_or_to_a_snippet(self):
        bio = Candidate("Mwmbl", "Other Name", snippet="Example Runner set a record.")
        self.assertFalse(comparison.match_followup(bio, "Example Runner"))
        pool = {}
        a = Candidate("OpenAlex", "A study of sleep", doi="10.999/a")
        b = Candidate("Crossref", "A study of economics", doi=a.doi)
        pipeline._merge(pool, a, "d1")
        pipeline._merge(pool, b, "d2")
        self.assertFalse(a.title_confirmed)
        pipeline._merge(pool, Candidate("Crossref", a.title, doi=a.doi), "d2")
        self.assertTrue(a.title_confirmed)

    def test_dates_and_writer_formatting(self):
        line = "An athlete (fl. 300 BC) won an event. The record is incomplete."
        self.assertEqual(len(textutil.split_sentences(line)), 2)
        records = [dict(id="S1", date="", passages=[line], annual_data=[])]
        result = llm.parse_article("# Report\n**Short answer:** An athlete won [S1].", records)
        self.assertEqual(result["answer"], "An athlete won [S1].")
        self.assertIsNone(llm.parse_article("Independent accounts confirm the athlete won [S1].", records))
        self.assertIsNone(llm.parse_article("# Report\n**Answer:** An athlete won [S9].", records))

    def test_reuse_is_private_and_depends_on_current_evidence(self):
        ctx = hosted()
        with patch("ure.llm.requests.post", side_effect=example_writer) as post:
            original = ctx.db.get_run(run_once(ctx))["report"]
            again = ctx.db.get_run(run_once(ctx))["report"]
            self.assertEqual(again["writeup"]["answer"], original["writeup"]["answer"])
            self.assertTrue(again["writeup"].get("reused"))
            self.assertEqual(post.call_count, 1)
            run_once(ctx, uid="another-person")
            self.assertEqual(post.call_count, 2)
            ctx.db.delete_all("u" * 20)
            run_once(ctx)
            self.assertEqual(post.call_count, 3)
        self.assertIn("research_seconds", again["method"])
        self.assertIn("writing_seconds", again["method"])

    def test_illustrations_require_two_supported_unmeasured_actions(self):
        spec = understand.analyze("Who is the strongest athlete in history?")["ranking"]
        article = {"kind": "model", "answer": "Ada and Ben are contenders [S1] [S2].", "sections": []}
        sources = [dict(sid="S1", status="verified", focus="Ada"), dict(sid="S2", status="verified", focus="Ben")]
        actions = [dict(sid="S1", text="Ada showed exceptional strength and could lift a barrel."),
                   dict(sid="S2", text="Ben showed great strength and could carry a heavy log.")]
        for line in ["Ben did not have the strength and could carry a log.",
                     "Ben showed his strength and could carry a hundred kilos.",
                     "Someone else showed strength and could lift a box."]:
            comparison.illustrate(article, spec, sources, [actions[0], dict(sid="S2", text=line)])
            self.assertEqual(article["sections"], [])
        comparison.illustrate(article, spec, sources, actions)
        comparison.illustrate(article, spec, sources, actions)
        self.assertEqual(len(article["sections"]), 1)
        paragraph = article["sections"][0]["paragraphs"][0]
        self.assertIn("lifting a barrel [S1]", paragraph)
        self.assertIn("carrying a heavy log [S2]", paragraph)

    def test_new_evidence_requires_a_new_writeup(self):
        ctx = hosted()
        with patch("ure.llm.requests.post", side_effect=example_writer) as post:
            rid = run_once(ctx)
            prior = ctx.db.get_run(rid)["report"]
            prior["findings"][0]["text"] = "This finding was different yesterday."
            ctx.db.save_report(rid, prior, {})
            run_once(ctx)
            self.assertEqual(post.call_count, 2)

    @unittest.skipUnless(report.pdf_available(), "requires optional PDF packages")
    def test_reading_edition_links_and_long_reports(self):
        try:
            from pypdf import PdfReader
        except ImportError:
            self.skipTest("requires pypdf")
        ctx = hosted()
        with patch("ure.llm.requests.post", side_effect=example_writer):
            rep = ctx.db.get_run(run_once(ctx))["report"]
        rep["writeup"]["sections"] *= 12
        pdf = PdfReader(io.BytesIO(report.render_pdf(rep)))
        self.assertGreater(len(pdf.pages), 1)
        text = " ".join(p.extract_text() for p in pdf.pages)
        self.assertIn("THE SHORT ANSWER", text)
        self.assertNotIn("Supporting passages", text)
        self.assertTrue(pdf.pages[0].get("/Annots"))
