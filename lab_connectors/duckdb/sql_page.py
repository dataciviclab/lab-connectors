"""Pagina SQL interattiva riutilizzabile per ogni dashboard Streamlit.

Interroga esclusivamente le tabelle **MART** pubblicate nel registry
(``registry.marts``): la pagina condivisa è MART-first e non espone più
CLEAN come canale SQL arbitrario. La tabella virtuale canonica è
``mart_input``; ``clean_input`` resta un alias di compatibilità per le query
e i template esistenti.
"""

from __future__ import annotations

import time
from typing import Any

MART_CTE = "mart_input"
LEGACY_CTE = "clean_input"


def render_sql_query(
    *,
    registry: Any,
    years: list[int] | None = None,
    prefix: str = "",
    default_slug: str | None = None,
    title: str = "🧪 Query SQL",
    description: str = (
        "Scrivi query SQL sui dataset pubblici. "
        "Usa ``mart_input`` (alias legacy ``clean_input``) come nome della tabella "
        "virtuale — viene risolta automaticamente sulla tabella MART selezionata."
    ),
    max_rows: int = 1000,
    templates: dict[str, str | None] | None = None,
) -> None:
    """Render a complete SQL query page.

    Args:
        registry: Registry object (da load_registry()) con la sezione ``marts``.
        years: Ignorato (compatibilità della firma); l'anno viene dalla tabella MART.
        prefix: Ignorato (compatibilità della firma); il path viene da
            ``mart.location.path`` nel registry.
        default_slug: Slug dataset preselezionato (se None, primo con MART).
        title: Titolo della pagina.
        description: Descrizione sotto il titolo.
        max_rows: Numero massimo di righe da restituire.
        templates: Query predefinite mostrate in un selectbox (nome → SQL,
            ``None`` = query di default). Se presente, il template scelto
            diventa il valore iniziale dell'editor.

    """
    import streamlit as st

    from lab_connectors.duckdb.core import safe_connect

    st.title(title)
    st.markdown(description)

    # ── Dataset con almeno una tabella MART ────────────────────────────────────
    datasets = _get_datasets_with_marts(registry)
    slug_list = [ds["slug"] for ds in datasets]
    slug_to_ds = {ds["slug"]: ds for ds in datasets}

    if not slug_list:
        st.error(
            "Nessun dataset con tabelle **MART** nel registry. "
            "La pagina SQL interroga solo il layer MART."
        )
        return

    # ── Selectbox dataset ──────────────────────────────────────────────────────
    idx = 0
    if default_slug and default_slug in slug_list:
        idx = slug_list.index(default_slug)

    selected_slug = st.selectbox(
        "📋 Dataset",
        slug_list,
        index=idx,
        format_func=lambda s: f"{s} ({len(slug_to_ds[s]['marts'])} MART)",
    )

    ds_info = slug_to_ds[selected_slug]
    marts = ds_info["marts"]
    mart_by_slug = {m["slug"]: m for m in marts}

    # ── Selectbox tabella MART (se il dataset ne ha più di una) ───────────────
    if len(marts) == 1:
        selected_mart = marts[0]
    else:
        selected_mart_slug = st.selectbox(
            "📊 Tabella MART",
            list(mart_by_slug),
            format_func=lambda m: _mart_label(mart_by_slug[m]),
        )
        selected_mart = mart_by_slug[selected_mart_slug]

    mart_meta = [f"layout `{selected_mart['layout']}`"]
    if selected_mart.get("year") is not None:
        mart_meta.append(f"anno `{selected_mart['year']}`")
    if selected_mart.get("primary_key"):
        mart_meta.append("PK " + ", ".join(f"`{k}`" for k in selected_mart["primary_key"]))
    st.caption(f"Tabella MART: `{selected_mart['slug']}` · " + " · ".join(mart_meta))

    with st.expander(f"MART: {selected_mart['slug']}", expanded=False):
        st.markdown(
            "\n".join(
                [
                    f"- **Tabella**: `{selected_mart['table']}`",
                    f"- **Layout**: `{selected_mart['layout']}`",
                    f"- **Anno**: `{selected_mart['year']}`",
                    f"- **Primary key**: `{', '.join(selected_mart['primary_key']) or '—'}`",
                    f"- **Location**: `{selected_mart['location_path']}`",
                    "",
                    "Colonne: esegui `DESCRIBE SELECT * FROM mart_input` nel riquadro SQL.",
                ]
            )
        )

    # ── Template (opzionali) ───────────────────────────────────────────────────
    default_sql = _default_query(selected_mart["slug"])
    if templates:
        template_name = st.selectbox("Template", list(templates.keys()))
        template_sql = templates.get(template_name)
        if template_sql:
            default_sql = template_sql

    # ── Editor SQL ─────────────────────────────────────────────────────────────
    default_sql = st.session_state.get("sql_query_sql", default_sql)
    sql = st.text_area(
        "SQL",
        value=default_sql,
        height=150,
        key="sql_query_sql",
        label_visibility="collapsed",
        help=(
            "Usa `mart_input` (alias legacy `clean_input`) come tabella. "
            "La CTE viene risolta automaticamente sulla tabella MART selezionata."
        ),
    )

    # ── Pulsanti ───────────────────────────────────────────────────────────────
    col_exec, col_hist = st.columns([3, 1])
    with col_exec:
        execute = st.button(
            "▶️ Esegui",
            type="primary",
            width="stretch",
        )
    with col_hist:
        show_hist = st.button(
            "📜 Storico",
            width="stretch",
        )

    # ── Storico ────────────────────────────────────────────────────────────────
    history = st.session_state.setdefault("sql_history", [])

    if show_hist and history:
        st.subheader("📜 Storico")
        for i, entry in enumerate(reversed(history[-8:])):
            label = entry["sql"][:60].replace("\n", " ")
            if len(entry["sql"]) > 60:
                label += "…"
            col_a, col_b = st.columns([6, 1])
            ref = f"{entry['slug']}.{entry['table']}" if entry.get("table") else entry["slug"]
            with col_a:
                if st.button(
                    f"`{ref}` {label}",
                    key=f"hist_{i}",
                    help=f"{entry['rows']} righe · {entry['time']}",
                ):
                    st.session_state.sql_query_sql = entry["sql"]
                    st.rerun()
            with col_b:
                st.caption(f"{entry['rows']} rows")
        if st.button("Svuota storico", key="clear_hist"):
            st.session_state.sql_history = []
            st.rerun()

    # ── Esecuzione query ───────────────────────────────────────────────────────
    if execute:
        with st.spinner(f"Esecuzione su `{selected_slug}.{selected_mart['table']}` via DuckDB…"):
            try:
                location_path = selected_mart.get("location_path", "")
                if not location_path:
                    st.info(
                        "Questa tabella **MART** non espone `location.path` nel registry: "
                        "non è interrogabile da qui."
                    )
                    return
                urls = _urls_from_location(location_path)
                if not urls:
                    st.warning(
                        "Layout MART non risolto dal registry "
                        f"(`{location_path}`) o nessun file trovato. "
                        "La pagina SQL non ricade su CLEAN."
                    )
                    return
                wrapped_sql = _build_query(sql, _cte_from_urls(urls), max_rows)

                # Esegui
                t0 = time.perf_counter()
                with safe_connect() as con:
                    df = con.sql(wrapped_sql).df()
                elapsed = time.perf_counter() - t0

                n_rows = len(df)
                is_truncated = n_rows >= max_rows

                # Metriche
                m1, m2, m3 = st.columns(3)
                m1.metric("Righe restituite", f"{n_rows:,}")
                m2.metric("Tempo esecuzione", f"{elapsed:.2f}s")
                file_label = "1 file" if len(urls) == 1 else f"{len(urls)} file"
                m3.metric("Parquet letti", file_label)

                if is_truncated:
                    st.info(
                        f"Risultato troncato a {max_rows} righe. "
                        "Aumenta il limite o aggiungi ``LIMIT`` nella query."
                    )

                if n_rows == 0 and not is_truncated:
                    st.success("Query eseguita correttamente — **0 righe** restituite.")
                elif n_rows > 0:
                    st.dataframe(
                        df,
                        width="stretch",
                        column_config={
                            col: st.column_config.Column(col, width="medium")
                            for col in df.columns[:8]
                        },
                    )

                    # Download CSV
                    csv_data = df.to_csv(index=False).encode("utf-8")
                    st.download_button(
                        ":material/download: Scarica CSV",
                        data=csv_data,
                        file_name=(
                            f"{selected_slug}_{selected_mart['table']}_query_{int(time.time())}.csv"
                        ),
                        mime="text/csv",
                    )

                # Storico
                st.session_state.sql_history.append(
                    {
                        "slug": selected_slug,
                        "table": selected_mart["table"],
                        "sql": sql,
                        "rows": n_rows,
                        "time": f"{elapsed:.2f}s",
                    }
                )

                # SQL eseguita in expander (debug)
                with st.expander("SQL effettivamente eseguita", expanded=False):
                    st.code(wrapped_sql, language="sql")

            except Exception as e:
                st.error(f"Errore durante l'esecuzione: {e}")
                if "404" in str(e):
                    st.info(
                        "Il file Parquet MART non è stato trovato su GCS. "
                        "Controlla la tabella o il layout nel registry."
                    )
                if "wrapped_sql" in locals():
                    with st.expander("SQL che ha causato l'errore", expanded=True):
                        st.code(wrapped_sql, language="sql")


