"""Content-preserving crop votes and data for a deferred review."""
from collections import Counter
from pathlib import Path

from .crop_geometry import CropRect


def source_stamp(path):
    stat = Path(path).stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


class AutoCropReviewRequired(RuntimeError):
    def __init__(self, path, width, height, samples):
        super().__init__("Auto-Crop wartet auf Freigabe.")
        self.path = path
        self.width = width
        self.height = height
        self.samples = tuple(samples)
        self.source_stamp = source_stamp(path)

    def choices(self):
        offsets = {}
        for offset, rectangle in self.samples:
            offsets.setdefault(rectangle, []).append(offset)
        return offsets


def majority_crop(samples, width, height):
    votes = Counter(rectangle for _, rectangle in samples)
    if not votes:
        return CropRect(width, height, 0, 0)
    count = max(votes.values())
    leaders = [rectangle for rectangle, value in votes.items() if value == count]
    left = min(rect.x for rect in leaders)
    top = min(rect.y for rect in leaders)
    right = max(rect.x + rect.width for rect in leaders)
    bottom = max(rect.y + rect.height for rect in leaders)
    return CropRect(right - left, bottom - top, left, top)
