"""Test redazione URL firmati e gestione errori espliciti (403 vs 404)."""

from __future__ import annotations

import logging
import subprocess
import sys
import time
import traceback
from urllib.parse import quote

import pytest
import requests

from lab_connectors.http import (
    HttpClient,
    download,
    is_signed_url,
    redact_exception,
    redact_url,
    redact_urls,
)
from lab_connectors.http.probe import probe_url_headers
from lab_connectors.http.redact import _redact_nested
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


def test_is_signed_url() -> None:
    assert is_signed_url(SIGNED)
    assert not is_signed_url("https://example.test/data.csv")


def test_redact_exception_causa_contesto_args_e_traceback() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    try:
        try:
            raise ValueError(f"inner {url}")
        except ValueError as inner:
            raise RuntimeError("outer failed") from inner
    except RuntimeError as outer:
        sanitized = redact_exception(outer)
        text = "".join(traceback.format_exception(sanitized))
        assert "TOPSECRET" not in text
        assert "TOPSECRET" not in repr(sanitized.__cause__)
    try:
        try:
            raise ValueError(f"inner {url}")
        except ValueError:
            raise RuntimeError("outer context")  # noqa: B904 — testa __context__ implicito
    except RuntimeError as outer:
        sanitized = redact_exception(outer)
        text = "".join(traceback.format_exception(sanitized))
        assert "TOPSECRET" not in text
        assert sanitized.__context__ is not None
        assert "TOPSECRET" not in repr(sanitized.__context__)
    # argomenti posizionali di HttpFallbackError
    nested = HttpFallbackError(
        ValueError(f"primary {url}"),
        ConnectionError(f"fallback {url}"),
    )
    assert "TOPSECRET" not in repr(nested)
    assert all("TOPSECRET" not in repr(arg) for arg in nested.args)
    # ciclo causa -> nessun ricorsione infinita
    cyclic = RuntimeError("loop")
    cyclic.__cause__ = cyclic
    redact_exception(cyclic)


def test_traceback_http_result_non_espone_firma() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    try:
        try:
            raise ValueError(url)
        except ValueError as exc:
            raise RuntimeError("failed") from exc
    except RuntimeError as exc:
        result = HttpResult(response=None, err=exc)
        text = "".join(traceback.format_exception(result.err))
        assert "TOPSECRET" not in text


def test_ssl_error_su_url_firmato_nessun_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    client = HttpClient(timeout=1, max_retries=2)
    calls = {"fallback": 0, "curl": 0, "urllib": 0}

    def fake_request(*_a, **_k):
        raise requests.exceptions.SSLError(
            "certificate verify failed: /b?X-Goog-Signature=TOPSECRET"
        )

    def fake_fallback(*_a, **_k):
        calls["fallback"] += 1
        raise AssertionError("fallback chiamato per URL firmato")

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "_get_ssl_fallback", fake_fallback)
    monkeypatch.setattr(client, "_head_ssl_fallback", fake_fallback)
    monkeypatch.setattr(client, "_post_ssl_fallback", fake_fallback)
    monkeypatch.setattr(client, "_via_curl", lambda *a, **k: calls.__setitem__("curl", 1))
    monkeypatch.setattr(client, "_via_urllib", lambda *a, **k: calls.__setitem__("urllib", 1))

    for method in ("get", "head", "post"):
        result = getattr(client, method)(SIGNED)
        assert result.response is None
        assert result.err is not None
        assert "TOPSECRET" not in str(result.err)
        assert "TOPSECRET" not in repr(result.err)
    assert calls == {"fallback": 0, "curl": 0, "urllib": 0}


def test_redact_exception_note_esterna_e_causa() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    try:
        try:
            inner = ValueError("inner failed")
            inner.add_note(f"nota causa {url}")
            raise inner
        except ValueError as inner:
            outer = RuntimeError("outer failed")
            outer.add_note(f"nota esterna {url}")
            raise outer from inner
    except RuntimeError as exc:
        sanitized = redact_exception(exc)
        assert "TOPSECRET" not in repr(sanitized.__notes__)
        assert sanitized.__cause__ is not None
        assert "TOPSECRET" not in repr(sanitized.__cause__.__notes__)
        text = "".join(traceback.format_exception(sanitized))
        assert "TOPSECRET" not in text

        sanitized_rebuilt = redact_exception(
            RuntimeError(f"failed {url}")
        )  # caso con messaggio che richiede ricreazione
        sanitized_rebuilt.add_note("nota ok")
        assert "TOPSECRET" not in str(sanitized_rebuilt)


