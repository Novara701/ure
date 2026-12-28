"""Contract tests for cited narratives using synthetic sources and a fake hosted writer."""
import json
import unittest
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from tests.fixtures import make_context, run_once
from ure import llm, report, understand, writing
from ure.web import create_app


ARTICLE = """Sleep loss can interfere with the consolidation of memory in adults [S2] [S3].

## What happens after learning
The effects of sleep deprivation show up in memory tasks even after a single night without rest [S2].
This sentence has no source. A report mentions a 99 percent improvement [S2].

## Why the estimates differ
A trial measured memory consolidation, while a review described a drop in recall [S2, S3]. The studies used identical measures [S404].

The reported 20 percent drop refers to recall in adults [S3].
"""


def response(text, finish="stop"):
    result = Mock()
    result.json.return_value = {"choices": [{"message": {"content": text}, "finish_reason": finish}]}
    return result


def source_ids(records):
    # Provider arrival order can change the source numbers. Read the actual evidence packet.
    return [next(r["id"] for r in records if phrase in r["title"])
            for phrase in ("memory consolidation in adults", "Memory and sleep loss")]


def example_writer(*args, **kwargs):
    records = json.loads(kwargs["json"]["messages"][1]["content"])["sources"]
    trial, review = source_ids(records)
    return response(ARTICLE.replace("S2", "TRIAL").replace("S3", review).replace("TRIAL", trial))


def hosted():
    return make_context(llm_model="writer", llm_label="Test writer",
                        llm_base_url="https://model.example/v1", llm_key="private-test-value")


