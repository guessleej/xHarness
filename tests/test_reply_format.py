"""The browser's own rendering of a reply, run under Node with a few lines standing in for the DOM."""
import json
import shutil
import subprocess

import pytest

from xharness.web import INDEX_HTML

DOM = """
const text=s=>({html:String(s).replace(/</g,'&lt;')});
function h(tag,cls,body){const kids=[];const e={start:1,appendChild(c){kids.push(c);return c;},append(...c){kids.push(...c);},
  get html(){return '<'+tag+(tag==='ol'&&e.start!==1?' start='+e.start:'')+'>'+kids.map(k=>k.html).join('')+'</'+tag+'>';}};
  if(body!=null)kids.push(text(body));return e;}
const document={createTextNode:text,createDocumentFragment(){const kids=[];return {appendChild(c){kids.push(c);},get html(){return kids.map(k=>k.html).join('');}};}};
"""


def run(what: str) -> str:
    start = INDEX_HTML.index("  function inline(parent,text){")
    code = INDEX_HTML[start:INDEX_HTML.index("  // ---- what a tool call is, in words", start)]
    script = f"{DOM}{code}process.stdout.write(String({what}));"
    return subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=20).stdout


def render(source: str) -> str:
    return run(f"md({json.dumps(source)}).html")


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
@pytest.mark.parametrize("source, expected", [
    ("1. a\n   - b\n   - c\n2. d", "<ol><li>a<ul><li>b</li><li>c</li></ul></li><li>d</li></ol>"),
    ("- a\n\t- b\n\t\t- c\n- d", "<ul><li>a<ul><li>b<ul><li>c</li></ul></li></ul></li><li>d</li></ul>"),
    ("1. a\n\ntext\n\n2. b", "<ol><li>a</li></ol><p>text</p><ol start=2><li>b</li></ol>"),
    ("- a\n1. b", "<ul><li>a</li></ul><ol><li>b</li></ol>"),
    ("    - deep\n- a", "<ul><li>deep</li></ul><ul><li>a</li></ul>"),
    ("- <b>x</b>", "<ul><li>&lt;b>x&lt;/b></li></ul>"),
])
def test_lists_keep_their_nesting_and_numbers(source, expected):
    assert render(source) == expected


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_a_reply_that_is_still_arriving_never_stops_the_page():
    reply = ("完成\n\n| 章節 | 主題 |\n|---|---|\n| 壹 | `C#` |\n\n  ## 縮排標題\n\n1. a\n   - b\n\n```py\nx = 1\n```\n"
             "| 只有一列 |\n文字 | 有直線 |\n#### \n   ```\n- \n")
    # Every length the text can have while it streams in; a line no branch takes would loop until the timeout.
    assert run(f"[...{json.dumps(reply)}].map((_,n,all)=>md(all.slice(0,n+1).join('')).html).length") == str(len(reply))
    assert render("| a | b |") == "<p>| a | b |</p>"
    assert render("  ## a") == "<p>  ## a</p>"


def test_a_search_hit_is_shown_even_when_its_conversation_is_already_in_the_list():
    block = INDEX_HTML[INDEX_HTML.index("    if(searchHits){"):].split("box.appendChild(sec);}", 1)[0]
    assert "new Set(items.map(" in block       # the rows the title filter kept, not every conversation
