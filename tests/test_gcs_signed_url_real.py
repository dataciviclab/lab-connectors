"""Test con le librerie GCS reali e credenziali sintetiche (offline).

Richiedono l'extra ``gcs`` (installato in CI). Nessuna rete: la chiave RSA è
generata in locale e la verifica ricostruisce la firma V4 del canonical request.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import warnings
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

import pytest

pytest.importorskip("google.auth")
pytest.importorskip("google.cloud.storage")
pytest.importorskip("cryptography")

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import lab_connectors.gcs.paths as gcs_paths

warnings.filterwarnings("ignore", category=DeprecationWarning)


@pytest.fixture(autouse=True)
def _reset_cache():
    gcs_paths._clear_signing_cache()
    yield
    gcs_paths._clear_signing_cache()


@pytest.fixture(scope="module")
def rsa_private_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    return key, pem


@pytest.fixture
def signing_credentials(rsa_private_key):
    from google.oauth2 import service_account

    _, pem = rsa_private_key
    info = {
        "type": "service_account",
        "project_id": "dataciviclab-test",
        "private_key_id": "synthetic-key",
        "private_key": pem,
        "client_email": "synthetic@dataciviclab-test.iam.gserviceaccount.com",
        "client_id": "1234567890",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    return service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/devstorage.read_only"]
    )


def _verify_v4(url: str, method: str, public_key) -> None:
    parsed = urlsplit(url)
    params = dict(parse_qsl(parsed.query))
    signature = bytes.fromhex(params.pop("X-Goog-Signature"))
    canonical_query = "&".join(
        sorted(
            segment
            for segment in parsed.query.split("&")
            if not segment.startswith("X-Goog-Signature=")
        )
    )
    canonical_headers = f"host:{parsed.netloc}\n"
    canonical_request = (
        f"{method}\n{parsed.path}\n{canonical_query}\n{canonical_headers}\nhost\nUNSIGNED-PAYLOAD"
    )
    datestamp = params["X-Goog-Date"]
    credential_scope = f"{datestamp[:8]}/auto/storage/goog4_request"
    string_to_sign = "\n".join(
        [
            "GOOG4-RSA-SHA256",
            datestamp,
            credential_scope,
            hashlib.sha256(canonical_request.encode("ascii")).hexdigest(),
        ]
    )
    public_key.verify(
        signature, string_to_sign.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )


@pytest.mark.contract
@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_signed_url_firma_v4_reale_con_chiave_locale(
    signing_credentials, rsa_private_key, method: str
) -> None:
    key, _ = rsa_private_key
    url = gcs_paths.signed_url(
        "gs://dataciviclab-clean/demo/file.parquet",
        ttl=600,
        signer=signing_credentials.signer_email,
        method=method,
        credentials=signing_credentials,
    )
    _verify_v4(url, method, key.public_key())
    other = "HEAD" if method == "GET" else "GET"
    with pytest.raises(InvalidSignature):
        _verify_v4(url, other, key.public_key())


@pytest.mark.regression
def test_cache_reale_cambia_identita_dal_file_adc(monkeypatch, tmp_path, rsa_private_key) -> None:
    _, pem = rsa_private_key
    adc = tmp_path / "adc.json"

    def write_adc(email: str) -> None:
        info = {
            "type": "service_account",
            "project_id": "dataciviclab-test",
            "private_key_id": "synthetic-key",
            "private_key": pem,
            "client_email": email,
            "client_id": "1234567890",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
        adc.write_text(json.dumps(info), encoding="utf-8")
        os.utime(adc, (1_700_000_000, 1_700_000_000))

    write_adc("a@dataciviclab-test.iam.gserviceaccount.com")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))
    first = gcs_paths._default_signing_context("signer@dataciviclab-test.iam.gserviceaccount.com")
    assert first[0]._source_credentials.service_account_email == (
        "a@dataciviclab-test.iam.gserviceaccount.com"
    )

    write_adc("b@dataciviclab-test.iam.gserviceaccount.com")
    second = gcs_paths._default_signing_context("signer@dataciviclab-test.iam.gserviceaccount.com")
    assert second[0]._source_credentials.service_account_email == (
        "b@dataciviclab-test.iam.gserviceaccount.com"
    )
    assert second[0] is not first[0]
    assert second[1] is not first[1]


@pytest.mark.regression
def test_recupero_dopo_refresh_error_con_libreria_reale(
    monkeypatch, tmp_path, rsa_private_key
) -> None:
    from google.auth.exceptions import RefreshError
    from requests import Session

    _, pem = rsa_private_key
    adc = tmp_path / "adc.json"
    info = {
        "type": "service_account",
        "project_id": "dataciviclab-test",
        "private_key_id": "synthetic-key",
        "private_key": pem,
        "client_email": "a@dataciviclab-test.iam.gserviceaccount.com",
        "client_id": "1234567890",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    adc.write_text(json.dumps(info), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))

    state = {"fail_token": True}
    calls: list[str] = []

    def fake_request(self, method, url, headers=None, **kwargs):
        calls.append(url)
        if "oauth2.googleapis.com/token" in url:
            if state["fail_token"]:
                payload = {"error": "invalid_grant", "error_description": "revoked"}
                status = 400
            else:
                payload = {"access_token": "token-ok", "expires_in": 3600, "token_type": "Bearer"}
                status = 200
        else:
            payload = {"signedBlob": base64.b64encode(b"synthetic-signature").decode("ascii")}
            status = 200
        raw = json.dumps(payload).encode("ascii")

        class Response:
            def __init__(self, code: int, body: bytes, data: dict) -> None:
                self.status_code = code
                self.status = code
                self.headers = {"content-type": "application/json"}
                self.content = body
                self.data = body
                self._payload = data

            def json(self):
                return self._payload

        return Response(status, raw, payload)

    monkeypatch.setattr(Session, "request", fake_request)

    real_load = gcs_paths._load_source_credentials
    loads: list[int] = []

    def counting_load():
        loads.append(1)
        return real_load()

    monkeypatch.setattr(gcs_paths, "_load_source_credentials", counting_load)

    with pytest.raises(RefreshError):
        gcs_paths.signed_url("gs://bucket/a.parquet", ttl=60, signer="sa@example.com")
    assert len(loads) == 1

    state["fail_token"] = False
    url = gcs_paths.signed_url("gs://bucket/a.parquet", ttl=60, signer="sa@example.com")
    assert "X-Goog-Signature=" in url
    assert len(loads) == 2, "la cache non è stata scartata dopo RefreshError"
    assert any("signBlob" in call for call in calls)


@pytest.mark.regression
def test_credenziali_cache_rinnovano_token_scaduto(monkeypatch) -> None:
    from google.auth.credentials import Credentials
    from requests import Session

    class ExpiringSource(Credentials):
        def __init__(self) -> None:
            super().__init__()
            self.state = {
                "token": "initial-token",
                "expiry": datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
                "refresh_count": 0,
            }
            self.token = self.state["token"]

        @property
        def expired(self) -> bool:
            return datetime.now(UTC).replace(tzinfo=None) >= self.state["expiry"]

        def refresh(self, request) -> None:
            self.state["refresh_count"] += 1
            self.state["token"] = f"refreshed-token-{self.state['refresh_count']}"
            self.state["expiry"] = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
            self.token = self.state["token"]

        def apply(self, headers, token=None) -> None:
            headers["authorization"] = f"Bearer {token or self.token}"

    def auth_header(headers: dict[str, str]) -> str:
        for key, value in headers.items():
            if key.lower() == "authorization":
                return value
        raise AssertionError(f"header authorization assente: {sorted(headers)}")

    source = ExpiringSource()
    calls: list[dict[str, str]] = []

    def fake_request(self, method, url, headers=None, **kwargs):
        calls.append(dict(headers or {}))

        class Response:
            status_code = 200
            headers: dict[str, str] = {}

            def json(self):
                return {"signedBlob": base64.b64encode(b"synthetic-signature").decode("ascii")}

        return Response()

    monkeypatch.setattr(Session, "request", fake_request)
    monkeypatch.setattr(gcs_paths, "_load_source_credentials", lambda: source)
    monkeypatch.setattr(gcs_paths, "_adc_fingerprint", lambda: ("synthetic",))

    first = gcs_paths.signed_url("gs://bucket/a.parquet", ttl=60, signer="sa@example.com")
    assert "X-Goog-Signature=" in first
    assert source.state["refresh_count"] == 0
    assert auth_header(calls[-1]) == "Bearer initial-token"

    source.state["expiry"] = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    second = gcs_paths.signed_url("gs://bucket/a.parquet", ttl=60, signer="sa@example.com")
    assert "X-Goog-Signature=" in second
    assert source.state["refresh_count"] == 1
    assert auth_header(calls[-1]) == "Bearer refreshed-token-1"