def test_redact_exception_contenitori_ciclici_e_profondi() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    cyclic_list: list[object] = [url]
    cyclic_list.append(cyclic_list)
    sanitized_list = redact_exception(RuntimeError("failed", cyclic_list))
    assert sanitized_list is not None
    assert "TOPSECRET" not in repr(sanitized_list.args)
    cyclic_dict: dict[str, object] = {"url": url}
    cyclic_dict["self"] = cyclic_dict
    sanitized_dict = redact_exception(RuntimeError("failed", cyclic_dict))
    assert sanitized_dict is not None
    assert "TOPSECRET" not in repr(sanitized_dict.args)

    deep: object = "leaf"
    for _ in range(50):
        deep = [deep]
    sanitized_deep = redact_exception(RuntimeError("failed", deep))
    assert sanitized_deep is not None
    assert "<redacted: depth limit>" in repr(sanitized_deep.args)

    deep_secret: object = url
    for _ in range(50):
        deep_secret = [deep_secret]
    sanitized_deep_secret = redact_exception(RuntimeError("failed", deep_secret))
    assert "TOPSECRET" not in repr(sanitized_deep_secret.args)
    assert "<redacted: depth limit>" in repr(sanitized_deep_secret.args)


def test_redact_exception_note_tuple_manuale() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    exc = RuntimeError("failed")
    exc.__notes__ = (f"nota {url}",)
    sanitized = redact_exception(exc)
    assert "TOPSECRET" not in repr(sanitized.__notes__)
    assert "TOPSECRET" not in "".join(traceback.format_exception(sanitized))


@pytest.mark.parametrize("top_is_oserror", [False, True])
def test_redact_exception_ciclo_con_oserror_e_firma(top_is_oserror: bool) -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    oserror = OSError(2, "boom", url)
    other = RuntimeError("failed")
    oserror.__cause__ = other
    other.__cause__ = oserror
    exc = oserror if top_is_oserror else other
    sanitized = redact_exception(exc)
    text = "".join(traceback.format_exception(sanitized))
    assert "TOPSECRET" not in text
    assert "TOPSECRET" not in repr(sanitized)
    if top_is_oserror:
        assert isinstance(sanitized, OSError)


def test_redact_exception_oserror_attributi_testuali() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    exc = OSError(2, f"strerror {url}", url, None, f"second {url}")
    sanitized = redact_exception(exc)
    assert "TOPSECRET" not in str(sanitized)
    assert "TOPSECRET" not in repr(sanitized)
    assert "TOPSECRET" not in "".join(traceback.format_exception(sanitized))


def test_redact_exception_ricrea_exception_group_preservando_causa() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    cause = ValueError(f"causa {url}")
    try:
        raise ExceptionGroup(f"gruppo {url}", [ValueError(f"figlio {url}")]) from cause
    except ExceptionGroup as exc:
        sanitized = redact_exception(exc)
    assert "TOPSECRET" not in repr(sanitized)
    assert sanitized.__cause__ is not None
    assert "TOPSECRET" not in repr(sanitized.__cause__)
    text = "".join(traceback.format_exception(sanitized))
    assert "TOPSECRET" not in text


@pytest.mark.parametrize("attr", ["__cause__", "__context__"])
def test_redact_exception_exception_group_ciclo_figlio_padre(attr: str) -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    try:
        raise ValueError("child " + url)
    except ValueError as child:
        group = ExceptionGroup("group " + url, [child])
        setattr(child, attr, group)
        sanitized = redact_exception(group)
    assert "TOPSECRET" not in repr(sanitized)
    text = "".join(traceback.format_exception(sanitized))
    assert "TOPSECRET" not in text
    child_sanitized = sanitized.exceptions[0]
    assert getattr(child_sanitized, attr) is sanitized
    assert "TOPSECRET" not in repr(getattr(child_sanitized, attr))


