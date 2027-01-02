"""The urea cluster-partner rule: a cluster's split settled by its ``[M+H]+`` partner.

On a uronium batch the urea cluster of X is also X + urea protonated, one ion,
so its split often stays open between exactly these two (peaky's contract,
§7.0, 11.24; ``clusterpartner`` at ``v0.11.0b1``). The rule settles it as the
cluster where all of these hold:

(a) X's ``[M+H]+`` pair reads 4b or better, and not by this pair: where a
    series put a competitor of it out while either of the two is an anchor
    through their own two routes, its level rests on them.
(b) The two co-vary beyond the run's common trend, at r 0.9 or more over 30
    spectra or more. The trend is read over :data:`TREND_MIN_IONS` ions or
    more: over fewer it is mostly the pair itself.
(c) The cluster passes its own tests: its neutral is plausible, no veto and no
    own line refutes it, and no own line its files could show is missing.
(d) No third decomposition is left.
(e) Y = X + urea has no evidence of its own: no committed ``[M+H]+``, and no
    committed row on another adduct that co-varies with the cluster at (b)'s r
    and spectra.

It is an overlay on the converged pass (:func:`with_partner`), so nothing else
reads a settled split: no anchor, no series exclusion, no other pair's level.
The correlation that settled the split counts once: on the settled row only
another partner's route is a fact.

Out of scope: a TOF (no route record reads a positive TOF), a composite profile
and ``[M+NH4]+``, which the amine gate decides.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Optional

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.level_rules import (
    FINAL_RUN,
    Level,
    Options,
    PairFacts,
    Split,
    competitors_left,
    decide,
    pin,
)
from mascope_tools.composition.amine_gate import PROTONATED, UREA_CLUSTER
from mascope_tools.composition.decompositions import same_channel
from mascope_tools.composition.route_fact import route_r
from mascope_tools.composition.utils import parse_composition


#: The ions the common trend is read over, at least (the contract's
#: ``CM_MIN_IONS``): with the pair's two alone every r is -1.
TREND_MIN_IONS = 10

#: The partner's levels that settle a cluster: 4b or better.
_PARTNER_LEVELS = frozenset({"2c", "3b", "3c", "4a", "4b"})

#: Urea, which Y holds over X.
_UREA = {"C": 1, "H": 4, "N": 2, "O": 1}


@dataclass(frozen=True)
class PartnerFacts:
    """What the rule reads of a cluster beside its own pair.

    :ivar partner_level: Its ``[M+H]+`` partner's level with the rule off (a),
        or None where the batch has no such pair.
    :ivar rests: Whether that level rests on this pair (a).
    :ivar r: The pair's r beyond the common trend (b), or None.
    :ivar spectra: The spectra that r is over.
    :ivar y_committed: Y = X + urea is committed as ``[M+H]+`` (e).
    :ivar y_covarying: Y is committed on another adduct, co-varying with the
        cluster at (b)'s r, bar and spectra (e).
    :ivar route: The cluster's route fact through another partner, or empty.
    """

    partner_level: Optional[str] = None
    rests: bool = False
    r: Optional[float] = None
    spectra: int = 0
    y_committed: bool = False
    y_covarying: bool = False
    route: str = ""


def _y_of(neutral: str) -> Optional[str]:
    """Y = X + urea, the covalent reading of a urea cluster of X."""
    try:
        counts = {
            str(element): int(n)
            for element, n in dict(parse_composition(str(neutral))).items()
            if int(n)
        }
    except Exception:  # noqa: BLE001 - a formula nothing reads has no Y
        return None
    if not counts:
        return None
    for element, n in _UREA.items():
        counts[element] = counts.get(element, 0) + n
    return "".join(
        f"{e}{counts[e] if counts[e] != 1 else ''}"
        for e in ("C", "H", *sorted(set(counts) - {"C", "H"}))
        if counts.get(e)
    )


def route_fact_text(record: Optional[dict], *, without: str = "") -> str:
    """A batch peak's route fact (§8) in words: the best of the routes that
    clear the run's bar and that nothing excludes. Empty where it has none.

    :param record: Its standing route record.
    :param without: The partner whose route is left out, by its adduct.
    """
    if not isinstance(record, dict) or not record.get("fact"):
        return ""
    held = [
        route
        for route in record.get("routes") or []
        if isinstance(route, dict)
        and route.get("clears")
        and not route.get("exclusions")
        and not (
            without and same_channel(str(route.get("partner_adduct") or ""), without)
        )
    ]
    if not held:
        return "" if without else "two routes co-vary above the run's bar"
    best = max(held, key=lambda route: route.get("r") or 0.0)
    return (
        f"two routes co-vary above the run's bar: {best.get('adduct')} and "
        f"{best.get('partner_adduct')} at r {best.get('r'):.2f} over "
        f"{best.get('n_spectra')} spectra (bar {best.get('bar')})"
    )


def partner_facts(
    index: int,
    pairs: Sequence[PairFacts],
    levels: Sequence[Level],
    residuals: Mapping[Hashable, Mapping[str, float]],
    route: Optional[dict],
    options: Options = FINAL_RUN,
    *,
    anchors: frozenset[int] = frozenset(),
) -> Optional[PartnerFacts]:
    """What the rule reads of one pair of a batch; None for a pair it does not
    read.

    :param index: The pair's index.
    :param pairs: The batch's pairs.
    :param levels: Their levels as the converged pass reads them.
    :param residuals: Each committed pair's trace beyond the common trend
        (``route_fact.common_trend_residuals``), by (neutral, adduct).
    :param route: The pair's route record, which keeps its r with each other
        route of its neutral.
    :param anchors: The pairs that pass reads through two routes, by index.
    """
    pair = pairs[index]
    if not pair.uronium or pair.tof or not same_channel(pair.adduct, UREA_CLUSTER):
        return None
    partner_level, rests = None, False
    for k, (other, level) in enumerate(zip(pairs, levels)):
        if other.neutral == pair.neutral and same_channel(other.adduct, PROTONATED):
            partner_level = level.level
            # With no competitor left at 4b or better, one the tests leave
            # went out by a series.
            rests = bool(anchors & {index, k}) and bool(competitors_left(other)[0])
    r, spectra = None, 0
    for entry in (route or {}).get("routes") or []:
        if isinstance(entry, dict) and same_channel(
            str(entry.get("partner_adduct") or ""), PROTONATED
        ):
            r, spectra = entry.get("r"), int(entry.get("n_spectra") or 0)
    read = isinstance(r, (int, float)) and math.isfinite(r)
    y = _y_of(pair.neutral)
    of_y = [other for other in pairs if y is not None and other.neutral == y]
    return PartnerFacts(
        partner_level=partner_level,
        rests=rests,
        r=r if read and len(residuals) >= TREND_MIN_IONS else None,
        spectra=spectra,
        y_committed=any(same_channel(other.adduct, PROTONATED) for other in of_y),
        y_covarying=any(
            _co_vary(residuals, pair, other, options)
            for other in of_y
            if not same_channel(other.adduct, PROTONATED)
        ),
        route=route_fact_text(route, without=PROTONATED),
    )


def _co_vary(
    residuals: Mapping[Hashable, Mapping[str, float]],
    a: PairFacts,
    b: PairFacts,
    options: Options,
) -> bool:
    """Whether two pairs co-vary beyond the common trend at the rule's bar."""
    found = route_r(
        residuals,
        (a.neutral, a.adduct),
        (b.neutral, b.adduct),
        min_spectra=options.cluster_partner_min_points,
    )
    return found.r is not None and found.r >= options.cluster_partner_min_r


