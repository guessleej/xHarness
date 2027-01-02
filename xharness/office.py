"""Converting Office files and working out their formulas, with LibreOffice run as a one-off program.

Each run gets its own empty profile and folder and is stopped after a time limit. The profile turns
off macros and everything a document could fetch from elsewhere, because the file may come from
anyone. Recalculating changes only the stored results inside the original workbook, so formats,
charts and anything LibreOffice would write differently stay as they were.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess  # nosec B404 - one fixed program, no shell
import sys
import tempfile
import threading
import zipfile
from html import escape
from pathlib import Path
from typing import Any
from xml.etree import ElementTree  # nosec B405 - parts come through fs._part, which refuses a DTD

from .context import Context, Plugin
from .preview import Package, PreviewError, attr, first, kids, replace_file
from .tools import Tool, ToolContext, ToolResult, register_tools
from .tools.fs import _local, _resolve

MAX_INPUT = 50 * 2**20
SECONDS = 120
MAX_ERRORS = 20
#: LibreOffice takes a few hundred MB each time.
SLOTS = threading.BoundedSemaphore(2)
WORD = (".docx", ".docm", ".dotx", ".doc", ".odt", ".rtf")
SHEET = (".xlsx", ".xlsm", ".xls", ".ods", ".csv")
SLIDES = (".pptx", ".pptm", ".ppsx", ".ppt", ".odp")
TARGETS = {**dict.fromkeys(WORD, ("pdf", "docx", "odt", "txt")), **dict.fromkeys(SHEET, ("pdf", "xlsx", "ods", "csv")),
           **dict.fromkeys(SLIDES, ("pdf", "pptx", "odp"))}
RECALCULATED = (".xlsx", ".xlsm", ".xls", ".ods")
FILTERS = {"txt": "txt:Text (encoded):UTF8"}
#: Comma, double quote, UTF-8, from line 1, cells as shown, no formulas; the sheet number follows.
CSV = "csv:Text - txt - csv (StarCalc):44,34,76,1,,0,false,true,false,false,"
ERROR_VALUE = re.compile(r"^(#|Err:)")
SETTINGS = (("Common/Security/Scripting", "DisableMacrosExecution", "true"),
            ("Common/Security/Scripting", "DisableActiveContent", "true"),
            ("Common/Security/Scripting", "BlockUntrustedRefererLinks", "true"),
            ("Common/Misc", "FirstRun", "false"),
            ("Calc/Formula/Load", "OOXMLRecalcMode", "0"),
            ("Calc/Formula/Load", "ODFRecalcMode", "0"))
#: Where the macOS and Windows installers put it, which is not on PATH.
ELSEWHERE = ("/Applications/LibreOffice.app/Contents/MacOS/soffice", r"C:\Program Files\LibreOffice\program\soffice.exe")


class OfficeError(PreviewError):
    """Why a file could not be converted, in words the page can show as is."""


def program() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice") or next((p for p in ELSEWHERE if os.path.isfile(p)), None)


def available() -> bool:
    return program() is not None


def _profile(folder: str) -> str:
    items = "".join(f'<item oor:path="/org.openoffice.Office.{path}"><prop oor:name="{name}" oor:op="fuse"><value>{value}</value></prop></item>'
                    for path, name, value in SETTINGS)
    user = os.path.join(folder, "profile", "user")
    os.makedirs(user)
    with open(os.path.join(user, "registrymodifications.xcu"), "w", encoding="utf-8") as handle:
        handle.write('<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry" '
                     'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                     f"{items}</oor:items>")
    return Path(folder, "profile").as_uri()


def _stop(process: subprocess.Popen[bytes]) -> None:
    """The launcher starts the real program as a child, so the whole group has to go."""
    if sys.platform == "win32":
        process.kill()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _run(path: str, target: str, folder: str) -> list[str]:
    """The files LibreOffice made in `folder`/out from a copy of `path`."""
    soffice = program()
    if soffice is None:
        raise OfficeError("這台機器沒有安裝LibreOffice，不能轉檔與重新計算；請管理者安裝後再試。")
    ext = os.path.splitext(path)[1].lower()
    if os.path.getsize(path) > MAX_INPUT:
        raise OfficeError("檔案超過50 MB，請下載後用原本的程式處理。")
    source, out = os.path.join(folder, f"in{ext}"), os.path.join(folder, "out")
    shutil.copyfile(path, source)
    os.makedirs(out)
    command = [soffice, f"-env:UserInstallation={_profile(folder)}", "--headless", "--norestore", "--nolockcheck", "--nodefault",
               "--convert-to", target, "--outdir", out, source]
    environment = {key: value for key, value in os.environ.items() if key in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")}
    if not SLOTS.acquire(timeout=SECONDS):
        raise OfficeError("現在有很多檔案在轉換，請稍後再試。")
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # nosec B603
                                   stderr=subprocess.DEVNULL, start_new_session=True,
                                   env={**environment, "HOME": folder, "LANG": "C.UTF-8"})
        try:
            process.wait(SECONDS)
        except subprocess.TimeoutExpired:
            raise OfficeError("這個檔案轉換太久，已經停止。請把內容拆小再試。") from None
        finally:
            _stop(process)
            process.wait()
    finally:
        SLOTS.release()
    made = sorted(os.path.join(out, name) for name in os.listdir(out))
    if not made:
        raise OfficeError("這個檔案轉不出來，可能損壞、設了密碼，或內容跟副檔名不符。")
    return made


def convert(path: str, target: str, destination: str, sheet: int = 1) -> None:
    """`path` as `target` ("pdf", "docx" ...), written to `destination`. `sheet` counts from 1, for csv."""
    ext = os.path.splitext(path)[1].lower()
    choices = TARGETS.get(ext, ())
    if target not in choices:
        raise OfficeError(f"{ext}可以轉成{'、'.join(choices)}，不能轉成{target}。" if choices else f"不支援{ext or '這種'}檔案的轉換。")
    with tempfile.TemporaryDirectory(prefix="xh-office-") as folder:
        wanted = f"{CSV}{sheet}" if target == "csv" else FILTERS.get(target, target)
        replace_file(destination, Path(_run(path, wanted, folder)[0]).read_bytes())


# ----- recalculating ------------------------------------------------------------------

def _results(path: str) -> dict[str, dict[str, tuple[str, str]]]:
    """Sheet name -> cell -> (type, value), with shared text looked up."""
    found: dict[str, dict[str, tuple[str, str]]] = {}
    with zipfile.ZipFile(path) as archive:
        package = Package(archive)
        shared = ["".join(t.text or "" for t in item.iter() if _local(t.tag) == "t") for item in kids(package.part("xl/sharedStrings.xml"), "si")]
        for name, part in _sheets(package).items():
            cells = found[name] = {}
            for cell in (c for row in kids(first(package.part(part), "sheetData"), "row") for c in kids(row, "c")):
                value, kind = getattr(first(cell, "v"), "text", "") or "", cell.get("t") or ""
                cells[attr(cell, "r")] = ("str", shared[int(value)]) if kind == "s" and value else (kind, value)
    return found


def _sheets(package: Package) -> dict[str, str]:
    links = package.links("xl/workbook.xml")
    return {attr(sheet, "name"): links.get(attr(sheet, "id"), ("", ""))[1]
            for sheet in kids(first(package.part("xl/workbook.xml"), "sheets"), "sheet")}


CELL = re.compile(rb"<((?:\w+:)?)c\b([^<>]*)(?<!/)>((?:(?!</\1c>).)*?<\1f\b(?:(?!</\1c>).)*)</\1c>", re.S)
STORED = re.compile(rb"<(?:\w+:)?v\b[^<>]*/>|<(?:\w+:)?v\b[^<>]*>.*?</(?:\w+:)?v>", re.S)
KIND = re.compile(rb"\st=(\"[^\"]*\"|'[^']*')")
ADDRESS = re.compile(rb"\br=[\"']([A-Z]+\d+)[\"']")


def _put(part: bytes, results: dict[str, tuple[str, str]], report: dict[str, Any], sheet: str) -> bytes:
    """The sheet with every formula's stored result replaced. A result that was there stays when this
    program could not work the formula out: an unknown function or a link to another workbook."""
    def change(match: re.Match[bytes]) -> bytes:
        prefix, attributes, body = match.groups()
        address = ADDRESS.search(attributes)
        kind, value = results.get(address.group(1).decode() if address else "", ("", ""))
        had = STORED.search(body)
        failed = kind == "e" or bool(ERROR_VALUE.match(value))
        report["formulas"] += 1
        if failed:
            before = KIND.search(attributes)
            kept = had is not None and had.group(0).find(b"</") > 0 and (before is None or before.group(1)[1:-1] != b"e")
            if len(report["errors"]) < MAX_ERRORS:
                report["errors"].append({"cell": f"{sheet}!{address.group(1).decode() if address else '?'}", "value": value, "kept": kept})
            report["failed"] += 1
            if kept:
                return match.group(0)
        body = STORED.sub(b"", body)
        new = f"{escape(value, quote=False)}".encode()
        named = f' t="{kind}"'.encode() if kind else b""
        return (b"<" + prefix + b"c" + KIND.sub(b"", attributes) + named + b">" + body + b"<" + prefix + b"v>" + new
                + b"</" + prefix + b"v></" + prefix + b"c>")
    return CELL.sub(change, part)


def recalculate(path: str, destination: str | None = None) -> dict[str, Any]:
    """Work every formula out again and store the results in `destination` (the file itself by default).
    Older formats are written out as .xlsx, so they need a destination."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in RECALCULATED:
        raise OfficeError("只有Excel與OpenDocument的試算表可以重新計算。")
    in_place = ext in (".xlsx", ".xlsm")
    if not in_place and (destination is None or not destination.lower().endswith(".xlsx")):
        raise OfficeError(f"{ext}重新計算後要存成另一個.xlsx檔案。")
    report: dict[str, Any] = {"formulas": 0, "failed": 0, "errors": []}
    try:
        with tempfile.TemporaryDirectory(prefix="xh-office-") as folder:
            made = _run(path, "xlsx", folder)[0]
            results = _results(made)
            if not in_place:
                shutil.copyfile(made, path := os.path.join(folder, "again.xlsx"))
            output = os.path.join(folder, "done.xlsx")
            with zipfile.ZipFile(path) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
                sheets = {part: name for name, part in _sheets(Package(source)).items()}
                for entry in source.infolist():
                    data = source.read(entry)
                    if entry.filename in sheets:
                        data = _put(data, results.get(sheets[entry.filename], {}), report, sheets[entry.filename])
                    target.writestr(entry, data)
            replace_file(destination or path, Path(output).read_bytes())
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError, ValueError) as error:
        if isinstance(error, PreviewError):
            raise
        raise OfficeError("這個試算表的內容讀不出來，可能損壞或設了密碼。") from error
    return report


