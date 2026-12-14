"""Tiger Cloud connections with safe, non-sensitive failures."""

import os
import re
import socket
import ssl
from urllib.parse import unquote, urlsplit

import pg8000.dbapi


class TigerDatabaseError(RuntimeError):
    pass


def _error_chain(error: Exception) -> list[Exception]:
    chain: list[Exception] = []
    current: Exception | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        chain.append(current)
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return chain


def _sqlstate(error: Exception) -> str:
    state = getattr(error, "sqlstate", "") or ""
    if not state and error.args and isinstance(error.args[0], dict):
        state = error.args[0].get("C", "")
    state = str(state)
    return state if re.fullmatch(r"[0-9A-Z]{5}", state) else ""


def safe_database_category(error: Exception) -> str:
    chain = _error_chain(error)
    names = " ".join(type(item).__name__.lower() for item in chain)
    messages = " ".join(str(item).lower() for item in chain)
    states = [_sqlstate(item) for item in chain]
    if any(state.startswith("28") for state in states) or any(
        marker in names + " " + messages
        for marker in ("authentication", "invalidpassword", "password authentication failed")
    ):
        return "authentication"
    if any(isinstance(item, socket.gaierror) for item in chain) or any(
        marker in messages
        for marker in ("could not translate host name", "name or service not known", "nodename nor servname")
    ):
        return "host"
    if any(isinstance(item, (TimeoutError, socket.timeout)) for item in chain) or "timeout" in messages:
        return "timeout"
    if any(isinstance(item, ssl.SSLError) for item in chain) or any(
        marker in messages for marker in ("ssl", "tls", "certificate verify failed")
    ):
        return "ssl"
    return "other"


def safe_database_diagnostic(error: Exception) -> str:
    chain = _error_chain(error)
    sqlstate = next((state for item in chain if (state := _sqlstate(item))), "unknown")
    return f"{safe_database_category(error)}, SQLSTATE {sqlstate}"


def connect_tiger(database_url: str | None = None):
    url = database_url or os.environ.get("TIGER_DATABASE_URL")
    if not url:
        raise TigerDatabaseError("TIGER_DATABASE_URL is required.")
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("postgres", "postgresql") or not parsed.hostname:
            raise ValueError("unsupported database URL")
        port = parsed.port or 5432
    except Exception:
        raise TigerDatabaseError("Tiger Cloud connection failed (url_scheme).") from None

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    try:
        return pg8000.dbapi.connect(
            user=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""),
            host=parsed.hostname,
            port=port,
            database=unquote(parsed.path.lstrip("/")),
            ssl_context=context,
            timeout=10,
        )
    except Exception as error:
        category = safe_database_category(error)
        raise TigerDatabaseError(f"Tiger Cloud connection failed ({category}).") from None
