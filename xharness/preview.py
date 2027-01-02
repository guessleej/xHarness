"""What the file viewer shows: a directory, or one file turned into something the page can draw.

Office files are read with the standard library into plain data (paragraphs, cells, positioned
shapes). The page builds elements from that data, so nothing inside a document becomes markup.
PDF pages are drawn on the server by pdftoppm, which needs no viewer in the browser and so works
on a phone as well.
"""

from __future__ import annotations

import base64
import csv
import io
import mimetypes
import os
import posixpath
import re
import shutil
import subprocess  # nosec B404 - one fixed program, no shell
import tempfile
import zipfile
from datetime import datetime, timedelta
from typing import Any, Iterator
from xml.etree import ElementTree  # nosec B405 - parts come through fs._part, which refuses a DTD

from .folders import within
from .mentions import SKIP_DIRS
from .session import harness_home
from .tools.fs import LEGACY_OFFICE, _local, _numbered, _part

MAX_ENTRIES = 500
MAX_TEXT = 400_000
MAX_IMAGE = 20 * 2**20
MAX_INLINE_IMAGE = 2 * 2**20
MAX_INLINE_TOTAL = 12 * 2**20
MAX_ROWS, MAX_COLUMNS = 500, 60
MAX_BLOCKS = 3000
MAX_SLIDES = 120
MAX_CORNERS = 400
PAGE_WIDTH = 1400
PAGE_SECONDS = 30
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
WORD, SHEET, SLIDES = {".docx", ".docm", ".dotx"}, {".xlsx", ".xlsm"}, {".pptx", ".pptm", ".ppsx"}
#: Built-in number formats that show a serial number as a date or a time.
DATE_FORMATS = {*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)}
CHINESE = "〇一二三四五六七八九"
Element = ElementTree.Element
#: Read once: asking for it means setting it, which other threads would notice.
UMASK = os.umask(0o077)
os.umask(UMASK)


class PreviewError(ValueError):
    """Why a file cannot be shown, in words the page can show as is."""


class Changed(PreviewError):
    """The file is no longer the one that was opened for editing."""


# ----- finding it ---------------------------------------------------------------------

def locate(roots: dict[str, str], root: str, rel: str) -> str:
    """The real path of `rel` under one of the opened roots, or an error: links out, hidden names
    and xHarness's own data are refused."""
    base = roots.get(root)
    if base is None:
        raise PreviewError("沒有這個資料夾，或它沒有開放給你。")
    rel = str(rel or "").replace("\\", "/")
    if os.path.isabs(rel):
        rel = os.path.relpath(os.path.realpath(rel), os.path.realpath(base))
    if any(part.startswith(".") and part != "." for part in rel.split("/")):
        raise PreviewError("這個位置不在可以看的範圍內。")
    base = os.path.realpath(base)
    path = os.path.realpath(os.path.join(base, rel))
    home = os.path.realpath(harness_home())
    if not within(base, path) or (within(home, path) and not within(home, base)):
        raise PreviewError("這個位置不在可以看的範圍內。")
    if not os.path.exists(path):
        raise PreviewError("找不到這個檔案，可能已經被移走或刪除。")
    return path


def listing(path: str) -> dict[str, Any]:
    if not os.path.isdir(path):
        raise PreviewError("這不是資料夾。")
    rows = []
    with os.scandir(path) as entries:
        for entry in entries:
            if entry.name.startswith(".") or entry.name in SKIP_DIRS:
                continue
            try:
                info = entry.stat()
            except OSError:
                continue
            rows.append({"name": entry.name, "dir": entry.is_dir(), "bytes": info.st_size, "mtime": info.st_mtime})
    rows.sort(key=lambda row: (not row["dir"], row["name"].lower()))
    return {"entries": rows[:MAX_ENTRIES], "more": max(0, len(rows) - MAX_ENTRIES)}


# ----- one file -----------------------------------------------------------------------

