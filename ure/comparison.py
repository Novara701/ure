"""Turn open-ended rankings into searches for evidence of the requested quality.

The vocabulary contains criteria and roles only. Names for follow-up queries must
come from the results, and a search preview can never supply a finding.
"""
import re

from . import textutil

METRICS = {
    "strongest": ("feats of strength", "great strength", "strength strong powerful lifted carried wrestling"),
    "fastest": ("speed records", "fastest time", "speed sprint record seconds time pace"),
    "greatest": ("achievements", "legacy", "achievement record won victory award influence legacy"),
    "best": ("performance", "records", "record won victory award performance rating title"),
    "most successful": ("achievements", "records", "record won victories success awards titles"),
    "most influential": ("influence", "legacy", "influence inspired changed impact legacy"),
    "most powerful": ("power", "influence", "power control influence military ruled territory"),
    "deadliest": ("fatalities", "death toll", "killed deaths fatalities casualties mortality"),
}
ROLES = {
    "warrior": ("wrestlers", "general", "warrior battle army commander soldier combat campaign fought"),
    "fighter": ("fighters", "champion", "fight fighter combat champion title bout"),
    "ruler": ("rulers", "monarch", "emperor queen king ruled throne reign"),
    "general": ("military leaders", "commander", "battle army commander general campaign military"),
    "player": ("players", "champion", "player team match tournament league season championship"),
    "athlete": ("athletes", "champion", "athlete medal olympic champion games event"),
    "runner": ("runners", "athlete", "runner athlete race olympic marathon sprint"),
    "inventor": ("inventors", "pioneer", "inventor invention invented patent developed"),
}
BROAD = {"world", "time", "history", "ever", "ancient", "modern", "medieval", "historical"}
FICTION = re.compile(r"\b(?:video game|superhero|comic books?|television series|fictional character|anime)\b", re.I)
ANTIQUITY = re.compile(r"\b(?:ancient|antiquity|BC|BCE|mythology|epic|[1-5](?:st|nd|rd|th) century (?:CE|AD))\b", re.I)


def subject_terms(title, subjects):
    """A page devoted to one side of an explicit comparison need not mention the other."""
    heading = textutil.term_set(title)
    for item in subjects or ():
        terms = textutil.term_set(item)
        if terms and terms <= heading:
            return terms
    return set()


def criterion(question, subject):
    if not re.match(r"^(who|what|which|rank|name)\b", question, re.I):
        return None
    for metric, (measure, phrase, words) in METRICS.items():
        if not re.search(r"\b" + metric + r"\b", subject, re.I):
            continue
        rest = re.sub(r"\b" + metric + r"\b", "", subject, flags=re.I)
        terms = textutil.term_set(rest)
        role = next((r for r in ROLES if r in terms), "")
        context = terms - BROAD - {role}
        if not role and not context:
            return None
        return dict(metric=metric, measure=measure, phrase=phrase, role=role,
                    indicators=sorted(textutil.term_set(words)), context=sorted(context),
                    ancient="ancient" in terms, subject=" ".join(
                        w for w in textutil.tokens(rest) if w not in textutil.STOP and w not in {"world", "ever", "time"}))
    return None


def facets(spec):
    subject = spec["subject"]
    role = spec["role"]
    first, second, _ = ROLES.get(role, ("", "", ""))
    if spec["metric"] != "strongest" and role == "warrior":
        first = "warriors"
    scope = " ".join(w for w in subject.split() if textutil.stem(w) != role)
    phrase = spec["phrase"]
    if role and spec["ancient"]:
        return [("Recorded achievements", f"{scope} {spec['measure']} {first}"),
                ("Historical accounts", f'"{phrase}" "{second}" "BC" {subject.replace("ancient", "").strip()}'),
                ("Epic traditions", f"{scope} epic {role}s {phrase.split()[-1]} hero")]
    return [("Records and results", f"{subject} {spec['measure']}"),
            ("Other contenders", f"{scope} {second} {phrase}".strip()),
            ("Comparative evidence", f"{subject} ranking comparison")]


