"""Search dated records for a year, keeping event dates separate from publication dates."""
import calendar
import datetime as dt
import re
from urllib.parse import quote

from bs4 import BeautifulSoup

from . import textutil
from .providers import Candidate, Wikipedia, web_url


def review_subject(subject):
    """Remove formatting requests without removing an actual named month or topic."""
    explicit = re.search(r"\b(?:month[- ]by[- ]month|monthly (?:report|account|overview|summary|review))\b",
                         subject, re.I)
    if not (explicit or re.search(r"\b(?:happened|took place|events?|recap|timeline|year in review|"
                                  r"yearly|everything|breakdown|review of)\b", subject, re.I)):
        return subject
    if explicit:
        subject = re.sub(r"^(?:please )?(?:show|give) me ", "", subject, flags=re.I)
    subject = re.sub(r"\b(?:(?:give me|write|provide|include|with|as|in) )?(?:a |an )?(?:detailed |full )?"
                     r"(?:month[- ]by[- ]month|by month|monthly|every month|each month)"
                     r"(?: (?:account|analysis|breakdown|overview|report|timeline|summary|review)(?: of| for)?)?\b",
                     " ", subject, flags=re.I)
    return " ".join(subject.strip(" ,.!?").split())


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
    if re.fullmatch(rf"[\w ’'-]+ in {year}", subject, re.I) and not re.search(
            r"\b(?:who|how|when|did|will|what|why|which|happened|took place|events|recap|timeline)\b", subject, re.I):
        subject = "events in " + subject
    if year > today.year or not re.search(r"\b(?:happened|took place|events|year in review|timeline|recap)\b", subject, re.I):
        return None
    name = re.sub(r"^(?:.*?\b(?:happened|took place|events|year in review|timeline|recap)\b\s*)", "", subject, flags=re.I)
    name = re.sub(rf"\b{year}\b", " ", name)
    name = re.sub(r"^(?:(?:in|to|for|of|across|during|throughout|from|the)\s+)+|\s+(?:in|during|throughout|for)$",
                  "", " ".join(name.split()), flags=re.I).strip()
    if not textutil.term_set(name) or not re.fullmatch(r"[\w '’-]{2,70}", name) or len(name.split()) > 7:
        return None
    return (name.title() if name.islower() else name, year)


def sample(events, limit):
    """Select events across months before taking a second event from the same month."""
    groups = {}
    for date, text in sorted(events, key=lambda e: e[0]):
        if 26 <= len(text) <= 540 and not PLANNED.search(text) and textutil.readable_ratio(text) >= .72:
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


def topic_names(fetcher, topic):
    """Add demonyms from the requested place's own infobox, not a country list."""
    if not topic:
        return []
    names = [topic]
    data = fetcher.get_json(Wikipedia.api, {
        "action": "parse", "page": topic, "section": "0", "prop": "text",
        "format": "json", "formatversion": "2", "redirects": "1",
    }, attempts=1)
    html = data.get("parse", {}).get("text", "")
    soup = BeautifulSoup(html, "html.parser")
    for row in soup.select("table.infobox tr"):
        label, value = row.find("th"), row.find("td")
        if label and value and "demonym" in label.get_text().lower():
            for tag in value.select("sup, style"):
                tag.decompose()
            for name in value.stripped_strings:
                if re.fullmatch(r"[A-Z][\w ’'-]{2,32}", name) and len(name.split()) <= 3:
                    names.append(name)
            break
    return list(dict.fromkeys(names))


