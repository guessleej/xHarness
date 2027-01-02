"""The interface in English: every word on the page has a translation, and what people wrote is left alone."""

import ast
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from xharness import lang
from xharness.web import INDEX_HTML, SHARE_HTML

PACKAGE = Path(lang.__file__).parent
CHINESE = re.compile(r"[\u4e00-\u9fff]")


def raised() -> set[str]:
    """Every sentence an exception carries, with `{}` where a value goes."""
    found = set()
    for path in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)):
                continue
            for value in node.exc.args:
                for part in (value.body, value.orelse) if isinstance(value, ast.IfExp) else (value,):
                    if isinstance(part, ast.JoinedStr):
                        found.add("".join(v.value if isinstance(v, ast.Constant) else "{}" for v in part.values))
                    elif isinstance(part, ast.Constant) and isinstance(part.value, str):
                        found.add(part.value)
    return {text for text in found if CHINESE.search(text)}


class EnglishTests(unittest.TestCase):
    def setUp(self):
        self.table = lang.words("en")

    def test_every_word_on_the_page_is_translated_and_no_translation_is_left_over(self):
        used = {match[1].strip() for match in lang.LITERAL.finditer(INDEX_HTML + SHARE_HTML)}
        self.assertEqual(sorted(used - set(self.table["page"])), [])
        self.assertEqual(sorted(set(self.table["page"]) - used), [])

    def test_every_error_a_person_can_see_is_translated(self):
        self.assertEqual(sorted(raised() - set(self.table["server"])), [])

    def test_a_translation_keeps_the_values_and_cannot_end_the_literal_it_sits_in(self):
        for text, other in self.table["page"].items():
            self.assertEqual(text.count("%s"), other.count("%s"), text)
            self.assertNotRegex(other, "['\"`<>]")
        for text, other in self.table["server"].items():
            self.assertEqual(text.count("{}"), other.count("{}"), text)
            self.assertNotRegex(other, CHINESE)

    def test_the_english_page_still_runs(self):
        page = lang.page(INDEX_HTML, "en")
        self.assertIn('<html lang="en">', page)
        self.assertNotIn("'zh-TW'", page)
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        script = max(re.findall(r"<script[^>]*>(.*?)</script>", page, re.S), key=len)
        done = subprocess.run(["node", "--check", "-"], input=script, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[:400])

    def test_the_cookie_picks_the_language_and_anything_else_means_chinese(self):
        self.assertEqual(lang.chosen("a=1; xh-lang=en"), "en")
        for cookies in ("", "xh-lang=", "xh-lang=../../etc/passwd", "xh-lang=fr"):
            self.assertEqual(lang.chosen(cookies), "")

    def test_replies_translate_our_sentences_and_leave_what_people_wrote(self):
        mine = {"title": "通知頻道", "messages": [{"role": "user", "text": "完成"}], "steps": [{"action": "整理資料、寫報告"}],
                "description": "整理資料、寫報告"}
        self.assertEqual(lang.reply(mine, "en"), mine)
        self.assertEqual(lang.reply({"error": "找不到同事「阿哲」"}, "en"), {"error": "Teammate “阿哲” was not found"})
        found = lang.reply({"checks": [{"title": "使用者身分", "detail": "沒有偵測到預設或明顯過弱的權杖值。"}]}, "en")
        self.assertNotRegex(json.dumps(found, ensure_ascii=False), CHINESE)
        self.assertEqual(lang.event({"type": "user", "message": "完成", "text": "完成"}, "en")["message"], "完成")


if __name__ == "__main__":
    unittest.main()
