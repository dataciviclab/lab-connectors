"""Contract tests for the public package surface.

Verifies that every package exposes its declared ``__all__`` names, that the
new P1 exports are reachable from their canonical packages, and that the
testing package declares only its public test helpers.
"""

from __future__ import annotations

import importlib
import warnings

import pytest

pytestmark = pytest.mark.contract

PACKAGES = (
    "lab_connectors.http",
    "lab_connectors.gcs",
    "lab_connectors.duckdb",
    "lab_connectors.registry",
    "lab_connectors.mcp",
    "lab_connectors.discovery",
    "lab_connectors.testing",
    "lab_connectors.branding",
    "lab_connectors.formatters",
)


@pytest.mark.parametrize("module_name", PACKAGES)
def test_all_exports_are_importable_and_public(module_name: str) -> None:
    """Every __all__ name resolves from its package and is not private."""
    module = importlib.import_module(module_name)
    assert hasattr(module, "__all__"), f"{module_name} non dichiara __all__"
    assert len(module.__all__) == len(set(module.__all__))
    for name in module.__all__:
        assert not name.startswith("_"), f"{module_name}.__all__ contiene {name!r}"
        if module_name == "lab_connectors.duckdb" and name == "GCS_S3_CONFIG":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                value = getattr(module, name)
        else:
            value = getattr(module, name)
        assert value is not None, f"{module_name}.{name} non risolve"


def test_new_p1_exports_from_canonical_packages() -> None:
    """New P1 public symbols are exposed by their approved packages."""
    from lab_connectors.duckdb import GcsHttpfsConfig, gcs_httpfs_config
    from lab_connectors.gcs import public_url
    from lab_connectors.http import (
        ResponseLike,
        parse_sparql_xml,
        probe_url_headers,
    )
    from lab_connectors.registry import normalize_prefix

    assert callable(gcs_httpfs_config)
    assert GcsHttpfsConfig is not None
    assert callable(public_url)
    assert ResponseLike is not None
    assert callable(parse_sparql_xml)
    assert callable(probe_url_headers)
    assert callable(normalize_prefix)


def test_testing_declares_only_public_test_helpers() -> None:
    """testing __all__ is explicit and keeps _FakeResponse internal."""
    from lab_connectors import testing

    assert testing.__all__ == ["FakeHttpClient", "fake_response"]
    assert "_FakeResponse" not in testing.__all__