def view(path: str) -> dict[str, Any]:
    if not os.path.isfile(path):
        raise PreviewError("這不是檔案。")
    info, ext = os.stat(path), os.path.splitext(path)[1].lower()
    about = {"name": os.path.basename(path), "bytes": info.st_size, "mtime": info.st_mtime,
             "mime": mimetypes.guess_type(path)[0] or "application/octet-stream"}
    try:
        return {**about, **_body(path, ext, info.st_size)}
    except PreviewError as error:
        return {**about, "kind": "none", "why": str(error)}
    except (ValueError, KeyError, IndexError, zipfile.BadZipFile, ElementTree.ParseError, csv.Error, OSError, RuntimeError):
        return {**about, "kind": "none", "why": "檔案內容讀不出來，可能損壞或設了密碼。可以下載後用原本的程式開啟。"}


def _body(path: str, ext: str, size: int) -> dict[str, Any]:
    if ext in LEGACY_OFFICE:
        raise PreviewError(f"{ext}是舊版格式，請轉成{ext}x再看，或下載後開啟。")
    if ext in IMAGES:
        if size > MAX_IMAGE:
            raise PreviewError("圖片太大，請下載後開啟。")
        return {"kind": "image"}
    if ext == ".pdf":
        return {"kind": "pdf", "pages": pdf_pages(path)}
    if ext in WORD | SHEET | SLIDES:
        with zipfile.ZipFile(path) as archive:
            reader = Package(archive)
            if ext in WORD:
                return {"kind": "doc", **Word(reader).read()}
            if ext in SHEET:
                book = Workbook(reader)
                return {"kind": "sheet", "sheets": book.read(), "pending": book.pending}
            return {"kind": "slides", **Deck(reader).read()}
    with open(path, "rb") as handle:
        raw = handle.read(MAX_TEXT + 1)
    if b"\0" in raw[:8192]:
        raise PreviewError("這種檔案沒有預覽，請下載後開啟。")
    text, cut = decode(raw[:MAX_TEXT]), len(raw) > MAX_TEXT
    if ext in (".csv", ".tsv"):
        rows = list(csv.reader(io.StringIO(text), delimiter="\t" if ext == ".tsv" else ","))
        return {"kind": "sheet", "sheets": [grid("", rows, cut)]}
    kind = {".md": "markdown", ".markdown": "markdown", ".html": "html", ".htm": "html"}.get(ext, "text")
    return {"kind": kind, "text": text, "cut": cut}


