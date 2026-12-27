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
_MAX_DEPTH = 32
_DEEP_PLACEHOLDER = "<redacted: depth limit>"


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
    """Indica se l'URL contiene parametri di firma/credenziale nella query.

    Scelta prudente: considera sensibili anche ``key``/``token``/``expires``;
    per URL pubblici con questi parametri il fallback TLS insicuro è disattivato.
    """
    return redact_url(url) != url


def _sanitize_part(
    value: Any,
    memo: dict[int, Any],
    depth: int = 0,
) -> Any:
    if isinstance(value, BaseException):
        return redact_exception(value, memo, depth)
    if isinstance(value, str):
        return redact_urls(value)
    if depth >= _MAX_DEPTH:
        return _DEEP_PLACEHOLDER
    next_depth = depth + 1
    obj_id = id(value)
    if isinstance(value, list):
        if obj_id in memo:
            return memo[obj_id]
        result_list: list[Any] = []
        memo[obj_id] = result_list
        result_list.extend(_sanitize_part(item, memo, next_depth) for item in value)
        return result_list
    if isinstance(value, dict):
        if obj_id in memo:
            return memo[obj_id]
        result_dict: dict[Any, Any] = {}
        memo[obj_id] = result_dict
        for key, item in value.items():
            result_dict[_sanitize_part(key, memo, next_depth)] = _sanitize_part(
                item, memo, next_depth
            )
        return result_dict
    if isinstance(value, tuple):
        if obj_id in memo:
            return memo[obj_id]
        temp: list[Any] = []
        memo[obj_id] = temp
        temp.extend(_sanitize_part(item, memo, next_depth) for item in value)
        result_tuple = tuple(temp)
        memo[obj_id] = result_tuple
        return result_tuple
    return value


def _redact_notes(exc: BaseException, memo: dict[int, Any], depth: int = 0) -> list[str] | None:
    notes = getattr(exc, "__notes__", None)
    if isinstance(notes, str):
        notes = [notes]
    if not isinstance(notes, (list, tuple)):
        return None
    sanitized = _sanitize_part(list(notes), memo, depth)
    if isinstance(sanitized, list):
        return [str(note) for note in sanitized]
    return None


def _copy_sanitized_links(
    source: BaseException,
    target: BaseException,
    memo: dict[int, Any],
    depth: int,
) -> None:
    """Copia ``__cause__``/``__context__`` sanitizzando la catena."""
    for attr in ("__cause__", "__context__"):
        child = getattr(source, attr, None)
        if isinstance(child, BaseException):
            sanitized_child = _sanitize_part(child, memo, depth + 1)
            try:
                setattr(target, attr, sanitized_child)
            except Exception:
                pass
    try:
        target.__suppress_context__ = source.__suppress_context__
    except Exception:
        pass


def _sanitize_oserror_attrs(exc: BaseException) -> None:
    """Redige gli attributi testuali di ``OSError`` non derivati da ``args``.

    ``OSError`` conserva ``filename``/``filename2``/``strerror`` separati:
    modificare solo ``args`` lascia la firma in ``str(exc)`` e nel traceback.
    """
    for attr in ("filename", "filename2", "strerror"):
        value = getattr(exc, attr, None)
        if isinstance(value, str):
            safe_value = redact_urls(value)
            if safe_value != value:
                try:
                    setattr(exc, attr, safe_value)
                except Exception:
                    pass


