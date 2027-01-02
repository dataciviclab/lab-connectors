# Changelog

## 0.22.1 — 2027-01-02

### Changed

- Pagina SQL condivisa: esecuzione delle query temporaneamente sospesa per
  manutenzione. Elenco dei dataset e schema restano consultabili.

## 0.22.0 — 2026-12-28

### Added

- Contratto pubblico P1: export package di `probe_url_headers`, `parse_sparql_xml`,
  `ResponseLike` (`lab_connectors.http`), `public_url` (`lab_connectors.gcs`),
  `normalize_prefix` (`lab_connectors.registry`).
- `gcs_httpfs_config()` e `GcsHttpfsConfig` in `lab_connectors.duckdb`: copia
  indipendente della configurazione httpfs/GCS; `open_connection`/`safe_connect`
  accettano `Mapping` (quindi il `TypedDict`).
- `lab_connectors.testing.__all__` esplicito (`FakeHttpClient`, `fake_response`).
- Documentazione P2: matrice di stabilità API (Stable/Legacy/Deprecated/Internal),
  sezioni per `discovery`, `branding`, `formatters`, `theme`, `sql_page`,
  `open_connection`, `gcs_httpfs_config` e contratto completo di `probe_url_headers`.
- Release workflow: gate test offline (`-m "not smoke"` con extra
  `dev,mcp,gcs,duckdb`, via action org `python-setup` pinnata a SHA), verifica
  tag su `main` e smoke della wheel; publish PyPI trusted; GitHub Release con
  note generate in job separato (`contents: write` solo lì).

### Changed

- `gcs_connect()` usa `gcs_httpfs_config()` e non il dict legacy mutabile
  `GCS_S3_CONFIG` (che resta disponibile come simbolo deprecato).
- `parse_sparql_xml` è pubblica; l'alias privato `_parse_sparql_xml` resta
  temporaneamente per il consumer legacy.
- Documentazione renderizzata su README/API reference; `theme` e
  `years_from_registry` sono classificati Legacy.

### Fixed

- Redazione URL firmati annidati in parametri codificati con `%` (anche in redirect
  ed eccezioni di `requests`), a qualunque livello di codifica (#130).
- Icona e marchio visibili correttamente nel tema scuro di Streamlit (#131).

### Compatibility notes

- `testing.__all__` restringe `from lab_connectors.testing import *` ai soli
  `FakeHttpClient`/`fake_response`.
- `GCS_S3_CONFIG` non pilota più `gcs_connect()`; non usarlo nei nuovi consumer
  (usare `gcs_httpfs_config()` o URL HTTPS).
