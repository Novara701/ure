from datetime import datetime, timedelta, timezone
import unittest
from types import SimpleNamespace

from bs4 import BeautifulSoup
from tests.fixtures import make_context, QUERY
from ure.archive import Archive
from ure.context import Context
from ure.web import create_app
from ure.report import pdf_available


class PrivateStore:
    BlobNotFoundError = KeyError

    def __init__(self):
        self.blobs = {}
        self.cache = {}

    def put_blob(self, pathname, body, *, access, **kwargs):
        assert access == "private" and pathname not in self.blobs
        self.blobs[pathname] = SimpleNamespace(body=body, pathname=pathname, uploaded_at=datetime.now(timezone.utc))

    def get_blob(self, pathname, *, access):
        assert access == "private"
        if pathname in self.cache:
            return self.cache[pathname]
        return self.blobs[pathname]

    def query_blobs(self, prefix):
        return (v for k, v in self.blobs.items() if k.startswith(prefix))

    def delete_blob(self, paths):
        for name in [paths] if isinstance(paths, str) else paths:
            self.cache[name] = self.blobs.pop(name)


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.store = PrivateStore()

    def client(self, uid=None):
        ctx = make_context()
        ctx.settings._secret = "a-stable-secret-for-the-test-deployment"
        ctx.start = Context.start.__get__(ctx)
        archive = Archive(ctx.settings, self.store)
        client = create_app(ctx.settings, ctx, archive=archive).test_client()
        if uid:
            client.set_cookie("ure_uid", uid)
        return client

    def test_cleanup_only_removes_expired_reports(self):
        ctx = make_context()
        archive = Archive(ctx.settings, self.store)
        old = "ure/visitor/expired"
        for name in (old, "ure/visitor/current", "other/example"):
            self.store.put_blob(name, b"test", access="private")
        self.store.blobs[old].uploaded_at -= timedelta(days=100)
        self.store.blobs["other/example"].uploaded_at -= timedelta(days=100)
        self.assertEqual(archive.prune(), 1)
        self.assertEqual(set(self.store.blobs), {"ure/visitor/current", "other/example"})

    def test_report_survives_an_instance_change(self):
        client = self.client()
        csrf = BeautifulSoup(client.get("/").data, "html.parser").select_one("[name=csrf]")["value"]
        uid = client.get_cookie("ure_uid").value
        resp = client.post("/research", data={"query": QUERY, "csrf": csrf, "mode": "standard"})
        self.assertEqual(resp.status_code, 200)
        html = BeautifulSoup(resp.data, "html.parser")
        rid = html.select_one("[data-streamed]")["data-run"]
        self.assertIn("/r/" + rid, html.select_one("meta[http-equiv=refresh]")["content"])
        self.assertNotIn(uid, str(list(self.store.blobs)))
        self.assertEqual(len(self.store.blobs), 1)
        other = self.client()
        self.assertEqual(other.get("/r/" + rid).status_code, 404)
        self.assertNotIn(QUERY, other.get("/saved").get_data(as_text=True))
        browser = self.client(uid)
        self.assertIn(QUERY, browser.get("/saved").get_data(as_text=True))
        self.assertEqual(browser.get("/r/" + rid).status_code, 200)
        self.assertEqual(browser.get("/r/" + rid + "/export/md").status_code, 200)
        if pdf_available():
            self.assertTrue(browser.get("/r/" + rid + "/export/pdf").data.startswith(b"%PDF"))
        self.assertEqual(browser.post("/r/" + rid + "/delete", data={"csrf": csrf}).status_code, 303)
        self.assertFalse(self.store.blobs)
        self.assertTrue(self.store.cache)
        self.assertEqual(client.get("/r/" + rid).status_code, 404)
        self.assertEqual(browser.get("/r/" + rid + "/export/pdf").status_code, 404)
