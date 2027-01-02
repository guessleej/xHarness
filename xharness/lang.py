"""The interface in another language: the page is written in Chinese, `ui/<language>.json` holds the rest.

The page's own literals are swapped as it is sent, so no script has to look words up. In replies only the
fields that carry the product's own words are touched; what people and models wrote stays as it is.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from http.cookies import CookieError, SimpleCookie
from typing import Any

COOKIE = "xh-lang"
LANGUAGES = {"en": "en-GB"}
#: Reply fields that hold the product's own words.
FIELDS = frozenset((
    "error message why reason label status_label role_label section sections verdict detail fix help args about how note "
    "problems errors warnings passes source description assumption state unsafe node governance").split())
#: Names that are ours only beside one of these: a check's title, as opposed to the title somebody gave a chat.
BESIDE = {"title": "detail", "name": "detail", "item": "detail", "action": "detail", "text": "ok"}
#: Tables of words by code, as opposed to lists of the same name that hold content.
TABLES = frozenset({"events", "origins"})
#: What an event in the chat stream may say on the product's behalf.
EVENT_FIELDS = frozenset({"reason", "error"})
#: A literal with Chinese in it: what stands between two quotes, or between two tags.
LITERAL = re.compile(
    r"(?<=['\"`>])([^'\"`<>\n]*[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef][^'\"`<>\n]*)(?=['\"`<])")
_GAP = re.compile(r"\{\}")
_CHINESE = re.compile(r"[\u4e00-\u9fff]")


def chosen(cookies: str) -> str:
    """The language the browser asked for; empty for the one the page is written in."""
    try:
        morsel = SimpleCookie(cookies).get(COOKIE)
    except CookieError:
        return ""
    return morsel.value if morsel and morsel.value in LANGUAGES else ""


@lru_cache(maxsize=None)
def words(language: str) -> dict[str, dict[str, str]]:
    path = os.path.join(os.path.dirname(__file__), "ui", language + ".json")
    with open(path, encoding="utf-8") as handle:
        table: dict[str, dict[str, str]] = json.load(handle)
    return table


@lru_cache(maxsize=None)
def _patterns(language: str) -> list[tuple[re.Pattern[str], str]]:
    """Sentences with a value in them, the most specific first."""
    gaps = [(text, other) for text, other in words(language)["server"].items() if "{}" in text]
    gaps.sort(key=lambda pair: -len(pair[0]))
    return [(re.compile("(.*?)".join(map(re.escape, _GAP.split(text))), re.S), other) for text, other in gaps]


@lru_cache(maxsize=4)
def page(html: str, language: str) -> str:
    table = words(language)["page"]

    def swap(match: re.Match[str]) -> str:
        text = match[1]
        core = text.strip()
        return text.replace(core, table.get(core, core), 1)

    html = LITERAL.sub(swap, html).replace("'zh-TW'", f"'{LANGUAGES[language]}'")
    return html.replace('<html lang="zh-Hant">', f'<html lang="{language}">', 1)


def sentence(text: str, language: str) -> str:
    exact = words(language)["server"].get(text)
    if exact is not None:
        return exact
    for pattern, other in _patterns(language):
        found = pattern.fullmatch(text)
        if found:
            values = iter(found.groups())
            return _GAP.sub(lambda _: sentence(next(values), language), other)
    if "\n" in text:
        return "\n".join(sentence(line, language) for line in text.split("\n"))
    for mark, other in (("；", "; "), ("、", ", ")):
        parts = [sentence(part, language) for part in text.split(mark)] if mark in text else []
        if parts and not any(map(_CHINESE.search, parts)):   # otherwise it is somebody's own sentence
            return other.join(parts)
    return text


def reply(payload: Any, language: str, ours: bool = False) -> Any:
    """A copy of `payload` with the product's own sentences translated; `ours` marks a field that holds them."""
    if isinstance(payload, dict):
        return {key: reply(value, language, ours or key in FIELDS or BESIDE.get(key) in payload
                           or (key in TABLES and isinstance(value, dict)))
                for key, value in payload.items()}
    if isinstance(payload, list):
        return [reply(value, language, ours) for value in payload]
    return sentence(payload, language) if ours and isinstance(payload, str) else payload


def event(payload: dict[str, Any], language: str) -> dict[str, Any]:
    ours = EVENT_FIELDS | {"message"} if payload.get("type") == "error" else EVENT_FIELDS
    return {key: sentence(value, language) if key in ours and isinstance(value, str) else value
            for key, value in payload.items()}
