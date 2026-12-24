"""Redazione di URL firmati da log, errori e messaggi.

Gli URL firmati GCS/S3 portano la firma nella query string (``X-Goog-*``,
``X-Amz-*``, ``Signature``, ...). Non devono comparire in log, errori o
telemetria: questo modulo li pulisce in modo idempotente.
"""

from __future__ import annotations

import re
from typing import Any, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_SENSITIVE_PREFIXES = ("x-goog-", "x-amz-", "x-ms-")
_SENSITIVE_KEYS = {
    "signature",
    "sig",
    "googleaccessid",
    "expires",
    "token",
    "access_token",
    "auth",
    "key",
    "api_key",
    "apikey",
}
_URL_RE = re.compile(r"https?://[^\s'\"<>]+|[A-Za-z0-9._~%/:-]+\?[^\s'\"<>]+")


def redact_url(url: str) -> str:
    """Rimuove i parametri di firma/credenziale dalla query di un URL.

    Gli altri parametri non sensibili restano invariati. Se non c'è nulla da
    rimuovere, l'URL torna identico (idempotente).
    """
    try:
        parts = urlsplit(url)
        if not parts.query:
            return url
        pairs = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return url
    kept: list[tuple[str, str]] = []
    redacted = False
    for key, value in pairs:
        low = key.lower()
        if low.startswith(_SENSITIVE_PREFIXES) or low in _SENSITIVE_KEYS:
            redacted = True
            continue
        kept.append((key, value))
    if not redacted:
        return url
    query = urlencode(kept, doseq=True)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def redact_urls(text: str) -> str:
    """Applica ``redact_url`` a tutti gli URL http(s) o relativi con query in ``text``."""
    return _URL_RE.sub(lambda match: redact_url(match.group(0)), text)


def is_signed_url(url: str) -> bool:
    """Indica se l'URL contiene parametri di firma/credenziale nella query."""
    return redact_url(url) != url


def _sanitize_part(value: Any, memo: dict[int, BaseException]) -> Any:
    if isinstance(value, BaseException):
        return redact_exception(value, memo)
    if isinstance(value, str):
        return redact_urls(value)
    if isinstance(value, tuple):
        return tuple(_sanitize_part(v, memo) for v in value)
    if isinstance(value, list):
        return [_sanitize_part(v, memo) for v in value]
    if isinstance(value, dict):
        return {k: _sanitize_part(v, memo) for k, v in value.items()}
    return value


def redact_exception[E: BaseException](
    exc: E,
    _memo: dict[int, BaseException] | None = None,
) -> E:
    """Ritorna un'eccezione con URL firmati rimossi da messaggio e catena.

    Pulisce ricorsivamente ``args``, ``__cause__`` e ``__context__`` (gestendo
    cicli), così anche ``repr`` e ``traceback.format_exception`` non espongono
    la firma. Se il messaggio non contiene URL sensibili ritorna lo stesso
    oggetto.
    """
    memo = {} if _memo is None else _memo
    if id(exc) in memo:
        return cast(E, memo[id(exc)])
    memo[id(exc)] = exc

    new_args = tuple(_sanitize_part(arg, memo) for arg in exc.args)
    if new_args != exc.args:
        try:
            exc.args = new_args
        except Exception:
            pass

    for attr in ("__cause__", "__context__"):
        child = getattr(exc, attr, None)
        if isinstance(child, BaseException):
            sanitized_child = _sanitize_part(child, memo)
            if sanitized_child is not child:
                try:
                    setattr(exc, attr, sanitized_child)
                except Exception:
                    pass

    raw = str(exc)
    safe = redact_urls(raw)
    if safe != raw:
        try:
            candidate = type(exc)(safe)
            candidate.__cause__ = exc.__cause__
            candidate.__context__ = exc.__context__
            memo[id(exc)] = candidate
            return cast(E, candidate)
        except Exception:
            wrapped = RuntimeError(safe)
            memo[id(exc)] = wrapped
            return cast(E, wrapped)
    return exc
