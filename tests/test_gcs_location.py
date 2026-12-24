"""Tests per location_urls/expand_glob — location registry → URL leggibili."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from lab_connectors.gcs.paths import clear_glob_cache, expand_glob, location_urls

pytestmark = pytest.mark.contract


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_glob_cache()
    yield
    clear_glob_cache()


class TestLocationUrls:
    def test_path_singolo_stringa(self) -> None:
        assert location_urls("gs://bucket/prefix/s/2024/s_2024_clean.parquet") == [
            "https://storage.googleapis.com/bucket/prefix/s/2024/s_2024_clean.parquet"
        ]

    def test_dict_con_glob_e_anni(self) -> None:
        loc = {"path": "gs://bucket/p/s/*/s_*_clean.parquet", "multi_file": True}
        assert location_urls(loc, years=[2024, 2025]) == [
            "https://storage.googleapis.com/bucket/p/s/2024/s_2024_clean.parquet",
            "https://storage.googleapis.com/bucket/p/s/2025/s_2025_clean.parquet",
        ]

    def test_oggetto_location_registry(self) -> None:
        loc = SimpleNamespace(path="gs://bucket/p/s/2024/s_2024_clean.parquet")
        assert location_urls(loc) == [
            "https://storage.googleapis.com/bucket/p/s/2024/s_2024_clean.parquet"
        ]

    def test_path_non_gcs(self) -> None:
        assert location_urls({"path": "out/data/clean/s/2024/x.parquet"}) == []
        assert location_urls("") == []

    def test_glob_senza_anni_espande_il_bucket(self, monkeypatch) -> None:
        monkeypatch.setattr(
            "lab_connectors.gcs.client.list_objects",
            lambda *_a, **_k: [
                {"name": "p/s/2024/s_2024_clean.parquet"},
                {"name": "p/s/2025/s_2025_clean.parquet"},
                {"name": "p/s/2025/altro.json"},
            ],
        )
        assert location_urls({"path": "gs://bucket/p/s/*/s_*_clean.parquet"}) == [
            "https://storage.googleapis.com/bucket/p/s/2024/s_2024_clean.parquet",
            "https://storage.googleapis.com/bucket/p/s/2025/s_2025_clean.parquet",
        ]


class TestExpandGlob:
    def test_senza_wildcard_invariato(self) -> None:
        assert expand_glob("gs://bucket/x.parquet") == ["gs://bucket/x.parquet"]

    def test_schema_non_valido(self) -> None:
        with pytest.raises(ValueError):
            expand_glob("https://example.com/*.parquet")

    def test_listing_fallito_propaga(self, monkeypatch) -> None:
        def boom(*_a, **_k):
            raise RuntimeError("rete")

        monkeypatch.setattr("lab_connectors.gcs.client.list_objects", boom)
        with pytest.raises(RuntimeError, match="rete"):
            expand_glob("gs://bucket/p/*/x.parquet")

    @pytest.mark.policy
    def test_auth_true_passa_listing_autenticato(self, monkeypatch) -> None:
        seen: list[object] = []

        def fake_list_objects(
            bucket: str, prefix: str = "", auth: object = None, **_kwargs: object
        ) -> list[dict]:
            seen.append(auth)
            return [{"name": "p/s/2024/s_2024_clean.parquet"}]

        monkeypatch.setattr("lab_connectors.gcs.client.list_objects", fake_list_objects)
        assert expand_glob("gs://bucket/p/s/*/s_*_clean.parquet", auth=True) == [
            "gs://bucket/p/s/2024/s_2024_clean.parquet"
        ]
        assert seen == [True]

    @pytest.mark.policy
    def test_cache_separa_auth_pubblico_e_privato(self, monkeypatch) -> None:
        seen: list[object] = []

        def fake_list_objects(
            bucket: str, prefix: str = "", auth: object = None, **_kwargs: object
        ) -> list[dict]:
            seen.append(auth)
            return [{"name": "p/s/2024/s_2024_clean.parquet"}]

        monkeypatch.setattr("lab_connectors.gcs.client.list_objects", fake_list_objects)
        uri = "gs://bucket/p/s/*/s_*_clean.parquet"
        expand_glob(uri)
        expand_glob(uri, auth=True)
        assert seen == [False, True]


class TestGlobCache:
    def test_espansione_ripetuta_lista_una_volta(self, monkeypatch) -> None:
        calls: list[str] = []

        def fake_list_objects(bucket: str, prefix: str = "", **_kwargs: object) -> list[dict]:
            calls.append(prefix)
            return [{"name": "p/s/2024/s_2024_clean.parquet"}]

        monkeypatch.setattr("lab_connectors.gcs.client.list_objects", fake_list_objects)
        uri = "gs://bucket/p/s/*/s_*_clean.parquet"

        assert expand_glob(uri) == expand_glob(uri)
        assert len(calls) == 1

    def test_clear_invalida(self, monkeypatch) -> None:
        calls: list[str] = []

        def fake_list_objects(bucket: str, prefix: str = "", **_kwargs: object) -> list[dict]:
            calls.append(prefix)
            return []

        monkeypatch.setattr("lab_connectors.gcs.client.list_objects", fake_list_objects)
        uri = "gs://bucket/p/s/*/s_*_clean.parquet"
        expand_glob(uri)
        clear_glob_cache()
        expand_glob(uri)
        assert len(calls) == 2
