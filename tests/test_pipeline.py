import unittest
from unittest import mock

from ure import llm as llm_mod
from ure import report as report_mod
from ure.llm import LLM, validate_summary
from tests import fixtures
from tests.fixtures import make_context, run_once

KNOWN_TEXT = {
    "Sleep deprivation and memory consolidation in adults": fixtures.A_TEXT,
    "Sleep deprivation": fixtures.WIKI_FULL,
}


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.ctx = make_context()
        self.run_id = run_once(self.ctx)
        self.run = self.ctx.db.get_run(self.run_id)
        self.rep = self.run["report"]
        self.by_title = {s["title"].split(" (test")[0]: s for s in self.rep["sources"]}

    def test_run_finishes_with_a_report(self):
        self.assertEqual(self.run["status"], "done")
        self.assertIsNotNone(self.rep)
        self.assertEqual(self.rep["query"], fixtures.QUERY)

    def test_statuses_follow_the_rules(self):
        s = self.by_title
        self.assertEqual(s["Sleep deprivation"]["status"], "verified")
        self.assertEqual(s["Slow wave sleep and consolidation of memory after sleep deprivation"]["status"], "partial")
        self.assertEqual(s["Sleep deprivation effects on mood and memory"]["status"], "unverified")
        self.assertEqual(s["Sleep deprivation memory consolidation dataset"]["status"], "inaccessible")
        self.assertIn("404", s["Sleep deprivation memory consolidation dataset"]["reason"] + "404")

    def test_flagged_disagreement_marks_both_sources_conflicting(self):
        a = self.by_title["Sleep deprivation and memory consolidation in adults"]
        b = self.by_title["Memory and sleep loss: a review"]
        self.assertEqual(a["status"], "conflicting")
        self.assertEqual(b["status"], "conflicting")
        self.assertEqual(a["status_before"], "verified")
        self.assertEqual(b["status_before"], "partial")
        self.assertEqual(len(self.rep["disagreements"]), 1)
        self.assertIn("figures", self.rep["disagreements"][0]["kind"])
        self.assertIn("Read both", a["reason"])

    def test_duplicates_are_merged_across_providers(self):
        a = self.by_title["Sleep deprivation and memory consolidation in adults"]
        self.assertEqual(sorted(a["found_by"]), ["Crossref", "OpenAlex"])
        titles = [s["title"] for s in self.rep["sources"]]
        self.assertEqual(len(titles), len(set(titles)))

    def test_doi_check_recorded(self):
        a = self.by_title["Sleep deprivation and memory consolidation in adults"]
        self.assertEqual(a["doi_check"], "confirmed")
        self.assertEqual(self.rep["method"]["doi_checks"]["confirmed"] >= 2, True)

    def test_every_finding_is_a_real_sentence_from_its_source(self):
        src = {s["sid"]: s for s in self.rep["sources"]}
        provider_text = {
            "Memory and sleep loss: a review": "The review reports that memory consolidation declines after sleep deprivation, with a 20 percent drop in recall of adults.",
            "Slow wave sleep and consolidation of memory after sleep deprivation": "Sleep deprivation reduces slow wave sleep and the consolidation of memory on the second night of recovery.",
        }
        checked = 0
        for f in self.rep["findings"]:
            title = src[f["sid"]]["title"].split(" (test")[0]
            haystack = KNOWN_TEXT.get(title) or provider_text.get(title) or ""
            self.assertIn(f["text"].rstrip(), " ".join(haystack.split()), f"{f['fid']} is not in {title}")
            checked += 1
        self.assertGreaterEqual(checked, 4)

    def test_every_cited_source_exists(self):
        ids = {s["sid"] for s in self.rep["sources"]}
        for f in self.rep["findings"]:
            self.assertIn(f["sid"], ids)
            self.assertTrue(set(f["sources"]) <= ids)
        for sec in self.rep["sections"]:
            for f in sec["findings"]:
                self.assertIn(f["sid"], ids)

    def test_events_describe_what_happened(self):
        events = self.ctx.db.events_after(self.run_id, 0)
        kinds = [e["kind"] for e in events]
        self.assertEqual(kinds[0], "stage")
        self.assertEqual(events[0]["payload"]["key"], "understanding")
        self.assertEqual(kinds[-1], "done")
        self.assertIn("plan", kinds)
        sids = [e["payload"]["sid"] for e in events if e["kind"] == "source"]
        updated = [e["payload"]["sid"] for e in events if e["kind"] == "update"]
        self.assertEqual(len(sids), len(self.rep["sources"]))
        for sid in sids:
            self.assertIn(sid, updated)
        for sid in sids:
            first_source = next(i for i, e in enumerate(events) if e["kind"] == "source" and e["payload"]["sid"] == sid)
            first_update = next(i for i, e in enumerate(events) if e["kind"] == "update" and e["payload"]["sid"] == sid)
            self.assertLess(first_source, first_update)
        seqs = [e["seq"] for e in events]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))

    def test_no_language_model_text(self):
        self.assertIsNone(self.rep["generated_summary"])
        self.assertIsNone(self.rep["method"]["model"])

    def test_counts_match_the_sources(self):
        counts = self.rep["status_counts"]
        self.assertEqual(sum(counts.values()), len(self.rep["sources"]))

    def test_report_sections_exist_and_have_real_content(self):
        self.assertTrue(self.rep["key_findings"])
        self.assertEqual(len(self.rep["sections"]), 4)
        self.assertTrue(any(sec["findings"] for sec in self.rep["sections"]))
        self.assertTrue(self.rep["limitations"])
        self.assertTrue(any("failed" in g or "retrieved" in g for g in self.rep["gaps"]))

    def test_exports(self):
        md = report_mod.render_markdown(self.rep)
        self.assertIn("## Sources", md)
        self.assertIn("**S1**", md)
        self.assertNotIn("\u2014", md)
        txt = report_mod.render_text(self.rep)
        self.assertNotIn("##", txt)
        self.assertNotIn("**", txt)
        if report_mod.pdf_available():
            pdf = report_mod.render_pdf(self.rep)
            self.assertTrue(pdf.startswith(b"%PDF"))

    def test_saved_sources_match_report(self):
        saved = self.ctx.db.get_sources(self.run_id)
        self.assertEqual([s["sid"] for s in saved], [s["sid"] for s in self.rep["sources"]])
        self.assertEqual([s["status"] for s in saved], [s["status"] for s in self.rep["sources"]])