def test_redact_exception_fallback_preserva_causa() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class StubbornError(Exception):
        def __init__(self, msg: str, required: str) -> None:
            super().__init__(msg)
            self.required = required

        def __str__(self) -> str:
            return f"stubborn {url}"

    exc = StubbornError.__new__(StubbornError)
    exc.required = "keep"
    exc.args = (f"outer {url}",)
    exc.__cause__ = ValueError(f"inner {url}")
    sanitized = redact_exception(exc)
    assert isinstance(sanitized, RuntimeError)
    assert "TOPSECRET" not in str(sanitized)
    assert sanitized.__cause__ is not None
    assert "TOPSECRET" not in repr(sanitized.__cause__)
    assert "TOPSECRET" not in "".join(traceback.format_exception(sanitized))


def _assert_no_secret(exc: BaseException, secret: str = "TOPSECRET") -> None:
    assert secret not in str(exc)
    assert secret not in repr(exc)
    assert secret not in "".join(traceback.format_exception(exc))
    seen: set[int] = set()

    def walk(current: BaseException) -> None:
        if id(current) in seen:
            return
        seen.add(id(current))
        assert secret not in str(current)
        assert secret not in repr(current)
        for attr in ("__cause__", "__context__"):
            child = getattr(current, attr, None)
            if isinstance(child, BaseException):
                walk(child)

    walk(exc)


@pytest.mark.parametrize("group_message", ["h", "h TOPSECRET"])
def test_redact_exception_sottoclasse_group_con_figlio_ricreato(group_message: str) -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class RawErr(Exception):
        def __init__(self, raw: str) -> None:
            super().__init__("raw failed")
            self.raw = raw

        def __str__(self) -> str:
            return f"raw {self.raw}"

    class WeirdGroup(ExceptionGroup):
        def __new__(cls, msg: str, excs: list[BaseException], extra: str | None = None):
            return super().__new__(cls, msg, excs)

        def __init__(self, msg: str, excs: list[BaseException], extra: str) -> None:
            self.extra = extra

    msg = group_message.replace("TOPSECRET", url)
    exc = WeirdGroup(msg, [RawErr(url)], "extra")
    sanitized = redact_exception(exc)
    _assert_no_secret(sanitized)


def test_redact_exception_ciclo_due_group() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    try:
        raise ValueError("a " + url)
    except ValueError as a:
        g = ExceptionGroup("g " + url, [a])
        h = ExceptionGroup("h", [g])
        a.__cause__ = h
    sanitized = redact_exception(g)
    _assert_no_secret(sanitized)
    assert "TOPSECRET" not in "".join(traceback.format_exception(sanitized))


def test_redact_exception_ciclo_con_str_attributo() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class RawErr(Exception):
        def __init__(self, raw: str) -> None:
            super().__init__("raw failed")
            self.raw = raw

        def __str__(self) -> str:
            return f"raw {self.raw}"

    exc = RawErr(url)
    exc.__cause__ = exc
    _assert_no_secret(redact_exception(exc))


@pytest.mark.parametrize("attrs", [False, True])
def test_redact_exception_syntaxerror_filename_e_text(attrs: bool) -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    if attrs:
        exc = SyntaxError("bad syntax")
        exc.filename = f"/tmp/{url}"
        exc.text = f"line {url}"
    else:
        exc = SyntaxError("bad syntax " + url, (f"/tmp/{url}", 1, 2, "line " + url))
    _assert_no_secret(redact_exception(exc))


@pytest.mark.parametrize("from_none", [False, True])
def test_redact_exception_sollevata_dentro_except_non_riespone_firma(from_none: bool) -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class RawErr(Exception):
        def __init__(self, raw: str) -> None:
            super().__init__("raw failed")
            self.raw = raw

        def __str__(self) -> str:
            return f"raw {self.raw}"

    try:
        try:
            raise RawErr(url)
        except RawErr as exc:
            sanitized = redact_exception(exc)
            if from_none:
                raise sanitized from None
            raise sanitized  # noqa: B904 — verifica il caso senza from None
    except Exception as result:
        _assert_no_secret(result)


