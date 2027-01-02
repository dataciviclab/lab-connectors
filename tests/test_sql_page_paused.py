"""Pagina SQL in manutenzione: si consulta lo schema, non si esegue nulla."""

from __future__ import annotations

import pytest

from lab_connectors.duckdb import core, sql_page


def _app() -> None:
    from lab_connectors.duckdb.sql_page import render_sql_query
    from lab_connectors.registry import Registry

    render_sql_query(
        registry=Registry.from_dict(
            {
                "schema_version": 1,
                "datasets": [
                    {
                        "slug": "demo",
                        "location": {"path": "gs://dataciviclab-clean/a.parquet"},
                        "columns": [{"name": "id", "type": "BIGINT"}],
                    }
                ],
            }
        )
    )


@pytest.mark.policy
def test_nessuna_query_eseguibile(monkeypatch: pytest.MonkeyPatch) -> None:
    testing = pytest.importorskip("streamlit.testing.v1")

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("non deve essere chiamata")

    monkeypatch.setattr(core, "safe_connect", forbidden)
    monkeypatch.setattr(sql_page, "_urls_from_location", forbidden)
    at = testing.AppTest.from_function(_app, default_timeout=30).run()
    run_button = at.button[0]
    assert run_button.disabled
    at.text_area[0].set_value("SELECT 1")
    with monkeypatch.context() as forced:  # anche un clic forzato non esegue nulla
        forced.setattr("streamlit.button", lambda label, **_k: "Esegui" in label)
        forced.setattr(
            "streamlit.delta_generator.DeltaGenerator.button",
            lambda _self, label, **_k: "Esegui" in label,
        )
        at.run()
    assert not at.exception and not at.error
    assert [i.value for i in at.info] == [sql_page.EXECUTION_PAUSED]
    assert len(at.dataframe) == 1  # solo lo schema
