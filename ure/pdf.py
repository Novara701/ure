"""Reading edition of the cited article. Full research records stay in the other exports."""
import io
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate

from .llm import CITE
from .providers import web_url

INK, PURPLE, MUTED = "#1A1C32", "#54438B", "#505467"
WIDTH, HEIGHT = A4


_FONT_DIR = Path(__file__).parent / "static" / "fonts" / "pdf"


@lru_cache(maxsize=1)
def _fonts():
    # Serverless hosts don't reliably supply any system fonts.
    files = {"URESerif": "NotoSerif-Regular", "URETitle": "NotoSerif-Bold",
             "UREText": "Lato-Regular", "URELabel": "Lato-Heavy"}
    for name, filename in files.items():
        pdfmetrics.registerFont(TTFont(name, str(_FONT_DIR / (filename + ".ttf"))))
    return tuple(files)


@lru_cache(maxsize=1)
def _cjk():
    font = TTFont("URECJK", str(_FONT_DIR / "DroidSansFallbackFull.ttf"))
    pdfmetrics.registerFont(font)
    return font.face.charToGlyph


def _markup(text, font):
    """Switch only unsupported runs, keeping the underlying Unicode text searchable."""
    if text.isascii():
        return escape(text)
    primary = pdfmetrics.getFont(font).face.charToGlyph
    alternate = "UREText" if font in {"URESerif", "URETitle"} else "URESerif"
    secondary = pdfmetrics.getFont(alternate).face.charToGlyph

    def choose(char):
        code = ord(char)
        if code < 128 or primary.get(code):
            return font
        if secondary.get(code):
            return alternate
        return "URECJK" if _cjk().get(code) else font

    runs = []
    for name, chars in groupby(text, choose):
        run = escape("".join(chars))
        runs.append(run if name == font else f'<font name="{name}">{run}</font>')
    return "".join(runs)


def render_article(rep, reference):
    article = rep["writeup"]
    serif, title, sans, label = _fonts()
    refs = {s["sid"]: s for s in rep["sources"]}
    links = {sid: web_url("https://doi.org/" + s["doi"] if s.get("doi") else s.get("url"))
             for sid, s in refs.items()}
    used = []

    def linked(sid, text):
        url = links.get(sid)
        return f'<link href={quoteattr(url)}>{text}</link>' if url else text

    def cite(match):
        sid = match[1]
        if sid not in used and sid in refs:
            used.append(sid)
        return linked(sid, f'<font name="{label}" size="8.6" color="{PURPLE}">[{sid}]</font>')

    def frame(canvas, doc):
        canvas.setFillColor(HexColor("#FCFBF8"))
        canvas.rect(0, 0, WIDTH, HEIGHT, stroke=0, fill=1)
        canvas.setFillColor(HexColor(PURPLE))
        canvas.rect(44, HEIGHT-40, 14, 4, stroke=0, fill=1)
        canvas.setFont(label, 9)
        canvas.drawString(66, HEIGHT-41, "U-R-E     /     " + rep["scope"]["subject_area"].upper())
        canvas.setFont(label, 8.5)
        canvas.setFillColor(HexColor(MUTED))
        canvas.drawRightString(WIDTH-44, HEIGHT-41, rep["mode_label"].upper() + "     /     " + rep["generated_at"][:10])
        canvas.setStrokeColor(HexColor("#D4D1DF"))
        canvas.setLineWidth(.6)
        for y in (HEIGHT-55, 48):
            canvas.line(44, y, WIDTH-44, y)
        canvas.setFont(sans, 9)
        footer = ("Open the linked references to check the evidence behind each claim." if article["model"]
                  else "Selected source quotations. Open the linked references for context.")
        canvas.drawString(44, 30, footer)
        canvas.setFont(label, 9)
        canvas.drawRightString(WIDTH-44, 30, f"U-R-E     /     {doc.page:02d}")

    def style(font, size, leading, color=INK, **kwargs):
        return ParagraphStyle(font, fontName=font, fontSize=size, leading=leading,
                              textColor=HexColor(color), allowWidows=0, **kwargs)

    headline = style(title, 24, 31, rightIndent=54, spaceAfter=27, keepWithNext=True)
    intro = style(serif, 10.9, 16.3, leftIndent=14, rightIndent=14, spaceAfter=25,
                  backColor=HexColor("#EFECF6"), borderPadding=13, borderRadius=7)
    heading = style(label, 14.5, 18, PURPLE, spaceBefore=12, spaceAfter=5, keepWithNext=True)
    body = style(serif, 11.2, 17.3, spaceAfter=6)
    small = style(sans, 9.5, 13, MUTED, spaceBefore=4)
    subtitle = style(label, 9, 13, MUTED, spaceBefore=12, spaceAfter=4, keepWithNext=True)
    source = style(sans, 9.7, 13, PURPLE, leftIndent=26, firstLineIndent=-26, spaceAfter=3)

    def paragraph(line, fmt=body, prefix=""):
        return Paragraph(prefix + CITE.sub(cite, _markup(line, fmt.fontName).replace(" [S", "&nbsp;[S")), fmt)

    summary_label = "YEAR IN REVIEW" if "months_covered" in article else "THE SHORT ANSWER"
    story = [Paragraph(_markup(rep["query"], title), headline),
             paragraph(article["answer"], intro,
                       f'<font name="{label}" color="{PURPLE}" size="9">{summary_label}</font><br/>')]
    if rep["scope"].get("freshness"):
        story.append(Paragraph(_markup(rep["scope"]["freshness"], sans), small))
    if article.get("incomplete") or any(refs[sid].get("type") in {"Public post", "Episode description"} for sid in used):
        story.append(Paragraph(_markup(article["note"], sans), small))
    for section in article["sections"]:
        story.append(Paragraph(_markup(section["heading"], label), heading))
        story.extend(paragraph(p) for p in section["paragraphs"])
    if any(refs[sid]["status"] == "conflicting" for sid in used):
        story.append(Paragraph("Some cited sources may disagree. See the comparison in the full research record.", small))
    if used and rep["mode"] in {"deep", "extensive"}:
        method = rep["method"]
        searches = sum(method.get("searches", {}).values())
        providers = len([v for v in method.get("searches", {}).values() if v])
        abstracts = sum(refs[sid]["retrieval"].startswith("Abstract") for sid in used)
        note = (f"U-R-E selected {len(refs)} sources from {searches} searches across {providers} providers. "
                f"The article cites {len(used)} of those sources.")
        if abstracts:
            note += f" Only an abstract was available for {abstracts} of the cited sources."
        note += " Citation checks cover source identifiers and figures. Interpretations still require review."
        story.extend([Paragraph("Research scope and limitations", heading), Paragraph(note, small)])
    if used:
        story.append(Paragraph("SOURCES     /     OPEN A REFERENCE TO READ THE ORIGINAL", subtitle))
        for sid in used:
            s = refs[sid]
            note = " (abstract only)" if s["retrieval"].startswith("Abstract") else ""
            if s.get("type") == "Public post":
                note = " (public post, claims unverified)"
            elif s.get("type") == "Episode description":
                note = " (episode notes only)"
            text = _markup(reference(s) + note, sans)
            badge = f'<font name="{label}" color="#936630">[{sid}]</font>'
            entry = Paragraph(badge + "&nbsp;&nbsp;&nbsp; " + linked(sid, text), source)
            if sid in used[-3:-1]:
                entry.keepWithNext = True
            story.append(entry)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=38, rightMargin=38, topMargin=64, bottomMargin=52,
                            title=rep["query"][:150], author="U-R-E")
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return buf.getvalue()
