import re
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache

from pyteomics.mass import Composition, calculate_mass

from mascope_tools.composition.config import ELECTRON_MASS
from mascope_tools.composition.custom_elements import CUSTOM_ELEMENTS
from mascope_tools.composition.exceptions import (
    CompositionFinderException,
    CompositionSearchStopped,
)
from mascope_tools.composition.mechanism_notation import (
    AdductRow,
    MechanismNotationError,
    to_row,
)
from mascope_tools.composition.models import (
    Atom,
    IonizationMechanism,
)


# Caret-prefixed heavy isotopes used for labelled reagents, e.g. '^N' = 15N (the
# 15N-labelled nitrate reagent '[M+^NO3]-'). pyteomics masses isotopes via 'N[15]'
# notation and cannot mass the bare '^N' symbol, so map them for mass computation.
# Derived from the single custom-element registry (custom_elements.py).
CARET_ISOTOPES = {sym: ce.pyteomics_isotope for sym, ce in CUSTOM_ELEMENTS.items()}

#: The inverse: the caret symbol a pyteomics isotope token stands for. Used to
#: put a formula back into the notation the rest of the system writes, so a
#: round trip through pyteomics does not leave 'N[15]' where '^N' went in.
PYTEOMICS_CARET_ISOTOPES = {token: sym for sym, token in CARET_ISOTOPES.items()}

_BRACKET_ISOTOPE = re.compile(r"\[(\d+)([A-Z][a-z]?)\]")
_CARET_ISOTOPE = re.compile(r"\^([A-Z][a-z]?)")


def to_pyteomics(formula: str) -> str:
    """Convert this codebase's isotope notations to Pyteomics element-first.

    Two notations reach here and pyteomics parses neither: the bracket-first
    form of an ordinary isotope (``'[15N]O3'``), which it merely spells
    differently, and the caret form of a labelled-reagent custom element
    (``'^NO3'``), which it rejects outright. The second is why a formula built
    from a labelled adduct has to pass through here before any pyteomics call.

    A caret symbol with no custom element behind it is left alone, so pyteomics
    raises on it rather than this function inventing a mass for it.

    Examples
    --------
    >>> to_pyteomics("[15N]O3")
    'N[15]O3'
    >>> to_pyteomics("C15H13O10^N")
    'C15H13O10N[15]'
    >>> to_pyteomics("C6H12O6")
    'C6H12O6'

    :param formula: Formula in bracket-first and/or caret notation.
    :return: The same formula in the notation pyteomics parses.
    """
    formula = _BRACKET_ISOTOPE.sub(r"\2[\1]", formula)
    return _CARET_ISOTOPE.sub(
        lambda match: CARET_ISOTOPES.get(f"^{match.group(1)}", match.group(0)),
        formula,
    )


def from_pyteomics_symbol(symbol: str) -> str:
    """The spelling this codebase writes for a pyteomics element symbol.

    Only the labelled-reagent tokens move: ``'N[15]'`` is written ``'^N'``
    everywhere outside a pyteomics call. An ordinary isotope token is left as
    pyteomics spells it, which is what the formulas built from it already
    carry.

    Examples
    --------
    >>> from_pyteomics_symbol("N[15]")
    '^N'
    >>> from_pyteomics_symbol("C")
    'C'

    :param symbol: A pyteomics element symbol.
    :return: The symbol as this codebase writes it.
    """
    return PYTEOMICS_CARET_ISOTOPES.get(symbol, symbol)


def composition_mass(composition: Composition) -> float:
    """Monoisotopic mass of a parsed Composition, resolving caret-labelled heavy
    isotopes ('^N' = 15N) that pyteomics cannot mass directly. Equivalent to
    ``composition.mass()`` for compositions with no caret isotopes."""
    total = 0.0
    for sym, n in composition.items():
        total += calculate_mass(formula=CARET_ISOTOPES.get(sym, sym)) * n
    return total


