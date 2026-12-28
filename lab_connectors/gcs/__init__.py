"""GCS client + path contract per DataCivicLab.

Supporta modalità SDK (autenticato) e HTTP API (pubblico).
Il modulo ``paths`` espone i path contract canonici per tutti gli artifact GCS del Lab.
"""

from __future__ import annotations

from lab_connectors.gcs.client import (
    GcsObjectError,
    list_objects,
    object_exists,
    upload_file,
    upload_string,
)
from lab_connectors.gcs.paths import (
    CLEAN_BUCKET,
    MART_BUCKET,
    clean_url,
    clear_glob_cache,
    expand_glob,
    get_bucket,
    glob_to_regex,
    gs_url,
    https_url,
    load_contract,
    location_urls,
    mart_parquet,
    parse_gs_url,
    pipeline_run,
    public_url,
    resolve,
    signed_url,
)

__all__ = [
    # GCS client
    "GcsObjectError",
    "list_objects",
    "object_exists",
    "upload_file",
    "upload_string",
    # Path contract
    "CLEAN_BUCKET",
    "MART_BUCKET",
    "clean_url",
    "clear_glob_cache",
    "expand_glob",
    "get_bucket",
    "glob_to_regex",
    "gs_url",
    "https_url",
    "load_contract",
    "location_urls",
    "mart_parquet",
    "parse_gs_url",
    "pipeline_run",
    "public_url",
    "resolve",
    "signed_url",
]
