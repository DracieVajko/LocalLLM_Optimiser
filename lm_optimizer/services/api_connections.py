"""Named model servers with an OpenAI-compatible API, online or on this computer.

An AI agent may add a connection, but it never handles its key and cannot allow
tests that cost money. Both are typed by the user in a terminal
(``agent providers set``). Security assumptions:

* A key belongs to one address. Changing the address forgets the key and the
  permission, so an agent cannot redirect a stored key to another server.
* A key is sent over https only, except to this computer.
* ``public`` is the only form that leaves this module for an agent or a log.
* A program that already runs as this user can read the key or change the
  settings. No application can prevent that; see ``secret_store``.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit

from lm_optimizer.services.secret_store import protect, reveal

SETTING = "api_connections"
DEFAULT_DAILY_LIMIT = 20
MAX_DAILY_LIMIT = 1000
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_LOCAL = {"127.0.0.1", "localhost", "::1"}


class ConnectionProblem(ValueError):
    """Something the user or the agent can correct; the text is safe to show."""


@dataclass
class ApiConnection:
    name: str
    base_url: str
    key: str = field(default="", repr=False)
    key_env: str = ""
    tests_allowed: bool = False
    daily_limit: int = DEFAULT_DAILY_LIMIT

    @property
    def local(self) -> bool:
        return (urlsplit(self.base_url).hostname or "") in _LOCAL

    def secret(self) -> str:
        return (os.environ.get(self.key_env, "") if self.key_env else "") or reveal(self.key)

    def may_test(self) -> bool:
        """A server on this computer costs nothing; others need the user's permission."""
        return self.local or self.tests_allowed

    def public(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "engine": f"api:{self.name}",
            "url": self.base_url,
            "on_this_computer": self.local,
            "key_set": bool(self.secret()),
            "tests_allowed": self.may_test(),
            "daily_limit": None if self.local else self.daily_limit,
        }


def clean_url(raw: str) -> str:
    address = raw.strip().rstrip("/")
    parts = urlsplit(address)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ConnectionProblem("The address must start with https:// (or http:// on this computer).")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConnectionProblem("Do not put a key, a password or parameters into the address.")
    if parts.scheme == "http" and parts.hostname not in _LOCAL:
        raise ConnectionProblem("Servers outside this computer need https://.")
    return address.removesuffix("/v1")


def _load() -> dict[str, ApiConnection]:
    from lm_optimizer.database.repositories import settings_repo

    try:
        rows = json.loads(settings_repo.get(SETTING, "") or "[]")
        return {row["name"]: ApiConnection(**row) for row in rows}
    except (TypeError, ValueError, KeyError):
        return {}


def _save(connections: dict[str, ApiConnection]) -> None:
    from lm_optimizer.database.repositories import settings_repo

    settings_repo.set(SETTING, json.dumps([asdict(item) for item in connections.values()]))


def list_all() -> list[ApiConnection]:
    return list(_load().values())


def get(name: str) -> ApiConnection:
    found = _load().get(name.strip().lower())
    if found is None:
        raise ConnectionProblem(f"There is no API connection named {name!r}.")
    return found


def add(name: str, base_url: str) -> ApiConnection:
    """Add a connection or change its address. Never touches another one."""
    name = name.strip().lower()
    if not _NAME.fullmatch(name):
        raise ConnectionProblem("Use a short name with a-z, 0-9, - and _.")
    url = clean_url(base_url)
    connections = _load()
    old = connections.get(name)
    if old is None or old.base_url != url:
        connections[name] = ApiConnection(name, url)
        _save(connections)
    return connections[name]


def authorize(
    name: str, *, key: str = "", key_env: str = "", tests_allowed: bool, daily_limit: int
) -> ApiConnection:
    """What only the user does: the key, and whether agents may spend money with it."""
    connections = _load()
    item = connections.get(name.strip().lower())
    if item is None:
        raise ConnectionProblem(f"There is no API connection named {name!r}.")
    if key_env and not _VARIABLE.fullmatch(key_env):
        raise ConnectionProblem("That is not the name of an environment variable.")
    if not 1 <= daily_limit <= MAX_DAILY_LIMIT:
        raise ConnectionProblem(f"The daily limit must be between 1 and {MAX_DAILY_LIMIT}.")
    if key or key_env:
        item.key, item.key_env = protect(key.strip()), key_env
    item.tests_allowed, item.daily_limit = tests_allowed, daily_limit
    _save(connections)
    return item


def remove(name: str) -> None:
    connections = _load()
    if connections.pop(name.strip().lower(), None) is None:
        raise ConnectionProblem(f"There is no API connection named {name!r}.")
    _save(connections)


def client(name: str) -> Any:
    from lm_optimizer.backends.openai_compat import OpenAICompatClient

    item = get(name)
    return OpenAICompatClient(engine="api", base_url=item.base_url, api_key=item.secret())