@lru_cache(maxsize=512)
def ionization_composition(formula: str) -> dict[str, int]:
    """The adduct's element counts, parsed once per mechanism.

    Parsed with :func:`parse_composition` rather than raw pyteomics so custom
    labelled elements like ``'^N'`` (the 15N-nitrate reagent) survive; pyteomics
    rejects the bare ``'^N'`` symbol. Cached because a search asks for the same
    handful of mechanisms once per candidate it reports.
    """
    return dict(parse_composition(formula)) if formula else {}


def ion_counts(
    counts: Mapping[str, int], mechanism: IonizationMechanism | None
) -> dict[str, int]:
    """The atoms of the ion a mechanism makes of a neutral.

    ``multimer`` copies of the neutral, the species added or removed, and the
    neutral loss taken off the ion that leaves, as the target ions are built
    (``target_ions_compute``): ``[M+H-H2O]+`` needs the water in the
    protonated molecule. A count goes below zero where the neutral lacks an
    atom the mechanism takes off; whether that refuses the reading is the
    caller's call.

    :param counts: The neutral's element counts.
    :param mechanism: The mechanism; None leaves the counts as they are.
    :return: The ion's element counts, zeros left out.
    """
    if mechanism is None:
        return {symbol: count for symbol, count in counts.items() if count}
    combined = {
        symbol: mechanism.multimer * count for symbol, count in counts.items() if count
    }
    sign = 1 if mechanism.addition else -1
    for symbol, count in ionization_composition(mechanism.formula).items():
        combined[symbol] = combined.get(symbol, 0) + sign * count
    for symbol, count in ionization_composition(mechanism.neutral_loss).items():
        combined[symbol] = combined.get(symbol, 0) - count
    return {symbol: count for symbol, count in combined.items() if count}


def neutral_counts(
    ion: Mapping[str, int], mechanism: IonizationMechanism
) -> dict[str, int] | None:
    """The neutral whose ion through a mechanism holds these atoms: the
    inverse of :func:`ion_counts`.

    :param ion: The ion's element counts.
    :param mechanism: The mechanism.
    :return: The neutral's element counts, zeros left out and a count below
        zero kept for the caller to refuse; None where the ion is not the
        mechanism's molecules, the same neutral each, with its species and
        loss.
    """
    moved = ion_counts({}, mechanism)
    neutral: dict[str, int] = {}
    for symbol in set(ion) | set(moved):
        count, remainder = divmod(
            ion.get(symbol, 0) - moved.get(symbol, 0), mechanism.multimer
        )
        if remainder:
            return None
        if count:
            neutral[symbol] = count
    return neutral


def combine_counts_and_ionization(
    counts: Mapping[str, int], ionization_mechanism: IonizationMechanism
) -> str:
    """Combine neutral element counts and an ionization into an ion formula.

    The counts-first half of :func:`combine_formula_and_ionization`, for a caller
    that already holds the composition and would otherwise print it only to have
    it parsed straight back. Keys must be in pyteomics notation (``'N[15]'``, not
    ``'[15N]'``), which is what the string path produces; :func:`to_hill_order`
    normalizes them on the way out either way. The ion is :func:`ion_counts`':
    the mechanism's molecules, species and neutral loss.

    :param counts: The neutral's element counts.
    :param ionization_mechanism: The adduct to add or subtract.
    :return: The ion formula in Hill notation, ending in its charge's sign
        once per charge (``C6H14O6++``), as a target ion's formula does.
    """
    combined = ion_counts(counts, ionization_mechanism)
    charge = ionization_mechanism.charge_signs if ionization_mechanism else "-"
    return to_hill_order(combined) + charge


def combine_formula_and_ionization(
    formula: str, ionization_mechanism: IonizationMechanism
) -> str:
    """
    Combine a neutral formula and ionization into a single ion formula in Hill notation.
    """
    # Parse formula (Pyteomics requires element-first notation)
    return combine_counts_and_ionization(
        Composition(formula=to_pyteomics(formula)), ionization_mechanism
    )


