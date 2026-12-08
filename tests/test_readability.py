"""Guards the readability floor: no text under 14px, secondary grey at 7:1 or better."""
import re

from xharness.web import INDEX_HTML


def _contrast(fg, bg):
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def test_no_font_size_under_14px():
    sizes = re.findall(r"(?:font-size:|font:)\s*(\d+(?:\.\d+)?)px", INDEX_HTML)
    assert sizes
    assert [s for s in sizes if float(s) < 14] == []


def test_secondary_ink_contrast():
    light, dark = re.findall(r"--ink-3:(#[0-9a-f]{6})", INDEX_HTML)
    assert _contrast(light, "#eef2f5") >= 7
    assert _contrast(dark, "#1b2d38") >= 7