def profile(candidate, spec):
    """Recognize plausible biographies without treating a high search position as proof."""
    lead = candidate.abstract[:1800]
    title = candidate.title
    if (candidate.provider != "Wikipedia" or not spec["role"] or not lead or not title or len(title.split()) > 7
            or title.startswith(("List of ", "History of ")) or not title[0].isupper()):
        return False
    if FICTION.search(lead[:400]) and not set(spec["context"]) & {"fictional", "anime", "comic"}:
        return False
    if spec["ancient"] and not ANTIQUITY.search(lead[:500]):
        return False
    if re.search(r"\b(?:are|were) (?:a |an |the )?(?:group|race|people|tribe|women|men|warriors|series|class)\b", lead[:250], re.I):
        return False
    terms = textutil.term_set(lead)
    if spec["context"] and not terms.intersection(spec["context"]):
        return False
    roles = textutil.term_set(ROLES[spec["role"]][2])
    if spec["role"] == "warrior":
        roles |= {"wrestler", "athlete", "hero", "wrestl"}
    return bool(terms & roles and re.search(
        r"\b(?:he|she|his|her|born|died|son of|daughter of|was an?|is an?|is the)\b", lead[:700], re.I))


def passages(text, name, spec, direction, limit=5):
    """Keep identity, concrete feats and context together, in reading order."""
    terms = textutil.term_set(name)
    if not terms or not terms <= textutil.term_set(text[:5000]):
        return []
    indicators = set(spec["indicators"])
    roles = textutil.term_set(ROLES[spec["role"]][2])
    scored = []
    for para in text.splitlines():
        for line in textutil.split_sentences(para):
            if not 40 <= len(line) <= 480 or "http" in line or textutil.readable_ratio(line) < .72:
                continue
            if re.search(r"^(?:see also|sister projects|references|external links)|disclaimer|still going strong", line, re.I):
                continue
            words = textutil.term_set(line)
            hits = words & indicators
            if re.search(r"\d[- ]strong\b|\bstrong (?:role|support|interest|opposition|army)\b", line, re.I):
                hits.discard("strong")
            support = words & roles
            score = 2 * len(hits) + min(2, len(support)) + .4 * bool(terms & words)
            if not scored and terms & words:
                score += 3.5
            if terms & words and support:
                score += 1
            if spec["ancient"] and re.search(r"\b(?:medieval|modern|renaissance|statues|film)\b", line, re.I):
                continue
            if score >= 1:
                scored.append((score, line, hits, support))
    if not any(hits for _, _, hits, _ in scored):
        return []
    chosen = set()
    for field in (2, 3):
        indexes = [i for i, item in enumerate(scored) if item[field]]
        if indexes:
            chosen.add(max(indexes, key=lambda i: scored[i][0]))
    for i in sorted(range(len(scored)), key=lambda i: -scored[i][0]):
        if len(chosen) >= limit:
            break
        chosen.add(i)
    return [{"text": scored[i][1], "score": scored[i][0], "direction": direction} for i in sorted(chosen)]


def followups(pool, directions, spec):
    """Take one biography per angle before spending the remaining search budget."""
    leads = []
    for d in directions:
        options = [c for c in pool.values() if d["id"] in c.directions and profile(c, spec)]
        if not options:
            continue
        # Wikipedia returns results in relevance order. Prefer a direct match to the metric.
        def fit(c):
            lead = c.abstract[:500]
            biography = bool(re.search(r"\b(?:he|she|his|her|born|died)\b", lead, re.I))
            dated = bool(re.search(r"\d+\s*(?:BC|AD|BCE|CE)\b", lead))
            return (dated if spec["ancient"] and d["label"] != "Epic traditions" else False,
                    bool(textutil.term_set(lead) & set(spec["indicators"])), biography)
        best = max(options, key=fit)
        if best.focus:
            continue
        best.focus, best.focus_direction = best.title.partition(" (")[0], d["id"]
        leads.append(best)
    return leads


