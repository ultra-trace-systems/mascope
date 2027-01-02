"""Proton-transfer-reaction (PTR) chemistry: what a drift-tube source makes.

A PTR instrument ionizes with hydronium made outside the sample and led through
a drift tube, where it hands its proton to every molecule that holds one better
than water does: ``M + H3O+ -> MH+ + H2O``. The chemistry is the source's, not a
vendor's, and nothing here depends on which instrument wrote the file.

This module is the chemistry's tables and nothing else: the source's own ions,
the evidence for its secondary channels, the fragments it makes of a
monoterpene, and the works that say so. It imports nothing of the package.
``reagents`` builds its registries' entries from these rows, and ``profiles`` and
``chemistry_detection`` read the constants, so a table keyed by profile name is
all another drift-tube reagent adds here.

The rows are named tuples whose fields are, in order, the ones of the dataclass
``reagents`` builds of them (``tests/test_ptr.py`` holds them to it).
"""

from __future__ import annotations

from typing import NamedTuple


class SourceIon(NamedTuple):
    """A row of a source-ion library (``reagents.ReagentCluster``)."""

    formula: str
    charge: int
    label: str
    kind: str
    anchor: bool
    family: str
    references: tuple[str, ...]


class Channel(NamedTuple):
    """A secondary channel (``reagents.SecondaryChannel``), its probe ions as
    ``(formula, charge, label)``."""

    notation: str
    label: str
    probes: tuple[tuple[str, int, str], ...]
    when_unobservable: str
    declared_stays_secondary: bool
    needs_partner: bool
    note: str


class Fragment(NamedTuple):
    """A fragment of an analyte's ion (``reagents.FragmentIon``)."""

    formula: str
    charge: int
    label: str
    literature_ratio: float
    references: tuple[str, ...]


class Ladder(NamedTuple):
    """An analyte's fragments (``reagents.FragmentLadder``)."""

    parent: str
    label: str
    fragments: tuple[Fragment, ...]
    references: tuple[str, ...]


#: The works the rows below cite that no other library does, as ``(key,
#: citation, DOI)``; the rest are ``reagents.SOURCE_ION_REFERENCES``' own.
REFERENCES: tuple[tuple[str, str, str], ...] = (
    (
        "tai08",
        "Taipale, R.; Ruuskanen, T. M.; Rinne, J.; Kajos, M. K.; Hakola, H.; "
        "Pohja, T.; Kulmala, M. (2008). Technical Note: Quantitative long-term "
        "measurements of VOC concentrations by PTR-MS - measurement, "
        "calibration, and volume mixing ratio calculation methods. Atmos. Chem. "
        "Phys. 8, 6681-6698.",
        "10.5194/acp-8-6681-2008",
    ),
    (
        "yua16",
        "Yuan, B.; Koss, A.; Warneke, C.; Gilman, J. B.; Lerner, B. M.; Stark, "
        "H.; de Gouw, J. A. (2016). A high-resolution time-of-flight chemical "
        "ionization mass spectrometer utilizing hydronium ions (H3O+ ToF-CIMS) "
        "for measurements of volatile organic compounds in the atmosphere. "
        "Atmos. Meas. Tech. 9, 2735-2752.",
        "10.5194/amt-9-2735-2016",
    ),
)

#: The source's own ions per profile (``reagents.REAGENT_CLUSTERS``).
#:
#: Hydronium's 18O form is an ion of its own here rather than a line of
#: hydronium's envelope. It is what a PTR measurement usually reads the reagent
#: off, hydronium itself being so bright that it wears the detector out (Taipale
#: et al. 2008), so a file can hold it alone. Its formula names the isotope in
#: brackets, as an isotopologue's does.
#:
#: O2+ and NO+ are the air's, as in every other library: the impurities of a
#: hydronium source, which ionize by charge and hydride transfer (Link et al.
#: 2025, doi 10.5194/amt-18-1013-2025). The discharge's other ions stay out. The
#: hydrate of NO+ is protonated nitrous acid and ammonium is protonated ammonia,
#: and a PTR measures both (Koss et al. 2018, doi 10.5194/acp-18-3299-2018).
LIBRARIES: dict[str, tuple[SourceIon, ...]] = {
    "PTR_H3O": (
        SourceIon(
            "H3O", 1, "[H3O]+", "cluster", True, "reagent", ("yua16", "good70", "han95")
        ),
        SourceIon("H3[18O]", 1, "[H3^18O]+", "cluster", True, "reagent", ("tai08",)),
        SourceIon(
            "H5O2", 1, "[H3O+H2O]+", "adduct", True, "reagent", ("yua16", "tai08")
        ),
        SourceIon(
            "H7O3", 1, "[H3O+2xH2O]+", "adduct", False, "reagent", ("yua16", "good70")
        ),
        SourceIon(
            "H9O4", 1, "[H3O+3xH2O]+", "adduct", False, "reagent", ("good70", "sha66")
        ),
        SourceIon("O2", 1, "[O2]+.", "cluster", False, "air", ("yua16", "good70b")),
        SourceIon("NO", 1, "[NO]+", "cluster", False, "air", ("yua16", "sab12")),
    )
}

