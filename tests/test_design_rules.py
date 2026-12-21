"""Guard the shared design tokens, accessibility and local-only UI resources."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "ure"
TEMPLATES = sorted((ROOT / "templates").glob("*.html"))
CSS = (ROOT / "static" / "ure.css").read_text()
SCRIPTS = [(p.name, p.read_text()) for p in sorted((ROOT / "static").glob("*.js"))]
JS = "\n".join(text for _, text in SCRIPTS)
SVG = (ROOT / "static" / "favicon.svg").read_text()
UI_FILES = [(p.name, p.read_text()) for p in TEMPLATES] + SCRIPTS + [("ure.css", CSS), ("favicon.svg", SVG)]
PY_UI = [(p.name, p.read_text()) for p in (ROOT / "report.py", ROOT / "verify.py", ROOT / "web.py", ROOT / "config.py", ROOT / "understand.py")]


class DesignRules(unittest.TestCase):
    def test_no_em_or_en_dashes_in_anything_a_visitor_can_read(self):
        for name, text in UI_FILES + PY_UI:
            self.assertNotIn("\u2014", text, name)
            self.assertNotIn("\u2013", text, name)

    def test_decorative_layers_do_not_capture_input(self):
        home = (ROOT / "templates" / "home.html").read_text()
        self.assertIn('class="sky" aria-hidden="true"', home)
        self.assertRegex(CSS, r"\.sky\s*\{[^}]*pointer-events:\s*none")
        for word in ("text-shadow", "backdrop-filter", "blur(", "drop-shadow"):
            self.assertNotIn(word, CSS.lower(), word)

    def test_text_contrast_in_both_themes(self):
        def luminance(value):
            rgb = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
            linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
            return sum(x * weight for x, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

        for selector in (":root", ':root[data-theme="light"]'):
            rules = CSS.split(selector + " {", 1)[1].split("}", 1)[0]
            colors = dict(re.findall(r"--(\w+): #([A-F0-9]{6})", rules))
            for background in ("ground", "surface", "panel"):
                for text in ("ink", "ink2", "accent", "quiet"):
                    a, b = sorted([luminance(colors[text]), luminance(colors[background])])
                    self.assertGreaterEqual((b + 0.05) / (a + 0.05), 4.5, (selector, text, background))

    def test_corner_scale(self):
        for value in re.findall(r"border-radius:\s*([^;]+);", CSS):
            if value != "50%":
                self.assertRegex(value, r"^\d+px$")
                self.assertLessEqual(int(value[:-2]), 24, value)

    def test_motion_never_tracks_the_pointer_or_the_scroll(self):
        for word in ("mousemove", "pointermove", "IntersectionObserver", "requestAnimationFrame", "'scroll'", '"scroll"', ".animate(", "cursor:"):
            self.assertNotIn(word, JS, word)
        self.assertNotRegex(CSS, r"cursor\s*:\s*(none|url|crosshair)")
        self.assertNotIn("scroll-behavior", CSS)

    def test_motion_uses_the_tokens_and_switches_off_under_reduced_motion(self):
        for t in re.findall(r"transition:[^;]*;", CSS):
            if "none" in t:
                continue
            self.assertTrue("var(--t-hover)" in t or "var(--t-swap)" in t or "var(--t-enter)" in t, t)
        for a in re.findall(r"animation:[^;]*;", CSS):
            if "none" in a:
                continue
            self.assertTrue("var(--t-hover)" in a or "var(--t-swap)" in a or "var(--t-enter)" in a or "var(--t-pulse)" in a or "var(--t-drift)" in a, a)
        self.assertIn("--t-hover: 80ms", CSS)
        self.assertIn("--t-swap: 120ms", CSS)
        self.assertIn("--t-enter: 240ms", CSS)
        self.assertIn("--t-pulse: 1400ms", CSS)
        self.assertIn("cubic-bezier(0.2, 0, 0, 1)", CSS)
        self.assertIn("prefers-reduced-motion: reduce", CSS)
        self.assertIn("animation: none", CSS)
        self.assertIn("transition: none", CSS)

    def test_no_images_emoji_or_external_resources(self):
        for name, text in UI_FILES:
            if name.endswith(".html"):
                self.assertNotIn("<img", text, name)
                self.assertNotRegex(text, r'(?:src|href)="https?://', name)
                self.assertNotRegex(text, r'\sstyle="', name)
                self.assertNotRegex(text, r'\son[a-z]+="', name)
            for ch in text:
                self.assertFalse(0x1F000 <= ord(ch) <= 0x1FAFF or 0x2600 <= ord(ch) <= 0x27BF, f"{name}: {ch!r}")
        self.assertNotIn("url(http", CSS)
        self.assertNotIn("@import", CSS)

    def test_no_ai_attribution_or_fake_numbers(self):
        for name, text in UI_FILES:
            low = text.lower()
            for phrase in ("made with", "powered by", "built with", "ai-generated", "testimonial", "trusted by", "customers"):
                self.assertNotIn(phrase, low, f"{name}: {phrase}")
        home = (ROOT / "templates" / "home.html").read_text()
        self.assertEqual(re.findall(r">\s*\d[\d,]*\+?\s*<", home), [])

    def test_only_one_accent_family_for_actions(self):
        self.assertEqual(len(re.findall(r"--accent:", CSS.split("@media print")[0])), 2)  # light and dark

    def test_required_files_exist(self):
        for name in ("favicon.svg", "favicon.ico"):
            self.assertTrue((ROOT / "static" / name).exists(), name)
        for name in ("terms.html", "privacy.html"):
            self.assertTrue((ROOT / "templates" / name).exists(), name)

    def test_tokens_match_the_design_system_file(self):
        master = (ROOT.parent / "design-system" / "MASTER.md").read_text()
        for token, light, dark in re.findall(r"\| (--[a-z0-9]+) \| (#[0-9A-F]{6}) \| (#[0-9A-F]{6}) \|", master):
            self.assertRegex(CSS, re.escape(f"{token}: {light}"), token)
            self.assertRegex(CSS, re.escape(f"{token}: {dark}"), token)


if __name__ == "__main__":
    unittest.main()