def decode(raw: bytes) -> str:
    """UTF-8, or the Big5 that older Taiwanese systems still export."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        if error.start > len(raw) - 4:          # a character cut in half by the size limit
            return raw[:error.start].decode("utf-8-sig")
    return raw.decode("cp950", "replace")


# ----- editing ------------------------------------------------------------------------

def _stamp(path: str) -> str:
    info = os.stat(path)
    return f"{info.st_mtime_ns}-{info.st_size}"


def text_of(path: str) -> dict[str, Any]:
    """A whole text file for editing. What could not be written back as it was is refused."""
    if not os.path.isfile(path):
        raise PreviewError("這不是檔案。")
    if os.path.splitext(path)[1].lower() in {*IMAGES, *WORD, *SHEET, *SLIDES, *LEGACY_OFFICE, ".pdf"} - {".svg"}:
        raise PreviewError("這種檔案不是純文字，不能直接改。")
    stamp = _stamp(path)
    with open(path, "rb") as handle:
        raw = handle.read(MAX_TEXT + 1)
    if len(raw) > MAX_TEXT:
        raise PreviewError("檔案太大，不能在這裡改；請下載後修改。")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise PreviewError("這個檔案不是UTF-8編碼，在這裡存檔會弄壞裡面的字；請另存成UTF-8再改。") from None
    if "\0" in text:
        raise PreviewError("這種檔案不是純文字，不能直接改。")
    return {"text": text.replace("\r\n", "\n"), "stamp": stamp}


def save_text(path: str, text: str, stamp: str) -> dict[str, Any]:
    """Save an edited file with the line endings and byte order mark it had, unless it changed meanwhile."""
    if "\0" in text or len(text.encode("utf-8", "replace")) > MAX_TEXT:
        raise PreviewError("內容太長，不能在這裡存檔。")
    now = text_of(path)
    if now["stamp"] != stamp:
        raise Changed("這個檔案在你修改的時候被改過了。")
    with open(path, "rb") as handle:
        raw = handle.read()
    text = text.replace("\r\n", "\n")
    if raw.count(b"\r\n") * 2 > raw.count(b"\n"):
        text = text.replace("\n", "\r\n")
    replace_file(path, (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + text.encode("utf-8"))
    return {"stamp": _stamp(path)}


def replace_file(path: str, data: bytes) -> None:
    """Put `data` in place of the file in one step: whoever reads it gets the old or the new one, never half."""
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".xh-")
    try:
        with os.fdopen(handle, "wb") as target:
            target.write(data)
        if os.path.exists(path):
            shutil.copymode(path, temporary)
        else:
            os.chmod(temporary, 0o666 & ~UMASK)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def grid(name: str, rows: list[list[str]], cut: bool = False, merges: list[list[int]] | None = None) -> dict[str, Any]:
    wide = max((len(row) for row in rows), default=0)
    return {"name": name, "rows": [row[:MAX_COLUMNS] for row in rows[:MAX_ROWS]], "merges": merges or [],
            "cut": cut or len(rows) > MAX_ROWS or wide > MAX_COLUMNS}


# ----- PDF ----------------------------------------------------------------------------

def _poppler(name: str, *args: str) -> bytes:
    tool = shutil.which(name)
    if tool is None:
        raise PreviewError("這台機器沒有安裝poppler-utils，不能預覽PDF；請下載後開啟。")
    try:
        done = subprocess.run([tool, *args], capture_output=True, timeout=PAGE_SECONDS, check=False)  # nosec B603
    except subprocess.TimeoutExpired:
        raise PreviewError("這一頁太複雜，畫不出來；請下載後開啟。") from None
    if done.returncode != 0:
        raise PreviewError("這個PDF打不開，可能損壞或設了密碼。")
    return done.stdout


def pdf_pages(path: str) -> int:
    found = re.search(rb"^Pages:\s+(\d+)", _poppler("pdfinfo", path), re.M)
    return int(found.group(1)) if found else 0


def pdf_page(path: str, number: int) -> bytes:
    if not path.lower().endswith(".pdf") or number < 1:
        raise PreviewError("沒有這一頁。")
    image = _poppler("pdftoppm", "-png", "-f", str(number), "-l", str(number), "-scale-to-x", str(PAGE_WIDTH),
                     "-scale-to-y", "-1", path)
    if not image:
        raise PreviewError("沒有這一頁。")
    return image


# ----- Office -------------------------------------------------------------------------

def kids(node: Element | None, *names: str) -> Iterator[Element]:
    return (child for child in (node if node is not None else ()) if _local(child.tag) in names)


def first(node: Element | None, *path: str) -> Element | None:
    """The element reached by following these child names."""
    for name in path:
        node = next(kids(node, name), None)
        if node is None:
            return None
    return node


def attr(node: Element | None, name: str, default: str = "") -> str:
    if node is None:
        return default
    return next((value for key, value in node.attrib.items() if _local(key) == name), default)


def number(value: str, default: int = 0) -> int:
    try:
        return int(float(value))
    except ValueError:
        return default


class Package:
    """An Office file: its parts, their relationships, and its pictures up to a total size."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.archive, self.names = archive, set(archive.namelist())
        self.left = MAX_INLINE_TOTAL

    def part(self, name: str) -> Element | None:
        return _part(self.archive, name) if name in self.names else None

    def links(self, name: str) -> dict[str, tuple[str, str]]:
        """Relationship id -> (kind, part name); links to somewhere outside the file are left out."""
        folder, base = posixpath.split(name)
        found = {}
        for link in kids(self.part(f"{folder}/_rels/{base}.rels"), "Relationship"):
            if link.get("TargetMode") != "External":
                target = link.get("Target") or ""
                full = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
                found[link.get("Id") or ""] = (posixpath.basename(link.get("Type") or ""), full)
        return found

    def picture(self, name: str) -> str:
        kind = mimetypes.guess_type(name)[0] or ""
        if name not in self.names or kind not in ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"):
            return ""
        size = self.archive.getinfo(name).file_size
        if size > MAX_INLINE_IMAGE or size > self.left:
            return ""
        self.left -= size
        return f"data:{kind};base64,{base64.b64encode(self.archive.read(name)).decode('ascii')}"


