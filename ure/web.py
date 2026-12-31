"""The web app. Server-rendered pages, one small script for live progress and the source dialog."""
import datetime
import hashlib
import hmac
import json
import math
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from flask import Flask, Response, abort, g, make_response, redirect, render_template, request, send_from_directory, stream_with_context, url_for
from markupsafe import Markup, escape

from . import report as report_mod
from . import verify
from .config import Settings
from .context import Context
from .providers import provider_groups

COOKIE = "ure_uid"
NO_COOKIE_ENDPOINTS = {"static", "favicon", "fonts_css", "healthz", "robots"}

# Self-hosted Literata, variable, from the Google Fonts subsets. Each entry is
# (file name, font-style, unicode-range). Served from /fonts.css when present.
LATIN_RANGE = ("U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, "
               "U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD")
LATIN_EXT_RANGE = ("U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, "
                   "U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF")
LITERATA_FACES = (
    ("Literata-Variable.woff2", "normal", LATIN_RANGE),
    ("Literata-Variable-LatinExt.woff2", "normal", LATIN_EXT_RANGE),
    ("Literata-Variable-Italic.woff2", "italic", LATIN_RANGE),
    ("Literata-Variable-Italic-LatinExt.woff2", "italic", LATIN_EXT_RANGE),
)


def create_app(settings=None, ctx=None, *, archive=None):
    settings = settings or Settings()
    ctx = ctx or Context(settings)
    here = Path(__file__).parent
    app = Flask(__name__, static_folder=str(here / "static"), static_url_path="/static", template_folder=str(here / "templates"))
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    app.config["JSON_SORT_KEYS"] = False
    app.ure = ctx
    library = archive or ctx.db
    if settings.trust_proxy:
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    ctx.db.recover_orphans()
    ctx.db.prune(settings.retention_days)

    static_dir = Path(app.static_folder)
    font_dir = static_dir / "fonts"
    has_font = any((font_dir / name).exists() for name, _, _ in LITERATA_FACES)
    _hash_cache = {}
    hits = defaultdict(deque)
    rate_lock = threading.Lock()

    def asset(name):
        if name not in _hash_cache:
            try:
                _hash_cache[name] = hashlib.md5((static_dir / name).read_bytes()).hexdigest()[:10]
            except OSError:
                _hash_cache[name] = "0"
        return url_for("static", filename=name, v=_hash_cache[name])

    def font_url(name):
        if name not in _hash_cache:
            try:
                _hash_cache[name] = hashlib.md5((font_dir / name).read_bytes()).hexdigest()[:10]
            except OSError:
                _hash_cache[name] = "0"
        return "/static/fonts/%s?v=%s" % (name, _hash_cache[name])

    def csrf_for(uid):
        return hmac.new(settings.secret.encode(), uid.encode(), hashlib.sha256).hexdigest()[:40]

    def retry_after(uid, ip):
        if not settings.rate_runs:
            return 0
        with rate_lock:
            now = time.monotonic()
            cutoff = now - settings.rate_window
            queues = [(hits["ip:" + ip], settings.rate_runs * 3),
                      (hits["u:" + uid], settings.rate_runs)]
            wait = 0
            for queue, limit in queues:
                while queue and queue[0] <= cutoff:
                    queue.popleft()
                if len(queue) >= limit:
                    wait = max(wait, math.ceil(queue[0] - cutoff))
            if not wait:
                for queue, _ in queues:
                    queue.append(now)
            return wait

    def read_run(run_id):
        return archive.read(g.uid, run_id) if archive else ctx.db.get_run(run_id)

    def owned_run(run_id):
        run = read_run(run_id)
        if not run or run["uid"] != g.uid:
            abort(404)
        return run

    # request plumbing
    @app.before_request
    def identify():
        uid = request.cookies.get(COOKIE, "")
        g.new_uid = None
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,40}", uid):
            uid = g.new_uid = secrets.token_urlsafe(16)
        g.uid = uid

    @app.after_request
    def finish(resp):
        if g.get("new_uid") and request.endpoint not in NO_COOKIE_ENDPOINTS:
            resp.set_cookie(COOKIE, g.new_uid, max_age=365 * 86400, httponly=True, samesite="Lax", secure=settings.secure_cookies, path="/")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; "
            "font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if settings.secure_cookies:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.endpoint != "static" and "Cache-Control" not in resp.headers:
            resp.headers["Cache-Control"] = "private, no-cache"
        return resp

    @app.context_processor
    def inject():
        return {
            "provider_groups": provider_groups,
            "csrf": csrf_for(g.uid), "settings": settings, "modes": settings.modes, "LABELS": verify.LABELS,
            "DEFINITIONS": verify.DEFINITIONS, "STATUSES": verify.STATUSES, "STRENGTH": verify.STRENGTH_LABELS,
            "asset": asset, "has_font": has_font, "font_url": font_url, "providers": ctx.providers, "llm_enabled": ctx.llm.enabled,
            "pdf_ok": report_mod.pdf_available(),
            "canonical": (settings.base_url + request.path) if settings.base_url else "",
        }

    @app.template_filter("fdate")
    def fdate(ts):
        return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%-d %b %Y, %H:%M UTC")

    @app.template_filter("fday")
    def fday(iso):
        try:
            return datetime.datetime.fromisoformat(iso).strftime("%-d %B %Y")
        except (TypeError, ValueError):
            return ""

    @app.template_filter("cites")
    def cites(text):
        # Keep at least the first citation beside the word it supports.
        safe = re.sub(r"(?<=\w) (?=\[S\d+\])", "&nbsp;", str(escape(text)))
        safe = re.sub(r"\[(S\d+)\]", r'<button type="button" class="tag-inline" aria-label="Open source \1" data-sid="\1">\1</button>', safe)
        return Markup(safe)

    def csrf_ok():
        token = request.form.get("csrf") or request.headers.get("X-CSRF", "")
        if not hmac.compare_digest(token, csrf_for(g.uid)):
            abort(400)

    # pages
    @app.get("/")
    def home():
        recent = [] if g.new_uid else library.list_runs(g.uid, 5)
        return render_template("home.html", recent=recent, selected="standard", query="", error=None)

    @app.post("/research")
    def start():
        csrf_ok()
        query = " ".join((request.form.get("query") or "").split())
        mode = request.form.get("mode") if request.form.get("mode") in settings.modes else "standard"
        error = None
        if len(query) < 3:
            error = "Write at least a few words so there is something to search for."
        elif len(query) > settings.max_query_chars:
            error = f"Keep the question under {settings.max_query_chars} characters."
        if error:
            return render_template("home.html", recent=library.list_runs(g.uid, 5), selected=mode, query=query, error=error), 400
        parent_id, exclude = None, []
        if request.form.get("parent"):
            parent = read_run(request.form["parent"])
            if not parent or parent["uid"] != g.uid:
                abort(400)
            parent_id = parent["id"]
            valid = {d["id"] for d in (parent.get("plan") or [])}
            exclude = [x for x in request.form.getlist("exclude") if x in valid]
        options = {}
        if request.form.get("rewrite") == "1":
            if (not parent_id or not ctx.llm.enabled or parent["status"] != "done"
                    or query != parent["query"] or mode != parent["mode"]
                    or not (parent.get("report") or {}).get("findings")):
                abort(400)
            options["retry_from"] = parent
        ip = request.remote_addr or "unknown"
        wait = retry_after(g.uid, ip)
        if wait:
            resp = make_response(render_template(
                "home.html", recent=library.list_runs(g.uid, 5), selected=mode, query=query,
                retry_after=wait, parent_id=parent_id, exclude=exclude,
                error=f"Research limit reached. Try again in {wait} seconds. Your question is still here."
            ), 429)
            resp.headers["Retry-After"] = str(wait)
            return resp
        run_id = ctx.db.create_run(g.uid, query, mode, parent_id, exclude)
        if archive:
            # Keep the invocation alive until the result is durable, even on a cold instance.
            run = ctx.db.get_run(run_id)
            initial = render_template("run.html", run=run, mode=settings.modes[mode],
                                      events=[], last_seq=0, streamed=True)
            target = url_for("run_page", run_id=run_id)

            def stream():
                yield initial.rsplit("</body>", 1)[0]
                worker = ctx.start(run_id, **options)
                last = 0
                while worker.is_alive():
                    updates = ctx.db.events_after(run_id, last)
                    if updates:
                        last = updates[-1]["seq"]
                        yield f"<template data-progress>{escape(json.dumps(updates))}</template>"
                    else:
                        yield "<!-- waiting -->"
                    worker.join(.5)
                finished = ctx.db.get_run(run_id)
                try:
                    archive.save(finished, ctx.db.events_after(run_id))
                except Exception as exc:
                    app.logger.error("Could not archive the report (%s)", type(exc).__name__)
                    yield '<p role="alert">Unable to save this report. Please try again later.</p></body></html>'
                    return
                yield f'<meta http-equiv="refresh" content="0;url={target}"><a href="{target}">Open report</a></body></html>'

            return Response(stream_with_context(stream()), mimetype="text/html",
                            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        ctx.start(run_id, **options)
        return redirect(url_for("run_page", run_id=run_id), 303)

    @app.get("/r/<run_id>")
    def run_page(run_id):
        run = owned_run(run_id)
        cfg = settings.modes.get(run["mode"], settings.modes["standard"])
        events = run["events"] if archive else ctx.db.events_after(run_id, 0)
        if run["status"] != "done" or not run.get("report"):
            last = events[-1]["seq"] if events else 0
            return render_template("run.html", run=run, mode=cfg, events=events, last_seq=last)
        rep = run["report"]
        src = {s["sid"]: s for s in rep["sources"]}
        passages = {sid: [] for sid in src}
        for f in rep["findings"]:
            passages[f["sid"]].append(f["text"])
        dialog_data = {sid: dict(s, passages=passages[sid]) for sid, s in src.items()}
        parent = read_run(run["parent_id"]) if run.get("parent_id") else None
        if parent and parent["uid"] != g.uid:
            parent = None
        log_lines = [e["payload"]["text"] for e in events if e["kind"] == "log"]
        return render_template(
            "report.html", run=run, rep=rep, src=src, dialog_data=dialog_data, parent=parent,
            children=([r for r in archive.list_runs(g.uid) if r["parent_id"] == run_id]
                      if archive else ctx.db.children(run_id, g.uid)), log_lines=log_lines, plan=run.get("plan") or [],
        )

    @app.get("/r/<run_id>/events")
    def events(run_id):
        if archive:
            abort(404)
        owned_run(run_id)
        try:
            after = int(request.args.get("after") or request.headers.get("Last-Event-ID") or 0)
        except ValueError:
            after = 0
        db = ctx.db

        def gen():
            last, idle, began = after, 0, time.time()
            while time.time() - began < 1800:
                evs = db.events_after(run_id, last)
                for e in evs:
                    last = e["seq"]
                    yield f"id: {e['seq']}\nevent: {e['kind']}\ndata: {json.dumps(e['payload'])}\n\n"
                if evs and evs[-1]["kind"] in ("done", "failed"):
                    return
                cur = db.get_run(run_id)
                if not cur or (cur["status"] in ("done", "error") and not evs):
                    kind = "done" if cur and cur["status"] == "done" else "failed"
                    msg = json.dumps({"message": (cur or {}).get("error") or "This research is no longer available."})
                    yield f"event: {kind}\ndata: {msg}\n\n"
                    return
                if not evs:
                    idle += 1
                    if idle % 30 == 0:
                        yield ": keepalive\n\n"
                time.sleep(0.5)

        return Response(stream_with_context(gen()), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/r/<run_id>/export/<fmt>")
    def export(run_id, fmt):
        run = owned_run(run_id)
        if run["status"] != "done" or not run.get("report"):
            abort(404)
        rep = run["report"]
        slug = re.sub(r"[^a-z0-9]+", "-", run["query"].lower()).strip("-")[:50] or "research"
        if fmt == "md":
            body, mime = report_mod.render_markdown(rep), "text/markdown; charset=utf-8"
        elif fmt == "txt":
            body, mime = report_mod.render_text(rep), "text/plain; charset=utf-8"
        elif fmt == "pdf":
            if not report_mod.pdf_available():
                return render_template("error.html", code=501, title="PDF export is not installed",
                                       message="This server does not have the reportlab package. Use Markdown, or print the report from your browser and choose Save as PDF."), 501
            body, mime = report_mod.render_pdf(rep), "application/pdf"
        else:
            abort(404)
        resp = Response(body, mimetype=mime.split(";")[0])
        resp.headers["Content-Type"] = mime
        resp.headers["Content-Disposition"] = f'attachment; filename="{slug}.{fmt}"'
        return resp

    @app.post("/r/<run_id>/delete")
    def delete_run(run_id):
        csrf_ok()
        if not library.delete_run(run_id, g.uid):
            abort(404)
        if archive:
            ctx.db.delete_run(run_id, g.uid)
        return redirect(url_for("saved"), 303)

    @app.get("/saved")
    def saved():
        return render_template("saved.html", runs=library.list_runs(g.uid, 200))

    @app.post("/saved/delete-all")
    def delete_all():
        csrf_ok()
        if archive:
            archive.delete_all(g.uid)
        ctx.db.delete_all(g.uid)
        return redirect(url_for("saved"), 303)

    @app.get("/method")
    def method():
        return render_template("method.html")

    @app.get("/terms")
    def terms():
        return render_template("terms.html")

    @app.get("/privacy")
    def privacy():
        return render_template("privacy.html")

    # small endpoints
    @app.get("/favicon.ico")
    def favicon():
        resp = send_from_directory(static_dir, "favicon.ico", mimetype="image/x-icon")
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    @app.get("/fonts.css")
    def fonts_css():
        blocks = []
        for name, style, urange in LITERATA_FACES:
            if (font_dir / name).exists():
                blocks.append('@font-face{font-family:"Literata";src:url("%s") format("woff2");'
                              'font-weight:200 900;font-style:%s;font-display:swap;unicode-range:%s}'
                              % (font_url(name), style, urange))
        if not blocks:
            abort(404)
        resp = Response("\n".join(blocks), mimetype="text/css")
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    @app.get("/robots.txt")
    def robots():
        body = "User-agent: *\nDisallow: /r/\nDisallow: /research\nDisallow: /saved\n"
        return Response(body, mimetype="text/plain")

    @app.get("/healthz")
    def healthz():
        ctx.db.conn().execute("SELECT 1").fetchone()
        return Response("ok", mimetype="text/plain")

    @app.after_request
    def static_cache(resp):
        if request.endpoint == "static":
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    # errors
    def _err(code, title, message):
        return make_response(render_template("error.html", code=code, title=title, message=message), code)

    @app.errorhandler(400)
    def e400(_):
        return _err(400, "That request could not be used", "The form may have expired. Go back to the home page and try again.")

    @app.errorhandler(404)
    def e404(_):
        return _err(404, "Page not found", "There is nothing at this address, or it belongs to a different browser.")

    @app.errorhandler(413)
    def e413(_):
        return _err(413, "Request too large", "That request was larger than this server accepts.")

    @app.errorhandler(500)
    def e500(_):
        return _err(500, "Something went wrong", "The server hit an error. Try again in a moment.")

    return app
