"""
A Mascope server in a dict, for the toolkit's hermetic tests.

The toolkit reads through a real ``MascopeClient``; only ``requests`` is
replaced, by :class:`FakeAPI`, which answers the routes the toolkit reads
with the answers a demo stack gave to them (``recorded_api.json``: trimmed
to twelve peaks and a few points, names and files replaced). From those it
builds a small workspace whose names are chosen to test matching::

    Workspace A (editor)        Workspace B (guest)
      Dataset "Campaign (2026)"
        Batch "Blank (A)"            Blank 1
        Batch "Spring 2026"          Sample 1, Sample 2, Sample 3 (unmatched)
        Batch "Spring 2026 repeat"   Sample 1
      Dataset "Calibration runs"
        Batch "Calibration"          Cal_1
    Collections: "Organic acids" (Workspace A; Blank (A), Spring 2026),
                 "Calibrants" (global; Calibration)
    Ionization modes: "Bromide" (every sample but these three), none
                      (Blank 1), "Retired" (a system mode; Sample 3), and
                      one no listing has (Spring 2026 repeat's Sample 1)

Every sample answers the match route with the recorded tree of CH2O2,
HNO3 and C6H12O6 (the formulas asked for of those three), refuses a
formula of the elements in :data:`UNREADABLE`, a numeric mass and bracket
isotope notation as the server does (only the first by name), and answers
any other formula with nothing; the mass query answers with its
recorded candidates whatever is asked.

The world is the fake's own (:attr:`FakeAPI.datasets` and the rest), so the
write routes the plans apply through change it: a dataset, batch or sample
move (a moved sample is made anew under another ID, as the server makes it), a
collection's create and its batches-only update, and the matching runs and
saves. Nothing is locked unless a test puts its ID in
:attr:`FakeAPI.locked`, and the user's role in each workspace is
:attr:`FakeAPI.roles`'.
"""

import copy
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import requests

from mascope_ai import Session, Toolkit


RECORDED = json.loads((Path(__file__).parent / "recorded_api.json").read_text())

#: The scans each recorded sample averages. A peak list and a match tree read
#: off an Orbitrap store that keeps scan counts carry, per peak, how many of
#: them hold it (``n_scans``) and how many those are (``n_scans_total``). The
#: recording's demo stack predates the counts, so the fake adds them as such
#: a store serves them (:attr:`FakeAPI.scan_counts`): from each peak's
#: sparsity, on a tree line only where the line has a peak, and on a read
#: over a time range, a stage's, as null for both.
SCANS = 4

DATASETS = {"d1": "Campaign (2026)", "d2": "Calibration runs"}
BATCHES = {
    "b1": ("d1", "Blank (A)"),
    "b2": ("d1", "Spring 2026"),
    "b3": ("d1", "Spring 2026 repeat"),
    "b4": ("d2", "Calibration"),
}
SAMPLES = {
    "s11": ("b1", "Blank 1"),
    "s21": ("b2", "Sample 1"),
    "s22": ("b2", "Sample 2"),
    "s23": ("b2", "Sample 3"),
    "s31": ("b3", "Sample 1"),
    # A name made of the characters of an ID, as most real names are
    "s41": ("b4", "Cal_1"),
}
#: Samples whose matching has not run.
UNMATCHED = {"s23"}
#: Text no formula has: the match route refuses a formula containing it.
UNREADABLE = "Qq"
#: The server's refusals that name no formula (validate_compound_formula).
NUMERIC_MASS = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
BRACKET_ISOTOPE = re.compile(r"\[\d+[A-Za-z]|[A-Za-z]\[\d+\]")
MASS_REFUSED = (
    "Mass-based target compounds are no longer supported; provide a "
    "chemical formula (e.g. 'C6H12O6'), not a numeric mass."
)
ISOTOPE_REFUSED = (
    "Explicit isotope notation is not allowed for target compounds; "
    "isotopes are generated from the formula. Give the unlabelled "
    "composition (e.g. 'C6H12O6'), or use a caret isotope such as "
    "'^N' when the compound really is a labelled reagent."
)
#: The ionization modes: adopted ones, and those listed only with
#: ``include_system`` (a mode the server stopped adopting).
MODES = [
    {
        "ionization_mode_id": "im-x",
        "ionization_mode_name": "Bromide",
        "ionization_mode_polarity": "-",
        # [M+Br]- and [M+Br2]- in the recorded mechanisms, and one there is not
        "ionization_mechanism_ids": ["4Qcgr7rPeNL", "MVtf9Vz9M8F", "gone"],
        "system": False,
    },
    {
        "ionization_mode_id": "im-old",
        "ionization_mode_name": "Retired",
        "ionization_mode_polarity": "+",
        "ionization_mechanism_ids": ["c7ytTMLixvs"],  # [M+H]+
        "system": True,
    },
]
#: Each sample's ionization mode where it is not the recorded one (im-x):
#: no mode, one listed only with the system modes, and one no listing has.
SAMPLE_MODES = {"s11": None, "s23": "im-old", "s31": "im-unlisted"}
COLLECTIONS = {
    "c1": ("ws1", "Organic acids", ["b1", "b2"]),
    "c2": (None, "Calibrants", ["b4"]),
}


