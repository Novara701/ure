import unittest
from unittest import mock

import requests

from ure import analyze, net, textutil, understand, verify
from ure.config import Settings
from ure.providers import Crossref, OpenAlex, Wikipedia, clean_doi
from tests import fixtures


class TextTests(unittest.TestCase):
    def test_sentences_keep_abbreviations_together(self):
        text = "Dr. Smith met the U.S. delegation in 2019. They agreed on terms. J. Doe disagreed."
        self.assertEqual(len(textutil.split_sentences(text)), 3)

    def test_terms_are_stemmed_and_stopworded(self):
        self.assertEqual(set(textutil.content_terms("What does the Bible teach about church leadership?")), {"bible", "teach", "church", "leadership"})

    def test_years_and_figures(self):
        self.assertEqual(textutil.years_in("In 1990 and 2021 it changed."), {"1990", "2021"})
        self.assertEqual(textutil.figures_in("It rose 35% in 1990 to 1,200 units"), {"35%", "1200"})

    def test_negation(self):
        self.assertTrue(textutil.has_negation("The drug did not work"))
        self.assertTrue(textutil.has_negation("It didn't help"))
        self.assertFalse(textutil.has_negation("The drug worked"))

    def test_registered_domain(self):
        self.assertEqual(textutil.registered_domain("https://www.bbc.co.uk/news"), "bbc.co.uk")
        self.assertEqual(textutil.registered_domain("https://repo.example.org/a"), "example.org")

    def test_html_extraction_drops_navigation_and_scripts(self):
        html = ("<html><head><title>T</title></head><body><nav><p>" + "menu " * 30 + "</p></nav><script>var x=1</script>"
                "<article><p>" + "A real paragraph about sleep and memory that is long enough to keep. " * 2 + "</p></article></body></html>")
        title, paras = textutil.html_to_paragraphs(html)
        self.assertEqual(title, "T")
        self.assertEqual(len(paras), 1)
        self.assertNotIn("menu", paras[0])

    def test_clean_markup(self):
        self.assertEqual(textutil.clean_markup("<jats:p>Abstract: Hello &amp; welcome</jats:p>"), "Hello & welcome")


class ProviderTests(unittest.TestCase):
    def test_openalex_parse(self):
        got = OpenAlex().parse(fixtures.OPENALEX)
        self.assertEqual(len(got), 3)
        a = got[0]
        self.assertEqual(a.doi, "10.9999/fixture.a")
        self.assertEqual(a.abstract, "Sleep deprivation impairs memory consolidation.")
        self.assertEqual(a.oa_url, "https://repo.example.org/a.html")
        self.assertEqual(a.venue, "Journal of Test Fixtures")
        self.assertEqual(got[1].oa_url, "")

    def test_crossref_parse(self):
        got = Crossref().parse(fixtures.CROSSREF)
        self.assertEqual(got[1].year, 2025)
        self.assertIn("Sleep deprivation reduces slow wave sleep", got[1].abstract)
        self.assertNotIn("<", got[1].abstract)
        self.assertEqual(got[1].authors, ["D. Author"])

    def test_wikipedia_parse_skips_disambiguation(self):
        got = Wikipedia().parse(fixtures.WIKI)
        self.assertEqual([c.title for c in got], ["Sleep deprivation"])
        self.assertEqual(got[0].text_origin, "extract")

    def test_clean_doi(self):
        self.assertEqual(clean_doi("https://doi.org/10.1/abc"), "10.1/abc")
        self.assertEqual(clean_doi(None), "")

    def test_parsers_survive_empty_and_odd_payloads(self):
        for p in (OpenAlex(), Crossref(), Wikipedia()):
            self.assertEqual(p.parse({}), [])
            self.assertEqual(p.parse(None), [])
        self.assertEqual(OpenAlex().parse({"results": [{"display_name": ""}]}), [])


class UnderstandTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Settings(data_dir="/tmp/ure-cfg").modes

    def test_discipline_and_terms(self):
        an = understand.analyze("What does the Bible teach about church leadership?")
        self.assertEqual(an["discipline"], "religion")
        self.assertEqual(an["search_text"], "bible teach church leadership")

    def test_comparison(self):
        an = understand.analyze("Compare federal and unitary systems of government")
        self.assertEqual(an["intent"], "compare")
        self.assertEqual(len(an["compare"]), 2)
        dirs = understand.plan(an, self.cfg["extensive"])
        labels = [d["label"] for d in dirs]
        self.assertIn("Direct comparison", labels)

    def test_current_detection(self):
        self.assertTrue(understand.analyze("latest developments in battery technology")["needs_current"])
        self.assertFalse(understand.analyze("history of the printing press")["needs_current"])

    def test_plan_respects_mode_and_exclusions(self):
        an = understand.analyze("history of the printing press")
        self.assertEqual(len(understand.plan(an, self.cfg["quick"])), 1)
        std = understand.plan(an, self.cfg["standard"])
        self.assertEqual(len(std), 4)
        left = understand.plan(an, self.cfg["standard"], exclude=["d2"])
        self.assertNotIn("d2", [d["id"] for d in left])

    def test_plan_depends_on_subject(self):
        a = [d["label"] for d in understand.plan(understand.analyze("What does the Bible teach about forgiveness?"), self.cfg["standard"])]
        b = [d["label"] for d in understand.plan(understand.analyze("football league championship records"), self.cfg["standard"])]
        self.assertNotEqual(a, b)

    def test_expansion_uses_retrieved_topics(self):
        an = understand.analyze(fixtures.QUERY)
        cands = OpenAlex().parse(fixtures.OPENALEX)
        out = understand.expansion(an, cands, set(), 3, 5)
        self.assertTrue(out)
        labels = [d["label"] for d in out]
        self.assertEqual(labels[0], "Cognitive performance")
        self.assertNotIn("Sleep and memory", labels)  # its words are already in the question
        self.assertEqual(out[0]["id"], "d5")


class VerifyTests(unittest.TestCase):
    def test_decision_table(self):
        d = verify.decide
        self.assertEqual(d(False, False, "n/a", False, "OpenAlex", "HTTP 404")[0], "inaccessible")
        self.assertEqual(d(True, True, "confirmed", False, "OpenAlex", "")[0], "unverified")
        self.assertEqual(d(True, True, "confirmed", True, "OpenAlex", "")[0], "verified")
        self.assertEqual(d(True, True, "n/a", True, "OpenAlex", "")[0], "verified")
        self.assertEqual(d(True, True, "unchecked", True, "OpenAlex", "")[0], "partial")
        self.assertEqual(d(True, True, "not_found", True, "OpenAlex", "")[0], "partial")
        self.assertEqual(d(True, True, "mismatch", True, "OpenAlex", "")[0], "partial")
        self.assertEqual(d(False, True, "confirmed", True, "OpenAlex", "access is restricted")[0], "partial")
        self.assertEqual(d(True, True, "n/a", True, "Wikipedia", "", encyclopedia=True)[0], "verified")

    def test_every_status_has_label_and_definition(self):
        for s in verify.STATUSES:
            self.assertTrue(verify.LABELS[s] and verify.DEFINITIONS[s])