# ----- the assistant's tools ----------------------------------------------------------

def _paths(args: dict[str, Any], ctx: ToolContext) -> tuple[str, str]:
    path = _resolve(ctx.cwd, str(args.get("path") or ""))
    if not os.path.isfile(path):
        raise OfficeError(f"no such file: {args.get('path')}")
    return path, str(args.get("output") or "").strip()


def _convert_tool(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        path, output = _paths(args, ctx)
        target = str(args.get("to") or "").lower().lstrip(".")
        destination = _resolve(ctx.cwd, output or f"{os.path.splitext(path)[0]}.{target}")
        if os.path.splitext(destination)[1].lower() != f".{target}":
            return ToolResult(f"output must end in .{target}", is_error=True)
        if os.path.exists(destination) and os.path.samefile(path, destination):
            return ToolResult("output must be a different file", is_error=True)
        if not ctx.approve(f"document_convert: {path} -> {destination}"):
            return ToolResult("denied by approval policy", is_error=True)
        convert(path, target, destination, max(1, int(args.get("sheet") or 1)))
    except (OfficeError, OSError, ValueError) as error:
        return ToolResult(str(error), is_error=True)
    return ToolResult(f"wrote {destination} ({os.path.getsize(destination)} bytes)")


def _recalculate_tool(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        path, output = _paths(args, ctx)
        destination = _resolve(ctx.cwd, output) if output else None
        if not ctx.approve(f"document_recalculate: {path}" + (f" -> {destination}" if destination else "")):
            return ToolResult("denied by approval policy", is_error=True)
        report = recalculate(path, destination)
    except (OfficeError, OSError) as error:
        return ToolResult(str(error), is_error=True)
    lines = [f"recalculated {report['formulas']} formulas in {destination or path}; {report['failed']} gave an error"]
    lines += [f"- {row['cell']}: {row['value']}" + (" (cannot be worked out here; the result already stored was kept)" if row["kept"] else "")
              for row in report["errors"]]
    return ToolResult("\n".join(lines))


def _tools() -> list[Tool]:
    place = {"type": "string", "description": "Path of the document"}
    return [
        Tool(
            name="document_convert",
            description=("Convert a Word, Excel, PowerPoint or OpenDocument file and save the result beside it (or at `output`). "
                         "Word to pdf, docx, odt, txt; Excel to pdf, xlsx, ods, csv (one sheet); PowerPoint to pdf, pptx, odp. "
                         "Also opens the old .doc, .xls and .ppt. The input is not changed."),
            parameters={"type": "object", "properties": {
                "path": place, "to": {"type": "string", "description": "pdf, docx, odt, txt, xlsx, ods, csv, pptx or odp"},
                "output": {"type": "string", "description": "Where to save it; default: same name, new extension"},
                "sheet": {"type": "integer", "description": "For csv: which sheet, from 1"}}, "required": ["path", "to"]},
            execute=_convert_tool, mutating=True, offered=available),
        Tool(
            name="document_recalculate",
            description=("Work out every formula in a workbook and store the results, then list the cells that give an error. "
                         "Use it after writing formulas with a script: until then the cells have no value for whoever opens "
                         "or reads the file. .xlsx is updated in place, formats and charts untouched; .xls and .ods need "
                         "`output`, an .xlsx."),
            parameters={"type": "object", "properties": {
                "path": place, "output": {"type": "string", "description": "Save to this .xlsx instead of the file itself"}},
                "required": ["path"]},
            execute=_recalculate_tool, mutating=True, offered=available),
    ]


def _apply(ctx: Context, _config: Any) -> None:
    register_tools(ctx, _tools())


office_plugin = Plugin("tool-office", _apply)
