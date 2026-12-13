"""Filesystem tools: read, write, and exact-string edit."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess  # nosec B404 - pdftotext only, resolved path, fixed argv
import zipfile
from typing import Any
from xml.etree import ElementTree  # nosec B405 - documents with a DTD are refused before parsing

from ..context import Context, Plugin
from . import Tool, ToolContext, ToolResult, register_tools

MAX_READ_LINES = 2000
MAX_LINE_LENGTH = 2000
#: Decompressed size allowed for any one part of an Office file, so a zip bomb cannot fill memory.
MAX_PART_BYTES = 64 * 1024 * 1024
PDF_TIMEOUT_SECONDS = 60
LEGACY_OFFICE = (".doc", ".xls", ".ppt")
OFFICE = (".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".odt", ".ods", ".odp")
#: Text copies of documents already read, under the working directory: the next agent that reads the
#: same file (a group member after its lead) gets the copy instead of unpacking the document again.
EXTRACTED_DIR = os.path.join(".xharness", "extracted")
PARAGRAPHS = {"p", "h", "br", "cr", "line-break"}
ROWS = {"tr", "table-row"}
CELLS = {"tc", "table-cell"}
# Field codes, deleted text and formatting carry no prose; drawing anchors carry layout numbers;
# mc:Fallback repeats the text box of mc:Choice in the old VML form.
NOT_CONTENT = {"instrText", "delText", "rPr", "pPr", "posOffset", "align", "pctWidth", "pctHeight",
               "pctPosHOffset", "pctPosVOffset", "Fallback"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _part(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if archive.getinfo(name).file_size > MAX_PART_BYTES:
        raise ValueError(f"{name} is larger than {MAX_PART_BYTES // 2**20} MB once unpacked")
    data = archive.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError(f"{name} declares a DTD, which Office files never need")
    return ElementTree.fromstring(data)  # nosec B314 - no DTD, so no entity expansion


def _flow_text(root: ElementTree.Element) -> str:
    """Text of a Word, PowerPoint or OpenDocument part: paragraphs on their own lines, a table row per line with cells split by |."""
    out: list[str] = []

    def walk(node: ElementTree.Element, in_cell: bool) -> None:
        name = _local(node.tag)
        if name in NOT_CONTENT:
            return
        if name == "tab":
            out.append("\t")
        elif name == "s":
            count = next((v for k, v in node.attrib.items() if _local(k) == "c"), "1")
            out.append(" " * int(count) if count.isdigit() else " ")
        if node.text and node.text.strip("\n"):
            out.append(node.text)
        for child in node:
            walk(child, in_cell or name in CELLS)
            if child.tail and child.tail.strip("\n"):
                out.append(child.tail)
        if name in CELLS:
            out.append(" | ")
        elif name in ROWS:
            out.append("\n")
        elif name in PARAGRAPHS:
            out.append(" " if in_cell else "\n")

    walk(root, False)
    text = re.sub(r" *\| \n", "\n", re.sub(r" +\| ", " | ", "".join(out)))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _numbered(names: list[str], pattern: str) -> list[str]:
    found = [(int(m.group(1)), n) for n in names if (m := re.fullmatch(pattern, n))]
    return [n for _, n in sorted(found)]


def _xlsx_text(archive: zipfile.ZipFile, names: list[str]) -> str:
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        shared = ["".join(t.text or "" for t in si.iter() if _local(t.tag) == "t")
                  for si in _part(archive, "xl/sharedStrings.xml")]
    sheets = []
    for index, name in enumerate(_numbered(names, r"xl/worksheets/sheet(\d+)\.xml"), 1):
        rows = []
        for row in (r for r in _part(archive, name).iter() if _local(r.tag) == "row"):
            cells = []
            for cell in (c for c in row if _local(c.tag) == "c"):
                kind = cell.get("t")
                if kind == "inlineStr":
                    cells.append("".join(t.text or "" for t in cell.iter() if _local(t.tag) == "t"))
                    continue
                value = next((v.text or "" for v in cell if _local(v.tag) == "v"), "")
                if kind == "s" and value.isdigit() and int(value) < len(shared):
                    value = shared[int(value)]
                cells.append(value)
            rows.append("\t".join(cells).rstrip("\t"))
        sheets.append(f"--- 工作表{index} ---\n" + "\n".join(rows))
    return "\n\n".join(sheets)


def _office_text(path: str) -> str:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if "word/document.xml" in names:
            return _flow_text(_part(archive, "word/document.xml"))
        if "xl/workbook.xml" in names:
            return _xlsx_text(archive, names)
        slides = _numbered(names, r"ppt/slides/slide(\d+)\.xml")
        if slides:
            return "\n\n".join(f"--- 投影片{i} ---\n" + _flow_text(_part(archive, n)) for i, n in enumerate(slides, 1))
        if "content.xml" in names:
            return _flow_text(_part(archive, "content.xml"))
    raise ValueError("not a Word, Excel, PowerPoint or OpenDocument file")


def _pdf_text(path: str) -> str:
    tool = shutil.which("pdftotext")
    if not tool:
        raise ValueError("reading PDF needs pdftotext (poppler-utils), which this machine does not have")
    done = subprocess.run([tool, "-layout", "-enc", "UTF-8", path, "-"],  # nosec B603 - fixed argv, no shell
                          capture_output=True, timeout=PDF_TIMEOUT_SECONDS, check=False)
    if done.returncode != 0:
        raise ValueError(done.stderr.decode("utf-8", "replace").strip() or "pdftotext failed")
    return done.stdout.decode("utf-8", "replace").replace("\f", "\n")


def is_document(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in OFFICE + (".pdf",)


def text_copy_path(path: str, cwd: str) -> str:
    """Where the text copy of a document is kept, relative to cwd."""
    digest = hashlib.sha1(os.path.abspath(path).encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
    return os.path.join(EXTRACTED_DIR, f"{os.path.basename(path)}-{digest}.txt")


def _document_text(path: str) -> str:
    return _pdf_text(path) if path.lower().endswith(".pdf") else _office_text(path)


def _file_text(path: str, cwd: str | None = None) -> str:
    """The file as text; documents are converted so the model never has to unpack them itself."""
    ext = os.path.splitext(path)[1].lower()
    if ext in LEGACY_OFFICE:
        raise ValueError(f"{ext} is the old binary Office format; ask for it saved as {ext}x instead")
    if is_document(path):
        if not cwd:
            return _document_text(path)
        copy = os.path.join(cwd, text_copy_path(path, cwd))
        try:
            if os.path.getmtime(copy) >= os.path.getmtime(path):
                with open(copy, encoding="utf-8") as handle:
                    return handle.read()
        except OSError:
            pass
        text = _document_text(path)
        try:
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            with open(copy, "w", encoding="utf-8") as handle:
                handle.write(text)
        except OSError:
            pass        # a read-only workspace still reads the document, just without the copy
        return text
    with open(path, "rb") as handle:
        head = handle.read(8192)
    if b"\0" in head:
        raise ValueError("this is a binary file, not text, so read cannot show it")
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def file_lines(path: str, cwd: str) -> tuple[str, int] | None:
    """(the path an agent should read, its line count) for a file already read: documents point at
    their text copy. None when it cannot be read as text."""
    full = _resolve(cwd, path)
    try:
        lines = _file_text(full, cwd).count("\n") + 1
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, ElementTree.ParseError, subprocess.TimeoutExpired):
        return None
    return (text_copy_path(full, cwd) if is_document(full) else path), lines


def _resolve(cwd: str, path: str) -> str:
    return path if os.path.isabs(path) else os.path.join(cwd, path)


def _not_found_hint(path: str, ctx: ToolContext) -> str:
    if os.path.exists(path):
        return ""
    return f" (the working directory is {ctx.cwd}; use a path relative to it)"


def _read(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = _resolve(ctx.cwd, str(args.get("path") or ""))
    try:
        lines = _file_text(path, ctx.cwd).split("\n")
    except OSError as error:
        return ToolResult(f"cannot read {path}: {error}{_not_found_hint(path, ctx)}", is_error=True)
    except (ValueError, KeyError, zipfile.BadZipFile, ElementTree.ParseError, subprocess.TimeoutExpired) as error:
        return ToolResult(f"cannot read {path}: {error}", is_error=True)
    offset = max(1, int(args.get("offset") or 1))
    limit = min(int(args.get("limit") or MAX_READ_LINES), MAX_READ_LINES)
    window = lines[offset - 1 : offset - 1 + limit]
    numbered = []
    for index, line in enumerate(window):
        shown = line if len(line) <= MAX_LINE_LENGTH else line[:MAX_LINE_LENGTH] + "..."
        numbered.append(f"{offset + index:>6}\t{shown}")
    remaining = len(lines) - (offset - 1 + len(window))
    tail = f"\n[{remaining} more lines; continue with offset={offset + len(window)}]" if remaining > 0 else ""
    return ToolResult("\n".join(numbered) + tail)


def read_tool() -> Tool:
    return Tool(
        name="read",
        description="Read a text file, or the text of a Word, Excel, PowerPoint, OpenDocument or PDF file. Returns numbered lines. Use offset/limit for large files.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File path (absolute or relative to cwd)"},
                "offset": {"type": "number", "description": "1-based line to start from"},
                "limit": {"type": "number", "description": f"Max lines to return; default {MAX_READ_LINES}"},
            },
            "required": ["path"],
        },
        execute=_read,
    )


def _write(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = _resolve(ctx.cwd, str(args.get("path") or ""))
    if not ctx.approve(f"write: {path}"):
        return ToolResult("denied by approval policy", is_error=True)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(str(args.get("content") or ""))
    except OSError as error:
        return ToolResult(f"cannot write {path}: {error}", is_error=True)
    return ToolResult(f"wrote {path}")


def write_tool() -> Tool:
    return Tool(
        name="write",
        description="Write a file, creating parent directories. Overwrites existing content.",
        mutating=True,
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
        execute=_write,
    )


def _edit(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = _resolve(ctx.cwd, str(args.get("path") or ""))
    old = str(args.get("old_string") or "")
    new = str(args.get("new_string") or "")
    if not old:
        return ToolResult("old_string is required", is_error=True)
    if old == new:
        return ToolResult("old_string and new_string are identical", is_error=True)
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as error:
        return ToolResult(f"cannot read {path}: {error}{_not_found_hint(path, ctx)}", is_error=True)
    count = text.count(old)
    if count == 0:
        return ToolResult(f"old_string not found in {path}", is_error=True)
    if count > 1 and not args.get("replace_all"):
        return ToolResult(
            f"old_string occurs {count} times in {path}; add more context or set replace_all",
            is_error=True,
        )
    if not ctx.approve(f"edit: {path}"):
        return ToolResult("denied by approval policy", is_error=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace(old, new))
    plural = "s" if count > 1 else ""
    return ToolResult(f"edited {path} ({count} replacement{plural})")


def edit_tool() -> Tool:
    return Tool(
        name="edit",
        description=(
            "Replace an exact string in a file. old_string must match exactly and, "
            "unless replace_all is true, must occur exactly once."
        ),
        mutating=True,
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
                "replace_all": {"type": "boolean"},
            },
            "required": ["path", "old_string", "new_string"],
        },
        execute=_edit,
    )


def _apply(ctx: Context, _config: Any) -> None:
    register_tools(ctx, [read_tool(), write_tool(), edit_tool()])


fs_tools_plugin = Plugin("tool-fs", _apply)
