"""The level space and each reading's competitors in it, recorded as facts.

Peaky's level rules count a reading's competitors in a space of their own
(its contract at ``v0.11.0b1``, §5.2): every ion of the run's level space
inside the calibrated window, the engine's own alternatives, and the isotope
lines of other committed readings; one ion met as several readings is one
competitor. The space and its rules are ``mascope_tools.composition.
level_space``'s. This records what they find on a run, with no verdict on the
level (``docs/dev/assignment_levels.md``, "The fact map", step 1). The
identification level reads it (``level_inputs``); it moves no row or tier.

- **The file's families** (:func:`sample_level_space`, the run's record under
  ``row_terms.LEVEL_SPACE_KEY``): the families the sample's committed readings
  open, each with its evidence: the readings that count as *Assigned*
  (decision MAS-1710, 1C: evidence at or above ``level_space.
  ASSIGNED_EVIDENCE`` and no 5b setter of :func:`setters_of` naming them),
  the readings whose own diagnostic line the sample committed, and for
  fluorine its CF2 chain. As a one-file source, the space it levels its own
  rows in: every family it holds evidence for, and the shadow where it
  differs.
- **Each committed monoisotopic row's competitors** (:data:`peak_facts.
  COMPETITORS`), where its sample calibrated alone, inside mu +- 3 sigma of
  its own window (``calibrated_window``), at its peak's m/z, over the
  reagent profile's channels and its own: ``competitors``, each ion with its
  readings and sources (``window``, a probe of the space; ``alternative``,
  the engine's tied rival, or an untied one inside the window; ``isotope_line``,
  a line of another committed reading predicted at half the peak's height or
  more, or the engine's reading of the peak as another ion's line);
  ``not_counted``, the ions only the shadow space proposes; ``kept_out``,
  those only the context's windows keep out, each with the windows it fails;
  and the space the row was levelled in: the level space; the shadow, also
  where only another channel reads its ion there; or the space widened to
  admit it (what was raised, the window kinds admitted).
- **A row's own-line opening** (:data:`peak_facts.OWN_LINE_OPEN`,
  :func:`own_line_open`): on a urea or charge-transfer Orbitrap run, a
  chlorine or bromine reading the space refuses, asked whether its own in-band
  37Cl or 81Br line opens the element for it alone, by the count rule and the
  anchor-shift guard of the contract's §7.0. A batch peak is asked the same of
  its lines over the batch's files (:func:`pooled_own_line_open`), where its
  level is read.
- **A batch peak's competitors** (:func:`batch_level_spaces`,
  :func:`batch_peak_competitors`), recorded by the batch's level stage beside
  its window (``batch_window``): per ionization mode of the batch, the
  families from that mode's samples' records (a sample with none still one of
  its files), with every curated formula their runs read, and per batch peak
  every ion of its own mode's space through that mode's profile channels and
  the peak's own, at its pooled m/z in its mode's run window and at each
  member's in that member's window, the union, with the alternatives, curated ions and
  isotope lines its members' rows recorded.
"""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from mascope_backend.api.new.peak_assignments.calibrated_window import K_SIGMA
from mascope_backend.api.new.peak_assignments.fluorine_facts import CF2_LADDER
from mascope_backend.api.new.peak_assignments.line_reading import LINE_FOUND
from mascope_backend.api.new.peak_assignments.mass_gate import (
    BELOW_ASSIGNABILITY_Z,
    peak_mz,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    COMPETITORS,
    OWN_LINE_OPEN,
    PEAK_FACTS,
    PREDICTED_ENVELOPE,
    fact_of,
    provenance_of,
)
from mascope_backend.api.new.peak_assignments.rival_set import ties_by_fit
from mascope_backend.api.new.peak_assignments.rival_tests import shortlist
from mascope_backend.api.new.peak_assignments.row_sources import named_by_a_list
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
)
from mascope_tools.composition.decompositions import profile_channels
from mascope_tools.composition.formula_shape import PLAUSIBILITY_FLOOR, exempt
from mascope_tools.composition.heuristic_filter import (
    formula_plausibility,
    oxygen_free_cluster,
)
from mascope_tools.composition.implausibility import (
    CARBON_FREE,
    OXYGEN_LATTICE,
    implausible_signatures,
)
from mascope_tools.composition.level_space import (
    DIAGNOSTIC_LINES,
    FAMILIES,
    IN,
    WINDOWS,
    CuratedIons,
    LevelSpace,
    Probe,
    Reading,
    boxes_of,
    build_spaces,
    carried,
    channel_adds,
    counts_of,
    file_families,
    level_families,
    line_isotopes,
    probe_many,
)
from mascope_tools.composition.profiles import get_chemistry_context
from mascope_tools.composition.utils import formula_identity, ion_identity


#: The 5b setters the level asks of a reading (decision MAS-1710, 3A without
#: ``odd_electron``), by the names a record gives them.
SETTER_PLAUSIBILITY = "plausibility_floor"
SETTER_OXYGEN_LATTICE = OXYGEN_LATTICE
SETTER_CARBON_FREE = CARBON_FREE
SETTER_OXYGEN_FREE_CLUSTER = "oxygen_free_cluster"
SETTER_OFF_CALIBRATION = "off_calibration"
SETTER_REFUTED_LADDER = "refuted_cf2_ladder"

#: A line of another committed reading is a competitor where it predicts at
#: least this share of the peak's observed height (the contract's 1/2).
ISOTOPE_LINE_SHARE = 0.5

#: A competitor's source.
SOURCE_WINDOW = "window"
SOURCE_ALTERNATIVE = "alternative"
SOURCE_CURATED = "curated"
SOURCE_ISOTOPE_LINE = "isotope_line"

#: The sources a batch peak takes from its members' rows: what a probe of the
#: batch's box cannot find.
JOINING = (SOURCE_ALTERNATIVE, SOURCE_CURATED, SOURCE_ISOTOPE_LINE)

#: Why a listed ion is not counted: only the shadow space proposes it, or the
#: engine's alternative is outside both spaces.
NOT_OPEN = "family_not_open"
OUTSIDE_SPACE = "outside_space"

#: The space a row was levelled in.
SPACE_LEVEL = "level"
SPACE_SHADOW = "shadow"
SPACE_WIDENED = "widened"

#: How many entries a record lists of each kind; the totals count them all.
LISTED = 25

