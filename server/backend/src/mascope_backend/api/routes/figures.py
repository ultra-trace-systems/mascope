"""
The figure route: a chart kind of the visual digests over a scope, returned
as its Figure spec (``docs/dev/time_scopes.md``, section 4.4, and
``docs/dev/visual_digest.md``, section 2.8).
"""

from fastapi import APIRouter, Depends

from mascope_backend.api.controllers.figures import draw_figure, not_served
from mascope_backend.api.lib.api_features import api_route
from mascope_backend.api.models.figures import FigureBody, FigureResponse
from mascope_backend.api.models.scope import NOT_SERVED
from mascope_backend.api.new.auth.dependencies import current_active_user
from mascope_backend.api.new.workspaces.dependencies import check_batch_access
from mascope_backend.db import User


figures_router = APIRouter(prefix="/api/figures", tags=["Figures"])


@figures_router.post("", response_model=FigureResponse)
@api_route(token_access=True)
async def draw_figure_route(
    body: FigureBody, user: User = Depends(current_active_user)
) -> FigureResponse:
    """
    Draw a chart kind over a scope and return its Figure spec.

    Takes a chart kind (``species_series``, ``diurnal`` or ``period_boxes``),
    a scope and the kind's parameters, and answers the Figure spec (version 1)
    with its binned data, as ``mascope_viz`` builds it, beside a provenance
    block: the deployment and the Mascope, engine and ``mascope_viz``
    versions, the dataset and batch, the batch's ledger run and engine, the
    scope's window and sample count, the bin width and the normalisation.
    Every renderer of the spec draws it: the web app's, and the matplotlib
    and plotly ones of ``mascope_viz.render``.

    A ``batch`` scope draws every sample of its batch; a ``window`` scope the
    samples whose start (the file's start plus the sample's own ``t0``) falls
    in ``[t0, t1)``. The scope's ``instruments``, ``modes`` and ``polarity``
    narrow them further. The series are the two compact series routes'
    (``POST /api/match/records/ion/series`` over the batch's target
    collections the caller may read, ``POST /api/batch-peaks/records/series``
    off its live ledger), read in process. A ``range`` or ``now`` scope is
    answered 501 until the phase that serves it ships.

    :param body: The chart kind, the scope and the kind's parameters.
    :type body: FigureBody
    :param user: The current authenticated user. Requires the guest role in
        the scope's batch's workspace.
    :type user: User
    :return: The Figure spec and its provenance.
    :rtype: FigureResponse
    """
    if body.scope.range.kind in NOT_SERVED:
        raise not_served(body.scope.range.kind)
    await check_batch_access(body.scope.range.batch, user, "guest")
    result = await draw_figure(body, user)
    return FigureResponse.model_validate(result)