# ── Helper interni ─────────────────────────────────────────────────────────────


def _mart_info(mart: Any) -> dict[str, Any]:
    """Metadati serializzabili di una tabella ``Mart`` del registry."""
    location = getattr(mart, "location", None)
    dataset = str(getattr(mart, "dataset", "") or "")
    table = str(getattr(mart, "table", "") or "")
    slug = str(getattr(mart, "slug", "") or f"{dataset}__{table}")
    return {
        "slug": slug,
        "dataset": dataset,
        "table": table,
        "layout": str(getattr(mart, "layout", "") or "flat"),
        "year": getattr(mart, "year", None),
        "primary_key": list(getattr(mart, "primary_key", []) or []),
        "location_path": str(getattr(location, "path", "") or ""),
    }


def _get_datasets_with_marts(registry: Any) -> list[dict[str, Any]]:
    """Dataset del registry con le rispettive tabelle MART.

    Include anche eventuali dataset presenti solo in ``marts`` (non nei
    ``datasets`` del registry) così nessuna tabella pubblicata resta invisibile.
    I dataset senza MART sono esclusi: la pagina SQL è MART-first.
    """
    marts_by_dataset: dict[str, list[dict[str, Any]]] = {}
    for mart in getattr(registry, "marts", None) or []:
        info = _mart_info(mart)
        if not info["dataset"]:
            continue
        marts_by_dataset.setdefault(info["dataset"], []).append(info)

    datasets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ds in getattr(registry, "datasets", None) or []:
        slug = str(getattr(ds, "slug", "") or "")
        if not slug or slug in seen:
            continue
        marts = marts_by_dataset.get(slug, [])
        if not marts:
            continue
        seen.add(slug)
        datasets.append(
            {
                "slug": slug,
                "name": str(getattr(ds, "name", "") or ""),
                "description": str(getattr(ds, "description", "") or ""),
                "marts": marts,
            }
        )
    for slug, marts in marts_by_dataset.items():
        if slug in seen:
            continue
        seen.add(slug)
        datasets.append({"slug": slug, "name": slug, "description": "", "marts": marts})
    datasets.sort(key=lambda ds: ds["slug"])
    return datasets


