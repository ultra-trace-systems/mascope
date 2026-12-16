"""How many structures a neutral formula permits, by enumeration.

Peaky's level 2c is a level-4a reading whose neutral formula permits a single
structure, shown by enumeration and never by judgement (its contract,
``docs/EVIDENCE_LEVELS.md`` section 7.2, at ``v0.11.0b1``). This module is that
enumeration, written to the contract's rules: a fact of the formula alone,
which reads no spectrum and decides no level. Mascope's own design note is
``docs/dev/assignment_levels.md`` ("The fact map", step 3).

The rules (:data:`ENUM_RULES`, a closed list; every structure that passes them
counts):

1. A closed-shell neutral with no charges: the bond orders of every atom sum to
   one of its valences (:data:`VALENCES`). H and F are end atoms, each bonded
   to one other atom; every other atom is a node of the graph, and two nodes
   share at most one bond, of order 1 to 3.
2. The molecule is connected.
3. A halogen node above valence 1 (Cl, Br or I in an iodate, a chlorate) bonds
   only O and F, so it carries no H. N, P and S take their higher valences with
   any neighbour: counting too many structures can only withhold 2c.
4. No O-O bond, unless the formula permits no structure without one (H2O2):
   then the structures with O-O bonds are counted. This is what makes H2SO4
   single, beside its valence-correct peroxide HOOS(O)OH.
5. Structures are counted up to isomorphism (atoms of one element are
   interchangeable), so stereoisomers and conformers are one structure.

A formula with more than :data:`MAX_NODES` nodes, an element outside
:data:`VALENCES`, a labelled atom other than 15N, or more than
:data:`MAX_STRUCTURES` structures is not enumerated, and says why. A 15N label
(``[15N]``, or the labelled reagent's ``^N``) is read as N: a label changes no
structure.

The search places bonds node by node, so a node's bonds are all known once its
turn is over, and the node is checked then: some valence must still be open to
it, the end atoms the finished nodes need must still fit the formula's, and no
group of finished nodes may be cut off from the rest. Before it starts, a
formula is ruled out whose valences cannot pair up (every element's valences
share a parity) or whose end atoms outnumber what a connected molecule leaves
room for; and a halogen bonds above valence 1 only where O and F can make that
valence up, and never once it bonds another node than O.
Each finished graph is taken in canonical form: its nodes sorted into classes
by a colour refinement (element, end atoms, then the neighbours' classes, as
Weisfeiler and Leman 1968 refine a graph), and the smallest bond list over the
orderings within the classes is its key. Pure Python, no chemistry toolkit.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from functools import lru_cache

from mascope_tools.composition.utils import parse_formula_tokens


#: The rules this module counts by, versioned. Recorded with each count: a
#: count is only comparable with another made under the same rules.
ENUM_RULES = (
    "enum-rules 1 (valences, connected, hypervalent halogen on O/F only, "
    "no O-O unless none without)"
)

#: Each element's valences: an atom's bond orders sum to one of them.
VALENCES: dict[str, tuple[int, ...]] = {
    "C": (4,),
    "N": (3, 5),
    "O": (2,),
    "S": (2, 4, 6),
    "P": (3, 5),
    "Si": (4,),
    "B": (3,),
    "Cl": (1, 3, 5, 7),
    "Br": (1, 3, 5, 7),
    "I": (1, 3, 5, 7),
    "H": (1,),
    "F": (1,),
}

#: The end atoms: monovalent, bonded to one node each.
END_ATOMS = frozenset({"H", "F"})

#: The halogens that may be nodes, and above valence 1 bond only O and F.
HALOGENS = frozenset({"Cl", "Br", "I"})

#: The most nodes (atoms other than H and F) a formula is enumerated with.
MAX_NODES = 6

#: The most structures counted; past it a formula is not enumerated.
MAX_STRUCTURES = 50

#: The labelled atoms read as their element: the 15N label only.
LABELS = {"[15N]": "N", "^N": "N"}

#: The highest bond order between two nodes.
_MAX_ORDER = 3

_TOKENS = re.compile(r"(\[\d+[A-Z][a-z]?\]|\^?[A-Z][a-z]?)(\d*)")


@dataclass(frozen=True)
class StructureCount:
    """How many structures a neutral formula permits under :data:`ENUM_RULES`.

    :param count: The structures counted; None where the formula was not
        enumerated (:attr:`reason`). Zero where no closed-shell structure
        passes the rules.
    :param peroxide: Whether the structures counted hold O-O bonds, because
        none without one passes the rules (rule 4).
    :param reason: Why the formula was not enumerated, or None.
    """

    count: int | None
    peroxide: bool = False
    reason: str | None = None

    @property
    def enumerated(self) -> bool:
        """Whether the formula was enumerated."""
        return self.count is not None

    @property
    def single(self) -> bool:
        """Whether the formula permits exactly one structure: 2c's fact."""
        return self.count == 1

    @property
    def text(self) -> str:
        """The count as a sentence: the record's text."""
        if self.count is None:
            return f"not enumerated: {self.reason}"
        if self.count == 0:
            return "no closed-shell structure (enumeration)"
        noun = "structure" if self.count == 1 else "structures"
        note = ", a peroxide: none without O-O" if self.peroxide else ""
        return f"{self.count} {noun} (enumeration{note})"


