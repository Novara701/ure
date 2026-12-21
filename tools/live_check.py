"""Run this on a machine with internet access before relying on U-R-E.
It calls the real OpenAlex, Crossref and Wikipedia APIs and the guarded page fetcher, and says what worked.
Exit status is 0 only if every check passed."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ure.config import Settings  # noqa: E402
from ure.net import Fetcher  # noqa: E402
from ure.providers import Crossref, OpenAlex, Wikipedia, crossref_lookup  # noqa: E402
from ure import textutil  # noqa: E402

QUERY = "sleep deprivation memory"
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
print(f"User agent sent: {s.user_agent}")
if not s.contact_email:
    print("Note: URE_CONTACT_EMAIL is not set. OpenAlex and Crossref give faster, more reliable service when you identify yourself.\n")


def provider(p):
    def run():
        got = p.search(f, QUERY, 5)
        if not got:
            return False, "no results parsed"
        c = got[0]
        has_text = sum(1 for x in got if x.abstract)
        return True, f"{len(got)} results, {has_text} with text, first: {c.title[:70]!r}"
    return run


for p in (OpenAlex(), Crossref(), Wikipedia()):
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


check("Wikipedia full article text", wiki_full)
check("Crossref DOI lookup (known DOI)", doi)
check("Crossref DOI lookup (unknown DOI)", doi_missing)
check("Guarded page fetch and robots.txt", page)
check("Private address is refused", private_refused)
print("\n" + ("All checks passed." if not failures else f"{failures} check(s) failed. Send me this output."))
sys.exit(1 if failures else 0)
