"""Test redazione URL firmati e gestione errori espliciti (403 vs 404)."""

from __future__ import annotations

import logging

import pytest
import requests

from lab_connectors.http import HttpClient, download, redact_exception, redact_url, redact_urls
from lab_connectors.http.probe import probe_url_headers
from lab_connectors.http.types import HttpFallbackError, HttpResult

pytestmark = [pytest.mark.contract, pytest.mark.policy]

SIGNED = (
    "https://storage.googleapis.com/bucket/file.parquet"
    "?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Credential=sa%40proj.iam"
    "&X-Goog-Date=20261224T100000Z&X-Goog-Expires=600"
    "&X-Goog-SignedHeaders=host&X-Goog-Signature=supersecret"
)


def test_redact_url_rimuove_tutta_la_firma_gcs() -> None:
    red = redact_url(SIGNED)
    assert red == "https://storage.googleapis.com/bucket/file.parquet"
    assert "X-Goog" not in red and "supersecret" not in red
    assert redact_url(red) == red  # idempotente


def test_redact_url_preserva_parametri_non_sensibili_e_v2() -> None:
    assert redact_url("https://example.test/a?x=1") == "https://example.test/a?x=1"
    v2 = (
        "https://storage.googleapis.com/b/f.parquet"
        "?GoogleAccessId=sa%40proj.iam&Expires=123&Signature=abc&foo=bar"
    )
    red = redact_url(v2)
    assert red == "https://storage.googleapis.com/b/f.parquet?foo=bar"
    assert "abc" not in red and "GoogleAccessId" not in red


def test_redact_urls_nel_testo() -> None:
    text = (
        f"errore su {SIGNED} (riprova); "
        "Max retries exceeded with url: /b?X-Goog-Signature=RELATIVESECRET"
    )
    red = redact_urls(text)
    assert "supersecret" not in red
    assert "RELATIVESECRET" not in red
    assert "X-Goog-Signature" not in red
    assert "https://storage.googleapis.com/bucket/file.parquet" in red
    assert "/b " in red or red.rstrip().endswith("/b")


def test_requests_connection_error_forma_reale_redatta() -> None:
    exc = requests.exceptions.ConnectionError(
        "HTTPConnectionPool(host='127.0.0.1', port=9): Max retries exceeded "
        "with url: /b?X-Goog-Signature=RELATIVESECRET (Caused by "
        "NewConnectionError('Connection refused'))"
    )
    assert "RELATIVESECRET" not in redact_urls(str(exc))
    sanitized = redact_exception(exc)
    assert "RELATIVESECRET" not in str(sanitized)
    result = HttpResult(response=None, err=exc)
    assert "RELATIVESECRET" not in str(result.err)


def test_download_error_requests_reale_non_espone_firma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    leak = requests.exceptions.ConnectionError(
        "Max retries exceeded with url: /b?X-Goog-Signature=RELATIVESECRET"
    )

    def fake_get(self, url, **kw):
        return HttpResult(response=None, err=leak)

    monkeypatch.setattr("lab_connectors.http.client.HttpClient.get", fake_get)
    with pytest.raises(RuntimeError) as ctx:
        download("http://127.0.0.1:9/b?X-Goog-Signature=RELATIVESECRET", timeout=1)
    assert "RELATIVESECRET" not in str(ctx.value)


def test_log_fallback_non_espone_firma_relativa(caplog: pytest.LogCaptureFixture) -> None:
    client = HttpClient(timeout=1, max_retries=1)
    err = requests.exceptions.ConnectionError(
        "Max retries exceeded with url: /b?X-Goog-Signature=RELATIVESECRET"
    )

    class FakeSession:
        def get(self, *_a, **_k):
            raise err

        def head(self, *_a, **_k):
            raise err

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(client, "_fallback_session", lambda: FakeSession())
    monkeypatch.setattr(
        client,
        "_run_fallback_chain",
        lambda *a, **k: HttpResult(response=None, err=Exception("stop")),
    )
    try:
        with caplog.at_level(logging.WARNING, logger="lab_connectors.http"):
            client._get_ssl_fallback(
                "https://storage.googleapis.com/b?X-Goog-Signature=RELATIVESECRET",
                requests.exceptions.SSLError("ssl"),
                {},
            )
    finally:
        monkeypatch.undo()
    assert "RELATIVESECRET" not in caplog.text


def test_http_result_redige_err() -> None:
    result = HttpResult(response=None, err=ConnectionError(f"boom {SIGNED}"))
    assert "supersecret" not in str(result.err)
    assert "X-Goog" not in str(result.err)


def test_download_error_non_espone_firma(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_get(self, url, **kw):
        return HttpResult(response=None, err=ConnectionError(f"connection failed for {url}"))

    monkeypatch.setattr("lab_connectors.http.client.HttpClient.get", fake_get)
    with pytest.raises(RuntimeError) as ctx:
        download(SIGNED, timeout=5)
    assert "supersecret" not in str(ctx.value)
    assert "X-Goog" not in str(ctx.value)


def test_probe_error_non_espone_firma(monkeypatch: pytest.MonkeyPatch) -> None:
    client = HttpClient(timeout=5, max_retries=1)
    err = ConnectionError(f"failed {SIGNED}")
    monkeypatch.setattr(client, "head", lambda url, **kw: HttpResult(response=None, err=err))
    monkeypatch.setattr(client, "get", lambda url, **kw: HttpResult(response=None, err=err))
    with pytest.raises(RuntimeError) as ctx:
        probe_url_headers(SIGNED, client=client)
    assert "supersecret" not in str(ctx.value)
    assert "X-Goog" not in str(ctx.value)
    cause = ctx.value.__cause__
    assert cause is not None
    assert "supersecret" not in str(cause)


def test_log_client_non_espone_firma(caplog: pytest.LogCaptureFixture) -> None:
    client = HttpClient(circuit_threshold=1)
    host = "storage.googleapis.com"
    client._cb_consecutive[host] = 1
    with caplog.at_level(logging.WARNING, logger="lab_connectors.http"):
        result = client.head(SIGNED)
    assert result.err is not None
    assert "supersecret" not in caplog.text
    assert "X-Goog-Signature" not in caplog.text


def test_http_fallback_error_sanifica_eccezioni_annidate() -> None:
    leak = "url: /b?X-Goog-Signature=TOPSECRET"
    primary = requests.exceptions.SSLError(f"primary {leak}")
    fallback = requests.exceptions.ConnectionError(f"fallback {leak}")
    err = HttpFallbackError(primary_error=primary, fallback_error=fallback)

    assert "TOPSECRET" not in str(err)
    assert "TOPSECRET" not in repr(err)
    assert "TOPSECRET" not in str(err.primary_error)
    assert "TOPSECRET" not in str(err.fallback_error)
    assert isinstance(err.primary_error, requests.exceptions.SSLError)
    assert isinstance(err.fallback_error, requests.exceptions.ConnectionError)

    result = HttpResult(response=None, err=err)
    assert "TOPSECRET" not in str(result.err)
    assert "TOPSECRET" not in repr(result.err)
    assert "TOPSECRET" not in repr(result.err.primary_error)
    assert "TOPSECRET" not in repr(result.err.fallback_error)