class AnalyzeTests(unittest.TestCase):
    def finding(self, fid, sid, text, score=1.0):
        return {"fid": fid, "sid": sid, "text": text, "score": score}

    def test_date_disagreement(self):
        fs = [self.finding("F1", "S1", "The treaty ended the long war between the northern kingdom and the coastal league in 1648."),
              self.finding("F2", "S2", "The treaty ended the long war between the northern kingdom and the coastal league in 1659.")]
        out = analyze.disagreements(fs)
        self.assertEqual(len(out), 1)
        self.assertIn("dates", out[0]["kind"])

    def test_same_source_not_compared(self):
        fs = [self.finding("F1", "S1", "The treaty ended the long war between the northern kingdom and the coastal league in 1648."),
              self.finding("F2", "S1", "The treaty ended the long war between the northern kingdom and the coastal league in 1659.")]
        self.assertEqual(analyze.disagreements(fs), [])

    def test_polarity_disagreement(self):
        fs = [self.finding("F1", "S1", "The committee approved the proposal for the new harbour after the public inquiry concluded."),
              self.finding("F2", "S2", "The committee did not approve the proposal for the new harbour after the public inquiry concluded.")]
        self.assertEqual(len(analyze.disagreements(fs)), 1)

    def test_unrelated_sentences_not_flagged(self):
        fs = [self.finding("F1", "S1", "Rainfall increased across the northern plains in 1990 according to the survey."),
              self.finding("F2", "S2", "The orchestra performed the symphony at the opening ceremony in 2005.")]
        self.assertEqual(analyze.disagreements(fs), [])

    def test_strengths(self):
        def src(status, year, origin, text):
            return {"status": status, "year": year, "origin": origin, "shingles": textutil.shingles(text)}
        sources = {
            "S1": src("verified", 2010, "a", "alpha beta gamma delta epsilon zeta eta theta iota kappa"),
            "S2": src("partial", 2012, "b", "one two three four five six seven eight nine ten eleven"),
            "S3": src("verified", 2026, "c", "red orange yellow green blue indigo violet pink brown grey"),
            "S4": src("verified", 2010, "a", "alpha beta gamma delta epsilon zeta eta theta iota kappa"),
        }
        text = "Alpha result about the topic under study"
        two = [self.finding("F1", "S1", text), self.finding("F2", "S2", text)]
        cl = analyze.cluster(two)
        self.assertEqual(analyze.strengths(cl, sources, set(), 2026)["F1"]["strength"], "strong")
        same_origin = [self.finding("F1", "S1", text), self.finding("F4", "S4", text)]
        self.assertEqual(analyze.strengths(analyze.cluster(same_origin), sources, set(), 2026)["F1"]["strength"], "limited")
        recent = [self.finding("F3", "S3", text)]
        self.assertEqual(analyze.strengths(analyze.cluster(recent), sources, set(), 2026)["F3"]["strength"], "emerging")
        self.assertEqual(analyze.strengths(cl, sources, {"F2"}, 2026)["F1"]["strength"], "disputed")


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b"", json_data=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self._json = json_data

    def iter_content(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i:i + n]

    def close(self):
        pass

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.headers = {}
        self.requested = []

    def get(self, url, **kwargs):
        self.requested.append(url)
        for prefix, resp in self.routes:
            if url.startswith(prefix):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        return FakeResponse(404)


HTML = ("<html><body><article><p>" + "A readable paragraph about sleep, memory and learning in adults. " * 8 + "</p></article></body></html>").encode()


def fetcher_with(routes, public=lambda h: h in ("example.org", "other.example.org")):
    s = Settings(data_dir="/tmp/ure-net", pace_seconds=0, backoff=0)
    f = net.Fetcher(s, None, FakeSession(routes))
    f._public = staticmethod(public)
    return f