class ArticleTests(unittest.TestCase):
    def test_hosted_article_and_prompt(self):
        ctx = hosted()
        with patch("ure.llm.requests.post", side_effect=example_writer) as post:
            rep = ctx.db.get_run(run_once(ctx))["report"]
        self.assertEqual(post.call_count, 1)
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://model.example/v1/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer private-test-value")
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["timeout"], (10, ctx.settings.llm_timeout))
        body = kwargs["json"]
        self.assertFalse(body["stream"])
        self.assertNotIn("chat_template_kwargs", body)
        self.assertGreater(body["max_tokens"], 500)
        payload = json.loads(body["messages"][1]["content"])
        self.assertEqual(payload["question"], rep["query"])
        self.assertTrue(any(r["possible_disagreement"] for r in payload["sources"]))
        self.assertTrue(all(r["passages"] and r["status"] in {"partial", "conflicting", "verified"} for r in payload["sources"]))
        self.assertNotIn("private-test-value", json.dumps(rep))
        article = rep["writeup"]
        self.assertEqual(article["kind"], "model")
        trial, review = source_ids(payload["sources"])
        citations = f"[{trial}] [{review}]"
        self.assertEqual(article["answer"], ARTICLE.splitlines()[0].replace("[S2] [S3]", citations))
        self.assertEqual([s["heading"] for s in article["sections"]], ["What happens after learning", "Why the estimates differ"])
        self.assertEqual(len(article["sections"][1]["paragraphs"]), 2)
        self.assertNotIn("S404", json.dumps(article))
        self.assertNotIn("99 percent", json.dumps(article))
        self.assertNotIn("no source", json.dumps(article))
        self.assertIn(citations, article["sections"][1]["paragraphs"][0])
        for export in (report.render_markdown(rep), report.render_text(rep)):
            self.assertLess(export.index(article["answer"]), export.index("Supporting passages"))
            self.assertEqual(export.count(article["answer"]), 1)
            self.assertIn("Why the estimates differ", export)
            self.assertIn("20 percent drop refers", export)
        if report.pdf_available():
            self.assertTrue(report.render_pdf(rep).startswith(b"%PDF"))

    def test_render_citations_and_legacy_reports(self):
        ctx = hosted()
        client = create_app(ctx.settings, ctx).test_client()
        client.get("/")
        with patch("ure.llm.requests.post", side_effect=example_writer):
            rid = run_once(ctx, uid=client.get_cookie("ure_uid").value)
        html = client.get("/r/" + rid).get_data(as_text=True)
        soup = BeautifulSoup(html, "html.parser")
        expected = source_ids([dict(s, id=s["sid"]) for s in ctx.db.get_run(rid)["report"]["sources"]])
        self.assertEqual([b["data-sid"] for b in soup.select(".lead-answer button")], expected)
        self.assertEqual(len(soup.select(".writeup section")), 2)
        self.assertIn("Why the estimates differ", soup.select_one("#analysis-2").text)
        self.assertNotIn("private-test-value", html)
        self.assertTrue(soup.select_one("#evidence details"))
        rep = ctx.db.get_run(rid)["report"]
        del rep["writeup"]
        ctx.db.save_report(rid, rep, {})
        self.assertNotIn("Test writer", client.get("/r/" + rid).get_data(as_text=True))
        self.assertIn(rep["generated_summary"]["text"], report.render_text(rep))

    def test_rejection_does_not_break_research_or_expose_tokens(self):
        for reply in (response("An answer with no source."), response("Wrong [S409]."),
                      response(ARTICLE, "length"), response("INSUFFICIENT_EVIDENCE")):
            ctx = hosted()
            with patch("ure.llm.requests.post", return_value=reply):
                rep = ctx.db.get_run(run_once(ctx))["report"]
            self.assertNotEqual(rep["writeup"]["kind"], "model")
            self.assertIsNone(rep["generated_summary"])
            self.assertTrue(rep["findings"])
        self.assertEqual(rep["writeup"]["kind"], "insufficient")
        ctx = hosted()
        with patch("ure.llm.requests.post", side_effect=RuntimeError("private-test-value")):
            rid = run_once(ctx)
        self.assertNotIn("private-test-value", json.dumps(ctx.db.events_after(rid)))
        self.assertIn("could not be produced", ctx.db.get_run(rid)["report"]["writeup"]["note"])

    def test_no_evidence_no_api_call(self):
        writer = Mock(enabled=True)
        brief = writing.compose(writer, understand.analyze("empty"), "standard", [], [], Mock())
        self.assertEqual(brief["kind"], "insufficient")
        writer.write.assert_not_called()

    def test_slow_or_rate_limited_writer_preserves_evidence_without_leaking_errors(self):
        for error, message in (
            (llm.requests.ReadTimeout("private-test-value"), "timed out"),
            (llm.requests.HTTPError("private-test-value", response=Mock(status_code=429)), "rate limited"),
            (llm.requests.HTTPError("private-test-value", response=Mock(status_code=401)), "declined access"),
        ):
            ctx = hosted()
            with patch("ure.llm.requests.post", side_effect=error):
                rid = run_once(ctx)
            rep = ctx.db.get_run(rid)["report"]
            self.assertIn(message, rep["writeup"]["note"])
            self.assertTrue(rep["findings"])
            self.assertNotIn("private-test-value", json.dumps(ctx.db.events_after(rid)))

    def test_data_only_can_support_a_hosted_answer(self):
        ctx = hosted()
        data = self.series()
        with patch("ure.llm.requests.post", return_value=response("Inflation in Nigeria fell to 23.01% in 2025 [S1].")) as post:
            result = writing.compose(ctx.llm, understand.analyze("Nigeria inflation"), "quick", [data], [], Mock())
        self.assertEqual(result["kind"], "model")
        self.assertIn("23.011", post.call_args.kwargs["json"]["messages"][1]["content"])

    @staticmethod
    def series():
        return {"title": "Nigeria: Inflation, consumer prices (annual %)", "type": "Dataset",
                "retrieval": "Annual data", "sid": "S1", "status": "verified",
                "observations": [{"year": 2025, "value": 23.011}, {"year": 2024, "value": 33.24},
                                 {"year": 2023, "value": 24.66}]}

    def test_data_brief_explains_direction_and_extremes(self):
        result = writing.compose(Mock(enabled=False), understand.analyze("Nigeria inflation"), "quick",
                                 [self.series()], [], Mock())
        self.assertIn("fell by 10.23 percentage points", result["answer"])
        self.assertIn("23.01% in 2025 [S1]", result["answer"])
        self.assertIn("33.24% in 2024", result["sections"][0]["paragraphs"][0])

    def test_untrusted_content_cannot_add_citations_or_unknown_figures(self):
        passage = "Study participants reported better recall after a full night of sleep in a quiet setting."
        records = [{"id": "S1", "date": "2025", "passages": [passage], "annual_data": []}]
        for bad in ("Recall improved [S1] [S9].", "Recall improved 8% [S1].", "Completely unrelated [S1].",
                    "Recall improved <script> [S1].", passage[:-1] + " [S1]."):
            self.assertIsNone(llm.parse_article(bad, records), bad)
        self.assertEqual(llm.validate_summary("Recall improved. [S1] No citation.", {"S1"}), "Recall improved [S1].")

    def test_original_text_preserves_qualifications(self):
        lead = "The comparison found a consistent effect in the group of healthy adults."
        caveat = "The authors could not establish a causal relationship."
        self.assertEqual(writing.surrounding_text(lead + " " + caveat, [{"text": lead}]), [caveat])

    def test_story_intent_and_depth(self):
        an = understand.analyze("Tell me the story of the fall of Rome")
        self.assertTrue(an["story"])
        self.assertNotIn("story", an["search_text"])
        self.assertIn("chronological", llm.guidance(an))
        self.assertIn("side by side", llm.guidance(understand.analyze("Compare A and B")))
        self.assertGreater(llm.DEPTH["deep"][2], llm.DEPTH["quick"][2])

    def test_protect_key_on_plain_http(self):
        ctx = hosted()
        ctx.settings.llm_base_url = "http://model.example/v1"
        with patch("ure.llm.requests.post") as post:
            with self.assertRaises(ValueError):
                ctx.llm._chat("system", "user", 4)
        post.assert_not_called()

    def test_nvidia_qwen_reserves_the_generation_budget_for_the_answer(self):
        ctx = hosted()
        ctx.settings.llm_base_url = "https://integrate.api.nvidia.com/v1"
        ctx.settings.llm_model = "qwen/qwen4-35b-a3b"
        with patch("ure.llm.requests.post", return_value=response(ARTICLE)) as post:
            self.assertEqual(ctx.llm._chat("system", "user", 650), ARTICLE)
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertFalse(body["stream"])
        self.assertEqual(body["max_tokens"], 650)
        self.assertEqual(post.call_args.kwargs["headers"]["Accept"], "application/json")
