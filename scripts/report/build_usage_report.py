#!/usr/bin/env python3
"""Turn the service usage report into a Word document management can read.

    xharness report --since 30d --json report.json
    python3 scripts/report/build_usage_report.py report.json -o 使用報告.docx

or straight from a running node:

    python3 scripts/report/build_usage_report.py --url http://node:3080 --token-file ~/.xharness/node-token

Design rules this file follows on purpose (they are house style, not taste):
- Microsoft JhengHei throughout, brand red #BF181F, no accent bars anywhere,
  tables without gridlines
- the cover reads eyebrow, then title, then one-line subtitle, then company
  and date -- the title is black, only the eyebrow is red
- the table of contents uses bookmarks and internal hyperlinks, not a TOC
  field, so it works the moment the file is opened
- every figure is computed from the data, never drawn by hand; a number
  nobody collected is written as such instead of being shown as zero

python-docx is required; matplotlib is optional (charts are skipped without
it). Neither is a dependency of xharness itself.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - only used for an explicit --pdf conversion
import shutil
import sys
import urllib.request
from datetime import datetime, timezone

BRAND = "BF181F"
INK = "16202A"
GREY = "6B7A85"
FONT = "Microsoft JhengHei"

CHAPTERS = [
    ("ch1", "一、這段期間誰在用"),
    ("ch2", "二、花了多少"),
    ("ch3", "三、自建與外購的分工"),
    ("ch4", "四、設備有沒有被用到"),
    ("ch5", "五、對外串接的安全狀態"),
    ("ch6", "六、系統健康與治理"),
]


def fetch(url: str, token: str | None) -> dict:
    request = urllib.request.Request(  # nosec B310 - scheme is validated below
        url.rstrip("/") + "/api/usage-report?since=30d",
        headers={"X-XHarness-Client": "report"},
    )
    if not url.startswith(("http://", "https://")):
        raise SystemExit("--url must be an http(s) address")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310
        return json.loads(response.read().decode("utf-8"))


# --- document helpers --------------------------------------------------


def _style(document):
    from docx.shared import Pt

    normal = document.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(11)
    normal._element.rPr.rFonts.set(_qn("w:eastAsia"), FONT)


def _qn(tag: str) -> str:
    from docx.oxml.ns import qn

    return qn(tag)


def _run(paragraph, text, *, size=11, bold=False, color=INK, italic=False):
    from docx.shared import Pt, RGBColor

    run = paragraph.add_run(text)
    run.font.name = FONT
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic
    run.font.color.rgb = RGBColor.from_string(color)
    run._element.rPr.rFonts.set(_qn("w:eastAsia"), FONT)
    return run


def _bookmark(paragraph, name: str, index: int) -> None:
    from docx.oxml import OxmlElement

    start = OxmlElement("w:bookmarkStart")
    start.set(_qn("w:id"), str(index))
    start.set(_qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(_qn("w:id"), str(index))
    paragraph._p.insert(0, start)
    paragraph._p.append(end)


def _link(paragraph, anchor: str, text: str) -> None:
    """An internal hyperlink: clickable the moment the file opens, no F9 needed."""
    from docx.oxml import OxmlElement

    link = OxmlElement("w:hyperlink")
    link.set(_qn("w:anchor"), anchor)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    fonts = OxmlElement("w:rFonts")
    fonts.set(_qn("w:ascii"), FONT)
    fonts.set(_qn("w:eastAsia"), FONT)
    properties.append(fonts)
    run.append(properties)
    text_element = OxmlElement("w:t")
    text_element.text = text
    run.append(text_element)
    link.append(run)
    paragraph._p.append(link)


def _no_borders(table) -> None:
    """python-pptx and python-docx both default to hairlines; house style has none."""
    from docx.oxml import OxmlElement

    properties = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        element.set(_qn("w:val"), "none")
        element.set(_qn("w:sz"), "0")
        borders.append(element)
    properties.append(borders)


def _shade(cell, color: str) -> None:
    from docx.oxml import OxmlElement

    shading = OxmlElement("w:shd")
    shading.set(_qn("w:val"), "clear")
    shading.set(_qn("w:fill"), color)
    cell._tc.get_or_add_tcPr().append(shading)


def table(document, headers: list[str], rows: list[list[str]]):
    from docx.shared import Pt

    grid = document.add_table(rows=1, cols=len(headers))
    _no_borders(grid)
    for index, title in enumerate(headers):
        cell = grid.rows[0].cells[index]
        cell.text = ""
        _run(cell.paragraphs[0], title, size=10, bold=True, color="FFFFFF")
        _shade(cell, BRAND)
    for row in rows:
        cells = grid.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = ""
            _run(cells[index].paragraphs[0], str(value), size=10)
            if len(grid.rows) % 2 == 0:
                _shade(cells[index], "F4F7F9")
    document.add_paragraph().paragraph_format.space_after = Pt(6)
    return grid


def heading(document, anchor: str, text: str, index: int):
    from docx.shared import Pt

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(18)
    paragraph.paragraph_format.space_after = Pt(8)
    _run(paragraph, text, size=17, bold=True)
    _bookmark(paragraph, anchor, index)
    return paragraph


def body(document, text: str):
    from docx.shared import Pt

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(6)
    _run(paragraph, text)
    return paragraph


def chart(report: dict, out_dir: str) -> str | None:
    """One figure: tokens by user. Skipped entirely when matplotlib is absent."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except ImportError:
        return None
    people = report["people"]["top"][:8]
    if not people:
        return None
    for candidate in (FONT, "PingFang TC", "Noto Sans TC"):
        if any(candidate in font.name for font in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = candidate
            break
    plt.rcParams["axes.unicode_minus"] = False
    figure, axes = plt.subplots(figsize=(7.2, max(2.2, 0.46 * len(people))), dpi=200)
    names = [row["user"] for row in people][::-1]
    values = [row["tokens"] for row in people][::-1]
    axes.barh(names, values, color="#bf181f", height=0.58)
    axes.set_xlabel("tokens")
    for spine in ("top", "right", "left"):
        axes.spines[spine].set_visible(False)
    axes.tick_params(left=False)
    axes.grid(axis="x", color="#e4eaee", linewidth=0.8)
    axes.set_axisbelow(True)
    figure.tight_layout()
    path = os.path.join(out_dir, "_usage_by_user.png")
    figure.savefig(path, transparent=True)
    plt.close(figure)
    return path


def build_docx(report: dict, output: str) -> str:
    """The whole document. Named so the delivery checklist can find it."""
    try:
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches, Pt
    except ImportError:
        raise SystemExit(
            "this builder needs python-docx:  pip install python-docx  (optional matplotlib adds the charts)"
        )

    document = Document()
    _style(document)
    today = datetime.now(timezone.utc).astimezone()
    roc_date = f"{today.year - 1911}年{today.month}月{today.day}日"

    # --- cover: eyebrow, title, subtitle, company and date --------------
    for _ in range(4):
        document.add_paragraph()
    eyebrow = document.add_paragraph()
    eyebrow.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(eyebrow, "服務使用報告", size=13, bold=True, color=BRAND)
    title = document.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(title, "xHarness服務使用與治理報告", size=30, bold=True)
    subtitle = document.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(subtitle, f"統計期間近{report['since']}，數字全部由平台自身記錄計算", size=12, color=GREY)
    for _ in range(3):
        document.add_paragraph()
    footer = document.add_paragraph()
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(footer, f"云碩科技股份有限公司　{roc_date}", size=11, color=GREY)
    document.add_page_break()

    # --- contents --------------------------------------------------------
    contents = document.add_paragraph()
    _run(contents, "目錄", size=20, bold=True)
    for index, (anchor, text) in enumerate(CHAPTERS, start=1):
        line = document.add_paragraph()
        line.paragraph_format.space_after = Pt(4)
        _link(line, anchor, text)
    document.add_page_break()

    people, spend, hosting = report["people"], report["spend"], report["hosting"]
    health, machines, outbound = report["health"], report["machines"], report["outbound"]

    heading(document, "ch1", CHAPTERS[0][1], 1)
    body(document, (
        f"本期共有{people['active']}位使用者實際送出任務，平台開通{people['accounts']}個帳號"
        f"（其中{people['disabled_accounts']}個已停用）。"
        + ("使用者身分驗證已啟用，每一筆用量都歸得到人。"
           if people["identity"] == "on"
           else "使用者身分驗證尚未啟用，因此本期用量無法回答「是誰用掉的」，這一點列在第六章。")
    ))
    figure = chart(report, os.path.dirname(os.path.abspath(output)) or ".")
    if figure:
        document.add_picture(figure, width=Inches(6.4))
        os.remove(figure)
    table(document, ["使用者", "任務數", "tokens", "工具呼叫"],
          [[row["user"], row["tasks"], f"{row['tokens']:,}", row["tool_calls"]] for row in people["top"]]
          or [["本期無資料", "0", "0", "0"]])

    heading(document, "ch2", CHAPTERS[1][1], 2)
    body(document, (
        f"本期累計{spend['tokens']:,} tokens，分佈在{spend['tasks']:,}個任務、"
        f"{spend['calls']:,}次模型呼叫與{spend['tool_calls']:,}次工具呼叫。"
    ))
    body(document, spend["cost"]["assumption"]
         + (f"，以此換算本期約{spend['cost']['estimate']:,}。" if spend["cost"]["estimate"] else "。"))
    table(document, ["模型", "使用過的工作階段數"],
          [[name, count] for name, count in spend["models"]] or [["本期無資料", "0"]])
    routing = report.get("routing") or {}
    if routing.get("decisions") or routing.get("refused"):
        names = {"local": "本機", "private": "私有雲", "public": "外部"}
        body(document, (
            f"本期自動路由做了{routing['decisions']}次決定。含個資、機密或本機檔案的請求有"
            f"{routing['kept_off_external']}次依規則不送外部模型；有{routing['fallbacks']}次因為模型連不上改用備援；"
            f"{routing['refused']}次沒有任何模型可以處理而拒絕（不會改送到被規則排除的模型）。"
        ))
        table(document, ["模型", "次數"], [[name, count] for name, count in sorted(
            routing["by_model"].items(), key=lambda kv: -kv[1])] or [["本期無資料", 0]])
        table(document, ["放在哪裡", "次數"], [[names.get(k, k), v] for k, v in sorted(
            routing["by_where"].items(), key=lambda kv: -kv[1])] or [["本期無資料", 0]])
    agents = report.get("agents") or {}
    talk = agents.get("discussions") or {}
    if agents.get("runs") or talk.get("count"):
        body(document, (
            f"其中{agents.get('tokens', 0):,} tokens由代理用掉：子代理、工作流程步驟與討論參與者共執行"
            f"{agents.get('runs', 0):,}次；代理之間的討論共{talk.get('count', 0)}場、{talk.get('turns', 0)}次發言、"
            f"{talk.get('tokens', 0):,} tokens（含主持人）。下表依代理角色拆開，失敗與被停止的次數一併列出。"
        ))
        table(document, ["代理角色", "執行次數", "tokens", "模型呼叫", "失敗", "被停止"],
              [[row["role"], row["runs"], f"{row['tokens']:,}", row["calls"], row["failed"], row["stopped"]]
               for row in agents.get("by_role", [])] or [["本期無資料", 0, "0", 0, 0, 0]])
    decisions = agents.get("decisions") or {}
    if decisions.get("asked") or decisions.get("rules"):
        wait = decisions.get("average_wait_minutes")
        body(document, (
            f"群組裡的組員遇到規則沒寫到的狀況，本期共送來{decisions['asked']}次判斷，同仁回答{decisions['answered']}次"
            + (f"，平均等{wait}分鐘才有人回答" if wait is not None else "")
            + f"。同仁把判斷記成規則後，組員照規則直接處理共{decisions['rules_applied']}次，不必再問人。"
        ))
        table(document, ["項目", "數量"], [
            ["組員送來的判斷", decisions["asked"]], ["同仁回答", decisions["answered"]],
            ["照規則直接處理", decisions["rules_applied"]], ["規則總數", decisions["rules"]],
            ["其中停用", decisions["rules_off"]], ["本期新增規則", decisions["rules_new"]]])
    spaces = agents.get("workspaces") or {}
    if spaces:
        held = sum(spaces.get(k, 0) for k in ("check-failed", "conflict", "denied", "kept"))
        body(document, (
            f"代理在各自獨立的工作區改程式共{sum(spaces.values())}次：{spaces.get('integrated', 0)}次通過檢查、套回工作目錄；"
            f"{spaces.get('integrated-unchecked', 0)}次沒有指定檢查就直接套回；"
            f"{held}次沒有套回（檢查沒過、與其他代理的修改衝突、使用者不同意，或代理沒做完），改動保留成分支供人檢視；"
            f"{spaces.get('no-changes', 0)}次沒有改到檔案。"
        ))
        words = {"integrated": "通過檢查並套回", "integrated-unchecked": "未指定檢查，直接套回",
                 "kept": "代理沒做完，保留成分支",
                 "check-failed": "檢查沒過，保留成分支", "conflict": "與其他修改衝突，保留成分支",
                 "denied": "使用者不同意套回", "no-changes": "沒有改到檔案", "error": "工作區出錯"}
        table(document, ["結果", "次數"], [[words.get(k, k), v] for k, v in sorted(spaces.items(), key=lambda kv: -kv[1])])

    plans = report.get("plans") or {}
    if plans.get("plans"):
        body(document, (
            f"會議散會後由主持人產出行動計畫，召集人核准才發給負責人。本期產出{plans['plans']}份計畫，"
            f"發出{plans['issued']}份；計畫裡共{plans['steps']}個步驟，已完成{plans['done']}個"
            f"（{plans['completion'] * 100:.0f}%），逾期未完成{plans['overdue']}個，負責人回報卡住{plans['stuck']}個。"
        ))
        table(document, ["項目", "數量"], [
            ["產出計畫", plans["plans"]], ["已發出", plans["issued"]], ["步驟總數", plans["steps"]],
            ["已完成步驟", plans["done"]], ["逾期未完成", plans["overdue"]], ["卡住", plans["stuck"]]])

    resident = report.get("superagent")
    if resident:
        outcomes = resident.get("byOutcome") or {}
        median = resident.get("medianMinutes")
        body(document, (
            f"常駐代理本期收到{resident['triggers']:,}則事件（GitHub與群組訊息、CI結果），做出{resident['decisions']:,}個判斷，"
            f"接下{resident['accepted']:,}件工作；觀察模式下另有{resident['wouldAccept']:,}件「本來會接」的紀錄供核對。"
            f"本期開了{resident['tickets']:,}張工單、結束{resident['ended']:,}張"
            + (f"，從接單到結束的中位數{median}分鐘" if median is not None else "")
            + f"；對外留言送出{resident['repliesSent']:,}則，被拒絕或無法送達{resident['repliesDropped']:,}則，"
            f"開出{resident['pullRequests']:,}個PR。"
        ))
        names = {"completed": "完成", "merged": "PR已合併", "closed": "PR被關閉", "dropped": "不需處理", "stopped": "被人停止"}
        table(document, ["工單結果", "張數"], [[names[k], outcomes.get(k, 0)] for k in names])

    heading(document, "ch3", CHAPTERS[2][1], 3)
    total = hosting["self_hosted"]["tokens"] + hosting["external"]["tokens"]
    share = f"{hosting['self_hosted']['tokens'] / total * 100:.1f}%" if total else "本期未收集"
    body(document, (
        f"地端自建推論處理了{hosting['self_hosted']['tokens']:,} tokens，外購API處理了"
        f"{hosting['external']['tokens']:,} tokens，自建佔比{share}。"
        + (f"另有{hosting['unknown']['tokens']:,} tokens的來源未記錄，屬於升級前建立的工作階段。"
           if hosting["unknown"]["tokens"] else "")
    ))
    table(document, ["來源", "tokens", "工作階段"],
          [["地端自建", f"{hosting['self_hosted']['tokens']:,}", hosting["self_hosted"]["sessions"]],
           ["外購API", f"{hosting['external']['tokens']:,}", hosting["external"]["sessions"]],
           ["來源未記錄", f"{hosting['unknown']['tokens']:,}", hosting["unknown"]["sessions"]]])

    heading(document, "ch4", CHAPTERS[3][1], 4)
    body(document, (
        f"平台設定了{machines['configured_nodes']}個運算節點。"
        + (f"本期有{len(machines['unreachable'])}個節點無法連線："
           + "、".join(machines["unreachable"]) + "。" if machines["unreachable"] else "本期全部節點皆可連線。")
    ))
    table(document, ["節點", "可連線", "tokens", "對話數"],
          [[row["node"], "是" if row["reachable"] else "否",
            f"{row['tokens']:,}" if isinstance(row["tokens"], int) else "本期未收集",
            row["conversations"] if row["conversations"] is not None else "—"] for row in machines["rows"]])

    heading(document, "ch5", CHAPTERS[4][1], 5)
    body(document, (
        "本節列出這套系統所有可能對外連線的管道與其目前狀態。"
        + ("所有項目皆符合建議設定。" if not outbound["unsafe"]
           else "以下項目未達建議設定：" + "、".join(outbound["unsafe"]) + "，處理方式列在第六章。")
    ))
    table(document, ["項目", "狀態", "說明"],
          [[item["name"], item["state"], item["detail"]] for item in outbound["items"]])

    heading(document, "ch6", CHAPTERS[5][1], 6)

    def taipei(iso: str) -> str:
        from datetime import datetime, timedelta, timezone

        try:
            moment = datetime.fromisoformat(iso)
        except ValueError:
            return iso[:16]
        return moment.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")

    body(document, (
        f"本期記錄到{health['errors']}次任務失敗、{health['budget_stops']}次因預算或配額中斷、"
        f"{health['failed_signins']}次登入失敗（其中{health['lockouts']}次觸發帳號暫時鎖定）。"
    ))
    feedback = health.get("feedback") or {}
    rated = int(feedback.get("up", 0)) + int(feedback.get("down", 0))
    if rated:
        body(document, (
            f"使用者對回覆的評價：{feedback['up']}則有幫助、{feedback['down']}則沒幫助"
            f"（有評價的回覆中{round(feedback['up'] / rated * 100)}% 有幫助）。"
            "評價只是給人看的紀錄，不會回到模型；以下是最近幾則「沒幫助」的備註，可用來決定調整哪類任務的說明或技能。"
        ))
        if feedback.get("notes"):
            table(document, ["時間（台北時間）", "備註"], [[taipei(n["ts"]), n["note"]] for n in feedback["notes"]])
    else:
        body(document, "本期沒有人評價回覆。網頁介面每則回覆底下有評價按鈕，鼓勵使用者按一下，才知道哪類任務答得不好。")
    if health["issues"]:
        table(document, ["待處理事項", "說明", "建議做法"],
              [[row["item"], row["detail"], row["action"]] for row in health["issues"]])
    else:
        body(document, "本期無異常。")
    body(document, "治理原則：" + health["governance"])

    document.save(output)
    return output


def to_pdf(docx_path: str) -> str | None:
    """Optional PDF via LibreOffice, when it happens to be installed."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        print("skipping PDF: LibreOffice (soffice) is not installed", file=sys.stderr)
        return None
    target = os.path.dirname(os.path.abspath(docx_path)) or "."
    subprocess.run(  # nosec B603 - fixed argv, path comes from our own argument
        [soffice, "--headless", "--convert-to", "pdf", "--outdir", target, docx_path],
        check=False, capture_output=True, timeout=180,
    )
    pdf = os.path.splitext(docx_path)[0] + ".pdf"
    return pdf if os.path.exists(pdf) else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the xHarness service usage report as a Word document")
    parser.add_argument("json_file", nargs="?", help="report JSON from: xharness report --json <file>")
    parser.add_argument("--url", help="fetch straight from a running node instead")
    parser.add_argument("--token", help="bearer token for --url")
    parser.add_argument("--token-file", dest="token_file", help="file holding the bearer token")
    parser.add_argument("-o", "--output", default="xharness-使用報告.docx")
    parser.add_argument("--pdf", action="store_true", help="also convert to PDF with LibreOffice")
    args = parser.parse_args(argv)

    if args.url:
        token = args.token
        if args.token_file:
            with open(os.path.expanduser(args.token_file), encoding="utf-8") as handle:
                token = handle.read().strip()
        report = fetch(args.url, token)
    elif args.json_file:
        with open(args.json_file, encoding="utf-8") as handle:
            report = json.load(handle)
    else:
        parser.error("give a JSON file or --url")

    path = build_docx(report, args.output)
    print(f"wrote {path}")
    if args.pdf:
        pdf = to_pdf(path)
        if pdf:
            print(f"wrote {pdf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
