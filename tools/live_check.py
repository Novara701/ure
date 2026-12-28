"""Run this on a machine with internet access before relying on U-R-E.
It checks each enabled provider with a public sample query and tests page retrieval.
Exit status is 0 only if every check passed."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ure.config import Settings  # noqa: E402
from ure.net import Fetcher  # noqa: E402
from ure.providers import NewsFeed, Wikipedia, crossref_lookup, default_providers  # noqa: E402
from ure import textutil  # noqa: E402

SAMPLES = {
    "Apple Podcasts": "What did Dylan Page cover this week?",
    "TikTok": "https://www.tiktok.com/@scout2015/video/6718335390845095173",
    "YouTube": "https://www.youtube.com/watch?v=wyDyJ4dcPXY",
    "Mastodon": "python", "Hacker News": "python", "Lemmy": "linux", "DEV Community": "python",
    "Reddit": "football", "X": "football", "TechCrunch": "apple",
    "On This Day": "2020/january", "Internet Archive": "church history", "Stack Overflow": "python sort list",
    "UN News": "latest news", "France 24": "latest news", "The Guardian": "latest news",
    "Mwmbl": "church leadership", "Wikisource": "bible faith", "Europe PMC": "sleep memory",
    "World Bank": "Nigeria inflation", "BBC News": "news", "Al Jazeera": "news", "GDELT": "football",
}
failures = 0


def check(name, fn):
    global failures
    try:
        ok, detail = fn()
    except Exception as e:  # report, never crash
        ok, detail = False, f"{type(e).__name__}: {e}"
    print(("PASS  " if ok else "FAIL  ") + name + ("  " + detail if detail else ""))
    failures += 0 if ok else 1


s = Settings()
f = Fetcher(s)
providers = default_providers(s)
enabled = {p.name for p in providers}
if not s.contact_email and enabled & {"OpenAlex", "Crossref"}:
    print("Note: URE_CONTACT_EMAIL is not set. OpenAlex and Crossref give faster, more reliable service when you identify yourself.\n")


def provider(p):
    def run():
        sample = "latest news" if isinstance(p, NewsFeed) else "sleep deprivation memory"
        got = p.search(f, SAMPLES.get(p.name, sample), 5)
        if not got:
            return False, "no results parsed"
        c = got[0]
        has_text = sum(1 for x in got if x.abstract or x.post_text)
        return True, f"{len(got)} results, {has_text} with text, first: {c.title[:70]!r}"
    return run


for p in providers:
    check(f"{p.name} search", provider(p))


def wiki_full():
    text = Wikipedia().full_text(f, "Sleep deprivation")
    return len(text) > 2000, f"{len(text)} characters"


def doi():
    rec = crossref_lookup(f, "10.1038/nature14539")
    title = (rec or {}).get("title", [""])[0]
    return bool(rec), f"title: {title[:60]!r}"


def doi_missing():
    return crossref_lookup(f, "10.9999/this-doi-does-not-exist") is None, "Crossref reported it as not found"


def page():
    r = f.fetch_document("https://en.wikipedia.org/wiki/Sleep_deprivation")
    n = len(textutil.split_sentences(r.text)) if r.ok else 0
    return r.ok and n > 20, r.reason or f"{len(r.text)} characters, {n} sentences"


def private_refused():
    r = f.fetch_document("http://127.0.0.1/")
    return (not r.ok), r.reason


if not providers:
    print("FAIL  No search providers enabled.")
    failures += 1
if "Wikipedia" in enabled:
    check("Wikipedia full article text", wiki_full)
    check("Guarded page fetch and robots.txt", page)
if "Crossref" in enabled:
    check("Crossref DOI lookup (known DOI)", doi)
    check("Crossref DOI lookup (unknown DOI)", doi_missing)
check("Private address is refused", private_refused)
print("\n" + ("All checks passed." if not failures else f"{failures} check(s) failed. Other providers can still return results."))
sys.exit(1 if failures else 0)
