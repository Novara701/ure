"""Holds the long-lived pieces the web app and the pipeline share."""
import logging
import threading

from . import pipeline
from .db import DB
from .llm import LLM
from .net import Fetcher
from .providers import default_providers

log = logging.getLogger("ure")


class Context:
    def __init__(self, settings, db=None, fetcher=None, llm=None, providers=None):
        self.settings = settings
        self.db = db or DB(settings.db_path)
        self.fetcher = fetcher or Fetcher(settings, self.db)
        self.llm = llm or LLM(settings)
        self.providers = providers if providers is not None else default_providers(settings)
        self._slots = threading.BoundedSemaphore(max(1, settings.max_concurrent_runs))

    def _guarded(self, run_id, retry_from=None):
        with self._slots:
            self.db.set_status(run_id, "running", stage="Starting")
            pipeline.run(self, run_id, retry_from)

    def start(self, run_id, wait=False, *, retry_from=None):
        t = threading.Thread(target=self._guarded, args=(run_id, retry_from), daemon=True, name=f"run-{run_id}")
        t.start()
        if wait:
            t.join()
        return t