def _envelope(data: Any, **extra: Any) -> dict[str, Any]:
    return {"message": "ok", "data": data, **extra}


class FakeAPI:
    """Stands in for ``requests.get`` and ``requests.post`` under the SDK.

    :ivar calls: Each request, as ``(method, path, params, body)``.
    :ivar failures: ``(method, path regex, params) -> HTTP status`` to
        answer with instead, set through :meth:`fail`. The route runs first,
        as when an answer is lost after the server acted.
    :ivar refusals: ``[method, path regex, status, times left]``: answered
        before the route runs, as a rate limit is, set through
        :meth:`refuse`.
    :ivar peak_copies: How many copies of the recorded peak list each
        sample answers with (each copy's peaks with IDs of their own), to
        make loads as large as a test needs.
    :ivar left_out: ``(params, count)``: a peak read whose query has the
        *params* given warns that *count* peaks were left out, or with
        *count* None answers as a server up to 1.10.1 does when it left out
        every peak, set through :meth:`leave_out`.
    :ivar scan_counts: Whether a peak list and a match tree carry the scan
        counts (:data:`SCANS`), as a store detected since they were kept
        does; False answers as one detected before them.
    :ivar no_series: Sample ID -> the IDs of its peaks with no time series,
        set through :meth:`drop_series`: a time-ranged peak read leaves them
        out and warns how many, and a time-series request computes one
        (or, while ``bulk`` is True, as many as it names). A
        peak read with an m/z range keeps the peaks within it.
    :ivar bulk: Whether the server has the route that computes many time
        series in one request; False answers it with a 404, as a server that
        predates it does.
    :ivar datasets: Dataset ID -> ``[name, workspace ID]``.
    :ivar batches: Batch ID -> ``(dataset ID, name)``.
    :ivar samples: Sample ID -> ``(batch ID, name)``.
    :ivar collections: Collection ID -> ``(workspace ID, name, batch IDs)``.
    :ivar descriptions: Collection ID -> its description, where a test set
        one (None otherwise).
    :ivar compounds: Collection ID -> its compound records, where a test set
        them or a plan created the collection; every other collection
        answers with thirty made-up compounds.
    :ivar roles: Workspace ID -> the user's role there (``my_role``).
    :ivar locked: The IDs of the datasets, batches and samples locked.
    :ivar types: Dataset or batch ID -> its type, where it is not the
        recorded row's (``ACQUISITION``).
    :ivar before_write: Called with ``(method, path, body)`` before a write
        route changes anything: a test changes the world underneath there.
    :ivar write_headers: The headers of each request sent through
        ``requests.request``, as the SDK sends its writes.
    """

    def __init__(self):
        self.calls: list[tuple[str, str, dict[str, Any], Any]] = []
        self.failures: list[tuple[str, re.Pattern, dict[str, Any], int]] = []
        self.refusals: list[list[Any]] = []
        self.peak_copies = 1
        self.scan_counts = True
        self.left_out: list[tuple[dict[str, Any], int | None]] = []
        self.no_series: dict[str, set[str]] = {}
        self.bulk = True
        self.datasets = {d: [name, "ws1"] for d, name in DATASETS.items()}
        self.batches = dict(BATCHES)
        self.samples = dict(SAMPLES)
        self.collections = {
            c: (ws, name, list(batches))
            for c, (ws, name, batches) in COLLECTIONS.items()
        }
        self.descriptions: dict[str, str] = {}
        self.compounds: dict[str, list[dict[str, Any]]] = {}
        self.roles = {"ws1": "editor", "ws2": "guest"}
        self.locked: set[str] = set()
        self.types: dict[str, str] = {}
        self.before_write = None
        self.write_headers: list[dict[str, str]] = []

    def fail(
        self,
        method: str,
        path: str,
        status: int,
        params: dict[str, Any] | None = None,
    ) -> None:
        """Answer requests whose path fully matches regex *path*, and whose
        query has the *params* given, with *status*."""
        self.failures.append((method, re.compile(path), dict(params or {}), status))

    def refuse(
        self, method: str, path: str, status: int, times: int | None = None
    ) -> None:
        """Answer requests whose path fully matches regex *path* with
        *status* before the route runs, so nothing changes: the next *times*
        of them, or every one when None."""
        self.refusals.append([method, re.compile(path), status, times])

    def leave_out(
        self, count: int | None, params: dict[str, Any] | None = None
    ) -> None:
        """Have peak reads whose query has the *params* given warn, as the
        server does of a time-ranged read, that *count* peaks without a
        computed time series were left out of them; *count* None, answer
        with no peak and no warnings list at all, as an older server does."""
        self.left_out.append((dict(params or {}), count))

    def drop_series(self, sample_id: str, below_mz: float | None = None) -> set[str]:
        """Leave the peaks of *sample_id* (those under m/z *below_mz*, when
        given) without a time series, as on a sample never matched; their
        IDs."""
        data = self._peaks(sample_id)["data"]
        dropped = {
            peak_id
            for peak_id, mz in zip(data["peak_id"], data["mz"])
            if below_mz is None or mz < below_mz
        }
        self.no_series[sample_id] = set(dropped)
        return dropped

    def writes(self) -> list[tuple]:
        """Every request that was not a GET."""
        return [call for call in self.calls if call[0] != "GET"]

    def requests_to(self, path: str, method: str = "GET") -> list[tuple]:
        return [
            call
            for call in self.calls
            if call[0] == method and re.fullmatch(path, call[1])
        ]

    # --- the wire ------------------------------------------------------------

    def get(self, url: str, params=None, **kwargs) -> requests.Response:
        return self._answer("GET", url, params, None)

    def post(self, url: str, json=None, params=None, **kwargs) -> requests.Response:
        return self._answer("POST", url, params, json)

    def request(
        self, method: str, url: str, json=None, params=None, headers=None, **kwargs
    ) -> requests.Response:
        self.write_headers.append(dict(headers or {}))
        return self._answer(method.upper(), url, params, json)

    def _answer(self, method, url, params, body) -> requests.Response:
        path = url.split("/api/", 1)[1]
        params = dict(params or {})
        self.calls.append((method, path, params, body))
        for refusal in self.refusals:
            refuse_method, pattern, refuse_status, times = refusal
            if refuse_method == method and pattern.fullmatch(path) and times != 0:
                if times is not None:
                    refusal[3] = times - 1
                return self._response(
                    url, refuse_status, {"error": "refused by the test"}
                )
        status, payload = self._route(method, path, params, body)
        for fail_method, pattern, fail_params, fail_status in self.failures:
            if (
                fail_method == method
                and pattern.fullmatch(path)
                and fail_params.items() <= params.items()
            ):
                status, payload = fail_status, {"error": "refused by the test"}
        return self._response(url, status, payload)

    @staticmethod
    def _response(url: str, status: int, payload: Any) -> requests.Response:
        response = requests.Response()
        response.status_code = status
        response.url = url
        response._content = json.dumps(payload).encode()
        response.headers["Content-Type"] = "application/json"
        return response

    # --- the server ----------------------------------------------------------

    def _route(self, method, path, params, body) -> tuple[int, Any]:
        parts = path.split("/")
        if method in ("PATCH", "DELETE") or (method == "POST" and self._is_write(path)):
            if self.before_write is not None:
                self.before_write(method, path, body)
            return self._write(method, path, body)
        if method == "POST":
            if re.fullmatch(r"match/aggregate/(sample|batch)/\w+", path):
                return 200, self._aggregate(parts[2], parts[3])
            if re.fullmatch(r"samples/\w+/peaks/timeseries", path):
                return 200, self._timeseries(parts[1], body)
            if self.bulk and re.fullmatch(
                r"samples/\w+/peaks/timeseries/compute", path
            ):
                return 200, self._compute_timeseries(parts[1], body)
            if re.fullmatch(r"match/aggregate/sample/\w+/compounds", path):
                return self._match(parts[3], body)
            if path == "cheminfo/mz/query":
                return 200, RECORDED["mz_query"]
            return 404, {"error": "no route"}
        if path == "workspaces":
            workspaces = copy.deepcopy(RECORDED["workspaces"])
            for row in workspaces["data"]:
                row["my_role"] = self.roles.get(row["workspace_id"])
            return 200, workspaces
        if re.fullmatch(r"workspaces/\w+/datasets", path):
            rows = [
                self._dataset(d)
                for d, (_, ws) in self.datasets.items()
                if ws == parts[1]
            ]
            return 200, _envelope(rows, results=len(rows))
        if path == "sample/batches":
            rows = [
                {
                    **RECORDED["batch_row"],
                    "sample_batch_id": b,
                    "sample_batch_name": name,
                    "dataset_id": d,
                    "locked": int(b in self.locked),
                    "sample_batch_type": self.types.get(
                        b, RECORDED["batch_row"]["sample_batch_type"]
                    ),
                }
                for b, (d, name) in self.batches.items()
                if d == params.get("dataset_id")
            ]
            return 200, _envelope(rows, results=len(rows))
        if path == "samples":
            rows = [
                self._sample(s)
                for s, (b, _) in self.samples.items()
                if b == params.get("sample_batch_id")
            ]
            return 200, _envelope(rows, results=len(rows))
        if re.fullmatch(r"samples/\w+", path):
            if parts[1] not in self.samples:
                # As the server answers anyone but a superuser: it cannot
                # tell whose workspace a sample that does not exist is in
                return 403, {"error": "Forbidden"}
            return 200, _envelope(self._sample(parts[1]))
        if re.fullmatch(r"samples/\w+/peaks", path):
            peaks = self._peaks(parts[1], ranged="t_min" in params)
            self._narrow(peaks, parts[1], params)
            for left_params, count in self.left_out:
                if not left_params.items() <= params.items():
                    continue
                if count is None:
                    peaks.pop("warnings", None)
                    peaks["data"] = {key: [] for key in peaks["data"]}
                else:
                    peaks["warnings"] = [
                        *peaks["warnings"],
                        f"{count} peak(s) were excluded because their timeseries "
                        "have not been computed yet. A peak's timeseries is "
                        "computed when it is first requested (POST /api/samples/"
                        "{sample_item_id}/peaks/timeseries); repeat this request "
                        "afterwards to include them.",
                    ]
            return 200, peaks
        if re.fullmatch(r"samples/\w+/spectrum", path):
            return 200, RECORDED["spectrum"]
        if path == "ionization_mechanisms":
            return 200, RECORDED["ionization_mechanisms"]
        if path == "ionization/modes":
            system = params.get("include_system") == "true"
            rows = [
                {k: v for k, v in mode.items() if k != "system"}
                for mode in MODES
                if system or not mode["system"]
            ]
            return 200, _envelope(rows, results=len(rows))
        if path == "provenance":
            return 200, RECORDED["provenance"]
        if path == "target/collections":
            rows = [
                self._collection(c)
                for c, (ws, _, batches) in self.collections.items()
                if (
                    ws is None
                    or "workspace_id" not in params
                    or ws == params["workspace_id"]
                )
                and (
                    "sample_batch_id" not in params
                    or params["sample_batch_id"] in batches
                )
            ]
            return 200, _envelope(rows, results=len(rows))
        if re.fullmatch(r"target/collections/\w+", path):
            if parts[2] not in self.collections:
                return 404, {"error": "Target collection not found"}
            return 200, _envelope(self._collection(parts[2], full=True))
        return 404, {"error": "no route"}

    # --- the writes ------------------------------------------------------------

    _WRITES = (
        r"workspaces/\w+/datasets/\w+/move",
        r"sample/batches/\w+/move",
        r"sample/items/move",
        r"target/collections",
        r"match/aggregate/(sample|batch)/\w+/(save|resave)",
    )

    def _is_write(self, path: str) -> bool:
        return any(re.fullmatch(pattern, path) for pattern in self._WRITES)

    def _write(self, method, path, body) -> tuple[int, Any]:
        parts = path.split("/")
        if method == "POST" and re.fullmatch(r"workspaces/\w+/datasets/\w+/move", path):
            dataset = self.datasets.get(parts[3])
            if dataset is None or dataset[1] != parts[1]:
                return 404, {"error": "Dataset not found"}
            dataset[1] = body["target_workspace_id"]
            return 200, _envelope(self._dataset(parts[3]))
        if method == "POST" and re.fullmatch(r"sample/batches/\w+/move", path):
            # As the server moves a batch: in place, under its own ID
            if parts[2] not in self.batches:
                return 404, {"error": "Sample batch not found"}
            self.batches[parts[2]] = (body["dataset_id"], self.batches[parts[2]][1])
            return 200, _envelope({"sample_batch_id": parts[2], **body})
        if method == "POST" and path == "sample/items/move":
            # As the server moves a sample: anew in the batch, under a new ID
            for sample_id in body["sample_item_ids"]:
                _, name = self.samples.pop(sample_id)
                self.samples[f"{sample_id}m"] = (body["sample_batch_id"], name)
            return 200, {"message": "Moving samples", "process_id": "pr-move"}
        if method == "POST" and path == "target/collections":
            new = f"c{len(self.collections) + 1}"
            self.collections[new] = (
                body.get("workspace_id"),
                body["target_collection_name"],
                list(body.get("sample_batch_ids") or ()),
            )
            if body.get("target_collection_description") is not None:
                self.descriptions[new] = body["target_collection_description"]
            # As the server makes the compounds: those named by ID are the
            # records that exist, the rest created anew
            known = {
                c["target_compound_id"]: c
                for cid in self.collections
                for c in self._compounds(cid)
            }
            self.compounds[new] = [
                known.get(i, {"target_compound_id": i, "target_compound_formula": "?"})
                for i in body.get("target_compound_ids") or ()
            ] + [
                {
                    "target_compound_id": f"{new}-tc{n}",
                    "target_compound_formula": c.get("target_compound_formula"),
                    "target_compound_name": c.get("target_compound_name", ""),
                }
                for n, c in enumerate(body.get("target_compounds_create") or (), 1)
            ]
            return 200, _envelope(self._collection(new))
        if method == "PATCH" and re.fullmatch(r"target/collections/\w+", path):
            workspace, name, _ = self.collections[parts[2]]
            self.collections[parts[2]] = (
                workspace,
                name,
                list(body["sample_batch_ids"]),
            )
            return 200, _envelope(self._collection(parts[2]))
        if method == "POST" and re.fullmatch(
            r"match/aggregate/(sample|batch)/\w+/(save|resave)", path
        ):
            return 200, {"status": "success", "message": f"Matches {parts[4]}d"}
        return 404, {"error": "no route"}

    def _aggregate(self, scope: str, scope_id: str) -> dict[str, Any]:
        samples = (
            [s for s, (b, _) in self.samples.items() if b == scope_id]
            if scope == "batch"
            else [scope_id]
        )
        return _envelope(
            {
                "match_ions": [
                    {"sample_item_id": s} for s in samples for _ in range(3)
                ],
                "match_compounds": [{"sample_item_id": s} for s in samples],
                "match_collections": [{"sample_item_id": s} for s in samples],
                "match_samples": [{"sample_item_id": s} for s in samples],
            }
        )

    def _dataset(self, dataset_id: str) -> dict[str, Any]:
        name, workspace = self.datasets[dataset_id]
        return {
            **RECORDED["dataset_row"],
            "dataset_id": dataset_id,
            "dataset_name": name,
            "workspace_id": workspace,
            "locked": int(dataset_id in self.locked),
            "dataset_type": self.types.get(
                dataset_id, RECORDED["dataset_row"]["dataset_type"]
            ),
        }

    def _sample(self, sample_id: str) -> dict[str, Any]:
        batch, name = self.samples[sample_id]
        record = {
            **copy.deepcopy(RECORDED["sample_row"]),
            "sample_item_id": sample_id,
            "sample_item_name": name,
            "sample_batch_id": batch,
            "locked": int(sample_id in self.locked),
        }
        if sample_id in SAMPLE_MODES:
            record["ionization_mode_id"] = SAMPLE_MODES[sample_id]
        if sample_id in UNMATCHED:
            record["match"] = {**record["match"], "match_sample_id": None}
        return record

    def _peaks(self, sample_id: str, ranged: bool = False) -> dict[str, Any]:
        recorded = RECORDED["peaks"]["data"]
        data: dict[str, Any] = {}
        for key, value in recorded.items():
            if not isinstance(value, list):
                data[key] = value
                continue
            copies = []
            for n in range(self.peak_copies):
                if key == "peak_id":
                    copies += [f"{sample_id}-{n}-{peak}" for peak in value]
                else:
                    copies += copy.deepcopy(value)
            data[key] = copies
        if self.scan_counts and ranged:
            data["n_scans"] = data["n_scans_total"] = None
        elif self.scan_counts:
            data["n_scans"] = [round((1 - s) * SCANS) for s in data["sparsity"]]
            data["n_scans_total"] = [SCANS] * len(data["peak_id"])
        return {**RECORDED["peaks"], "results": len(data["peak_id"]), "data": data}

    def _narrow(self, peaks: dict[str, Any], sample_id: str, params) -> None:
        """Keep in a peak read *peaks* those within its m/z range, and in a
        time-ranged one those with a time series (:attr:`no_series`)."""
        data = peaks["data"]
        low = float(params.get("mz_min", float("-inf")))
        high = float(params.get("mz_max", float("inf")))
        dropped = self.no_series.get(sample_id, set()) if "t_min" in params else set()
        in_range = [i for i, mz in enumerate(data["mz"]) if low <= mz <= high]
        keep = [i for i in in_range if data["peak_id"][i] not in dropped]
        if len(keep) == len(data["peak_id"]):
            return
        for key, value in data.items():
            if isinstance(value, list):
                data[key] = [value[i] for i in keep]
        peaks["results"] = len(keep)
        left = len(in_range) - len(keep)
        if left:
            peaks["warnings"] = [
                *peaks["warnings"],
                f"{left} peak(s) were excluded because their timeseries have "
                "not been computed yet.",
            ]

    def _match(self, sample_id: str, body: dict[str, Any]) -> tuple[int, Any]:
        if sample_id not in self.samples:
            return 403, {"error": "Forbidden"}
        formulas = body["target_compound_formulas"]
        for formula in formulas:
            if NUMERIC_MASS.fullmatch(formula.strip()):
                reason = MASS_REFUSED
            elif BRACKET_ISOTOPE.search(formula):
                reason = ISOTOPE_REFUSED
            elif UNREADABLE in formula:
                reason = (
                    f"Formula '{formula}' contains an unknown element or is "
                    "not a valid chemical formula."
                )
            else:
                continue
            return 422, {
                "error": (
                    f"Validation error on route POST /api/match/aggregate/"
                    f"sample/{sample_id}/compounds. Value error, {reason}"
                ),
                "detail": {"error_id": "e1"},
            }
        wanted = [" ".join(formula.split()) for formula in formulas]
        recorded = {
            compound["target_compound_formula"]: compound
            for compound in RECORDED["match_compounds"]["data"]
        }
        data = [copy.deepcopy(recorded[f]) for f in wanted if f in recorded]
        for compound in data if self.scan_counts else []:
            for ion in compound["children"]:
                for line in ion["children"]:
                    count = SCANS if line["sample_peak_id"] else None
                    line["n_scans"] = line["n_scans_total"] = count
        return 200, {**RECORDED["match_compounds"], "data": data}

    def _compute_timeseries(
        self, sample_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        asked = set(body["peak_ids"])
        new = asked & self.no_series.get(sample_id, set())
        self.no_series.get(sample_id, set()).difference_update(new)
        return _envelope(
            {
                "requested": len(asked),
                "computed": len(new),
                "already_computed": len(asked) - len(new),
                "not_found": [],
            }
        )

    def _timeseries(self, sample_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self.no_series.get(sample_id, set()).discard(body.get("peak_id"))
        return {
            **RECORDED["timeseries"],
            "data": {**RECORDED["timeseries"]["data"], "peak_id": body["peak_id"]},
        }

    def _compounds(self, collection_id: str) -> list[dict[str, Any]]:
        if collection_id in self.compounds:
            return self.compounds[collection_id]
        return [
            {
                "target_compound_id": f"tc{i}",
                "target_compound_formula": f"C{i}H{2 * i}O2",
                "target_compound_name": f"compound {i}",
            }
            for i in range(1, 31)
        ]

    def _collection(self, collection_id: str, full: bool = False) -> dict[str, Any]:
        workspace, name, batches = self.collections[collection_id]
        record: dict[str, Any] = {
            "target_collection_id": collection_id,
            "target_collection_name": name,
            "target_collection_description": self.descriptions.get(collection_id),
            "target_collection_type": "CALIBRANTS" if workspace is None else "TARGETS",
            "workspace_id": workspace,
        }
        if full:
            compounds = self._compounds(collection_id)
            record.update(
                target_compounds=compounds,
                target_compounds_count=len(compounds),
                sample_batches=[
                    {
                        "dataset_id": self.batches[b][0],
                        "sample_batch_id": b,
                        "sample_batch_name": self.batches[b][1],
                    }
                    for b in batches
                ],
                sample_batches_count=len(batches),
            )
        return record


@pytest.fixture
def api(monkeypatch) -> FakeAPI:
    from mascope_sdk import _http

    fake = FakeAPI()
    monkeypatch.setattr(_http.requests, "get", fake.get)
    monkeypatch.setattr(_http.requests, "post", fake.post)
    monkeypatch.setattr(_http.requests, "request", fake.request)
    # The SDK backs off between attempts at a transient failure
    monkeypatch.setattr(_http.time, "sleep", lambda seconds: None)
    return fake


@pytest.fixture
def kit(api, tmp_path, monkeypatch) -> Iterator[Toolkit]:
    from mascope_sdk import MascopeClient

    # A load never prompts; were it to, the test fails here
    def no_prompt(*args):
        raise AssertionError("the toolkit asked for confirmation")

    monkeypatch.setattr("builtins.input", no_prompt)
    empty_env = tmp_path / ".env"
    empty_env.write_text("")
    client = MascopeClient(
        url="http://mascope.test",
        access_token="token",
        workspace="Workspace A",
        env_file=empty_env,
        service_name="ai-agent",
    )
    yield Toolkit(client, session=Session("test", root=tmp_path / "sessions"))
    _drop_the_sdks_log_handler()


def _drop_the_sdks_log_handler() -> None:
    """Undo the loguru handler a MascopeClient adds, and the SDK's note of it.

    The SDK remembers its handler's ID and removes it by that ID when the
    next client is made. A test elsewhere in the library run that removes
    every loguru handler would leave that ID stale, and the next client made
    would fail - in another library's tests.
    """
    from loguru import logger

    from mascope_sdk import client as sdk_client

    if sdk_client._log_handler_id is not None:
        try:
            logger.remove(sdk_client._log_handler_id)
        except ValueError:
            pass
        sdk_client._log_handler_id = None


def pytest_terminal_summary(terminalreporter) -> None:
    """The golden questions' report after a run on a demo stack
    (``test_ai_golden.py``): what the tool surface answered, and what it
    cannot."""
    golden = sys.modules.get("ai_golden")
    if golden is not None and golden.OUTCOMES:
        terminalreporter.section("golden questions")
        terminalreporter.write_line(golden.Report(golden.OUTCOMES).table())
