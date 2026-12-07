"""Which API key goes to which model server -- one answer for the agent, the single-shot LLM backend and the run log.

The TU Chemnitz "kiste" server has its own token (KISTE_API_TOKEN); every other server (OpenAI, SAIA, ...) takes
OPENAI_API_KEY. A key must never be sent to a server it does not belong to, so the token is chosen by the *host* of the
configured base URL:

- kiste host            -> KISTE_API_TOKEN, else OPENAI_API_KEY (kiste may be configured with only that variable)
- any other host        -> OPENAI_API_KEY only; the kiste token is never sent there, even when it is the only key set
- no base URL (default) -> KISTE_API_TOKEN, else OPENAI_API_KEY (the order this project always had)

Only the key's value is returned, to be handed to the client; nothing here prints or stores it.
"""

from __future__ import annotations

import os
import urllib.parse

KISTE_DOMAIN = "tu-chemnitz.de"


def host_of(base_url: str | None) -> str:
    return (urllib.parse.urlsplit(base_url or "").hostname or "").lower()


def is_kiste(base_url: str | None) -> bool:
    host = host_of(base_url)
    return host == KISTE_DOMAIN or host.endswith("." + KISTE_DOMAIN)


def api_key_for(base_url: str | None, env=None) -> str:
    """The key for this server, or "" when none is configured for it."""
    env = os.environ if env is None else env
    openai_key = env.get("OPENAI_API_KEY") or ""
    kiste_key = env.get("KISTE_API_TOKEN") or ""
    if host_of(base_url) and not is_kiste(base_url):
        return openai_key
    return kiste_key or openai_key