def _node_counts(formula: str) -> tuple[dict[str, int] | None, str | None]:
    """A formula's atoms by element, the 15N label read as N; or why not."""
    text = formula.strip()
    tokens = _TOKENS.findall(text)
    if not text or "".join(symbol + count for symbol, count in tokens) != text:
        return None, f"the formula {formula!r} does not parse"
    counts: dict[str, int] = {}
    for symbol, number in parse_formula_tokens(text).items():
        if not number:
            continue
        element = LABELS.get(symbol, symbol)
        if element.startswith(("[", "^")):
            return None, f"a labelled atom other than 15N ({symbol})"
        counts[element] = counts.get(element, 0) + number
    outside = sorted(element for element in counts if element not in VALENCES)
    if outside:
        return None, f"an element outside the enumeration ({', '.join(outside)})"
    if not counts:
        return None, f"the formula {formula!r} holds no atom"
    return counts, None


@lru_cache(maxsize=4096)
def count_structures(formula: str) -> StructureCount:
    """How many structures a neutral formula permits, by enumeration.

    Counted exactly up to :data:`MAX_STRUCTURES`; past it, or past
    :data:`MAX_NODES` nodes, or with an atom the rules do not cover, the
    formula is not enumerated and the result says why.

    :param formula: A neutral formula, as Mascope writes one (``H2SO4``,
        ``C2HF3O2``, ``H[15N]O3``).
    :return: The count, and whether it holds peroxides.
    """
    counts, reason = _node_counts(formula)
    if counts is None:
        return StructureCount(None, reason=reason)
    nodes = sorted(
        (element for element, n in counts.items() if element not in END_ATOMS),
        key=lambda element: (VALENCES[element][-1], element),
        reverse=True,
    )
    nodes = [element for element in nodes for _ in range(counts[element])]
    if len(nodes) > MAX_NODES:
        return StructureCount(
            None,
            reason=f"{len(nodes)} non-terminal atoms, more than {MAX_NODES}",
        )
    hydrogens, fluorines = counts.get("H", 0), counts.get("F", 0)
    found = _structures(tuple(nodes), hydrogens, fluorines, peroxide=False)
    peroxide = False
    if not found:
        found = _structures(tuple(nodes), hydrogens, fluorines, peroxide=True)
        peroxide = bool(found)
    if len(found) > MAX_STRUCTURES:
        return StructureCount(None, reason=f"more than {MAX_STRUCTURES} structures")
    return StructureCount(len(found), peroxide=peroxide)


