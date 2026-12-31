"""Search dated records for a year, keeping event dates separate from publication dates."""
import calendar
import datetime as dt
import re
from urllib.parse import quote

from bs4 import BeautifulSoup

from . import textutil
from .providers import Candidate, Wikipedia, web_url


def requested_year(subject, today):
    """Recognise a global retrospective, never erase a named topic, place or month."""
    subject = re.sub(r"\bthis year\b", str(today.year), subject, flags=re.I)
    subject = re.sub(r"\blast year\b", str(today.year - 1), subject, flags=re.I)
    years = textutil.years_in(subject)
    if len(years) != 1:
        return None
    year = int(next(iter(years)))
    if year > today.year:
        return None
    generic = set("""happened happening everything events event major biggest important main significant key
        highlights world worldwide global year review recap rewind summary overview news stories timeline
        far around across throughout big notable historic historical developments took place shaped
        detailed comprehensive encompassing full detail report date please give tell summarize summarise
        explain list cover write look back went down""".split())
    words = set(textutil.tokens(subject)) - textutil.STOP - generic - {str(year)}
    return year if not words else None


def directions(year, count, today):
    facets = [
        ("World events", str(year), "world events year in review"),
        ("Politics and the economy", f"{year} in politics", "elections economy major events"),
        ("Science and technology", f"{year} in science", "science discoveries technology breakthroughs"),
        ("Sport and culture", f"{year} in sports", "sports and culture highlights"),
        ("Climate and environment", f"{year} in climate change", "climate extreme weather events"),
        ("Space exploration", f"{year} in spaceflight", "space missions launches"),
        ("Health", f"{year} in health", "health medicine discoveries"),
        ("Film", f"{year} in film", "film cinema awards"),
        ("International affairs", f"{year} in international relations", "international agreements summits"),
    ][:count]
    end = today.month if year == today.year else 12
    # Sample the whole elapsed period, including the most recent month.
    months = [1 + round(i * (end - 1) / max(len(facets) - 1, 1)) for i in range(len(facets))]
    return [dict(id=f"d{i+1}", label=label, queries=[f"{year} {keywords}"],
                 terms=textutil.content_terms(keywords), calendar=title,
                 archive=f"{year}/{calendar.month_name[months[i]].lower()}" if months[i] not in months[:i] else "")
            for i, (label, title, keywords) in enumerate(facets)]


MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if i}
_MONTH = "|".join(calendar.month_name[1:])
DATE = re.compile(rf"^(?:({_MONTH}) (\d{{1,2}})|(\d{{1,2}}) ({_MONTH}))\b(?:\s*[-–—:]\s*|$)", re.I)
PLANNED = re.compile(r"\b(?:scheduled to|expected to|set to|plans to|will (?:be|take|hold|host)|predicted to)\b", re.I)


def named_period(subject, today):
    """Preserve the named topic when retrieving a calendar for a particular year."""
    subject = re.sub(r"\bthis year\b", str(today.year), subject, flags=re.I)
    subject = re.sub(r"\blast year\b", str(today.year - 1), subject, flags=re.I)
    years = textutil.years_in(subject)
    if len(years) != 1 or re.search(rf"\b(?:{_MONTH})\b", subject, re.I):
        return None
    year = int(next(iter(years)))
    if re.fullmatch(rf"{year} in [\w '’-]+", subject, re.I):
        subject = "events in " + subject
    if year > today.year or not re.search(r"\b(?:happened|took place|events|year in review|timeline|recap)\b", subject, re.I):
        return None
    name = re.sub(r"^(?:.*?\b(?:happened|took place|events|year in review|timeline|recap)\b\s*)", "", subject, flags=re.I)
    name = re.sub(rf"\b{year}\b", " ", name)
    name = re.sub(r"^(?:(?:in|to|for|of|across|during|throughout|from|the)\s+)+|\s+(?:in|during|throughout|for)$",
                  "", " ".join(name.split()), flags=re.I).strip()
    if not name or not re.fullmatch(r"[\w '’-]{2,70}", name) or len(name.split()) > 7:
        return None
    return (name.title() if name.islower() else name, year)


