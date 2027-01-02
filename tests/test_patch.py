"""apply_patch: all or nothing, one approval, the file's own whitespace and line endings kept."""
import os

import pytest

from xharness.tools import ToolContext
from xharness.tools.patch import PatchError, apply_patch_tool, parse_patch


def run(tmp_path, body, approve=True, asked=None):
    def policy(summary):
        if asked is not None:
            asked.append(summary)
        return approve
    return apply_patch_tool().execute({"input": f"*** Begin Patch\n{body}\n*** End Patch"},
                                      ToolContext(cwd=str(tmp_path), approve=policy))


def test_add_update_delete_and_move_in_one_patch(tmp_path):
    (tmp_path / "a.txt").write_text("one\ntwo\nthree\n")
    (tmp_path / "gone.txt").write_text("x\n")
    (tmp_path / "old.txt").write_text("keep\n")
    asked = []
    result = run(tmp_path, "*** Update File: a.txt\n one\n-two\n+TWO\n three\n*** Delete File: gone.txt\n"
                           "*** Add File: sub/new.txt\n+hello\n*** Update File: old.txt\n*** Move to: moved.txt", asked=asked)
    assert not result.is_error, result.output
    assert (tmp_path / "a.txt").read_text() == "one\nTWO\nthree\n"
    assert not (tmp_path / "gone.txt").exists() and not (tmp_path / "old.txt").exists()
    assert (tmp_path / "sub/new.txt").read_text() == "hello\n" and (tmp_path / "moved.txt").read_text() == "keep\n"
    assert len(asked) == 1 and "delete gone.txt" in asked[0]


def test_one_hunk_that_does_not_fit_changes_nothing(tmp_path):
    (tmp_path / "a.txt").write_text("one\n")
    (tmp_path / "b.txt").write_text("two\n")
    result = run(tmp_path, "*** Update File: a.txt\n-one\n+1\n*** Update File: b.txt\n-absent\n+2")
    assert result.is_error and "nothing was changed" in result.output
    assert (tmp_path / "a.txt").read_text() == "one\n"


def test_a_refusal_changes_nothing(tmp_path):
    (tmp_path / "a.txt").write_text("one\n")
    result = run(tmp_path, "*** Delete File: a.txt", approve=False)
    assert result.output == "denied by approval policy" and (tmp_path / "a.txt").exists()


def test_the_anchor_picks_the_right_one_of_two_identical_places(tmp_path):
    (tmp_path / "m.py").write_text("def a():\n    return 1\n\ndef b():\n    return 1\n")
    result = run(tmp_path, "*** Update File: m.py\n@@ def b():\n-    return 1\n+    return 2")
    assert not result.is_error, result.output
    assert (tmp_path / "m.py").read_text() == "def a():\n    return 1\n\ndef b():\n    return 2\n"


def test_sloppy_context_still_matches_and_the_files_whitespace_survives(tmp_path):
    (tmp_path / "m.py").write_text("if x:\n    }\n  }\n    old()  \n")
    result = run(tmp_path, "*** Update File: m.py\n }\n }\n-old()\n+    new()")
    assert not result.is_error, result.output
    assert (tmp_path / "m.py").read_text() == "if x:\n    }\n  }\n    new()\n"


def test_windows_line_endings_and_a_missing_final_newline_are_kept(tmp_path):
    (tmp_path / "w.txt").write_bytes(b"a\r\nb\r\nc")
    result = run(tmp_path, "*** Update File: w.txt\n-b\n+B")
    assert not result.is_error, result.output
    assert (tmp_path / "w.txt").read_bytes() == b"a\r\nB\r\nc"


def test_add_refuses_an_existing_file(tmp_path):
    (tmp_path / "a.txt").write_text("mine\n")
    assert run(tmp_path, "*** Add File: a.txt\n+theirs").is_error
    assert (tmp_path / "a.txt").read_text() == "mine\n"


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs file permissions")
def test_a_write_that_fails_half_way_is_rolled_back(tmp_path):
    (tmp_path / "a.txt").write_text("one\n")
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "b.txt").write_text("two\n")
    (locked / "b.txt").chmod(0o444)
    result = run(tmp_path, "*** Update File: a.txt\n-one\n+1\n*** Update File: locked/b.txt\n-two\n+2")
    assert result.is_error and "every file was put back" in result.output
    assert (tmp_path / "a.txt").read_text() == "one\n" and (locked / "b.txt").read_text() == "two\n"


@pytest.mark.parametrize("text", ["", "no header", "*** Begin Patch\n*** End Patch",
                                  "*** Begin Patch\n+orphan\n*** End Patch",
                                  "*** Begin Patch\n*** Add File: x\nno plus\n*** End Patch"])
def test_malformed_patches_are_explained(text):
    with pytest.raises(PatchError):
        parse_patch(text)
