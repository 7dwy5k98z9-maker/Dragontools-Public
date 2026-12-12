"""Recognize advancement separately from repeated FFmpeg status reports."""

_METRICS = {"frame", "out_time_us", "out_time_ms", "out_time", "total_size"}


class FFmpegProgressActivity:
    def __init__(self):
        self.values = {}

    def advance(self, line: str) -> bool:
        key, _, value = line.strip().partition("=")
        if key not in _METRICS:
            return False
        try:
            if key == "out_time":
                hours, minutes, seconds = value.split(":")
                number = int((int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1_000_000)
            else:
                number = int(value)
        except (ValueError, OverflowError):
            return False
        if number <= self.values.get(key, 0):
            return False
        self.values[key] = number
        return True

    def summary(self):
        frame = self.values.get("frame")
        timeline = self.values.get("out_time_us") or self.values.get("out_time_ms") or self.values.get("out_time")
        parts = []
        if frame:
            parts.append(f"{frame} Bilder")
        if timeline:
            parts.append(f"{timeline / 1_000_000:.1f} s Videozeit")
        return ", ".join(parts)