def test_redact_exception_sollevata_dentro_except_group_fail_closed() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    try:
        raise ValueError("a " + url)
    except ValueError as a:
        g = ExceptionGroup("g " + url, [a])
        h = ExceptionGroup("h", [g])
        a.__cause__ = h
    try:
        try:
            raise g
        except Exception as exc:
            raise redact_exception(exc)  # noqa: B904 — verifica il caso senza from None
    except Exception as result:
        _assert_no_secret(result)
        assert result.__context__ is None or "TOPSECRET" not in repr(result.__context__)


def test_redact_exception_closure_recreata_sollevata_dentro_except() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class ClosureError(Exception):
        def __str__(self) -> str:
            return f"closure {url}"

    try:
        try:
            raise ClosureError("x")
        except ClosureError as exc:
            raise redact_exception(exc)  # noqa: B904 — verifica il caso senza from None
    except Exception as result:
        _assert_no_secret(result)
        assert result.__context__ is None


def test_redact_exception_group_sollevata_dentro_except_non_mostra_contesto() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    try:
        try:
            raise ExceptionGroup("g " + url, [ValueError("child " + url)])
        except ExceptionGroup as exc:
            sanitized = redact_exception(exc)
            assert isinstance(sanitized, ExceptionGroup)
            raise sanitized  # noqa: B904 — verifica il caso senza from None
    except Exception as result:
        _assert_no_secret(result)
        assert result.__context__ is None


def test_redact_exception_str_che_solleva_errore_con_firma() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class BadStr(Exception):
        def __str__(self) -> str:
            raise ValueError("str error " + url)

    sanitized = redact_exception(BadStr("x"))
    assert isinstance(sanitized, RuntimeError)
    _assert_no_secret(sanitized)