#: The runs the own-line opening asks (the contract's urea and EasyIC runs):
#: the reagent profiles, on an Orbitrap.
OWN_LINE_PROFILES = frozenset({"UR", "EASYIC_POS"})
OWN_LINE_INSTRUMENTS = frozenset({"orbi"})

#: Each element the own-line opening may open, its own line, the ceiling of
#: its gated family, and the level option that opens it.
OWN_LINE: dict[str, tuple[str, int, str]] = {
    "Cl": ("37Cl", 3, "own_line_open"),
    "Br": ("81Br", 2, "br_own_line_open"),
}

#: An own line is in band between these multiples of its predicted height
#: (the contract's §5.3).
IN_BAND = (0.5, 2.0)

#: A reading committed this far from its ion's monoisotopic m/z has its own
#: lines read off a shifted anchor, and opens nothing (§7.0).
ANCHOR_SHIFT_MIN_DA = 0.3

#: The key a batch peak's window record keeps its competitors under
#: (``batch_window``): the record names the reading they were read for, and
#: stands while the consensus names it.
BATCH_COMPETITORS = "competitors"


# --- The readings and their families ---------------------------------------------


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None


def mass_z(row: dict) -> float | None:
    """A row's mass z at the run's centre, as the mass gate wrote it."""
    provenance = row.get("provenance") or {}
    gate = provenance.get("mass_gate") or {}
    z = gate.get("mass_z") if isinstance(gate, dict) else None
    return _number(z if z is not None else provenance.get("mass_z"))


def setters_of(
    row: dict, notation: str | None, *, nox_skeleton: bool = False
) -> tuple[str, ...]:
    """The 5b setters that name a committed reading (decision MAS-1710, 3A).

    Asked by the level, not read off the tier's reasons: the plausibility
    floor; the oxygen lattice and a carbon-free formula off the allowlist,
    which a list-named reading is spared as ``formula_shape.exempt`` spares
    it; an oxygen-free neutral on an oxygen-bound anion, an ion rule no list
    spares; the mass gate's z past ``mass_gate.BELOW_ASSIGNABILITY_Z``; and
    a CF2 ladder its own lines refute (MAS-1708's ``fluorine_facts.
    CF2_LADDER``, recorded by the tiering pass before the level stage), a
    test of the spectrum no list spares either.
    """
    formula = str(row.get("assigned_formula") or "")
    provenance = row.get("provenance") or {}
    list_named = named_by_a_list(row)
    found: list[str] = []
    plausibility = _number(provenance.get("plausibility"))
    if plausibility is None:
        plausibility = float(formula_plausibility(formula))
    if plausibility < PLAUSIBILITY_FLOOR:
        found.append(SETTER_PLAUSIBILITY)
    for signature in implausible_signatures(formula, nox_skeleton):
        if signature in (OXYGEN_LATTICE, CARBON_FREE) and not exempt(
            signature, list_named=list_named
        ):
            found.append(signature)
    if oxygen_free_cluster(formula, notation) and not exempt(
        SETTER_OXYGEN_FREE_CLUSTER, list_named=list_named
    ):
        found.append(SETTER_OXYGEN_FREE_CLUSTER)
    z = mass_z(row)
    if z is not None and abs(z) > BELOW_ASSIGNABILITY_Z:
        found.append(SETTER_OFF_CALIBRATION)
    ladder, _ = fact_of(row, CF2_LADDER)
    if isinstance(ladder, dict) and ladder.get("refuted_by"):
        found.append(SETTER_REFUTED_LADDER)
    return tuple(found)


def _committed_m0(rows: Iterable[dict]) -> list[dict]:
    return [
        row
        for row in rows
        if row.get("role") == ROLE_M0 and row.get("assigned_formula")
    ]


def own_isotopes(rows: Iterable[dict]) -> dict[str, set[str]]:
    """The heavy isotopes each committed row's isotope lines name, by the
    row's id: the file's own lines of the reading."""
    found: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row.get("role") != ROLE_ISO_CHILD or not row.get("assigned_formula"):
            continue
        owner = row.get("owner_peak_assignment_id")
        if owner:
            found[str(owner)] |= line_isotopes(row.get("isotope_label"))
    return found


def readings_of(
    rows: Sequence[dict],
    notation_by_id: Mapping[str, str],
    *,
    nox_skeleton: bool = False,
) -> list[Reading]:
    """A sample's committed monoisotopic readings, as the family evidence
    reads them (``level_space.Reading``)."""
    lines = own_isotopes(rows)
    out = []
    for row in _committed_m0(rows):
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        row_id = str(row.get("peak_assignment_id") or "") or None
        out.append(
            Reading(
                formula=str(row["assigned_formula"]),
                channel=notation,
                evidence=_number((row.get("provenance") or {}).get("evidence")),
                setters=setters_of(row, notation, nox_skeleton=nox_skeleton),
                lines=frozenset(lines.get(row_id or "", ())),
                row=row_id,
            )
        )
    return out


def reagent_family(profile: Any) -> str | None:
    """The reagent's own halogen family: a bromide or chloride reagent's."""
    formula = getattr(profile, "reagent_formula", None)
    return formula if formula in ("Br", "Cl") else None


def _positive(profile: Any) -> bool:
    return getattr(profile, "polarity", "") == "+"


# --- A row's competitors -------------------------------------------------------------


def _reading(formula: Any, mechanism: Any) -> dict:
    return {"formula": formula, "mechanism": mechanism}