def parse_composition(formula_string: str, multiplier: int = 1) -> Composition:
    """Recursevely parses formulas like "(CH3CH2)2NH", "((CH3CH2)2NH)H", "(C6H10O2)H", "CH4N2OH"
    into pyteomics.Composition

    Examples
    --------
    >>> parse_composition("(CH3CH2)2NH", 1)
    Composition({'C': 4, 'H': 11, 'N': 1})
    >>> parse_composition("((CH3CH2)2NH)H", 1)
    Composition({'C': 4, 'H': 12, 'N': 1})
    >>> parse_composition("(C6H12O6)H", 1)
    Composition({'C': 6, 'H': 13, 'O': 6})
    >>> parse_composition("CH4N2OH", 1)
    Composition({'C': 1, 'H': 5, 'N': 2, 'O': 1})
    >>> parse_composition("HN^NO6", 1)
    Composition({'H': 1, 'N': 1, '^N': 1, 'O': 6})
    >>> parse_composition("[18O]C2H4^N", 1)
    Composition({'O': 1, 'C': 2, 'H': 4, '^N': 1})
    >>> parse_composition("H2O", 2)
    Composition({'H': 4, 'O': 2})
    >>> parse_composition("(H2O)", 2)
    Composition({'H': 4, 'O': 2})
    >>> parse_composition("(H2O)2", 1)
    Composition({'H': 4, 'O': 2})
    >>> parse_composition("((H2O)2)2", 1)
    Composition({'H': 8, 'O': 4})
    >>> parse_composition("^NO3", 1)
    Composition({'^N': 1, 'O': 3})
    >>> parse_composition("HHCCOO", 1)
    Composition({'H': 2, 'C': 2, 'O': 2})
    >>> parse_composition("", 1)
    Composition({})

    :param formula_string: String containing the formula to parse.
    :type formula_string: str
    :param multiplier: Multiplier after brackets, defaults to 1
    :type multiplier: int, optional
    :return: Parsed composition as a pyteomics.Composition object.
    :rtype: Composition
    """
    elements = Composition(formula="")
    s = formula_string
    while "(" in s:
        # Find the first '(' and its matching ')'
        open_idx = s.find("(")
        depth = 1
        close_idx = open_idx + 1
        while close_idx < len(s) and depth > 0:
            if s[close_idx] == "(":
                depth += 1
            elif s[close_idx] == ")":
                depth -= 1
            close_idx += 1
        if depth != 0:
            # Unmatched parenthesis, skip
            break
        # Extract group and multiplier
        group = s[open_idx + 1 : close_idx - 1]
        # Find multiplier after group
        mult_str = ""
        idx = close_idx
        while idx < len(s) and s[idx].isdigit():
            mult_str += s[idx]
            idx += 1
        group_mult = int(mult_str) if mult_str else 1
        before = s[:open_idx]
        after = s[idx:]
        elements += parse_composition(before, multiplier)
        elements += parse_composition(group, group_mult * multiplier)
        s = after
    # Parse remaining string (elements outside brackets)
    i = 0
    while i < len(s):
        m = re.match(r"(\^?[A-Z][a-z]?)(\d*)", s[i:])
        if m:
            elem = m.group(1)
            count = int(m.group(2)) if m.group(2) else 1
            elements[elem] += count * multiplier
            i += len(m.group(0))
        else:
            i += 1
    return elements


_VALID_FORMULA_CHARS = re.compile(r"[A-Za-z0-9()\[\]^]*")


