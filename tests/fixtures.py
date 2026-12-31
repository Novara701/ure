"""Synthetic data for tests. Every title says "test fixture" because none of it is a real publication."""
import tempfile
from pathlib import Path

from ure.config import Settings
from ure.context import Context
from ure.db import DB
from ure.net import FetchResult, ProviderError
from ure.providers import default_providers

QUERY = "How does sleep deprivation affect memory consolidation?"

A_TEXT = (
    "Sleep deprivation impairs memory consolidation in healthy adults across several tasks and conditions.\n"
    "In the trial, sleep deprivation reduced memory consolidation by 35 percent in adults after one night without rest.\n"
    "Participants who slept normally recalled more of the learned material on the following morning than the others.\n"
    "The authors describe the protocol, the recruitment of volunteers and the scoring of recall in the methods section."
)
C_TEXT = (
    "Mood was recorded each evening during the observation period using a short written questionnaire.\n"
    "Participants reported irritability and low motivation at the end of the observation period in most sessions.\n"
    "The questionnaire results were compared across groups and plotted by day for the supplementary material.\n"
    "Recruitment took place at three universities and the volunteers received a small payment for their time."
)
WIKI_FULL = (
    "Sleep deprivation is the condition of not having adequate sleep. Sleep deprivation affects memory and the consolidation of learning. "
    "Chronic sleep deprivation also has effects on attention and mood. " * 3
)

OPENALEX = {
    "results": [
        {
            "id": "https://openalex.org/W1", "doi": "https://doi.org/10.9999/fixture.a", "display_name": "Sleep deprivation and memory consolidation in adults (test fixture A)",
            "publication_year": 2019, "type": "article", "cited_by_count": 40,
            "authorships": [{"author": {"display_name": "A. Author"}}, {"author": {"display_name": "B. Author"}}],
            "primary_location": {"landing_page_url": "https://doi.org/10.9999/fixture.a", "source": {"display_name": "Journal of Test Fixtures", "host_organization_name": "Fixture Press"}},
            "best_oa_location": {"landing_page_url": "https://repo.example.org/a.html", "pdf_url": None},
            "abstract_inverted_index": {"Sleep": [0], "deprivation": [1], "impairs": [2], "memory": [3], "consolidation.": [4]},
            "topics": [{"display_name": "Sleep and memory"}, {"display_name": "Cognitive performance"}],
        },
        {
            "id": "https://openalex.org/W2", "doi": "https://doi.org/10.9999/fixture.b", "display_name": "Memory and sleep loss: a review (test fixture B)",
            "publication_year": 2021, "type": "article", "cited_by_count": 12,
            "authorships": [{"author": {"display_name": "C. Author"}}],
            "primary_location": {"landing_page_url": "https://doi.org/10.9999/fixture.b", "source": {"display_name": "Review of Test Fixtures", "host_organization_name": "Other Press"}},
            "best_oa_location": None,
            "abstract_inverted_index": {
                w: [i] for i, w in enumerate(
                    "The review reports that memory consolidation declines after sleep deprivation, with a 20 percent drop in recall of adults.".split()
                )
            },
            "topics": [{"display_name": "Sleep and memory"}],
        },
        {
            "id": "https://openalex.org/W3", "doi": "https://doi.org/10.9999/fixture.c", "display_name": "Sleep deprivation effects on mood and memory (test fixture C)",
            "publication_year": 2018, "type": "article", "cited_by_count": 3, "authorships": [],
            "primary_location": {"landing_page_url": "https://doi.org/10.9999/fixture.c", "source": {"display_name": "Journal of Test Fixtures", "host_organization_name": "Fixture Press"}},
            "best_oa_location": {"landing_page_url": "https://repo.example.org/c.html"},
            "abstract_inverted_index": {w: [i] for i, w in enumerate("Mood changes were recorded across the sleep deprivation period.".split())},
            "topics": [{"display_name": "Cognitive performance"}],
        },
    ]
}
CROSSREF = {
    "message": {
        "items": [
            {"DOI": "10.9999/fixture.a", "title": ["Sleep deprivation and memory consolidation in adults (test fixture A)"], "issued": {"date-parts": [[2019]]}, "type": "journal-article",
             "URL": "https://doi.org/10.9999/fixture.a", "publisher": "Fixture Press"},
            {"DOI": "10.9999/fixture.e", "title": ["Slow wave sleep and consolidation of memory after sleep deprivation (test fixture E)"], "issued": {"date-parts": [[2025, 3]]},
             "type": "journal-article", "URL": "https://doi.org/10.9999/fixture.e", "publisher": "Fixture Press", "container-title": ["Journal of Test Fixtures"],
             "abstract": "<jats:p>Sleep deprivation reduces slow wave sleep and the consolidation of memory on the second night of recovery.</jats:p>",
             "author": [{"given": "D.", "family": "Author"}]},
            {"DOI": "10.9999/fixture.f", "title": ["Sleep deprivation memory consolidation dataset (test fixture F)"], "issued": {"date-parts": [[2020]]}, "type": "dataset",
             "URL": "https://doi.org/10.9999/fixture.f", "publisher": "Data Press"},
        ]
    }
}
WIKI = {
    "query": {"pages": [
        {"pageid": 1, "index": 1, "title": "Sleep deprivation", "fullurl": "https://en.wikipedia.org/wiki/Sleep_deprivation",
         "extract": "Sleep deprivation is the condition of not having adequate sleep. Sleep deprivation affects memory and the consolidation of learning."},
        {"pageid": 2, "index": 2, "title": "Sleep (disambiguation)", "fullurl": "https://en.wikipedia.org/wiki/Sleep_(disambiguation)", "extract": "Sleep may refer to: rest."},
    ]}
}
CROSSREF_RECORDS = {
    "10.9999/fixture.a": {"title": ["Sleep deprivation and memory consolidation in adults (test fixture A)"]},
    "10.9999/fixture.b": {"title": ["Memory and sleep loss: a review (test fixture B)"]},
    "10.9999/fixture.c": {"title": ["A different work entirely"]},
}
PAGES = {
    "https://repo.example.org/a.html": FetchResult(True, "", 200, "html", A_TEXT, "https://repo.example.org/a.html"),
    "https://repo.example.org/c.html": FetchResult(True, "", 200, "html", C_TEXT, "https://repo.example.org/c.html"),
    "https://doi.org/10.9999/fixture.b": FetchResult(False, "access is restricted (HTTP 403)", 403),
}