class _Book:
    """A row's competitors as they are found, one entry per ion (the alias
    rule), in the lists the record keeps them in."""

    def __init__(self, own: tuple[str, str] | None):
        self.own = own
        self.entries: dict[Any, dict] = {}

    def add(
        self,
        key: Any,
        kind: str,
        source: str,
        *,
        reading: dict | None = None,
        ppm: float | None = None,
        **extra: Any,
    ) -> None:
        if key is None or key == self.own:
            return
        entry = self.entries.get(key)
        if entry is None:
            entry = self.entries[key] = {"kind": kind, "sources": [], "readings": []}
        elif _RANK[kind] < _RANK[entry["kind"]]:
            # A counted reading of the ion counts it, and why a reading that
            # did not count was left out no longer says why the ion is.
            entry["kind"] = kind
            for name in _KIND_FIELDS:
                entry.pop(name, None)
        if source not in entry["sources"]:
            entry["sources"].append(source)
        if reading is not None and reading not in entry["readings"]:
            entry["readings"].append(reading)
        if ppm is not None and (
            entry.get("ppm") is None or abs(ppm) < abs(entry["ppm"])
        ):
            entry["ppm"] = round(float(ppm), 4)
        for name, value in extra.items():
            if name in _KIND_FIELDS and kind != entry["kind"]:
                continue  # a reading that ranks lower says nothing of the ion
            entry.setdefault(name, value)

    def joins(self) -> list[dict]:
        """The entries a probe of a box cannot find, which a batch peak takes
        from its members: alternatives, curated ions, isotope lines."""
        out = []
        for key, entry in self.entries.items():
            sources = [s for s in entry["sources"] if s in JOINING]
            if sources and entry["readings"]:
                item = {"ion": _ion_text(key), "reading": entry["readings"][0]}
                item["sources"] = sources
                if entry.get("ppm") is not None:
                    item["ppm"] = entry["ppm"]
                out.append(item)
        out.sort(key=lambda item: (abs(item.get("ppm") or 0.0), str(item["ion"])))
        return out[:LISTED]

    def record(self) -> dict:
        lists: dict[str, list[dict]] = {
            "competitors": [],
            "not_counted": [],
            "kept_out": [],
        }
        for key, entry in self.entries.items():
            item = {
                "ion": _ion_text(key),
                **{k: v for k, v in entry.items() if k != "kind"},
            }
            lists[entry["kind"]].append(item)
        out: dict[str, Any] = {}
        for name, items in lists.items():
            items.sort(key=lambda item: (abs(item.get("ppm") or 0.0), str(item["ion"])))
            out[name] = items[:LISTED]
            out[f"{name}_total"] = len(items)
        return out


#: The lists' order of precedence where one ion is met several ways.
_RANK = {"competitors": 0, "not_counted": 1, "kept_out": 2}

#: What an entry says of its list alone: why it is not counted, the windows
#: that keep it out. An entry keeps them only from a reading of its own list.
_KIND_FIELDS = ("why", "outside")


def _ion_text(key: Any) -> str:
    """How a record names a competitor's key: its ion; a neutral where no ion
    was named; a line of another reading."""
    if isinstance(key, tuple) and key and key[0] == "line":
        return f"{key[2]} line of {key[1]}"
    if isinstance(key, tuple) and key and key[0] in ("formula", "text"):
        return str(key[1])
    if isinstance(key, tuple) and len(key) == 2:
        return f"{key[0]}{key[1]}"
    return str(key)


def _classify(
    book: _Book,
    found: Probe,
    space: LevelSpace,
    shadow: LevelSpace | None,
    source: str,
    **extra: Any,
) -> None:
    """File one ion in the row's book by the row's space: counted where the
    space admits it, kept out where only the windows refuse it, not counted
    where only the shadow (``shadow``) proposes it; an engine alternative
    outside both is listed not counted, a probe's is not listed."""
    status, detail = space.verdict(found.counts, found.formula)
    key = found.key or ("formula", formula_identity(found.formula))
    said = {
        "reading": _reading(found.formula, found.mechanism or None),
        "ppm": found.ppm,
        **extra,
    }
    if status == IN:
        book.add(key, "competitors", source, **said)
    elif status == WINDOWS:
        book.add(key, "kept_out", source, outside=detail, **said)
    elif shadow is not None and shadow.admits(found.counts, found.formula):
        book.add(key, "not_counted", source, why=NOT_OPEN, **said)
    elif source == SOURCE_ALTERNATIVE:
        book.add(key, "not_counted", source, why=OUTSIDE_SPACE, **said)


def space_of_row(
    counts: Mapping[str, int] | None,
    formula: str | None,
    level: LevelSpace,
    shadow: LevelSpace | None,
    *,
    ion: str | None = None,
    channels: Iterable[str] = (),
) -> tuple[str, LevelSpace, dict | None]:
    """The space a committed reading is levelled in: the level space where it
    admits the reading; else the shadow where that does, or where one of the
    profile's ``channels`` reads a plausible neutral off its ``ion``
    (``LevelSpace.reaches``); else the space widened to admit its class
    (``LevelSpace.widened``); the last two from the level space where there is
    no shadow. A curated formula passes every space, so it is judged by its
    heteroatoms: one no level profile carries together and a shadow profile
    does is levelled in the shadow. A radical is asked as a molecule is: its
    odd electron puts it out of no space (``LevelSpace.verdict``)."""
    if counts is None:
        return SPACE_LEVEL, level, None
    if level.admits(counts, formula, committed=True):
        heteroatoms = carried(counts)
        if (
            shadow is None
            or not heteroatoms
            or _carries(level, heteroatoms)
            or not _carries(shadow, heteroatoms)
        ):
            return SPACE_LEVEL, level, None
        return SPACE_SHADOW, shadow, None
    if shadow is not None and shadow.admits(counts, formula, committed=True):
        return SPACE_SHADOW, shadow, None
    name, base = (SPACE_LEVEL, level) if shadow is None else (SPACE_SHADOW, shadow)
    if base.reaches(ion, channels):
        return name, base, None
    widened = base.widened(counts, formula)
    if widened is None:
        return SPACE_LEVEL, level, {"admitted": False}
    space, record = widened
    return SPACE_WIDENED, space, {"from": name, **record}


def _carries(space: LevelSpace, elements: Sequence[str]) -> bool:
    return any(
        all(profile.get(element, (0, 0))[1] > 0 for element in elements)
        for profile in space.profiles
    )


def unconfirmed_heteroatoms(
    counts: Mapping[str, int], isotopes: set[str], channel: str | None
) -> list[str]:
    """The heteroatoms a committed neutral carries that none of its own lines
    confirms: a line of an element its channel adds is the channel's. Fluorine,
    phosphorus and iodine have no line and are never confirmed. For such a
    reading the ions only the shadow proposes count (§5.2)."""
    adds = channel_adds(channel)
    return [
        element
        for element in carried(counts)
        if adds.get(element, 0) > 0
        or not set(DIAGNOSTIC_LINES.get(element, ())) & isotopes
    ]