def count_as(value: int, style: str) -> str:
    if style in ("taiwaneseCountingThousand", "chineseCounting", "chineseCountingThousand", "ideographTraditional",
                 "taiwaneseCounting", "japaneseCounting") and 0 < value < 100:
        tens, ones = divmod(value, 10)
        return ("" if tens < 2 else CHINESE[tens]) + ("十" if tens else "") + (CHINESE[ones] if ones else "")
    if style in ("lowerLetter", "upperLetter") and 0 < value < 27:
        return chr((96 if style == "lowerLetter" else 64) + value)
    return str(value)


class Word:
    def __init__(self, package: Package) -> None:
        self.package = package
        self.links = package.links("word/document.xml")
        self.headings = self._headings()
        self.levels = self._levels()
        self.counts: dict[str, list[int]] = {}

    def read(self) -> dict[str, Any]:
        document = self.package.part("word/document.xml")
        if document is None:
            raise ValueError("no document part")
        blocks = self._blocks(first(document, "body"))
        return {"blocks": blocks[:MAX_BLOCKS], "cut": len(blocks) > MAX_BLOCKS}

    def _headings(self) -> dict[str, int]:
        found = {}
        for style in kids(self.package.part("word/styles.xml"), "style"):
            name = attr(first(style, "name"), "val").lower()
            level = re.fullmatch(r"heading (\d)", name)
            if level or name == "title":
                found[attr(style, "styleId")] = int(level.group(1)) if level else 1
        return found

    def _levels(self) -> dict[str, list[tuple[str, str]]]:
        """List id -> for each depth, how it counts and the text around the number."""
        part = self.package.part("word/numbering.xml")
        shapes = {attr(a, "abstractNumId"): [(attr(first(level, "numFmt"), "val", "decimal"), attr(first(level, "lvlText"), "val"))
                                             for level in kids(a, "lvl")] for a in kids(part, "abstractNum")}
        return {attr(n, "numId"): shapes.get(attr(first(n, "abstractNumId"), "val"), []) for n in kids(part, "num")}

    def _mark(self, num_id: str, depth: int) -> str:
        levels = self.levels.get(num_id) or []
        if depth >= len(levels):
            return "•"
        if levels[depth][0] == "bullet":
            return "•"
        counts = self.counts.setdefault(num_id, [0] * 9)
        counts[depth] += 1
        counts[depth + 1:] = [0] * (8 - depth)
        return re.sub(r"%(\d)", lambda m: count_as(max(1, counts[int(m.group(1)) - 1]), levels[min(int(m.group(1)) - 1, len(levels) - 1)][0]),
                      levels[depth][1])

    def _blocks(self, parent: Element | None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for node in parent if parent is not None else ():
            name = _local(node.tag)
            if name == "p":
                out += self._paragraph(node)
            elif name == "tbl":
                out.append({"t": "table", "rows": [[self._cell(cell) for cell in kids(row, "tc")] for row in kids(node, "tr")]})
            elif name == "sdt":
                out += self._blocks(first(node, "sdtContent"))
        return out

    def _cell(self, cell: Element) -> dict[str, Any]:
        merge = first(cell, "tcPr", "vMerge")
        return {"blocks": self._blocks(cell), "span": number(attr(first(cell, "tcPr", "gridSpan"), "val", "1"), 1),
                "joined": merge is not None and attr(merge, "val", "continue") != "restart"}

    def _paragraph(self, node: Element) -> list[dict[str, Any]]:
        props = first(node, "pPr")
        level = self.headings.get(attr(first(props, "pStyle"), "val"), 0)
        block: dict[str, Any] = {"t": "h" if level else "p", "runs": []}
        if level:
            block["level"] = level
        align = attr(first(props, "jc"), "val")
        if align in ("center", "right", "end"):
            block["align"] = "center" if align == "center" else "right"
        listed = first(props, "numPr")
        if listed is not None and attr(first(listed, "numId"), "val", "0") != "0":
            depth = min(8, number(attr(first(listed, "ilvl"), "val", "0")))
            block.update(mark=self._mark(attr(first(listed, "numId"), "val"), depth), depth=depth)
        pictures: list[dict[str, Any]] = []
        self._runs(node, block["runs"], pictures)
        return [*([block] if block["runs"] or not pictures else []), *pictures]

    def _runs(self, node: Element, runs: list[dict[str, Any]], pictures: list[dict[str, Any]]) -> None:
        for child in node:
            name = _local(child.tag)
            if name == "r":
                text = "".join({"tab": "\t", "br": "\n", "cr": "\n"}.get(_local(part.tag), part.text or "")
                               for part in child if _local(part.tag) in ("t", "tab", "br", "cr"))
                if text:
                    runs.append({"x": text, **_look(first(child, "rPr"))})
                for blip in (b for b in child.iter() if _local(b.tag) == "blip"):
                    source = self.package.picture(self.links.get(attr(blip, "embed"), ("", ""))[1])
                    pictures.append({"t": "img", "src": source} if source else {"t": "p", "runs": [{"x": "［圖片］"}]})
            elif name in ("hyperlink", "ins", "smartTag", "sdt", "sdtContent", "fldSimple"):
                self._runs(child, runs, pictures)


def _look(props: Element | None) -> dict[str, Any]:
    look: dict[str, Any] = {}
    for name in ("b", "i", "u"):
        flag = first(props, name)
        if flag is not None and attr(flag, "val", "1") not in ("0", "false", "none"):
            look[name] = 1
    return look


class Workbook:
    def __init__(self, package: Package) -> None:
        self.package = package
        self.shared = ["".join(t.text or "" for t in item.iter() if _local(t.tag) == "t")
                       for item in kids(package.part("xl/sharedStrings.xml"), "si")]
        self.formats = self._formats()
        #: Formulas with no stored result.
        self.pending = 0

    def read(self) -> list[dict[str, Any]]:
        links = self.package.links("xl/workbook.xml")
        book = self.package.part("xl/workbook.xml")
        epoch = datetime(1904, 1, 1) if attr(first(book, "workbookPr"), "date1904") in ("1", "true") else datetime(1899, 12, 30)
        sheets = []
        for sheet in kids(first(book, "sheets"), "sheet"):
            part = self.package.part(links.get(attr(sheet, "id"), ("", ""))[1])
            if part is not None and attr(sheet, "state", "visible") == "visible":
                sheets.append(self._sheet(attr(sheet, "name"), part, epoch))
        return sheets

    def _formats(self) -> list[str]:
        """For each cell style: "date", "percent" or ""."""
        styles = self.package.part("xl/styles.xml")
        custom = {number(attr(f, "numFmtId")): attr(f, "formatCode") for f in kids(first(styles, "numFmts"), "numFmt")}
        found = []
        for style in kids(first(styles, "cellXfs"), "xf"):
            code = number(attr(style, "numFmtId"))
            bare = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", custom.get(code, ""))
            dated = code in DATE_FORMATS or bool(re.search(r"[ymdhs]", bare, re.I))
            found.append("date" if dated else "percent" if code in (9, 10) or "%" in bare else "")
        return found

    def _sheet(self, name: str, part: Element, epoch: datetime) -> dict[str, Any]:
        rows: list[list[str]] = []
        for row in kids(first(part, "sheetData"), "row"):
            at = number(attr(row, "r"), len(rows) + 1) - 1
            if at > MAX_ROWS:
                rows.append([])
                break
            rows += [[] for _ in range(at - len(rows))]
            cells: list[str] = []
            for cell in kids(row, "c"):
                column = _column(attr(cell, "r")) if attr(cell, "r") else len(cells)
                if column > MAX_COLUMNS:
                    break
                cells += [""] * (column - len(cells))
                cells.append(self._value(cell, epoch))
            rows.append(cells)
        merges = []
        for merged in kids(first(part, "mergeCells"), "mergeCell"):
            start, _, end = attr(merged, "ref").partition(":")
            if end:
                merges.append([_row(start), _column(start), _row(end), _column(end)])
        return grid(name, rows, merges=merges)

    def _value(self, cell: Element, epoch: datetime) -> str:
        kind = cell.get("t")
        if kind == "inlineStr":
            return "".join(t.text or "" for t in cell.iter() if _local(t.tag) == "t")
        value = getattr(first(cell, "v"), "text", "") or ""
        formula = getattr(first(cell, "f"), "text", "") or ""
        if formula and not value and kind != "str":
            self.pending += 1
            return "=" + formula      # written by a program: nothing has worked it out yet, and blank would read as missing
        if kind == "s":
            return self.shared[int(value)]
        if kind == "b":
            return "TRUE" if value == "1" else "FALSE"
        style = number(cell.get("s") or "0")
        shape = self.formats[style] if style < len(self.formats) else ""
        if kind in ("str", "e") or not value:
            return value
        amount = float(value)
        if shape == "date" and 0 <= amount < 2_958_466:
            when = epoch + timedelta(seconds=round(amount * 86400))
            return f"{when:%H:%M}" if amount < 1 else f"{when:%Y-%m-%d}" if amount == int(amount) else f"{when:%Y-%m-%d %H:%M}"
        return f"{round(amount * 100, 2):g}%" if shape == "percent" else f"{amount:.10g}" if "E" in value.upper() else value


def _column(ref: str) -> int:
    value = 0
    for letter in re.match(r"[A-Z]*", ref).group():     # type: ignore[union-attr]
        value = value * 26 + ord(letter) - 64
    return value - 1


def _row(ref: str) -> int:
    return number(re.sub(r"\D", "", ref), 1) - 1


class Deck:
    """Slides as positioned boxes, in the slide's own units; the page scales them to its width."""

    def __init__(self, package: Package) -> None:
        self.package = package
        self.colours = self._theme()

    def read(self) -> dict[str, Any]:
        deck, links = self.package.part("ppt/presentation.xml"), self.package.links("ppt/presentation.xml")
        size = first(deck, "sldSz")
        names = [links.get(_link(s), ("", ""))[1] for s in kids(first(deck, "sldIdLst"), "sldId")]
        names = [n for n in names if n in self.package.names] or _numbered(list(self.package.names), r"ppt/slides/slide(\d+)\.xml")
        return {"w": number(attr(size, "cx"), 12192000), "h": number(attr(size, "cy"), 6858000),
                "slides": [self._slide(name) for name in names[:MAX_SLIDES]], "cut": len(names) > MAX_SLIDES}

    def _theme(self) -> dict[str, str]:
        part = self.package.part("ppt/theme/theme1.xml")
        found = {}
        for slot in first(part, "themeElements", "clrScheme") or ():
            shade = next(iter(slot), None)
            found[_local(slot.tag)] = attr(shade, "lastClr") or attr(shade, "val")
        return {**found, "bg1": found.get("lt1", "FFFFFF"), "tx1": found.get("dk1", "000000"),
                "bg2": found.get("lt2", "FFFFFF"), "tx2": found.get("dk2", "000000")}

    def _colour(self, fill: Element | None) -> str:
        """#rrggbb (with two more digits when it is see-through) of a solid fill (or the first stop of a gradient), "" when there is none."""
        shade = next((c for c in (fill.iter() if fill is not None else ()) if _local(c.tag) in ("srgbClr", "schemeClr", "sysClr")), None)
        value = attr(shade, "lastClr") or attr(shade, "val")
        value = value if re.fullmatch(r"[0-9A-Fa-f]{6}", value) else self.colours.get(value, "")
        if not re.fullmatch(r"[0-9A-Fa-f]{6}", value):
            return ""
        see = f"{round(number(attr(first(shade, 'alpha'), 'val'), 100000) * 255 / 100000):02x}"
        see = "" if see == "ff" else see
        keep, lift = (number(attr(first(shade, n), "val"), d) / 100000 for n, d in (("lumMod", 100000), ("lumOff", 0)))
        return "#" + "".join(f"{min(255, max(0, round(int(value[i:i + 2], 16) * keep + 255 * lift))):02x}" for i in (0, 2, 4)) + see

    def _slide(self, name: str) -> dict[str, Any]:
        layers, kind = [(name, self.package.part(name))], "slideLayout"
        while kind:
            found = next((target for k, target in self.package.links(layers[-1][0]).values() if k == kind), "")
            if not found:
                break
            layers.append((found, self.package.part(found)))
            kind = {"slideLayout": "slideMaster"}.get(kind, "")
        places = [p for _, part in layers[1:] for p in self._placeholders(part)]
        back = next((c for _, part in layers if (c := self._colour(first(part, "cSld", "bg")))), "#ffffff")
        boxes: list[dict[str, Any]] = []
        for index, (source, part) in reversed(list(enumerate(layers))):
            self._shapes(first(part, "cSld", "spTree"), self.package.links(source), places, bool(index), (1, 1, 0, 0), boxes)
        return {"back": back, "boxes": boxes}

    @staticmethod
    def _holder(shape: Element) -> tuple[str, str] | None:
        mark = next((n for n in shape.iter() if _local(n.tag) == "ph"), None)
        return None if mark is None else ({"ctrTitle": "title"}.get(attr(mark, "type", "body"), attr(mark, "type", "body")), attr(mark, "idx", "0"))

    def _placeholders(self, part: Element | None) -> list[tuple[tuple[str, str], Element]]:
        return [(holder, shape) for shape in kids(first(part, "cSld", "spTree"), "sp") if (holder := self._holder(shape))]

    def _shapes(self, tree: Element | None, links: dict[str, tuple[str, str]], places: list[tuple[tuple[str, str], Element]],
                beneath: bool, scale: tuple[float, float, float, float], out: list[dict[str, Any]]) -> None:
        for shape in kids(tree, "sp", "pic", "grpSp", "graphicFrame", "cxnSp"):
            name, holder = _local(shape.tag), self._holder(shape)
            if beneath and holder:
                continue
            if name == "grpSp":
                self._shapes(shape, links, places, beneath, _inner(first(shape, "grpSpPr", "xfrm"), scale), out)
                continue
            models = [s for h, s in places if holder and h[1] == holder[1] and h[1] != "0"] + [s for h, s in places if holder and h[0] == holder[0]]
            spot = first(shape, "xfrm") if name == "graphicFrame" else first(shape, "spPr", "xfrm")
            spot = spot if spot is not None else next((x for s in models if (x := first(s, "spPr", "xfrm")) is not None), None)
            if spot is None:
                continue
            box = _place(spot, scale)
            fill = self._colour(first(shape, "spPr", "solidFill")) or self._colour(first(shape, "spPr", "gradFill"))
            if fill:
                box["fill"] = fill
            if attr(first(shape, "spPr", "prstGeom"), "prst") in ("ellipse", "roundRect"):
                box["round"] = attr(first(shape, "spPr", "prstGeom"), "prst")
            if outline := _outline(shape, spot):
                box["clip"] = outline
            paint = first(shape, "blipFill", "blip") if name == "pic" else first(shape, "spPr", "blipFill", "blip")
            if paint is not None:
                box["img"] = self.package.picture(links.get(attr(paint, "embed"), ("", ""))[1])
            if name == "graphicFrame":
                table = next((n for n in shape.iter() if _local(n.tag) == "tbl"), None)
                if table is not None:
                    box["table"] = [[self._text(first(cell, "txBody"), 18) for cell in kids(row, "tc")] for row in kids(table, "tr")]
            elif name != "pic":
                title = bool(holder and holder[0] == "title")
                sizes = [v for s in [shape, *models] if (v := _size(s))]
                box["text"] = self._text(first(shape, "txBody"), sizes[0] if sizes else 40 if title else 18)
                anchors = [a for s in [shape, *models] if (a := attr(first(s, "txBody", "bodyPr"), "anchor"))]
                box["anchor"] = anchors[0] if anchors else "t"
            if fill or any(box.get(k) for k in ("img", "table", "text")):
                out.append(box)

    def _text(self, body: Element | None, size: float) -> list[dict[str, Any]]:
        lines = []
        for paragraph in kids(body, "p"):
            runs = []
            for run in kids(paragraph, "r", "br", "fld"):
                props = first(run, "rPr")
                text = "\n" if _local(run.tag) == "br" else getattr(first(run, "t"), "text", "") or ""
                look = {"b": 1} if attr(props, "b") in ("1", "true") else {}
                colour = self._colour(first(props, "solidFill"))
                runs.append({"x": text, "s": number(attr(props, "sz")) / 100 or size, **look, **({"c": colour} if colour else {})})
            lines.append({"runs": runs, "align": {"ctr": "center", "r": "right"}.get(attr(first(paragraph, "pPr"), "algn"), ""),
                          "mark": "•" if first(paragraph, "pPr", "buChar") is not None else "", "s": size})
        return lines if any(run["x"].strip() for line in lines for run in line["runs"]) else []


def _link(node: Element) -> str:
    """r:id, on an element that carries a plain id as well."""
    return next((value for key, value in node.attrib.items() if key.endswith("}id")), "")


def _size(shape: Element) -> float:
    return number(attr(first(shape, "txBody", "lstStyle", "lvl1pPr", "defRPr"), "sz")) / 100


def _place(spot: Element, scale: tuple[float, float, float, float]) -> dict[str, Any]:
    wide, high, left, top = scale
    off, ext = first(spot, "off"), first(spot, "ext")
    box = {"x": number(attr(off, "x")) * wide + left, "y": number(attr(off, "y")) * high + top,
           "w": number(attr(ext, "cx")) * wide, "h": number(attr(ext, "cy")) * high}
    turned = number(attr(spot, "rot")) / 60000
    return {**{key: round(value) for key, value in box.items()}, **({"turn": turned} if turned else {})}


# Corners of the plain shapes, as shares of the box.
CORNERS = {"diamond": [(.5, 0), (1, .5), (.5, 1), (0, .5)], "triangle": [(.5, 0), (1, 1), (0, 1)], "rtTriangle": [(0, 0), (1, 1), (0, 1)],
           "parallelogram": [(.25, 0), (1, 0), (.75, 1), (0, 1)], "homePlate": [(0, 0), (.75, 0), (1, .5), (.75, 1), (0, 1)],
           "chevron": [(0, 0), (.75, 0), (1, .5), (.75, 1), (0, 1), (.25, .5)], "hexagon": [(.25, 0), (.75, 0), (1, .5), (.75, 1), (.25, 1), (0, .5)]}


def _outline(shape: Element, spot: Element) -> list[list[float]]:
    """A shape that is not a rectangle, as corners in percent; curves become short straight pieces."""
    path = first(shape, "spPr", "custGeom", "pathLst", "path")
    corners = list(CORNERS.get(attr(first(shape, "spPr", "prstGeom"), "prst"), []))
    starts: list[tuple[float, float]] = []
    if path is not None:
        wide, high = number(attr(path, "w")), number(attr(path, "h"))
        if not wide or not high:
            return []
        for step in path:
            points = [(number(attr(p, "x")) / wide, number(attr(p, "y")) / high) for p in kids(step, "pt")]
            if _local(step.tag) == "moveTo" and points:
                # One outline holds several pieces: each is closed, and the way between two is walked back at the end.
                corners += starts[-1:] + points
                starts.append(points[0])
            elif _local(step.tag) == "cubicBezTo" and len(points) == 3 and corners:
                a, (b, c, d) = corners[-1], points
                for t in (.25, .5, .75, 1):
                    r = 1 - t
                    corners.append(tuple(r**3 * a[i] + 3 * r * r * t * b[i] + 3 * r * t * t * c[i] + t**3 * d[i] for i in (0, 1)))
            else:
                corners += points[-1:]
    corners += starts[::-1] if len(starts) > 1 else []
    if len(corners) > MAX_CORNERS:
        return []
    mirror = [attr(spot, flip) in ("1", "true") for flip in ("flipH", "flipV")]
    return [[round((1 - p[i] if mirror[i] else p[i]) * 100, 2) for i in (0, 1)] for p in corners]


def _inner(spot: Element | None, scale: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """The scale and offset for what sits inside a group, whose children use the group's own units."""
    if spot is None:
        return scale
    box = _place(spot, scale)
    start, size = first(spot, "chOff"), first(spot, "chExt")
    wide, high = (box[side] / (number(attr(size, name)) or box[side] or 1) for side, name in (("w", "cx"), ("h", "cy")))
    return wide, high, box["x"] - number(attr(start, "x")) * wide, box["y"] - number(attr(start, "y")) * high
