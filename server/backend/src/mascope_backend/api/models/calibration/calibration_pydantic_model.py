from datetime import datetime as dt
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, computed_field, model_validator

from mascope_backend.api.lib.datetimes import as_utc
from mascope_backend.api.models.base_pydantic_model import QueryParamsModel
from mascope_backend.api.models.calibration.config import (
    calibrants_over_cap,
    calibration_config,
)


class GetMzCalibrationQueryParams(QueryParamsModel):
    sample_item_id: str | None = Field(
        None,
        description="Sample item ID to fetch m/z calibration for.",
    )
    instrument: str | None = Field(
        None,
        description="Instrument name to query for its last m/z calibration.",
    )

    @model_validator(mode="after")
    def check_sample_item_id_or_instrument(self) -> "GetMzCalibrationQueryParams":
        """Validate exactly one of sample_item_id or instrument is provided."""
        if not self.sample_item_id and not self.instrument:
            raise ValueError(
                "Specify a sample item ID or an instrument name "
                "to search for m/z calibration."
            )
        if self.sample_item_id and self.instrument:
            raise ValueError(
                "Specify only one: either a sample item ID "
                "or an instrument name, not both."
            )
        return self


class CalibrationTrendQueryParams(QueryParamsModel):
    instrument: str = Field(
        ...,
        description="The TOF instrument, by its name as its files spell it.",
    )
    polarity: Literal["+", "-"] = Field(
        ..., description="The polarity whose files are read: + or -."
    )
    datetime_min: dt | None = Field(
        None,
        description=(
            "Earliest acquisition time read, inclusive; 90 days before the "
            "latest when left out. A time without an offset is read as UTC."
        ),
    )
    datetime_max: dt | None = Field(
        None,
        description=(
            "Latest acquisition time read, inclusive; now when left out. A "
            "time without an offset is read as UTC."
        ),
    )

    @model_validator(mode="after")
    def check_window(self) -> "CalibrationTrendQueryParams":
        """The window must not end before it starts."""
        if (
            self.datetime_min is not None
            and self.datetime_max is not None
            and as_utc(self.datetime_min) > as_utc(self.datetime_max)
        ):
            raise ValueError("datetime_min is after datetime_max.")
        return self


class MzCalibrationParams(BaseModel):
    refine_window: int = Field(
        ...,
        description=(
            "Maximum allowed m/z difference (ppm window) for considering "
            "a peak as a potential calibration match."
        ),
    )
    mz_error_tolerance: float | None = Field(
        None,
        description=(
            "Maximum allowed mean m/z error after calibration "
            "for the calibration to be accepted."
        ),
    )
    snr_threshold: float | None = Field(
        None,
        description="Minimum signal-to-noise ratio for calibration peaks.",
    )
    match_score_min: float = Field(
        calibration_config.DEFAULT_MATCH_SCORE_MIN,
        description=(
            "Minimum match score for a peak to be considered a valid calibration match."
        ),
    )
    peak_intensity_min: float = Field(
        calibration_config.DEFAULT_PEAK_INTENSITY_MIN,
        description="Minimum intensity for peaks to be considered in calibration.",
    )
    isotope_abundance_min: float = Field(
        calibration_config.DEFAULT_ISOTOPE_ABUNDANCE_MIN,
        description=(
            "Minimum relative abundance required for an isotope peak "
            "to be considered in calibration."
        ),
    )
    calibrant_tic_share_max: float | None = Field(
        None,
        gt=0,
        description=(
            "Largest share of the total ion current one calibrant line may "
            "carry: of its own scan stream's for a file calibrated stream by "
            "stream, of its polarity's otherwise. A brighter line is left out "
            "of the fit. None for no cap."
        ),
    )
    peak_intensity_max: float | None = Field(
        calibration_config.DEFAULT_PEAK_INTENSITY_MAX,
        gt=0,
        description=(
            "Maximum intensity for peaks to be considered in calibration. "
            "None for no cap."
        ),
    )

    def with_defaults(self, defaults: "MzCalibrationParams") -> "MzCalibrationParams":
        """Fill missing parameters from another MzCalibrationParams instance.

        The use case: automatic processing pipeline, where the params below
        are not provided by the user, but we want to fill them in with sensible
        defaults.

        Steps:
        - For each nullable field, keep self value if set, else use default

        :param defaults: Fallback parameter values.
        :type defaults: MzCalibrationParams
        :return: New instance with missing values filled from defaults.
        :rtype: MzCalibrationParams
        """
        return self.model_copy(
            update={
                "refine_window": (
                    self.refine_window
                    if self.refine_window is not None
                    else defaults.refine_window
                ),
                "mz_error_tolerance": (
                    self.mz_error_tolerance
                    if self.mz_error_tolerance is not None
                    else defaults.mz_error_tolerance
                ),
                "snr_threshold": (
                    self.snr_threshold
                    if self.snr_threshold is not None
                    else defaults.snr_threshold
                ),
                "calibrant_tic_share_max": (
                    self.calibrant_tic_share_max
                    if self.calibrant_tic_share_max is not None
                    else defaults.calibrant_tic_share_max
                ),
                "peak_intensity_max": (
                    self.peak_intensity_max
                    if self.peak_intensity_max is not None
                    else defaults.peak_intensity_max
                ),
            }
        )

    def calibrants_over_cap(self, intensity, tic_share) -> np.ndarray:
        """Which calibrant lines are brighter than these params' cap
        (``config.calibrants_over_cap``).

        :param intensity: Each line's intensity, as the fit reads it.
        :param tic_share: Each line's share of the ion current
            (``calibrant_to_tic``).
        :return: True for each line over the cap.
        :rtype: np.ndarray
        """
        return calibrants_over_cap(
            intensity,
            tic_share,
            self.calibrant_tic_share_max,
            self.peak_intensity_max,
        )