def isotope_line_owners(
    rows: Sequence[dict],
) -> dict[str, list[tuple[dict, str, float]]]:
    """The committed readings' found lines, by the peak each sits on: the
    reading, the line, and the height it predicts there."""
    found: dict[str, list[tuple[dict, str, float]]] = defaultdict(list)
    for row in _committed_m0(rows):
        envelope = (row.get("provenance") or {}).get(PREDICTED_ENVELOPE) or {}
        intensity = _number(row.get("sample_peak_intensity")) or 0.0
        for line in envelope.get("lines") or []:
            if line.get("state") != LINE_FOUND or not line.get("peak_id"):
                continue
            share = _number(line.get("predicted_share")) or 0.0
            found[str(line["peak_id"])].append(
                (row, str(line.get("line")), share * intensity)
            )
    return found


def _alternatives(
    row: dict, low: float, high: float
) -> tuple[list[tuple[Any, dict, float | None, str]], bool]:
    """The engine's alternatives the competitors take in: a tied one always,
    an untied one inside the window; a reading of another ion's line as an
    isotope-line competitor. False where the row's shortlist was not
    measured."""
    rivals, _unlisted = shortlist(row)
    if rivals is None:
        return [], False
    out = []
    for rival in rivals:
        tied = (
            rival.fit is not None
            and rival.against is not None
            and ties_by_fit(rival.fit, rival.against)
        )
        ppm = _number(rival.mz_error_ppm)
        inside = ppm is not None and low <= ppm <= high
        if not (tied or inside):
            continue
        source = SOURCE_ALTERNATIVE if rival.monoisotopic else SOURCE_ISOTOPE_LINE
        out.append((rival, {"tied": tied}, ppm, source))
    return out, True


def row_competitors(
    row: dict,
    probes: Sequence[Probe],
    *,
    window: tuple[float, float],
    level: LevelSpace,
    shadow: LevelSpace | None,
    space: tuple[str, LevelSpace, dict | None],
    isotopes: set[str],
    channel: str | None,
    lines_here: Sequence[tuple[dict, str, float]] = (),
    censored: bool = False,
) -> dict:
    """One committed row's competitors (the module's docstring).

    :param row: The row.
    :param probes: Every ion the probe found in its window.
    :param window: The window, its low and high error in ppm.
    :param level: The level space.
    :param shadow: The shadow, where it differs.
    :param space: The row's space (:func:`space_of_row`).
    :param isotopes: The isotopes the row's own lines name.
    :param channel: The row's channel.
    :param lines_here: The committed readings' lines on the row's peak
        (:func:`isotope_line_owners`).
    :param censored: Whether the probe was a lower bound.
    """
    name, row_space, widened = space
    book = _Book(ion_identity(row.get("ion_formula")))
    # The shadow lists apart what only it proposes, for a row the level
    # space admits; a row levelled in the shadow or a widened space counts
    # what its space admits.
    apart = shadow if name == SPACE_LEVEL else None
    for found in probes:
        source = SOURCE_CURATED if _is_curated(found, level) else SOURCE_WINDOW
        _classify(book, found, row_space, apart, source)
    alternatives, measured = _alternatives(row, *window)
    for rival, extra, ppm, source in alternatives:
        key = ion_identity(rival.ion_formula) or ("formula", rival.formula)
        reading = _reading(rival.formula, None)
        if source == SOURCE_ISOTOPE_LINE:
            book.add(key, "competitors", source, reading=reading, ppm=ppm, **extra)
            continue
        counts = counts_of(rival.formula)
        if counts is None:
            continue
        alternative = Probe(
            rival.formula, "", str(rival.ion_formula or ""), ppm or 0.0, counts
        )
        _classify(book, alternative, row_space, apart, source, **extra)
    height = _number(row.get("sample_peak_intensity")) or 0.0
    for owner, label, predicted in lines_here:
        if owner is row or height <= 0 or predicted < ISOTOPE_LINE_SHARE * height:
            continue
        owner_ion = str(owner.get("ion_formula") or owner.get("assigned_formula"))
        book.add(
            ("line", owner_ion, label),
            "competitors",
            SOURCE_ISOTOPE_LINE,
            reading=_reading(owner.get("assigned_formula"), None),
            predicted_share_of_peak=round(predicted / height, 3),
        )
    record: dict[str, Any] = {
        "window": {"low_ppm": round(window[0], 4), "high_ppm": round(window[1], 4)},
        "space": name,
        **book.record(),
        "alternatives_measured": measured,
    }
    if widened is not None:
        record["widened"] = widened
    joins = book.joins()
    if joins:
        record["joins"] = joins
    counts = counts_of(row.get("assigned_formula"))
    unconfirmed = unconfirmed_heteroatoms(counts or {}, isotopes, channel)
    if unconfirmed:
        record["unconfirmed"] = unconfirmed
    if censored:
        record["censored"] = True
    record["detail"] = _detail(record)
    return record


def _is_curated(found: Probe, level: LevelSpace) -> bool:
    return formula_identity(found.formula) in level.curated


def _detail(record: dict) -> str:
    counted = record["competitors_total"]
    said = (
        "no other ion of the level space"
        if not counted
        else f"{counted} other ion{'s' if counted != 1 else ''} of the level space"
    )
    said += " in the calibrated window"
    extra = []
    if record["not_counted_total"]:
        extra.append(f"{record['not_counted_total']} not counted")
    if record["kept_out_total"]:
        extra.append(f"{record['kept_out_total']} kept out by the context's windows")
    if record["space"] != SPACE_LEVEL:
        extra.append(f"levelled in the {record['space']} space")
    return said + (f" ({'; '.join(extra)})" if extra else "")


# --- A row's own-line opening -----------------------------------------------------------


def _band(line: dict | None) -> str | None:
    """Where an asked line stands: ``in`` band, ``out`` of it (absent, or
    found off its predicted height), ``untestable``; None where not asked."""
    if not isinstance(line, dict):
        return None
    state = line.get("state")
    if state == LINE_FOUND:
        error = _number(line.get("abundance_error"))
        if error is None:
            observed = _number(line.get("observed_share"))
            predicted = _number(line.get("predicted_share"))
            if observed is None or not predicted:
                return "in"
            ratio = observed / predicted
        else:
            ratio = 1.0 + error
        return "in" if IN_BAND[0] <= ratio <= IN_BAND[1] else "out"
    if state == "absent":
        return "out"
    return "untestable"


