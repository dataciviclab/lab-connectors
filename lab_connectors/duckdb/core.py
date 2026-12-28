"""Context manager ``safe_connect`` per connessioni DuckDB.

Elimina il pattern ``duckdb.connect()`` + ``try/finally`` + ``con.close()``
duplicato in 3+ repo del Lab.

Supporta estensioni (es. ``httpfs`` per GCS) e configurazione DuckDB.
``safe_connect`` fa ``INSTALL`` + ``LOAD`` per ogni estensione,
quindi funziona anche su runner CI pulito.

Configurazioni di default applicate automaticamente (override via ``config``):
    - ``memory_limit``: ``'2GB'`` (override via env ``DUCKDB_MEMORY_LIMIT``
      o parametro ``config``) — utile per dataset con join pesanti (es.
      clean su >4M righe) dove il default 2GB causa OOM anche su runner
      con RAM abbondante
    - ``PRAGMA disable_progress_bar``: sempre attivo

Uso::

    from lab_connectors.duckdb import safe_connect

    with safe_connect() as con:
        result = con.execute("SELECT 1").fetchall()

    # HTTPS diretto su GCS (stabile, senza estensioni)
    with gcs_connect("https://storage.googleapis.com/...") as con:
        con.execute("SELECT * FROM read_parquet('https://...')")
"""

from __future__ import annotations

import os
import re
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict

if TYPE_CHECKING:
    import duckdb


class GcsHttpfsConfig(TypedDict):
    """Configurazione DuckDB httpfs per i bucket GCS pubblici via API S3."""

    s3_endpoint: str
    s3_region: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_use_ssl: str


# ── Configurazione DuckDB per bucket GCS pubblici via S3-compatible API ───────
# Preferire HTTPS che non richiede httpfs ed evita il bug DuckDB
# "Information loss on integer cast"; per i path gs:///glob serve httpfs.

_GCS_HTTPFS_CONFIG: dict[str, str] = {
    "s3_endpoint": "storage.googleapis.com",
    "s3_region": "auto",
    "s3_access_key_id": "",
    "s3_secret_access_key": "",
    "s3_use_ssl": "true",
}

# Legacy: mantenuto per backward compat, non usato internamente.
GCS_S3_CONFIG: dict[str, str] = dict(_GCS_HTTPFS_CONFIG)


def gcs_httpfs_config() -> GcsHttpfsConfig:
    """Restituisce una copia della configurazione httpfs per GCS pubblico.

    La copia è indipendente dallo stato interno del package: modificarla non
    altera le chiamate successive né ``GCS_S3_CONFIG`` legacy.
    """
    return {
        "s3_endpoint": _GCS_HTTPFS_CONFIG["s3_endpoint"],
        "s3_region": _GCS_HTTPFS_CONFIG["s3_region"],
        "s3_access_key_id": _GCS_HTTPFS_CONFIG["s3_access_key_id"],
        "s3_secret_access_key": _GCS_HTTPFS_CONFIG["s3_secret_access_key"],
        "s3_use_ssl": _GCS_HTTPFS_CONFIG["s3_use_ssl"],
    }


# Memory limit DuckDB: override via env DUCKDB_MEMORY_LIMIT (es. "4GB"),
# altrimenti il default 2GB. Il parametro config di safe_connect vince su tutto.
_MEMORY_LIMIT_ENV = "DUCKDB_MEMORY_LIMIT"
_DEFAULT_MEMORY_LIMIT = "2GB"
# Threads e preserve_insertion_order: override via env (es. runner CI con
# poca RAM: DUCKDB_THREADS=2 e DUCKDB_PRESERVE_INSERTION_ORDER=false riducono
# il picco di memoria). Default = comportamento DuckDB standard.
_THREADS_ENV = "DUCKDB_THREADS"
_PRESERVE_ORDER_ENV = "DUCKDB_PRESERVE_INSERTION_ORDER"

# Identità del client nei usage log di GCS: senza, ogni strumento del Lab
# scrive `duckdb/vX python/3.12` e non si distingue una build dell'Explorer
# da una dashboard, dall'MCP o da uno script. Il valore va in
# `custom_user_agent` (si può impostare solo alla connessione, non con SET).
_CLIENT_NAME_ENV = "DCL_CLIENT_NAME"
_DEFAULT_CLIENT_NAME = "dcl-unknown/0"
_CLIENT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,80}$")


def _clean_client_name(raw: str | None) -> str:
    """Valida un nome client; valori non conformi cadono sul default.

    Spazi, virgolette e caratteri di controllo non devono poter rompere la
    connessione né iniettare testo nell'header.
    """
    value = (raw or "").strip()
    return value if _CLIENT_NAME_RE.match(value) else _DEFAULT_CLIENT_NAME


def client_name() -> str:
    """Nome del client per i usage log GCS (``DCL_CLIENT_NAME``)."""
    return _clean_client_name(os.environ.get(_CLIENT_NAME_ENV))


