# -*- coding: utf-8 -*-
"""Fachlich getrennte Bereiche des globalen Einstellungsdialogs."""
from .storage import StorageLoggingSection
from .runtime import RuntimeToolsSection
from .media import MediaPostprocessSection
from .media_analysis import MediaAnalysisSection
from .jellyfin import JellyfinIntegrationSection
from .video import VideoAnalysisSection
from .safety import SafetyValidationSection

__all__ = [
    "StorageLoggingSection",
    "RuntimeToolsSection",
    "MediaPostprocessSection",
    "MediaAnalysisSection",
    "JellyfinIntegrationSection",
    "VideoAnalysisSection",
    "SafetyValidationSection",
]
