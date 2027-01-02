"""Office files: converted and recalculated by LibreOffice, and text files saved from the page."""
import http.server
import os
import threading
import zipfile

import pytest

from xharness import office, preview
from xharness.folders import ConversationFolders
from xharness.tools import ToolContext

NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SHEET = (f'<worksheet {NS}><sheetData>'
         '<row r="1"><c r="A1"><v>2</v></c><c r="B1" s="0"/><c r="C1"><f>A1*21</f></c></row>'
         '<row r="2"><c r="A2" t="str"><f>"a"&amp;"&lt;b"</f><v></v></c><c r="B2"><f>1/0</f><v/></c>'
         '<c r="C2"><f>NOSUCHFUNCTION(1)</f><v>7</v></c></row></sheetData>'
         '<conditionalFormatting sqref="A1"><cfRule type="cellIs" priority="1" operator="equal"><formula>2</formula></cfRule>'
         '</conditionalFormatting></worksheet>')
needs_office = pytest.mark.skipif(not office.available(), reason="LibreOffice is not installed")


def workbook(path, sheet=SHEET):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        z.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="r1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", f'<workbook {NS} xmlns:r="{REL}"><sheets><sheet name="表" sheetId="1" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="r1" Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/custom.bin", b"left alone")
    return str(path)


def run(tool, tmp_path, allow=True, **args):
    asked = []
    found = next(t for t in office._tools() if t.name == tool)
    return found.execute(args, ToolContext(cwd=str(tmp_path), approve=lambda s: asked.append(s) or allow)), asked


def test_results_are_put_in_place_and_the_rest_of_the_sheet_is_kept():
    report = {"formulas": 0, "failed": 0, "errors": []}
    part = office._put(SHEET.encode(), {"C1": ("", "42"), "A2": ("str", "a<b"), "B2": ("e", "#DIV/0!"), "C2": ("e", "#NAME?")}, report, "表")
    text = part.decode()
    assert '<c r="C1"><f>A1*21</f><v>42</v></c>' in text and '<v>a&lt;b</v>' in text
    assert '<c r="B2" t="e"><f>1/0</f><v>#DIV/0!</v></c>' in text
    assert '<c r="C2"><f>NOSUCHFUNCTION(1)</f><v>7</v></c>' in text      # what was known is not replaced by an error
    assert '<c r="A1"><v>2</v></c><c r="B1" s="0"/>' in text and text.endswith(SHEET[SHEET.index("<conditional"):])
    assert report["formulas"] == 4 and report["failed"] == 2
    assert [(e["cell"], e["kept"]) for e in report["errors"]] == [("表!B2", False), ("表!C2", True)]


@needs_office
def test_recalculating_fills_in_what_a_script_left_empty(tmp_path):
    path = workbook(tmp_path / "b.xlsx")
    before = preview.view(path)
    assert before["pending"] == 2 and before["sheets"][0]["rows"][0][2] == "=A1*21"
    result, asked = run("document_recalculate", tmp_path, path="b.xlsx")
    assert not result.is_error and "4 formulas" in result.output and "表!B2" in result.output and asked
    after = preview.view(path)
    assert after["pending"] == 0 and after["sheets"][0]["rows"][0][2] == "42" and after["sheets"][0]["rows"][1][0] == "a<b"
    with zipfile.ZipFile(path) as z:
        assert z.read("xl/custom.bin") == b"left alone"


@needs_office
def test_converting_makes_a_new_file_and_leaves_the_old_one(tmp_path):
    path = workbook(tmp_path / "b.xlsx")
    was = open(path, "rb").read()
    result, _ = run("document_convert", tmp_path, path="b.xlsx", to="csv")
    assert not result.is_error and (tmp_path / "b.csv").read_text(encoding="utf-8").startswith("2,,42")
    assert not run("document_convert", tmp_path, path="b.xlsx", to="pdf")[0].is_error
    assert (tmp_path / "b.pdf").read_bytes().startswith(b"%PDF") and open(path, "rb").read() == was
    (tmp_path / "bad.docx").write_bytes(b"PK\x03\x04 not a document")
    office.convert(str(tmp_path / "b.csv"), "xlsx", str(tmp_path / "again.xlsx"))
    assert preview.view(str(tmp_path / "again.xlsx"))["sheets"][0]["rows"][0][0] == "2"


