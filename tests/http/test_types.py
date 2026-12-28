"""Tests for lab_connectors.http.types."""

from __future__ import annotations

import pytest
import requests

from lab_connectors.http import ResponseLike
from lab_connectors.http.client import _SimpleResponse
from lab_connectors.http.types import HttpFallbackError, HttpResult
from lab_connectors.testing import fake_response

pytestmark = pytest.mark.pure_unit


class TestHttpFallbackError:
    def test_str_contains_class_names(self) -> None:
        primary = RuntimeError("primary")
        fallback = RuntimeError("fallback")
        err = HttpFallbackError(primary_error=primary, fallback_error=fallback)
        s = str(err)
        assert "RuntimeError" in s
        assert "primary" in s
        assert "fallback" in s

    def test_attributes_accessible(self) -> None:
        primary = ValueError("primary")
        fallback = TimeoutError("fallback")
        err = HttpFallbackError(primary_error=primary, fallback_error=fallback)
        assert err.primary_error is primary
        assert err.fallback_error is fallback


class TestHttpResult:
    def test_ok_response(self) -> None:
        resp = fake_response(200, "ok")
        result = HttpResult(response=resp, err=None)
        assert result.is_ok is True
        assert result.is_error is False
        assert result.ssl_fallback_used is None

    def test_error_response(self) -> None:
        result = HttpResult(response=None, err=RuntimeError("boom"))
        assert result.is_ok is False
        assert result.is_error is True

    def test_ssl_fallback_success(self) -> None:
        resp = fake_response(200, "ok")
        result = HttpResult(response=resp, err=None, ssl_fallback_used=True)
        assert result.is_ok is True
        assert result.ssl_fallback_used is True

    def test_ssl_fallback_failed(self) -> None:
        err = HttpFallbackError(
            primary_error=RuntimeError("primary"),
            fallback_error=RuntimeError("fallback"),
        )
        result = HttpResult(response=None, err=err, ssl_fallback_used=False)
        assert result.is_error is True
        assert result.ssl_fallback_used is False

    def test_is_ssl_fallback_failed_true(self) -> None:
        err = HttpFallbackError(
            primary_error=RuntimeError("primary"),
            fallback_error=RuntimeError("fallback"),
        )
        result = HttpResult(response=None, err=err, ssl_fallback_used=False)
        assert result.is_ssl_fallback_failed is True

    def test_is_ssl_fallback_failed_false_when_ok(self) -> None:
        resp = fake_response(200, "ok")
        result = HttpResult(response=resp, err=None, ssl_fallback_used=None)
        assert result.is_ssl_fallback_failed is False

    def test_is_ssl_fallback_failed_false_when_fallback_ok(self) -> None:
        resp = fake_response(200, "ok")
        result = HttpResult(response=resp, err=None, ssl_fallback_used=True)
        assert result.is_ssl_fallback_failed is False

    def test_as_tuple(self) -> None:
        resp = fake_response(200, "ok")
        result = HttpResult(response=resp, err=None)
        assert result.as_tuple() == (resp, None)

    def test_as_tuple_with_error(self) -> None:
        err = RuntimeError("boom")
        result = HttpResult(response=None, err=err)
        assert result.as_tuple() == (None, err)

    def test_response_with_fake_response_stub(self) -> None:
        """HttpResult accepts fake_response() — type-checks and works at runtime."""
        resp = fake_response(200, text="ok", headers={"x-test": "1"})
        result = HttpResult(response=resp, err=None)
        assert result.is_ok is True
        assert result.response is not None
        assert result.response.status_code == 200
        assert result.response.text == "ok"
        assert result.response.headers["x-test"] == "1"

    def test_fake_response_with_error(self) -> None:
        """HttpResult accepts fake_response() for error status too."""
        resp = fake_response(500, text="Internal Server Error")
        result = HttpResult(response=resp, err=None)
        assert result.is_ok is True  # err is None, so is_ok is True
        assert result.response is not None
        assert result.response.status_code == 500
        assert result.response.ok is False


class TestResponseLike:
    """ResponseLike is the minimal structural contract of HttpResult.response."""

    REQUIRED_MEMBERS = (
        "status_code",
        "headers",
        "url",
        "reason",
        "ok",
        "text",
        "content",
        "json",
        "raise_for_status",
    )

    def test_builtin_responses_expose_protocol_members(self) -> None:
        """requests.Response, _SimpleResponse and _FakeResponse match the Protocol."""
        requests_response = requests.Response()
        requests_response.status_code = 200
        requests_response.reason = "OK"
        requests_response._content = b"ok"
        requests_response.headers = {}
        responses = [
            requests_response,
            _SimpleResponse(b"ok"),
            fake_response(200, "ok"),
        ]
        for response in responses:
            for member in self.REQUIRED_MEMBERS:
                assert hasattr(response, member), f"{type(response).__name__} manca {member}"
            assert callable(response.json)
            assert callable(response.raise_for_status)

    def test_protocol_remains_minimal(self) -> None:
        """Optional capabilities stay outside the guaranteed Protocol contract."""
        assert ResponseLike is not None
        assert not getattr(ResponseLike, "_is_runtime_protocol", False)