def assert_valid_formula(formula: str) -> None:
    """Validate a chemical formula string, raising ``ValueError`` on anything invalid.

    Accepts element symbols, parenthesis groups, bracket isotopes (``[15N]``) and
    labelled ``^X`` custom elements. An empty string and ``"()"`` (adduct-only) are
    valid. Unlike :func:`parse_composition` -- which silently skips characters it
    does not recognise -- this raises on invalid characters, unbalanced brackets,
    and unknown element symbols.

    Examples
    --------
    >>> assert_valid_formula("C6H12O6")
    >>> assert_valid_formula("^NO3")
    >>> assert_valid_formula("(CH4N2O)H")
    >>> assert_valid_formula("()")
    >>> assert_valid_formula("H2O!")
    Traceback (most recent call last):
        ...
    ValueError: Formula 'H2O!' contains invalid characters.
    >>> assert_valid_formula("Zz")
    Traceback (most recent call last):
        ...
    ValueError: Formula 'Zz' contains an unknown element or is not a valid chemical formula.
    """
    stripped = formula.strip()
    if stripped in ("", "()"):
        return
    if not _VALID_FORMULA_CHARS.fullmatch(stripped):
        raise ValueError(f"Formula '{formula}' contains invalid characters.")
    if stripped.count("(") != stripped.count(")") or stripped.count(
        "["
    ) != stripped.count("]"):
        raise ValueError(f"Formula '{formula}' has unbalanced brackets.")
    composition = parse_composition(stripped)
    if not composition:
        raise ValueError(f"Formula '{formula}' contains no recognisable elements.")
    try:
        # composition_mass masses every symbol (mapping labelled '^X'), so an
        # unknown element symbol raises here.
        composition_mass(composition)
    except ValueError:
        raise
    except Exception as exc:  # pyteomics raises its own error type
        raise ValueError(
            f"Formula '{formula}' contains an unknown element or is not a "
            f"valid chemical formula."
        ) from exc


@lru_cache(maxsize=4096)
def normalize_symbol(symbol: str) -> str:
    """Canonicalize an element symbol to the bracket-first isotope notation.

    Accepts both ``[15N]`` and ``N[15]`` and answers ``[15N]``, so a formula that
    came back from pyteomics is spelled the way the rest of the system writes it.
    Cached: the symbols are a closed set of a few dozen and this is called once
    per element of every formula the composition search reports.
    """
    # Accept both [15N] and N[15] and canonicalize to [15N].
    bracket_first = re.fullmatch(r"\[(\d+)([A-Z][a-z]?)\]", symbol)
    if bracket_first:
        return symbol

    element_first = re.fullmatch(r"([A-Z][a-z]?)\[(\d+)\]", symbol)
    if element_first:
        element, mass_num = element_first.groups()
        return f"[{mass_num}{element}]"

    return symbol


@lru_cache(maxsize=4096)
def hill_sort_key(symbol: str) -> tuple[int, str, int, int, str]:
    """Sort key placing carbon first, hydrogen second, the rest alphabetically.

    Expects an already-normalized symbol (see :func:`normalize_symbol`). Cached
    for the same reason.
    """
    bracket_match = re.fullmatch(r"\[(\d+)([A-Z][a-z]?)\]", symbol)
    if bracket_match:
        mass_num, element = bracket_match.groups()
        priority = 0 if element == "C" else 1 if element == "H" else 2
        return (priority, element, 0, int(mass_num), symbol)

    plain_match = re.fullmatch(r"([A-Z][a-z]?)", symbol)
    if plain_match:
        element = plain_match.group(1)
        priority = 0 if element == "C" else 1 if element == "H" else 2
        return (priority, element, 1, 0, symbol)

    return (3, symbol, 1, 0, symbol)


def to_hill_order(elements: Mapping[str, int]) -> str:
    """Convert a dictionary of elements to Hill notation string."""
    # For empty formula, return '()'
    if not elements:
        return "()"
    # Filter out zero and negative counts (a subtractive mechanism such as
    # [M-H]- can leave one)
    elements = {k: v for k, v in elements.items() if v > 0}

    normalized_elements: dict[str, int] = {}
    for symbol, count in elements.items():
        normalized_symbol = normalize_symbol(symbol)
        normalized_elements[normalized_symbol] = (
            normalized_elements.get(normalized_symbol, 0) + count
        )

    atomic_symbols = sorted(normalized_elements.keys(), key=hill_sort_key)
    formula = "".join(
        f"{symbol}{normalized_elements[symbol] if normalized_elements[symbol] > 1 else ''}"
        for symbol in atomic_symbols
    )
    formula = remove_ones_from_formula(formula)
    return formula


def remove_ones_from_formula(formula: str) -> str:
    formula = re.sub(r"([A-Za-z]+)1(?![0-9])", r"\1", formula)
    return formula


