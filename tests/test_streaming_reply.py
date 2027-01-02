"""A reply is drawn again each time more of it arrives, so every length of it must draw and finish."""
import json
import shutil
import subprocess

import pytest

from xharness.web import INDEX_HTML

DOM = """
const text=s=>({html:String(s).replace(/</g,'&lt;')});
function h(tag,cls,body){const kids=[];const e={appendChild(c){kids.push(c);return c;},append(...c){kids.push(...c);},
  get html(){return '<'+tag+'>'+kids.map(k=>k.html).join('')+'</'+tag+'>';}};if(body!=null)kids.push(text(body));return e;}
const document={createTextNode:text,createDocumentFragment(){const kids=[];return {appendChild(c){kids.push(c);},get html(){return kids.map(k=>k.html).join('');}};}};
"""
REPLY = ("完成\n\n| 章節 | 主題 |\n|---|---|\n| 壹 | `C#` |\n\n  ## 縮排標題\n\n1. a\n   - b\n\n```py\nx = 1\n```\n"
         "| 只有一列 |\n文字 | 有直線 |\n#### \n   ```\n- \n")


def run(what: str) -> str:
    start = INDEX_HTML.index("  function inline(parent,text){")
    code = INDEX_HTML[start:INDEX_HTML.index("  // ---- what a tool call is, in words", start)]
    return subprocess.run(["node", "-e", f"{DOM}{code}process.stdout.write(String({what}));"],
                          capture_output=True, text=True, check=True, timeout=20).stdout


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_a_reply_that_is_still_arriving_never_stops_the_page():
    # A line no branch takes would loop until the timeout.
    assert run(f"[...{json.dumps(REPLY)}].map((_,n,all)=>md(all.slice(0,n+1).join('')).html).length") == str(len(REPLY))
    assert run('md("| a | b |").html') == "<p>| a | b |</p>"
    assert run('md("  ## a").html') == "<p>  ## a</p>"
    assert run('md("| a |\\n|---|\\n| b |").html') == "<div><table><tr><th>a</th></tr><tr><td>b</td></tr></table></div>"
