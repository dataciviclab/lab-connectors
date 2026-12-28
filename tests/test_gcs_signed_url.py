"""Tests per signed_url/clean_url — URL V4 firmati per bucket privati."""

from __future__ import annotations

import os
import sys
import threading
import types

import pytest

import lab_connectors.gcs.paths as gcs_paths
from lab_connectors.gcs.paths import (
    DEFAULT_SIGNED_URL_TTL,
    MAX_SIGNED_URL_TTL,
    clean_url,
    signed_url,
)


@pytest.fixture(autouse=True)
def _reset_signing_cache():
    gcs_paths._clear_signing_cache()
    yield
    gcs_paths._clear_signing_cache()


def _install_fake_google_auth(monkeypatch, *, load=None, default=None) -> None:
    auth = types.ModuleType("google.auth")
    if load is not None:
        auth.load_credentials_from_file = load
    if default is not None:
        auth.default = default
    google = types.ModuleType("google")
    google.auth = auth
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.auth", auth)


def _patch_signing_builders(monkeypatch) -> list[tuple[str, str]]:
    built: list[tuple[str, str]] = []

    class _Creds:
        def __init__(self, signer: str) -> None:
            self.signer = signer

    class _Client:
        def __init__(self, creds: _Creds) -> None:
            self.creds = creds

    monkeypatch.setattr(gcs_paths, "_load_source_credentials", lambda: object())

    def fake_creds(source: object, signer: str) -> _Creds:
        built.append(("creds", signer))
        return _Creds(signer)

    def fake_client(creds: _Creds) -> _Client:
        built.append(("client", creds.signer))
        return _Client(creds)

    monkeypatch.setattr(gcs_paths, "_build_signing_credentials", fake_creds)
    monkeypatch.setattr(gcs_paths, "_build_signing_client", fake_client)
    return built


@pytest.mark.contract
def test_signed_url_passa_ttl_signer_e_credenziali(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake(
        uri: str,
        *,
        ttl: int,
        signer: str,
        method: str = "GET",
        credentials: object | None = None,
    ) -> str:
        seen.update(uri=uri, ttl=ttl, signer=signer, method=method, credentials=credentials)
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
        "method": "GET",
        "credentials": creds,
    }


@pytest.mark.contract
def test_signed_url_firma_metodo_http_esplicito(monkeypatch) -> None:
    seen: list[str] = []

    def fake(
        uri: str,
        *,
        ttl: int,
        signer: str,
        method: str = "GET",
        credentials: object | None = None,
    ) -> str:
        seen.append(method)
        return "https://signed"

    monkeypatch.setattr(gcs_paths, "_generate_signed_url_v4", fake)

    assert signed_url("gs://bucket/a.parquet", signer="sa@example.com", method="head") == (
        "https://signed"
    )
    assert seen == ["HEAD"]

    with pytest.raises(ValueError, match="Metodo URL firmato non supportato"):
        signed_url("gs://bucket/a.parquet", signer="sa@example.com", method="POST")


@pytest.mark.policy
def test_signed_url_legge_env_e_default(monkeypatch) -> None:
    seen: list[tuple[int, str]] = []

    def fake(
        uri: str,
        *,
        ttl: int,
        signer: str,
        method: str = "GET",
        credentials: object | None = None,
    ) -> str:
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
def test_load_source_credentials_da_file_adc_senza_default(monkeypatch, tmp_path) -> None:
    adc = tmp_path / "adc.json"
    adc.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))
    calls: list[tuple[str, tuple[str, ...]]] = []
    sentinel = object()

    def fake_load(path: str, *, scopes: list[str]) -> tuple[object, None]:
        calls.append((path, tuple(scopes)))
        return sentinel, None

    def fail_default(*, scopes: list[str]) -> tuple[object, None]:
        raise AssertionError("google.auth.default non deve essere chiamato con ADC file")

    _install_fake_google_auth(monkeypatch, load=fake_load, default=fail_default)

    assert gcs_paths._load_source_credentials() is sentinel
    assert calls == [(str(adc), gcs_paths._SOURCE_SCOPES)]


@pytest.mark.policy
def test_load_source_credentials_da_adc_config_gcloud(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))
    adc = tmp_path / "application_default_credentials.json"
    adc.write_text("{}", encoding="utf-8")
    seen: list[str] = []
    sentinel = object()

    def fake_load(path: str, *, scopes: list[str]) -> tuple[object, None]:
        seen.append(path)
        return sentinel, None

    _install_fake_google_auth(monkeypatch, load=fake_load, default=lambda **_: None)

    assert gcs_paths._load_source_credentials() is sentinel
    assert seen == [str(adc)]


@pytest.mark.policy
def test_load_source_credentials_fallback_default_senza_adc(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))
    calls: list[tuple[str, ...]] = []
    sentinel = object()

    def fake_default(*, scopes: list[str]) -> tuple[object, None]:
        calls.append(tuple(scopes))
        return sentinel, None

    _install_fake_google_auth(monkeypatch, default=fake_default)

    assert gcs_paths._load_source_credentials() is sentinel
    assert calls == [gcs_paths._SOURCE_SCOPES]