@lru_cache(maxsize=4096)
def formula_identity(formula: str | None) -> str:
    """A neutral formula's identity, however it was written.

    The one test of "the same neutral" every pass asks. A target library holds
    what a person typed - ``CH3COOH``, ``NH3``, ``C6H4(CH3)2`` - a reference
    list holds the same neutrals in Hill order, and a curated row spells its
    counts out (``C1H4N2O1``) where a search row does not (``CH4N2O``). Compared
    as text, one reading of a peak arrived spelled twice: the tie between the
    two spellings fell to alphabetical order, the library's entry lost its own
    line to the list's copy, a density counted the copy as a rival, and one
    neutral seen through two channels failed to group. Read as a composition
    they are one.

    :param formula: A neutral formula as a library, a list or a search spells
        it.
    :return: The Hill-order formula of its composition; ``"()"`` for the empty
        neutral, the reading of a reagent ion of no molecule; ``""`` where no
        formula is named at all, which is no neutral and so never the empty
        one; and the text as given where it does not parse, so an unreadable
        formula is never merged with another.
    """
    text = str(formula or "").strip()
    try:
        counts = {symbol: n for symbol, n in parse_composition(text).items() if n}
    except Exception:  # noqa: BLE001 - an unreadable formula keeps its own text
        return text
    # Nothing counted is the empty neutral only where "()" says so; a blank
    # formula keeps its blank text, and an unreadable one its own.
    if not counts and text != "()":
        return text
    return to_hill_order(counts)


#: The charge an ion formula ends in: its signs, one per charge (``-``,
#: ``++``), never a count, which would read as the last element's.
_ION_CHARGE = re.compile(r"[+-]+$")


def ion_identity(ion_formula: str | None) -> tuple[str, str] | None:
    """An ion's identity, however its neutral and adduct were split.

    ``C10H18O3`` read through ``[M+Br]-`` and ``C10H19BrO3`` read through
    ``[M-H]-`` are one ion, ``C10H18BrO3-``: the same mass and the same
    envelope, so the spectrum cannot tell them apart and one of them is no
    rival of the other. Read as a composition (:func:`formula_identity`) and a
    charge, so two spellings of one ion agree. The one test of "the same ion"
    every pass asks.

    :param ion_formula: An ion formula with its charge, such as ``C6H11O2-``.
        Its charge is the signs it ends in, as the finder and the target ions
        write it.
    :return: ``(composition, charge)``, or None where there is no ion named.
    """
    if not ion_formula or not isinstance(ion_formula, str):
        return None
    text = ion_formula.strip()
    match = _ION_CHARGE.search(text)
    charge = match.group(0) if match else ""
    return formula_identity(text[: match.start()] if match else text), charge


# Token: a bracket isotope ('[15N]'), a caret custom element ('^N'), or a plain
# element ('C', 'Br'), each with an optional trailing count.
_FORMULA_TOKEN = re.compile(r"(\[\d+[A-Z][a-z]?\]|\^?[A-Z][a-z]?)(\d*)")


def parse_formula_tokens(formula: str) -> dict[str, int]:
    """Parse a flat (no-parenthesis) formula into ``{symbol: count}``, preserving
    bracket isotopes (``[15N]``) and caret custom elements (``^N``) as distinct
    symbols. Unlike :func:`parse_composition` this keeps isotope/custom tokens
    verbatim (it does not fold them into pyteomics element notation), which is
    what :func:`to_hill_notation` needs to emit exact formula strings.

    Examples
    --------
    >>> parse_formula_tokens("C6H12O6")
    {'C': 6, 'H': 12, 'O': 6}
    >>> parse_formula_tokens("[15N]BrHO3")
    {'[15N]': 1, 'Br': 1, 'H': 1, 'O': 3}
    >>> parse_formula_tokens("HN^NO6")
    {'H': 1, 'N': 1, '^N': 1, 'O': 6}
    """
    counts: dict[str, int] = {}
    for symbol, count in _FORMULA_TOKEN.findall(formula):
        counts[symbol] = counts.get(symbol, 0) + (int(count) if count else 1)
    return counts