def _replace_reference(value: Any, old: BaseException, new: BaseException, seen: set[int]) -> Any:
    """Sostituisce i riferimenti a ``old`` con ``new`` in eccezioni e contenitori.

    Serve dopo la ricreazione di un ``ExceptionGroup``: un figlio può avere
    ``__cause__``/``__context__`` verso il gruppo padre originale, ancora non
    sanitizzato. La sostituzione avviene in place su eccezioni/liste/dict e
    ricostruisce le tuple, con protezione dai cicli.
    """
    if value is old:
        return new
    if isinstance(value, BaseException):
        oid = id(value)
        if oid in seen:
            return value
        seen.add(oid)
        if value.args:
            replaced_args = tuple(_replace_reference(arg, old, new, seen) for arg in value.args)
            if any(
                new_arg is not old_arg
                for new_arg, old_arg in zip(replaced_args, value.args, strict=True)
            ):
                try:
                    value.args = replaced_args
                except Exception:
                    pass
        notes = getattr(value, "__notes__", None)
        if isinstance(notes, (list, tuple)):
            replaced_notes = [_replace_reference(note, old, new, seen) for note in notes]
            if any(
                new_note is not old_note
                for new_note, old_note in zip(replaced_notes, notes, strict=True)
            ):
                try:
                    value.__notes__ = replaced_notes
                except Exception:
                    pass
        for attr in ("__cause__", "__context__"):
            child = getattr(value, attr, None)
            if child is old:
                try:
                    setattr(value, attr, new)
                except Exception:
                    pass
            elif isinstance(child, BaseException):
                _replace_reference(child, old, new, seen)
        return value
    if isinstance(value, (list, dict, tuple)):
        oid = id(value)
        if oid in seen:
            return value
        seen.add(oid)
        if isinstance(value, list):
            for index, item in enumerate(value):
                if item is old:
                    value[index] = new
                else:
                    value[index] = _replace_reference(item, old, new, seen)
            return value
        if isinstance(value, dict):
            for key, item in list(value.items()):
                new_key = new if key is old else _replace_reference(key, old, new, seen)
                new_item = new if item is old else _replace_reference(item, old, new, seen)
                if new_key is not key or new_item is not item:
                    del value[key]
                    value[new_key] = new_item
            return value
        items = [new if item is old else _replace_reference(item, old, new, seen) for item in value]
        return tuple(items)
    return value


def redact_exception[E: BaseException](
    exc: E,
    _memo: dict[int, Any] | None = None,
    _depth: int = 0,
) -> E:
    """Ritorna un'eccezione con URL firmati rimossi da messaggio e catena.

    Pulisce ricorsivamente ``args``, ``__cause__``, ``__context__``, ``__notes__``
    e i contenitori annidati (con gestione cicli e limite di profondità), così
    anche ``repr`` e ``traceback.format_exception`` non espongono la firma.
    Se il messaggio non contiene URL sensibili ritorna lo stesso oggetto.
    """
    if _depth > _MAX_DEPTH:
        return cast(E, RuntimeError(_DEEP_PLACEHOLDER))
    memo: dict[int, Any] = {} if _memo is None else _memo
    if id(exc) in memo and isinstance(memo[id(exc)], BaseException):
        return cast(E, memo[id(exc)])
    memo[id(exc)] = exc

    if isinstance(exc, BaseExceptionGroup):
        children = [_sanitize_part(child, memo, _depth + 1) for child in exc.exceptions]
        message = redact_urls(exc.message)
        changed = message != exc.message or any(
            new is not old for new, old in zip(children, exc.exceptions, strict=True)
        )
        if changed:
            try:
                group = type(exc)(message, children)
                memo[id(exc)] = group
                seen: set[int] = set()
                for child in children:
                    _replace_reference(child, exc, group, seen)
                sanitized_notes = _redact_notes(exc, memo, _depth + 1)
                if sanitized_notes:
                    group.__notes__ = sanitized_notes
                _copy_sanitized_links(exc, group, memo, _depth)
                return cast(E, group)
            except Exception:
                pass

    new_args = tuple(_sanitize_part(arg, memo, _depth + 1) for arg in exc.args)
    try:
        exc.args = new_args
    except Exception:
        pass
    _sanitize_oserror_attrs(exc)

    notes = _redact_notes(exc, memo, _depth + 1)
    if notes is not None:
        try:
            exc.__notes__ = notes
        except Exception:
            pass

    for attr in ("__cause__", "__context__"):
        child = getattr(exc, attr, None)
        if isinstance(child, BaseException):
            sanitized_child = _sanitize_part(child, memo, _depth + 1)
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
            for attr in ("__cause__", "__context__"):
                child = getattr(exc, attr, None)
                if isinstance(child, BaseException):
                    setattr(candidate, attr, child)
            try:
                candidate.__suppress_context__ = exc.__suppress_context__
            except Exception:
                pass
            if notes:
                candidate.__notes__ = list(notes)
            memo[id(exc)] = candidate
            return cast(E, candidate)
        except Exception:
            wrapped = RuntimeError(safe)
            for attr in ("__cause__", "__context__"):
                child = getattr(exc, attr, None)
                if isinstance(child, BaseException):
                    setattr(wrapped, attr, child)
            try:
                wrapped.__suppress_context__ = exc.__suppress_context__
            except Exception:
                pass
            if notes:
                wrapped.__notes__ = list(notes)
            memo[id(exc)] = wrapped
            return cast(E, wrapped)
    return exc
