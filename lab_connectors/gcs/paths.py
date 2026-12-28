"""Path contract GCS per DataCivicLab.

Carica ``paths.json`` e fornisce risoluzione pattern e composizione URL.
Pattern e bucket names sono nel JSON; questo modulo è solo un wrapper tipato.

Usage::

    from lab_connectors.gcs.paths import gs_url, resolve

    resolve("clean_parquet", slug="demo", year=2024)
    # → "demo/2024/demo_2024_clean.parquet"

    gs_url("clean", "clean_parquet", slug="demo", year=2024)
    # → "gs://dataciviclab-clean/demo/2024/demo_2024_clean.parquet"
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import warnings
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# URL firmati GCS (bucket privati)
# ---------------------------------------------------------------------------

DEFAULT_SIGNED_URL_TTL: int = 600
MAX_SIGNED_URL_TTL: int = 604800  # limite V4 (7 giorni)
SIGNER_ENV_VAR: str = "DCL_GCS_SIGNER"
SIGNED_URL_TTL_ENV_VAR: str = "DCL_GCS_SIGNED_URL_TTL"
_SOURCE_SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
_TARGET_SCOPE = "https://www.googleapis.com/auth/devstorage.read_only"
_ADC_FILENAME = "application_default_credentials.json"
_SIGNING_LOCAL = threading.local()
_ALLOWED_SIGNED_METHODS = ("GET", "HEAD")

# ---------------------------------------------------------------------------
# Caricamento contratto (lazy, thread-safe)
# ---------------------------------------------------------------------------

_CONTRACT_PATH = Path(__file__).resolve().parent / "paths.json"
_CONTRACT: dict[str, Any] | None = None
_CONTRACT_LOCK = threading.Lock()


def load_contract() -> dict[str, Any]:
    """Carica paths.json. Lazy, thread-safe. Fallisce forte se manca."""
    global _CONTRACT
    if _CONTRACT is not None:
        return _CONTRACT
    with _CONTRACT_LOCK:
        if _CONTRACT is not None:
            return _CONTRACT
        try:
            _CONTRACT = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise RuntimeError(
                f"paths.json non trovato in {_CONTRACT_PATH}. "
                "Include il file in pyproject.toml [tool.setuptools.package-data]."
            ) from None
        return _CONTRACT


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def get_bucket(bucket_key: str) -> str:
    """Nome bucket per chiave (``clean``, ``mart``)."""
    buckets = load_contract()["buckets"]
    if bucket_key not in buckets:
        raise KeyError(f"Bucket sconosciuto: {bucket_key!r}. Options: {list(buckets)}")
    return buckets[bucket_key]


def resolve(pattern_key: str, *, prefix: str = "", **kwargs: Any) -> str:
    """Risolve un pattern in path relativo al bucket root.

    I pattern senza placeholder (es. ``catalog_signals``) non richiedono kwargs.
    Quelli con placeholder (es. ``clean_parquet``) richiedono ``slug``, ``year`` ecc.

    Args:
        pattern_key: Chiave del pattern (es. ``clean_parquet``).
        prefix: Prefisso opzionale da prependere al path risolto.
            Serve per repo che pubblicano sotto una subdirectory
            (es. ``prefix="open-politica/"``).
        **kwargs: Parametri del pattern (``slug``, ``year``, ``table``).

    Returns:
        Path relativo al bucket root, es. ``slug/2024/slug_2024_clean.parquet``.

    """
    patterns = load_contract()["patterns"]
    if pattern_key not in patterns:
        raise KeyError(f"Pattern sconosciuto: {pattern_key!r}. Options: {list(patterns)}")
    try:
        resolved = patterns[pattern_key].format(**kwargs)
    except KeyError as e:
        raise KeyError(
            f"Parametro mancante per {pattern_key!r}: {e}. Template: {patterns[pattern_key]!r}"
        ) from None
    return f"{prefix}{resolved}" if prefix else resolved


def gs_url(bucket_key: str, pattern_key: str, *, prefix: str = "", **kwargs: Any) -> str:
    """URL ``gs://<bucket>/<path>``.

    Args:
        bucket_key: Chiave bucket (``clean``, ``mart``).
        pattern_key: Chiave del pattern.
        prefix: Prefisso opzionale (es. ``"open-politica/"``).
        **kwargs: Parametri del pattern.

    """
    return f"gs://{get_bucket(bucket_key)}/{resolve(pattern_key, prefix=prefix, **kwargs)}"


def https_url(bucket_key: str, pattern_key: str, *, prefix: str = "", **kwargs: Any) -> str:
    """URL pubblico ``https://storage.googleapis.com/<bucket>/<path>``.

    Args:
        bucket_key: Chiave bucket (``clean``, ``mart``).
        pattern_key: Chiave del pattern.
        prefix: Prefisso opzionale (es. ``"open-politica/"``).
        **kwargs: Parametri del pattern.

    """
    bucket = get_bucket(bucket_key)
    return (
        f"https://storage.googleapis.com/{bucket}/{resolve(pattern_key, prefix=prefix, **kwargs)}"
    )


# ---------------------------------------------------------------------------
# GCS URL parsing
# ---------------------------------------------------------------------------


def public_url(uri: str) -> str:
    """Converti un URI ``gs://`` o ``s3://`` nel corrispondente URL HTTPS pubblico.

    Accetta ``gs://bucket/key`` o ``s3://bucket/key`` e restituisce
    ``https://storage.googleapis.com/bucket/key``.

    Se l'input non è un URI ``gs://`` o ``s3://``, viene restituito invariato.

    Args:
        uri: URI GCS o S3 (es. ``gs://dataciviclab-clean/demo/file.parquet``).

    Returns:
        URL HTTPS pubblico.

    Example::

        >>> public_url("gs://dataciviclab-clean/demo/file.parquet")
        "https://storage.googleapis.com/dataciviclab-clean/demo/file.parquet"
        >>> public_url("s3://dataciviclab-clean/demo/file.parquet")
        "https://storage.googleapis.com/dataciviclab-clean/demo/file.parquet"

    """
    if uri.startswith("gs://"):
        return "https://storage.googleapis.com/" + uri[5:]
    if uri.startswith("s3://"):
        return "https://storage.googleapis.com/" + uri[5:]
    return uri


def parse_gs_url(url: str) -> tuple[str, str]:
    """Analizza un URL ``gs://`` in (bucket, key).

    Args:
        url: URL del tipo ``gs://dataciviclab-clean/demo/2024/file.parquet``.

    Returns:
        Tupla ``(bucket, key)`` — es. ``("dataciviclab-clean", "demo/2024/file.parquet")``.

    Raises:
        ValueError: se l'URL non inizia con ``gs://``.


    Example::

        >>> parse_gs_url("gs://bucket/path/to/file.parquet")
        ("bucket", "path/to/file.parquet")

    """
    if not url.startswith("gs://"):
        raise ValueError(f"URL deve iniziare con gs://, ricevuto: {url}")
    rest = url[5:]  # rimuovi 'gs://'
    bucket, sep, key = rest.partition("/")
    if not sep:
        raise ValueError(f"URL gs:// senza path: {url}")
    return (bucket, key)


# ---------------------------------------------------------------------------
# Bucket names (costanti — corrispondono a paths.json)
# ---------------------------------------------------------------------------

CLEAN_BUCKET: str = get_bucket("clean")
MART_BUCKET: str = get_bucket("mart")


# ---------------------------------------------------------------------------
# Signed URL V4 (bucket privati)
# ---------------------------------------------------------------------------


def _signer_name(signer: str | None) -> str:
    name = (signer or os.environ.get(SIGNER_ENV_VAR) or "").strip()
    if not name:
        raise ValueError(
            f"signed_url: signer mancante; passa signer=... o imposta {SIGNER_ENV_VAR}"
        )
    return name


def _signed_url_ttl(ttl: int | None) -> int:
    raw: Any = ttl
    if raw is None:
        raw = os.environ.get(SIGNED_URL_TTL_ENV_VAR) or DEFAULT_SIGNED_URL_TTL
    try:
        seconds = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"TTL URL firmato non valido: {raw!r}") from exc
    if not 1 <= seconds <= MAX_SIGNED_URL_TTL:
        raise ValueError(f"TTL URL firmato fuori range 1..{MAX_SIGNED_URL_TTL} secondi: {seconds}")
    return seconds


def _signed_url_method(method: str) -> str:
    normalized = method.upper()
    if normalized not in _ALLOWED_SIGNED_METHODS:
        raise ValueError(
            f"Metodo URL firmato non supportato: {method!r} "
            f"(ammessi: {', '.join(_ALLOWED_SIGNED_METHODS)})"
        )
    return normalized


def _adc_file_path() -> str | None:
    """Percorso del file ADC locale (env esplicito o configurazione gcloud).

    Evita ``google.auth.default()`` quando l'ADC è un file: ``default()``
    risolve anche il progetto con ``gcloud config get project``, che la firma
    non usa e che su ambienti con ``gcloud`` lento (WSL) costa secondi.
    """
    explicit = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if explicit:
        return explicit
    config_dir = os.environ.get("CLOUDSDK_CONFIG", "").strip()
    if not config_dir:
        if os.name == "nt":
            appdata = os.environ.get("APPDATA", "").strip()
            if not appdata:
                return None
            config_dir = os.path.join(appdata, "gcloud")
        else:
            config_dir = os.path.join(os.path.expanduser("~"), ".config", "gcloud")
    path = os.path.join(config_dir, _ADC_FILENAME)
    return path if os.path.isfile(path) else None


def _load_source_credentials() -> Any:
    """ADC sorgente: file locale/WIF se esiste, altrimenti ``default()``.

    Il file copre l'utente locale e la CI WIF; ``default()`` resta il fallback
    per metadata server o ambienti senza file ADC.
    """
    try:
        import google.auth
    except ImportError as exc:  # pragma: no cover - dipende dall'extra gcs
        raise RuntimeError(
            "signed_url richiede l'extra gcs di lab-connectors (google-cloud-storage)"
        ) from exc
    try:
        adc_path = _adc_file_path()
        if adc_path is not None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                credentials, _ = google.auth.load_credentials_from_file(
                    adc_path, scopes=list(_SOURCE_SCOPES)
                )
            return credentials
        credentials, _ = google.auth.default(scopes=list(_SOURCE_SCOPES))
        return credentials
    except Exception as exc:  # messaggio contestuale all'operazione
        raise RuntimeError(f"signed_url: ADC non disponibile: {exc}") from exc


def _build_signing_credentials(source: Any, signer: str) -> Any:
    try:
        from google.auth import impersonated_credentials
    except ImportError as exc:  # pragma: no cover - dipende dall'extra gcs
        raise RuntimeError(
            "signed_url richiede l'extra gcs di lab-connectors (google-cloud-storage)"
        ) from exc
    return impersonated_credentials.Credentials(
        source_credentials=source,
        target_principal=signer,
        target_scopes=[_TARGET_SCOPE],
        lifetime=900,
    )


def _build_signing_client(credentials: Any) -> Any:
    try:
        from google.cloud import storage
    except ImportError as exc:  # pragma: no cover - dipende dall'extra gcs
        raise RuntimeError(
            "signed_url richiede l'extra gcs di lab-connectors (google-cloud-storage)"
        ) from exc
    # Un project esplicito (anche vuoto) evita la risoluzione di default del
    # client, che altrimenti interroga gcloud o il metadata server; la firma
    # V4 non usa il project.
    return storage.Client(credentials=credentials, project="")


def _adc_fingerprint() -> tuple[Any, ...]:
    """Impronta della sorgente ADC: percorso + contenuto del file.

    Il contenuto (hash) intercetta anche una sostituzione dello stesso file a
    parità di dimensione e timestamp; il percorso distingue il cambio di
    ``GOOGLE_APPLICATION_CREDENTIALS``. Senza file (metadata/WIF) la sorgente
    è ``default``.
    """
    path = _adc_file_path()
    if path is None:
        return ("default",)
    try:
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ("unreadable", path)
    return ("file", path, digest)


def _signing_cache() -> dict[str, tuple[tuple[Any, ...], Any, Any]]:
    cache: dict[str, tuple[tuple[Any, ...], Any, Any]] | None = getattr(
        _SIGNING_LOCAL, "contexts", None
    )
    if cache is None:
        cache = {}
        _SIGNING_LOCAL.contexts = cache
    return cache


def _clear_signing_cache() -> None:
    cache: dict[str, tuple[tuple[Any, ...], Any, Any]] | None = getattr(
        _SIGNING_LOCAL, "contexts", None
    )
    if cache is not None:
        cache.clear()


def _evict_signing_context(signer: str) -> None:
    cache: dict[str, tuple[tuple[Any, ...], Any, Any]] | None = getattr(
        _SIGNING_LOCAL, "contexts", None
    )
    if cache is not None:
        cache.pop(signer, None)


def _is_refresh_error(exc: BaseException) -> bool:
    """Restituisce True se ``exc`` (o la sua catena) è un ``RefreshError``."""
    try:
        from google.auth.exceptions import RefreshError
    except ImportError:
        return False
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, RefreshError):
            return True
        current = current.__cause__ or current.__context__
    return False


def _default_signing_context(signer: str) -> tuple[Any, Any]:
    """``(ImpersonatedCredentials, storage.Client)`` cachati per thread e signer.

    La cache si invalida da sola se cambia il percorso o il contenuto del file
    ADC (impronta): un processo lungo non può continuare a firmare con
    un'identità vecchia. Credenziali e client restano per-thread.
    """
    cache = _signing_cache()
    fingerprint = _adc_fingerprint()
    cached = cache.get(signer)
    if cached is not None and cached[0] == fingerprint:
        return cached[1], cached[2]
    source = _load_source_credentials()
    credentials = _build_signing_credentials(source, signer)
    client = _build_signing_client(credentials)
    cache[signer] = (fingerprint, credentials, client)
    return credentials, client


def _default_signing_credentials(signer: str) -> Any:
    """ADC (locale o WIF) → ``ImpersonatedCredentials`` sulla SA signer."""
    return _default_signing_context(signer)[0]


def _generate_signed_url_v4(
    uri: str,
    *,
    ttl: int,
    signer: str,
    method: str = "GET",
    credentials: Any | None = None,
) -> str:
    bucket_name, key = parse_gs_url(uri)
    if not bucket_name or not key:
        raise ValueError(f"signed_url: URI gs:// incompleto: {uri}")
    used_cache = credentials is None
    if credentials is not None:
        client = _build_signing_client(credentials)
    else:
        _, client = _default_signing_context(signer)
    blob = client.bucket(bucket_name).blob(key)
    try:
        return str(
            blob.generate_signed_url(
                version="v4", expiration=ttl, method=_signed_url_method(method)
            )
        )
    except Exception as exc:
        if used_cache and _is_refresh_error(exc):
            # Credenziali revocate/scadute: mai riusare la voce vecchia in
            # silenzio; la chiamata successiva ricarica l'ADC.
            _evict_signing_context(signer)
        raise


def signed_url(
    uri: str,
    *,
    ttl: int | None = None,
    signer: str | None = None,
    method: str = "GET",
    credentials: Any | None = None,
) -> str:
    """URL HTTPS V4 firmato per un oggetto GCS privato.

    La firma avviene via IAM Credentials ``signBlob`` usando l'ADC (utente
    locale o credenziale WIF) e impersonando la ``signer`` SA. Non usa chiavi
    statiche. ``ttl`` è in secondi (default: ``DCL_GCS_SIGNED_URL_TTL`` oppure
    ``DEFAULT_SIGNED_URL_TTL``; massimo V4: 7 giorni). ``method`` è il metodo
    HTTP incluso nella firma (``GET`` o ``HEAD``): l'URL va usato con lo stesso
    metodo.

    Args:
        uri: URI ``gs://bucket/key`` (niente glob).
        ttl: Durata in secondi; se ``None`` legge l'ambiente o il default.
        signer: Email SA che firma; se ``None`` legge ``DCL_GCS_SIGNER``.
        method: Metodo HTTP da firmare (``GET`` default, oppure ``HEAD``).
        credentials: Credenziali ``Signing`` opzionali (test/integrazione).

    Returns:
        URL HTTPS firmato leggibile da DuckDB.

    Raises:
        ValueError: URI non valido, glob, signer/TTL/metodo mancante o non valido.
        RuntimeError: extra ``gcs`` assente o ADC non disponibile.

    """
    bucket, key = parse_gs_url(uri)
    if not bucket or not key:
        raise ValueError(f"signed_url: URI gs:// incompleto: {uri}")
    if "*" in key:
        raise ValueError(f"signed_url: non supporta glob, espandi prima: {uri}")
    return _generate_signed_url_v4(
        uri,
        ttl=_signed_url_ttl(ttl),
        signer=_signer_name(signer),
        method=_signed_url_method(method),
        credentials=credentials,
    )


def clean_url(
    uri: str,
    *,
    ttl: int | None = None,
    signer: str | None = None,
    method: str = "GET",
    credentials: Any | None = None,
) -> str:
    """URL per un oggetto: firmato se CLEAN, pubblico se MART.

    ``clean`` non è più leggibile in anonimo: un file singolo richiede un URL
    V4 firmato (``signed_url``) con il metodo HTTP che verrà usato. ``mart``
    resta pubblico e non viene firmato. Bucket diversi da clean/mart sollevano
    ``ValueError`` (per il bucket di prova usare ``signed_url`` direttamente).
    """
    bucket, _ = parse_gs_url(uri)
    method = _signed_url_method(method)
    if bucket == MART_BUCKET:
        return public_url(uri)
    if bucket == CLEAN_BUCKET:
        return signed_url(uri, ttl=ttl, signer=signer, method=method, credentials=credentials)
    raise ValueError(
        f"clean_url: bucket non gestito {bucket!r} (attesi {CLEAN_BUCKET!r} o {MART_BUCKET!r})"
    )


# ---------------------------------------------------------------------------
# Glob pattern → regex
# ---------------------------------------------------------------------------


def glob_to_regex(pattern: str) -> str:
    r"""Convert a glob pattern to an anchored regex (``^...$``).

    Supported wildcards:

    * ``*`` — matches any chars except ``/`` (single directory component).
    * ``**`` — matches any chars including ``/``.
    * ``**/`` — matches zero or more directory levels (``a/**/b`` matches
      ``a/b``, ``a/x/b``, ``a/x/y/b``).
    * ``?`` — matches any single char except ``/``.

    The returned regex is anchored with ``^`` and ``$`` so that
    ``re.match(glob_to_regex("*.parquet"), "a.parquet.bak")`` returns ``None``.

    Args:
        pattern: Glob pattern (e.g. ``"candidates/*/dataset.yml"``).

    Returns:
        Anchored regex string (e.g. ``"^candidates/[^/]*/dataset\.yml$"``).

    Example::

        >>> import re
        >>> rx = glob_to_regex("*.parquet")
        >>> bool(re.match(rx, "data.parquet"))
        True
        >>> bool(re.match(rx, "a.parquet.bak"))  # anchored
        False

    """
    parts: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*" and i + 1 < n and pattern[i + 1] == "*":
            if i + 2 < n and pattern[i + 2] == "/":
                # **/ = zero o piu' directory level
                parts.append("(?:.+/|)")
                i += 3
            else:
                # ** = tutto (anche attraverso /)
                parts.append(".*")
                i += 2
        elif c == "*":
            parts.append("[^/]*")
            i += 1
        elif c == "?":
            parts.append("[^/]")
            i += 1
        elif c in ".^$+{}[]\\|()":
            parts.append("\\" + c)
            i += 1
        else:
            parts.append(c)
            i += 1
    return "^" + "".join(parts) + "$"


# ---------------------------------------------------------------------------
# Location del registry → URL leggibili
# ---------------------------------------------------------------------------


@lru_cache(maxsize=128)
def _expand_glob_cached(uri: str, auth: bool) -> tuple[str, ...]:
    """Esegui il listing del bucket per un glob (cache di processo).

    Le dashboard e i build dei loader chiamano l'espansione più volte per lo
    stesso dataset (una per anno): senza cache ogni chiamata sarebbe una
    listing completa del prefix. La chiave include ``auth``: un glob privato e
    uno pubblico non devono condividere la cache.
    """
    bucket, key = parse_gs_url(uri)

    prefix = key[: key.index("*")]
    prefix = prefix[: prefix.rfind("/") + 1]

    from lab_connectors.gcs.client import list_objects

    pattern = re.compile(glob_to_regex(key))
    items = list_objects(bucket, prefix=prefix, auth=auth)
    return tuple(
        sorted(
            f"gs://{bucket}/{item['name']}" for item in items if pattern.match(item.get("name", ""))
        )
    )


def expand_glob(uri: str, *, auth: bool = False) -> list[str]:
    """Espande un glob ``gs://`` listando il bucket (con cache).

    DuckDB non espande i glob su HTTPS generico, quindi i consumer devono
    risolverli a monte. Il listing è limitato al prefisso che precede il primo
    ``*`` e filtrato con ``glob_to_regex``. Il risultato è cachato per processo
    (``clear_glob_cache()`` per invalidare), separatamente per ``auth``.

    Args:
        uri: URI ``gs://`` con almeno un ``*``.
        auth: ``True`` per bucket privati (SDK/ADC, nessun fallback HTTP);
            ``False`` (default) per il listing pubblico via HTTP API.

    Returns:
        URI ``gs://`` ordinati che matchano il glob, o ``[]`` se nessuno.

    Raises:
        ValueError: se l'URI non è ``gs://``.
        RuntimeError: se il listing del bucket fallisce.

    """
    if "*" not in uri:
        return [uri]
    return list(_expand_glob_cached(uri, auth))


def clear_glob_cache() -> None:
    """Svuota la cache di espansione glob (test o refresh esplicito)."""
    _expand_glob_cached.cache_clear()


def _location_path(location: Any) -> str:
    """Path da un dict location del registry, da un oggetto o da una stringa."""
    if isinstance(location, str):
        return location
    if isinstance(location, Mapping):
        return str(location.get("path") or "")
    return str(getattr(location, "path", "") or "")


def location_urls(location: Any, years: list[int] | None = None) -> list[str]:
    """URL HTTPS dei parquet descritti da una ``location`` del registry.

    Contratto unico per "``location.path`` → file leggibili da DuckDB",
    usato da dashboard, Explorer e pagina SQL.

    Args:
        location: Voce ``location`` del registry (dict o dataclass ``Location``)
            oppure direttamente il path ``gs://``.
        years: Anni per cui espandere un path multi-file (``*`` sostituito
            con l'anno). Se assente, un glob viene espanso listando il bucket.

    Returns:
        URL HTTPS ordinati; ``[]`` se il path non è ``gs://`` o non c'è match.

    Raises:
        RuntimeError: se l'espansione del glob fallisce (rete/permessi). Il
            chiamante può ricadere sulla ricostruzione per anno.

    """
    path = _location_path(location)
    if not path.startswith("gs://"):
        return []

    if "*" not in path:
        return [public_url(path)]

    if years:
        return [public_url(path.replace("*", str(year))) for year in years]

    return [public_url(uri) for uri in expand_glob(path)]


# ---------------------------------------------------------------------------
# Convenience functions usate dai consumer
# ---------------------------------------------------------------------------


def pipeline_run(slug: str, year: int | str, *, prefix: str = "") -> str:
    """Path ``{prefix}{slug}/{year}/pipeline_run.json``."""
    return resolve("pipeline_run", prefix=prefix, slug=slug, year=str(year))


def mart_parquet(slug: str, year: int | str, table: str, *, prefix: str = "") -> str:
    """Path ``{prefix}{slug}/{year}/{table}.parquet`` nel bucket MART.

    Args:
        slug: Dataset slug (es. ``ispra_ru_base``).
        year: Anno (int o stringa).
        table: Nome della tabella MART (es. ``costi_procapite``).
        prefix: Prefisso opzionale (es. ``"open-politica/"``).

    Returns:
        Path relativo al bucket root.

    """
    return resolve("mart_parquet", prefix=prefix, slug=slug, year=str(year), table=table)


__all__ = [
    "CLEAN_BUCKET",
    "MART_BUCKET",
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
]
