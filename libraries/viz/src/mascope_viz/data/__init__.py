"""The data layer: what a digest is about, the data it reads, and the
views every chart draws from (:mod:`.views`). A server holds a scope's data
in memory instead of in a campaign store (:mod:`.frames`)."""

from . import views
from .frames import BatchFrames, FrameStore, frame_store, narrow
from .scope import Candidate, ResolvedScope, Scope, resolve
from .store import CampaignStore, StoreStatus, SyncReport, sync


__all__ = [
    "BatchFrames",
    "CampaignStore",
    "Candidate",
    "FrameStore",
    "ResolvedScope",
    "Scope",
    "StoreStatus",
    "SyncReport",
    "frame_store",
    "narrow",
    "resolve",
    "sync",
    "views",
]
