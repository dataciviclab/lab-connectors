"""Redazione di URL firmati da log, errori e messaggi.

Gli URL firmati GCS/S3 portano la firma nella query string (``X-Goog-*``,
``X-Amz-*``, ``Signature``, ...). Non devono comparire in log, errori o
telemetria: questo modulo li pulisce in modo idempotente.
"""

from __future__ import annotations

import re
import traceback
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
# Firma dentro un URL codificato con % nel parametro di un altro URL (es. la pagina
# di blocco di un proxy: ``?continue=https%3A%2F%2F...%3FX-Goog-Signature%3D...``).
# ``lvl`` è il livello di codifica (``%3F``, ``%253F``, ...): i separatori
# devono avere lo stesso, e il valore finisce lì oppure dove finisce il parametro
# esterno. Qui restano fuori ``key``, ``token``, ``auth`` ed ``expires``: dentro
# un testo codificato sono anche nomi comuni (es. ``?key`` in una query SPARQL).
_NESTED_PARAM = (
    r"(?:x-(?:goog|amz|ms)-[a-z0-9-]+|signature|sig|googleaccessid|access_token|api_?key)"
    r"(?:=|%(?P=lvl)3D)(?:(?!%(?P=lvl)2[36]|%26)[^\s'\"<>&#])*"
)
_NESTED_SIGNATURE_RE = re.compile(
    rf"(?P<sep>%(?P<lvl>(?:25)*)(?:3F|26)){_NESTED_PARAM}"
    rf"(?:%(?P=lvl)26{_NESTED_PARAM})*(?P<tail>%(?P=lvl)26)?",
    re.IGNORECASE,
)
_MAX_DEPTH = 32
_DEEP_PLACEHOLDER = "<redacted: depth limit>"
_GENERIC_REDACTED_MESSAGE = "errore redatto: dettagli non disponibili"
_SUPPRESS_CONTEXT_DESCRIPTOR: Any = BaseException.__dict__["__suppress_context__"]


def _set_suppress_context(exc: BaseException) -> None:
    """Imposta il campo C ``suppress_context`` (Python 3.12 legge quello, non la property)."""
    try:
        _SUPPRESS_CONTEXT_DESCRIPTOR.__set__(exc, True)
    except Exception:
        pass


class _RedactedRuntimeError(RuntimeError):
    """RuntimeError redatto che ignora il contesto implicito."""

    @property
    def __context__(self) -> None:
        return None

    @__context__.setter
    def __context__(self, value: Any) -> None:
        return None

    @property
    def __suppress_context__(self) -> bool:
        return True

    @__suppress_context__.setter
    def __suppress_context__(self, value: Any) -> None:
        return None


class _RedactedExceptionGroup(ExceptionGroup):
    """ExceptionGroup redatto che ignora il contesto implicito."""

    @property
    def __context__(self) -> None:
        return None

    @__context__.setter
    def __context__(self, value: Any) -> None:
        return None

    @property
    def __suppress_context__(self) -> bool:
        return True

    @__suppress_context__.setter
    def __suppress_context__(self, value: Any) -> None:
        return None


class _RedactedBaseExceptionGroup(BaseExceptionGroup):
    """BaseExceptionGroup redatto che ignora il contesto implicito."""

    @property
    def __context__(self) -> None:
        return None

    @__context__.setter
    def __context__(self, value: Any) -> None:
        return None

    @property
    def __suppress_context__(self) -> bool:
        return True

    @__suppress_context__.setter
    def __suppress_context__(self, value: Any) -> None:
        return None


class _RedactedError(_RedactedRuntimeError):
    """Fallback fail-closed: non espone mai cause/contesto originali."""

    @property
    def __cause__(self) -> None:
        return None

    @__cause__.setter
    def __cause__(self, value: Any) -> None:
        return None


def _redact_nested(text: str) -> str:
    """Rimuove le firme dagli URL codificati con ``%``, a qualunque livello."""
    return _NESTED_SIGNATURE_RE.sub(lambda m: m["sep"] if m["tail"] else "", text)


def redact_url(url: str) -> str:
    """Rimuove i parametri di firma/credenziale dalla query di un URL.

    Vale anche per un URL firmato codificato dentro un parametro. Gli altri
    parametri non sensibili restano invariati. Se non c'è nulla da rimuovere,
    l'URL torna identico (idempotente).
    """
    url = _redact_nested(url)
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
    """Applica ``redact_url`` a tutti gli URL http(s) o relativi con query in ``text``.

    Copre anche un URL firmato interamente codificato, senza un ``?`` in chiaro.
    """
    return _URL_RE.sub(lambda match: redact_url(match.group(0)), _redact_nested(text))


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


def _sanitize_exception_attrs(exc: BaseException) -> None:
    """Redige attributi testuali che non passano da ``args``.

    Copre ``OSError`` (``filename``/``filename2``/``strerror``) e ``SyntaxError``
    (``filename``/``text``/``msg``), oltre agli attributi in ``__dict__`` usati
    da ``__str__`` personalizzati (es. un campo ``raw``).
    """
    for attr in ("filename", "filename2", "strerror", "text", "msg"):
        value = getattr(exc, attr, None)
        if isinstance(value, str):
            safe_value = redact_urls(value)
            if safe_value != value:
                try:
                    setattr(exc, attr, safe_value)
                except Exception:
                    pass
    attrs = getattr(exc, "__dict__", None)
    if not isinstance(attrs, dict):
        return
    memo: dict[int, Any] = {id(exc): exc}
    for key, value in list(attrs.items()):
        if key == "__notes__":
            continue
        try:
            safe_value = _sanitize_part(value, memo, 1)
            if safe_value is not value:
                attrs[key] = safe_value
        except Exception:
            try:
                attrs[key] = _DEEP_PLACEHOLDER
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