def _own_line_need(row: dict, space: LevelSpace) -> dict[str, int]:
    """The chlorine and bromine a reading carries past its space's caps; none
    where the space admits it as it is, as it does a listed formula."""
    formula = row.get("assigned_formula")
    counts = counts_of(formula) or {}
    if space.admits(counts, formula, committed=True):
        return {}
    caps: dict[str, int] = {}
    for ranges in space.profiles:
        for element, (_low, high) in ranges.items():
            caps[element] = max(caps.get(element, 0), high)
    return {
        element: counts[element]
        for element in OWN_LINE
        if counts.get(element, 0) > caps.get(element, 0)
    }


def _own_line_gate(
    row: dict, need: Mapping[str, int], channel: str | None, record: dict
) -> str | None:
    """Why a reading's own line cannot open its halogen before any line is
    read: a count past the gated family's ceiling, an element its channel
    supplies, or a peak off its ion's monoisotopic line; None where none."""
    adds = channel_adds(channel)
    for element, count in need.items():
        ceiling = OWN_LINE[element][1]
        if count > ceiling:
            return f"{element}{count} over the gated family's ceiling ({element}<={ceiling})"
        if adds.get(element, 0) > 0:
            return f"{element}: the adduct supplies it"
    mz, error = peak_mz(row), _number(row.get("mz_error_ppm"))
    if mz is not None and error is not None:
        shift = mz - mz / (1.0 + error * 1e-6)
        record["anchor_shift_da"] = round(shift, 6)
        if abs(shift) >= ANCHOR_SHIFT_MIN_DA:
            return (
                f"committed peak is not the mono line ({shift:+.2f} Da from it; "
                "its own lines are read off the shifted anchor)"
            )
    return None


def _own_lines(
    band_of: Callable[[str], str | None], need: Mapping[str, int]
) -> tuple[dict[str, dict], str | None]:
    """Each element's own line in band and the count its lines verify, by the
    count rule; or why the lines keep it shut.

    :param band_of: Where a line stands, by its name (:func:`_band`)."""
    verified: dict[str, dict] = {}
    for element, count in need.items():
        own = OWN_LINE[element][0]
        band = band_of(own)
        if band != "in":
            said = "not in band" if band == "out" else "not testable"
            return verified, f"{element}: own {own} line {said}"
        for atoms in range(2, count + 1):
            if band_of(f"{own}{atoms}") == "out":
                return verified, (
                    f"{element}{count}: own {own}{atoms} line testable but not in band"
                )
        upto = 1
        for atoms in range(2, count + 1):
            if band_of(f"{own}{atoms}") != "in":
                break
            upto = atoms
        entry = {"line": own, "count": count, "verified_to": upto}
        if upto < count:
            entry["unverified"] = f"{own}{upto + 1} not testable"
        verified[element] = entry
    return verified, None


def opened_space(space: LevelSpace, need: Mapping[str, int]) -> LevelSpace:
    """A space with elements opened for one row: each profile's cap raised to
    the row's count, never lowered."""
    return replace(
        space,
        profiles=tuple(
            {
                **ranges,
                **{
                    element: (0, max(ranges.get(element, (0, 0))[1], count))
                    for element, count in need.items()
                },
            }
            for ranges in space.profiles
        ),
    )


def own_line_open(
    row: dict,
    space: LevelSpace,
    channel: str | None,
    *,
    profile: str | None,
    instrument_type: str | None,
) -> dict | None:
    """Whether a row's own line opens its chlorine or bromine for it alone.

    The contract's ``own_line_open`` and ``br_own_line_open`` (§7.0, both on
    at its defaults): on a urea or charge-transfer Orbitrap run
    (:data:`OWN_LINE_PROFILES`), a reading carrying more chlorine or bromine
    than its space holds opens it where the element is its neutral's, not its
    channel's, within the gated family's ceiling; where it sits on its ion's
    monoisotopic line (:data:`ANCHOR_SHIFT_MIN_DA`); where its own 37Cl or
    81Br line is in band; and by the count rule: a count line (``37Cl2``,
    ``81Br2``) that was testable and is not in band keeps it shut, whatever
    the count. The count is verified up to the last line of the unbroken run
    in band. Each element is asked on its own line; the contract's joint test
    of a bromine ion on its merged lines is not built.

    :return: The record (:data:`peak_facts.OWN_LINE_OPEN`): the elements and
        counts, the option, ``opened``, and either each element's ``line``
        and the count ``verified_to``, or why it stayed shut (``closed``);
        None where the run is out of scope or the space holds the elements.
    """
    if profile not in OWN_LINE_PROFILES or (
        (instrument_type or "").strip().lower() not in OWN_LINE_INSTRUMENTS
    ):
        return None
    envelope = (row.get("provenance") or {}).get(PREDICTED_ENVELOPE) or {}
    lines = {
        str(line.get("line")): line
        for line in envelope.get("lines") or []
        if isinstance(line, dict)
    }
    return _own_line_record(row, space, channel, lambda label: _band(lines.get(label)))


