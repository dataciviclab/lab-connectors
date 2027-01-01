# lab-connectors — Libreria condivisa del DataCivicLab

Package Python condiviso per i repo del DataCivicLab: servizi condivisi
(HTTP client, MCP server core, client GCS, path contract GCS, DuckDB,
registry, discovery, formatters, branding, utility per test).

## Package e moduli ufficiali

| Package / modulo | Cosa fa |
|---|---|
| [`lab_connectors.http`](docs/api-reference.md#lab_connectorshttp) | HTTP client con SSL fallback, retry, timeout, circuit breaker; SPARQL; probe; redazione URL firmati |
| [`lab_connectors.gcs`](docs/api-reference.md#lab_connectorsgcs) | Client GCS (list, upload, verify) + path contract canonici |
| [`lab_connectors.duckdb`](docs/api-reference.md#lab_connectorsduckdb) | Connessioni DuckDB (`safe_connect`, `open_connection`, `gcs_connect`) |
| `lab_connectors.duckdb.queries` | Query helpers high-level per clean/mart |
| `lab_connectors.duckdb.sql_page` | Pagina SQL Streamlit condivisa (`render_sql_query`) |
| [`lab_connectors.registry`](docs/api-reference.md#lab_connectorsregistry) | Modelli, client e utility per `registry/registry.json` |
| [`lab_connectors.discovery`](docs/api-reference.md#lab_connectorsdiscovery) | Primitive condivise di source exploration |
| [`lab_connectors.mcp`](docs/api-reference.md#lab_connectorsmcp) | Infrastruttura server MCP: factory, error handling, logging, cache |
| [`lab_connectors.formatters`](docs/api-reference.md#lab_connectorsformatters) | Formattazione numerica italiana |
| [`lab_connectors.branding`](docs/api-reference.md#lab_connectorsbranding) | Marchio e attribuzione per dashboard Streamlit |
| `lab_connectors.theme` (Legacy) | Generatore config tema Streamlit, congelato in attesa di decisione |
| [`lab_connectors.testing`](docs/api-reference.md#lab_connectorstesting) | `FakeHttpClient`, `fake_response` e CLI `audit-test-markers` |

Stati API (**Stable / Legacy / Deprecated / Internal**) e matrice completa dei simboli sono in [docs/api-reference.md](docs/api-reference.md#stati-api-e-matrice-di-stabilità). Import canonico: dal package o dal modulo ufficiale indicato; la radice `lab_connectors` mantiene solo gli export lazy di compatibilità.

---

## Installazione

```bash
# Solo client HTTP / registry / GCS path contract
pip install lab-connectors

# Con MCP core
pip install lab-connectors[mcp]

# Con DuckDB (safe_connect, query helpers, sql_page)
pip install lab-connectors[duckdb]

# Con SDK GCS
pip install lab-connectors[gcs]

# Sviluppo locale (tutto)
pip install -e ".[dev,mcp,gcs,duckdb]"
```

Per i consumer si raccomanda una versione esplicita da PyPI (o un pin equivalente); `main` non è una dipendenza stabile.

## HTTP client

Pattern canonico del Lab per chiamate HTTP: retry, SSL fallback, timeout.

```python
from lab_connectors.http import HttpClient

client = HttpClient(timeout=15)
result = client.get("https://www.dati.salute.gov.it/sitemap-0.xml")
assert result.is_ok
```

Include anche client SPARQL (`execute_sparql`, `discover_graphs`, `parse_sparql_xml`,
`fetch_csv`, `infer_schema`), `probe_url_headers()` per la verifica degli header
della fonte, `ResponseLike` come contratto minimo della risposta e `download()`
per file binari con stesso fallback/retry. Tutti gli import pubblici sono da
`lab_connectors.http`.

## MCP server core

Factory standardizzata per i server MCP del Lab: init, error handling, logging, cache.

```python
from lab_connectors.mcp import create_mcp_server

mcp = create_mcp_server(
    name="toolkit",
    instructions="Read-only MCP per ispezione pipeline toolkit.",
)
```

`guard()` / `guard_timed()` per error handling standard, `McpError`/`ErrorCode`
(22 codici), `McpLogger` per logging strutturato, `TtlCache` per cache thread-safe.

## GCS

Client GCS unificato con 3 modalità (SDK, HTTP API, auto-fallback) e **path
contract canonici** — i path di tutti gli artifact del Lab su GCS, risolvibili
con `resolve()`, `gs_url()`, `https_url()`. Include upload/verifica
(`upload_file`, `upload_string`, `object_exists`).

```python
from lab_connectors.gcs import resolve, location_urls, public_url

path = resolve("clean_parquet", slug="ispra_ru_base", year=2024)
# → "ispra_ru_base/2024/ispra_ru_base_2024_clean.parquet"

# location.path del registry → URL leggibili da DuckDB
urls = location_urls({"path": "gs://dataciviclab-clean/p/s/2024/s_2024_clean.parquet"})

# gs:// o s3:// → URL HTTPS pubblico
public_url("gs://dataciviclab-clean/p/s/file.parquet")
```

Tutti gli export GCS (client, path contract, `signed_url`/`clean_url`, `expand_glob`,
`get_bucket`, `load_contract`, `clear_glob_cache`, …) si importano da
`lab_connectors.gcs`.

`location_urls()` è il contratto unico per "location del registry → file
leggibili": gestisce path puntuali, glob multi-anno (`*` sostituito con
l'anno) e espansione del glob via listing (`expand_glob`, con `auth=True` per
bucket privati).

`clean_url()` / `signed_url()` generano URL V4 firmati (ADC → impersonazione
SA → `signBlob`); `mart` resta pubblico. Il TTL è configurabile (default
`DEFAULT_SIGNED_URL_TTL`, env `DCL_GCS_SIGNED_URL_TTL`); il signer si passa
via argomento o `DCL_GCS_SIGNER`. Il metodo HTTP è incluso nella firma
(`method="GET"` predefinito, oppure `"HEAD"`): l'URL va usato con lo stesso
metodo con cui è stato firmato.

`object_exists()` restituisce `True` per 2xx e `False` **solo** per 404:
401/403/5xx o errore di rete sollevano `GcsObjectError` (`.status`), così un
oggetto non accessibile non viene confuso con uno mancante. Gli URL firmati
non devono finire in log/errori: `lab_connectors.http` offre `redact_url()`,
`redact_urls()` e `redact_exception()`, già usati da `HttpClient`, `download()`
e `probe_url_headers()`.

## DuckDB

Context manager che elimina il pattern `connect() + try/finally + close()`.

```python
from lab_connectors.duckdb import safe_connect, open_connection, gcs_connect, gcs_httpfs_config

with safe_connect(":memory:") as con:
    result = con.execute("SELECT 1 AS x").fetchall()

# Connessione persistente (chiusura a carico del chiamante)
con = open_connection(":memory:", extensions=["httpfs"], config=gcs_httpfs_config())
try:
    con.execute("SELECT 1").fetchone()
finally:
    con.close()
```

`gcs_connect()` legge parquet direttamente da GCS: URL `https://...` in modo
nativo (senza estensioni, stabile); path `gs://...` o `s3://...` — inclusi
glob multi-year come `gs://bucket/slug/*/*.parquet` — caricando httpfs.
`gcs_httpfs_config()` restituisce una copia indipendente della configurazione
httpfs/GCS; `GCS_S3_CONFIG` è deprecato. La connessione accetta un `Mapping`
(quindi anche il `TypedDict` `GcsHttpfsConfig`).

`load_mart_table()`, `load_clean()`, `query_clean()`, `load_mart_flat()`,
`count_rows()`, `detect_local_root()` e `years_from_registry()` (quest'ultima
**Legacy**: restituisce solo gli estremi del `period`; usare `year_range` o
`published_years` del registry) caricano dati da GCS come DataFrame — il punto
di partenza per le dashboard Streamlit:

```python
from lab_connectors.duckdb.queries import load_mart_table, query_clean

df = load_mart_table("rna_aiuti_stato", "mart_aiuti_per_regione", 2023)

df = query_clean(
    "rna_aiuti_stato",
    "SELECT regione_beneficiario, SUM(elemento_aiuto) AS totale "
    "FROM clean_input GROUP BY regione_beneficiario ORDER BY totale DESC",
)
```

Le funzioni accettano `source="auto"|"local"|"gcs"` e, per il caso
"`out/data` parziale", `fallback_remote=True` (riprova una volta su GCS quando
il file locale manca). Con `registry=` il prefix GCS viene derivato da
`location.path`, senza hardcodarlo nella dashboard.

`render_sql_query()` del modulo ufficiale `lab_connectors.duckdb.sql_page` monta
la pagina SQL Streamlit condivisa; richiede `streamlit` nel consumer e `pandas`
dall'extra `[duckdb]`. È **MART-first**: seleziona dataset e tabella da
`registry.marts`, risolve `mart.location.path` (flat/year/glob, MART pubblico) e
non usa CLEAN. La tabella virtuale canonica è `mart_input`; `clean_input` resta
un alias di compatibilità per query e template esistenti.

## Registry

Modelli e client per `registry/registry.json` — il catalogo degli artifact di ogni repo.

```python
from pathlib import Path

from lab_connectors.registry import load_registry

reg = load_registry(Path("rna-aiuti-stato/registry/registry.json"))
# oppure da GitHub
reg = load_registry_github("rna-aiuti-stato")

for ds in reg.datasets:
    print(f"{ds.slug}: {ds.period} ({len(ds.columns)} cols)")

for sig in reg.signals:
    print(f"{sig.id}: {sig.status} — {sig.detail}")
```

`registry_to_dict()` converte le dataclass in dict per backward compat.
Tutti i modelli e le utility si importano da `lab_connectors.registry`.

Utility condivise per i consumer (tutte da `lab_connectors.registry`):

```python
from lab_connectors.registry import (
    latest_published_year,   # ultimo anno con partizione pubblicata
    to_url_slug,             # slug interno → slug URL pubblico (Explorer)
    year_range,              # tutti gli anni del period (non solo start/end)
    normalize_prefix,        # prefisso GCS con slash finale
    clean_location,          # location clean derivata dal contratto v2
    mart_location,           # location mart derivata dal contratto v2
)

to_url_slug("istat_housing_crowding")          # "housing-crowding"
latest_published_year(reg, "ispra_ru_base")    # 2024
year_range(reg, slug="ispra_ru_base")          # [2019, ..., 2024]
normalize_prefix("open-politica")              # "open-politica/"
```

## Discovery, formattazione e branding

- **`lab_connectors.discovery`** — primitive condivise di source exploration:
  link extraction (`extract_data_links`, `group_links`), classificazione URL
  (`is_sdmx_url`, `resolve_preview_kind`), inferenze (`infer_years`, `infer_topics`).
- **`lab_connectors.formatters`** — `fmt_eur`, `fmt_num`, `fmt_pct`, `fmt_usd`.
- **`lab_connectors.branding`** — `apply_branding` per il marchio delle dashboard
  Streamlit; richiede `streamlit` nel consumer.
- **`lab_connectors.theme`** — **Legacy/congelato**, in attesa di decisione:
  non usare in nuovi consumer.

## Testing

`FakeHttpClient` e `fake_response` (i soli nomi in `lab_connectors.testing.__all__`)
sostituiscono le chiamate HTTP reali con risposte pre-configurate, senza
monkeypatch. CLI `audit-test-markers` per verificare la copertura dei marker
pytest obbligatori.

## Cosa NON sta qui

- workflow canonici di pipeline (stanno in `toolkit`)
- skill e playbook (stanno in `lab-ops`)
- logica core di dataset (stanno nei repo dominio)
- tool MCP di dominio specifici (stanno in [`dataciviclab/dcl-mcp`](https://github.com/dataciviclab/dcl-mcp) o nei rispettivi repo)

### Ex `mcp_servers/github-discussions` — migrato a dcl-mcp

Il server MCP per GitHub Discussions che viveva qui (`mcp_servers/`) è
migrato in [`dataciviclab/dcl-mcp`](https://github.com/dataciviclab/dcl-mcp)
insieme al resto del server unico del Lab (context + discussions +
`gcs_query`). Questa libreria resta ciò che deve essere: infrastruttura
condivisa (HTTP, MCP core, GCS, DuckDB, registry) — non server di dominio.

## Test

```bash
pytest tests/
ruff check lab_connectors/
mypy lab_connectors/
```