def _hill_base_and_isotope(symbol: str) -> tuple[str, int, int]:
    """Return ``(base_element, is_isotope, mass_number)`` for a formula symbol.

    A bracket isotope ``[15N]`` -> ``("N", 1, 15)``; a plain or caret element
    ``C`` / ``^N`` -> ``(symbol, 0, 0)``.
    """
    m = re.fullmatch(r"\[(\d+)([A-Z][a-z]?)\]", symbol)
    if m:
        return m.group(2), 1, int(m.group(1))
    return symbol, 0, 0


def to_hill_notation(counts: dict[str, int]) -> str:
    """Format ``{symbol: count}`` in classic Hill order.

    Classic Hill (as used by molmass, and by Mascope for the ``target_ion_formula``
    / ``target_isotope_formula`` strings persisted for target ions): if carbon is
    present, list C then H then the remaining elements alphabetically; if no carbon
    is present, list *all* elements (including H) alphabetically. A bracket isotope
    ``[mX]`` sorts as element ``X`` (plain ``X`` before its isotopes, isotopes by
    ascending mass number); a caret custom element ``^X`` sorts by its raw symbol
    (so ``^N`` follows the regular elements).

    NOTE: this differs from :func:`to_hill_order`, which always places H second
    even when no carbon is present. ``to_hill_order`` is kept for the composition
    finder / scoring paths that rely on that convention; ``to_hill_notation`` is
    the molmass-compatible ordering used where exact stored formula strings matter.
    """
    counts = {k: v for k, v in counts.items() if v > 0}
    if not counts:
        return ""
    has_carbon = any(_hill_base_and_isotope(s)[0] == "C" for s in counts)

    def sort_key(symbol: str) -> tuple:
        base, is_isotope, mass_number = _hill_base_and_isotope(symbol)
        if has_carbon and base == "C":
            group: tuple = (0, "")
        elif has_carbon and base == "H":
            group = (1, "")
        else:
            group = (2, base)
        return (group, is_isotope, mass_number, symbol)

    parts = []
    for symbol in sorted(counts, key=sort_key):
        n = counts[symbol]
        parts.append(symbol if n == 1 else f"{symbol}{n}")
    return "".join(parts)


_BRACKET_ISOTOPE = re.compile(r"\[(\d+)([A-Z][a-z]?)\]")

#: Bracketed isotope token -> the caret custom element it denotes, for every
#: labelled element the finder knows: "[15N]" -> "^N".
_CARET_BY_BRACKET = {
    f"[{ce.labelled_massnumber}{ce.base_element}]": symbol
    for symbol, ce in CUSTOM_ELEMENTS.items()
}


def _caret_labelled(moiety: str) -> str:
    """Rewrite bracketed labelled isotopes in a mechanism's moiety to caret form.

    A mechanism reaches the finder in explicit-isotope notation ("[M+[15N]O3]-"),
    but `parse_composition` reads a bracketed token as its base element - "[15N]"
    as N - and the label is lost: the labelled nitrate reagent was massed as the
    unlabelled one, 0.997 Da light, and every candidate on that channel was a
    formula fitting the wrong adduct mass. The caret form ("^N") is what the
    custom-element machinery masses and predicts correctly, so the token is
    rewritten to it; a bracketed isotope with no custom element is refused
    rather than silently unlabelled.

    :param moiety: The mechanism's moiety, e.g. "[15N]O3" or "(CH4N2O)H".
    :raises CompositionFinderException: A bracketed isotope the finder cannot
        mass.
    :return: The moiety with labelled isotopes in caret notation.
    """

    def replace(match: re.Match) -> str:
        token = match.group(0)
        symbol = _CARET_BY_BRACKET.get(token)
        if symbol is None:
            raise CompositionFinderException(
                f"Unsupported labelled isotope {token!r} in ionization mechanism: "
                f"the finder can mass only {sorted(_CARET_BY_BRACKET)}"
            )
        return symbol

    return _BRACKET_ISOTOPE.sub(replace, moiety)


def _species_mass(formula: str) -> float:
    """The monoisotopic mass of a row's species or neutral loss, labelled
    isotopes in either form; nothing for the electron's empty species."""
    if not formula:
        return 0.0
    return composition_mass(parse_composition(_caret_labelled(formula)))


