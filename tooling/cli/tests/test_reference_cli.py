"""`mascope reference` guard rails, and the Stage A licence gate it reports.

An activating sync replaces whatever is currently serving annotations, and
`--prune` deletes the load it replaces, so both are gated behind a confirmation
the way `mascope dev db drop` is. These tests pin that the gate is reached
before any database work: declining must abort without a connection being
opened, which is what makes a mistyped command harmless.

`status` is the one place an operator can see which reference records peak
assignment is actually allowed to match. The tests at the bottom pin three
things: the default (unconfigured = everything matched, and no extra query
paid for), what a configured allowlist reports per active source, and that the
full licence-tag vocabulary is printed either way - the gate is an exact string
match, so a tag the operator never saw is a tag they drop without noticing.

The last three tests leave the CLI and read the documentation instead. The
vocabulary is enumerated by hand in four places, and an exact-match gate turns
a tag missing from any of them into a source dropped in silence. Each place is
checked on its own enumeration and never on the copy-paste example, which
already spells out six of the seven tags and would otherwise answer for prose
that has gone stale; the example is then checked separately, against the
registry.
"""

import re
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from typer.testing import CliRunner

import mascope_cli.cmd.reference.main as reference_main
import mascope_reference.sources as reference_sources
from mascope_cli.cmd.reference.main import reference_app
from mascope_cli.runtime import runtime
from mascope_reference.ingest import SourceKindConflict, SpectrumIngestResult
from mascope_reference.scope import MIRROR_WINDOW, UNBOUNDED, KnownWindow, SourceScope
from mascope_reference.selection import UNDECLARED


runner = CliRunner()


@pytest.fixture
def dump(tmp_path):
    """A readable file so the argument's exists=True check passes."""
    path = tmp_path / "custom.csv"
    path.write_text("name,formula\nGlucose,C6H12O6\n", encoding="utf-8")
    return path


@pytest.fixture
def no_engine(monkeypatch):
    """Fail loudly if the command reaches the database."""

    def _boom():
        raise AssertionError("the database must not be touched before confirmation")

    monkeypatch.setattr("mascope_cli.cmd.reference.main._sync_engine", _boom)


def test_sync_aborts_when_confirmation_is_declined(dump, no_engine):
    result = runner.invoke(
        reference_app,
        ["sync", "custom", str(dump), "--version", "v1"],
        input="n\n",
    )
    assert result.exit_code != 0


def test_sync_confirmation_names_the_deletion_when_pruning(dump, no_engine):
    result = runner.invoke(
        reference_app,
        ["sync", "custom", str(dump), "--version", "v1", "--prune"],
        input="n\n",
    )
    # The operator is told that prior loads are destroyed, not just replaced.
    assert "DELETE" in result.output
    assert result.exit_code != 0


def test_staging_needs_no_confirmation(dump, monkeypatch):
    # Staging exposes nothing, so it must not prompt. It is allowed to reach the
    # engine; failing there proves the prompt was not the thing that stopped it.
    reached = {}

    def _engine():
        reached["yes"] = True
        raise RuntimeError("stop here")

    monkeypatch.setattr("mascope_cli.cmd.reference.main._sync_engine", _engine)
    runner.invoke(
        reference_app,
        ["sync", "custom", str(dump), "--version", "v1", "--stage"],
        input="",
    )
    assert reached.get("yes") is True


def test_activate_aborts_when_confirmation_is_declined(no_engine):
    result = runner.invoke(
        reference_app,
        ["activate", "custom", "--version", "v1"],
        input="n\n",
    )
    assert result.exit_code != 0


def test_deactivate_aborts_when_confirmation_is_declined(no_engine):
    result = runner.invoke(reference_app, ["deactivate", "pubchem"], input="n\n")
    assert "no longer read it" in result.output
    assert result.exit_code != 0


# --- The window a sync writes -------------------------------------------------


@pytest.fixture
def captured_ingest(monkeypatch):
    """Stand in for the ingest, recording the scope a sync hands it."""
    seen = {}

    class _Result:
        def __init__(self, scope, citations):
            self.scope = scope
            self.citations = tuple(citations or ())
            self.selection = UNDECLARED
            self.ingested = 1
            self.skipped = 0
            self.source = "my-list"
            self.version = "v1"
            self.reference_source_id = 1
            self.kind = "compound"
            self.resolved_by = None

    class _Engine:
        def dispose(self):
            pass

    def _ingest(engine, adapter, path, version, **kwargs):
        seen.update(kwargs)
        return _Result(kwargs["scope"], kwargs["citations"])

    monkeypatch.setattr(reference_main, "_sync_engine", _Engine)
    monkeypatch.setattr(reference_main, "ingest", _ingest)
    monkeypatch.setattr(reference_main, "_absent_sources", lambda engine: ())
    return seen


