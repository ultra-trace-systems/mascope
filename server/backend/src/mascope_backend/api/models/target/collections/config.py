"""
Target collection configuration settings.
"""

from pydantic import BaseModel


class TargetCollectionConfig(BaseModel):
    """
    Configuration settings for target collection types and constraints.
    """

    # Collection types. TARGETS lists compounds of interest, whose presence may
    # well be expected: a match is a finding. SCREENING lists compounds that
    # should not be present: a match is an alarm. DIAGNOSTICS and CALIBRANTS are
    # the instrument's own, for its health and its mass axis.
    TARGET_COLLECTION_TYPES: list = [
        "TARGETS",
        "SCREENING",
        "DIAGNOSTICS",
        "CALIBRANTS",
    ]

    # Collection types whose matches are alarms, from this match category up:
    # possible (1), the category at which the chips call a match one at all
    APP_ALARMING_COLLECTION_TYPES: list = ["SCREENING"]
    ALARM_MIN_MATCH_CATEGORY: int = 1

    # Collection types of the compounds a sample is analysed for, as against
    # the instrument's own: one of these stands for a sample ahead of a
    # calibrant, which every sample matches (set_alarm_mode in
    # match_aggregate.py)
    ANALYTE_COLLECTION_TYPES: list = ["SCREENING", "TARGETS"]

    # Default collection type
    DEFAULT_TARGET_COLLECTION_TYPE: str = "TARGETS"

    # Collection type constraints for sample batches
    TARGETS_BATCH_TYPES: list = ["ANALYSIS", "ACQUISITION"]
    SCREENING_BATCH_TYPES: list = ["ANALYSIS", "ACQUISITION"]
    DIAGNOSTICS_BATCH_TYPES: list = ["ACQUISITION", "ANALYSIS"]
    CALIBRANTS_BATCH_TYPES: list = ["ANALYSIS"]

    # Compound limits by collection type
    DIAGNOSTICS_MAX_COMPOUNDS: int = 50

    def get_allowed_batch_types(self, target_collection_type: str) -> list:
        """Get allowed batch types for a target collection type."""
        return getattr(self, f"{target_collection_type}_BATCH_TYPES", [])


# Global target collection configuration instance
target_collection_config = TargetCollectionConfig()
