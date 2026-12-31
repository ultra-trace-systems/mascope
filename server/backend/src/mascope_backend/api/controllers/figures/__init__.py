"""The figure route's controller: a chart kind of the visual digests over a
batch or a window scope, returned as its Figure spec
(``docs/dev/time_scopes.md``, section 4.4)."""

from mascope_backend.api.controllers.figures.figure_controller import (
    draw_figure,
    not_served,
)


__all__ = ["draw_figure", "not_served"]
