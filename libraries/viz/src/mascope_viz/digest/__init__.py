"""Digests: a scope's charts drawn into one bundle directory
(``docs/dev/visual_digest.md``, section 2.6).

- :mod:`.model`: :class:`Digest`, :class:`Section` and :class:`Cover`, and
  the captions filled from a chart's summary alone.
- :mod:`.recipes`: the four recipes as data, ``campaign``, ``weekly``,
  ``qa`` and ``composition``, and :func:`digest`, which makes one's digest
  over a store.
- :mod:`.build`: :func:`build`, which draws a digest into a bundle:
  every figure in both forms and interactive, the frame behind each, its
  ``summary.json`` and ``manifest.json``, the authored findings, the
  report and the dashboard.
- :mod:`.pdf`, also ``report``: :func:`report.build <.pdf.build>`, which
  writes a bundle's ``report.pdf``.
- :mod:`.html`, also ``dashboard``: :func:`dashboard.build <.html.build>`,
  which writes a bundle's ``dashboard.html``.

::

    from mascope_viz import digest

    made = digest.digest("campaign", scope, store, {"species": "top:8"})
    bundle = digest.build(made, store, "digests")
    bundle.path, bundle.summary, bundle.failed
    digest.report.build(bundle, "again.pdf", dpi=100)
    digest.dashboard.build(bundle, "mail.html", static=True)
"""

from . import html, pdf
from . import html as dashboard
from . import pdf as report
from .build import Bundle, build
from .model import Cover, Digest, Section, caption, slug
from .recipes import RECIPES, Recipe, UnknownRecipe, digest


__all__ = [
    "RECIPES",
    "Bundle",
    "Cover",
    "Digest",
    "Recipe",
    "Section",
    "UnknownRecipe",
    "build",
    "caption",
    "dashboard",
    "digest",
    "html",
    "pdf",
    "report",
    "slug",
]
