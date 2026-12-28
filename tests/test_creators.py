"""Check creator attribution, source selection and public visibility of saved reports."""
import datetime as dt
import io
import json
import unittest
from unittest.mock import Mock, patch

from tests.fixtures import make_context, run_once
from tests.test_writing import hosted, example_writer
from ure import creators, llm, net, providers, publishers, report, search, understand
from ure.web import create_app

NOW = dt.datetime.now(dt.timezone.utc)
ASK = "What did Dylan Page say about the TikTok ban?"
LINK = "https://www.tiktok.com/@sample/video/6718335390845095173"


def episode(**kwargs):
    return dict({"kind": "podcast-episode", "trackViewUrl": "https://podcasts.apple.com/us/podcast/id1812201864?i=1",
                 "collectionId": 1812201864, "collectionName": "Dylan Page", "trackName": "The TikTok ban",
                 "description": "The episode looks at the TikTok ban and how it affected creators.",
                 "releaseDate": NOW.isoformat()}, **kwargs)


class CreatorTests(unittest.TestCase):
    def test_topic_search_checks_catalog_identity_description_and_date(self):
        f = Mock()
        f.get_json.return_value = {"results": [
            episode(collectionId=9999), episode(releaseDate="2099-10-19"),
            episode(trackViewUrl="https://not-apple.example/id1"),
            episode(description="The title alone mentions the story. There are no details about this topic."),
            episode(), episode(trackViewUrl="https://podcasts.apple.com/id1?i=2")]}
        items = creators.Podcasts().search(f, ASK, 6)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].publisher, "Dylan Page")
        self.assertEqual(f.get_json.call_args.args[1]["term"], "Dylan Page tiktok ban")
        self.assertFalse(understand.analyze("Who is Dylan Page?")["episodes"])
        self.assertEqual(understand.analyze("What did News Daddy cover this week?")["episodes"]["show"], "Dylan Page")
        self.assertEqual(understand.analyze("Podcasts about space travel")["episodes"]["topic"], "space travel")

    def test_catalog_lookup_and_no_fake_transcript(self):
        ctx = make_context()
        ctx.fetcher.get_json = Mock(return_value={"results": [episode()]})
        ctx.fetcher.fetch_document = Mock()
        q = "What did Dylan Page cover this week?"
        rep = ctx.db.get_run(run_once(ctx, q))["report"]
        self.assertEqual(ctx.fetcher.get_json.call_count, 1)
        self.assertEqual(ctx.fetcher.get_json.call_args.args[1]["id"], "1812201864")
        ctx.fetcher.fetch_document.assert_not_called()
        self.assertEqual(rep["sources"][0]["type"], "Episode description")
        self.assertEqual(rep["sources"][0]["status"], "partial")
        self.assertEqual(rep["findings"][0]["independent"], 0)
        self.assertIn("Dylan Page", rep["writeup"]["answer"])
        self.assertIn("recordings were not reviewed", report.render_text(rep))
        self.assertIn("older events", rep["scope"]["freshness"])

    def test_caption_cannot_be_used_as_an_event_or_quotation(self):
        record = {"id": "S1", "date": "", "type": "Episode description", "annual_data": [],
                  "passages": [episode()["description"]]}
        self.assertIsNone(llm.parse_article("The TikTok ban affected creators [S1].", [record]))
        self.assertIsNone(llm.parse_article("The podcast transcript confirmed the TikTok ban [S1].", [record]))
        self.assertIsNotNone(llm.parse_article("Dylan Page’s episode description discusses the TikTok ban [S1].", [record]))

    def test_video_metadata_does_not_send_question_to_writer_or_fetch_page(self):
        ctx = hosted()
        ctx.fetcher.get_json = Mock(return_value={"title": "Test [S99]", "author_name": "Example",
                                                  "html": "<iframe src='https://malicious.example/'></iframe>"})
        ctx.fetcher.fetch_document = Mock()
        with patch("ure.llm.requests.post") as post:
            rep = ctx.db.get_run(run_once(ctx, "What happens in " + LINK + "?tracking=secret"))["report"]
            post.assert_not_called()
        ctx.fetcher.fetch_document.assert_not_called()
        self.assertEqual(ctx.fetcher.get_json.call_count, 1)
        self.assertEqual(ctx.fetcher.get_json.call_args.args[1]["url"], LINK)
        self.assertNotIn("secret", str(ctx.fetcher.get_json.call_args))
        self.assertFalse(rep["findings"])
        self.assertIn("listing", rep["writeup"]["answer"])
        self.assertNotIn("S99", rep["writeup"]["answer"])
        self.assertNotIn("iframe", str(rep))
        self.assertIsNone(creators.video_link(LINK.replace("tiktok.com", "tiktok.com.fake.example")))
        self.assertIsNone(creators.video_link(LINK.replace("@sample", "../private")))
        self.assertEqual(creators.video_link("https://youtu.be/wyDyJ4dcPXY?si=abc")[1],
                         "https://www.youtube.com/watch?v=wyDyJ4dcPXY")

    def test_unavailable_episode_does_not_allow_attribution_to_unrelated_reporting(self):
        ctx = hosted()
        ctx.providers = [creators.Podcasts()]
        ctx.fetcher.get_json = Mock(return_value={"results": []})
        with patch("ure.llm.requests.post") as post:
            rep = ctx.db.get_run(run_once(ctx, ASK))["report"]
            post.assert_not_called()
        self.assertIn("No matching episode", rep["writeup"]["answer"])