def _redact_exception_inner[E: BaseException](
    exc: E,
    _memo: dict[int, Any] | None = None,
    _depth: int = 0,
) -> E:
    """Sanitizzazione ricorsiva; il controllo fail-closed è in ``redact_exception``."""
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
                group_cls = (
                    _RedactedExceptionGroup
                    if isinstance(exc, ExceptionGroup)
                    else _RedactedBaseExceptionGroup
                )
                group = group_cls(message, children)
                memo[id(exc)] = group
                seen: set[int] = set()
                for child in children:
                    _replace_reference(child, exc, group, seen)
                sanitized_notes = _redact_notes(exc, memo, _depth + 1)
                if sanitized_notes:
                    group.__notes__ = sanitized_notes
                _copy_sanitized_links(exc, group, memo, _depth)
                _sanitize_exception_attrs(exc)
                return cast(E, group)
            except Exception:
                pass

    new_args = tuple(_sanitize_part(arg, memo, _depth + 1) for arg in exc.args)
    try:
        exc.args = new_args
    except Exception:
        pass
    _sanitize_exception_attrs(exc)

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
        wrapped = _RedactedRuntimeError(safe)
        child = getattr(exc, "__cause__", None)
        if isinstance(child, BaseException):
            try:
                wrapped.__cause__ = child
            except Exception:
                pass
        if notes:
            wrapped.__notes__ = list(notes)
        memo[id(exc)] = wrapped
        return cast(E, wrapped)
    return exc


def _collect_exception_text(value: Any, seen: set[int], depth: int = 0) -> str:
    """Testo raggiungibile da un'eccezione (msg, repr, catena, args, attributi)."""
    if depth > _MAX_DEPTH:
        return _DEEP_PLACEHOLDER
    if isinstance(value, BaseException):
        oid = id(value)
        if oid in seen:
            return "<exception cycle>"
        seen.add(oid)
        chunks = [str(value), repr(value)]
        for attr in ("__cause__", "__context__"):
            child = getattr(value, attr, None)
            if isinstance(child, BaseException):
                chunks.append(_collect_exception_text(child, seen, depth + 1))
        chunks.append(_collect_exception_text(value.args, seen, depth + 1))
        notes = getattr(value, "__notes__", None)
        if notes is not None:
            chunks.append(_collect_exception_text(notes, seen, depth + 1))
        attrs = getattr(value, "__dict__", None)
        if isinstance(attrs, dict):
            for key, item in attrs.items():
                if key == "__notes__":
                    continue
                chunks.append(_collect_exception_text(item, seen, depth + 1))
        return "\n".join(chunks)
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    if isinstance(value, dict):
        oid = id(value)
        if oid in seen:
            return ""
        seen.add(oid)
        return "\n".join(
            _collect_exception_text(k, seen, depth + 1)
            + "\n"
            + _collect_exception_text(v, seen, depth + 1)
            for k, v in value.items()
        )
    if isinstance(value, (list, tuple, set, frozenset)):
        oid = id(value)
        if oid in seen:
            return ""
        seen.add(oid)
        return "\n".join(_collect_exception_text(item, seen, depth + 1) for item in value)
    if isinstance(value, (int, float, bool)) or value is None:
        return str(value)
    return ""


def _verify_redaction[E: BaseException](result: E) -> E:
    """Controllo finale fail-closed: traceback/repr/attributi non devono contenere firme."""
    try:
        tb_text = "".join(traceback.format_exception(result))
        combined = _collect_exception_text(result, set())
        safe_tb = redact_urls(tb_text)
        safe_combined = redact_urls(combined)
    except Exception:
        return cast(E, _RedactedError(_GENERIC_REDACTED_MESSAGE))
    if safe_tb != tb_text or safe_combined != combined:
        message = safe_tb if safe_tb != tb_text else safe_combined
        return cast(E, _RedactedError(message))
    return result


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

    Sulla chiamata esterna (``_memo is None``) esegue un controllo finale
    fail-closed: se traceback, ``str``, ``repr`` o attributi raggiungibili
    espongono ancora una firma, o se la formattazione fallisce, restituisce un
    ``RuntimeError`` con testo redatto/generico che non espone cause o contesto
    originali.

    Limite noto: attributi di oggetti terzi annidati in un'eccezione (es.
    ``requests.Request.url`` o ``urllib`` ``.url``) non vengono ispezionati;
    non compaiono nel traceback e non vanno stampati dai consumer.
    """
    if _memo is not None or _depth != 0:
        return _redact_exception_inner(exc, _memo, _depth)
    try:
        result = _verify_redaction(_redact_exception_inner(exc, None, 0))
    except Exception:
        result = cast(E, _RedactedError(_GENERIC_REDACTED_MESSAGE))
    if result is not exc:
        _set_suppress_context(result)
    return result
