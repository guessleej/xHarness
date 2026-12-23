import os
import re

from xharness.tools import ToolContext
from xharness.tools.bash import bash_tool
from xharness.tools.fs import edit_tool, read_tool, write_tool
from xharness.tools.search import glob_to_regex, glob_tool, grep_tool


def make_ctx(tmp_path, allow=True):
    return ToolContext(cwd=str(tmp_path), approve=lambda _summary: allow)


def test_write_then_read_roundtrip(tmp_path):
    ctx = make_ctx(tmp_path)
    result = write_tool().execute({"path": "sub/hello.txt", "content": "one\ntwo\nthree"}, ctx)
    assert not result.is_error
    shown = read_tool().execute({"path": "sub/hello.txt"}, ctx)
    assert "two" in shown.output
    assert "3\tthree" in shown.output.replace("     ", "")


def test_read_offset_and_limit(tmp_path):
    ctx = make_ctx(tmp_path)
    write_tool().execute({"path": "big.txt", "content": "\n".join(str(i) for i in range(1, 11))}, ctx)
    shown = read_tool().execute({"path": "big.txt", "offset": 4, "limit": 2}, ctx)
    assert "4\t4" in shown.output.replace("     ", "")
    assert "more lines" in shown.output


def test_edit_unique_ambiguous_and_missing(tmp_path):
    ctx = make_ctx(tmp_path)
    file = tmp_path / "edit.txt"
    file.write_text("alpha beta alpha")
    ambiguous = edit_tool().execute({"path": str(file), "old_string": "alpha", "new_string": "gamma"}, ctx)
    assert ambiguous.is_error
    replaced = edit_tool().execute(
        {"path": str(file), "old_string": "alpha", "new_string": "gamma", "replace_all": True}, ctx
    )
    assert not replaced.is_error
    assert file.read_text() == "gamma beta gamma"
    missing = edit_tool().execute({"path": str(file), "old_string": "nope", "new_string": "x"}, ctx)
    assert missing.is_error


def test_mutating_tools_respect_denial(tmp_path):
    ctx = make_ctx(tmp_path, allow=False)
    denied = write_tool().execute({"path": "denied.txt", "content": "x"}, ctx)
    assert denied.is_error and "denied" in denied.output
    assert not os.path.exists(tmp_path / "denied.txt")
    denied_bash = bash_tool().execute({"command": "true"}, ctx)
    assert denied_bash.is_error


def test_bash_runs_and_reports_failure(tmp_path):
    ctx = make_ctx(tmp_path)
    ok = bash_tool().execute({"command": "echo hello"}, ctx)
    assert not ok.is_error and ok.output.strip() == "hello"
    bad = bash_tool().execute({"command": "exit 3"}, ctx)
    assert bad.is_error and "exit code 3" in bad.output


def test_glob_to_regex():
    assert glob_to_regex("src/**/*.py").match("src/a/b/c.py")
    assert glob_to_regex("src/**/*.py").match("src/top.py")
    assert not glob_to_regex("src/**/*.py").match("lib/top.py")
    assert glob_to_regex("*.md").match("README.md")
    assert not glob_to_regex("*.md").match("docs/README.md")
    assert glob_to_regex("file.?y").match("file.py")


def test_glob_and_grep(tmp_path):
    ctx = make_ctx(tmp_path)
    (tmp_path / "notes.md").write_text("the needle is here")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep.md").write_text("nothing")
    globbed = glob_tool().execute({"pattern": "**/*.md"}, ctx)
    assert "notes.md" in globbed.output and "sub/deep.md" in globbed.output
    grepped = grep_tool().execute({"pattern": "needle", "include": "**/*.md"}, ctx)
    assert "notes.md:1" in grepped.output
    none = grep_tool().execute({"pattern": "absent-token-xyz"}, ctx)
    assert none.output == "no matches"


def test_search_skips_archived_results(tmp_path):
    ctx = make_ctx(tmp_path)
    (tmp_path / ".xharness" / "results").mkdir(parents=True)
    (tmp_path / ".xharness" / "results" / "01-old.md").write_text("needle from an earlier run")
    assert grep_tool().execute({"pattern": "needle"}, ctx).output == "no matches"
    assert ".xharness" not in glob_tool().execute({"pattern": "**/*.md"}, ctx).output


def test_grep_skips_binary(tmp_path):
    ctx = make_ctx(tmp_path)
    (tmp_path / "blob.bin").write_bytes(b"needle\x00needle")
    result = grep_tool().execute({"pattern": "needle"}, ctx)
    assert result.output == "no matches"


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _zip(path, parts):
    import zipfile

    with zipfile.ZipFile(path, "w") as archive:
        for name, body in parts.items():
            archive.writestr(name, body)


