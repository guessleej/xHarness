"""The documents a request produced, offered under its reply."""
import os
import time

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
