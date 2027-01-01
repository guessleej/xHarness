"""Opening xHarness on a phone by scanning a code on a screen that is already signed in.

The code goes into the part of the address after #, which browsers never send to a server, so it
reaches no log. It works once, for two minutes, and only asks: the person at the signed-in screen
still has to say yes to the device that used it, and only then does that device get a session.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

CODE_SECONDS = 120
DECIDE_SECONDS = 120


class PairingError(ValueError):
    """A problem in words the page can show as is."""


@dataclass
class Pair:
    owner: str | None
    code: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    claim: str = ""
    device: str = ""
    allowed: bool | None = None
    until: float = field(default_factory=lambda: time.monotonic() + CODE_SECONDS)


class Pairing:
    def __init__(self) -> None:
        self.pairs: dict[str | None, Pair] = {}     # one at a time for each person: a new code ends the old one
        self.lock = threading.Lock()

    def _live(self, pair: Pair | None) -> Pair | None:
        return pair if pair is not None and pair.until > time.monotonic() else None

    def start(self, owner: str | None) -> str:
        with self.lock:
            self.pairs = {key: pair for key, pair in self.pairs.items() if self._live(pair)}
            self.pairs[owner] = Pair(owner)
            return self.pairs[owner].code

    def state(self, owner: str | None) -> dict[str, Any]:
        """What the signed-in screen shows: waiting, a device asking, or the end."""
        with self.lock:
            pair = self._live(self.pairs.get(owner))
            if pair is None:
                return {"state": "over"}
            if pair.allowed is not None:
                return {"state": "done" if pair.allowed else "over", "device": pair.device}
            return {"state": "asking" if pair.claim else "waiting", "device": pair.device, "seconds": round(pair.until - time.monotonic())}

    def claim(self, code: str, device: str) -> str:
        with self.lock:
            pair = next((p for p in self.pairs.values() if not p.claim and self._live(p) and secrets.compare_digest(p.code, code)), None) \
                if code.isascii() else None
            if pair is None:
                raise PairingError("這個條碼已經用過或過期，請在電腦上重新產生一個。")
            pair.claim, pair.device, pair.until = secrets.token_urlsafe(24), device, time.monotonic() + DECIDE_SECONDS
            return pair.claim

    def decide(self, owner: str | None, allow: bool) -> str:
        with self.lock:
            pair = self._live(self.pairs.get(owner))
            if pair is None or not pair.claim or pair.allowed is not None:
                raise PairingError("這次配對已經過期，請重新產生條碼。")
            pair.allowed = allow
            return pair.device

    def collect(self, claim: str) -> tuple[bool | None, str | None]:
        """(the answer so far, whose session to open); a yes is handed out once."""
        with self.lock:
            pair = next((p for p in self.pairs.values() if p.claim and self._live(p) and secrets.compare_digest(p.claim, claim)), None) \
                if claim.isascii() else None
            if pair is None or pair.allowed is False:
                raise PairingError("電腦那邊沒有允許，或已經過期。請重新掃描。")
            if pair.allowed:
                pair.claim = secrets.token_urlsafe(24)
            return pair.allowed, pair.owner


def device_name(agent: str) -> str:
    """"Safari・iPhone" out of a User-Agent: enough to recognise one's own phone."""
    system = next((label for mark, label in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                                             ("Mac OS", "Mac"), ("Linux", "Linux")) if mark in agent), "")
    browser = next((label for mark, label in (("Edg", "Edge"), ("SamsungBrowser", "Samsung Internet"), ("Line/", "LINE"), ("CriOS", "Chrome"),
                                              ("Firefox", "Firefox"), ("FxiOS", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari"))
                    if mark in agent), "")
    return "・".join(part for part in (browser, system) if part) or "不明的裝置"