def pooled_lines(tests: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """A batch peak's own lines, by label: those in band over its files, and
    those enough of its files could show (``isotope_line_facts.pooled_tests``:
    ``matched`` and each line's ``tested_at_gate``)."""
    matched = set((tests.get("matched") or {}).get("lines") or [])
    enough = tests.get("nmin") or 1
    tested = {
        str(line.get("label"))
        for line in tests.get("lines") or []
        if (line.get("tested_at_gate") or 0) >= enough
    }
    return matched, tested


def pooled_own_line_open(
    formula: str,
    space: LevelSpace,
    channel: str | None,
    tests: Mapping[str, Any],
    *,
    profile: str | None,
) -> dict | None:
    """Whether a batch peak's own line opens its chlorine or bromine for it
    alone: :func:`own_line_open`'s rule over the batch's files.

    A line is in band where the batch matched it, and testable where enough
    of the peak's files could show it (:func:`pooled_lines`), as the contract
    reads a pooled pair's. A batch peak reads its monoisotopic line, so no
    anchor shift is asked.

    :param formula: The consensus neutral.
    :param tests: The batch peak's line tests, with the series line test's
        ``matched`` where the series was read.
    :param profile: The reagent profile its members' runs read.
    :return: The record, as a row's; None where the run is out of scope (an
        Orbitrap batch is the caller's to ask) or the space holds the
        elements.
    """
    if profile not in OWN_LINE_PROFILES:
        return None
    matched, tested = pooled_lines(tests)

    def band_of(label: str) -> str:
        if label in matched:
            return "in"
        return "out" if label in tested else "untestable"

    return _own_line_record({"assigned_formula": formula}, space, channel, band_of)


def _own_line_record(
    row: dict,
    space: LevelSpace,
    channel: str | None,
    band_of: Callable[[str], str | None],
) -> dict | None:
    """A reading in scope's own-line opening (:func:`own_line_open`), its
    lines read by ``band_of``."""
    need = _own_line_need(row, space)
    if not need:
        return None
    record: dict[str, Any] = {
        "elements": need,
        "option": OWN_LINE["Br"][2] if "Br" in need else OWN_LINE["Cl"][2],
    }
    shut = _own_line_gate(row, need, channel, record)
    verified: dict[str, dict] = {}
    if shut is None:
        verified, shut = _own_lines(band_of, need)
    if shut is None:
        formula = row.get("assigned_formula")
        status, detail = opened_space(space, need).verdict(
            counts_of(formula) or {}, formula
        )
        if status != IN:
            opened_set = "".join(f"{element}{count}" for element, count in need.items())
            shut = f"still not plausible with {opened_set} open: {detail}"
    if shut is not None:
        record.update(opened=False, closed=shut)
    else:
        record.update(opened=True, lines=verified)
    return record


# --- A sample's record ---------------------------------------------------------------


def _committed_channels(
    rows: Iterable[dict], notation_by_id: Mapping[str, str]
) -> list[str]:
    channels: dict[str, None] = {}
    for row in _committed_m0(rows):
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if notation:
            channels[notation] = None
    return list(channels)


def _window_of(window: dict | None) -> tuple[float, float] | None:
    if not isinstance(window, dict):
        return None
    mu, sigma = _number(window.get("mu_ppm")), _number(window.get("sigma_ppm"))
    if mu is None or sigma is None:
        return None
    return mu - K_SIGMA * sigma, mu + K_SIGMA * sigma


def _run_spaces(
    rows: Sequence[dict],
    notation_by_id: Mapping[str, str],
    resolved: Any,
    listed: Sequence[str],
) -> tuple[LevelSpace, LevelSpace | None, dict]:
    """A sample's level space and shadow as a one-file source, and its record:
    the families its readings open, each with its evidence."""
    profile = resolved.profile
    nox = bool(getattr(resolved, "nox_skeleton", False))
    families = file_families(readings_of(rows, notation_by_id, nox_skeleton=nox))
    halogen = reagent_family(profile)
    run = level_families({"sample": families}, reagent_family=halogen)
    level, shadow = build_spaces(
        resolved.element_ranges,
        resolved.context.ratio_windows(),
        families=run["open"],
        opened=run["shadow"],
        nox_skeleton=nox,
        curated=listed,
        positive=_positive(profile),
    )
    own_channels = profile_channels(profile)
    committed = _committed_channels(rows, notation_by_id)
    record: dict[str, Any] = {
        "profile": profile.name,
        "context": resolved.context.name,
        "base": resolved.element_ranges,
        "nox_skeleton": nox,
        "positive": _positive(profile),
        "reagent_family": halogen,
        "channels": list(dict.fromkeys([*own_channels, *committed])),
        "profile_channels": own_channels,
        "families": families,
        **{key: run[key] for key in ("open", "unevidenced", "dropped", "shadow")},
        "space": level.to_json(),
        "shadow_space": None if shadow is None else shadow.to_json(),
        "curated": len(listed),
        # Kept whole, as the batch's space takes its samples' curated
        # formulas (:func:`batch_level_space`).
        "curated_formulas": list(listed),
    }
    return level, shadow, record


def _grouped_probes(
    asked: Sequence[tuple[float, float, float, LevelSpace]],
    channels: Sequence[str],
    level: LevelSpace,
    shadow: LevelSpace | None,
    curated: CuratedIons | None = None,
) -> list[tuple[list[Probe], bool]]:
    """Each probe of its window (an m/z, a window's ends, the space it is
    read in), the probes that enumerate the same boxes together
    (``level_space.boxes_of``): every probe of the level space and the shadow,
    and a widened space's where its caps were not raised."""
    groups: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for index, (_mz, _low, _high, space) in enumerate(asked):
        groups[tuple(boxes_of([level, shadow, space]))].append(index)
    out: list[tuple[list[Probe], bool]] = [([], False)] * len(asked)
    for boxes, indices in groups.items():
        found = probe_many(
            [asked[index][:3] for index in indices],
            channels,
            list(boxes),
            curated=curated,
        )
        for index, result in zip(indices, found):
            out[index] = result
    return out


def _record_own_lines(
    recording: Sequence[dict],
    spaces: Mapping[int, tuple],
    unwidened: LevelSpace,
    notation_by_id: Mapping[str, str],
    *,
    profile: str | None,
    instrument_type: str | None,
) -> int:
    """Record each row's own-line opening (:func:`own_line_open`), asked of
    the space before it widens for the reading, the space that refuses its
    halogen (``unwidened``, for a row of a widened space); how many opened."""
    opened = 0
    for row in recording:
        name, space, _widened = spaces[id(row)]
        found = own_line_open(
            row,
            unwidened if name == SPACE_WIDENED else space,
            notation_by_id.get(str(row.get("ionization_mechanism_id"))),
            profile=profile,
            instrument_type=instrument_type,
        )
        if found is not None:
            provenance_of(row)[PEAK_FACTS][OWN_LINE_OPEN] = found
            opened += bool(found.get("opened"))
    return opened


def record_level_space(
    rows: Iterable[dict],
    *,
    notation_by_id: Mapping[str, str],
    resolved: Any,
    window: dict | None,
    listed_formulas: Iterable[str] = (),
    instrument_type: str | None = None,
) -> dict:
    """Record a sample's families, and each committed row's competitors and
    own-line opening (the module's docstring).

    Recorded on a row that carries its facts record only, as the rival tests
    and the split are. A sample that did not calibrate alone records its
    families and no row's competitors: its window is its batch's to lend, and
    the batch's level stage records its batch peaks' competitors in it.

    :param rows: The run's rows, mutated in place.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param resolved: The run's resolved chemistry (``profiles.ResolvedProfile``).
    :param window: The sample's calibrated window (``calibrated_window.
        sample_window``).
    :param listed_formulas: The run's curated formulas: its lists' neutrals.
    :param instrument_type: The sample's instrument class.
    :return: The run's record (``row_terms.LEVEL_SPACE_KEY``).
    """
    started = time.monotonic()
    rows = list(rows)
    listed = sorted(set(listed_formulas))
    level, shadow, record = _run_spaces(rows, notation_by_id, resolved, listed)
    recording = [
        row
        for row in _committed_m0(rows)
        if isinstance((row.get("provenance") or {}).get(PEAK_FACTS), dict)
    ]
    spaces = {}
    for row in recording:
        formula = row.get("assigned_formula")
        spaces[id(row)] = space_of_row(
            counts_of(formula),
            formula,
            level,
            shadow,
            ion=row.get("ion_formula"),
            channels=record["profile_channels"],
        )
    record["own_line_opened"] = _record_own_lines(
        recording,
        spaces,
        shadow or level,
        notation_by_id,
        profile=resolved.profile.name,
        instrument_type=instrument_type,
    )
    bounds = _window_of(window)
    if bounds is None:
        record.update(window=None, rows=0, seconds=round(time.monotonic() - started, 2))
        return record
    record["window"] = {"low_ppm": round(bounds[0], 4), "high_ppm": round(bounds[1], 4)}
    channels = record["channels"]
    found = _grouped_probes(
        [(peak_mz(row) or 0.0, *bounds, spaces[id(row)][1]) for row in recording],
        channels,
        level,
        shadow,
        CuratedIons.of(listed, channels),
    )
    probes = {id(row): result for row, result in zip(recording, found)}
    isotopes = own_isotopes(rows)
    owners = isotope_line_owners(rows)
    totals: dict[str, int] = defaultdict(int)
    for row in recording:
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        allowed = set(record["profile_channels"]) | {notation}
        found, censored = probes[id(row)]
        fact = row_competitors(
            row,
            [entry for entry in found if entry.mechanism in allowed],
            window=bounds,
            level=level,
            shadow=shadow,
            space=spaces[id(row)],
            isotopes=isotopes.get(str(row.get("peak_assignment_id") or ""), set()),
            channel=notation,
            lines_here=owners.get(str(row.get("sample_peak_id")), ()),
            censored=censored,
        )
        provenance_of(row)[PEAK_FACTS][COMPETITORS] = fact
        for name in ("competitors", "not_counted", "kept_out"):
            totals[name] += fact[f"{name}_total"]
        totals["unique"] += not fact["competitors_total"]
        totals[fact["space"]] += 1
        totals["censored"] += bool(fact.get("censored"))
    record.update(
        rows=len(recording),
        totals=dict(totals),
        seconds=round(time.monotonic() - started, 2),
    )
    return record


def describe(record: dict) -> str:
    """One line of a sample's record, for the run's log."""
    opened = (
        ", ".join(FAMILIES[element] for element in record.get("open") or []) or "none"
    )
    totals = record.get("totals") or {}
    if record.get("window") is None:
        rows = "no window of its own, so no row's competitors"
    else:
        rows = (
            f"{record.get('rows', 0)} rows: {totals.get('competitors', 0)} competitors, "
            f"{totals.get('unique', 0)} rows alone in their window, "
            f"{totals.get('not_counted', 0)} not counted, "
            f"{totals.get('kept_out', 0)} kept out by the context's windows"
        )
    return f"level space: families open {opened}; {rows} ({record.get('seconds', 0)} s)"


# --- The batch ---------------------------------------------------------------------------


def batch_level_space(samples: Mapping[str, dict | None]) -> dict | None:
    """The families of one ionization mode of a batch, from that mode's
    samples' records (:func:`record_level_space`): a family enters the
    mode's space where at least ``level_space.FAMILY_MIN_FILES`` of its
    samples hold real evidence for it. A sample with no record holds none
    and is still one of its files, so only a mode of one sample is a
    one-file source. Its curated formulas are every one its samples' runs
    read. Its samples read through one mode's mechanisms, so one profile and
    polarity, and their batch names their context: the first one names the
    mode's (:func:`batch_level_spaces` groups a batch by mode).

    :param samples: Every sample of the mode, its record or None.
    :return: The record: the run's families (``level_space.level_families``),
        the base the first sample names, the channels every sample searched,
        the curated formulas, how many samples it read and how many recorded
        none; None where no sample recorded one.
    """
    records = {
        sid: record
        for sid, record in samples.items()
        if isinstance(record, dict) and record.get("base")
    }
    if not records:
        return None
    first = records[sorted(records)[0]]
    run = level_families(
        {sid: (records.get(sid) or {}).get("families") or {} for sid in samples},
        reagent_family=first.get("reagent_family"),
    )
    channels: dict[str, None] = {}
    own: dict[str, None] = {}
    curated: set[str] = set()
    for sid in sorted(records):
        channels.update(dict.fromkeys(records[sid].get("channels") or []))
        own.update(dict.fromkeys(records[sid].get("profile_channels") or []))
        curated.update(records[sid].get("curated_formulas") or ())
    return {
        **run,
        "samples": len(records),
        "unrecorded": len(samples) - len(records),
        "profile": first.get("profile"),
        "context": first.get("context"),
        "base": first["base"],
        "nox_skeleton": bool(first.get("nox_skeleton")),
        "positive": bool(first.get("positive")),
        "channels": list(channels),
        "profile_channels": list(own),
        "curated": len(curated),
        "curated_formulas": sorted(curated),
    }


def batch_level_spaces(
    samples: Mapping[str, dict | None], mode_of: Mapping[str, str | None]
) -> dict[str | None, dict]:
    """The batch's level space per ionization mode: :func:`batch_level_space`
    over each mode's samples alone. A batch holds a mode's batch peaks apart
    from another's (``BatchPeak.ionization_mode_id``), and an analysis batch
    holds both polarities: each peak is levelled in its own mode's space, and
    only that mode's samples are its files.

    :param samples: Every sample of the batch, its record or None.
    :param mode_of: Each sample's ionization mode, as its batch peaks name it
        (the first version of the setup); None for a sample of none.
    :return: Per mode, its record with the mode's id; a mode none of whose
        samples recorded one is left out.
    """
    by_mode: dict[str | None, dict[str, dict | None]] = defaultdict(dict)
    for sid, record in samples.items():
        by_mode[mode_of.get(sid)][sid] = record
    spaces: dict[str | None, dict] = {}
    for mode, group in by_mode.items():
        record = batch_level_space(group)
        if record is not None:
            spaces[mode] = {"ionization_mode_id": mode, **record}
    return spaces


def batch_spaces(record: dict) -> tuple[LevelSpace, LevelSpace | None]:
    """The level space and the shadow a record names: a batch mode's
    (:func:`batch_level_space`), or a sample's (:func:`record_level_space`)."""
    try:
        windows = get_chemistry_context(str(record.get("context"))).ratio_windows()
    except (KeyError, ValueError):
        windows = {}
    return build_spaces(
        str(record["base"]),
        windows,
        families=record.get("open") or [],
        opened=record.get("shadow") or [],
        nox_skeleton=bool(record.get("nox_skeleton")),
        curated=record.get("curated_formulas") or (),
        positive=bool(record.get("positive")),
    )


def _hull(
    mz: float, windows: Sequence[tuple[float, float, float]]
) -> tuple[float, float]:
    """The errors at ``mz`` every window's ions span: each window's ions lie
    between ``m / (1 + high)`` and ``m / (1 + low)``."""
    heaviest = max(m / (1.0 + low * 1e-6) for m, low, _ in windows)
    lightest = min(m / (1.0 + high * 1e-6) for m, _, high in windows)
    return (mz / heaviest - 1.0) * 1e6, (mz / lightest - 1.0) * 1e6


def _in_any(ion_mz: float, windows: Sequence[tuple[float, float, float]]) -> bool:
    return any(
        low - 1e-6 <= (m - ion_mz) / ion_mz * 1e6 <= high + 1e-6
        for m, low, high in windows
    )


def batch_peak_competitors(
    peaks: Sequence[dict],
    batch: dict,
    record: dict | None,
    members: Mapping[str, Sequence[Sequence[dict]]] | None = None,
) -> dict[str, dict]:
    """Each batch peak's competitors in its ionization mode's space.

    As a row's: probed over the mode's channels, and kept through the
    profile's channels and the peak's own (``channel``); the curated ions in
    its windows found whatever their elements.

    :param peaks: Per batch peak of the mode that reads a formula:
        ``batch_peak_id``, ``ion_formula``, ``formula``, ``channel`` (its
        reading's, None where unknown), ``pooled_mz`` and ``member_mz`` (each
        member's m/z by sample).
    :param batch: The mode's windows (``calibrated_window.
        batch_windows_by_mode``): its run window and its samples'.
    :param record: The mode's families (:func:`batch_level_spaces`).
    :param members: Per batch peak, its members' rows' ``joins``
        (:data:`peak_facts.COMPETITORS`): their alternatives, curated ions and
        isotope lines, which join the probes'.
    :return: Per batch peak, its record: the windows it was probed in, its
        channel, the space, the lists as a row's (:func:`row_competitors`);
        none for a peak with no window.
    """
    if record is None:
        return {}
    level, shadow = batch_spaces(record)
    channels = record.get("channels") or []
    own_channels = set(record.get("profile_channels") or [])
    run = batch.get("run_window") or {}
    sample_windows = batch.get("windows") or {}
    asked = []
    for peak in peaks:
        windows = []
        pooled = _number(peak.get("pooled_mz"))
        if pooled is not None and run.get("mu_ppm") is not None:
            mu, sigma = float(run["mu_ppm"]), float(run["sigma_ppm"])
            windows.append((pooled, mu - K_SIGMA * sigma, mu + K_SIGMA * sigma))
        for sid, mz in sorted((peak.get("member_mz") or {}).items()):
            window = sample_windows.get(sid)
            if window is None or _number(mz) is None:
                continue
            mu, sigma = float(window["mu_ppm"]), float(window["sigma_ppm"])
            windows.append((float(mz), mu - K_SIGMA * sigma, mu + K_SIGMA * sigma))
        if pooled is None or not windows:
            continue
        space = space_of_row(
            counts_of(peak.get("formula")),
            peak.get("formula"),
            level,
            shadow,
            ion=peak.get("ion_formula"),
            channels=own_channels,
        )
        asked.append((peak, pooled, windows, space))
    found = _grouped_probes(
        [
            (pooled, *_hull(pooled, windows), space[1])
            for _, pooled, windows, space in asked
        ],
        channels,
        level,
        shadow,
        CuratedIons.of(record.get("curated_formulas") or (), channels),
    )
    out: dict[str, dict] = {}
    for (peak, pooled, windows, space), (results, censored) in zip(asked, found):
        name, peak_space, widened = space
        apart = shadow if name == SPACE_LEVEL else None
        book = _Book(ion_identity(peak.get("ion_formula")))
        allowed = own_channels | {peak.get("channel")}
        for entry in results:
            if entry.mechanism not in allowed:
                continue
            ion_mz = pooled / (1.0 + entry.ppm * 1e-6)
            if _in_any(ion_mz, windows):
                source = SOURCE_CURATED if _is_curated(entry, level) else SOURCE_WINDOW
                _classify(book, entry, peak_space, apart, source)
        for member in (members or {}).get(peak["batch_peak_id"], ()):
            _members_entries(book, member, peak_space, apart)
        fact: dict[str, Any] = {
            "windows": len(windows),
            "channel": peak.get("channel"),
            "space": name,
            **book.record(),
        }
        if widened is not None:
            fact["widened"] = widened
        if censored:
            fact["censored"] = True
        fact["detail"] = _detail(fact)
        out[peak["batch_peak_id"]] = fact
    return out


def _members_entries(
    book: _Book, joins: Sequence[dict], space: LevelSpace, shadow: LevelSpace | None
) -> None:
    """A member row's alternatives, curated ions and isotope lines (its
    record's ``joins``), filed in the batch's space: what a probe of the
    batch's box cannot find. An isotope line counts as it is."""
    for entry in joins:
        reading = entry.get("reading") or {}
        sources = [source for source in entry.get("sources") or [] if source in JOINING]
        if not sources or not reading:
            continue
        ppm = _number(entry.get("ppm"))
        if SOURCE_ISOTOPE_LINE in sources:
            book.add(
                ("text", str(entry.get("ion"))),
                "competitors",
                SOURCE_ISOTOPE_LINE,
                reading=reading,
                ppm=ppm,
            )
            continue
        counts = counts_of(reading.get("formula"))
        if counts is None:
            continue
        found = Probe(
            str(reading.get("formula")),
            str(reading.get("mechanism") or ""),
            str(entry.get("ion")),
            ppm or 0.0,
            counts,
        )
        for source in sources:
            _classify(book, found, space, shadow, source)