def sample(events, limit):
    """Select events across months before taking a second event from the same month."""
    groups = {}
    for date, text in sorted(events, key=lambda e: e[0]):
        if 42 <= len(text) <= 480 and not PLANNED.search(text) and textutil.readable_ratio(text) >= .72:
            groups.setdefault(date.month, []).append((date, text))
    if len(groups) > limit:
        keys = list(groups)
        selected = [keys[round(i * (len(keys) - 1) / max(1, limit - 1))] for i in range(limit)]
        groups = {month: groups[month] for month in selected}
    chosen = []
    while groups and len(chosen) < limit:
        for month in list(groups):
            rows = groups[month]
            # Prefer developments with wider consequences over isolated incidents.
            def importance(row):
                body = row[1]
                return (bool(re.search(r"\b(?:elections?|appointed|resigns?|government|treaty|parliament|"
                                       r"president|prime minister|championship|olympic|landmark|national|"
                                       r"discovery|breakthrough|record|reform|strike|protests?)\b", body, re.I)),
                        -abs(len(body) - 155))
            idx = max(range(len(rows)), key=lambda i: importance(rows[i]))
            chosen.append(rows.pop(idx))
            if not rows:
                del groups[month]
            if len(chosen) >= limit:
                break
    return sorted(chosen)


def dated_lines(text, year, today):
    active = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("=="):
            active = None
            if re.search(r"scheduled|predicted|future events|see also|references|external links|^=+ *(?:births|deaths|obituaries) *=+$", line, re.I):
                break
            continue
        match = DATE.match(line)
        if match:
            month, day, reverse_day, reverse_month = match.groups()
            try:
                active = dt.date(year, MONTHS[(month or reverse_month).lower()], int(day or reverse_day))
            except ValueError:
                active = None
            line = line[match.end():].strip()
            if line:
                # Only standalone date headings apply to subsequent entries.
                # Skip ambiguous ranges such as "March 4–8" or cross-month spans.
                if active and active <= today and not re.match(r"^\d{1,2}\b", line):
                    yield active, line
                active = None
        elif active and active <= today and line and not line[0].isdigit():
            yield active, line


def wikipedia(fetcher, title, today, limit):
    year = int(title[:4])
    data = fetcher.get_json(Wikipedia.api, {
        "action": "query", "format": "json", "formatversion": "2", "prop": "extracts",
        "explaintext": "1", "exsectionformat": "wiki", "titles": title, "redirects": "1",
    }, ttl=3600, attempts=1)
    for page in data.get("query", {}).get("pages", []):
        if page.get("title", "").casefold() != title.casefold():
            continue
        text = page.get("extract", "")
        events = sample(dated_lines(text, year, today), limit)
        intro = []
        if title.isdigit() or title.endswith(" in sports"):
            for para in text.split("==", 1)[0].splitlines():
                for sentence in textutil.split_sentences(para):
                    if (55 <= len(sentence) <= 420 and not PLANNED.search(sentence)
                            and not re.search(r"Gregorian|lists? notable|calendar includes|current year", sentence)
                            and re.search(r"\b(?:was|were|had|saw|[a-z]{3,}ed)\b", sentence)):
                        intro.append(sentence)
        if events or intro:
            return [Candidate("Wikipedia", title, "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_")),
                              publisher="Wikimedia Foundation", kind="encyclopedia", events=events,
                              abstract="\n".join(intro[:8]), text_origin="year",
                              found_by=["Wikipedia"])]
    return []


class OnThisDay:
    name = "On This Day"
    role = "Historical events by month and links to the original reporting."
    max_queries = 9

    def search(self, fetcher, query, limit):
        if not re.fullmatch(r"\d{4}/[a-z]+", query) or query.split("/")[1] not in MONTHS:
            return []
        year, month = query.split("/")
        url = "https://www.onthisday.com/events/date/" + query
        html = fetcher.get_calendar(url)
        return self.parse(html, url, int(year), MONTHS[month], dt.date.today(), limit)

    def parse(self, html, url, year, month, today, limit):
        soup = BeautifulSoup(html, "html.parser")
        if not soup.title or f"{calendar.month_name[month]} {year}" not in soup.title.get_text():
            return []
        entries = {}
        for node in soup.select("li.event"):
            tag = node.select_one("a.date")
            if not tag or not tag.get_text(strip=True).startswith(calendar.month_abbr[month]):
                continue
            try:
                date = dt.date(year, month, int(tag.get_text(strip=True).split()[-1]))
            except (ValueError, IndexError):
                continue
            if date > today:
                continue
            tag.decompose()
            ref = node.select_one("a.ref[href]")
            link = web_url(ref.get("href")) if ref else ""
            title = (ref.get("title") or "").strip() if ref else ""
            for footnote in node.select("a.ref, sup"):
                footnote.decompose()
            text = " ".join(node.get_text(" ", strip=True).split())
            entries[date, text] = link, title
        events = sample(entries, min(limit, 5))
        if not events:
            return []
        result = [Candidate(self.name, f"Historical events in {calendar.month_name[month]} {year}", url,
                            publisher=self.name, kind="reference", events=events, found_by=[self.name])]
        for event in events:
            link, title = entries[event]
            if link and title:
                result.append(Candidate(self.name, title[:300], link, publisher=textutil.host_of(link),
                                        snippet=event[1], kind="web", found_by=[self.name]))
        return result[:limit]
