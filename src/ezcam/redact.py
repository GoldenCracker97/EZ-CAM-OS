"""Takes passwords and keys out of logs before the page shows them or a log file is saved.

Nothing on the box should write one into its log. This is the net below that: a program that
fails prints the address it was given, and that may hold a password.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Iterator
from urllib.parse import quote

from .config import Config

SECRET_FIELDS = ("wifi_password", "stream_password", "web_password", "setup_hotspot_password", "ssh_password",
                 "twitch_stream_key", "twitch_client_secret", "streamlabs_token")
HIDDEN = "***"
# user:password@ in an address, the SRT passphrase, and Twitch keys: older ones too, not only today's.
_PATTERNS = [(re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]*:)[^\s@/]+(?=@)"), r"\1" + HIDDEN),
             (re.compile(r"(passphrase=)[^&\s\"']+"), r"\1" + HIDDEN),
             (re.compile(r"\blive_\d+_\w+"), HIDDEN)]


def redactor(cfg: Config, *more: str | None):
    """A function that hides this box's secrets, and anything that looks like one, in a text."""
    known = {f.name for f in dataclasses.fields(cfg)}
    values = {str(getattr(cfg, k) or "") for k in SECRET_FIELDS if k in known} | {m or "" for m in more}
    values = {v for v in values if len(v) >= 6}               # shorter ones would blot out ordinary words
    values |= {quote(v, safe="") for v in values}
    exact = re.compile("|".join(re.escape(v) for v in sorted(values, key=len, reverse=True))) if values else None

    def hide(text: str) -> str:
        if exact:
            text = exact.sub(HIDDEN, text)
        for pattern, to in _PATTERNS:
            text = pattern.sub(to, text)
        return text
    return hide


def redact_chunks(chunks: Iterable[bytes], hide) -> Iterator[bytes]:
    """The same for a stream of pieces: whole lines at a time, so a secret can't slip through a seam."""
    rest = b""
    for chunk in chunks:
        lines, sep, rest = (rest + chunk).rpartition(b"\n")
        if sep:
            yield (hide(lines.decode("utf-8", "replace")) + "\n").encode()
    if rest:
        yield hide(rest.decode("utf-8", "replace")).encode()