def _structures(
    nodes: tuple[str, ...], hydrogens: int, fluorines: int, *, peroxide: bool
) -> set[tuple]:
    """The canonical keys of the structures the rules permit, up to one past
    :data:`MAX_STRUCTURES`.

    :param nodes: The nodes' elements.
    :param hydrogens: The H end atoms.
    :param fluorines: The F end atoms.
    :param peroxide: Whether O-O bonds are allowed (rule 4).
    """
    ends = hydrogens + fluorines
    n = len(nodes)
    if n == 0:
        # End atoms alone: one bond between two of them (H2, HF, F2).
        return {("ends", hydrogens, fluorines)} if ends == 2 else set()
    if (sum(VALENCES[element][0] % 2 for element in nodes) + ends) % 2:
        # Every element's valences share a parity, so the valences sum to the
        # parity of the odd-valence nodes; with the end atoms that sum is twice
        # the bond orders between nodes, which is even.
        return set()
    found: set[tuple] = set()
    if n == 1:
        _place_ends(nodes, [0], {}, hydrogens, fluorines, found)
        return found
    search = _Search(nodes, hydrogens, fluorines, peroxide, found)
    if ends > sum(search.most) - 2 * (n - 1):
        # A connected molecule holds at least n - 1 bonds between its nodes.
        return found
    search.place(0)
    return found


class _Search:
    """The bond-by-bond search of one formula's graphs, pairs of nodes taken in
    order, so node i holds all its bonds once its pair with the last node is
    placed."""

    def __init__(
        self,
        nodes: tuple[str, ...],
        hydrogens: int,
        fluorines: int,
        peroxide: bool,
        found: set[tuple],
    ) -> None:
        n = len(nodes)
        self.nodes, self.n, self.peroxide, self.found = nodes, n, peroxide, found
        self.hydrogens, self.fluorines = hydrogens, fluorines
        self.ends = hydrogens + fluorines
        oxygens = nodes.count("O")
        # The most each node can bond the other nodes with, and its valence at
        # most, which also counts the end atoms it carries: a halogen that
        # cannot bond above valence 1 stays there.
        self.top = [_top_valence(element, oxygens, fluorines) for element in nodes]
        self.most = [
            1 if element in HALOGENS and self.top[i] == 1 else VALENCES[element][-1]
            for i, element in enumerate(nodes)
        ]
        self.pairs = [(i, j) for i in range(n) for j in range(i + 1, n)]
        self.held = [0] * n
        # A halogen bonded to a node other than O, which rule 3 holds at 1.
        self.pinned = [False] * n
        self.bonds: dict[tuple[int, int], int] = {}
        # The end atoms the finished nodes need at least, and take at most.
        self.span = [0, 0]

    def admits(self, i: int, j: int, order: int) -> bool:
        """Whether a bond of ``order`` between nodes ``i`` and ``j`` keeps
        each within its valences and a halogen within rule 3."""
        if not self.peroxide and self.nodes[i] == "O" and self.nodes[j] == "O":
            return False
        held, top = self.held, self.top
        if held[i] + order > top[i] or held[j] + order > top[j]:
            return False
        for own, other in ((i, j), (j, i)):
            if self.nodes[own] in HALOGENS:
                if self.pinned[own]:
                    return False
                if self.nodes[other] != "O" and held[own] + order > 1:
                    return False
        return True

    def room(self, i: int) -> tuple[int, int] | None:
        """The fewest and the most end atoms a finished node can take, or None
        where no valence is open to it or it is a lone node (rule 2)."""
        held = self.held[i]
        spare = [v - held for v in VALENCES[self.nodes[i]] if v >= held]
        if not spare or held == 0:
            return None
        return spare[0], spare[-1]

    def descend(self, k: int, finished: int) -> None:
        """Go on to pair ``k`` with node ``finished`` holding all its bonds."""
        own = self.room(finished)
        if own is None:
            return
        span = self.span
        span[0] += own[0]
        span[1] += own[1]
        unfinished = sum(
            self.most[i] - self.held[i] for i in range(finished + 1, self.n)
        )
        if span[0] <= self.ends <= span[1] + unfinished and _can_join(
            self.n, self.bonds, finished
        ):
            self.place(k)
        span[0] -= own[0]
        span[1] -= own[1]

    def place(self, k: int) -> None:
        """Every bond order of pair ``k`` in turn, then the pairs after it."""
        if len(self.found) > MAX_STRUCTURES:
            return
        if k == len(self.pairs):
            if _connected(self.n, self.bonds):
                _place_ends(
                    self.nodes,
                    self.held,
                    self.bonds,
                    self.hydrogens,
                    self.fluorines,
                    self.found,
                )
            return
        i, j = self.pairs[k]
        for order in range(_MAX_ORDER + 1):
            if order and not self.admits(i, j, order):
                break
            pins = self._bond(i, j, order)
            if j == self.n - 1:
                # Node i's last pair: its bonds are all placed.
                self.descend(k + 1, i)
            else:
                self.place(k + 1)
            self._unbond(i, j, order, pins)

    def _bond(self, i: int, j: int, order: int) -> tuple[int, ...]:
        """Place a bond, and the halogens it pins at valence 1 (rule 3)."""
        if not order:
            return ()
        pins = tuple(
            own
            for own, other in ((i, j), (j, i))
            if self.nodes[own] in HALOGENS and self.nodes[other] != "O"
        )
        for own in pins:
            self.pinned[own] = True
        self.held[i] += order
        self.held[j] += order
        self.bonds[(i, j)] = order
        return pins

    def _unbond(self, i: int, j: int, order: int, pins: tuple[int, ...]) -> None:
        if not order:
            return
        for own in pins:
            self.pinned[own] = False
        self.held[i] -= order
        self.held[j] -= order
        del self.bonds[(i, j)]


