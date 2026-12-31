"""
The figure route's work: a chart kind over a batch or a window, as a Figure
spec (``docs/dev/time_scopes.md``, section 4.4; ``docs/dev/visual_digest.md``,
section 2.8).

```mermaid
flowchart TD
  A[scope] --> B{range kind}
  B -- "range, now" --> C[501, the phase named]
  B -- "batch, window" --> D[the batch's samples]
  D --> E[narrowed: window, instrument, modes, polarity]
  E --> F[the two series, in process]
  F --> G[mascope_viz frame store]
  G --> H[the chart kind]
  H --> I[Figure spec and provenance]
```

The scope resolves to one batch's samples, narrowed to the window by each
sample's start (its file's start plus its own ``t0``) and to the scope's
instrument, modes and polarity. The batch's ion series (over the target
collections the caller may read) and its batch-peak series (off its live
ledger, when it has one) are read through the two compact series routes'
controllers, and ``mascope_viz.data.frame_store`` builds the store a chart
kind reads from them: the same tables a campaign store syncs, held in memory.
The chart kind runs in a worker thread, so a large batch does not hold the
event loop while pandas bins it.
"""

import asyncio
from importlib.metadata import version
from typing import Any

from mascope_backend.api.controllers.figures import batch_frames
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
)
from mascope_backend.api.models.figures import FigureBody
from mascope_backend.api.models.scope import NOT_SERVED, WindowRange
from mascope_backend.db import SampleBatch, User, async_session
from mascope_backend.provenance import build_provenance
from mascope_viz.charts import Figure, registry
from mascope_viz.data import BatchFrames, frame_store, narrow
from mascope_viz.errors import InvalidChart


#: The code a refusal of a scope kind no route serves yet carries.
NOT_SERVED_CODE = "scope_kind_not_served"

#: The code a refusal of a scope that holds no sample carries; what the chart
#: kind cannot draw carries the package's own (``InvalidChart.code``).
NO_SAMPLES_CODE = "scope_holds_no_samples"


def _refused(message: str, code: str, status_code: int, **detail: Any) -> ApiException:
    return ApiException(message, {"code": code, **detail}, status_code)


def not_served(kind: str) -> ApiException:
    """The 501 a scope kind no route serves yet is answered with."""
    return _refused(NOT_SERVED[kind], NOT_SERVED_CODE, 501, kind=kind)


async def _batch(sample_batch_id: str) -> SampleBatch:
    async with async_session() as session:
        batch = await session.get(SampleBatch, sample_batch_id)
    if batch is None:
        raise NotFoundException(f"Batch '{sample_batch_id}' not found")
    return batch


def _build(kind: str, store: Any, params: dict[str, Any], tz: str) -> Figure:
    """The chart kind over the store; what it cannot draw is the caller's
    to change, answered 422 with the kind's own reason."""
    try:
        return registry.get(kind).build(store, **params, tz=tz)
    except InvalidChart as e:
        # The package's own code (invalid_chart, unknown_species, ...) and
        # details (the parameter at fault, the nearest names)
        raise _refused(str(e), e.code, 422, kind=kind, **e.details()) from e


async def draw_figure(body: FigureBody, user: User) -> dict[str, Any]:
    """The figure *body* asks for, drawn for *user*, with its provenance.

    The caller has checked the user's access to the scope's batch.

    :raises ApiException: 501 for a range or now scope, 422 for a scope that
        holds no sample or a figure the chart kind cannot draw from it.
    :raises NotFoundException: The batch does not exist.
    """
    scope = body.scope
    window = scope.range
    if window.kind in NOT_SERVED:
        raise not_served(window.kind)
    # A batch or a window: both name their batch
    batch = await _batch(window.batch)
    start, end = (
        (window.t0, window.t1) if isinstance(window, WindowRange) else (None, None)
    )

    listed = await batch_frames.batch_samples(batch.sample_batch_id)
    samples = narrow(
        listed,
        start=start,
        end=end,
        instruments=scope.instruments,
        modes=scope.modes,
        polarity=scope.polarity,
    )
    if samples.empty:
        raise _refused(
            f"The scope holds no sample of batch '{batch.sample_batch_name}': "
            "widen the window, or name other instruments, modes or polarity.",
            NO_SAMPLES_CODE,
            422,
            kind=body.kind,
        )

    run = await batch_frames.ledger_run(batch.sample_batch_id)
    collections, unreadable = await batch_frames.readable_collections(
        batch.sample_batch_id, user
    )
    ions = await batch_frames.ion_series(batch.sample_batch_id, collections)
    points = anchors = None
    if run is not None:
        points, anchors = await batch_frames.peak_series(batch.sample_batch_id)
    mechanisms = await batch_frames.mechanism_names(
        set() if anchors is None else set(anchors["ionization_mechanism_id"].dropna())
    )
    store = frame_store(
        [
            BatchFrames(
                batch={"sample_batch_id": batch.sample_batch_id},
                samples=samples,
                ions=ions,
                points=points,
                anchors=anchors,
                run=run,
            )
        ],
        mechanisms=mechanisms,
        timezone=batch_frames.acquisition_zone(samples),
    )
    figure = await asyncio.to_thread(_build, body.kind, store, body.params, scope.tz)

    block = build_provenance(
        {"dataset_id": batch.dataset_id, "sample_batch_id": batch.sample_batch_id}
    )
    block["produced_with"]["mascope_viz_version"] = version("mascope_viz")
    context = figure.context
    provenance = {
        **block,
        "batch": {
            "sample_batch_id": batch.sample_batch_id,
            "sample_batch_name": batch.sample_batch_name,
        },
        "run": None
        if run is None
        else {
            "batch_peak_run_id": run["run_id"],
            "action": run["action"],
            "engine": run["engine"],
            "engine_version": run["engine_version"],
        },
        "scope": {
            "kind": window.kind,
            "t0": None if start is None else start.isoformat(),
            "t1": None if end is None else end.isoformat(),
            "n_samples": len(samples),
            "n_batch_samples": len(listed),
            "tz": context.tz,
        },
        "collections": {"read": len(collections), "unreadable": unreadable},
        "bin_width": context.cadence,
        "normalisation": context.normalise,
    }
    return {
        "message": (
            f"Drew {body.kind} over {len(samples)} sample"
            f"{'' if len(samples) == 1 else 's'} of batch '{batch.sample_batch_name}'"
        ),
        "data": {"figure": figure.to_dict(), "provenance": provenance},
    }
