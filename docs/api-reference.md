# lab-connectors — API reference

Dettaglio dei 7 package di `lab-connectors`. Il README principale è la panoramica.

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

Esecuzione di query SPARQL su endpoint HTTPS, con paginazione automatica e fetch CSV.

```python
from lab_connectors.http.sparql import (
    curl_sparql,
    discover_graphs,
    execute_sparql,
    execute_sparql_rows,
    execute_sparql_rows_curl,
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
```

### Tipi di ritorno

| Tipo | Descrizione |
|---|---|
| `HttpResult` | Risultato HTTP: `response`, `err`, `is_ok`, `ssl_fallback_used` |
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
from lab_connectors.mcp import create_mcp_server, guard, guard_timed
from lab_connectors.mcp.errors import McpError, ErrorCode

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
from lab_connectors.mcp.errors import McpError, ErrorCode

raise McpError(ErrorCode.ARTIFACT_NOT_FOUND, "File non trovato")

err = McpError.from_exception(ValueError("bad value"))
assert err.code == ErrorCode.UNEXPECTED
```

22 codici categorizzati: `artifact_*`, `config_*`, `gcs_*`, `query_*`, `cache_*`, `param_*`.

### `McpLogger` — logging strutturato

```python
from lab_connectors.mcp.logging import get_mcp_logger

logger = get_mcp_logger("source-observatory")
logger.info("so_probe_url", "Probing URL", url="https://...")
logger.warning("so_probe_url", "Timeout", duration_ms=5000)
logger.timed("so_probe_url", "Done", start=time.monotonic())
```

Ogni log include tool name, messaggio e metadati strutturati.
Attivabile via env `DATACIVICLAB_MCP_LOG_LEVEL=DEBUG`.

### `TtlCache` — cache generica thread-safe

```python
from lab_connectors.mcp.cache import TtlCache

cache: TtlCache[str, list[str]] = TtlCache(ttl_seconds=300)
cache.set("slug-2024", ["gs://.../file1.parquet"])
urls = cache.get("slug-2024")     # None se scaduto
cache.invalidate("slug-2024")
stats = cache.stats               # entries, oldest_age, ttl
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
from lab_connectors.gcs import list_objects, object_exists, upload_file, upload_string, check_public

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

### Path contract GCS (`lab_connectors.gcs.paths`)

Il modulo `paths` definisce i **path canonici** di tutti gli artifact su GCS del
DataCivicLab. I pattern sono caricati da `paths.json` e coprono 2 bucket; la tabella riporta i principali.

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
from lab_connectors.gcs.paths import (
    CLEAN_BUCKET, MART_BUCKET,
    resolve, gs_url, https_url,
    parse_gs_url, glob_to_regex,
    pipeline_run, mart_parquet,
)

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
from lab_connectors.gcs.paths import location_urls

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

### `GCS_S3_CONFIG` (deprecato)

**Deprecato.** Preferisci `gcs_connect()` con URL HTTPS — DuckDB legge
`https://storage.googleapis.com/...` nativamente senza estensione `httpfs`,
evitando il bug "Information loss on integer cast".

```python
from lab_connectors.duckdb import GCS_S3_CONFIG  # DeprecationWarning
```

### `duckdb.queries` — high-level query helpers

Carica clean/mart da GCS come DataFrame, usando il path contract.

```python
from lab_connectors.duckdb.queries import (
    load_mart_table, load_mart_all_years,
    load_clean, query_clean, count_rows,
)
```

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

#### `query_clean(slug, sql, years=None, *, prefix="", table_alias="clean_input")`

Esegue SQL con CTE virtuale sul clean layer.

```python
df = query_clean(
    "rna_aiuti_stato",
    "SELECT regione_beneficiario, SUM(elemento_aiuto) AS totale "
    "FROM clean_input GROUP BY regione_beneficiario ORDER BY totale DESC",
    years=[2022, 2023, 2024],
)
```

#### `count_rows(slug, year, layer="clean", *, prefix="")`

Conta le righe di un parquet su GCS.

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

---

## `lab_connectors.registry`

Modelli e client per `registry/registry.json` (**v1 e v2**).

`Registry.from_dict` è l'unico punto di compatibilità: legge `schema_version: 1`
(location scritte voce per voce, sezione `signals`) e `schema_version: 2`
(contratto `gcs` + `partitions` + `last_run`, senza `signals`/`entities`) ed
espone la stessa superficie dataclass. Per v2 le `location` sono sintetizzate
da `lab_connectors.registry.locations` (clean e mart, layout flat/year/glob).

### Modelli

```python
from lab_connectors.registry.models import (
    Registry, Dataset, Mart, Signal, Run, Column, Location,
)
```

Ogni dataclass ha `from_dict(d)` per parsing sicuro da dict JSON.

| Dataclass | Campi chiave |
|-----------|-------------|
| `Registry` | repo, source_repo, updated_at, datasets, marts, signals, entities, gcs_prefix, clean_layout |
| `Dataset` | slug, name, description, period, columns, location, mart_refs, partitions, last_run (+ `years`, `clean_rows`) |
| `Mart` | slug, dataset, table, layout, year, location, primary_key |
| `Signal` | id, status (ok/warn/error), detail, run |
| `Run` | run_id, year, status, quality_score, duration_seconds |
| `Column` | name, type, role, semantic_type |
| `Location` | type, path, multi_file |

### Client

```python
from lab_connectors.registry import load_registry, load_registry_github, registry_to_dict

reg = load_registry(Path("repo/registry/registry.json"))
reg = load_registry_github("rna-aiuti-stato")
d = registry_to_dict(reg)  # backward compat
```

### Utility condivise

```python
from lab_connectors.registry import (
    latest_published_year,
    published_years,
    to_url_slug,
    year_range,
)
```

| Funzione | Cosa fa |
|---|---|
| `year_range(registry, *, slug=None, local_root=None)` | Tutti gli anni del `period` (non solo start/end), con filtro opzionale sui file locali |
| `published_years(registry, slug, *, probe=None)` | Anni con partizione pubblicata: da `partitions` (v2, nessuna rete) o da path/HEAD (v1) |
| `latest_published_year(registry, slug, *, prefix=None, probe=None)` | Anno più recente pubblicato (fallback HEAD su `clean_parquet`); `None` se non c'è nessuna partizione |
| `to_url_slug(slug)` | Slug interno → slug URL pubblico Explorer (override editoriali inclusi) |

`probe` è iniettabile (`gs_uri -> bool`): i test non toccano la rete.

---

## `lab_connectors.testing`

Fake HTTP client e utility per test. Sostituisce le chiamate HTTP reali con
risposte pre-configurate, senza monkeypatch o mock artigianali.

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
