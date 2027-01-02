# lab-connectors — API reference

Riferimento del contratto pubblico di `lab-connectors`. Il README principale è la panoramica.

## Stati API e matrice di stabilità

Ogni nome esportato ha uno stato esplicito:

- **Stable** — API pubblica supportata; la documentazione è obbligatoria.
- **Legacy** — ancora disponibile, ma non consigliata per nuovi utilizzi; sono documentati stato e sostituzione.
- **Deprecated** — sostituzione definita e percorso di rimozione annunciato.
- **Internal** — nessuna garanzia di compatibilità; non fa parte del contratto e non è documentata come API pubblica (es. `PROBE_TIMEOUT`, `classify_probe_error`, `_FakeResponse`, `duckdb.core` e gli helper con prefisso `_`).

Matrice dei simboli esportati (per i moduli ufficiali `duckdb.queries` e `duckdb.sql_page` la matrice elenca l'API pubblica del modulo):

| Modulo | Stable | Legacy | Deprecated |
|---|---|---|---|
| `lab_connectors.http` | `CircuitOpenError`, `HttpClient`, `HttpFallbackError`, `HttpResult`, `ResponseLike`, `curl_sparql`, `discover_graphs`, `download`, `execute_sparql`, `execute_sparql_rows`, `execute_sparql_rows_curl`, `fetch_csv`, `infer_schema`, `is_signed_url`, `parse_sparql_xml`, `probe_url_headers`, `redact_exception`, `redact_url`, `redact_urls` | — | — |
| `lab_connectors.gcs` | `GcsObjectError`, `list_objects`, `object_exists`, `upload_file`, `upload_string`, `CLEAN_BUCKET`, `MART_BUCKET`, `clean_url`, `clear_glob_cache`, `expand_glob`, `get_bucket`, `glob_to_regex`, `gs_url`, `https_url`, `load_contract`, `location_urls`, `mart_parquet`, `parse_gs_url`, `pipeline_run`, `public_url`, `resolve`, `signed_url` | — | — |
| `lab_connectors.duckdb` | `GcsHttpfsConfig`, `gcs_connect`, `gcs_httpfs_config`, `open_connection`, `safe_connect` | — | `GCS_S3_CONFIG` |
| `lab_connectors.duckdb.queries` | `SourceMode`, `is_missing_local_file_error`, `load_mart_table`, `load_mart_all_years`, `load_mart_flat`, `load_clean`, `query_clean`, `count_rows`, `detect_local_root` | `years_from_registry` | — |
| `lab_connectors.duckdb.sql_page` | `render_sql_query` | — | — |
| `lab_connectors.registry` | `URL_SLUG_OVERRIDES`, `Column`, `Dataset`, `Location`, `Mart`, `Registry`, `Run`, `Signal`, `clean_location`, `latest_published_year`, `load_registry`, `load_registry_github`, `load_registry_local`, `load_registry_url`, `mart_location`, `normalize_prefix`, `published_years`, `registry_to_dict`, `to_url_slug`, `year_range` | — | — |
| `lab_connectors.mcp` | `CacheStats`, `ErrorCode`, `McpError`, `McpLogger`, `TtlCache`, `create_mcp_server`, `get_mcp_logger`, `guard`, `guard_timed` | — | — |
| `lab_connectors.discovery` | `CANDIDATE_EXTENSIONS`, `DATA_EXTENSIONS`, `EXTENDED_EXTENSIONS`, `PREVIEW_KINDS`, `YEAR_COLUMN_HINTS`, `DataLink`, `LinkGroup`, `extract_candidate_links`, `extract_data_links`, `extract_filename`, `extract_prefix`, `extract_years`, `extract_years_from_columns`, `extract_years_from_filename`, `filename_from_content_disposition`, `group_links`, `infer_granularity`, `infer_granularity_from_name_and_columns`, `infer_topics`, `infer_years`, `infer_years_from_columns`, `is_file_like`, `is_html_content`, `is_sdmx_url`, `is_sparql_endpoint`, `resolve_format`, `resolve_preview_kind`, `suggest_years` | — | — |
| `lab_connectors.testing` | `FakeHttpClient`, `fake_response` | — | — |
| `lab_connectors.branding` | `DEFAULT_LICENSE`, `SITE_URL`, `apply_branding`, `detect_variant` | — | — |
| `lab_connectors.formatters` | `fmt_eur`, `fmt_num`, `fmt_pct`, `fmt_usd` | — | — |
| `lab_connectors.theme` | — | `ACCENT_DARK`, `ACCENT_LIGHT`, `BACKGROUND_DARK`, `BACKGROUND_LIGHT`, `SURFACE_DARK`, `TEXT_ON_DARK`, `TEXT_ON_LIGHT`, `streamlit_config`, `streamlit_theme` | — |
| `lab_connectors` (root lazy) | — | `apply_branding`, `fmt_eur`, `fmt_num`, `fmt_pct`, `fmt_usd`, `CircuitOpenError`, `HttpClient`, `HttpFallbackError`, `HttpResult`, `CacheStats`, `ErrorCode`, `McpError`, `McpLogger`, `TtlCache`, `create_mcp_server`, `get_mcp_logger`, `guard`, `guard_timed` | — |

La CLI `audit-test-markers` è contrattata come comando (documentata in `lab_connectors.testing`), non come simbolo Python interno.

**Import canonici:** usare il package o il modulo ufficiale indicato (`from lab_connectors.http import ...`, `from lab_connectors.duckdb.queries import ...`). Gli import dal root lazy sono compatibilità storica, non il percorso raccomandato. I moduli `http.sparql`, `http.probe`, `http.types`, `gcs.paths`, `registry.client/models/locations/availability` e `duckdb.core` sono implementazione: i consumatori devono usare i percorsi ufficiali sopra.

## `lab_connectors.http`

HTTP client con SSL fallback, retry e timeout. Pattern canonico del Lab.

Supporta `get()`, `head()` (con retry) e `post()` (retry opt-in).

```python
from lab_connectors.http import HttpClient, HttpResult

client = HttpClient(timeout=15)

# GET con retry e SSL fallback
result = client.get("https://www.dati.salute.gov.it/sitemap-0.xml")
assert result.is_ok                  # True se usable
assert result.ssl_fallback_used is None  # SSL primario ok

# POST (retry opt-in per idempotenza)
result = client.post("https://example.com/download", data={"id": "123"})
result = client.post("https://example.com/api", json={"query": "..."})
```

### `HttpClient` — parametri principali

| Parametro | Default | Descrizione |
|---|---|---|
| `timeout` | `60` | Timeout in secondi (int o tupla (connect, read)) |
| `max_retries` | `2` | Tentativi massimi (incluso il primo; 2 = 1 tentativo + 1 retry) |
| `retry_backoff` | `1.0` | Base backoff esponenziale: `backoff * 2^(attempt-1)` |
| `retry_jitter` | `0.0` | Fattore di randomizzazione (±jitter%). 0.1 = ±10%. Disabilitato di default |
| `circuit_threshold` | `0` | Errori consecutivi per aprire il circuit breaker per-host (0 = disabilitato) |
| `user_agent` | `DataCivicLab-HttpClient/0.1` | User-Agent per le richieste |
| `use_session` | `False` | Se `True`, le richieste primarie usano una `requests.Session` **thread-local** (riuso connessioni per thread, sicuro con `GenericPool`/`ProbePool`). Default `False` per retrocompatibilità |

### `GenericPool` — thread pool per richieste parallele (uso interno)

Wrapper su `concurrent.futures.ThreadPoolExecutor` per richieste HTTP parallele.
**Non esportato dalla superficie pubblica** — non più raccomandato per nuovi
consumer. Usa direttamente `concurrent.futures.ThreadPoolExecutor` con `HttpClient`.

### Client SPARQL

Esecuzione di query SPARQL su endpoint HTTPS, con paginazione automatica, fetch CSV e parsificazione XML.

```python
from lab_connectors.http import (
    curl_sparql,
    discover_graphs,
    execute_sparql,
    execute_sparql_rows,
    execute_sparql_rows_curl,
    fetch_csv,
    infer_schema,
    parse_sparql_xml,
)

results = execute_sparql(
    "https://semantic.istat.it/sparql",
    "SELECT * WHERE { ?s ?p ?o } LIMIT 10",
)
# Binding piatti {variabile: valore} — forma comoda per gli script
rows = execute_sparql_rows("https://semantic.istat.it/sparql", "SELECT ?s WHERE { }")

# Endpoint che bloccano il TLS fingerprint delle librerie Python (WAF)
rows = execute_sparql_rows_curl("https://dati.senato.it/sparql", "SELECT ?s WHERE { }")

graphs = discover_graphs("https://semantic.istat.it/sparql")

# CSV da query SPARQL (paginazione automatica) e schema di un named graph
csv_bytes = fetch_csv("https://semantic.istat.it/sparql", "SELECT * WHERE { ?s ?p ?o }")
schema = infer_schema("https://semantic.istat.it/sparql", graph_uri="...")

# Parser SPARQL Results XML (formato W3C), usato da execute_sparql*
bindings = parse_sparql_xml("<sparql>...</sparql>")
```

### `probe_url_headers()` — contratto del probe HTTP

`probe_url_headers(url, *, timeout=30, user_agent="dataciviclab-probe/1.0", client=None) -> dict`

- Esegue `HEAD`; una risposta 2xx/3xx è autorevole e produce `method="head"`.
- Se `HEAD` fallisce, risponde 4xx/5xx o non ha risposta, esegue **sempre** un fallback `GET` con `Range: bytes=0-0` in streaming (`method="get_range"`); non legge il corpo e chiude la risposta.
- Un errore HTTP del `GET` Range (4xx, 416, 5xx) viene restituito nel dict come `status_code`, non è un'eccezione.
- Se anche il `GET` Range non ha risposta e l'URL è `http://`, riprova la stessa probe su `https://` con un nuovo `HttpClient`.
- Restituisce sempre le chiavi: `requested_url`, `final_url`, `status_code`, `content_type`, `content_disposition`, `content_length`, `etag`, `last_modified`, `method` (`"head"` o `"get_range"`).
- `content_type`, `content_disposition`, `content_length`, `etag`, `last_modified` possono essere `None` (header assente/vuoto); `content_length` deriva da `Content-Range` per `206`, altrimenti da `Content-Length`.
- Errori di trasporto/timeout: solleva `RuntimeError` con causa originale in `__cause__` (messaggio con URL redatto). Non esiste un campo `error` nel dict.
- `PROBE_TIMEOUT` e `classify_probe_error` sono helper interni, non fanno parte del contratto pubblico.

### `ResponseLike` — contratto minimo della risposta

`ResponseLike` è il `Protocol` minimo di `HttpResult.response`: garantisce `status_code`, `headers`, `url`, `reason`, `ok`, `text`, `content`, `json()` e `raise_for_status()`.

Capacità aggiuntive come `iter_content()` o `close()` **possono** essere presenti nell'implementazione concreta (`requests.Response`, `_SimpleResponse`, stub di test) ma non sono garantite dal protocollo: i consumer che ne hanno bisogno devono fare feature detection (`getattr`) o usare il tipo concreto.

### Tipi di ritorno

| Tipo | Descrizione |
|---|---|
| `HttpResult` | Risultato HTTP: `response`, `err`, `is_ok`, `ssl_fallback_used` |
| `ResponseLike` | Protocollo minimo di `HttpResult.response` (vedi sopra) |
| `HttpFallbackError` | Wrapper per errori durante retry/fallback |
| `CircuitOpenError` | Restituito in `HttpResult.err` se il circuit breaker è aperto |

---

## `lab_connectors.formatters`

Formattazione numerica italiana per dashboard Streamlit.

```python
from lab_connectors.formatters import fmt_eur, fmt_num, fmt_pct, fmt_usd

fmt_eur(1_500_000)               # "€ 1.500.000"
fmt_eur(2_500_000_000, compact=True)  # "€ 2,5 mld"
fmt_num(8701)                    # "8.701"
fmt_pct(0.1234, signed=True)     # "+12.3%"
fmt_usd(1_230_000_000)           # "$ 1,23 mld"
```

Tutti gestiscono `None`/NaN → `"—"`.

---

## `lab_connectors.mcp`

Infrastruttura condivisa per i server MCP del Lab: init, error handling, logging, cache.

```bash
pip install lab-connectors[mcp]
```

### `create_mcp_server()` — factory server standardizzato

```python
from lab_connectors.mcp import create_mcp_server

mcp = create_mcp_server(
    name="toolkit",
    instructions="Read-only MCP per ispezione pipeline toolkit.",
)
# → FastMCP già configurato con logger strutturato
```

### `guard()` / `guard_timed()` — error handling standard

```python
from lab_connectors.mcp import (
    ErrorCode,
    McpError,
    create_mcp_server,
    guard,
    guard_timed,
)

mcp = create_mcp_server("toolkit", "...")

@mcp.tool(description="...", structured_output=True)
def inspect_paths(config_path: str) -> dict:
    return guard(_impl, config_path)

@mcp.tool(description="...", structured_output=True)
def list_runs(config_path: str, status: str | None = None) -> dict:
    return guard_timed(_list_runs, "list_runs", config_path, status=status)

def _impl(config_path: str) -> dict:
    if not config_path:
        raise McpError(ErrorCode.INVALID_PARAMS, "config_path obbligatorio")
    return {"result": "..."}
```

`guard()` cattura `McpError` → `{"error": "codice", "message": "..."}`.
`guard_timed()` fa lo stesso + logga durata, tool name e outcome.

### `McpError` / `ErrorCode` — tassonomia errori

```python
from lab_connectors.mcp import ErrorCode, McpError

raise McpError(ErrorCode.ARTIFACT_NOT_FOUND, "File non trovato")

err = McpError.from_exception(ValueError("bad value"))
assert err.code == ErrorCode.UNEXPECTED
```

22 codici categorizzati: `artifact_*`, `config_*`, `gcs_*`, `query_*`, `cache_*`, `param_*`.

### `McpLogger` — logging strutturato

```python
from lab_connectors.mcp import McpLogger, get_mcp_logger

logger = get_mcp_logger("source-observatory")
logger.info("so_probe_url", "Probing URL", url="https://...")
logger.warning("so_probe_url", "Timeout", duration_ms=5000)
logger.timed("so_probe_url", "Done", start=time.monotonic())
```

Ogni log include tool name, messaggio e metadati strutturati.
Attivabile via env `DATACIVICLAB_MCP_LOG_LEVEL=DEBUG`.

### `TtlCache` — cache generica thread-safe

```python
from lab_connectors.mcp import CacheStats, TtlCache

cache: TtlCache[str, list[str]] = TtlCache(ttl_seconds=300)
cache.set("slug-2024", ["gs://.../file1.parquet"])
urls = cache.get("slug-2024")     # None se scaduto
cache.invalidate("slug-2024")
stats: CacheStats = cache.stats   # entries, oldest_age, ttl
```

---

## `lab_connectors.gcs`

Client GCS unificato per list, upload e verifica. 3 modalità:

- `auth=None` (default): prova SDK `google.cloud.storage`, fallback HTTP API pubblica
- `auth=True`: richiede SDK autenticato, fallisce con `RuntimeError` se assente
- `auth=False`: solo HTTP API, nessuna dipendenza SDK

```bash
pip install lab-connectors[gcs]
```

### GCS client API

```python
from lab_connectors.gcs import (
    GcsObjectError,
    list_objects,
    object_exists,
    upload_file,
    upload_string,
)

# List public bucket (HTTP API)
results = list_objects("dataciviclab-clean", prefix="ispra/", auth=False)

# Check if object exists: True se esiste, False solo se 404;
# 401/403/5xx/errore di rete sollevano GcsObjectError
exists = object_exists("dataciviclab-clean", "ispra_ru_base/2024/file.parquet")

# Upload file (requires auth)
upload_file("/tmp/file.parquet", "dataciviclab-clean", "slug/2024/file.parquet")

# Upload string content (requires auth)
upload_string('{"key": "value"}', "dataciviclab-clean", "slug/2024/manifest.json")
```

`object_exists()` non richiede il SDK (solo HTTP API): restituisce `True` per
2xx e `False` solo per 404; 401/403/altri status o errore di rete sollevano
`GcsObjectError` (con `.status`, `.bucket`, `.key`), così un oggetto non
accessibile non viene confuso con uno mancante. `upload_file()` e
`upload_string()` richiedono SDK autenticato.

### Superficie pubblica del package `gcs`

Tutti i simboli si importano da `lab_connectors.gcs` (il package è il percorso ufficiale; `lab_connectors.gcs.paths` resta importabile per compatibilità):

| Simbolo | Cosa fa |
|---|---|
| `GcsObjectError`, `list_objects`, `object_exists`, `upload_file`, `upload_string` | Client GCS (lista, esistenza, upload) |
| `CLEAN_BUCKET`, `MART_BUCKET`, `get_bucket` | Bucket del contratto path |
| `resolve`, `gs_url`, `https_url`, `parse_gs_url`, `public_url` | Risoluzione path e conversione URL (`gs://`/`s3://` → HTTPS) |
| `signed_url`, `clean_url` | URL V4 firmati per bucket privati (`clean`); `mart` resta pubblico |
| `expand_glob`, `glob_to_regex`, `clear_glob_cache` | Espansione glob con cache |
| `location_urls`, `mart_parquet`, `pipeline_run` | Location del registry → URL e path canonici degli artifact |
| `load_contract` | Carica il contratto `paths.json` |

### Redazione URL firmati

```python
from lab_connectors.http import redact_url, redact_urls, redact_exception, is_signed_url

redact_url(url)
# → rimuove X-Goog-*, X-Amz-*, Signature, GoogleAccessId, Expires, token...
redact_urls("errore su https://...?...X-Goog-Signature=...")
# → redige URL assoluti e path relativi con query nel testo
is_signed_url(url)  # True se la query contiene una firma/credenziale (anche key/token/expires: scelta prudente)
```

`HttpClient` redige gli URL firmati in log/errori (`HttpResult.err` viene
sanificato in costruzione); `download()` e `probe_url_headers()` usano
`redact_urls` nei messaggi d'errore.

### Path contract GCS

Il package `lab_connectors.gcs` (implementato in `lab_connectors.gcs.paths`) definisce i **path canonici** di tutti gli artifact su GCS del DataCivicLab. I pattern sono caricati da `paths.json` e coprono 2 bucket; la tabella riporta i principali.

`version` è la versione del contratto: si incrementa quando una chiave viene rimossa o rinominata (v2: rimosso `catalog_manifest`). Il loader non la legge — serve ai consumer per distinguere un contratto da un altro.

**Bucket:**

| Costante | Valore | Uso |
|---|---|---|
| `CLEAN_BUCKET` | `dataciviclab-clean` | Dati puliti (parquet, manifest) |
| `MART_BUCKET` | `dataciviclab-mart` | Dati aggregati (mart parquet) |

**Pattern canonici (tutti risolvibili con `resolve()`):**

| Chiave | Pattern | Parametri |
|---|---|---|
| `clean_parquet` | `{slug}/{year}/{slug}_{year}_clean.parquet` | slug, year |
| `pipeline_run` | `{slug}/{year}/pipeline_run.json` | slug, year |
| `catalog_signals` | `catalog/catalog_signals.json` | — |
| `catalog_inventory_latest` | `catalog_inventory/catalog_inventory_latest.parquet` | — |
| `catalog_inventory_report` | `catalog_inventory/catalog_inventory_report.json` | — |
| `catalog_inventory_source_check` | `catalog_inventory/source-check/source_check_results.parquet` | — |
| `mart_parquet` | `{slug}/{year}/{table}.parquet` | slug, year, table |

```python
from lab_connectors.gcs import (
    CLEAN_BUCKET, MART_BUCKET,
    resolve, gs_url, https_url,
    parse_gs_url, glob_to_regex, public_url,
    pipeline_run, mart_parquet,
)

public_url("gs://dataciviclab-clean/slug/file.parquet")
# → "https://storage.googleapis.com/dataciviclab-clean/slug/file.parquet"

# Risolvere path relativi
path = resolve("clean_parquet", slug="ispra_ru_base", year=2024)
# → "ispra_ru_base/2024/ispra_ru_base_2024_clean.parquet"

# URL GCS (bucket_key + pattern_key + kwargs del pattern)
gs = gs_url("clean", "clean_parquet", slug="ispra_ru_base", year=2024)
# → "gs://dataciviclab-clean/ispra_ru_base/2024/ispra_ru_base_2024_clean.parquet"

# URL HTTPS pubblico
https = https_url("clean", "clean_parquet", slug="ispra_ru_base", year=2024)

# Parsing URL gs:// in (bucket, key)
bucket, key = parse_gs_url("gs://dataciviclab-clean/slug/file.parquet")

# Glob pattern → regex
import re
rx = glob_to_regex("*/2024/*.parquet")
bool(re.match(rx, "slug/2024/data.parquet"))  # True

# Convenience function — restituiscono path relativo (str)
run = pipeline_run(slug="ispra_ru_base", year=2024)
parquet = mart_parquet(slug="demo", year=2024, table="summary")
```

#### `location_urls(location, years=None)` — location del registry → URL

Contratto unico per trasformare la `location` di un dataset (dict del registry
o dataclass `Location`) in URL leggibili da DuckDB.

```python
from lab_connectors.gcs import location_urls

# Path puntuale (multi_file: false)
location_urls({"path": "gs://dataciviclab-clean/p/s/2024/s_2024_clean.parquet"})
# → ["https://storage.googleapis.com/dataciviclab-clean/p/s/2024/s_2024_clean.parquet"]

# Glob multi-anno: il '*' diventa l'anno
location_urls({"path": "gs://dataciviclab-clean/p/s/*/s_*_clean.parquet"}, years=[2024, 2025])
# → [ ".../s/2024/s_2024_clean.parquet", ".../s/2025/s_2025_clean.parquet" ]

# Glob senza anni: espansione via listing del bucket
location_urls({"path": "gs://dataciviclab-clean/p/s/*/s_*_clean.parquet"})
```

`expand_glob(uri)` è la primitiva che lista il bucket e filtra con
`glob_to_regex`; solleva `RuntimeError` se il listing fallisce (il chiamante
può ricadere sulla ricostruzione per anno).

---

## `lab_connectors.duckdb`

Context manager per connessioni DuckDB. Elimina il pattern
`duckdb.connect()` + `try/finally` + `con.close()`.

```bash
pip install lab-connectors[duckdb]
```

**Superficie pubblica del package `lab_connectors.duckdb`:** `safe_connect`, `open_connection`, `gcs_connect`, `gcs_httpfs_config`, `GcsHttpfsConfig` (Stable); `GCS_S3_CONFIG` (Deprecated). I moduli ufficiali `lab_connectors.duckdb.queries` e `lab_connectors.duckdb.sql_page` si importano direttamente dal proprio modulo; `lab_connectors.duckdb.core` e gli helper con prefisso `_` sono interni.

> **Limite bucket privati:** `load_clean`, `query_clean`, `gcs_connect` e `gcs_httpfs_config` sono Stable ma leggono oggi bucket **pubblici** (HTTPS o `gs://` anonimo; gli esempi usano `dataciviclab-clean`). Per leggere CLEAN quando sarà privato servono URL firmati (`clean_url`/`signed_url`, con extra `[gcs]`) e l'adeguamento dei consumer.

### `safe_connect()` — connessione generica

Imposta `memory_limit='2GB'` e `PRAGMA disable_progress_bar`.
Supporta estensioni (`httpfs`, `spatial`, ...) e configurazioni custom.

```python
from lab_connectors.duckdb import safe_connect

with safe_connect(":memory:") as con:
    result = con.execute("SELECT 1 AS x").fetchall()

with safe_connect("path/to/db.duckdb", extensions=["httpfs", "spatial"]) as con:
    con.execute("SELECT * FROM spatial_table")
```

`config` accetta un `Mapping[str, Any]` (incluso `gcs_httpfs_config()`).

### `open_connection()` — connessione persistente

Apre una connessione DuckDB con la stessa configurazione di `safe_connect` (`memory_limit`, `custom_user_agent`, limiti da env, estensioni) ma **senza** context manager: la chiusura è a carico del chiamante (utile per cache di dashboard e server MCP).

```python
from lab_connectors.duckdb import gcs_httpfs_config, open_connection

con = open_connection(
    ":memory:",
    extensions=["httpfs"],
    config=gcs_httpfs_config(),
    client="dcl-servizio/1.0",
)
try:
    con.execute("SELECT 1").fetchone()
finally:
    con.close()
```

In caso di errore durante il bootstrap (estensioni/config) la connessione viene chiusa e l'eccezione ripropagata.

### Identità del client — `DCL_CLIENT_NAME`

Ogni connessione dichiara chi sta leggendo, nei usage log di GCS. Senza, tutte
le letture del Lab risultano `duckdb/vX python/3.12`: build, dashboard, MCP e
script diventano indistinguibili e l'egress non è attribuibile.

```bash
export DCL_CLIENT_NAME="dcl-toolkit/0.4.1"   # default: dcl-unknown/0
```

| | |
|---|---|
| Variabile | `DCL_CLIENT_NAME` |
| Default | `dcl-unknown/0` (l'anonimato resta visibile e contabile) |
| Formato | `^[A-Za-z0-9][A-Za-z0-9._/-]{0,80}$`; valori non conformi cadono sul default |
| Effetto | `custom_user_agent` della connessione DuckDB (non modificabile dopo l'apertura: va nel `config` di `connect`) |

Convenzione per strumento: `dcl-toolkit/<versione>`, `dcl-mcp/<versione>`,
`dcl-lab-dashboard/<versione>`, `dcl-explorer-build/<versione>`.

Chi crea `duckdb.connect()` a mano (script, agenti) non passa da
`safe_connect`: deve impostare `custom_user_agent` da sé, altrimenti resta
`duckdb/vX …`.

### `gcs_connect()` — connessione ottimizzata per GCS

Context manager per leggere parquet da GCS:
- URL `https://storage.googleapis.com/...` letti nativamente (senza estensioni, stabili);
- path `gs://...` o `s3://...` — inclusi glob multi-year (`gs://bucket/slug/*/*.parquet`) — via estensione `httpfs` + config GCS.

```python
from lab_connectors.duckdb import gcs_connect

# HTTPS nativo (stabile, senza estensioni)
with gcs_connect("https://storage.googleapis.com/dataciviclab-clean/slug/2024/file.parquet") as con:
    result = con.execute("SELECT count(*) FROM read_parquet('https://...')").fetchone()

# Glob multi-year su gs:// (httpfs)
with gcs_connect("gs://dataciviclab-clean/slug/*/*.parquet") as con:
    result = con.execute("SELECT count(*) FROM read_parquet('gs://...', union_by_name=True)").fetchone()
```

### `gcs_httpfs_config()` — configurazione httpfs GCS

`gcs_httpfs_config() -> GcsHttpfsConfig` restituisce una **copia indipendente** della configurazione `s3_*` usata per leggere `gs://`/glob tramite httpfs. `GcsHttpfsConfig` è un `TypedDict` con cinque campi `str`: `s3_endpoint`, `s3_region`, `s3_access_key_id`, `s3_secret_access_key`, `s3_use_ssl`.

```python
from lab_connectors.duckdb import GcsHttpfsConfig, gcs_httpfs_config, open_connection

cfg: GcsHttpfsConfig = gcs_httpfs_config()
con = open_connection(":memory:", extensions=["httpfs"], config=cfg)
```

`gcs_connect()` usa la stessa configurazione; modificare il dict restituito non altera lo stato interno né il legacy `GCS_S3_CONFIG`.

### `GCS_S3_CONFIG` (Deprecated)

**Deprecato.** Non usare nei nuovi consumer: usare `gcs_httpfs_config()` (connessioni persistenti/httpfs) oppure `gcs_connect()` con URL HTTPS (DuckDB legge `https://storage.googleapis.com/...` nativamente senza `httpfs`). Il simbolo resta disponibile per compatibilità con `DeprecationWarning` ed è una copia indipendente dalla configurazione canonica.

```python
from lab_connectors.duckdb import GCS_S3_CONFIG  # DeprecationWarning
```

### `duckdb.queries` — high-level query helpers (modulo ufficiale)

Carica clean/mart da GCS come DataFrame, usando il path contract. È un modulo pubblico ufficiale: si importa da `lab_connectors.duckdb.queries` (non viene riesportato in `lab_connectors.duckdb`).

```python
from lab_connectors.duckdb.queries import (
    SourceMode,
    count_rows,
    detect_local_root,
    is_missing_local_file_error,
    load_clean,
    load_mart_all_years,
    load_mart_flat,
    load_mart_table,
    query_clean,
)
```

`SourceMode` è il tipo letterale `Literal["auto", "local", "gcs"]` accettato dal parametro `source`. `is_missing_local_file_error(exc)` restituisce `True` quando l'eccezione DuckDB indica un file locale mancante (usata dal fallback remoto).

#### `load_mart_table(slug, table, year, *, prefix="")`

Carica un singolo mart table da GCS.

```python
df = load_mart_table("rna_aiuti_stato", "mart_aiuti_per_regione", 2023)
# Con prefix per repo con subdirectory
df = load_mart_table("profilo_politico", "mart_profilo", 2026, prefix="open-politica/")
```

#### `load_mart_all_years(slug, table, years, *, prefix="", union_by_name=True)`

Carica un mart table per tutti gli anni (UNIONByName).

#### `load_clean(slug, years, *, prefix="", union_by_name=True)`

Carica il clean layer per uno slug, tutti gli anni.

#### `query_clean(slug, sql, years, *, prefix="", table_alias="clean_input")`

Esegue SQL con CTE virtuale sul clean layer.

```python
df = query_clean(
    "rna_aiuti_stato",
    "SELECT regione_beneficiario, SUM(elemento_aiuto) AS totale "
    "FROM clean_input GROUP BY regione_beneficiario ORDER BY totale DESC",
    years=[2022, 2023, 2024],
)
```

#### `load_mart_flat(slug, table, *, prefix="", ...)`

Carica un mart flat (non partizionato per anno).

#### `count_rows(slug, year, layer="clean", *, prefix="")`

Conta le righe di un parquet su GCS.

#### `detect_local_root(repo_root=None)`

Rileva `out/data/` (con parquet) sotto `repo_root` o risalendo il CWD; restituisce il path assoluto o `None`. È usata dai loader con `source="auto"` e dalle dashboard per passare `local_root` esplicito.

#### `years_from_registry(registry, *, slug=None)` — Legacy

**Legacy, non consigliata per nuovi usi.** Restituisce solo gli **estremi** di `period` (`start` e `end`) per dataset, uniti e ordinati: non espande l'intervallo, non guarda `partitions`, `location` né lo stato di pubblicazione. Per gli anni dichiarati usare `registry.year_range`; per gli anni effettivamente pubblicati usare `registry.published_years` (o `latest_published_year`). Rimane disponibile per compatibilità con i consumer esistenti; la migrazione è tracciata nel piano di ritiro legacy.

#### `source` e `fallback_remote` — risoluzione locale/GCS

Tutte le funzioni di caricamento accettano:

| Parametro | Default | Comportamento |
|---|---|---|
| `source` | `"auto"` | `auto`: locale se `out/data` esiste, altrimenti GCS. `local`: solo locale (errore se manca). `gcs`: solo GCS. |
| `fallback_remote` | `False` | Se il file locale manca (`out/data` parziale), riprova una volta su GCS. |
| `registry` | `None` | Se `prefix` è vuoto, deriva il prefix GCS da `location.path`. |

```python
df = load_mart_table("senato_corpus", "mart_atti", 2026, fallback_remote=True)
df = load_mart_table("senato_corpus", "mart_atti", 2026, source="gcs")
```

### `duckdb.sql_page` — pagina SQL Streamlit (modulo ufficiale)

`render_sql_query(*, registry, years=None, prefix="", default_slug=None, title=..., description=..., max_rows=1000, templates=None) -> None` è il componente UI condiviso che monta la pagina di query SQL sulle dashboard Streamlit. È **MART-first**: legge `registry.marts`, fa scegliere dataset e tabella MART, risolve `mart.location.path` (layout `flat`/`year`/`glob`) e interroga solo MART pubblico — nessun fallback CLEAN. La tabella virtuale canonica è `mart_input`; `clean_input` resta un alias di compatibilità. `years` e `prefix` sono mantenuti solo per compatibilità della firma (la risoluzione usa il registry).

```python
from lab_connectors.duckdb.sql_page import render_sql_query
from lab_connectors.registry import load_registry

render_sql_query(
    registry=load_registry("registry/registry.json"),
    default_slug="mio_dataset",
)
```

Richiede `pandas` (incluso nell'extra `[duckdb]`) e `streamlit` installato dal consumer (non è un extra di `lab-connectors`). Il modulo è pubblico ufficiale; non viene riesportato in `lab_connectors.duckdb`.

---

## `lab_connectors.registry`

Modelli e client per `registry/registry.json` (**v1 e v2**).

`Registry.from_dict` è l'unico punto di compatibilità: legge `schema_version: 1`
(location scritte voce per voce, sezione `signals`) e `schema_version: 2`
(contratto `gcs` + `partitions` + `last_run`, senza `signals`/`entities`) ed
espone la stessa superficie dataclass. Per v2 le `location` sono sintetizzate
da `lab_connectors.registry.locations` (clean e mart, layout flat/year/glob).

Il package `lab_connectors.registry` è il punto d'ingresso ufficiale: `registry.client`, `registry.models`, `registry.locations` e `registry.availability` sono moduli di implementazione (restano importabili per compatibilità, ma i consumer dovrebbero usare il package).

### Modelli

```python
from lab_connectors.registry import (
    Column, Dataset, Location, Mart, Registry, Run, Signal,
)
```

Ogni dataclass ha `from_dict(d)` per parsing sicuro da dict JSON.

| Dataclass | Campi chiave |
|-----------|-------------|
| `Registry` | schema_version, repo, source_repo, updated_at, datasets, marts, signals, entities, checks, codelists, gcs_prefix, clean_layout |
| `Dataset` | slug, name, description, period, columns, location, mart_refs, partitions, last_run (+ `years`, `clean_rows`) |
| `Mart` | slug, dataset, table, layout, year, location, primary_key |
| `Signal` | id, status (ok/warn/error), detail, run |
| `Run` | run_id, year, status, quality_score, duration_seconds |
| `Column` | name, type, role, semantic_type |
| `Location` | type, path, multi_file |

### Client e utility

```python
from pathlib import Path

from lab_connectors.registry import (
    load_registry,
    load_registry_github,
    load_registry_local,
    load_registry_url,
    registry_to_dict,
    latest_published_year,
    published_years,
    to_url_slug,
    year_range,
    URL_SLUG_OVERRIDES,
    clean_location,
    mart_location,
    normalize_prefix,
)

reg = load_registry(Path("repo/registry/registry.json"))
reg = load_registry_github("rna-aiuti-stato")
reg = load_registry_local("repo/registry/registry.json")
reg = load_registry_url("https://raw.githubusercontent.com/dataciviclab/repo/main/registry/registry.json")
d = registry_to_dict(reg)  # backward compat
```

| Funzione / simbolo | Cosa fa |
|---|---|
| `load_registry(source)` | Auto-detect: `Path` → locale, `http(s)://` → URL, stringa → repo GitHub |
| `load_registry_local(path)` / `load_registry_url(url)` | Caricamento esplicito da file locale o URL |
| `registry_to_dict(reg)` | Converte il modello in dict per backward compat |
| `latest_published_year(registry, slug, *, prefix=None, probe=None)` | Anno più recente pubblicato (fallback HEAD su `clean_parquet`); `None` se non c'è nessuna partizione |
| `published_years(registry, slug, *, probe=None)` | Anni con partizione pubblicata: da `partitions` (v2, nessuna rete) o da path/HEAD (v1) |
| `year_range(registry, *, slug=None, local_root=None)` | Tutti gli anni del `period` (non solo start/end), con filtro opzionale sui file locali |
| `to_url_slug(slug)` / `URL_SLUG_OVERRIDES` | Slug interno → slug URL pubblico Explorer (override editoriali inclusi) |
| `clean_location(prefix, layout, slug, partitions)` | Deriva la `location` clean dal contratto v2 |
| `mart_location(prefix, dataset, table, layout, year=None)` | Deriva la `location` mart dal contratto v2 |
| `normalize_prefix(prefix)` | Normalizza un prefisso GCS con slash finale (`""` resta vuoto) |

`probe` è iniettabile (`gs_uri -> bool`): i test non toccano la rete.

---

## `lab_connectors.testing`

Fake HTTP client e utility per test. Sostituisce le chiamate HTTP reali con
risposte pre-configurate, senza monkeypatch o mock artigianali. La superficie pubblica è dichiarata in `__all__`: `FakeHttpClient` e `fake_response` (`_FakeResponse` è interno).

```python
from lab_connectors.testing import FakeHttpClient, fake_response
from lab_connectors.http import HttpResult

fake = FakeHttpClient()

# Registra risposta JSON per URL specifico
fake.responses["https://example.com/api/data"] = HttpResult(
    response=fake_response(200, '{"values": [1, 2, 3]}'),
    err=None,
)

# Usa il client normalmente — nessuna HTTP reale
result = fake.get("https://example.com/api/data")
assert result.is_ok
assert result.response.json() == {"values": [1, 2, 3]}

# Ispziona le richieste effettuate
assert ("GET", "https://example.com/api/data", {}) in fake.requests
```

`FakeHttpClient` rispecchia l'interfaccia di `HttpClient` (`.get()`, `.head()`,
`.post()`, `.close()`, context manager) ma non fa rete. Le risposte possono
essere valori fissi o callable `(url, **kwargs) -> HttpResult`.

### `fake_response()` — factory per stub `requests.Response`

```python
resp = fake_response(
    status_code=200,
    text='{"ok": true}',
    json_data={"ok": True},       # evita re-parsing JSON
    headers={"Content-Type": "application/json"},
)
# .status_code, .text, .content, .json(), .ok, .headers, .raise_for_status()
# .close() e .iter_content() per compatibilità streaming
```

### `audit-test-markers` — CLI per audit marker pytest

Disponibile con l'installazione base (dipende solo da stdlib).

```bash
audit-test-markers tests/
```

Analizza i marcatori pytest nei file di test e verifica la copertura
dei marker obbligatori (`pure_unit`, `contract`, `adapter`, `policy`, ecc.).
Il contratto pubblico è il comando CLI; `lab_connectors.testing.audit_markers.main` è l'entry point interno.

---

## `lab_connectors.discovery`

Primitive condivise di source exploration (usate da Toolkit e Source Observatory): estrazione link, classificazione URL/content-type, inferenze su anni/granularità/topic. Tutti i simboli elencati sono **Stable** e si importano da `lab_connectors.discovery`.

| Gruppo | Simboli e uso |
|---|---|
| Link | `DataLink`, `LinkGroup`, `extract_data_links`, `extract_candidate_links`, `group_links`, `extract_filename`, `extract_prefix`, `extract_years`, `resolve_format`; costanti `DATA_EXTENSIONS` |
| Classificazione | `is_html_content`, `is_file_like`, `is_sdmx_url`, `is_sparql_endpoint`, `resolve_preview_kind`, `filename_from_content_disposition`; costanti `CANDIDATE_EXTENSIONS`, `EXTENDED_EXTENSIONS`, `PREVIEW_KINDS` |
| Inferenze | `infer_years`, `infer_years_from_columns`, `extract_years_from_columns`, `extract_years_from_filename`, `infer_granularity`, `infer_granularity_from_name_and_columns`, `infer_topics`, `suggest_years`; costante `YEAR_COLUMN_HINTS` |

```python
from lab_connectors.discovery import (
    extract_data_links,
    is_sdmx_url,
    resolve_preview_kind,
)

links = extract_data_links("https://example.org", html_text)
kind = resolve_preview_kind("https://example.org/data.csv", content_type="text/csv")
```

---

## `lab_connectors.branding`

Standard condiviso del Lab per il marchio delle dashboard Streamlit (asset inclusi nel pacchetto, nessuna richiesta di rete all'avvio). Richiede `streamlit` nel consumer.

```python
from lab_connectors.branding import DEFAULT_LICENSE, SITE_URL, apply_branding, detect_variant

apply_branding(repo_name="mio-repo", repo_url="https://github.com/dataciviclab/mio-repo")
variant = detect_variant()  # "light" | "dark"
```

| Simbolo | Uso |
|---|---|
| `apply_branding` | Applica logo, icona e attribuzione alla sidebar |
| `detect_variant` | Rileva il tema attivo (`light`/`dark`), rispettando il `config.toml` |
| `SITE_URL`, `DEFAULT_LICENSE` | URL del Lab e licenza predefinita (override con `license_name=`) |

---

## `lab_connectors.theme` — Legacy

**Legacy (congelato, decisione P8).** Nessun consumer esterno lo importa e i `.streamlit/config.toml` dei repo non sono allineati all'output di questo modulo; non usarlo in nuovi consumer finché P8 non decide se rimuoverlo o rigenerare i config. Simboli esportati: `ACCENT_DARK`, `ACCENT_LIGHT`, `BACKGROUND_DARK`, `BACKGROUND_LIGHT`, `SURFACE_DARK`, `TEXT_ON_DARK`, `TEXT_ON_LIGHT`, `streamlit_config`, `streamlit_theme`.

---

## Radice `lab_connectors` e import interni

Gli export lazy di `lab_connectors` (`apply_branding`, `fmt_eur`, `fmt_num`, `fmt_pct`, `fmt_usd`, `CircuitOpenError`, `HttpClient`, `HttpFallbackError`, `HttpResult`, `CacheStats`, `ErrorCode`, `McpError`, `McpLogger`, `TtlCache`, `create_mcp_server`, `get_mcp_logger`, `guard`, `guard_timed`) esistono per **compatibilità** e sono classificati Legacy: il percorso raccomandato è l'import dal package/modulo ufficiale (`from lab_connectors.http import ...`, `from lab_connectors.mcp import ...`, ecc.); il root non va ampliato.

Non fanno parte del contratto e non hanno garanzia di compatibilità: `lab_connectors.duckdb.core`, `lab_connectors.http.sparql`, `lab_connectors.http.probe`, `lab_connectors.http.types`, `lab_connectors.gcs.paths`, `lab_connectors.registry.client/models/locations/availability`, `lab_connectors.testing.audit_markers.main`, `_FakeResponse`, `PROBE_TIMEOUT`, `classify_probe_error`, `_parse_sparql_xml` e gli helper con prefisso `_` (`queries._resolve_url`, `_LOCAL_ROOT`, `_detect_local_root`, ecc.).