def mass_shift(row: AdductRow) -> float:
    """What a mechanism adds to the mass of the molecules it ionizes.

    The ion's mass is ``multimer_n`` molecules plus this shift, and its m/z
    that over the ion's charge: ``(n * M + shift) / |z|``. For a singly
    charged ion of one molecule the shift is the m/z less the neutral's mass,
    the signed ``mass`` :func:`parse_ionization` answers. The species' mass
    accounts for the electrons its own charge stands for - the proton in
    ``[M+H]+`` and ``[M-H]-``, the bromide in ``[M+Br]-``, the electron
    itself in ``[M]+.`` - and a neutral loss takes its whole mass off.

    :param row: The mechanism's row (:func:`~mascope_tools.composition.mechanism_notation.to_row`).
    :raises CompositionFinderException: A labelled isotope there is no mass
        for.
    :return: The mass shift in Da.
    """
    sign = 1 if row.operation == "add" else -1
    shift = sign * (_species_mass(row.species) - ELECTRON_MASS * row.species_charge)
    return shift - _species_mass(row.neutral_loss or "")


def parse_ionization(ionization_string: str) -> IonizationMechanism:
    """Parse an ionization mechanism, written in either notation.

    The standard adduct notation puts the ion's charge last: ``[M+H]+``
    protonates, ``[M-H]-`` deprotonates, ``[M+Br]-`` attaches bromide,
    ``[M-H]+`` removes a hydride and leaves the cation a charge-transfer
    source makes, and ``[M]+.`` / ``[M]-.`` are electron transfer. The legacy
    ``<operation><moiety><moiety charge>`` spelling of each (``+H+``, ``-H+``,
    ``+Br-``, ``-H-``, ``+``, ``-``) reads the same; see
    :mod:`mascope_tools.composition.mechanism_notation`.

    Read through the mechanism's row (``to_row``): the species is the
    formula, its charge the electrons the mass accounts for. A multimer
    (``[2M+H]+``), a charge above one (``[M+2H]2+``) and a neutral loss
    (``[M+H-H2O]+``, ``[M-H-H2O]-``) carry their molecule count, charge and
    loss, from which the mechanism's m/z of a neutral is
    ``(n * M + shift) / |z|`` (:meth:`IonizationMechanism.ion_mz`), ``shift``
    being :func:`mass_shift`.

    :param ionization_string: String representing the ionization mechanism.
    :type ionization_string: str
    :raises CompositionFinderException: If the ionization is unsupported.
    :return: Parsed IonizationMechanism object, carrying the string as given.
    :rtype: IonizationMechanism
    """
    ionization_string = ionization_string.strip()
    try:
        row = to_row(ionization_string)
    except MechanismNotationError as error:
        raise CompositionFinderException(
            f"Unsupported ionization mechanism: '{ionization_string}'. {error}"
        ) from error

    if not row.species:
        # Electron transfer: the electron's own mass, attached or removed.
        formula = ""
        mass = ELECTRON_MASS
    else:
        composition = parse_composition(_caret_labelled(row.species))
        formula = to_hill_order(composition)
        # The moiety's mass accounts for its own charge's electron - the
        # proton in "[M+H]+" and "[M-H]-", the bromide in "[M+Br]-". The ion
        # a removed proton leaves is the anion, one electron heavier than a
        # cation would be, and the ion a removed hydride leaves is the cation.
        mass = composition_mass(composition) - ELECTRON_MASS * row.species_charge

    loss = (
        parse_composition(_caret_labelled(row.neutral_loss))
        if row.neutral_loss
        else None
    )
    return IonizationMechanism(
        mascope_notation=ionization_string,
        addition=row.operation == "add",
        formula=formula,
        mass=mass,
        charge=row.ion_charge,
        multimer=row.multimer_n,
        neutral_loss=to_hill_order(loss) if loss else "",
        loss_mass=composition_mass(loss) if loss else 0.0,
    )


def parse_bool(val):
    """Parse a value into a boolean."""
    return str(val).lower() in ("1", "true", "yes", "on")