def _default_config(client: str | None = None) -> dict[str, str]:
    limit = os.environ.get(_MEMORY_LIMIT_ENV, _DEFAULT_MEMORY_LIMIT)
    # Vuoto o soli spazi = nessun override: chi fa
    # `client=os.environ.get("X") or ""` non deve perdere `DCL_CLIENT_NAME`.
    name = _clean_client_name(client) if client and client.strip() else client_name()
    return {"memory_limit": limit, "custom_user_agent": name}


def _apply_env_settings(con: duckdb.DuckDBPyConnection) -> None:
    """Applica i limiti da env (threads, preserve) per runner CI con poca RAM."""
    t = os.environ.get(_THREADS_ENV)
    if t:
        con.execute(f"SET threads={int(t)}")
    po = os.environ.get(_PRESERVE_ORDER_ENV)
    if po and po.lower() in ("false", "0"):
        con.execute("SET preserve_insertion_order=false")


def open_connection(
    database: str = ":memory:",
    extensions: list[str] | None = None,
    config: Mapping[str, Any] | None = None,
    client: str | None = None,
) -> Any:
    """Apre una connessione DuckDB con la config del Lab, senza context manager.

    Stessa configurazione di :func:`safe_connect`, per chi deve tenere la
    connessione viva (cache di una dashboard, MCP con connessione persistente).
    La chiusura è a carico del chiamante.

    Args:
        database: Path al database o ``":memory:"`` (default).
        extensions: Lista di estensioni DuckDB (``["httpfs"]``, ``["icu"]``).
        config: Config DuckDB (es. ``gcs_httpfs_config()``). Sovrascrive i default.
        client: Nome per i usage log GCS; vince su ``DCL_CLIENT_NAME``.
            Vuoto o soli spazi = nessun override (si usa l'env).

    Returns:
        duckdb.DuckDBPyConnection — connessione aperta.

    """
    import duckdb

    merged_config: dict[str, Any] = {**_default_config(client), **(config or {})}
    con = duckdb.connect(database, config=merged_config)
    try:
        con.execute("PRAGMA disable_progress_bar")
        _apply_env_settings(con)
        if extensions:
            for ext in extensions:
                con.execute(f"INSTALL {ext}")
                con.execute(f"LOAD {ext}")
        # httpfs: la config passata a duckdb.connect() non viene riconosciuta
        # dall'estensione. Va applicata via SET dopo LOAD.
        if config:
            for k, v in config.items():
                if k.startswith("s3_"):
                    con.execute(f"SET {k} = '{v}'")
    except Exception:
        con.close()
        raise
    return con


@contextmanager
def safe_connect(
    database: str = ":memory:",
    extensions: list[str] | None = None,
    config: Mapping[str, Any] | None = None,
    client: str | None = None,
) -> Generator[Any, None, None]:
    """Context manager per connessioni DuckDB.

    Applica la config di default (``memory_limit`` da ``DUCKDB_MEMORY_LIMIT``
    o ``'2GB'``, e ``custom_user_agent`` da ``DCL_CLIENT_NAME``) e
    ``PRAGMA disable_progress_bar``.

    Args:
        database: Path al database o ``":memory:"`` (default).
        extensions: Lista di estensioni DuckDB (``["httpfs"]``, ``["icu"]``).
        config: Config DuckDB (es. ``gcs_httpfs_config()``). Sovrascrive i default,
            incluse le env var.
        client: Nome per i usage log GCS; vince su ``DCL_CLIENT_NAME``.
            Vuoto o soli spazi = nessun override (si usa l'env). Utile
            agli script che vogliono un'identità senza sporcare l'ambiente.

    Yields:
        duckdb.DuckDBPyConnection — connessione aperta.

    """
    con = open_connection(database, extensions=extensions, config=config, client=client)
    try:
        yield con
    finally:
        try:
            con.close()
        except Exception:
            pass


@contextmanager
def gcs_connect(
    path: str | Path,
    database: str = ":memory:",
) -> Generator[Any, None, None]:
    """Context manager per leggere parquet da GCS via DuckDB.

    DuckDB legge ``https://storage.googleapis.com/...`` nativamente
    senza estensioni (stabile, senza bug httpfs).

    Per path ``s3://...`` o ``gs://...`` (inclusi glob multi-file
    ``gs://bucket/slug/*/*.parquet``) carica httpfs (backward compat
    e unica via per i glob: HTTP generico non supporta glob).

    Args:
        path: Path al parquet (HTTPS preferito per stabilità).
        database: Database DuckDB (default ``:memory:``).

    Yields:
        duckdb.DuckDBPyConnection — connessione aperta.

    """
    s = str(path)
    # Tolleranza doppio/singolo slash per coerenza con s3:// e s3:/ (gs:/ non
    # è mai stato usato, ma il pattern resta simmetrico e il routing corretto).
    needs_httpfs = s.startswith(("s3://", "s3:/", "gs://", "gs:/"))
    if needs_httpfs:
        with safe_connect(
            database=database, extensions=["httpfs"], config=gcs_httpfs_config()
        ) as con:
            yield con
    else:
        with safe_connect(database=database) as con:
            yield con