def archive_month(fetcher, year, month, through, names, limit):
    """Search a calendar independently of the annual index, retaining daily provenance."""
    title = f"Portal:Current events/{calendar.month_name[month]} {year}"
    data = fetcher.get_json(Wikipedia.api, {
        "action": "parse", "page": title, "prop": "text", "format": "json",
        "formatversion": "2", "redirects": "1",
    }, ttl=3600, attempts=1)
    page = data.get("parse", {})
    if page.get("title") != title:
        return []
    patterns = [re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I) for name in names]
    soup = BeautifulSoup(page.get("text", ""), "html.parser")
    candidates = {}
    for block in soup.select(".current-events-main, .vevent"):
        stamp = block.select_one(".dtstart")
        if not stamp:
            continue
        try:
            day = dt.date.fromisoformat(stamp.get_text(strip=True))
        except ValueError:
            continue
        if (day.year, day.month) != (year, month) or day > through:
            continue
        for li in block.select(".current-events-content li, .description li"):
            if li.find("li"):
                continue
            links = [web_url(a["href"]) for a in li.select("a.external[href]")]
            for a in li.select("a.external, sup, style"):
                a.decompose()
            body = " ".join(li.get_text().split()).strip()
            # Neither a publisher's name nor a publication date establishes relevance.
            if patterns and not any(p.search(body) for p in patterns):
                continue
            candidates[day, body] = [url for url in links if url]
    events = sample(candidates, limit)
    if not events:
        return []
    url = "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="/:")
    result = [Candidate("Wikipedia", title, url, publisher="Wikimedia Foundation",
                        kind="reference", events=events, text_origin="year", found_by=["Wikipedia"])]
    for item in events:
        for link in candidates[item][:1]:
            terms = sorted(textutil.term_set(item[1]))
            if len(terms) >= 3:
                result.append(Candidate("Wikipedia references", f"{textutil.host_of(link)} · {item[0].isoformat()}",
                                        link, kind="web", publisher=textutil.host_of(link), topics=terms,
                                        snippet=item[1], found_by=["Wikipedia references"]))
    return result


def organize(article, an, findings, mode):
    """Reconcile generated prose with dated evidence for every elapsed month."""
    year = an.get("review_year") or an["period"][1]
    end = dt.date.fromisoformat(an["through"])
    entries = {m: [] for m in range(1, end.month + 1)}
    for f in findings:
        prefix, sep, body = f["text"].partition(" — ")
        if not sep or f.get("strength") == "disputed" or re.search(r"\[S\d+\]|https?://|[<>]", body):
            continue
        try:
            day = dt.datetime.strptime(prefix, "%d %B %Y").date()
        except ValueError:
            continue
        if day.year == year and day <= end:
            entries[day.month].append((day, body, f["sid"]))

    def timestamp(sentence):
        # "In mid-May, on 12 May..." should sort on the 12th, not the 1st.
        first = None
        for match in re.finditer(rf"\b(?:(\d{{1,2}}) (?:of )?({_MONTH})|({_MONTH})(?: (\d{{1,2}})\b)?)\b", sentence):
            month = MONTHS[(match[2] or match[3]).lower()]
            if month not in entries or (first and first[0] != month):
                break
            first = month, int(match[1] or match[4] or 0)
            if first[1]:
                break
        return first

    if not any(entries.values()):
        # A topical search without a dated index may still have a useful narrative.
        if article["kind"] != "model":
            article["note"] += " No dated monthly records could be verified for the requested period."
            return
    grouped = {m: [] for m in entries}
    opening = timestamp(article["answer"])
    undated = []
    for index, section in enumerate(article["sections"]):
        last = opening if not index else None
        for p in section["paragraphs"]:
            for sentence in re.split(r"(?<=\]\.)\s+", p):
                point = timestamp(sentence)
                if point:
                    last = point
                if last:
                    grouped[last[0]].append((last[1], sentence))
                else:
                    undated.append(sentence)

    sections, missing = [], []
    if undated:
        sections.append({"heading": "Context for the year", "paragraphs": undated})
    # Use a clearly quoted dated entry if generation missed a period or a chapter failed.
    for month, rows in grouped.items():
        label = calendar.month_name[month]
        in_opening = opening and opening[0] == month
        if not rows:
            for day, body, sid in sorted(entries[month]):
                if in_opening and day.day == opening[1]:
                    continue
                rows.append((day.day, f'{day.day} {label} {year} · “{body}” [{sid}].'))
                if len(rows) >= {"quick": 1, "standard": 2, "deep": 3, "extensive": 5}[mode]:
                    break
        if not rows:
            if not in_opening:
                missing.append(label)
            continue
        paragraphs = []
        for _, line in sorted(rows, key=lambda row: row[0]):
            if paragraphs and len(paragraphs[-1].split()) + len(line.split()) < 95 and "“" not in line:
                paragraphs[-1] += " " + line
            else:
                paragraphs.append(line)
        sections.append({"heading": label, "paragraphs": paragraphs})
    if missing:
        sections.append({"heading": "Gaps in monthly coverage", "paragraphs": [
            "The search found no verified event dates for " + ", ".join(missing) +
            ". Events from those months may be missing from this account."]})
    article["sections"] = sections
    article["missing_months"] = missing
    article["months_covered"] = end.month - len(missing)
