"""HTTP probe utilities: reachability, headers, content sniffing.

Centralizzato in lab-connectors per evitare duplicazione con toolkit/scout/http.py.
Tutte le funzioni usano HttpClient (con retry, proxy, fallback) invece di loop custom.
"""

from __future__ import annotations

from typing import Any

import requests

from lab_connectors.http.client import HttpClient
from lab_connectors.http.redact import redact_exception, redact_urls
from lab_connectors.http.types import CircuitOpenError, HttpFallbackError

PROBE_TIMEOUT = 30
"""Timeout di default per probe leggeri (HEAD/GET Range)."""


def classify_probe_error(exc: BaseException | None) -> str:
    """Causa leggibile di un errore di probe (rete vs fonte).

    Valori: ``timeout``, ``tls``, ``dns``, ``connection``, ``circuit_open``,
    ``other``, ``unknown`` (quando ``exc`` è ``None``). Serve ai consumer per
    non confondere un errore di rete con una fonte irraggiungibile o un 404.
    """
    if exc is None:
        return "unknown"
    if isinstance(exc, CircuitOpenError):
        return "circuit_open"
    if isinstance(exc, HttpFallbackError):
        errors = (exc.primary_error, exc.fallback_error)
        if any(isinstance(e, requests.exceptions.SSLError) for e in errors):
            return "tls"
        return classify_probe_error(exc.fallback_error)
    if isinstance(exc, requests.exceptions.Timeout):
        return "timeout"
    if isinstance(exc, requests.exceptions.SSLError):
        return "tls"
    if isinstance(exc, requests.exceptions.ConnectionError):
        text = str(exc).lower()
        if any(
            marker in text
            for marker in (
                "nameresolution",
                "name or service not known",
                "nodename nor servname",
                "temporary failure in name resolution",
            )
        ):
            return "dns"
        return "connection"
    return "other"


def _header(headers: Any, name: str) -> str | None:
    """Header case-insensitive (requests usa CaseInsensitiveDict, i test dict).

    Valore vuoto/assente → ``None``: un ETag ``""`` non è un validatore.
    """
    if headers is None:
        return None
    value = headers.get(name)
    if value is None:
        lowered = name.lower()
        for key, candidate in headers.items():
            if str(key).lower() == lowered:
                value = candidate
                break
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def probe_url_headers(
    url: str,
    *,
    timeout: int = PROBE_TIMEOUT,
    user_agent: str = "dataciviclab-probe/1.0",
    client: HttpClient | None = None,
) -> dict[str, Any]:
    """HEAD + GET Range fallback. Ritorna header info + reachability.

    Usa HttpClient con un solo livello di retry (quello di HttpClient,
    non un loop aggiuntivo). La HEAD è considerata autorevole solo su
    2xx/3xx: un 401/403/404/405 non dice che la fonte è irraggiungibile
    (molti portali PA non implementano HEAD), quindi si ripiega su
    GET con Range: bytes=0-0 (streaming, non scarica l'intero file).
    Un 416 sul Range viene restituito così com'è: il probe non scarica il
    file intero (il fetch vero, se serve, lo fa ``fetch_content``).

    Args:
        url: URL da probe.
        timeout: Timeout HTTP per il client.
        user_agent: User-Agent.
        client: HttpClient opzionale. Se fornito, lo usa invece di crearne uno.

    Returns:
        dict con chiavi: requested_url, final_url, status_code, content_type,
        content_disposition, content_length, etag, last_modified, method.

        ``etag`` e ``last_modified`` sono i validatori HTTP della fonte
        (``None`` se il server non li espone): servono ai consumer che
        decidono se il contenuto è cambiato senza scaricarlo.

    Raises:
        RuntimeError: se HEAD + GET Range falliscono tutti; l'eccezione
            originale resta in ``__cause__`` (per ``classify_probe_error``).

    """
    client = client or HttpClient(timeout=timeout, user_agent=user_agent, max_retries=2)

    def _build(
        *,
        status_code: int,
        content_type: str | None,
        content_disposition: str | None,
        content_length: int | None = None,
        final_url: str,
        method: str,
        headers: Any = None,
    ) -> dict[str, Any]:
        return {
            "requested_url": url,
            "final_url": final_url,
            "status_code": status_code,
            "content_type": content_type,
            "content_disposition": content_disposition,
            "content_length": content_length,
            # Validatori HTTP: la probe è l'unico punto che vede gli header
            # della fonte prima del download.
            "etag": _header(headers, "ETag"),
            "last_modified": _header(headers, "Last-Modified"),
            "method": method,
        }

    def _from_response(resp: Any, method: str) -> dict[str, Any]:
        if resp.status_code == 206:
            cr = _header(resp.headers, "Content-Range") or ""
            tail = cr.split("/")[-1].strip() if "/" in cr else ""
            file_size = int(tail) if tail.isdigit() else None
        else:
            ct_len = _header(resp.headers, "Content-Length")
            file_size = int(ct_len) if ct_len and ct_len.isdigit() else None
        return _build(
            status_code=resp.status_code,
            content_type=_header(resp.headers, "Content-Type"),
            content_disposition=_header(resp.headers, "Content-Disposition"),
            content_length=file_size,
            final_url=resp.url,
            method=method,
            headers=resp.headers,
        )

    # Tentativo HEAD: autorevole solo se la fonte risponde 2xx/3xx.
    head_result = client.head(url)
    if (
        head_result.is_ok
        and head_result.response is not None
        and head_result.response.status_code < 400
    ):
        return _from_response(head_result.response, "head")

    # HEAD non conclusiva → GET con Range: bytes=0-0 (stream=True)
    range_result = client.get(url, headers={"Range": "bytes=0-0"}, stream=True)
    if range_result.is_ok and range_result.response is not None:
        resp = range_result.response
        try:
            # 416 (endpoint che rifiuta Range) non è un errore del probe:
            # si restituisce lo status, senza scaricare il file intero.
            return _from_response(resp, "get_range")
        finally:
            getattr(resp, "close", lambda: None)()

    # HTTP → HTTPS fallback (per URL senz'ansa che puntano a server HTTPS)
    if url.startswith("http://"):
        https_url = "https://" + url[7:]
        fb_client = HttpClient(timeout=timeout, user_agent=user_agent, max_retries=2)
        return probe_url_headers(
            https_url, timeout=timeout, user_agent=user_agent, client=fb_client
        )

    cause = range_result.err or head_result.err
    if cause is not None:
        raise RuntimeError(redact_urls(f"HEAD failed for {url}")) from redact_exception(cause)
    raise RuntimeError(redact_urls(f"HEAD failed for {url}"))