class PublisherTests(unittest.TestCase):
    def test_catalog_distinct_and_specialists_routed(self):
        catalog = publishers.publishers()
        self.assertEqual(len({p.url for p in catalog}), len(catalog))
        self.assertEqual(len({p.name for p in catalog}), len(catalog))
        for q, name in [("Latest Nigerian entertainment news", "Linda Ikeji's Blog"),
                        ("Latest African startup news", "TechNext"), ("Latest Afrobeats news", "NotJustOk"),
                        ("Bitcoin news", "CoinDesk"), ("What is the latest Arsenal news?", "Arseblog"),
                        ("Vatican news", "Catholic News Agency"), ("Latest AI news", "One Useful Thing"),
                        ("Latest YouTube news", "Tubefilter")]:
            with self.subTest(q=q):
                selected = search.select_providers(catalog, understand.analyze(q), publisher_limit=9)
                self.assertIn(name, {p.name for p in selected})
                self.assertLessEqual(len(selected), 9)

    def test_named_publication_and_its_archive(self):
        ctx = make_context()
        ctx.fetcher.get_json = Mock(return_value=[{"title": {"rendered": "Food prices and inflation"},
            "excerpt": {"rendered": "Search snippet about inflation"}, "date_gmt": NOW.isoformat(),
            "link": "https://www.channelstv.com/article"}])
        ctx.fetcher.fetch_document = Mock(return_value=net.FetchResult(True, kind="html",
            text="Inflation increased as food prices rose across the country during the quarter."))
        rep = ctx.db.get_run(run_once(ctx, "What did Channels Television report about inflation?"))["report"]
        self.assertEqual(ctx.fetcher.get_json.call_count, 1)
        self.assertEqual(ctx.fetcher.get_json.call_args.args[0], "https://www.channelstv.com/wp-json/wp/v2/posts")
        self.assertEqual(ctx.fetcher.get_json.call_args.args[1]["search"], "inflation")
        self.assertNotIn("Search snippet", str(rep["findings"]))
        self.assertTrue(rep["findings"])
        self.assertEqual(publishers.requested_publication("Latest news from Linda Ikeji", ctx.providers),
                         ("Linda Ikeji's Blog", ""))


class PublicReportTests(unittest.TestCase):
    def test_current_and_legacy_model_labels_stay_private(self):
        ctx = hosted()
        ctx.settings.llm_label = "PRIVATE-WRITER-TEST"
        client = create_app(ctx.settings, ctx).test_client()
        client.get("/")
        with patch("ure.llm.requests.post", side_effect=example_writer) as post:
            rid = run_once(ctx, uid=client.get_cookie("ure_uid").value)
        body = post.call_args.kwargs["json"]
        self.assertIn("600 to 900", body["messages"][0]["content"])
        self.assertGreater(body["max_tokens"], 1500)
        self.assertGreater(ctx.settings.modes["standard"]["fetch"], 12)
        rep = ctx.db.get_run(rid)["report"]
        for legacy in [False, True]:
            if legacy:
                del rep["writeup"]
                ctx.db.save_report(rid, rep, {})
            route = "/r/" + rid
            for path in ["/", "/method", "/privacy", "/terms", "/saved", route, route+"/export/md", route+"/export/txt"]:
                res = client.get(path)
                self.assertEqual(res.status_code, 200, path)
                self.assertNotIn(ctx.settings.llm_label, res.get_data(as_text=True), path)
            if report.pdf_available():
                from pypdf import PdfReader
                pdf = PdfReader(io.BytesIO(client.get(route+"/export/pdf").data))
                content = " ".join(page.extract_text() for page in pdf.pages)
                self.assertNotIn(ctx.settings.llm_label, content)
                self.assertIn("memory", content.lower())


class LongReportTests(unittest.TestCase):
    def test_stream_stops_at_time_budget_and_closes_connection(self):
        response = Mock()
        response.iter_lines.return_value = [
            b": keepalive",
            b'data: {"choices":[{"delta":{"content":"One paragraph."}}]}',
            b'data: {"choices":[{"delta":{"content":"Do not include this."}}]}',
        ]
        with patch("ure.llm.time.monotonic", side_effect=[1, 2, 5]):
            choice = llm._stream_choice(response, 4)
        self.assertEqual(choice["message"]["content"], "One paragraph.")
        self.assertEqual(choice["finish_reason"], "length")
        response.close.assert_called_once()

    def test_incomplete_final_line_is_not_published(self):
        ctx = hosted()
        ctx.settings.llm_base_url = "https://integrate.api.nvidia.com/v1"
        paragraph = "Sleep and memory are connected in the findings that these studies discuss [S1]."
        text = paragraph + "\n## Evidence\n" + (paragraph + "\n") * 12 + "This sentence is cut"
        response = Mock()
        response.iter_lines.return_value = [
            b'data: ' + json.dumps({"choices": [{"delta": {"content": text}, "finish_reason": "length"}]}).encode()
        ]
        with patch("ure.llm.requests.post", return_value=response) as post:
            result = ctx.llm.write(understand.analyze("How does sleep affect memory?"), "deep",
                                   [{"id": "S1", "date": "", "passages": ["Sleep affects memory."], "annual_data": []}])
        self.assertTrue(post.call_args.kwargs["stream"])
        self.assertTrue(result["incomplete"])
        self.assertNotIn("cut", str(result))
        self.assertIn("[S1]", result["answer"])