def match_followup(candidate, name):
    """A web result needs the entity in its title or a primary text preview."""
    terms = textutil.term_set(name)
    title = textutil.term_set(candidate.title)
    if not terms or FICTION.search(candidate.title) or title & {"fandom", "wikiwand", "wikipedia", "reddit", "youtube"}:
        return False
    if candidate.provider == "Wikisource":
        return bool(title & terms and terms <= title | textutil.term_set(candidate.snippet))
    if "/@" in candidate.url or textutil.host_of(candidate.url).endswith((".fandom.com", ".wikia.com")):
        return False
    return terms <= title


# Extract only explicitly attributed actions. Names are bound to the profile by the
# search step, never inferred from a pronoun in an unrelated page.
_ACTION = re.compile(
    r"\b(?:could|was able to|is said to|was known to) (lift|carry|throw|pull|push|hold|drag) "
    r"([^.!?;:]{2,100})[.!?]?$|"
    r"\b(?:such as|known for|credited with) (lifting|carrying|throwing|pulling|pushing|holding|dragging) "
    r"([^.!?;:]{2,100})[.!?]?$", re.I)
_WEIGHT = re.compile(r"\b(?:kg|kilograms?|lbs?|pounds?|tonnes?|tons?|kilos?|stones?|grams?|ounces?)\b", re.I)


def illustrate(article, spec, sources, findings):
    """Check that a strength verdict actually discusses physical feats.

    When the prose only discusses reputation or victories, use brief attributed
    action phrases. Decline to compare ambiguous, negated or measured claims.
    """
    if not spec or spec["metric"] != "strongest" or not spec["role"] or article["kind"] != "model":
        return
    body = " ".join([article["answer"], *(s["heading"] + " " + " ".join(s["paragraphs"])
                                         for s in article["sections"])])
    if re.search(r"\b(?:lift|carr(?:y|i)|thro[wv]|pull|push|hold|drag)\w*\b", body, re.I):
        return
    names = {s["sid"]: s["focus"] for s in sources if s.get("focus") and s["status"] == "verified"}
    feats = {}
    for finding in findings:
        sid, line = finding["sid"], finding["text"]
        name = names.get(sid)
        if not name or name not in body or textutil.has_negation(line) or _WEIGHT.search(line):
            continue
        match = _ACTION.search(line)
        if not match or "strength" not in line.lower():
            continue
        verb, obj = (match[1] or match[3]).lower(), (match[2] or match[4]).strip()
        if re.search(r"\b(?:or|but|and|if|although|unless|according|reportedly)\b|[<>\[\]{}]", obj, re.I):
            continue
        if not match[1] and not re.search(r"\b(?:his|her|their) feats? of strength\b", line, re.I):
            continue
        if match[1]:
            if not textutil.term_set(name) <= textutil.term_set(line[:match.start()]):
                continue
            verb += "ing"
        if len(obj.split()) > 16 or any(ch.isdigit() for ch in obj) or not re.match(r"^(?:a|an|the) ", obj, re.I):
            continue
        if name not in feats or len(obj) > len(feats[name][1]):
            feats[name] = (verb, obj, sid)
    if len(feats) < 2:
        return
    first, second = sorted(feats, key=body.index)[:2]
    verb, obj, sid = feats[first]
    other, item, ref = feats[second]
    if sid == ref:
        return
    example = (f"One account credits {first} with {verb} {obj} [{sid}]. "
               f"Another describes {second} {other} {item} [{ref}]. "
               f"Neither passage gives the weight involved, so these stories cannot settle who was stronger [{sid}] [{ref}].")
    article["sections"] = [*article["sections"], {"heading": "What the feats tell us", "paragraphs": [example]}]
