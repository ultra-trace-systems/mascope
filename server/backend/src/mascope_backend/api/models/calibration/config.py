"""
Calibration configuration settings.

Centralized configuration for calibration parameters and rules.
"""

import numpy as np
from pydantic import BaseModel


class CalibrationConfig(BaseModel):
    """
    Configuration settings for calibration parameters and rules.
    """

    DEFAULT_MATCH_SCORE_MIN: float = 0.0
    DEFAULT_PEAK_INTENSITY_MIN: float = 0.0
    DEFAULT_ISOTOPE_ABUNDANCE_MIN: float = 0.15

    # The brightest lines are the worst calibrants: an Orbitrap line that
    # carries a large share of the ion current reads high against the weaker
    # lines of its own file. Measured on the matched calibrants of the
    # assignment gate's Orbitrap files on two instruments, each line held
    # against the trend over m/z of its file's committed analytes (43
    # files): the 106 lines at or below 16 % of the TIC sit -1.0 to +0.7 ppm
    # from it, 0.3 ppm apart, and every line from 32 % up reads +0.6 to
    # +4.0 ppm above it (five lines on four sets, both instruments). The
    # knee lies between. The only lines in between are a bromide set's two
    # calibrants, at 13 to 24.6 % of the TIC file by file, which a lower cap
    # would leave out only to fit on them again (the fallback below). A cap
    # at 25 % would sit within half a point of them, so it sits at 28 %, in
    # the empty gap from 24.6 to 31.8 %, where no file's share falls. The two
    # instruments' bright lines do not tell them apart, so the cap is the
    # class's. A line's share is of the TIC of its own stream for a fit
    # stream by stream, of its polarity's for a fit of the file. TOF off:
    # unmeasured there. An absolute cap on a line's intensity has no default.
    #
    # A cap that leaves fewer calibrants than the fit needs is set aside and
    # the fit made on every line, as with no cap, the fit's record saying so:
    # a fit on the bright lines is the fit the file had before, and the
    # quality bar still judges it.
    ORBI_CALIBRANT_TIC_SHARE_MAX: float | None = 0.28
    TOF_CALIBRANT_TIC_SHARE_MAX: float | None = None
    DEFAULT_PEAK_INTENSITY_MAX: float | None = None

    # The offset the Orbitrap fit reports beside its factor, the
    # `ppm = factor + offset * 1000 / mz` line over the calibrants it kept,
    # is fitted only where those can tell the two terms apart: three lines
    # or more, so that one is left over to measure the line's scatter by,
    # and spread over m/z so that 1000 / mz differs by at least
    # ORBI_OFFSET_MIN_INVERSE_SPAN across them. That is where an offset of
    # 0.1 mDa, the size of the one measured on the sparse uronium set,
    # moves the error 0.3 ppm across the lines, which is their scatter
    # (above). Over a narrower span an offset reads as a factor.
    ORBI_OFFSET_MIN_LINES: int = 3
    ORBI_OFFSET_MIN_INVERSE_SPAN: float = 3.0

    # Pre-calibration m/z error above which the applied fit is reported as
    # acquisition-side drift: the software corrects it, but the instrument's
    # internal calibration is off and an operator should retune it. TOF mass
    # axes legitimately wander tens of ppm between retunings, so TOF files
    # get a far looser threshold than the Orbitrap-grade default.
    ACQUISITION_DRIFT_WARNING_PPM: float = 10.0
    TOF_ACQUISITION_DRIFT_WARNING_PPM: float = 50.0

    # How long a given drift warning stays suppressed after it fires. Drift is
    # a standing condition an operator resolves by retuning the instrument,
    # not an event per file: a busy instrument otherwise reports it on every
    # acquisition (one production Orbitrap logged it 172 times in 19 hours).
    # One reminder a day is enough to keep it visible until it is fixed.
    ACQUISITION_DRIFT_WARNING_INTERVAL_S: float = 24 * 60 * 60

    # Quality bar an applied fit must clear to be stored ``verified``, which
    # is what matching and peak assignment read as "this file's mass axis is
    # right". The m/z error tolerances below are the window calibrants are
    # matched in, not a quality bar: a fit can pass them and still leave the
    # axis a ppm or more out. What a bar below it does - warn or keep the
    # sample out of matching - is the deployment's ``calibration_quality_gate``.
    #
    # Measured on 60 days of production calibrations: Orbitrap fits on three
    # or more points sit well within 1 ppm unless their calibrants disagree,
    # and two calibrants that disagree by 2.5 ppm leave 1.27 ppm. TOF fits on
    # lower-resolution APi-TOFs leave 3-4 ppm as a matter of course, while the
    # broken TOF fits seen sat at 11 ppm and beyond. The TOF bound is read off
    # the fleet baseline (docs/dev/tof_calibration.md, section 2): per
    # instrument and mode the stored fits' error has a median of 0.5 to 3.8
    # ppm and an upper quartile of 4.5 ppm at most. The two noisiest modes, a
    # propylamine TOF and a bromide APi-TOF, spread by an interquartile range
    # of 1.6 ppm, which puts the upper fence of their own spread (Tukey's,
    # the upper quartile plus 1.5 times the range: Tukey, Exploratory Data
    # Analysis, 1977) at 6.6 and 6.9 ppm. A TOF fit past 7 ppm reads worse
    # than the noisiest instrument's own fits do.
    ORBI_MAX_POST_FIT_MZ_ERROR_PPM: float = 1.0
    TOF_MAX_POST_FIT_MZ_ERROR_PPM: float = 7.0
    # A fit on a single point zeroes its own residual, and two isotopes of one
    # ion agree with each other whatever peak they sit on, so such a fit says
    # nothing about whether it found the right peak. It is only trusted while
    # it moves the axis no further than LOW_POINT_MAX_AXIS_CORRECTION_PPM -
    # the Orbitrap drift-warning threshold. One-point fits are the norm for
    # narrow-range and EasyIC modes and correct a few ppm; the ones that
    # anchored to the wrong peak moved the axis 76-221 ppm. Two points from two
    # ions corroborate each other and are judged on their residual alone.
    MIN_VERIFIED_CALIBRATION_POINTS: int = 3
    LOW_POINT_MAX_AXIS_CORRECTION_PPM: float = 10.0
    # A stream of a stitched file fitted on too few calibrants to vouch for
    # its own correction (one point, or isotopes of one ion) is vouched for
    # by another stream of the file that can - calibrants from several ions,
    # clearing the bar on its own - when their corrections lie within this
    # of each other. Both then read the instrument's offset from the
    # acquisition axis in two scan ranges, which differ by about a ppm (0.1
    # to 0.8 ppm between the one-point and the several-point ranges of the
    # stitched files on an internal test deployment); twice the Orbitrap
    # residual bound leaves room for the error of both fits. A stream
    # anchored to a wrong peak lands tens of ppm from the others.
    STREAM_CORROBORATION_PPM: float = 2.0
    # A fit on MIN_VERIFIED_CALIBRATION_POINTS or more must also draw them
    # from this many ions, or it is one ion's isotopes agreeing with each
    # other.
    MIN_VERIFIED_CALIBRATION_IONS: int = 2
    # A TOF fit is judged on its points and ions by the model it fitted,
    # keyed by Tofwerk mode, in place of the two bounds above: it must keep
    # one calibrant more than the model has parameters, and draw them from
    # as many ions. A model passes through as many points as it has
    # parameters, whatever peaks they sit on, so only a point beyond them
    # can disagree with the rest. On a TOF a calibrant's place on the axis is
    # its ion: the two lines of a bromide ion, 2 Th apart, read the axis at
    # one place. So the two-parameter mode 0 needs three ions, and the
    # three-parameter mode 2 four: the model check of MAS-183 kept mode 2 on
    # most files of the fleet's propylamine TOF, on five. The node fits on no
    # fewer points than these (TOF_MINIMUM_CALIBRATION_POINTS); a record of a
    # mode not listed is held to the largest. A mode-2 fit whose p3 is the
    # instrument's fixed one (quality.model.fixed_p3) fits two terms, so it
    # is held to mode 0's.
    TOF_MIN_VERIFIED_CALIBRATION_POINTS: dict[int, int] = {0: 3, 2: 4}
    TOF_MIN_VERIFIED_CALIBRATION_IONS: dict[int, int] = {0: 3, 2: 4}
    # A TOF fit must keep at least this share of the distinct lines its
    # calibration collection offers above the abundance floor, None
    # disabling the check. A TOF axis read further off than the refine
    # window leaves the reagent lines without a peak near them, while lines
    # of sample ions among dense peaks each find a neighbour; three such
    # neighbours fit the two-parameter model with a small residual. On a
    # 60-day production replay a collection of 11 lines fitted that way kept
    # 3 or 4 of them (27-36 %), 230 ppm from the right fit, while the right
    # fits' lower quartile per instrument and mode kept 60-100 % of the
    # collection's lines. The replay recorded no per-file minimum, so a right
    # fit on few of a long collection's lines can fall below the bar too. A
    # collection of 7 lines or fewer cannot fall below it on the 3 points a
    # TOF fit needs. Conservative until the TOF thresholds are tuned.
    TOF_MIN_KEPT_LINE_SHARE: float | None = 0.4
    # A TOF fit is extrapolated past its calibrants when the file's strong
    # peaks reach further beyond the span of the lines it kept than this many
    # times the span's own width, at either end, None disabling the check.
    # Distances are on the square-root scale: the TOF index is linear in
    # sqrt(m/z), and the error of a line fitted on points over a width w
    # grows with the distance past them in units of w (the variance of a
    # predicted value: Draper and Smith, Applied Regression Analysis, 1998,
    # https://doi.org/10.1002/9781118625590).
    # From the plan's assessment and baseline (docs/dev/tof_calibration.md):
    # TOF H's old set on 41-148 Th, in files with strong peaks to about
    # 450 Th, read -10 to -21 ppm above 160 Th, 1.6 widths past 148 Th; its
    # corrected set on 41-228 Th, which holds there, reaches the same peaks
    # 0.7 widths past 228 Th, and the regression corpus's propylamine file,
    # with strong peaks to 611 Th, 1.1 widths past. Site B's nitrate sets on
    # 62-188 Th, in modes with strong peaks to 500-700 Th, reach 1.5 to 2.2
    # widths past. A limit of 1.25 lies between: the corrected set clears it
    # to 674 Th, the old one to 375 Th, a nitrate set to 441 Th. On the
    # corpus's fitted TOF files the lowest strong peaks lie at most 0.5
    # widths below the lowest line kept, so the low end raises it only for
    # a set whose lines all sit high.
    TOF_MAX_EXTRAPOLATION_SPANS: float | None = 1.25
    # The strong peaks of that check: of the fit's polarity, S/N at least
    # TOF_STRONG_PEAK_SNR (the plan's "strong peaks"), and the file's reach
    # read at the TOF_STRONG_PEAK_TAIL-th lowest and highest of them, so that
    # a stray peak or two at the end of the axis does not decide it: the
    # baseline took a mass band to hold strong peaks from five on.
    TOF_STRONG_PEAK_SNR: float = 20.0
    TOF_STRONG_PEAK_TAIL: int = 5
    # Summed calibrant intensity as a fraction of the mean TIC per scan, None
    # disabling the check. Off for both: in production it only ever flagged
    # fits that were otherwise healthy, down to 3e-5 on Orbitrap and 5e-7 on
    # TOF. Those were shares of the TIC summed over the file's scans, which
    # the share is no longer taken of: against the mean they are larger by
    # the file's number of scans, and a TOF one by a further 1 / the sample
    # interval in ns. A floor has to be read off fits made since.
    ORBI_MIN_CALIBRANT_TO_TIC: float | None = None
    TOF_MIN_CALIBRANT_TO_TIC: float | None = None

    # TOF calibration parameters
    TOF_MZ_ERROR_TOLERANCE: int = 15  # in ppm
    TOF_DEFAULT_REFINE_WINDOW: int = 100
    TOF_SNR_THRESHOLD: float = 10.0

    # The TOF node's search for its calibrants (``tof_calibrant_search``).
    # It does not look for a calibrant where the file's own axis puts it,
    # within the refine window, but for the axis on which the most calibrant
    # ions find a peak: the acquisition software's axis has been seen 14 to
    # about 245 ppm off on the fleet's TOFs, past the 100 ppm refine window,
    # and a fit on whatever then sat in the window was a fit on neighbours.
    #
    # Each line's candidates are the TOF_SEARCH_CANDIDATES most intense
    # peaks within TOF_SEARCH_WINDOW_PPM of where the file's axis puts it.
    # 500 ppm is twice the largest drift seen. A wider window reaches more
    # axes that weak peaks agree on by chance: on the regression corpus's
    # densest TOF file, a bromide and nitrate collection of 13 lines of six
    # ions, an axis 1,200 ppm off held five ions within 15 ppm at 2,000 ppm,
    # and one held four at 1,000 ppm, beating the right axis's three; at 500
    # ppm the right axis wins, and with its peaks taken away the best other
    # holds two. On the corpus's fitted TOF files a line's window held 1 to 5
    # peaks of S/N 10 or more, and the peak the node kept was always the most
    # intense of them: eight candidates is room, not a cut.
    TOF_SEARCH_WINDOW_PPM: float = 500.0
    TOF_SEARCH_CANDIDATES: int = 8
    # The search looks within TOF_SEARCH_NEAR_WINDOW_PPM first, the largest
    # drift seen, and takes the axis it finds there when at least
    # TOF_SEARCH_NEAR_MIN_IONS ions agree on it: two ions always make an axis,
    # so agreement starts at the third. Only when fewer do does it look to
    # TOF_SEARCH_WINDOW_PPM, and it takes the axis it finds there only when
    # that one holds more ions. Searched to 500 ppm at once, the drifting TOF's
    # 814 November nitrate files (MAS-951's prod job) gave five fits 380 to
    # 475 ppm from the file's stored fit, where an axis within 250 ppm held as
    # many ions, or one fewer. Within 250 ppm first, those five fit within 45
    # ppm of it, as most files of their day did; 806 of the 814 files take
    # the same peaks either way.
    TOF_SEARCH_NEAR_WINDOW_PPM: float = 250.0
    TOF_SEARCH_NEAR_MIN_IONS: int = 3
    # The overlap filter drops two peaks closer than one peak width, and on a
    # TOF it looks no further than this for the neighbour. A TOF peak is 110
    # to about 430 ppm wide on the fleet (resolving power 2,300 to 9,000);
    # up to node version 2 the filter only ever saw the peaks within the 100
    # ppm refine window of a line, so a neighbour further off never cost a
    # calibrant. Seen across the 500 ppm search window, one up to a peak
    # width off would: on the corpus a propylamine file lost its 287 Th line
    # to a neighbour 273 ppm off, and on the drifting TOF's first November
    # nitrate day the search kept TFA in 22 fits of 67, where matching within
    # the refine window had kept it in 33.
    TOF_OVERLAP_REACH_PPM: float = 100.0
    # An axis through two candidates is a hypothesis only while its slope
    # p1 lies within this share of the file's own: a drift of 300 ppm moves
    # p1 by 0.015 %, and two candidates of nearby lines can make an axis of
    # any slope.
    TOF_SEARCH_P1_PRIOR: float = 0.01
    # Axes that find a peak for as many ions within the residual tolerance
    # are told apart by how many ions find one within this share of it, 5
    # ppm at the default 15: as close as real calibrants sit to a good fit,
    # where peaks that line up by chance spread over the whole tolerance.
    TOF_SEARCH_TIGHT_SHARE: float = 1 / 3
    # A TOF file whose mode has no calibrants takes its calibration from the
    # nearest fitted files of its instrument and polarity within this many
    # seconds of it, centre to centre (``tof_calibration_transfer``). A
    # multi-scheme instrument changes mode within minutes, and its axis
    # drifts by a few ppm within a run; a file with no fitted neighbour this
    # close stays unfitted.
    TOF_TRANSFER_WINDOW_S: float = 1800.0

    # Orbi calibration parameters. The refine window must be wide enough to
    # contain the true calibrant centroid under a realistic instrument-side
    # calibration offset (offsets beyond 10 ppm occur in practice); when the
    # true centroid is outside the window, the only in-window candidates are
    # its FTMS sidelobes and the fit anchors to the wrong m/z.
    ORBI_MZ_ERROR_TOLERANCE: int = 5  # in ppm
    ORBI_DEFAULT_REFINE_WINDOW: int = 50
    ORBI_SNR_THRESHOLD: float = 50.0


