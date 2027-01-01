"""Side jobs of a conversation, each on a model of its own choosing.

Naming a conversation does not need the model that writes the code, and on a machine that serves
one request at a time it should not wait for it. Every slot follows the conversation's model
until someone picks another: in xharness.toml ([auxiliary] title = "small"), which the web page
then cannot change, or on the web page.
"""

from __future__ import annotations

import sys
from typing import Any

from .context import Context, Plugin
from .llm import make_adapter
from .modelstore import ModelError, ModelStore

SLOTS = {
    "title": "替交談取名",
    "compaction": "整理太長的交談",
    "review": "自動審查",
}


def choices(config: Any) -> dict[str, str]:
    """slot -> provider name; slots that follow the conversation's model are absent."""
    try:
        stored = ModelStore(getattr(config, "models", None)).auxiliary()
    except ModelError as error:
        print(f"[xharness] {error}", file=sys.stderr)
        stored = {}
    pinned = getattr(config, "auxiliary", None) or {}
    return {slot: str(name) for slot, name in {**stored, **pinned}.items() if slot in SLOTS and name}


class Auxiliary:
    def __init__(self, config: Any, allowed: tuple[str, ...] = ()) -> None:
        self.config = config
        self.allowed = allowed

    def adapter(self, slot: str, fallback: Any) -> Any:
        """The model for this job now: a choice made on the page applies to open conversations."""
        name = choices(self.config).get(slot)
        entry = (getattr(self.config, "providers", None) or {}).get(name) if name else None
        if not entry or (self.allowed and name not in self.allowed):
            return fallback
        return make_adapter(entry)


def auxiliary_plugin(config: Any, allowed: tuple[str, ...] = ()) -> Plugin:
    return Plugin("auxiliary", lambda ctx, _config: ctx.provide("auxiliary", Auxiliary(config, allowed)))


def adapter_for(ctx: Context, slot: str, fallback: Any) -> Any:
    auxiliary = ctx.optional("auxiliary")
    return auxiliary.adapter(slot, fallback) if auxiliary is not None else fallback