@pytest.mark.contract
def test_load_source_credentials_errore_adc(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))

    def fail_default(*, scopes: list[str]) -> tuple[object, None]:
        raise OSError("boom")

    _install_fake_google_auth(monkeypatch, default=fail_default)

    with pytest.raises(RuntimeError, match="ADC non disponibile: boom"):
        gcs_paths._load_source_credentials()


@pytest.mark.contract
def test_build_signing_client_passa_project_esplicito(monkeypatch) -> None:
    seen: dict[str, object] = {}

    class FakeClient:
        def __init__(self, *, credentials: object, project: str) -> None:
            seen["credentials"] = credentials
            seen["project"] = project

    storage_mod = types.ModuleType("google.cloud.storage")
    storage_mod.Client = FakeClient  # type: ignore[attr-defined]
    cloud = types.ModuleType("google.cloud")
    cloud.storage = storage_mod  # type: ignore[attr-defined]
    google = types.ModuleType("google")
    google.cloud = cloud  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    monkeypatch.setitem(sys.modules, "google.cloud.storage", storage_mod)

    creds = object()
    client = gcs_paths._build_signing_client(creds)

    assert isinstance(client, FakeClient)
    assert seen == {"credentials": creds, "project": ""}


@pytest.mark.policy
def test_signing_context_cache_riusa_per_signer(monkeypatch) -> None:
    built = _patch_signing_builders(monkeypatch)

    first = gcs_paths._default_signing_context("sa@example.com")
    second = gcs_paths._default_signing_context("sa@example.com")
    assert first[0] is second[0]
    assert first[1] is second[1]
    assert built == [("creds", "sa@example.com"), ("client", "sa@example.com")]

    other = gcs_paths._default_signing_context("altra@example.com")
    assert other[0] is not first[0]
    assert built[-2:] == [("creds", "altra@example.com"), ("client", "altra@example.com")]


@pytest.mark.policy
def test_signing_context_cache_is_per_thread(monkeypatch) -> None:
    _patch_signing_builders(monkeypatch)

    main = gcs_paths._default_signing_context("sa@example.com")
    worker_result: list[tuple[object, object]] = []

    def worker() -> None:
        worker_result.append(gcs_paths._default_signing_context("sa@example.com"))

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()

    assert worker_result[0][0] is not main[0]
    assert worker_result[0][1] is not main[1]


@pytest.mark.regression
def test_signing_cache_ricarica_su_cambio_percorso_adc(monkeypatch, tmp_path) -> None:
    adc_a = tmp_path / "a.json"
    adc_b = tmp_path / "b.json"
    adc_a.write_text("A", encoding="utf-8")
    adc_b.write_text("B", encoding="utf-8")
    built = _patch_signing_builders(monkeypatch)
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc_a))

    first = gcs_paths._default_signing_context("sa@example.com")
    assert gcs_paths._default_signing_context("sa@example.com")[0] is first[0]
    assert len(built) == 2

    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc_b))
    second = gcs_paths._default_signing_context("sa@example.com")
    assert second[0] is not first[0]
    assert second[1] is not first[1]
    assert len(built) == 4


@pytest.mark.regression
def test_signing_cache_rileva_file_adc_sostituito_stessi_metadati(monkeypatch, tmp_path) -> None:
    adc = tmp_path / "adc.json"
    adc.write_bytes(b"AAAA")
    os.utime(adc, (1_700_000_000, 1_700_000_000))
    built = _patch_signing_builders(monkeypatch)
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))

    first = gcs_paths._default_signing_context("sa@example.com")
    stat_before = adc.stat()

    adc.write_bytes(b"BBBB")  # stessa dimensione
    os.utime(adc, (1_700_000_000, 1_700_000_000))  # stesso timestamp
    stat_after = adc.stat()
    assert stat_before.st_size == stat_after.st_size
    assert stat_before.st_mtime == stat_after.st_mtime

    second = gcs_paths._default_signing_context("sa@example.com")
    assert second[0] is not first[0]
    assert len(built) == 4


@pytest.mark.regression
def test_signing_cache_cambia_identita_su_contenuto_adc(monkeypatch, tmp_path) -> None:
    adc = tmp_path / "adc.json"
    adc.write_text('{"client_email": "a@example.com"}', encoding="utf-8")
    os.utime(adc, (1_700_000_000, 1_700_000_000))
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))
    monkeypatch.setattr(gcs_paths, "_load_source_credentials", lambda: adc.read_text())
    monkeypatch.setattr(
        gcs_paths, "_build_signing_credentials", lambda source, signer: ("creds", source)
    )
    monkeypatch.setattr(
        gcs_paths, "_build_signing_client", lambda credentials: ("client", credentials)
    )

    first = gcs_paths._default_signing_context("sa@example.com")
    assert first[0] == ("creds", '{"client_email": "a@example.com"}')

    adc.write_text('{"client_email": "b@example.com"}', encoding="utf-8")
    os.utime(adc, (1_700_000_000, 1_700_000_000))
    second = gcs_paths._default_signing_context("sa@example.com")
    assert second[0] == ("creds", '{"client_email": "b@example.com"}')
    assert second[0] is not first[0]
    assert second[1] is not first[1]