def _top_valence(element: str, oxygens: int, fluorines: int) -> int:
    """The most a node of ``element`` can bond the other nodes with.

    A halogen above valence 1 bonds only O, each O by at most a double bond,
    and carries F alone beside them (rule 3): where the O and F atoms cannot
    make up a valence of 3, it stays at valence 1.
    """
    if element in HALOGENS:
        if 2 * oxygens + fluorines < 3:
            return 1
        return max(1, min(VALENCES[element][-1], 2 * oxygens))
    return VALENCES[element][-1]


def _can_join(n: int, bonds: dict[tuple[int, int], int], finished: int) -> bool:
    """Whether the molecule can still be connected once nodes up to
    ``finished`` hold all their bonds: no group of those nodes is cut off from
    the rest (rule 2)."""
    if finished == n - 1:
        return True
    neighbours: list[set[int]] = [set() for _ in range(n)]
    for i, j in bonds:
        neighbours[i].add(j)
        neighbours[j].add(i)
    seen: set[int] = set()
    for start in range(finished + 1):
        if start in seen:
            continue
        group, todo = {start}, [start]
        while todo:
            for other in neighbours[todo.pop()] - group:
                group.add(other)
                todo.append(other)
        seen |= group
        if max(group) <= finished:
            return False
    return True


def _connected(n: int, bonds: dict[tuple[int, int], int]) -> bool:
    """Whether the nodes form one molecule (rule 2)."""
    neighbours: list[set[int]] = [set() for _ in range(n)]
    for i, j in bonds:
        neighbours[i].add(j)
        neighbours[j].add(i)
    seen, todo = {0}, [0]
    while todo:
        for other in neighbours[todo.pop()] - seen:
            seen.add(other)
            todo.append(other)
    return len(seen) == n