#: The bare reagent ion of a profile, by its library label, and the share of it
#: each form carries: hydronium, and its 18O form at oxygen's natural share
#: (0.205 / 99.757 %). An ion's height over its share estimates the reagent's.
#:
#: What tells this source from the air's own protonated water
#: (``chemistry_detection``). A drift tube's field keeps the hydrates down, so
#: the bare ion out-weighs them; where nothing breaks them up, water clusters on
#: and the hydrates out-weigh it.
BARE_REAGENT: dict[str, dict[str, float]] = {
    "PTR_H3O": {"[H3O]+": 1.0, "[H3^18O]+": 0.205 / 99.757},
}

#: The instrument classes a drift-tube source is built on, as
#: ``mascope_file.name.get_instrument_type`` names them. An Orbitrap's
#: hydronium is its charge-transfer source's, or the air's.
DRIFT_TUBE_INSTRUMENTS: frozenset[str] = frozenset({"tof"})

#: Secondary channels per profile (``reagents.SECONDARY_CHANNELS``).
#:
#: Both are the mode's own to declare and stay secondary when it does. Each
#: splits an ion the mode's main channel reads as a molecule too: protonated
#: acetone less a water is protonated C3H4, and protonated C3H4 with a water is
#: protonated acetone. So each needs its partner, the molecule it proposes seen
#: through ``[M+H]+``. An alcohol that loses its water whole (1-butanol, over
#: 90 % of its product ions: Link et al. 2025) is therefore read as the alkene.
#:
#: The evidence is the reagent for the loss, which follows any proton transfer
#: to an alcohol, an aldehyde or an acid, and the hydrates for the gain: where
#: water clusters on hydronium it clusters on a protonated molecule.
CHANNELS: dict[str, tuple[Channel, ...]] = {
    "PTR_H3O": (
        Channel(
            "[M+H-H2O]+",
            "Water loss",
            (("H3O", 1, "[H3O]+"), ("H3[18O]", 1, "[H3^18O]+")),
            "on",
            True,
            True,
            "hydronium: a molecule it protonates can lose a water. An "
            "acquisition that starts above it cannot show it, so its silence "
            "there is the window's",
        ),
        Channel(
            "[M+H+H2O]+",
            "Water cluster",
            (("H5O2", 1, "[H3O+H2O]+"), ("H7O3", 1, "[H3O+2xH2O]+")),
            "on",
            True,
            True,
            "hydronium's hydrates: where water clusters on the reagent it "
            "clusters on a protonated molecule. An acquisition that starts "
            "above them cannot show them, so their silence there is the "
            "window's",
        ),
    )
}

#: Alpha-pinene's C6H9+ over its protonated molecule, the fragment proton
#: transfer makes most of: 47.7% against 48.3% of the product ions at 130 Td,
#: the harder of the two drift fields it was measured at (Kari et al. 2018).
PINENE_C6H9 = Fragment(
    "C6H9", 1, "[C6H9]+", round(47.7 / 48.3, 2), ("kar18", "tan03", "mat17", "ish26")
)

#: The fragment ladders per profile (``reagents.FRAGMENT_LADDERS``).
#:
#: One fragment of the charge-transfer source's monoterpene ladder, not the
#: whole of it. A fragment's claim must leave the molecule it could also be a
#: peak of its own to show on, and a molecule shows on one peak here: C7H9+
#: (93.070) is all there is of toluene, C6H7+ (79.054) of benzene and C5H7+
#: (67.054) of cyclopentadiene. Claimed as a monoterpene's they would take three
#: analytes a PTR is run for out of every sample that holds a monoterpene.
FRAGMENT_LADDERS: dict[str, tuple[Ladder, ...]] = {
    "PTR_H3O": (
        Ladder("C10H16", "monoterpene", (PINENE_C6H9,), PINENE_C6H9.references),
    )
}