def _mart_label(mart: dict[str, Any]) -> str:
    """Etichetta leggibile per il selectbox delle tabelle MART."""
    parts = [str(mart["table"])]
    layout = mart.get("layout")
    if layout:
        parts.append(str(layout))
    if mart.get("year") is not None:
        parts.append(str(mart["year"]))
    return f"{parts[0]} ({' · '.join(parts[1:])})" if len(parts) > 1 else parts[0]


def _urls_from_location(location_path: str) -> list[str]:
    """URL HTTPS pubblici dei parquet MART descritti da ``location.path``.

    Delega a ``lab_connectors.gcs.paths.location_urls`` (contratto unico
    condiviso con Explorer e dashboard). Ritorna ``[]`` se il path non è
    ``gs://``, se il glob non produce match o se il listing fallisce: la
    pagina lo mostra e non ricade su CLEAN.
    """
    from lab_connectors.gcs.paths import location_urls

    try:
        return location_urls(location_path)
    except Exception:  # rete/permessi: la pagina mostra l'avviso
        return []


def _cte_from_urls(urls: list[str]) -> str:
    """CTE della tabella virtuale da una lista di URL parquet."""
    quoted = [u.replace("'", "''") for u in urls]
    if len(quoted) == 1:
        return f"SELECT * FROM read_parquet('{quoted[0]}')"
    paths = "', '".join(quoted)
    return f"SELECT * FROM read_parquet(['{paths}'])"


def _build_query(sql: str, cte_expr: str, max_rows: int) -> str:
    """Wrap user SQL with MART CTE, legacy alias and LIMIT."""
    q = sql.strip().rstrip(";")
    ctes = f"{MART_CTE} AS ({cte_expr}), {LEGACY_CTE} AS (SELECT * FROM {MART_CTE})"
    if q.upper().startswith("WITH"):
        rest = q[4:].lstrip()
        if rest.upper().startswith("RECURSIVE"):
            rest = rest[len("RECURSIVE") :].lstrip()
            q = f"WITH RECURSIVE {ctes}, {rest}"
        else:
            q = f"WITH {ctes}, {rest}"
    else:
        q = f"WITH {ctes} {q}"
    if "LIMIT" not in q.upper():
        q += f" LIMIT {max_rows}"
    return q


def _default_query(slug: str) -> str:
    """Default query for a mart slug."""
    return f"SELECT * FROM {MART_CTE} LIMIT 10"