class NetTests(unittest.TestCase):
    def test_private_and_odd_addresses_are_refused(self):
        f = net.Fetcher(Settings(data_dir="/tmp/ure-net", pace_seconds=0, backoff=0), None, FakeSession([]))
        for url in ("http://127.0.0.1/", "http://localhost/", "http://10.0.0.5/x", "http://169.254.169.254/latest/meta-data", "http://[::1]/", "file:///etc/passwd", "ftp://example.org/x", "http://example.org:8080/x"):
            r = f.fetch_document(url)
            self.assertFalse(r.ok, url)
        self.assertEqual(f.session.requested, [])

    def test_redirect_to_private_address_is_refused(self):
        routes = [
            ("http://example.org/robots.txt", FakeResponse(404)),
            ("http://example.org/start", FakeResponse(302, {"Location": "http://169.254.169.254/latest"})),
        ]
        f = fetcher_with(routes)
        r = f.fetch_document("http://example.org/start")
        self.assertFalse(r.ok)
        self.assertIn("public server", r.reason)
        self.assertNotIn("http://169.254.169.254/latest", f.session.requested)

    def test_reads_html_when_allowed(self):
        routes = [("https://example.org/robots.txt", FakeResponse(404)),
                  ("https://example.org/a", FakeResponse(200, {"Content-Type": "text/html; charset=utf-8"}, HTML))]
        r = fetcher_with(routes).fetch_document("https://example.org/a")
        self.assertTrue(r.ok, r.reason)
        self.assertIn("readable paragraph", r.text)

    def test_follows_redirects_with_a_limit(self):
        routes = [("https://example.org/robots.txt", FakeResponse(404)),
                  ("https://example.org/loop", FakeResponse(301, {"Location": "https://example.org/loop"}))]
        r = fetcher_with(routes).fetch_document("https://example.org/loop")
        self.assertFalse(r.ok)
        self.assertIn("redirects", r.reason)

    def test_robots_disallow_is_obeyed(self):
        routes = [("https://example.org/robots.txt", FakeResponse(200, {"Content-Type": "text/plain"}, b"User-agent: *\nDisallow: /private\n")),
                  ("https://example.org/private/x", FakeResponse(200, {"Content-Type": "text/html"}, HTML))]
        f = fetcher_with(routes)
        r = f.fetch_document("https://example.org/private/x")
        self.assertFalse(r.ok)
        self.assertIn("robots.txt", r.reason)
        self.assertNotIn("https://example.org/private/x", f.session.requested)

    def test_unreadable_robots_means_not_fetched(self):
        routes = [("https://example.org/robots.txt", FakeResponse(500)), ("https://example.org/a", FakeResponse(200, {"Content-Type": "text/html"}, HTML))]
        f = fetcher_with(routes)
        r = f.fetch_document("https://example.org/a")
        self.assertFalse(r.ok)
        self.assertNotIn("https://example.org/a", f.session.requested)

    def test_restricted_and_missing_pages_have_plain_reasons(self):
        routes = [("https://example.org/robots.txt", FakeResponse(404)), ("https://example.org/locked", FakeResponse(403)), ("https://example.org/gone", FakeResponse(404))]
        f = fetcher_with(routes)
        self.assertIn("restricted", f.fetch_document("https://example.org/locked").reason)
        self.assertIn("no longer exists", f.fetch_document("https://example.org/gone").reason)

    def test_unsupported_type_and_thin_pages(self):
        routes = [("https://example.org/robots.txt", FakeResponse(404)),
                  ("https://example.org/img", FakeResponse(200, {"Content-Type": "image/png"}, b"\x89PNG")),
                  ("https://example.org/thin", FakeResponse(200, {"Content-Type": "text/html"}, b"<p>tiny</p>"))]
        f = fetcher_with(routes)
        self.assertIn("unsupported", f.fetch_document("https://example.org/img").reason)
        self.assertIn("no readable text", f.fetch_document("https://example.org/thin").reason)

    def test_connection_errors_become_reasons(self):
        routes = [("https://example.org/robots.txt", FakeResponse(404)), ("https://example.org/a", requests.ConnectionError("boom"))]
        r = fetcher_with(routes).fetch_document("https://example.org/a")
        self.assertFalse(r.ok)
        self.assertIn("ConnectionError", r.reason)

    def test_get_json_retries_then_raises(self):
        routes = [("https://api.test/", FakeResponse(503))]
        f = fetcher_with(routes)
        with self.assertRaises(net.ProviderError):
            f.get_json("https://api.test/x")
        self.assertEqual(len(f.session.requested), 3)

    def test_get_json_404_is_not_retried(self):
        f = fetcher_with([("https://api.test/", FakeResponse(404))])
        with self.assertRaises(net.ProviderError) as cm:
            f.get_json("https://api.test/x")
        self.assertEqual(cm.exception.status, 404)
        self.assertEqual(len(f.session.requested), 1)


if __name__ == "__main__":
    unittest.main()
