"""Vercel's Flask entrypoint. Local development still uses run.py."""
import hmac
import os
import tempfile

from ure.config import Settings
from ure.web import create_app


def build_app():
    if not os.getenv("VERCEL"):
        return create_app()
    from ure.archive import Archive

    settings = Settings(data_dir=tempfile.mkdtemp(prefix="ure-"), secure_cookies=True)
    if not os.getenv("URE_SECRET"):
        raise RuntimeError("Set URE_SECRET to the same random value across production instances.")
    # Leave headroom for writing, saving the report and responding within five minutes.
    settings.run_timeout = 275
    settings.llm_timeout = min(settings.llm_timeout, 165)
    for mode in settings.modes.values():
        mode["budget"] = min(mode["budget"], 95)
    from flask import abort, request

    archive = Archive(settings)
    hosted = create_app(settings, archive=archive)

    @hosted.get("/internal/prune")
    def prune():
        secret = os.environ.get("CRON_SECRET")
        if not secret or not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + secret):
            abort(404)
        return {"expired": archive.prune()}

    return hosted


app = build_app()