def test_a_universe_only_sync_says_only_the_universe_reads_it(
    dump, captured_ingest, monkeypatch
):
    from mascope_reference.ingest import Resolution

    real = reference_main.ingest

    def _universe_ingest(*args, **kwargs):
        result = real(*args, **kwargs)
        result.kind = "universe"
        result.resolved_by = Resolution("comptox", "2025-12", 1)
        return result

    lines: list[str] = []
    monkeypatch.setattr(reference_main, "ingest", _universe_ingest)
    monkeypatch.setattr(reference_main, "_absent_sources", lambda engine: ("mcm331",))
    monkeypatch.setattr(reference_main.runtime.logger, "info", lines.append)
    result = runner.invoke(
        reference_app, ["sync", "cpdat", str(dump), "--version", "4.0", "--yes"]
    )
    assert result.exit_code == 0, result.output
    assert lines[-3:] == [
        "Universe only: counted and named in the name universe, never matched, "
        "listed or targeted.",
        "DTXSIDs resolved against 'comptox' version '2025-12'; one it does not "
        "hold, or holds charged, is skipped. Load it again after a new 'comptox' "
        "export.",
        "Name universe: lacks 1 required source (mcm331); until they are loaded, "
        "no formula is evaluated.",
    ]
    assert not any(
        line.startswith(("Matched as", "Where it applies")) for line in lines
    )


def test_a_sync_before_the_dsstox_export_ends_with_its_reason(dump, monkeypatch):
    from mascope_reference.ingest import UnresolvedSource

    class _Engine:
        def dispose(self):
            pass

    def _refuse(*args, **kwargs):
        raise UnresolvedSource("load the CompTox (DSSTox) export as 'comptox' first")

    errors: list[str] = []
    monkeypatch.setattr(reference_main, "_sync_engine", _Engine)
    monkeypatch.setattr(reference_main, "ingest", _refuse)
    monkeypatch.setattr(reference_main.runtime.logger, "error", errors.append)
    result = runner.invoke(
        reference_app, ["sync", "cpdat", str(dump), "--version", "4.0", "--yes"]
    )
    assert result.exit_code == 1
    assert errors == ["load the CompTox (DSSTox) export as 'comptox' first"]


