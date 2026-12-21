import re
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

from ure import report as report_mod
from ure.web import create_app
from tests import fixtures
from tests.fixtures import make_context

FONT_FILE = Path(__file__).resolve().parent.parent / "ure" / "static" / "fonts" / "Literata-Variable.woff2"


def token(html):
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


class WebTests(unittest.TestCase):
    def setUp(self):
        self.ctx = make_context(rate_runs=3)
        self.app = create_app(self.ctx.settings, self.ctx)
        self.c = self.app.test_client()

    def home(self, client=None):
        client = client or self.c
        html = client.get("/").get_data(as_text=True)
        return html, token(html)

    def start(self, query=fixtures.QUERY, mode="standard", client=None, **extra):
        client = client or self.c
        _, tok = self.home(client)
        data = {"csrf": tok, "query": query, "mode": mode}
        data.update(extra)
        return client.post("/research", data=data)

    def finished_run(self):
        r = self.start()
        self.assertEqual(r.status_code, 303)
        return r.headers["Location"].rsplit("/", 1)[1]

    def test_home_page(self):
        r = self.c.get("/")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        page = BeautifulSoup(html, "html.parser")
        self.assertEqual(page.h1.get_text(), "Research a question.")
        self.assertEqual([i["value"] for i in page.select(".modes input")], list(self.ctx.settings.modes))
        self.assertEqual(page.select_one(".modes input[checked]")["value"], "standard")
        for mode in page.select(".modes input"):
            self.assertEqual(page.find(id=mode["aria-describedby"]).text, self.ctx.settings.modes[mode["value"]]["note"])
        for example in page.select("[data-example]"):
            self.assertEqual(example["type"], "button")
            self.assertLessEqual(len(example["data-example"]), self.ctx.settings.max_query_chars)
        self.assertIn("Every claim links to its source.", html)
        for label in ("Verified", "Partially verified", "Unverified", "Inaccessible", "Conflicting"):
            self.assertIn(label, html)
        for p in ("OpenAlex", "Crossref", "Wikipedia"):
            self.assertIn(p, html)
        self.assertIn("Nothing yet. Finished research is listed here.", html)
        self.assertIn("ure_uid=", r.headers.get("Set-Cookie", ""))
        self.assertIn("HttpOnly", r.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", r.headers["Set-Cookie"])

    def test_legal_pages_exist_and_are_linked_from_every_page(self):
        for path, phrase in (("/terms", "Terms of use"), ("/privacy", "Privacy policy")):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertIn(phrase, r.get_data(as_text=True))
        for path in ("/", "/method", "/saved", "/terms", "/privacy"):
            html = self.c.get(path).get_data(as_text=True)
            self.assertIn('href="/terms"', html, path)
            self.assertIn('href="/privacy"', html, path)

    def test_privacy_page_states_what_the_server_really_does(self):
        html = self.c.get("/privacy").get_data(as_text=True)
        self.assertIn("ure_uid", html)
        self.assertIn(str(self.ctx.settings.retention_days) + " days", html)
        self.assertIn("does not use a language model", html)

    def test_favicon_assets(self):
        r = self.c.get("/favicon.ico")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data[:4], b"\x00\x00\x01\x00")
        self.assertEqual(self.c.get("/static/favicon.svg").status_code, 200)
        self.assertIn('rel="icon"', self.c.get("/").get_data(as_text=True))

    def test_security_headers(self):
        h = self.c.get("/").headers
        self.assertIn("default-src 'self'", h["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", h["Content-Security-Policy"])
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["Referrer-Policy"], "same-origin")

    def test_static_files_are_cacheable_and_set_no_cookie(self):
        r = self.app.test_client().get("/static/ure.css")
        self.assertIn("immutable", r.headers["Cache-Control"])
        self.assertNotIn("Set-Cookie", r.headers)

    def test_post_needs_csrf_token(self):
        r = self.c.post("/research", data={"query": fixtures.QUERY, "mode": "quick"})
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/research", data={"csrf": "wrong", "query": fixtures.QUERY, "mode": "quick"})
        self.assertEqual(r.status_code, 400)

    def test_csrf_token_is_tied_to_the_browser(self):
        _, tok = self.home()
        other = self.app.test_client()
        other.get("/")
        r = other.post("/research", data={"csrf": tok, "query": fixtures.QUERY})
        self.assertEqual(r.status_code, 400)

    def test_query_validation(self):
        r = self.start(query="  ")
        self.assertEqual(r.status_code, 400)
        self.assertIn("at least a few words", r.get_data(as_text=True))
        r = self.start(query="x" * 600)
        self.assertEqual(r.status_code, 400)
        self.assertIn("under 500 characters", r.get_data(as_text=True))

    def test_unknown_mode_falls_back_to_standard(self):
        rid = self.start(mode="turbo").headers["Location"].rsplit("/", 1)[1]
        self.assertEqual(self.ctx.db.get_run(rid)["mode"], "standard")

    def test_full_flow_report_page(self):
        rid = self.finished_run()
        r = self.c.get("/r/" + rid)
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(fixtures.QUERY, html)
        for section in ("Summary", "Scope", "Findings by direction", "Possible disagreements", "Gaps and limitations", "Sources", "Method"):
            self.assertIn(section, html)
        self.assertIn('data-sid="S1"', html)
        self.assertIn('id="sources-data"', html)
        self.assertIn("Investigate this", html)
        self.assertNotIn("\u2014", html)
        self.assertNotIn("<img", html)

    def test_live_page_while_running(self):
        self.c.get("/")
        uid = self.c.get_cookie("ure_uid").value
        rid = self.ctx.db.create_run(uid, "A question in progress", "quick")
        self.ctx.db.set_status(rid, "running", stage="Searching")
        self.ctx.db.add_event(rid, "stage", {"key": "searching", "label": "Searching"})
        html = self.c.get("/r/" + rid).get_data(as_text=True)
        self.assertIn('data-page="live"', html)
        self.assertIn("A question in progress", html)
        self.assertIn('id="events-init"', html)
        self.assertIn('http-equiv="refresh"', html)

    def test_live_page_has_the_stage_rail(self):
        self.c.get("/")
        uid = self.c.get_cookie("ure_uid").value
        rid = self.ctx.db.create_run(uid, "A question in progress", "quick")
        self.ctx.db.set_status(rid, "running", stage="Searching")
        html = self.c.get("/r/" + rid).get_data(as_text=True)
        self.assertIn('class="rail"', html)
        for step in ("understanding", "planning", "searching", "retrieving", "analyzing", "writing"):
            self.assertIn('data-step="%s"' % step, html)

    def test_runs_are_private_to_the_browser(self):
        rid = self.finished_run()
        other = self.app.test_client()
        other.get("/")
        for path in ("/r/" + rid, "/r/" + rid + "/events", "/r/" + rid + "/export/md"):
            self.assertEqual(other.get(path).status_code, 404, path)
        _, tok = self.home(other)
        self.assertEqual(other.post("/r/" + rid + "/delete", data={"csrf": tok}).status_code, 404)

    def test_event_stream_replays_and_ends(self):
        rid = self.finished_run()
        body = self.c.get("/r/" + rid + "/events").get_data(as_text=True)
        self.assertIn("event: stage", body)
        self.assertIn("event: source", body)
        self.assertIn("event: update", body)
        self.assertTrue(body.rstrip().endswith("data: {}") or "event: done" in body)
        resumed = self.c.get("/r/" + rid + "/events?after=999").get_data(as_text=True)
        self.assertIn("event: done", resumed)
        self.assertNotIn("event: source", resumed)

    def test_exports(self):
        rid = self.finished_run()
        md = self.c.get("/r/" + rid + "/export/md")
        self.assertEqual(md.status_code, 200)
        self.assertIn("attachment", md.headers["Content-Disposition"])
        self.assertIn(".md", md.headers["Content-Disposition"])
        self.assertIn("## Sources", md.get_data(as_text=True))
        txt = self.c.get("/r/" + rid + "/export/txt")
        self.assertIn("text/plain", txt.headers["Content-Type"])
        pdf = self.c.get("/r/" + rid + "/export/pdf")
        if report_mod.pdf_available():
            self.assertEqual(pdf.status_code, 200)
            self.assertTrue(pdf.data.startswith(b"%PDF"))
        else:
            self.assertEqual(pdf.status_code, 501)
        self.assertEqual(self.c.get("/r/" + rid + "/export/exe").status_code, 404)

    def test_follow_up_and_exclusions(self):
        rid = self.finished_run()
        plan = self.ctx.db.get_run(rid)["plan"]
        html = self.c.get("/r/" + rid).get_data(as_text=True)
        r = self.start(query="What about long term effects?", parent=rid, exclude=[plan[1]["id"], "d99"])
        self.assertEqual(r.status_code, 303)
        child = r.headers["Location"].rsplit("/", 1)[1]
        run = self.ctx.db.get_run(child)
        self.assertEqual(run["parent_id"], rid)
        self.assertEqual(run["exclude"], [plan[1]["id"]])
        self.assertIn("Follows", self.c.get("/r/" + child).get_data(as_text=True))
        self.assertIn("Follow-ups to this research", self.c.get("/r/" + rid).get_data(as_text=True))

    def test_parent_must_belong_to_the_same_browser(self):
        rid = self.finished_run()
        other = self.app.test_client()
        r = self.start(parent=rid, client=other)
        self.assertEqual(r.status_code, 400)

    def test_saved_list_and_delete(self):
        rid = self.finished_run()
        html = self.c.get("/saved").get_data(as_text=True)
        self.assertIn(fixtures.QUERY, html)
        _, tok = self.home()
        r = self.c.post("/r/" + rid + "/delete", data={"csrf": tok})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.c.get("/r/" + rid).status_code, 404)
        self.assertEqual(self.ctx.db.events_after(rid, 0), [])
        self.assertEqual(self.ctx.db.get_sources(rid), [])

    def test_delete_all(self):
        self.finished_run()
        _, tok = self.home()
        self.c.post("/saved/delete-all", data={"csrf": tok})
        self.assertIn("Nothing saved yet", self.c.get("/saved").get_data(as_text=True))

    def test_rate_limit(self):
        for _ in range(3):
            self.assertEqual(self.start(mode="quick").status_code, 303)
        r = self.start(mode="quick")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Retry-After", r.headers)

    def test_error_pages_are_plain(self):
        r = self.c.get("/nothing-here")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Page not found", r.get_data(as_text=True))

    def test_small_endpoints(self):
        self.assertEqual(self.c.get("/healthz").get_data(as_text=True), "ok")
        self.assertIn("Disallow: /r/", self.c.get("/robots.txt").get_data(as_text=True))
        r = self.c.get("/fonts.css")
        self.assertEqual(r.status_code, 200 if FONT_FILE.exists() else 404)
        if FONT_FILE.exists():
            body = r.get_data(as_text=True)
            self.assertIn("@font-face", body)
            self.assertIn("/static/fonts/Literata-Variable.woff2", body)
            self.assertIn("font-style:italic", body)

    def test_home_preloads_the_report_font_when_it_exists(self):
        html = self.c.get("/").get_data(as_text=True)
        if FONT_FILE.exists():
            self.assertIn('rel="preload"', html)
            self.assertIn('as="font"', html)
            self.assertIn("/fonts.css", html)
        else:
            self.assertNotIn("/fonts.css", html)

    def test_method_page_describes_the_real_rules(self):
        html = self.c.get("/method").get_data(as_text=True)
        self.assertIn("robots.txt", html)
        self.assertIn("No language model is used on this server", html)
        for s in ("Verified", "Conflicting"):
            self.assertIn(s, html)

    def test_cookie_is_not_trusted_if_malformed(self):
        c = self.app.test_client()
        c.set_cookie("ure_uid", "<script>alert(1)</script>")
        r = c.get("/")
        self.assertIn("ure_uid=", r.headers.get("Set-Cookie", ""))
        self.assertNotIn("script", r.headers["Set-Cookie"])

    def test_query_is_escaped_in_pages(self):
        rid = self.start(query="<b>bold</b> sleep deprivation memory", mode="quick").headers["Location"].rsplit("/", 1)[1]
        html = self.c.get("/r/" + rid).get_data(as_text=True)
        self.assertNotIn("<b>bold</b>", html)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", html)


if __name__ == "__main__":
    unittest.main()