class OrbiCalibrationParams(MzCalibrationParams):
    mz_error_tolerance: float = Field(calibration_config.ORBI_MZ_ERROR_TOLERANCE)
    refine_window: int = Field(calibration_config.ORBI_DEFAULT_REFINE_WINDOW)
    snr_threshold: float = Field(calibration_config.ORBI_SNR_THRESHOLD)
    calibrant_tic_share_max: float | None = Field(
        calibration_config.ORBI_CALIBRANT_TIC_SHARE_MAX, gt=0
    )


class TofCalibrationParams(MzCalibrationParams):
    mz_error_tolerance: float = Field(calibration_config.TOF_MZ_ERROR_TOLERANCE)
    refine_window: int = Field(calibration_config.TOF_DEFAULT_REFINE_WINDOW)
    snr_threshold: float = Field(calibration_config.TOF_SNR_THRESHOLD)
    calibrant_tic_share_max: float | None = Field(
        calibration_config.TOF_CALIBRANT_TIC_SHARE_MAX, gt=0
    )

    @computed_field(
        description=(
            "How far from where the file's axis puts a calibrant line the TOF "
            "node looks for its peak, in ppm. Read-only: the node's, not a "
            "parameter of the fit, and where the refine window stands on an "
            "Orbitrap. The calibration dialog shows it for a TOF sample."
        )
    )
    @property
    def search_window_ppm(self) -> float:
        """:data:`calibration_config.TOF_SEARCH_WINDOW_PPM`, for the
        calibration dialog, which reads the defaults of a sample's instrument
        (``get_default_calibration_params``). A request that sends it back is
        not read for it: a field no model declares is ignored."""
        return calibration_config.TOF_SEARCH_WINDOW_PPM


class CalibrationFitParams(MzCalibrationParams):
    calibration_collection_id: str | None = Field(
        None, description="Calibration collection ID"
    )
    ionization_mechanism_ids: list[str] | None = Field(
        None, description="Ionization mechanism IDs."
    )
    polarity: str | None = Field(None, description="Polarity of the ionization mode")
    fixed_p3: float | None = Field(
        None,
        gt=0,
        description=(
            "The exponent the instrument's TOF mass curve is fixed at "
            "(instrument.tof_fixed_p3); None to fit the square-root model."
        ),
    )


class CalibrationMzApplyBody(BaseModel):
    fit: dict = Field(..., description="Fit parameters")
    accept_quality_issues: bool = Field(
        False,
        description=(
            "Store the fit as verified even if it misses the calibration "
            "quality bar. The record keeps the issues and names who accepted it."
        ),
    )