def test_a_custom_list_syncs_unbounded_unless_the_flags_bound_it(dump, captured_ingest):
    result = runner.invoke(
        reference_app, ["sync", "custom", str(dump), "--version", "v1", "--yes"]
    )
    assert result.exit_code == 0, result.output
    assert captured_ingest["scope"] == SourceScope(UNBOUNDED)

    result = runner.invoke(
        reference_app,
        [
            "sync",
            "custom",
            str(dump),
            "--version",
            "v2",
            "--elements",
            "C,H,N,O,S,Si",
            "--max-carbon",
            "20",
            "--allow-radicals",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured_ingest["scope"] == SourceScope(
        KnownWindow(frozenset({"C", "H", "N", "O", "S", "Si"}), max_carbon=20),
        allow_radicals=True,
    )


def test_a_database_syncs_at_the_mirror_window_and_a_flag_lifts_it(
    tmp_path, captured_ingest
):
    dump = tmp_path / "pubchem.sdf"
    dump.write_text("", encoding="utf-8")
    result = runner.invoke(
        reference_app, ["sync", "pubchem", str(dump), "--version", "v1", "--yes"]
    )
    assert result.exit_code == 0, result.output
    assert captured_ingest["scope"] == SourceScope(MIRROR_WINDOW)

    result = runner.invoke(
        reference_app,
        ["sync", "pubchem", str(dump), "--version", "v2", "--max-mass", "any", "--yes"],
    )
    assert result.exit_code == 0, result.output
    assert captured_ingest["scope"].known_window == KnownWindow(
        MIRROR_WINDOW.elements, MIRROR_WINDOW.max_carbon, None
    )


def test_a_custom_list_records_the_polarity_its_flag_names(dump, captured_ingest):
    # A CSV names no polarity of its own; without the flag a positive-mode list
    # would be matched against negative samples too.
    result = runner.invoke(
        reference_app,
        [
            "sync",
            "custom",
            str(dump),
            "--version",
            "v1",
            "--polarity",
            "positive",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured_ingest["scope"] == SourceScope(UNBOUNDED, polarity="positive")


def test_a_polarity_that_cannot_be_read_is_refused_before_the_prompt(dump, no_engine):
    result = runner.invoke(
        reference_app,
        ["sync", "custom", str(dump), "--version", "v1", "--polarity", "neutral"],
        input="y\n",
    )
    assert result.exit_code == 1
    assert "Continue?" not in result.output


def test_a_bound_that_cannot_be_read_is_refused_before_the_prompt(dump, no_engine):
    result = runner.invoke(
        reference_app,
        ["sync", "custom", str(dump), "--version", "v1", "--max-carbon", "forty"],
        input="y\n",
    )
    assert result.exit_code == 1
    assert "Continue?" not in result.output


# --- What a sync cites --------------------------------------------------------


def test_a_sync_without_citation_flags_leaves_the_dump_to_say(dump, captured_ingest):
    result = runner.invoke(
        reference_app, ["sync", "custom", str(dump), "--version", "v1", "--yes"]
    )
    assert result.exit_code == 0, result.output
    # None: the ingest reads what the dump cites, a list file's references.
    assert captured_ingest["citations"] is None


def test_the_publication_the_flags_name_is_recorded(dump, captured_ingest, logged):
    result = runner.invoke(
        reference_app,
        [
            "sync",
            "custom",
            str(dump),
            "--version",
            "v1",
            "--citation",
            "A. Author, A paper.",
            "--doi",
            "10.1234/t.1",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured_ingest["citations"] == [
        {"citation": "A. Author, A paper.", "doi": "10.1234/t.1"}
    ]
    assert "info: Cites: A. Author, A paper. (10.1234/t.1)" in logged


def test_a_sync_reports_where_the_load_applies(dump, captured_ingest, logged):
    result = runner.invoke(
        reference_app, ["sync", "custom", str(dump), "--version", "v1", "--yes"]
    )
    assert result.exit_code == 0, result.output
    assert "info: Where it applies: no regimes: read for every sample." in logged


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        (["--citation", "A paper."], "neither a DOI nor an ISBN"),
        (["--doi", "10.1234/t.1"], "no citation"),
        (["--citation", "A paper.", "--doi", "doi:10.1234/t.1"], "is not a DOI"),
        (["--citation", "A book.", "--isbn", "978-3-95806-596-4"], "valid ISBN"),
    ],
)
def test_a_citation_that_cannot_be_followed_is_refused_before_the_prompt(
    dump, no_engine, logged, flags, expected
):
    result = runner.invoke(
        reference_app,
        ["sync", "custom", str(dump), "--version", "v1", *flags],
        input="y\n",
    )
    assert result.exit_code == 1
    assert "Continue?" not in result.output
    assert any(expected in line for line in logged), logged


# --- A spectral library's sync ------------------------------------------------


@pytest.fixture
def logged(monkeypatch):
    """What the command logs, one 'level: message' line each.

    Captured at the logger: loguru's sink writes past CliRunner's capture.
    """
    lines: list[str] = []
    for level in ("info", "success", "error"):
        monkeypatch.setattr(
            reference_main.runtime.logger,
            level,
            lambda message, _level=level: lines.append(f"{_level}: {message}"),
        )
    return lines


@pytest.fixture
def library_dump(tmp_path):
    path = tmp_path / "MassBank-data-2026.03.tar.gz"
    path.write_bytes(b"")
    return path


@pytest.fixture
def captured_spectra(monkeypatch):
    """Stand in for the spectral ingest, recording what a sync hands it."""
    seen = {}

    class _Engine:
        def dispose(self):
            pass

    def _ingest_spectra(engine, adapter, path, version, **kwargs):
        seen.update(kwargs, adapter=adapter, version=version)
        return SpectrumIngestResult(
            source=kwargs["source_name"] or adapter.name,
            version=version,
            reference_source_id=7,
            ingested=113,
            skipped={"not MS2": 22, "deprecated": 2},
        )

    def _no_compound_ingest(*args, **kwargs):
        raise AssertionError("a spectral library is not loaded as compounds")

    monkeypatch.setattr(reference_main, "_sync_engine", _Engine)
    monkeypatch.setattr(reference_main, "ingest_spectra", _ingest_spectra)
    monkeypatch.setattr(reference_main, "ingest", _no_compound_ingest)
    return seen


def test_a_spectral_library_syncs_its_spectra(library_dump, captured_spectra, logged):
    result = runner.invoke(
        reference_app,
        ["sync", "massbank", str(library_dump), "--version", "2026.03", "--yes"],
    )
    assert result.exit_code == 0, result.output
    assert captured_spectra["adapter"].name == "massbank"
    assert captured_spectra["version"] == "2026.03"
    assert captured_spectra["source_name"] is None
    assert captured_spectra["activate"] is True
    assert captured_spectra["prune"] is False
    assert captured_spectra["citations"] == ()
    log = "\n".join(logged)
    assert (
        "success: Ingested 113 spectra from 'massbank' (version '2026.03', "
        "source_id=7, 24 skipped: 22 not MS2, 2 deprecated)." in log
    )
    # No window is reported for what has none.
    assert "Matched as" not in log


def test_a_spectral_library_records_the_publication_its_flags_name(
    library_dump, captured_spectra
):
    result = runner.invoke(
        reference_app,
        [
            "sync",
            "massbank",
            str(library_dump),
            "--version",
            "2026.03",
            "--citation",
            "A. Author, A library.",
            "--doi",
            "10.1234/lib",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured_spectra["citations"] == [
        {"citation": "A. Author, A library.", "doi": "10.1234/lib"}
    ]


def test_a_spectral_library_stages_prunes_and_takes_a_name(
    library_dump, captured_spectra, logged
):
    result = runner.invoke(
        reference_app,
        [
            "sync",
            "mona",
            str(library_dump),
            "--version",
            "1",
            "--name",
            "mona-negative",
            "--stage",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured_spectra["source_name"] == "mona-negative"
    assert captured_spectra["activate"] is False
    assert "reference activate mona-negative --version 1" in "\n".join(logged)

    result = runner.invoke(
        reference_app,
        ["sync", "mona", str(library_dump), "--version", "2", "--prune", "--yes"],
    )
    assert result.exit_code == 0, result.output
    assert captured_spectra["prune"] is True


def test_a_spectral_sync_asks_before_replacing_the_active_version(
    library_dump, no_engine
):
    result = runner.invoke(
        reference_app,
        ["sync", "gnps", str(library_dump), "--version", "1", "--prune"],
        input="n\n",
    )
    assert result.exit_code != 0
    assert "replace the active version of 'gnps' and DELETE" in result.output


@pytest.mark.parametrize(
    "flag",
    [
        ["--elements", "C,H,O"],
        ["--max-carbon", "20"],
        ["--max-mass", "any"],
        ["--allow-radicals"],
        ["--no-allow-radicals"],
        ["--polarity", "positive"],
    ],
)
def test_window_flags_are_refused_for_a_spectral_library(
    library_dump, no_engine, logged, flag
):
    result = runner.invoke(
        reference_app,
        ["sync", "massbank", str(library_dump), "--version", "1", *flag],
        input="y\n",
    )
    assert result.exit_code == 1
    assert "Continue?" not in result.output
    # Either spelling of the radical flag is named by the option it sets.
    named = flag[0].replace("--no-", "--")
    assert f"error: {named} set how a compound source is matched" in logged[0]
    assert "'massbank' is a spectral library" in logged[0]


def test_a_spectral_sync_reports_a_name_held_by_compounds(
    library_dump, monkeypatch, logged
):
    class _Engine:
        def dispose(self):
            pass

    def _conflict(*args, **kwargs):
        raise SourceKindConflict("'hmdb' holds compounds")

    monkeypatch.setattr(reference_main, "_sync_engine", _Engine)
    monkeypatch.setattr(reference_main, "ingest_spectra", _conflict)
    result = runner.invoke(
        reference_app,
        ["sync", "mona", str(library_dump), "--version", "1", "--name", "hmdb", "-y"],
    )
    assert result.exit_code == 1
    assert "error: 'hmdb' holds compounds" in logged


def test_a_compound_sync_reports_a_name_held_by_spectra(dump, monkeypatch, logged):
    class _Engine:
        def dispose(self):
            pass

    def _conflict(*args, **kwargs):
        raise SourceKindConflict("'massbank' holds spectra")

    monkeypatch.setattr(reference_main, "_sync_engine", _Engine)
    monkeypatch.setattr(reference_main, "ingest", _conflict)
    result = runner.invoke(
        reference_app,
        ["sync", "custom", str(dump), "--version", "1", "--name", "massbank", "-y"],
    )
    assert result.exit_code == 1
    assert "error: 'massbank' holds spectra" in logged


# --- The Stage A licence gate reported by `status` / `sources` --------------


_SOURCE_DDL = """
CREATE TABLE reference_source (
    reference_source_id INTEGER PRIMARY KEY,
    name TEXT,
    version TEXT,
    license TEXT,
    record_count INTEGER,
    is_active BOOLEAN,
    ingested_at TEXT,
    known_window JSON,
    allow_radicals BOOLEAN,
    polarity TEXT,
    kind TEXT,
    citations JSON,
    applies_to_contexts JSON,
    always_active BOOLEAN
)
"""

_COMPOUND_DDL = """
CREATE TABLE reference_compound (
    reference_compound_id INTEGER PRIMARY KEY,
    reference_source_id INTEGER,
    formula TEXT,
    license TEXT
)
"""

#: (source id, name, version, source licence, active, [record licences]).
#: 'my-list' has records under two licences, which the `custom` adapter allows -
#: the source's own licence is not the whole story, so the gate is reported from
#: the per-record ones. The rows record no kind, as rows from before sources had
#: one do: they are compound sources.
_MIRROR = [
    (1, "pubchem", "2026-01", "public-domain", True, ["public-domain"] * 3),
    (2, "hmdb", "5.0", "hmdb-attribution", True, ["hmdb-attribution"] * 2),
    (3, "my-list", "2026-07", "custom", True, ["custom", "public-domain"]),
    (4, "pubchem", "2025-01", "public-domain", False, ["public-domain"]),
]

#: A spectral library's active load: its row has a kind, and its 40 spectra are
#: in a table of their own, which these tests do not need.
_LIBRARY = (5, "massbank", "2026.03", "massbank-unstated", 40, True)

#: (known_window, allow_radicals, polarity) as a load writes them: a database at
#: the mirror window, the hand-authored list unbounded with its own allowance.
_MIRROR_SCOPE = (
    '{"elements": ["C", "H", "N", "O", "S"], "max_carbon": 40, "max_mass": 700.0}',
    False,
    None,
)
_SCOPES = {
    "my-list": (
        '{"elements": null, "max_carbon": null, "max_mass": null}',
        True,
        "negative",
    )
}


@pytest.fixture
def mirror(tmp_path, monkeypatch):
    """A SQLite stand-in for the reference mirror, wired into `_sync_engine`.

    The library addresses these tables through column-name-only handles, so a
    minimal schema is enough to exercise the real queries `status` runs.
    """
    engine = create_engine(f"sqlite:///{tmp_path / 'reference.db'}")
    compound_id = 0
    with engine.begin() as conn:
        conn.exec_driver_sql(_SOURCE_DDL)
        conn.exec_driver_sql(_COMPOUND_DDL)
        for source_id, name, version, lic, active, records in _MIRROR:
            conn.exec_driver_sql(
                "INSERT INTO reference_source (reference_source_id, name, version, "
                "license, record_count, is_active, ingested_at, known_window, "
                "allow_radicals, polarity) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_id,
                    name,
                    version,
                    lic,
                    len(records),
                    active,
                    "2026-01-01 00:00:00.000000",
                    *_SCOPES.get(name, _MIRROR_SCOPE),
                ),
            )
            for record_license in records:
                compound_id += 1
                conn.exec_driver_sql(
                    "INSERT INTO reference_compound VALUES (?, ?, ?, ?)",
                    (compound_id, source_id, "C10H16O3", record_license),
                )
        conn.exec_driver_sql(
            "INSERT INTO reference_source (reference_source_id, name, version, "
            "license, record_count, is_active, ingested_at, kind) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'spectrum')",
            (*_LIBRARY, "2026-10-27 00:00:00.000000"),
        )
    monkeypatch.setattr(reference_main, "_sync_engine", lambda: engine)
    # Rich wraps to the terminal width, and a wrapped verdict is unreadable in
    # a captured run as well as in a narrow terminal - pin a wide console so
    # these assertions test the content, not the wrapping.
    monkeypatch.setattr(reference_main.console, "width", 200)
    yield engine
    engine.dispose()


@pytest.fixture
def gate(monkeypatch):
    """Set (or clear) the deployment's reference-licence allowlist."""

    def _set(allowed):
        monkeypatch.setattr(runtime.full_config.backend, "reference_licenses", allowed)

    return _set


def _flat(output: str) -> str:
    """Reduce Rich's boxes and padding so assertions read as plain sentences."""
    stripped = "".join(" " if ord(ch) in range(0x2500, 0x2580) else ch for ch in output)
    return " ".join(stripped.split())


def test_the_gate_is_unset_in_the_shipped_config():
    """The default every deployment inherits. An allowlist default would
    silently shrink what peak assignment matches, with nothing in the UI to
    say so - so 'unset' is the property, not an accident of this fixture."""
    assert runtime.full_config.backend.reference_licenses is None


def test_status_says_nothing_is_gated_by_default(mirror, monkeypatch):
    """Unconfigured must report 'everything matched' - and must not pay for
    the per-record roll-up, which is an aggregate over the compound table."""

    def _boom(*args, **kwargs):
        raise AssertionError("no gate configured: nothing to roll up")

    monkeypatch.setattr(reference_main, "_record_licenses", _boom)
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    assert "not configured" in flat
    assert "matches every active source" in flat
    # Rich reads square brackets as markup, so the toml section name has to be
    # escaped - an instruction that lost the '[backend]' is not an instruction.
    assert "[backend] reference_licenses" in flat


def test_status_says_how_each_source_is_matched(mirror, monkeypatch):
    # Wide enough that no cell wraps: the scope is one phrase per row.
    monkeypatch.setattr(reference_main.console, "width", 320)
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    assert "C, H, N, O, S; C <= 40; <= 700 Da; no radicals; both polarities" in flat
    assert "my-list 2026-07 custom 2 yes" in flat
    assert "unbounded; radicals allowed; negative" in flat


def test_status_shows_a_spectral_library_as_spectra(mirror, monkeypatch):
    monkeypatch.setattr(reference_main.console, "width", 320)
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    # Its window columns hold nothing a person should read as a bound.
    assert (
        "massbank 2026.03 massbank-unstated 40 yes 2026-10-27 00:00:00 "
        "spectra; not matched by Stage A" in flat
    )


def test_the_gate_table_leaves_spectral_libraries_out(mirror, gate, monkeypatch):
    """The gate is Stage A's, which reads no spectrum: a library in its table
    would read as 'no records' or as blocked by a gate that never sees it."""

    rolled_up = {}
    real = reference_main._record_licenses

    def _spy(conn, source_ids):
        rolled_up["ids"] = list(source_ids)
        return real(conn, source_ids)

    monkeypatch.setattr(reference_main, "_record_licenses", _spy)
    gate(["public-domain"])
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    gate_table = flat.split("Peak assignment (Stage A) reference matching", 1)[1]
    gate_table = gate_table.split("Reference licence tags", 1)[0]
    assert "massbank" not in gate_table
    assert "pubchem 2026-01 matched" in gate_table
    assert _LIBRARY[0] not in rolled_up["ids"]


def _universe_only_load(engine) -> None:
    """A CompTox list's active load, universe-only, with one record."""
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO reference_source (reference_source_id, name, version, "
            "license, record_count, is_active, ingested_at, known_window, "
            "allow_radicals, polarity, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "'universe')",
            (
                6,
                "comptox-pestactives",
                "2026-12",
                "public-domain",
                1,
                True,
                "2026-12-17 00:00:00.000000",
                '{"elements": null, "max_carbon": null, "max_mass": null}',
                False,
                None,
            ),
        )
        conn.exec_driver_sql(
            "INSERT INTO reference_compound VALUES (?, ?, ?, ?)",
            (99, 6, "C10H16O3", "public-domain"),
        )


def test_status_shows_a_universe_only_load_and_what_the_universe_lacks(
    mirror, gate, monkeypatch
):
    """A universe-only load is matched by nothing: its row says so, the gate
    table (Stage A's) leaves it out, and a line says what the name universe
    still lacks before it evaluates any formula."""
    monkeypatch.setattr(reference_main.console, "width", 320)
    _universe_only_load(mirror)
    rolled_up = {}
    real = reference_main._record_licenses

    def _spy(conn, source_ids):
        rolled_up["ids"] = list(source_ids)
        return real(conn, source_ids)

    monkeypatch.setattr(reference_main, "_record_licenses", _spy)
    gate(["public-domain"])
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    assert (
        "comptox-pestactives 2026-12 public-domain 1 yes 2026-12-17 00:00:00 "
        "name universe only; not matched by Stage A" in flat
    )
    gate_table = flat.split("Peak assignment (Stage A) reference matching", 1)[1]
    gate_table = gate_table.split("Reference licence tags", 1)[0]
    assert "comptox-pestactives" not in gate_table
    assert 6 not in rolled_up["ids"]
    lacks = flat.split("Name universe: lacks ", 1)[1].split(";", 1)[0]
    # The loaded list is not among what it lacks; the other lists are.
    assert "comptox-pestactives" not in lacks
    assert "comptox-epahaps" in lacks and "mcm331" in lacks


def test_status_reports_what_the_gate_blocks(mirror, gate):
    gate(["public-domain"])
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)

    assert "Stage A licence gate: public-domain" in flat
    # A source whose records are all allowed, one where none are, and one the
    # gate splits down the middle.
    assert "pubchem 2026-01 matched" in flat
    assert "hmdb 5.0 NOT matched hmdb-attribution" in flat
    assert "my-list 2026-07 partly matched public-domain custom" in flat


def test_status_reports_only_active_sources_in_the_gate_table(mirror, gate):
    """The inactive 2025 pubchem load is not matched by anything, so listing it
    beside a verdict would suggest the gate is what excluded it."""
    gate(["hmdb-attribution"])
    result = runner.invoke(reference_app, ["status"])
    flat = _flat(result.output)
    assert "Peak assignment (Stage A) reference matching" in flat
    # The active load is judged...
    assert "pubchem 2026-01 NOT matched" in flat
    # ...and the superseded one appears only in the sources table above, which
    # still lists every load.
    assert flat.count("pubchem 2025-01") == 1


def test_sources_flags_an_adapter_the_gate_excludes(gate, monkeypatch):
    monkeypatch.setattr(reference_main.console, "width", 200)
    gate(["public-domain"])
    result = runner.invoke(reference_app, ["sources"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    assert (
        "hmdb (license: hmdb-attribution; window: C, H, N, O, S; C <= 40; <= 700 Da) "
        "(outside this deployment" in flat
    )
    assert (
        "pubchem (license: public-domain; window: C, H, N, O, S; C <= 40; <= 700 Da) (outside"
        not in flat
    )


def test_sources_names_the_window_each_source_loads_at(monkeypatch):
    # A database loads at the mirror window and a list someone authored loads
    # unbounded; an operator reads which before a load writes it.
    monkeypatch.setattr(reference_main.console, "width", 200)
    result = runner.invoke(reference_app, ["sources"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    mirror = "window: C, H, N, O, S; C <= 40; <= 700 Da"
    for name in (
        "pubchem",
        "comptox",
        "chebi",
        "hmdb",
        "lipidmaps",
        "coconut",
        "norman",
    ):
        assert f"{name} (license: " in flat
        assert (
            f"{name} (license: {reference_sources.get_adapter(name).license}; {mirror})"
            in flat
        )
    assert "custom (license: custom; window: unbounded)" in flat
    assert "peaklist (license: custom; window: unbounded)" in flat


def test_sources_lists_the_spectral_libraries_apart(gate, monkeypatch):
    monkeypatch.setattr(reference_main.console, "width", 200)
    # A gate that leaves out every library default is no verdict on them.
    gate(["public-domain"])
    result = runner.invoke(reference_app, ["sources"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    compounds, libraries = flat.split("MS/MS spectral libraries", 1)
    assert "not matched by Stage A" in libraries
    # A record that states no licence is not assumed open: its terms are unknown.
    for name in ("gnps", "massbank", "mona"):
        assert (
            f"{name} (license: per record; {name}-unstated where a record states "
            "none)" in libraries
        )
        assert f"{name} (license" not in compounds
    assert "(outside this deployment" not in libraries


def test_sources_lists_the_universe_only_sources_apart(monkeypatch):
    monkeypatch.setattr(reference_main.console, "width", 200)
    result = runner.invoke(reference_app, ["sources"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    compounds, rest = flat.split("Name universe only", 1)
    universe, _libraries = rest.split("MS/MS spectral libraries", 1)
    assert "never matched, listed or targeted" in universe
    assert (
        "comptox-pestactives (license: public-domain; formulas from 'comptox' "
        "by DTXSID)" in universe
    )
    assert "cpdat (license: CC0; formulas from 'comptox' by DTXSID)" in universe
    assert "peaky-registry (license: Apache-2.0)" in universe
    assert "monoterpene-hom-kang2024 (license: CC-BY-4.0)" in universe
    assert "comptox-pestactives" not in compounds
    assert "comptox (license: public-domain" in compounds


def test_sources_flags_nothing_when_no_gate_is_configured(monkeypatch):
    monkeypatch.setattr(reference_main.console, "width", 200)
    result = runner.invoke(reference_app, ["sources"])
    assert result.exit_code == 0, result.output
    assert "(outside this deployment" not in _flat(result.output)


def test_status_names_every_licence_tag_when_ungated(mirror, monkeypatch):
    """The vocabulary is what an operator needs *before* writing an allowlist,
    and only three of the seven tags are loaded on this mirror - so it has to come
    from the adapter registry, not from whatever happens to be ingested."""

    def _boom(*args, **kwargs):
        raise AssertionError("no gate configured: nothing to roll up")

    monkeypatch.setattr(reference_main, "_record_licenses", _boom)
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    assert "Reference licence tags" in flat
    assert "Apache-2.0 peaky-registry matched" in flat
    assert "CC-BY-4.0 chebi, lipidmaps, monoterpene-hom-kang2024 matched" in flat
    assert "CC0 coconut, cpdat matched" in flat
    assert "custom custom, peaklist matched" in flat
    assert "hmdb-attribution hmdb matched" in flat
    assert "open norman matched" in flat
    # The 28 CompTox lists share their tag, and one entry names them.
    assert "public-domain comptox, comptox-<list>, pubchem matched" in flat


def test_status_names_the_tags_a_gate_leaves_out(mirror, gate):
    """The allowlist that reads as obviously safe - the three most permissive
    tags - also declines NORMAN and every hand-authored row carrying no licence
    of its own. Naming those is the point of the table: the gate is an exact
    string match, and a record it drops leaves no trace in a result."""
    gate(["public-domain", "CC0", "CC-BY-4.0"])
    result = runner.invoke(reference_app, ["status"])
    assert result.exit_code == 0, result.output
    flat = _flat(result.output)
    assert "public-domain comptox, comptox-<list>, pubchem matched" in flat
    assert "open norman NOT matched" in flat
    assert "hmdb-attribution hmdb NOT matched" in flat
    assert "custom custom, peaklist NOT matched" in flat


# The copy-paste allowlist example, in every place that carries one. Written as
# an assignment everywhere, so one marker finds it and so that what an operator
# pastes carries the key name too.
_EXAMPLE = 'reference_licenses = ["'
# Any written-out list of quoted tags: the example above, and the narrower
# counter-example docs/maintaining.md argues against.
_TAG_LIST = re.compile(r'\[\s*"')

_ROOT = Path(__file__).parents[3]
# Both toml copies wrap their enumeration, in the EXAMPLES block, in the same
# two phrases.
_TOML_BOUNDS = ("all seven are", ". Delete a tag")

# Every hand-written place that has to name the whole vocabulary, as
# label -> (file, the markers its enumeration sits between).
#
# The bounds pick out the enumeration itself rather than the section around it,
# and that matters twice over. The copy-paste example spells out five of the
# seven tags, so a region reaching it is satisfied by the example alone and
# cannot see the enumeration lose a tag - the example is checked separately,
# against the registry. And docs/maintaining.md says `custom` four more times
# in the prose around its table, enough to stand in for a deleted row.
#
# Off this test's own location, not the installed package's: the repo root
# copies only exist in a monorepo checkout. Both toml copies are here because
# they ship separately and have to say the same thing - the repo root one and
# the copy `mascope init` writes.
_PLACES: dict[str, tuple[Path, str, str]] = {
    "base.mascope.toml": (_ROOT / "base.mascope.toml", *_TOML_BOUNDS),
    "tooling/cli/.../data/base.mascope.toml": (
        Path(reference_main.__file__).parents[2] / "data" / "base.mascope.toml",
        *_TOML_BOUNDS,
    ),
    "docs/maintaining.md": (
        _ROOT / "docs" / "maintaining.md",
        "| Licence tag | Default for | Note |",
        "\n\n",
    ),
    "libraries/runtime/.../config.py field comment": (
        _ROOT / "libraries" / "runtime" / "src" / "mascope_runtime" / "config.py",
        "a result to say why.",
        "). Write the allowlist",
    ),
}

# The labels a vocabulary failure can name, spelled out so that a place dropped
# from _PLACES cannot quietly stop being checked.
_DOCUMENTED_PLACES = [
    "base.mascope.toml",
    "docs/maintaining.md",
    "libraries/runtime/.../config.py field comment",
    "tooling/cli/.../data/base.mascope.toml",
]


class _UnlistedAdapter:
    """A source registered without its tag being documented anywhere.

    Adding a source is a one-line registration in ``mascope_reference.sources``
    and nothing else in the pipeline changes - which is why the hand-written
    vocabulary can rot behind it unnoticed.
    """

    name = "fake-source"
    license = "unlisted-licence"


def _documented_regions() -> dict[str, str]:
    """Label -> the hand-written enumeration that has to name every tag."""
    regions = {}
    for label, (path, start, end) in _PLACES.items():
        text = path.read_text(encoding="utf-8")
        assert start in text, f"{label} no longer contains {start!r}"
        body = text.split(start, 1)[1]
        assert end in body, f"{label} no longer contains {end!r} after {start!r}"
        region = body.split(end, 1)[0]
        assert not _TAG_LIST.search(region), (
            f"the {label} region now reaches a written-out tag list. Narrow it "
            "back to the enumeration: a region holding the copy-paste example "
            "passes on the example's tags and stops guarding anything."
        )
        regions[label] = region
    return regions


def _tags_undocumented(tags: list[str]) -> dict[str, list[str]]:
    """Which of ``tags`` each place fails to name in its enumeration.

    :param tags: Licence tags every place is expected to enumerate.
    :return: Label -> the tags missing from it; places naming them all are
        omitted.
    """
    missing = {}
    for label, region in _documented_regions().items():
        absent = [tag for tag in tags if tag not in region]
        if absent:
            missing[label] = absent
    return missing


def test_the_documented_tag_vocabulary_covers_every_adapter():
    """Four places list the tags by hand, so they can go stale the moment an
    adapter is added - the exact silent-shrink this section exists to prevent,
    one release later. This fails the suite instead.
    """
    tags = list(reference_main._registered_licenses())
    missing = _tags_undocumented(tags)
    assert not missing, (
        f"licence tags missing from the hand-written vocabulary: {missing}. "
        "Enumerate each one where its place lists them: the 'All seven' sentence "
        "in both base.mascope.toml copies, the tag table in "
        "docs/maintaining.md, and the reference_licenses field comment in "
        "config.py. Adding it to a copy-paste example does not count."
    )


def test_the_vocabulary_guard_fails_on_an_undocumented_adapter(monkeypatch):
    """The guard's own coverage, since what it reads is prose rather than code
    it runs: a source registered with a tag nothing documents has to fail it,
    in every one of the four places, or the guard is decoration.
    """
    monkeypatch.setitem(
        reference_sources._ADAPTERS, _UnlistedAdapter.name, _UnlistedAdapter()
    )
    tags = list(reference_main._registered_licenses())
    assert _UnlistedAdapter.license in tags

    missing = _tags_undocumented(tags)
    assert sorted(missing) == _DOCUMENTED_PLACES, missing
    for label, absent in missing.items():
        assert absent == [_UnlistedAdapter.license], label


def test_the_allowlist_example_names_every_tag_it_does_not_decline():
    """The example is a written-out list, so it freezes the vocabulary the same
    way an operator's own list does - and it is the list they paste. A source
    added later brings a tag the example does not name, and pasting it drops
    that source silently. It declines one tag on purpose; it has to name every
    other, and the four copies of it have to agree.
    """
    tags = set(reference_main._registered_licenses())
    examples = {}

    for label, (path, _start, _end) in _PLACES.items():
        lines = [
            line
            for line in path.read_text(encoding="utf-8").splitlines()
            if _EXAMPLE in line
        ]
        assert len(lines) == 1, f"expected one allowlist example in {label}: {lines}"
        listed = re.findall(r'"([^"]+)"', lines[0])
        examples[label] = listed

        unknown = sorted(set(listed) - tags)
        assert not unknown, f"{label} example names tags no adapter carries: {unknown}"
        declined = sorted(tags - set(listed))
        assert len(declined) == 1, (
            f"the {label} example leaves out {declined}; it is meant to decline "
            "exactly one tag and name every other. A source added since? Add "
            "its tag - an operator who pastes this drops that source silently."
        )

    agreed = {tuple(listed) for listed in examples.values()}
    assert len(agreed) == 1, f"the allowlist example has drifted apart: {examples}"
