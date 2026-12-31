"""Offline tests for recovery across topics, modes and writer failures."""
import calendar
import datetime as dt
import json
import time
import unittest
from unittest.mock import Mock, patch

import requests
from bs4 import BeautifulSoup

from tests.fixtures import make_context, run_once, QUERY
from tests.test_writing import example_writer, hosted
from ure import chapters, llm, search, understand, writing, year_review
from ure.providers import Candidate
from ure.web import create_app


def record(n, passages):
    return dict(id=f"S{n}", title="Coastal research", date="", type="Academic publication",
                status="verified", passages=passages, annual_data=[])


def stream(*parts):
    result = Mock()
    def events(**kwargs):
        for part in parts:
            if isinstance(part, Exception):
                raise part
            msg = {"delta": {"content": part}, "finish_reason": "stop" if not part else None}
            yield b"data: " + json.dumps({"choices": [msg]}).encode()
    result.iter_lines = events
    return result


class ReportDepthTests(unittest.TestCase):
    def test_named_calendar_is_not_a_global_review(self):
        for topic in ("Ghana", "Brazil", "Canada"):
            an = understand.analyze(f"Everything that happened in {topic} in 2024, in detail")
            self.assertEqual(an["period"], (topic, 2024))
            self.assertFalse(an["needs_current"])
            plan = understand.plan(an, {"directions": 5})
            self.assertEqual(plan[0]["calendar"], "2024 in " + topic)
            self.assertTrue(all(topic.lower() in d["queries"][0].lower() for d in plan))
        self.assertIsNone(understand.analyze("What happened in July 2024?").get("period"))

    def test_events_keep_months_separate_and_exclude_obituary_lists(self):
        text = "== Events ==\n" + "\n".join(
            f"{month} 1 – A passenger train service began operations in the region.\n"
            f"{month} 2 – The committee voted to change the rules for local elections."
            for month in list(calendar.month_name)[1:])
        text += "\n== Deaths ==\nMay 3 – Actor, aged seventy, who starred in a television series."
        dates = list(year_review.dated_lines(text, 2024, dt.date(2024, 12, 31)))
        self.assertEqual(len(dates), 24)
        lines = [f"{day:%d %B %Y} — {entry}" for day, entry in dates]
        parts = chapters.plan(understand.analyze("2024 in review"), "extensive", [record(1, lines)])
        self.assertEqual([c.heading for c in parts], ["January to March", "April to June",
                                                     "July to September", "October to December"])
        self.assertCountEqual([line for c in parts for line in c.records[0]["passages"]], lines)

    def test_missing_period_retains_attributed_calendar_entries(self):
        part = chapters.Chapter("April", "April events", [
            record(1, ["13 April 2024 — The railway began service between the two cities."])], (4,))
        other = chapters.Chapter("June", "June events", [], (6,))
        result = chapters.combine([part, other], [None, {"answer": "A museum opened in June [S2].", "sections": []}])
        self.assertTrue(result["incomplete"])
        self.assertIn("source excerpts", result["sections"][0]["heading"])
        self.assertIn("railway", result["sections"][0]["paragraphs"][0])
        self.assertIn("[S1]", result["sections"][0]["paragraphs"][0])

    def test_pair_focus_preserves_the_named_relationship(self):
        an = understand.analyze("How did the school colours blue and white originate?")
        records = [record(1, ["Students wore blue and yellow in winter.",
                              "Athletes first wore blue and white for the academy parade."]),
                   record(2, ["A second photograph showed the blue and white uniforms."])]
        selected = chapters.focus_relationship(an, records)
        self.assertEqual(len(selected), 2)
        self.assertNotIn("yellow", str(selected))
        self.assertIn("yellow", str(records))

    def test_event_date_must_match_the_cited_passage(self):
        records = [record(1, ["June 12 — The national railway workers went on strike.",
                              "April 13 — A science museum welcomed visitors."])]
        article = {"answer": "Railway workers began a strike on 13 April [S1].",
                   "sections": [{"heading": "Transport", "paragraphs": [
                       "In July the workers took industrial action [S1]. Two weeks later the workers returned [S1].",
                       "The railway workers went on strike on 12 June [S1]."]}]}
        checked = llm._check_chronology(article, records, (4, 5, 6))
        self.assertEqual(checked["answer"], "The railway workers went on strike on 12 June [S1].")
        self.assertFalse(checked["sections"])

    def test_papers_and_acronyms(self):
        an = understand.analyze("Find research papers on coastal erosion")
        self.assertTrue(an["papers"])
        self.assertEqual(an["search_text"], "coastal erosion")
        self.assertIn("systematic review", str(understand.plan(an, {"directions": 4})))
        unrelated = Candidate("OpenAlex", "Evaluation of the TIDES project", "https://example.org/1")
        actual = Candidate("OpenAlex", "Ocean tides and coastal erosion", "https://example.org/2")
        an = understand.analyze("How do tides work?")
        self.assertEqual(search.relevance(unrelated, an), 0)
        self.assertGreater(search.relevance(actual, an), 0)

    def test_chapters_retain_other_work_after_one_failure(self):
        an = understand.analyze("How do ocean tides work?")
        records = [record(n, [f"Ocean tides at location {n} during observation {i}." for i in range(5)])
                   for n in range(1, 9)]
        parts = chapters.plan(an, "extensive", records)
        self.assertEqual(len(parts), 4)
        self.assertEqual(len({r["id"] for p in parts for r in p.records}), 8)
        self.assertFalse(chapters.plan(an, "quick", records))
        self.assertFalse(chapters.plan(an, "extensive", records[:1]))
        def draft(an, task, *args):
            if parts[1].assignment in task:
                raise requests.Timeout()
            title = next(p.heading for p in parts if p.assignment in task)
            return {"answer": title + " about ocean tides [S1].", "sections": []}
        writer = hosted().llm
        with patch.object(writer, "_draft", side_effect=draft):
            result = writer.write(an, "extensive", records)
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["completed"], 3)
        self.assertEqual([p["heading"] for p in result["sections"]], [p.heading for p in parts[2:]])

    def test_pair_and_more_than_three_independent_passages(self):
        an = understand.analyze("How did blue and white become traditional colours?")
        lines = ["It was popular in red and green.", "Blue and white became traditional colours in the city.",
                 "Royal blue was used in dye manufacture.", "White cloth was reserved for religious ceremonies.",
                 "The colours appeared on naval flags.", "Blue pigments came from the local mines."]
        sources = [dict(sid=f"S{i}", title="Traditional colours", status="verified", type="Book")
                   for i in range(len(lines))]
        findings = [dict(sid=s["sid"], text=t, strength="strong") for s, t in zip(sources, lines)]
        article = writing._fallback(an, sources, findings, "Writer unavailable", "extensive")
        self.assertIn("Blue and white", article["answer"])
        self.assertGreaterEqual(sum(len(p["paragraphs"]) for p in article["sections"]), 3)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.writer = make_context(llm_base_url="https://integrate.api.nvidia.com/v1",
                                   llm_model="qwen/qwen4-35b-a3b", llm_fallback_model="auto").llm
        self.an = understand.analyze("How do tides work?")
        self.records = [record(1, ["Ocean tides arise from gravitational forces."])]

    def test_interrupted_stream_keeps_only_checked_complete_sentences(self):
        response = stream("Gravity causes ocean tides [S1]. A rise of 55 metres [S1]. "
                          "Invented data [S55]. A fragment", requests.ConnectionError())
        self.writer.s.llm_fallback_model = ""
        with patch("ure.llm.requests.post", return_value=response) as post:
            result = self.writer.write(self.an, "standard", self.records)
        response.close.assert_called_once()
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["answer"], "Gravity causes ocean tides [S1].")
        self.assertEqual(post.call_count, 1)

    def test_timeout_uses_bounded_same_endpoint_retry(self):
        with patch("ure.llm.requests.post", side_effect=[requests.Timeout(),
                   stream("Gravity causes ocean tides [S1].", "")]) as post:
            result = self.writer.write(self.an, "standard", self.records)
        self.assertTrue(result["retried"])
        first, retry = post.call_args_list
        self.assertEqual(first.args, retry.args)
        self.assertEqual(retry.kwargs["json"]["model"], self.writer.fallback_model)
        self.assertLessEqual(first.kwargs["timeout"][1], 20)
        self.writer.s.llm_base_url = "https://example.org"
        self.assertFalse(self.writer.fallback_model)

    def test_no_retry_on_auth_or_quota_errors_or_expired_budget(self):
        for code in (401, 403, 429):
            error = requests.HTTPError(response=Mock(status_code=code))
            with patch("ure.llm.requests.post", side_effect=error) as post, self.assertRaises(requests.HTTPError):
                self.writer.write(self.an, "quick", self.records)
            post.assert_called_once()
        self.an["write_deadline"] = time.monotonic() - 1
        with patch("ure.llm.requests.post") as post, self.assertRaises(requests.Timeout):
            self.writer.write(self.an, "standard", self.records)
        post.assert_not_called()

    def test_rewrite_uses_only_owners_saved_sources_and_preserves_original(self):
        ctx = hosted()
        app = create_app(ctx.settings, ctx)
        client, other = app.test_client(), app.test_client()
        def token(c):
            return BeautifulSoup(c.get("/").data, "html.parser").select_one("[name=csrf]")["value"]
        csrf = token(client)
        with patch("ure.llm.requests.post", side_effect=requests.Timeout()):
            rid = run_once(ctx, uid=client.get_cookie("ure_uid").value)
        original = ctx.db.get_run(rid)["report"]
        self.assertIn(b"Retry writing from saved sources", client.get("/r/" + rid).data)
        data = dict(parent=rid, query=QUERY, mode="standard", csrf=csrf, rewrite="1")
        self.assertEqual(other.post("/research", data=dict(data, csrf=token(other))).status_code, 400)
        self.assertEqual(client.post("/research", data=dict(data, query="Different topic")).status_code, 400)
        with patch("ure.pipeline.search.tasks_for", side_effect=AssertionError()), \
                patch("ure.llm.requests.post", side_effect=example_writer):
            response = client.post("/research", data=data)
        self.assertEqual(response.status_code, 303)
        new = ctx.db.get_run(response.location.split("/")[-1])["report"]
        self.assertEqual(new["writeup"]["kind"], "model")
        self.assertEqual(new["findings"], original["findings"])
        self.assertEqual(original, ctx.db.get_run(rid)["report"])
        self.assertIn("sources saved on", new["scope"]["freshness"])