def settle(
    facts: PairFacts, partner: PartnerFacts, options: Options = FINAL_RUN
) -> Optional[Split]:
    """The split of a urea cluster the rule settles (the module's docstring,
    (a) to (e)), or None where it does not."""
    if not options.cluster_partner or facts.tof or not facts.uronium:
        return None
    if not same_channel(facts.adduct, UREA_CLUSTER):
        return None
    split = pin(facts)
    if split.pinned or facts.ion_only:
        return None
    others = [r for r in split.live if not r.committed]
    if len(others) != 1 or not same_channel(others[0].adduct, PROTONATED):
        return None
    if partner.partner_level not in _PARTNER_LEVELS or partner.rests:
        return None
    if partner.r is None or partner.r < options.cluster_partner_min_r:
        return None
    if partner.spectra < options.cluster_partner_min_points:
        return None
    plausible = any(r.committed for r in split.live)
    if not plausible or facts.vetoes or facts.contradicted or facts.missing_lines:
        return None
    if partner.y_committed or partner.y_covarying:
        return None
    return Split(
        True,
        f"cluster partner: its [M+H]+ partner reads {partner.partner_level} and "
        f"co-varies beyond the common trend at r {partner.r:.2f} over "
        f"{partner.spectra} spectra; the covalent reading {others[0].text} has no "
        f"evidence of its own",
        live=tuple(r for r in split.live if r.committed),
    )


def with_partner(
    facts: PairFacts,
    level: Level,
    partner: Optional[PartnerFacts],
    options: Options = FINAL_RUN,
    *,
    series_out: frozenset[str] = frozenset(),
) -> Level:
    """A level with the rule applied over it: only where the open split is the
    row's one hold (it reads 4c, split open). The pair that settled the split
    is no second fact of the row; a route through another partner still is."""
    if partner is None or level.level != scale.LEVEL_4C or facts.ion_only:
        return level
    settled = settle(facts, partner, options)
    if settled is None:
        return level
    return decide(
        replace(facts, route=partner.route),
        options,
        series_out=series_out,
        split=settled,
    )


__all__ = [
    "TREND_MIN_IONS",
    "PartnerFacts",
    "partner_facts",
    "route_fact_text",
    "settle",
    "with_partner",
]
