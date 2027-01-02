"""The documents a request produced, offered under its reply."""
import os
import time
import zipfile

from xharness import preview
from xharness.mentions import delivered


def test_only_documents_made_since_the_request_are_offered(tmp_path):
    since = time.time() - 5
    for name in ("outputs/規格表.xlsx", "圖.svg", "old.pdf", "build.py", "uploads/給的.docx", ".xharness/x.md", "sub/uploads/收.csv"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    os.utime(tmp_path / "old.pdf", (since - 100, since - 100))
    (tmp_path / "link.pdf").symlink_to("/etc/hosts")
    found = [item["path"] for item in delivered(str(tmp_path), since, "已存成規格表.xlsx")]
    assert found[0] == "outputs/規格表.xlsx" and set(found) == {"outputs/規格表.xlsx", "圖.svg", "sub/uploads/收.csv"}


def test_a_formula_nobody_worked_out_yet_is_shown_rather_than_a_blank(tmp_path):
    parts = {"xl/workbook.xml": '<workbook xmlns:r="r"><sheets><sheet name="表" r:id="rId1"/></sheets></workbook>',
             "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
             "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row r="1"><c r="A1"><f>SUM(B2:B3)</f><v></v></c>'
                                         '<c r="B1"><f>1+1</f><v>2</v></c></row></sheetData></worksheet>'}
    with zipfile.ZipFile(tmp_path / "a.xlsx", "w") as book:
        for name, text in parts.items():
            book.writestr(name, text)
    assert preview.view(str(tmp_path / "a.xlsx"))["sheets"][0]["rows"][0][:2] == ["=SUM(B2:B3)", "2"]
