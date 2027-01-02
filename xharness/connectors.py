"""Services people here already use, with the address and sign-in of each one's own MCP server.

Only servers run by the service itself. An address that moves is corrected here; servers already
added keep the address they were added with.
"""

from __future__ import annotations

from typing import Any

CONNECTORS: tuple[dict[str, str], ...] = (
    {"id": "github", "label": "GitHub", "url": "https://api.githubcopilot.com/mcp/", "auth": "token",
     "about": "查程式碼、議題與PR，開議題、留意見。",
     "how": "在GitHub的Settings→Developer settings建立權限最小的存取權杖，貼在「金鑰」。所有人會共用這把金鑰。"},
    {"id": "linear", "label": "Linear", "url": "https://mcp.linear.app/mcp", "auth": "oauth",
     "about": "查與建立工作項目、專案和留言。", "how": ""},
    {"id": "atlassian", "label": "Jira與Confluence", "url": "https://mcp.atlassian.com/v1/mcp", "auth": "oauth",
     "about": "查與更新Jira工作單、Confluence文件。", "how": "你們的Atlassian管理者要先把這個網站的網域加入允許清單，才登得進去。"},
    {"id": "notion", "label": "Notion", "url": "https://mcp.notion.com/mcp", "auth": "oauth",
     "about": "搜尋、閱讀、建立Notion頁面與資料庫。", "how": ""},
    {"id": "canva", "label": "Canva", "url": "https://mcp.canva.com/mcp", "auth": "oauth",
     "about": "找設計稿、建立與匯出設計。", "how": ""},
    {"id": "sentry", "label": "Sentry", "url": "https://mcp.sentry.dev/mcp", "auth": "oauth",
     "about": "查系統錯誤、發生次數與影響範圍。", "how": ""},
    {"id": "microsoft-learn", "label": "Microsoft Learn", "url": "https://learn.microsoft.com/api/mcp", "auth": "none",
     "about": "查微軟官方技術文件：Azure、Windows、Microsoft 365。", "how": ""},
    {"id": "context7", "label": "Context7", "url": "https://mcp.context7.com/mcp", "auth": "none",
     "about": "查各種程式套件的最新文件與範例。", "how": ""},
    {"id": "huggingface", "label": "Hugging Face", "url": "https://huggingface.co/mcp", "auth": "none",
     "about": "找模型、資料集與論文。", "how": ""},
)


def offered(servers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The catalog for the page, each marked when a server at that address is already there."""
    here = {str(row.get("where") or "").rstrip("/") for row in servers}
    return [{**row, "added": row["url"].rstrip("/") in here} for row in CONNECTORS]


def form_of(connector_id: str) -> dict[str, str] | None:
    row = next((row for row in CONNECTORS if row["id"] == connector_id), None)
    return {key: row[key] for key in ("url", "label", "auth")} if row else None