def parse_atom_count_ranges(count_ranges: str) -> list[Atom]:
    """Parse a string of element count ranges into a list of Atom objects.

    :param count_ranges: String containing element count ranges.
        e.g. "C0-30 H0-40 N0-3 O0-20 [18O]0-1 [13C]0-2"
    :type count_ranges: str
    :return: List of Atom objects.
    :rtype: list[Atom]
    """
    standard_pattern = re.compile(r"^([A-Z][a-z]?)(\d+)-(\d+)$")
    isotope_pattern = re.compile(r"^\[(\d+)([A-Z][a-z]?)\](\d+)-(\d+)$")
    legacy_isotope_pattern = re.compile(r"^[A-Z][a-z]?\[\d+\]\d+-\d+$")

    atoms = []
    tokens = count_ranges.split()
    for token in tokens:
        match = standard_pattern.fullmatch(token)
        if match:
            element, min_count, max_count = match.groups()
            symbol = element
            mass_formula = symbol
        else:
            match = isotope_pattern.fullmatch(token)
            if match:
                mass_number, element, min_count, max_count = match.groups()
                symbol = f"[{mass_number}{element}]"
                mass_formula = f"{element}[{mass_number}]"
            else:
                if legacy_isotope_pattern.fullmatch(token):
                    raise CompositionFinderException(
                        (
                            f"Invalid isotope format '{token}'. "
                            "Use bracket-first notation like '[15N]0-1'."
                        )
                    )
                raise CompositionFinderException(
                    f"Invalid element count range token '{token}'."
                )

        min_count_i = int(min_count)
        max_count_i = int(max_count)
        if min_count_i > max_count_i:
            raise CompositionFinderException(
                f"Invalid range '{token}': min count cannot exceed max count."
            )

        atoms.append(
            Atom(
                symbol=symbol,
                min_count=min_count_i,
                max_count=max_count_i,
                mass=calculate_mass(formula=mass_formula, charge=0),
            )
        )

    return atoms


def normalize_formula_with_isotopes(formula: str) -> str:
    """
    Normalize a chemical formula by removing explicit isotope notations.

    NOTE: This function does not combine isotopes with their non-isotopic counterparts,
    it simply removes the isotope brackets. Use `parse_composition` to get a combined composition
    if needed.

    Examples
    --------
    >>> normalize_formula_with_isotopes("HN^NO6")
    'HN^NO6'
    >>> normalize_formula_with_isotopes("[18O]C2H4^N")
    'OC2H4^N'
    >>> normalize_formula_with_isotopes("[18O]2C2H4^N")
    'O2C2H4^N'
    >>> normalize_formula_with_isotopes("C6H12O6")
    'C6H12O6'
    >>> normalize_formula_with_isotopes("[13C]C5[2H]H11[18O]O5")
    'CC5HH11OO5'
    >>> normalize_formula_with_isotopes("")
    ''

    :param formula: Chemical formula string, e.g. "[13C]H4[18O]"
    :type formula: str
    :return: Normalized formula string, e.g. "CH4O"
    :rtype: str
    """
    normalized_formula = re.sub(r"\[\d+([A-Za-z]+)\]", r"\1", formula)
    normalized_formula = re.sub(r"([A-Z][a-z]?)\[\d+\]", r"\1", normalized_formula)
    return normalized_formula


def until_stopped(
    rows: Iterable[int], should_stop: Callable[[], bool] | None
) -> Iterable[int]:
    """The rows a search still has to read, for as long as it is wanted.

    :param rows: The rows to hand on.
    :param should_stop: Asked before each row; None never stops.
    :raises CompositionSearchStopped: While iterating, once it answers True.
    :return: The same rows, in the same order.
    """
    if should_stop is None:
        return rows
    return _checked(rows, should_stop)


def _checked(rows: Iterable[int], should_stop: Callable[[], bool]) -> Iterable[int]:
    """:func:`until_stopped` with a check to make."""
    for row in rows:
        if should_stop():
            raise CompositionSearchStopped("The composition search was stopped")
        yield row
