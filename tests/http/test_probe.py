"""Tests per lab_connectors.http.probe.probe_url_headers.

Copre: HEAD success, GET Range fallback, Content-Range parsing,
HTTP→HTTPS fallback, errore finale.
"""

from __future__ import annotations

from typing import Any

import pytest

from lab_connectors.http import HttpClient, probe_url_headers
from lab_connectors.http.probe import classify_probe_error
from lab_connectors.http.types import HttpResult

from ..conftest import _FakeResponse

pytestmark = pytest.mark.pure_unit


def _result(response: Any = None, err: Exception | None = None) -> HttpResult:
    """Costruisce un HttpResult come il vero costruttore."""
    return HttpResult(response=response, err=err)


@pytest.fixture
def mock_client(monkeypatch):
    """Fixture che restituisce un HttpClient con head/get mockati."""
    client = HttpClient(timeout=5, max_retries=1)
    monkeypatch.setattr(client, "head", lambda url, **kw: _result())
    monkeypatch.setattr(client, "get", lambda url, **kw: _result())
    return client


class TestProbeUrlHeaders:
    def test_head_success(self, mock_client):
        """HEAD 200 → restituisce status_code, content_type, method=head."""
        resp = _FakeResponse(
            status_code=200,
            headers={"Content-Type": "text/csv", "Content-Length": "1234"},
            url="https://example.com/data.csv",
        )
        mock_client.head = lambda url, **kw: _result(response=resp)

        result = probe_url_headers("https://example.com/data.csv", client=mock_client)
        assert result["status_code"] == 200
        assert result["content_type"] == "text/csv"
        assert result["content_length"] == 1234
        assert result["method"] == "head"
        assert result["final_url"] == "https://example.com/data.csv"

    def test_head_exposes_validators(self, mock_client):
        """HEAD → tutti gli header letti case-insensitive, validatori inclusi."""
        resp = _FakeResponse(
            status_code=200,
            headers={
                "content-length": "1234",
                "content-type": "text/csv",
                "etag": '"abc123"',
                "LAST-MODIFIED": "Tue, 01 Dec 2026 06:00:00 GMT",
            },
            url="https://example.com/data.csv",
        )
        mock_client.head = lambda url, **kw: _result(response=resp)

        result = probe_url_headers("https://example.com/data.csv", client=mock_client)
        assert result["content_length"] == 1234
        assert result["content_type"] == "text/csv"
        assert result["etag"] == '"abc123"'
        assert result["last_modified"] == "Tue, 01 Dec 2026 06:00:00 GMT"

    def test_no_validators_is_none(self, mock_client):
        """Server senza validatori → campi None, non stringa vuota."""
        resp = _FakeResponse(
            status_code=200,
            headers={"Content-Type": "text/csv", "ETag": ""},
            url="https://example.com/data.csv",
        )
        mock_client.head = lambda url, **kw: _result(response=resp)

        result = probe_url_headers("https://example.com/data.csv", client=mock_client)
        assert result["etag"] is None
        assert result["last_modified"] is None

    def test_get_range_exposes_validators(self, mock_client):
        """GET Range fallback → i validatori arrivano dalla risposta parziale."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=500, headers={})
        )
        range_resp = _FakeResponse(
            status_code=206,
            headers={
                "content-range": "bytes 0-0/9999",
                "content-type": "text/csv",
                "ETag": 'W/"v1"',
                "Last-Modified": "Mon, 30 Nov 2026 10:00:00 GMT",
            },
            url="https://example.com/data.csv",
        )
        mock_client.get = lambda url, **kw: _result(response=range_resp)

        result = probe_url_headers("https://example.com/data.csv", client=mock_client)
        assert result["method"] == "get_range"
        assert result["content_length"] == 9999
        assert result["content_type"] == "text/csv"
        assert result["etag"] == 'W/"v1"'
        assert result["last_modified"] == "Mon, 30 Nov 2026 10:00:00 GMT"

    def test_head_404_fallsback_to_get_range(self, mock_client):
        """HEAD 404 non è autorevole → GET Range (portali senza HEAD)."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=404, headers={})
        )
        range_resp = _FakeResponse(
            status_code=200,
            headers={"Content-Type": "text/csv", "Content-Length": "42"},
            url="https://example.com/data.csv",
        )
        mock_client.get = lambda url, **kw: _result(response=range_resp)

        result = probe_url_headers("https://example.com/data.csv", client=mock_client)
        assert result["status_code"] == 200
        assert result["method"] == "get_range"
        assert result["content_type"] == "text/csv"

    def test_head_401_fallsback_to_get_range(self, mock_client):
        """HEAD 401 non è autorevole → GET Range (MASE: HEAD 401, GET 200)."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=401, headers={})
        )
        range_resp = _FakeResponse(
            status_code=200,
            headers={"Content-Type": "text/csv"},
            url="https://example.com/export",
        )
        mock_client.get = lambda url, **kw: _result(response=range_resp)

        result = probe_url_headers("https://example.com/export", client=mock_client)
        assert result["status_code"] == 200
        assert result["method"] == "get_range"

    def test_get_range_416_returns_status_without_full_download(self, mock_client):
        """Range 416 → status restituito; il probe non scarica il file intero."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=405, headers={})
        )
        calls = {"n": 0}

        def fake_get(url, **kw):
            calls["n"] += 1
            return _result(response=_FakeResponse(status_code=416, headers={}, url=url))

        mock_client.get = fake_get

        result = probe_url_headers("https://example.com/SDMXWS/data", client=mock_client)
        assert calls["n"] == 1, "il probe non deve fare un secondo GET pieno"
        assert result["status_code"] == 416
        assert result["method"] == "get_range"

    def test_head_404_and_get_404_returns_404(self, mock_client):
        """Se anche il GET dà 404, quello è il verdetto (fonte morta)."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=404, headers={})
        )
        mock_client.get = lambda url, **kw: _result(
            response=_FakeResponse(status_code=404, headers={}, url=url)
        )

        result = probe_url_headers("https://example.com/notfound", client=mock_client)
        assert result["status_code"] == 404
        assert result["method"] == "get_range"

    def test_head_500_fallsback_to_get_range(self, mock_client):
        """HEAD 500 → GET Range fallback."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=500, headers={})
        )
        range_resp = _FakeResponse(
            status_code=206,
            headers={"Content-Range": "bytes 0-0/9999", "Content-Type": "text/plain"},
            url="https://example.com/data",
        )
        mock_client.get = lambda url, **kw: _result(response=range_resp)

        result = probe_url_headers("https://example.com/data", client=mock_client)
        assert result["status_code"] == 206
        assert result["method"] == "get_range"
        assert result["content_length"] == 9999

    def test_get_range_content_length_from_header(self, mock_client):
        """GET Range 200 → content_length da Content-Length (non 206)."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=500, headers={})
        )
        range_resp = _FakeResponse(
            status_code=200,
            headers={"Content-Length": "5678", "Content-Type": "application/json"},
            url="https://example.com/data",
        )
        mock_client.get = lambda url, **kw: _result(response=range_resp)

        result = probe_url_headers("https://example.com/data", client=mock_client)
        assert result["status_code"] == 200
        assert result["content_length"] == 5678
        assert result["method"] == "get_range"

    def test_get_range_400_returns_status(self, mock_client):
        """GET Range 400 → restituisce lo status."""
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=500, headers={})
        )
        mock_client.get = lambda url, **kw: _result(
            response=_FakeResponse(status_code=400, headers={})
        )
        result = probe_url_headers("https://example.com/data", client=mock_client)
        assert result["status_code"] == 400

    def test_https_fallback_when_http_fails(self, mock_client, monkeypatch):
        """http:// → se fallisce (nessuna risposta), riprova https:// (offline).

        Il fallback HTTP→HTTPS ricrea un HttpClient interno: viene sostituito
        con un client deterministico per non dipendere dalla rete.
        """
        import lab_connectors.http.probe as probe_mod

        calls: list[tuple[str, str]] = []
        https_client = HttpClient(timeout=5, max_retries=1)

        def https_head(url, **kw):
            calls.append(("head", url))
            return _result(response=_FakeResponse(status_code=200, headers={}, url=url))

        def https_get(url, **kw):
            calls.append(("get", url))
            return _result(response=_FakeResponse(status_code=200, headers={}, url=url))

        https_client.head = https_head
        https_client.get = https_get
        monkeypatch.setattr(probe_mod, "HttpClient", lambda **kw: https_client)

        def http_responder(url, **kw):
            return _result(err=Exception("connection failed"))

        mock_client.head = http_responder
        mock_client.get = http_responder

        result = probe_url_headers("http://example.com", client=mock_client)
        assert result["status_code"] == 200
        assert result["method"] == "head"
        assert result["requested_url"] == "https://example.com"
        assert result["final_url"] == "https://example.com"
        assert calls == [("head", "https://example.com")]

    def test_response_fields_always_present_with_none_values(self, mock_client):
        """Fields absent from headers are still present and normalize to None."""
        resp = _FakeResponse(status_code=200, headers={}, url="https://example.com")
        mock_client.head = lambda url, **kw: _result(response=resp)
        result = probe_url_headers("https://example.com", client=mock_client)
        assert set(result) == {
            "requested_url",
            "final_url",
            "status_code",
            "content_type",
            "content_disposition",
            "content_length",
            "etag",
            "last_modified",
            "method",
        }
        assert result["content_type"] is None
        assert result["content_disposition"] is None
        assert result["content_length"] is None
        assert result["etag"] is None
        assert result["last_modified"] is None

    def test_all_fail_raises_error(self, mock_client):
        """Tutti i tentativi falliscono: RuntimeError con causa originale."""
        head_err = ConnectionError("timeout")
        get_err = ConnectionError("timeout")
        mock_client.head = lambda url, **kw: _result(err=head_err)
        mock_client.get = lambda url, **kw: _result(err=get_err)

        with pytest.raises(RuntimeError, match="HEAD failed for") as exc_info:
            probe_url_headers("https://example.com/data", client=mock_client)
        assert exc_info.value.__cause__ is get_err

    def test_get_range_does_not_consume_body_and_closes(self, mock_client):
        """Il fallback GET Range legge solo gli header e chiude la risposta."""

        class NoBodyResponse:
            status_code = 200
            headers = {"ETag": '"abc"', "Content-Type": "text/csv"}
            url = "https://example.com/data.csv"
            closed = False

            @property
            def content(self) -> bytes:
                raise AssertionError("il body non deve essere letto")

            def close(self) -> None:
                self.closed = True

        resp = NoBodyResponse()
        mock_client.head = lambda url, **kw: _result(
            response=_FakeResponse(status_code=404, headers={})
        )
        mock_client.get = lambda url, **kw: _result(response=resp)

        result = probe_url_headers("https://example.com/data.csv", client=mock_client)
        assert result["status_code"] == 200
        assert result["etag"] == '"abc"'
        assert result["method"] == "get_range"
        assert resp.closed is True

    def test_classify_probe_error(self):
        """Causa normalizzata per i consumer (rete vs fonte)."""
        from requests.exceptions import ConnectionError as RequestsConnectionError
        from requests.exceptions import SSLError, Timeout

        from lab_connectors.http.types import CircuitOpenError, HttpFallbackError

        assert classify_probe_error(Timeout("slow")) == "timeout"
        assert classify_probe_error(SSLError("cert")) == "tls"
        assert classify_probe_error(RequestsConnectionError("Name or service not known")) == "dns"
        assert classify_probe_error(RequestsConnectionError("reset by peer")) == "connection"
        assert classify_probe_error(CircuitOpenError("open")) == "circuit_open"
        assert (
            classify_probe_error(HttpFallbackError(SSLError("a"), RequestsConnectionError("b")))
            == "tls"
        )
        assert classify_probe_error(RuntimeError("x")) == "other"
        assert classify_probe_error(None) == "unknown"

    def test_no_content_length(self, mock_client):
        """HEAD senza Content-Length → content_length=None."""
        resp = _FakeResponse(
            status_code=200,
            headers={"Content-Type": "text/html"},
            url="https://example.com",
        )
        mock_client.head = lambda url, **kw: _result(response=resp)

        result = probe_url_headers("https://example.com", client=mock_client)
        assert result["content_length"] is None