@pytest.mark.parametrize(
    "body",
    [
        """
class SingleError(Exception):
    def __str__(self):
        return "boom " + URL

try:
    raise SingleError("x")
except SingleError as exc:
    raise redact_exception(exc)
""",
        """
try:
    raise ExceptionGroup("g " + URL, [ValueError("child " + URL)])
except ExceptionGroup as exc:
    raise redact_exception(exc)
""",
    ],
)
def test_redact_exception_non_gestita_in_sottoprocesso_non_espone_firma(body: str) -> None:
    """Regressione Python 3.12: l'interprete legge il campo C suppress_context."""
    script = (
        "from lab_connectors.http import redact_exception\n"
        'URL = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"\n' + body
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode != 0
    assert result.stderr.strip()
    assert "TOPSECRET" not in result.stderr


def test_redact_exception_repr_che_solleva_errore_con_firma() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class BadRepr(Exception):
        def __repr__(self) -> str:
            raise ValueError("repr error " + url)

    sanitized = redact_exception(BadRepr("x"))
    assert isinstance(sanitized, RuntimeError)
    _assert_no_secret(sanitized)


def test_redact_exception_catena_cause_molto_lunga() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"
    exc: BaseException = ValueError(f"leaf {url}")
    for index in range(1000):
        parent = RuntimeError(f"level {index}" + (f" {url}" if index in (0, 500) else ""))
        parent.__cause__ = exc
        exc = parent
    sanitized = redact_exception(exc)
    text = "".join(traceback.format_exception(sanitized))
    assert "TOPSECRET" not in text
    assert "<redacted: depth limit>" in text


def test_redact_exception_preserva_note_quando_ricrea() -> None:
    url = "https://storage.googleapis.com/b/f?X-Goog-Signature=TOPSECRET"

    class CustomError(Exception):
        def __init__(self, raw: str) -> None:
            super().__init__("custom failed")
            self.raw = raw

        def __str__(self) -> str:
            return f"custom {self.raw}"

    exc = CustomError(url)
    exc.add_note(f"nota {url}")
    sanitized = redact_exception(exc)
    assert "TOPSECRET" not in str(sanitized)
    assert "TOPSECRET" not in repr(sanitized)
    assert "TOPSECRET" not in repr(sanitized.__notes__)
    assert "TOPSECRET" not in repr(sanitized.args)
    assert len(sanitized.__notes__) == 1


# FU-LC128-URL-PERCENT: URL firmato codificato con % dentro un altro URL.


def _encode(url: str, times: int) -> str:
    for _ in range(times):
        url = quote(url, safe="")
    return url


NESTED = f"{SIGNED}&foo=bar"
NESTED_CLEAN = "https://storage.googleapis.com/bucket/file.parquet?foo=bar"


@pytest.mark.parametrize("times", [1, 2, 3])
def test_redact_url_firmato_codificato_in_un_parametro(times: int) -> None:
    url = f"https://proxy.test/blocco?u={_encode(NESTED, times)}&z=1"
    clean = f"https://proxy.test/blocco?u={_encode(NESTED_CLEAN, times)}&z=1"
    assert redact_url(url) == clean  # restano gli altri parametri, interni ed esterni
    assert redact_url(clean) == clean  # idempotente
    assert is_signed_url(url) and not is_signed_url(clean)
    assert redact_urls(f"errore su {url} (riprova)") == f"errore su {clean} (riprova)"
    # Codificato da solo, senza un "?" in chiaro.
    assert redact_urls(f"da {_encode(NESTED, times)}") == f"da {_encode(NESTED_CLEAN, times)}"


def test_redact_url_annidato_su_livelli_diversi() -> None:
    middle = f"https://sso.test/?r={_encode(SIGNED, 1)}&keep=1"
    red = redact_url(f"https://proxy.test/?u={_encode(middle, 1)}&z=1")
    clean = "https://sso.test/?r=" + _encode(SIGNED.split("?")[0], 1) + "&keep=1"
    assert red == f"https://proxy.test/?u={_encode(clean, 1)}&z=1"


@pytest.mark.parametrize(
    "query",
    [
        "Signature=NESTEDSECRET",
        "GoogleAccessId=sa%40p.iam&Expires=1&Signature=NESTED%2FSECRET",
        "X-Amz-Credential=NESTEDSECRET&X-Amz-Signature=NESTEDSECRET",
        "sv=2024&sig=NESTEDSECRET",
        "api_key=NESTEDSECRET#frammento",
    ],
)
def test_redact_url_annidato_altri_provider(query: str) -> None:
    for text in (_encode(f"https://h.test/f?{query}", 1), _encode(f"https://h.test/f?{query}", 2)):
        for variant in (text, text.lower()):
            assert "secret" not in redact_urls(f"https://p.test/?u={variant}").lower()


def test_redact_exception_dopo_redirect_con_url_firmato_codificato() -> None:
    """Forme reali di requests dopo un redirect a una pagina di blocco."""
    page = f"/blocco?continue={_encode(SIGNED, 1)}"
    for exc in (
        requests.exceptions.HTTPError(f"403 Client Error: Forbidden for url: https://p.test{page}"),
        requests.exceptions.ConnectionError(f"Max retries exceeded with url: {page} (Caused by X)"),
    ):
        text = "".join(traceback.format_exception(redact_exception(exc)))
        assert "supersecret" not in text and "X-Goog" not in text
        assert "/blocco?continue=https%3A%2F%2Fstorage.googleapis.com%2Fbucket" in text


@pytest.mark.parametrize(
    "text",
    [
        # SPARQL: ?key e ?token sono variabili, non credenziali.
        "https://dati.test/sparql?query=" + _encode("SELECT ?key WHERE {?key=1 && ?token=2}", 1),
        "https://p.test/?u=" + _encode("https://h.test/f?anno=2024&signatures=3&design=x", 1),
        "https://p.test/?q=" + _encode("la signature=firma e sig=nome", 1),
        "https://h.test/f%3Fsignature.parquet",
        "sconto del 25%26 altro, 100%3F",
    ],
)
def test_redact_annidato_senza_falsi_positivi(text: str) -> None:
    assert redact_urls(text) == text
    assert not is_signed_url(text)


@pytest.mark.parametrize(
    "text",
    ["%25" * 100_000, "%" + "25" * 100_000, "%3FX-Goog-" * 50_000, "%3Fsig%3D%25" * 50_000],
)
def test_redact_annidato_tempo_lineare(text: str) -> None:
    start = time.perf_counter()
    _redact_nested(text)
    assert time.perf_counter() - start < 2