def _place_ends(
    nodes: tuple[str, ...],
    held: list[int],
    bonds: dict[tuple[int, int], int],
    hydrogens: int,
    fluorines: int,
    found: set[tuple],
) -> None:
    """Every way to put the end atoms on a finished graph's nodes, each
    structure added to ``found`` by its canonical key."""
    n = len(nodes)
    bonded_to = [
        [nodes[j if i == a else a] for (a, j) in bonds if i in (a, j)] for i in range(n)
    ]
    # Each node's choices: (its valence, the end atoms it takes).
    choices: list[list[tuple[int, int]]] = []
    for i, element in enumerate(nodes):
        options = []
        for valence in VALENCES[element]:
            if valence < held[i]:
                continue
            if element in HALOGENS and valence > 1:
                # Rule 3: a hypervalent halogen bonds only O and F.
                if any(other != "O" for other in bonded_to[i]):
                    continue
            options.append((valence, valence - held[i]))
        choices.append(options)
    ends = hydrogens + fluorines
    for picked in itertools.product(*choices):
        if sum(spare for _, spare in picked) != ends:
            continue
        hypervalent = [
            nodes[i] in HALOGENS and valence > 1
            for i, (valence, _) in enumerate(picked)
        ]
        for split in _fluorine_splits(
            [spare for _, spare in picked], hypervalent, fluorines
        ):
            end_atoms = tuple((picked[i][1] - split[i], split[i]) for i in range(n))
            found.add(_canonical(nodes, bonds, end_atoms))
            if len(found) > MAX_STRUCTURES:
                return


def _fluorine_splits(spare: list[int], hypervalent: list[bool], fluorines: int):
    """Every way to put the F atoms on nodes with room, a hypervalent halogen
    taking F only (rule 3: it carries no H)."""
    n = len(spare)
    split = [0] * n

    def put(i: int, left: int):
        if i == n:
            if left == 0:
                yield tuple(split)
            return
        if hypervalent[i]:
            if spare[i] > left:
                return
            split[i] = spare[i]
            yield from put(i + 1, left - spare[i])
            return
        for f in range(min(left, spare[i]) + 1):
            split[i] = f
            yield from put(i + 1, left - f)

    yield from put(0, fluorines)


def _canonical(
    nodes: tuple[str, ...],
    bonds: dict[tuple[int, int], int],
    end_atoms: tuple[tuple[int, int], ...],
) -> tuple:
    """A structure's canonical key: alike for two structures exactly when they
    are isomorphic.

    The nodes are sorted into classes no isomorphism can change (colour
    refinement: element and end atoms, then the classes of the neighbours over
    each bond order, until the classes stop splitting), and the key is the
    smallest (labels, bond list) over the orderings within each class. The
    labels and the bond list spell the whole structure, so two keys are alike
    only for isomorphic structures; and an isomorphism maps classes onto
    classes, so isomorphic structures reach the same smallest key.
    """
    n = len(nodes)
    neighbours: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for (i, j), order in bonds.items():
        neighbours[i].append((j, order))
        neighbours[j].append((i, order))
    label = [(nodes[i], end_atoms[i]) for i in range(n)]
    colour = _ranks(label)
    while True:
        signature = [
            (colour[i], tuple(sorted((colour[j], order) for j, order in neighbours[i])))
            for i in range(n)
        ]
        refined = _ranks(signature)
        if len(set(refined)) == len(set(colour)):
            break
        colour = refined
    classes: dict[int, list[int]] = {}
    for i in range(n):
        classes.setdefault(colour[i], []).append(i)
    groups = [classes[c] for c in sorted(classes)]
    best = None
    for orders in itertools.product(*(itertools.permutations(g) for g in groups)):
        order = [i for group in orders for i in group]
        position = {old: new for new, old in enumerate(order)}
        bond_list = tuple(
            sorted(
                (min(position[i], position[j]), max(position[i], position[j]), o)
                for (i, j), o in bonds.items()
            )
        )
        if best is None or bond_list < best:
            best = bond_list
    return (tuple(label[i] for group in groups for i in group), best)


def _ranks(values: list) -> list[int]:
    """Each value's rank among the distinct values: a colour."""
    order = {value: rank for rank, value in enumerate(sorted(set(values)))}
    return [order[value] for value in values]


__all__ = [
    "ENUM_RULES",
    "END_ATOMS",
    "HALOGENS",
    "LABELS",
    "MAX_NODES",
    "MAX_STRUCTURES",
    "VALENCES",
    "StructureCount",
    "count_structures",
]
