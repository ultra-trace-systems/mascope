"""A TOF file's peak width and shape, from a neighbouring file where its own
spectrum cannot carry them.

The converter fits a file's instrument function (the width of its peaks
across m/z, and their shape) on the file's own strongest peaks. A TOF file
in an ambient or a zero mode rarely holds enough clean ones, and both ways
that ends are wrong: the fit fails, and the file is stored as a blank; or a
noise spike passes as a peak, the file gets a width narrower than any ion's,
and the detector lists noise. A TOF's peak width does not change within
minutes, and the files of its modes with calibrants carry a good fit. So
such a file takes the function of the nearest of them (MAS-1667):

- **The lender** is the nearest file of the same instrument and polarity,
  centre to centre, within ``TOF_TRANSFER_WINDOW_S``, that has a sample in an
  ionization mode with a calibration collection and an instrument function
  fitted on its own spectrum (``lender.find_lender``). A borrowed function is
  never lent on.
- **The choice** (:func:`choose_instrument_functions`): with no lender, the
  file's own fit, as always. With one, the lender's where the file's own fit
  failed, or where its width differs from the lender's by more than
  :data:`WIDTH_RATIO_LIMIT` times at any m/z of :data:`WIDTH_CHECK_MZ`;
  otherwise the file's own.
- **The record** of a borrowed function says so (:func:`borrowed_record`):
  the lender's file and instrument function, the time between the two files'
  centres, and why the file's own was not used. It is stored on the file's
  own instrument function row (``instrument_function.borrowed_from``), a copy
  of the lender's, so deleting the lender leaves it whole.

Between one file of a mode with calibrants and the nearest other within 30
minutes, the width at 60, 200 and 400 Th differed by more than 1.3 times in
0.3 % of one TOF's files and in none of four others' (site data read for the
brief), so the rule leaves the modes with calibrants alone.

Pure: the converter calls it on what the backend answered, and a script over
stored files on what it reads itself.
"""

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np

from mascope_signal.instrument_func.fit import resolution_function_of


#: How many times wider or narrower than the lender's a file's own width may
#: be, at any m/z of :data:`WIDTH_CHECK_MZ`, before the lender's is used.
WIDTH_RATIO_LIMIT = 1.3

#: The m/z [Th] the widths are compared at.
WIDTH_CHECK_MZ = (60.0, 200.0, 400.0)

#: Why a file took its lender's function: its own fit failed.
OWN_FIT_FAILED = "own_fit_failed"
#: Why a file took its lender's function: its own width differed too much.
WIDTH_DIFFERS = "width_differs"


