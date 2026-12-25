"""Tests per signed_url/clean_url — URL V4 firmati per bucket privati."""

from __future__ import annotations

import os

import pytest

import lab_connectors.gcs.paths as gcs_paths
from lab_connectors.gcs.paths import (
    DEFAULT_SIGNED_URL_TTL,
    MAX_SIGNED_URL_TTL,
    clean_url,
    signed_url,
)


@pytest.mark.contract
def test_signed_url_passa_ttl_signer_e_credenziali(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake(uri: str, *, ttl: int, signer: str, credentials: object | None = None) -> str:
        seen.update(uri=uri, ttl=ttl, signer=signer, credentials=credentials)
        return "https://storage.googleapis.com/bucket/a.parquet?sig"

    monkeypatch.setattr(gcs_paths, "_generate_signed_url_v4", fake)
    creds = object()

    result = signed_url(
        "gs://bucket/a.parquet", ttl=120, signer="sa@example.com", credentials=creds
    )

    assert result == "https://storage.googleapis.com/bucket/a.parquet?sig"
    assert seen == {
        "uri": "gs://bucket/a.parquet",
        "ttl": 120,
        "signer": "sa@example.com",
        "credentials": creds,
    }


@pytest.mark.policy
def test_signed_url_legge_env_e_default(monkeypatch) -> None:
    seen: list[tuple[int, str]] = []

    def fake(uri: str, *, ttl: int, signer: str, credentials: object | None = None) -> str:
        seen.append((ttl, signer))
        return "https://signed"

    monkeypatch.setattr(gcs_paths, "_generate_signed_url_v4", fake)
    monkeypatch.delenv(gcs_paths.SIGNER_ENV_VAR, raising=False)
    monkeypatch.delenv(gcs_paths.SIGNED_URL_TTL_ENV_VAR, raising=False)

    with pytest.raises(ValueError, match="signer mancante"):
        signed_url("gs://bucket/a.parquet")

    monkeypatch.setenv(gcs_paths.SIGNER_ENV_VAR, "env-sa@example.com")
    assert signed_url("gs://bucket/a.parquet") == "https://signed"
    assert seen[-1] == (DEFAULT_SIGNED_URL_TTL, "env-sa@example.com")

    monkeypatch.setenv(gcs_paths.SIGNED_URL_TTL_ENV_VAR, "900")
    signed_url("gs://bucket/a.parquet")
    assert seen[-1] == (900, "env-sa@example.com")


@pytest.mark.contract
@pytest.mark.parametrize("ttl", [0, -1, MAX_SIGNED_URL_TTL + 1, "non-numero"])
def test_signed_url_ttl_non_valido(ttl: object) -> None:
    with pytest.raises(ValueError, match="TTL URL firmato"):
        signed_url("gs://bucket/a.parquet", ttl=ttl, signer="sa@example.com")  # type: ignore[arg-type]


@pytest.mark.contract
def test_signed_url_rifiuta_uri_e_glob_non_validi() -> None:
    with pytest.raises(ValueError, match="gs://"):
        signed_url("https://storage.googleapis.com/bucket/a.parquet", signer="sa@example.com")
    with pytest.raises(ValueError, match="glob"):
        signed_url("gs://bucket/p/*.parquet", signer="sa@example.com")


@pytest.mark.contract
def test_clean_url_firma_clean_e_lascia_pubblico_mart(monkeypatch) -> None:
    signed: list[tuple[str, int | None]] = []

    def fake_signed(uri: str, *, ttl: int | None = None, **_kwargs: object) -> str:
        signed.append((uri, ttl))
        return "https://signed"

    monkeypatch.setattr(gcs_paths, "signed_url", fake_signed)

    assert clean_url("gs://dataciviclab-clean/demo/a.parquet", ttl=60) == "https://signed"
    assert signed == [("gs://dataciviclab-clean/demo/a.parquet", 60)]

    mart = clean_url("gs://dataciviclab-mart/demo/a.parquet")
    assert mart == "https://storage.googleapis.com/dataciviclab-mart/demo/a.parquet"
    assert len(signed) == 1

    with pytest.raises(ValueError, match="bucket non gestito"):
        clean_url("gs://altro-bucket/demo/a.parquet")


@pytest.mark.gcs
@pytest.mark.contract
@pytest.mark.skipif(
    not os.environ.get("DCL_GCS_POC_URI") or not os.environ.get("DCL_GCS_SIGNER"),
    reason="serve DCL_GCS_POC_URI + DCL_GCS_SIGNER (bucket PoC)",
)
def test_integrazione_signed_url_letta_da_duckdb() -> None:
    """Integrazione su bucket PoC: ADC → impersonazione → signBlob → DuckDB."""
    duckdb = pytest.importorskip("duckdb")
    uri = os.environ["DCL_GCS_POC_URI"]
    signer = os.environ["DCL_GCS_SIGNER"]

    url = signed_url(uri, ttl=600, signer=signer)
    rows = duckdb.sql("SELECT * FROM read_parquet(?) ORDER BY id", params=[url]).fetchall()

    assert rows == [(1, "alpha"), (2, "beta"), (3, "gamma")]
