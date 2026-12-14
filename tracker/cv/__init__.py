"""Computer-vision matching and tracking engine (Phase 3)."""

from .masking import MaskError, donut_mask
from .matcher import MapMatcher, MatchingError, MatchResult, PreparedTemplate
from .tracker import (
    MatcherProtocol,
    PositionTracker,
    PositionUpdate,
    TrackState,
)

__all__ = [
    "MapMatcher",
    "MaskError",
    "MatchResult",
    "MatcherProtocol",
    "MatchingError",
    "PositionTracker",
    "PositionUpdate",
    "PreparedTemplate",
    "TrackState",
    "donut_mask",
]
