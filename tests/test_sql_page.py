"""Tests per lab_connectors.duckdb.sql_page — pagina SQL MART-first.

La pagina condivisa interroga solo tabelle MART del registry
(``registry.marts``), risolte da ``mart.location.path``. ``clean_input`` resta
un alias di compatibilità di ``mart_input``; non esiste fallback CLEAN.
"""

from __future__ import annotations

import pytest

from lab_connectors.duckdb import sql_page
from lab_connectors.registry import Registry

pytestmark = pytest.mark.pure_unit


# ── _urls_from_location ───────────────────────────────────────────────


def test_location_puntuale_nessun_listing() -> None:
    """Path concreto: nessun glob, nessuna chiamata di rete."""
    assert sql_page._urls_from_location("gs://bucket/prefix/slug/2025/mart.parquet") == [
        "https://storage.googleapis.com/bucket/prefix/slug/2025/mart.parquet"
    ]


def test_path_non_gs_o_vuoto() -> None:
    assert sql_page._urls_from_location("https://example.com/a.parquet") == []
    assert sql_page._urls_from_location("") == []


def test_glob_espanso_listando_il_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    """Il glob viene espanso listando il bucket MART e filtrando con glob_to_regex."""

    def fake_list_objects(bucket: str, prefix: str = "", **_kwargs: object) -> list[dict]:
        assert bucket == "bucket"
        # il prefisso è tagliato all'ultimo '/' prima del primo '*'
        assert prefix == "prefix/slug/"
        return [
            {"name": "prefix/slug/2024/mart.parquet"},
            {"name": "prefix/slug/2025/mart.parquet"},
            {"name": "prefix/slug/2025/metadata.json"},  # non matcha il glob
            {"name": "prefix/slug/altro/mart.parquet"},
        ]

    monkeypatch.setattr("lab_connectors.gcs.client.list_objects", fake_list_objects)

    urls = sql_page._urls_from_location("gs://bucket/prefix/slug/*/mart.parquet")

    assert urls == [
        "https://storage.googleapis.com/bucket/prefix/slug/2024/mart.parquet",
        "https://storage.googleapis.com/bucket/prefix/slug/2025/mart.parquet",
        "https://storage.googleapis.com/bucket/prefix/slug/altro/mart.parquet",
    ]


def test_listing_fallito_ritorna_vuoto(monkeypatch: pytest.MonkeyPatch) -> None:
    """Se il listing fallisce la pagina riceve [] e mostra l'avviso (niente fallback)."""

    def boom(*_args: object, **_kwargs: object) -> list[dict]:
        raise RuntimeError("rete")

    monkeypatch.setattr("lab_connectors.gcs.client.list_objects", boom)
    assert sql_page._urls_from_location("gs://bucket/prefix/slug/*/mart.parquet") == []


def test_glob_senza_match_ritorna_vuoto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "lab_connectors.gcs.client.list_objects",
        lambda *_a, **_k: [{"name": "prefix/slug/altro.txt"}],
    )
    assert sql_page._urls_from_location("gs://bucket/prefix/slug/*/mart.parquet") == []


# ── Dataset → tabelle MART ────────────────────────────────────────────


def _registry_v2() -> Registry:
    return Registry.from_dict(
        {
            "schema_version": 2,
            "repo": "demo",
            "gcs": {"prefix": "demo/", "clean": "year"},
            "datasets": [
                {"slug": "alpha", "partitions": {"2025": 10}},
                {"slug": "beta", "partitions": {"2025": 5}},
            ],
            "marts": [
                {
                    "slug": "alpha__m_flat",
                    "dataset": "alpha",
                    "table": "m_flat",
                    "layout": "flat",
                },
                {
                    "slug": "alpha__m_year",
                    "dataset": "alpha",
                    "table": "m_year",
                    "layout": "year",
                    "year": 2025,
                    "primary_key": ["anno", "regione"],
                },
                {
                    "slug": "gamma__m_glob",
                    "dataset": "gamma",
                    "table": "m_glob",
                    "layout": "glob",
                },
            ],
        }
    )


