"""Redazione di URL firmati da log, errori e messaggi.

Gli URL firmati GCS/S3 portano la firma nella query string (``X-Goog-*``,
``X-Amz-*``, ``Signature``, ...). Non devono comparire in log, errori o
telemetria: questo modulo li pulisce in modo idempotente.
"""

from __future__ import annotations

import re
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
    """Applica ``redact_url`` a tutti gli URL http(s) presenti in ``text``."""
    return _URL_RE.sub(lambda match: redact_url(match.group(0)), text)


def redact_exception(exc: Exception) -> Exception:
    """Ritorna un'eccezione con gli URL firmati rimossi dal messaggio.

    Se il messaggio non contiene URL sensibili ritorna lo stesso oggetto.
    Prova a preservare il tipo originale; in caso contrario usa
    ``RuntimeError`` con il messaggio redatto.
    """
    raw = str(exc)
    safe = redact_urls(raw)
    if safe == raw:
        return exc
    try:
        candidate = type(exc)(safe)
        if str(candidate) == safe:
            return candidate
    except Exception:
        pass
    try:
        exc.args = (safe,)
        if str(exc) == safe:
            return exc
    except Exception:
        pass
    return RuntimeError(safe)