@pytest.mark.regression
def test_signing_cache_scarta_su_refresh_error_e_ricarica(monkeypatch, tmp_path) -> None:
    pytest.importorskip("google.auth.exceptions")
    from google.auth.exceptions import RefreshError

    adc = tmp_path / "adc.json"
    adc.write_text("A", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))

    builds: list[int] = []
    attempts: list[int] = []

    class FakeBlob:
        def __init__(self, index: int) -> None:
            self.index = index

        def generate_signed_url(self, **kwargs: object) -> str:
            attempts.append(self.index)
            if self.index == 1:
                raise RefreshError("invalid_grant")
            return "https://signed"

    class FakeBucket:
        def __init__(self, index: int) -> None:
            self.index = index

        def blob(self, key: str) -> FakeBlob:
            return FakeBlob(self.index)

    class FakeClient:
        def __init__(self, index: int) -> None:
            self.index = index

        def bucket(self, name: str) -> FakeBucket:
            return FakeBucket(self.index)

    def fake_client(credentials: object) -> FakeClient:
        builds.append(len(builds) + 1)
        return FakeClient(len(builds))

    monkeypatch.setattr(gcs_paths, "_load_source_credentials", lambda: object())
    monkeypatch.setattr(gcs_paths, "_build_signing_credentials", lambda source, signer: object())
    monkeypatch.setattr(gcs_paths, "_build_signing_client", fake_client)

    with pytest.raises(RefreshError):
        gcs_paths._generate_signed_url_v4("gs://bucket/a.parquet", ttl=60, signer="sa@example.com")
    assert len(builds) == 1

    assert (
        gcs_paths._generate_signed_url_v4("gs://bucket/a.parquet", ttl=60, signer="sa@example.com")
        == "https://signed"
    )
    assert len(builds) == 2
    assert attempts == [1, 2]


@pytest.mark.policy
def test_load_source_credentials_sopprime_deprecation_warning(monkeypatch, tmp_path) -> None:
    import warnings

    adc = tmp_path / "adc.json"
    adc.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(adc))
    sentinel = object()

    def fake_load(path: str, *, scopes: list[str]) -> tuple[object, None]:
        warnings.warn("deprecated loader", DeprecationWarning, stacklevel=2)
        return sentinel, None

    _install_fake_google_auth(monkeypatch, load=fake_load)
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        assert gcs_paths._load_source_credentials() is sentinel


@pytest.mark.contract
def test_clean_url_firma_clean_e_lascia_pubblico_mart(monkeypatch) -> None:
    signed: list[tuple[str, int | None, str]] = []

    def fake_signed(
        uri: str,
        *,
        ttl: int | None = None,
        method: str = "GET",
        **_kwargs: object,
    ) -> str:
        signed.append((uri, ttl, method))
        return "https://signed"

    monkeypatch.setattr(gcs_paths, "signed_url", fake_signed)

    assert clean_url("gs://dataciviclab-clean/demo/a.parquet", ttl=60) == "https://signed"
    assert signed == [("gs://dataciviclab-clean/demo/a.parquet", 60, "GET")]

    assert clean_url("gs://dataciviclab-clean/demo/a.parquet", method="HEAD") == "https://signed"
    assert signed[-1] == ("gs://dataciviclab-clean/demo/a.parquet", None, "HEAD")

    mart = clean_url("gs://dataciviclab-mart/demo/a.parquet")
    assert mart == "https://storage.googleapis.com/dataciviclab-mart/demo/a.parquet"
    assert len(signed) == 2

    with pytest.raises(ValueError, match="Metodo URL firmato non supportato"):
        clean_url("gs://dataciviclab-mart/demo/a.parquet", method="POST")

    with pytest.raises(ValueError, match="bucket non gestito"):
        clean_url("gs://altro-bucket/demo/a.parquet")


@pytest.mark.contract
def test_generate_signed_url_v4_passa_il_metodo_al_blob(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    class FakeBlob:
        def generate_signed_url(self, **kwargs: object) -> str:
            calls.append(kwargs)
            return "https://signed"

    class FakeBucket:
        def blob(self, key: str) -> FakeBlob:
            assert key == "a.parquet"
            return FakeBlob()

    class FakeClient:
        def bucket(self, name: str) -> FakeBucket:
            assert name == "bucket"
            return FakeBucket()

    monkeypatch.setattr(
        gcs_paths, "_default_signing_context", lambda signer: (object(), FakeClient())
    )

    result = gcs_paths._generate_signed_url_v4(
        "gs://bucket/a.parquet", ttl=60, signer="sa@example.com", method="HEAD"
    )

    assert result == "https://signed"
    assert calls == [{"version": "v4", "expiration": 60, "method": "HEAD"}]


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