class FakeFetcher:
    """Stands in for net.Fetcher. Answers every provider request from the synthetic data above."""

    def __init__(self, settings, fail=()):
        self.s = settings
        self.fail = set(fail)
        self.calls = []

    def get_feed(self, url, ttl=0):
        self.calls.append(("feed", url))
        return []

    def get_json(self, url, params=None, ttl=0, **kwargs):
        self.calls.append((url, params))
        for domain, name in (("mwmbl.org", "Mwmbl"), ("ebi.ac.uk", "Europe PMC"), ("wikisource.org", "Wikisource"),
                             ("gdeltproject.org", "GDELT"), ("search.brave.com", "Brave")):
            if domain in url:
                if name in self.fail:
                    raise ProviderError("timeout")
                return {}
        if "openalex" in url:
            if "OpenAlex" in self.fail:
                raise ProviderError("HTTP 503", 503)
            return OPENALEX
        if "crossref.org/works/" in url:
            doi = url.split("/works/", 1)[1]
            rec = CROSSREF_RECORDS.get(doi)
            if rec is None:
                raise ProviderError("HTTP 404", 404)
            return {"message": rec}
        if "crossref.org" in url:
            if "Crossref" in self.fail:
                raise ProviderError("HTTP 500", 500)
            return CROSSREF
        if "wikipedia" in url:
            if "Wikipedia" in self.fail:
                raise ProviderError("timeout")
            if params and "titles" in params:
                return {"query": {"pages": [{"title": params["titles"], "extract": WIKI_FULL}]}}
            return WIKI
        raise AssertionError("unexpected url " + url)

    def fetch_document(self, url):
        self.calls.append(("doc", url))
        return PAGES.get(url, FetchResult(False, "the page no longer exists", 404))


def make_context(tmp=None, fail=(), llm=None, **overrides):
    tmp = tmp or tempfile.mkdtemp(prefix="ure-test-")
    # Offline tests must never use a developer's hosted account.
    for option in ("llm_base_url", "llm_model", "llm_key", "llm_label"):
        overrides.setdefault(option, "")
    settings = Settings(data_dir=Path(tmp), pace_seconds=0, backoff=0, workers=4, **overrides)
    db = DB(settings.db_path)
    fetcher = FakeFetcher(settings, fail)

    class SyncContext(Context):
        def start(self, run_id, wait=False, *, retry_from=None):
            self._guarded(run_id, retry_from)

    ctx = SyncContext(settings, db=db, fetcher=fetcher, llm=llm, providers=default_providers(settings))
    return ctx


def run_once(ctx, query=QUERY, mode="standard", uid="u" * 20, parent=None, exclude=None):
    run_id = ctx.db.create_run(uid, query, mode, parent, exclude or [])
    ctx.start(run_id)
    return run_id