@needs_office
def test_a_document_cannot_make_the_server_fetch_anything(tmp_path):
    seen = []

    class Trap(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.path)
            self.send_response(404)
            self.end_headers()
        do_HEAD = do_OPTIONS = do_GET  # noqa: N815

        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Trap)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    at = f"http://127.0.0.1:{server.server_port}"
    path = workbook(tmp_path / "w.xlsx", f'<worksheet {NS}><sheetData><row r="1"><c r="A1"><f>WEBSERVICE("{at}/cell")</f></c></row></sheetData></worksheet>')
    office.recalculate(path)
    (tmp_path / "p.rtf").write_text('{\\rtf1 {\\field{\\*\\fldinst INCLUDEPICTURE "' + at + '/picture.png" \\\\d}{\\fldrslt x}}}')
    office.convert(str(tmp_path / "p.rtf"), "pdf", str(tmp_path / "p.pdf"))
    server.shutdown()
    assert seen == []


def test_what_cannot_be_done_is_said(tmp_path, monkeypatch):
    path = workbook(tmp_path / "b.xlsx")
    assert "denied" in run("document_convert", tmp_path, allow=False, path="b.xlsx", to="pdf")[0].output
    assert run("document_convert", tmp_path, path="b.xlsx", to="xlsx")[0].is_error
    assert run("document_convert", tmp_path, path="b.xlsx", to="pdf", output="b.txt")[0].is_error
    assert run("document_recalculate", tmp_path, path="nothing.xlsx")[0].is_error
    (tmp_path / "a.txt").write_text("x")
    assert run("document_convert", tmp_path, path="a.txt", to="pdf")[0].is_error
    monkeypatch.setattr(office, "program", lambda: None)
    assert not office._tools()[0].offered()
    with pytest.raises(office.OfficeError, match="LibreOffice"):
        office.recalculate(path)


def test_a_read_only_folder_may_be_converted_from_but_not_into(tmp_path, monkeypatch):
    monkeypatch.setenv("XHARNESS_HOME", str(tmp_path / "home"))
    (share := tmp_path / "share").mkdir()
    (work := tmp_path / "work").mkdir()
    from xharness.folders import FolderStore
    added = ConversationFolders(FolderStore([{"name": "s", "path": str(share)}]), None)
    added.set(["s"])
    source = str(share / "a.docx")
    assert "read only" in added.refuse("document_convert", {"path": source, "to": "pdf"}, str(work))
    assert added.refuse("document_convert", {"path": source, "to": "pdf", "output": "a.pdf"}, str(work)) == ""
    assert "read only" in added.refuse("document_convert", {"path": "b.docx", "to": "pdf", "output": str(share / "b.pdf")}, str(work))


def test_a_text_file_is_saved_as_it_was_written(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\n")
    os.chmod(path, 0o640)
    opened = preview.text_of(str(path))
    assert opened["text"] == "one\ntwo\n"
    saved = preview.save_text(str(path), "one\n二\n", opened["stamp"])
    assert path.read_bytes() == "\ufeffone\r\n二\r\n".encode() and path.stat().st_mode & 0o777 == 0o640
    with pytest.raises(preview.Changed):
        preview.save_text(str(path), "x", opened["stamp"])
    assert preview.save_text(str(path), "", saved["stamp"]) and path.read_bytes() == b"\xef\xbb\xbf"
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"]


@pytest.mark.parametrize("name, data", [("big5.txt", "中文".encode("cp950")), ("long.txt", b"x" * (preview.MAX_TEXT + 1)),
                                        ("zero.txt", b"a\0b"), ("a.png", b"abc"), ("a.docx", b"abc")])
def test_what_could_not_be_written_back_is_not_opened_for_editing(tmp_path, name, data):
    (tmp_path / name).write_bytes(data)
    with pytest.raises(preview.PreviewError):
        preview.text_of(str(tmp_path / name))