def test_read_turns_office_files_into_text_so_the_model_never_unpacks_them(tmp_path):
    ctx = make_ctx(tmp_path)
    _zip(tmp_path / "plan.docx", {"word/document.xml": (
        f"<w:document {W}><w:body><w:p><w:pPr><w:tabs><w:tab/></w:tabs></w:pPr><w:r><w:t>計畫名稱</w:t></w:r>"
        "<w:r><w:instrText>PAGE</w:instrText></w:r></w:p>"
        '<w:p xmlns:wp="d" xmlns:wp14="d14" xmlns:wps="s" xmlns:mc="m" xmlns:v="v"><w:r><mc:AlternateContent>'
        "<mc:Choice><w:drawing><wp:anchor>"
        "<wp:positionH><wp:posOffset>6379636</wp:posOffset></wp:positionH><wp:positionV><wp:align>center</wp:align></wp:positionV>"
        "<wp14:sizeRelH><wp14:pctWidth>0</wp14:pctWidth></wp14:sizeRelH>"
        "<wps:txbx><w:txbxContent><w:p><w:r><w:t>附件B</w:t></w:r></w:p></w:txbxContent></wps:txbx>"
        "</wp:anchor></w:drawing></mc:Choice><mc:Fallback><w:pict><v:textbox><w:txbxContent><w:p><w:r><w:t>附件B</w:t>"
        "</w:r></w:p></w:txbxContent></v:textbox></w:pict></mc:Fallback></mc:AlternateContent></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>項目</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>金額</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>（萬元）</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>")})
    text = read_tool().execute({"path": "plan.docx"}, ctx).output
    assert "1\t計畫名稱" in text and "項目 | 金額 （萬元）" in text and "PAGE" not in text
    assert text.count("附件B") == 1 and not re.search(r"6379636|center|0附件B", text)

    _zip(tmp_path / "cost.xlsx", {
        "xl/workbook.xml": "<workbook/>",
        "xl/sharedStrings.xml": '<sst xmlns="x"><si><t>人事費</t></si></sst>',
        "xl/worksheets/sheet1.xml": '<worksheet xmlns="x"><sheetData><row><c t="s"><v>0</v></c><c><v>120</v></c>'
                                    '<c t="inlineStr"><is><t>備註</t></is></c></row></sheetData></worksheet>'})
    assert "人事費\t120\t備註" in read_tool().execute({"path": "cost.xlsx"}, ctx).output

    _zip(tmp_path / "deck.pptx", {f"ppt/slides/slide{n}.xml": f'<p:sld xmlns:p="p" xmlns:a="a"><a:p><a:r><a:t>第{n}頁</a:t></a:r></a:p></p:sld>'
                                  for n in (2, 10, 1)})
    deck = read_tool().execute({"path": "deck.pptx"}, ctx).output
    assert deck.index("第1頁") < deck.index("第2頁") < deck.index("第10頁")

    _zip(tmp_path / "note.odt", {"content.xml": '<o xmlns:text="t"><text:p>甲<text:s text:c="2"/>乙</text:p></o>'})
    assert "甲  乙" in read_tool().execute({"path": "note.odt"}, ctx).output


def test_read_refuses_what_it_cannot_show_instead_of_returning_garbage(tmp_path):
    ctx = make_ctx(tmp_path)
    (tmp_path / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    (tmp_path / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0")
    (tmp_path / "fake.docx").write_bytes(b"not a zip")
    _zip(tmp_path / "empty.docx", {"other.xml": "<x/>"})
    _zip(tmp_path / "laughs.docx", {"word/document.xml": '<!DOCTYPE d [<!ENTITY a "aaaa">]><d>&a;</d>'})
    for name, said in (("old.doc", ".docx"), ("pic.png", "binary"), ("fake.docx", ""), ("empty.docx", "not a Word"),
                       ("laughs.docx", "DTD")):
        result = read_tool().execute({"path": name}, ctx)
        assert result.is_error and said in result.output


def test_read_gives_the_text_of_a_pdf(tmp_path):
    import shutil

    import pytest

    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext is not installed")
    stream = b"BT /F1 24 Tf 72 700 Td <%s> Tj ET" % "Budget 2026".encode().hex().encode()
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream),
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    body, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(objs, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, obj)
    xref = len(body)
    body += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    body += b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref
    (tmp_path / "budget.pdf").write_bytes(body)
    assert "Budget 2026" in read_tool().execute({"path": "budget.pdf"}, make_ctx(tmp_path)).output


def test_a_document_read_once_leaves_a_text_copy_the_next_reader_gets(tmp_path):
    import time

    from xharness.tools.fs import file_lines, text_copy_path

    ctx = make_ctx(tmp_path)
    doc = tmp_path / "plan.docx"
    _zip(doc, {"word/document.xml": f"<w:document {W}><w:body><w:p><w:r><w:t>第一版</w:t></w:r></w:p></w:body></w:document>"})
    assert "第一版" in read_tool().execute({"path": "plan.docx"}, ctx).output
    copy = tmp_path / text_copy_path(str(doc), str(tmp_path))
    assert copy.read_text(encoding="utf-8") == "第一版"
    assert file_lines("plan.docx", str(tmp_path)) == (text_copy_path(str(doc), str(tmp_path)), 1)
    copy.write_text("從文字版讀到", encoding="utf-8")
    assert "從文字版讀到" in read_tool().execute({"path": "plan.docx"}, ctx).output
    time.sleep(0.01)
    _zip(doc, {"word/document.xml": f"<w:document {W}><w:body><w:p><w:r><w:t>第二版</w:t></w:r></w:p></w:body></w:document>"})
    os.utime(doc, (time.time() + 5, time.time() + 5))
    assert "第二版" in read_tool().execute({"path": "plan.docx"}, ctx).output    # a newer document is read again
    (tmp_path / "notes.txt").write_text("a\nb", encoding="utf-8")
    assert file_lines("notes.txt", str(tmp_path)) == ("notes.txt", 2) and file_lines("missing.txt", str(tmp_path)) is None
