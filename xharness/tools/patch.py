"""apply_patch: add, update, delete and move several files with one patch.

The format is the one coding models are trained on ("*** Begin Patch" ... "*** End Patch").
Everything is worked out in memory first: a patch with one hunk that does not fit changes
nothing, and the person approves the whole set once. If writing fails half way, files already
written are put back.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable

from ..context import Context, Plugin
from . import Tool, ToolContext, ToolResult, register_tools

BEGIN, END = "*** Begin Patch", "*** End Patch"
ADD, DELETE, UPDATE, MOVE = "*** Add File: ", "*** Delete File: ", "*** Update File: ", "*** Move to: "
END_OF_FILE = "*** End of File"
MAX_PATCH_CHARS = 1_000_000
EXAMPLE = (
    "*** Begin Patch\n*** Update File: notes.md\n@@ ## Dates\n context line\n-old line\n+new line\n"
    "*** Add File: new.txt\n+first line\n*** End Patch"
)


class PatchError(ValueError):
    pass


@dataclass
class Hunk:
    anchor: str = ""
    lines: list[tuple[str, str]] = field(default_factory=list)     # (" ", "+" or "-", text)
    at_end: bool = False

    @property
    def old(self) -> list[str]:
        return [text for mark, text in self.lines if mark != "+"]


@dataclass
class Operation:
    kind: str                      # add, delete, update
    path: str
    move_to: str = ""
    content: str = ""
    hunks: list[Hunk] = field(default_factory=list)


@dataclass
class FileChange:
    """One file before and after; None means the file does not exist on that side."""
    path: str
    before: str | None
    after: str | None


def _strip_wrapping(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").strip("\n").split("\n")
    if lines and lines[0].lstrip().startswith("```"):
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
    return lines


def parse_patch(text: str) -> list[Operation]:
    lines = _strip_wrapping(text)
    if not lines or lines[0].strip() != BEGIN:
        raise PatchError(f"the first line must be '{BEGIN}'")
    if lines[-1].strip() != END:
        raise PatchError(f"the last line must be '{END}'")
    operations: list[Operation] = []
    hunk: Hunk | None = None
    for number, line in enumerate(lines[1:-1], 2):
        current = operations[-1] if operations else None
        header = next((h for h in (ADD, DELETE, UPDATE) if line.startswith(h)), None)
        if header:
            path = line[len(header):].strip()
            if not path:
                raise PatchError(f"line {number}: the file name is missing")
            operations.append(Operation({ADD: "add", DELETE: "delete", UPDATE: "update"}[header], path))
            hunk = None
        elif current is None:
            raise PatchError(f"line {number}: expected a file header such as '{UPDATE}path'")
        elif current.kind == "add":
            if not line.startswith("+"):
                raise PatchError(f"line {number}: every line of an added file starts with '+'")
            current.content += line[1:] + "\n"
        elif current.kind == "delete":
            if line.strip():
                raise PatchError(f"line {number}: nothing may follow '{DELETE}{current.path}'")
        elif line.startswith(MOVE):
            current.move_to = line[len(MOVE):].strip()
        elif line.startswith("@@"):
            hunk = Hunk(anchor=line[2:].removesuffix("@@").strip())
            current.hunks.append(hunk)
        elif line.strip() == END_OF_FILE:
            if hunk is None:
                raise PatchError(f"line {number}: '{END_OF_FILE}' belongs after a change")
            hunk.at_end = True
        else:
            if hunk is None:
                hunk = Hunk()
                current.hunks.append(hunk)
            mark, body = (line[0], line[1:]) if line else (" ", "")
            if mark not in " +-":
                raise PatchError(f"line {number}: lines start with ' ', '+' or '-': {line[:60]!r}")
            hunk.lines.append((mark, body))
    if not operations:
        raise PatchError("the patch names no file")
    for operation in operations:
        if operation.kind == "update" and not operation.hunks and not operation.move_to:
            raise PatchError(f"{operation.path}: the update has no change")
    return operations


#: Exact first; then forgiving about trailing, then surrounding whitespace, which local models drop.
MATCHERS: tuple[Callable[[str], str], ...] = (lambda s: s.rstrip("\r"), str.rstrip, str.strip)


def _find(lines: list[str], wanted: list[str], start: int, at_end: bool) -> int:
    last = len(lines) - len(wanted)
    for clean in MATCHERS:
        target = [clean(line) for line in wanted]
        for at in [last] if at_end else range(start, last + 1):
            if at >= start and [clean(line) for line in lines[at:at + len(wanted)]] == target:
                return at
    return -1


def patched(text: str, hunks: list[Hunk], path: str) -> str:
    """`text` with the hunks applied in order; line endings and the final newline are kept."""
    lines = text.split("\n")
    final_newline = lines[-1] == ""
    if final_newline:
        lines.pop()
    ending = "\r" if "\r\n" in text else ""
    at = 0
    for index, hunk in enumerate(hunks, 1):
        if hunk.anchor:
            found = _find(lines, [hunk.anchor], at, False)
            if found < 0:
                raise PatchError(f"{path}: change {index}: no line {hunk.anchor!r} after line {at}")
            at = found + 1
        old = hunk.old
        if old:
            where = _find(lines, old, at, hunk.at_end)
            if where < 0 and hunk.anchor:
                where = _find(lines, old, at - 1, hunk.at_end)    # the anchor repeated as the first context line
            if where < 0:
                raise PatchError(f"{path}: change {index} does not match the file; read it again. Looked for:\n"
                                 + "\n".join(old[:8]))
        else:
            where = at if hunk.anchor else len(lines)
        result = []
        source = iter(lines[where:where + len(old)])
        for mark, text_line in hunk.lines:
            if mark == "+":
                result.append(text_line + ending)
                continue
            original = next(source)
            if mark == " ":
                result.append(original)    # the file's own text, whitespace included
        lines[where:where + len(old)] = result
        at = where + len(result)
    return "\n".join(lines) + ("\n" if final_newline or not text else "")


def plan(operations: list[Operation], cwd: str) -> list[FileChange]:
    """What the patch does to each file, without touching the disk."""
    state: dict[str, str | None] = {}
    original: dict[str, str | None] = {}

    def resolve(path: str) -> str:
        return os.path.normpath(path if os.path.isabs(path) else os.path.join(cwd, path))

    def current(full: str) -> str | None:
        if full not in state:
            try:
                state[full] = _on_disk(full)
            except (OSError, UnicodeDecodeError) as error:
                raise PatchError(f"cannot read {full}: {error}") from error
            original[full] = state[full]
        return state[full]

    for operation in operations:
        full = resolve(operation.path)
        text = current(full)
        if operation.kind == "add":
            if text is not None:
                raise PatchError(f"{operation.path} already exists; use '{UPDATE}{operation.path}'")
            state[full] = operation.content
            continue
        if text is None:
            raise PatchError(f"{operation.path} does not exist (the working directory is {cwd}; use a path relative to it)")
        if operation.kind == "delete":
            state[full] = None
            continue
        after = patched(text, operation.hunks, operation.path) if operation.hunks else text
        if operation.move_to:
            target = resolve(operation.move_to)
            if target != full and current(target) is not None:
                raise PatchError(f"cannot move to {operation.move_to}: it already exists")
            state[full] = None
            state[target] = after
        else:
            state[full] = after
    return [FileChange(path, original[path], after) for path, after in state.items() if after != original[path]]


def _on_disk(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def _put(path: str, text: str | None) -> None:
    if text is None:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _shown(path: str, cwd: str) -> str:
    relative = os.path.relpath(path, cwd)
    return path if relative.startswith("..") else relative


def describe(change: FileChange, cwd: str) -> str:
    verb = "add" if change.before is None else "delete" if change.after is None else "update"
    return f"{verb} {_shown(change.path, cwd)}"


def _apply_patch(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    text = str(args.get("input") or "")
    if len(text) > MAX_PATCH_CHARS:
        return ToolResult(f"the patch is longer than {MAX_PATCH_CHARS} characters; split it", is_error=True)
    try:
        changes = plan(parse_patch(text), ctx.cwd)
    except PatchError as error:
        return ToolResult(f"nothing was changed: {error}\n\nThe format:\n{EXAMPLE}", is_error=True)
    if not changes:
        return ToolResult("the patch changes nothing", is_error=True)
    summary = "\n".join(describe(change, ctx.cwd) for change in changes)
    if not ctx.approve(f"apply_patch:\n{summary}"):
        return ToolResult("denied by approval policy", is_error=True)
    written: list[FileChange] = []
    try:
        # Files that go away last: a failed write must not leave a moved file with neither copy.
        for change in sorted(changes, key=lambda c: c.after is None):
            written.append(change)
            _put(change.path, change.after)
    except OSError as error:
        stuck = []
        for change in reversed(written):
            try:
                if _on_disk(change.path) != change.before:
                    _put(change.path, change.before)
            except (OSError, UnicodeDecodeError):
                stuck.append(_shown(change.path, ctx.cwd))
        state = f"could not restore: {', '.join(stuck)}" if stuck else "every file was put back"
        return ToolResult(f"cannot apply the patch: {error}; {state}", is_error=True)
    return ToolResult(summary)


def apply_patch_tool() -> Tool:
    return Tool(
        name="apply_patch",
        description=(
            "Add, update, delete or move text files with one patch. Prefer it over several edit calls when a change "
            "touches more than one file or more than one place. Nothing is written unless every part fits. Lines "
            "start with ' ' (context), '-' (removed) or '+' (added); '@@ <line>' jumps to a line of the file first; "
            f"'{MOVE}path' after an update header renames the file. Example:\n{EXAMPLE}"
        ),
        mutating=True,
        parameters={
            "type": "object",
            "properties": {"input": {"type": "string", "description": "The whole patch, from *** Begin Patch to *** End Patch"}},
            "required": ["input"],
        },
        execute=_apply_patch,
    )


def _apply(ctx: Context, _config: Any) -> None:
    register_tools(ctx, [apply_patch_tool()])


patch_tool_plugin = Plugin("tool-patch", _apply)
