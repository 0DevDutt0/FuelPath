"""One shared ``requests`` session (connection pooling, generic User-Agent)."""

from __future__ import annotations

import threading

import requests
from django.conf import settings

_lock = threading.Lock()
_session: requests.Session | None = None


def get_session() -> requests.Session:
    global _session
    if _session is None:
        with _lock:
            if _session is None:
                session = requests.Session()
                session.headers.update({"User-Agent": settings.HTTP_USER_AGENT, "Accept": "application/json"})
                _session = session
    return _session