@dataclass(frozen=True)
class Lender:
    """The file a TOF file may take its instrument function from."""

    sample_file_id: str
    filename: str
    instrument_function_id: str
    #: The lender's centre less the file's [s]: negative for an earlier one.
    gap_s: float
    #: The peak shape as stored: ``{"x": [...], "y": [...]}``.
    peakshape: dict
    #: The resolution function's coefficients as stored, ``[a, b]``.
    resolution_function: list[float]

    def to_dict(self) -> dict:
        """The lender as the backend answers it."""
        return {
            "sample_file_id": self.sample_file_id,
            "filename": self.filename,
            "instrument_function_id": self.instrument_function_id,
            "gap_s": self.gap_s,
            "peakshape": self.peakshape,
            "resolution_function": self.resolution_function,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Lender":
        """The lender of the backend's answer (:meth:`to_dict`)."""
        return cls(
            sample_file_id=data["sample_file_id"],
            filename=data["filename"],
            instrument_function_id=data["instrument_function_id"],
            gap_s=float(data["gap_s"]),
            peakshape={
                "x": [float(v) for v in data["peakshape"]["x"]],
                "y": [float(v) for v in data["peakshape"]["y"]],
            },
            resolution_function=[float(v) for v in data["resolution_function"]],
        )


def is_lendable(peakshape, resolution_function) -> bool:
    """Whether a stored instrument function can be lent: a peak shape of
    finite x and y of one length, and a TOF's two finite coefficients."""
    if not isinstance(peakshape, dict) or not isinstance(resolution_function, list):
        return False
    x, y = peakshape.get("x"), peakshape.get("y")
    if not isinstance(x, list) or not isinstance(y, list) or len(x) != len(y) or not x:
        return False
    values = [*x, *y, *resolution_function]
    return len(resolution_function) == 2 and all(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        for value in values
    )


@dataclass(frozen=True)
class InstrumentFunctions:
    """The instrument function a file's peaks are detected with."""

    #: ``{"x": ndarray, "y": ndarray}``, as a fit returns it.
    peakshape: dict
    #: Resolution as a function of m/z, as a fit returns it.
    resolution_function: Callable
    #: What the file's row records of a borrowed function
    #: (:func:`borrowed_record`); None for the file's own.
    borrowed_from: dict | None = None

    @property
    def detection(self) -> tuple[dict, Callable]:
        """The pair peak detection takes."""
        return self.peakshape, self.resolution_function


def lent_functions(lender: Lender) -> tuple[dict, Callable]:
    """The lender's peak shape and resolution function, as a fit returns them."""
    return (
        {
            "x": np.asarray(lender.peakshape["x"], dtype=float),
            "y": np.asarray(lender.peakshape["y"], dtype=float),
        },
        resolution_function_of(lender.resolution_function),
    )


def width_ratio(
    own: Callable, lent: Callable, mz: tuple[float, ...] = WIDTH_CHECK_MZ
) -> float:
    """How many times the two resolution functions' widths differ, at the m/z
    where they differ most.

    The width is ``m / R(m)``, so the ratio at one m/z is the two
    resolutions' ratio, taken the way round that is at least 1.

    :return: The largest ratio, infinite where either function gives no
        positive finite resolution at one of them.
    """
    at = np.asarray(mz, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        own_r = np.asarray(own(at), dtype=float)
        lent_r = np.asarray(lent(at), dtype=float)
    if not (
        np.all(np.isfinite(own_r))
        and np.all(np.isfinite(lent_r))
        and np.all(own_r > 0)
        and np.all(lent_r > 0)
    ):
        return math.inf
    ratio = own_r / lent_r
    return float(np.max(np.maximum(ratio, 1 / ratio)))


def borrowed_record(lender: Lender, reason: str, ratio: float | None) -> dict:
    """What a file's instrument function row says of a borrowed function.

    :param lender: The file it was taken from.
    :param reason: :data:`OWN_FIT_FAILED` or :data:`WIDTH_DIFFERS`.
    :param ratio: The file's own width against the lender's
        (:func:`width_ratio`), None where its own fit failed or the ratio is
        not finite.
    """
    return {
        "sample_file_id": lender.sample_file_id,
        "filename": lender.filename,
        "instrument_function_id": lender.instrument_function_id,
        "gap_s": lender.gap_s,
        "reason": reason,
        "width_ratio": ratio if ratio is not None and math.isfinite(ratio) else None,
    }


def choose_instrument_functions(
    own: tuple[dict, Callable] | None, lender: Lender | None
) -> InstrumentFunctions:
    """The instrument function a TOF file's peaks are detected with.

    :param own: The file's own fit, its peak shape and resolution function;
        None where the fit failed.
    :param lender: The file to borrow from (``lender.find_lender``), or None.
    :raises ValueError: With neither: the caller keeps what it did without a
        lender, which for a failed fit is to store the file as a blank.
    """
    if lender is None:
        if own is None:
            raise ValueError("No instrument function: the fit failed, and no lender")
        return InstrumentFunctions(*own)
    lent = lent_functions(lender)
    if own is None:
        return InstrumentFunctions(*lent, borrowed_record(lender, OWN_FIT_FAILED, None))
    ratio = width_ratio(own[1], lent[1])
    if ratio > WIDTH_RATIO_LIMIT:
        return InstrumentFunctions(*lent, borrowed_record(lender, WIDTH_DIFFERS, ratio))
    return InstrumentFunctions(*own)