# Global calibration configuration instance
calibration_config = CalibrationConfig()


def calibrants_over_cap(
    intensity,
    tic_share,
    tic_share_max: float | None,
    peak_intensity_max: float | None,
) -> np.ndarray:
    """Which calibrant lines are brighter than the cap allows.

    A line is over the cap when its share of the ion current exceeds
    ``tic_share_max`` or its intensity exceeds ``peak_intensity_max``: of the
    two, whichever leaves out more applies. A cap that is None leaves out
    nothing, and neither does a share or an intensity that is not known.
    The m/z calibration node leaves such lines out of its fit
    (``ORBI_CALIBRANT_TIC_SHARE_MAX`` says why), and the assignment engine's
    mass gate leaves them out of its anchors.

    :param intensity: Each line's intensity.
    :param tic_share: Each line's share of the ion current.
    :param tic_share_max: The largest share one line may carry, or None.
    :param peak_intensity_max: The largest intensity, or None.
    :return: True for each line over the cap.
    :rtype: np.ndarray
    """
    intensity = np.asarray(intensity, dtype=float)
    tic_share = np.asarray(tic_share, dtype=float)
    over = np.zeros(intensity.shape, dtype=bool)
    if tic_share_max is not None:
        over |= tic_share > tic_share_max
    if peak_intensity_max is not None:
        over |= intensity > peak_intensity_max
    return over