def test_dataset_con_mart_e_location_derivate() -> None:
    datasets = sql_page._get_datasets_with_marts(_registry_v2())
    by_slug = {ds["slug"]: ds for ds in datasets}

    assert set(by_slug) == {"alpha", "gamma"}  # beta senza marts è escluso
    alpha = by_slug["alpha"]["marts"]
    assert [m["slug"] for m in alpha] == ["alpha__m_flat", "alpha__m_year"]
    assert alpha[0]["location_path"] == ("gs://dataciviclab-mart/demo/alpha/m_flat.parquet")
    assert alpha[1]["location_path"] == ("gs://dataciviclab-mart/demo/alpha/2025/m_year.parquet")
    assert alpha[1]["primary_key"] == ["anno", "regione"]
    assert by_slug["gamma"]["marts"][0]["location_path"] == (
        "gs://dataciviclab-mart/demo/gamma/*/m_glob.parquet"
    )


def test_dataset_senza_mart_escluso_dal_registry() -> None:
    reg = Registry.from_dict(
        {
            "schema_version": 2,
            "repo": "vuoto",
            "gcs": {"prefix": "vuoto/", "clean": "year"},
            "datasets": [{"slug": "solo_clean", "partitions": {"2025": 1}}],
            "marts": [],
        }
    )
    assert sql_page._get_datasets_with_marts(reg) == []


def test_mart_label() -> None:
    label = sql_page._mart_label({"table": "m_year", "layout": "year", "year": 2025})
    assert label == "m_year (year · 2025)"
    assert sql_page._mart_label({"table": "m_flat", "layout": "flat", "year": 2025}) == (
        "m_flat (flat · 2025)"
    )


# ── CTE, alias e query ────────────────────────────────────────────────


def test_cte_singolo_file_e_lista() -> None:
    assert (
        sql_page._cte_from_urls(["https://x/a.parquet"])
        == "SELECT * FROM read_parquet('https://x/a.parquet')"
    )
    assert sql_page._cte_from_urls(["https://x/a.parquet", "https://x/b.parquet"]) == (
        "SELECT * FROM read_parquet(['https://x/a.parquet', 'https://x/b.parquet'])"
    )


def test_cte_escapia_apostrofo() -> None:
    assert sql_page._cte_from_urls(["https://x/a'b.parquet"]) == (
        "SELECT * FROM read_parquet('https://x/a''b.parquet')"
    )


def test_default_query_usa_mart_input() -> None:
    assert sql_page._default_query("alpha__m_flat") == ("SELECT * FROM mart_input LIMIT 10")


def test_build_query_espone_mart_input_e_alias_clean_input() -> None:
    wrapped = sql_page._build_query(
        "SELECT * FROM clean_input", "SELECT * FROM read_parquet('https://x/a.parquet')", 100
    )
    assert wrapped == (
        "WITH mart_input AS (SELECT * FROM read_parquet('https://x/a.parquet')), "
        "clean_input AS (SELECT * FROM mart_input) "
        "SELECT * FROM clean_input LIMIT 100"
    )


def test_build_query_con_with_utente_aggiunge_le_cte_mart() -> None:
    wrapped = sql_page._build_query(
        "WITH x AS (SELECT * FROM clean_input) SELECT * FROM x",
        "SELECT * FROM read_parquet('https://x/a.parquet')",
        100,
    )
    assert wrapped.startswith(
        "WITH mart_input AS (SELECT * FROM read_parquet('https://x/a.parquet')), "
        "clean_input AS (SELECT * FROM mart_input), x AS ("
    )
    assert wrapped.endswith("SELECT * FROM x LIMIT 100")


def test_build_query_con_with_recursive() -> None:
    wrapped = sql_page._build_query(
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r WHERE n < 3) SELECT * FROM r",
        "SELECT * FROM read_parquet('https://x/a.parquet')",
        100,
    )
    assert wrapped.startswith(
        "WITH RECURSIVE mart_input AS (SELECT * FROM read_parquet('https://x/a.parquet')), "
        "clean_input AS (SELECT * FROM mart_input), r(n) AS ("
    )


def test_build_query_rispetta_limit_esistente() -> None:
    wrapped = sql_page._build_query(
        "SELECT * FROM mart_input LIMIT 5",
        "SELECT * FROM read_parquet('https://x/a.parquet')",
        100,
    )
    assert wrapped.endswith("SELECT * FROM mart_input LIMIT 5")
    assert "LIMIT 100" not in wrapped


def test_nessun_fallback_clean_nella_pagina() -> None:
    assert not hasattr(sql_page, "_urls_from_years")