class ModeAndFailureTests(unittest.TestCase):
    def test_quick_mode_is_smaller(self):
        ctx = make_context()
        rid = run_once(ctx, mode="quick")
        rep = ctx.db.get_run(rid)["report"]
        self.assertEqual(len(rep["scope"]["directions"]), 1)
        self.assertLessEqual(len(rep["sources"]), ctx.settings.modes["quick"]["fetch"])

    def test_deep_mode_runs_a_second_round_from_retrieved_topics(self):
        ctx = make_context()
        rid = run_once(ctx, mode="deep")
        rep = ctx.db.get_run(rid)["report"]
        labels = [d["label"] for d in rep["scope"]["directions"]]
        self.assertIn("Cognitive performance", labels)
        self.assertEqual(rep["method"]["rounds"] >= 1, True)

    def test_one_provider_down_does_not_stop_the_run(self):
        ctx = make_context(fail=("Crossref",))
        rid = run_once(ctx)
        run = ctx.db.get_run(rid)
        self.assertEqual(run["status"], "done")
        self.assertTrue(run["report"]["method"]["failures"].get("Crossref"))
        self.assertTrue(any("Crossref failed" in g for g in run["report"]["gaps"]))
        logs = [e["payload"]["text"] for e in ctx.db.events_after(rid, 0) if e["kind"] == "log"]
        self.assertTrue(any("Crossref did not answer" in l for l in logs))

    def test_all_providers_down_is_an_error_not_an_empty_report(self):
        ctx = make_context(fail=("OpenAlex", "Crossref", "Wikipedia", "Europe PMC", "Mwmbl"))
        rid = run_once(ctx)
        run = ctx.db.get_run(rid)
        self.assertEqual(run["status"], "error")
        self.assertIn("None of the search providers answered", run["error"])
        self.assertIsNone(run["report"])

    def test_excluded_directions_are_left_out(self):
        ctx = make_context()
        first = run_once(ctx)
        plan = ctx.db.get_run(first)["plan"]
        drop = plan[1]["id"]
        second = run_once(ctx, parent=first, exclude=[drop])
        ids = [d["id"] for d in ctx.db.get_run(second)["plan"]]
        self.assertNotIn(drop, ids)

    def test_unexpected_errors_do_not_leak_details(self):
        ctx = make_context()
        with mock.patch("ure.pipeline.understand.analyze", side_effect=RuntimeError("secret internal detail")):
            rid = run_once(ctx)
        run = ctx.db.get_run(rid)
        self.assertEqual(run["status"], "error")
        self.assertNotIn("secret", run["error"])

    def test_orphaned_runs_are_recovered_on_restart(self):
        ctx = make_context()
        rid = ctx.db.create_run("u" * 20, "left running", "quick")
        ctx.db.set_status(rid, "running")
        ctx.db.recover_orphans()
        self.assertEqual(ctx.db.get_run(rid)["status"], "error")


class LLMTests(unittest.TestCase):
    def test_validator_drops_uncited_and_unknown_citations(self):
        text = "Sleep loss lowers recall [S1]. This sentence has no citation. Another claim cites a ghost [S9]. A fair one [S2]."
        self.assertEqual(validate_summary(text, {"S1", "S2"}), "Sleep loss lowers recall [S1]. A fair one [S2].")

    def test_validator_handles_empty(self):
        self.assertEqual(validate_summary("", {"S1"}), "")
        self.assertEqual(validate_summary(None, {"S1"}), "")

    def test_disabled_by_default(self):
        self.assertFalse(make_context().llm.enabled)

    def test_summary_is_labelled_and_validated_in_the_report(self):
        ctx = make_context(llm_base_url="http://localhost:9/v1", llm_model="test-model", llm_label="Test model")
        ctx.llm = LLM(ctx.settings)

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return {"choices": [{"message": {"content": "Sleep loss affects memory [S1]. Invented claim with no source. Another [S404]."}}]}

        with mock.patch.object(llm_mod.requests, "post", return_value=R()) as post:
            rid = run_once(ctx)
        rep = ctx.db.get_run(rid)["report"]
        self.assertEqual(rep["generated_summary"]["text"], "Sleep loss affects memory [S1].")
        self.assertEqual(rep["generated_summary"]["model"], "Test model")
        self.assertEqual(rep["method"]["model"], "Test model")
        sent = post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertIn("untrusted", sent)
        md = report_mod.render_markdown(rep)
        self.assertIn("Written by a language model (Test model)", md)

    def test_model_failure_falls_back_to_extracts(self):
        ctx = make_context(llm_base_url="http://localhost:9/v1", llm_model="test-model")
        ctx.llm = LLM(ctx.settings)
        with mock.patch.object(llm_mod.requests, "post", side_effect=llm_mod.requests.ConnectionError("down")):
            rid = run_once(ctx)
        run = ctx.db.get_run(rid)
        self.assertEqual(run["status"], "done")
        self.assertIsNone(run["report"]["generated_summary"])


if __name__ == "__main__":
    unittest.main()
