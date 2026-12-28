"""Contract tests: documentation and stability matrix match the public API."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
API_REF = (ROOT / "docs" / "api-reference.md").read_text(encoding="utf-8")

PACKAGE_MODULES = (
    "lab_connectors.http",
    "lab_connectors.gcs",
    "lab_connectors.duckdb",
    "lab_connectors.registry",
    "lab_connectors.mcp",
    "lab_connectors.discovery",
    "lab_connectors.testing",
    "lab_connectors.branding",
    "lab_connectors.formatters",
    "lab_connectors.theme",
)

OFFICIAL_MODULES = (
    "lab_connectors.duckdb.queries",
    "lab_connectors.duckdb.sql_page",
)
# I moduli ufficiali con __all__ lo usano come fonte; fallback solo se assente.
OFFICIAL_MODULE_FALLBACK_EXPORTS = {
    "lab_connectors.duckdb.sql_page": {"render_sql_query"},
}
OFFICIAL_LEGACY_NAMES = {
    ("lab_connectors.duckdb.queries", "years_from_registry"),
}
OFFICIAL_DEPRECATED_NAMES: set[tuple[str, str]] = set()


def _official_module_exports(module_name: str) -> set[str]:
    module = importlib.import_module(module_name)
    names = getattr(module, "__all__", None)
    if names is None:
        names = OFFICIAL_MODULE_FALLBACK_EXPORTS.get(module_name)
    assert names is not None, f"{module_name} senza __all__ né fallback"
    return set(names)


def _official_module_states(module_name: str) -> dict[str, set[str]]:
    names = _official_module_exports(module_name)
    legacy = {n for n in names if (module_name, n) in OFFICIAL_LEGACY_NAMES}
    deprecated = {n for n in names if (module_name, n) in OFFICIAL_DEPRECATED_NAMES}
    return {
        "stable": names - legacy - deprecated,
        "legacy": legacy,
        "deprecated": deprecated,
    }


BACKTICK_RE = re.compile(r"`([^`]+)`")
MATRIX_HEADING = "## Stati API e matrice di stabilità"


def _matrix_section() -> str:
    start = API_REF.index(MATRIX_HEADING)
    rest = API_REF[start + len(MATRIX_HEADING) :]
    end = rest.find("\n## ")
    return rest if end < 0 else rest[:end]


def _parse_matrix() -> dict[str, dict[str, set[str]]]:
    rows: dict[str, dict[str, set[str]]] = {}
    for line in _matrix_section().splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 4:
            continue
        module_match = BACKTICK_RE.search(cells[0])
        if module_match is None:
            continue
        module = module_match.group(1)
        if module in {"Modulo"}:  # header
            continue
        states = {"stable": set(), "legacy": set(), "deprecated": set()}
        for state, cell in zip(("stable", "legacy", "deprecated"), cells[1:4], strict=True):
            states[state] = set(BACKTICK_RE.findall(cell))
        rows[module] = states
    return rows


def _expected_exports() -> dict[str, dict[str, set[str]]]:
    expected: dict[str, dict[str, set[str]]] = {}
    for module_name in PACKAGE_MODULES:
        module = importlib.import_module(module_name)
        names = set(module.__all__)
        deprecated = {"GCS_S3_CONFIG"} & names if module_name == "lab_connectors.duckdb" else set()
        legacy = names if module_name == "lab_connectors.theme" else set()
        stable = names - deprecated - legacy
        expected[module_name] = {
            "stable": stable,
            "legacy": legacy,
            "deprecated": deprecated,
        }
    import lab_connectors

    expected["lab_connectors"] = {
        "stable": set(),
        "legacy": set(lab_connectors.__all__),
        "deprecated": set(),
    }
    for module_name in OFFICIAL_MODULES:
        expected[module_name] = _official_module_states(module_name)
    return expected


def test_matrix_covers_every_public_symbol_once() -> None:
    """Ogni export pubblico è classificato una sola volta nella matrice."""
    matrix = _parse_matrix()
    expected = _expected_exports()
    assert set(matrix) == set(expected)
    for module, states in expected.items():
        matrix_states = matrix[module]
        all_matrix = set().union(*matrix_states.values())
        all_expected = set().union(*states.values())
        assert all_matrix == all_expected, f"matrice diversa da __all__ per {module}"
        for state in ("stable", "legacy", "deprecated"):
            assert matrix_states[state] == states[state], f"{module}: stato {state} errato"
        assert not (all_matrix & {n for n in all_matrix if n.startswith("_")})


def test_official_modules_are_importable_and_documented() -> None:
    """I moduli ufficiali espongono __all__ e coincidono con la matrice."""
    matrix = _parse_matrix()
    for module_name in OFFICIAL_MODULES:
        module = importlib.import_module(module_name)
        names = _official_module_exports(module_name)
        for name in names:
            assert not name.startswith("_"), f"{module_name}.__all__ contiene {name!r}"
            assert hasattr(module, name), f"{module_name}.{name} mancante"
        assert set().union(*matrix[module_name].values()) == names
        assert matrix[module_name] == _official_module_states(module_name)


@pytest.mark.parametrize(
    "module_name",
    list(PACKAGE_MODULES) + list(OFFICIAL_MODULES) + ["lab_connectors"],
)
def test_public_symbols_are_documented_in_body(module_name: str) -> None:
    """I simboli classificati compaiono nel corpo dell'API reference, fuori matrice."""
    matrix = _parse_matrix()
    body = API_REF.replace(_matrix_section(), "")
    names = set().union(*matrix[module_name].values())
    for name in sorted(names):
        assert re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", body), (
            f"{module_name}.{name} non documentato nel corpo di docs/api-reference.md"
        )


def test_api_states_legend_and_cli_are_documented() -> None:
    """Legenda dei quattro stati, CLI e nota interna sono presenti."""
    for term in ("Stable", "Legacy", "Deprecated", "Internal"):
        assert term in _matrix_section()
    assert "audit-test-markers" in API_REF
    assert "PROBE_TIMEOUT" in API_REF
    assert "classify_probe_error" in API_REF


def test_readme_lists_every_official_module() -> None:
    """Il README elenca tutti i package/moduli ufficiali."""
    for module_name in PACKAGE_MODULES:
        assert module_name in README, f"{module_name} mancante nel README"
    for module_name in OFFICIAL_MODULES:
        assert module_name in README, f"{module_name} mancante nel README"
    assert "Stati API" in README
    assert "lab-connectors[mcp]" in README
    assert "lab-connectors[duckdb]" in README
    assert "lab-connectors[gcs]" in README
