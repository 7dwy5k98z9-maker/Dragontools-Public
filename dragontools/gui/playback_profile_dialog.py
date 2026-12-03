"""Editor for the source compatibility profiles used by the simulator."""
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLineEdit, QMessageBox, QSpinBox,
)

from ..core.device_playback import PLAYBACK_HDR_FORMATS, PLAYBACK_PROFILES
from ..core.playback_profile_store import PROFILE_LIMITS, parse_playback_profile


class PlaybackProfileDialog(QDialog):
    def __init__(self, store, *, template=None, previous=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Geräteprofil bearbeiten" if previous else "Eigenes Geräteprofil anlegen")
        self.setMinimumWidth(580)
        self._store = store
        self._previous = previous
        self.saved_profile = None
        self.profiles = ()
        template = previous or template or PLAYBACK_PROFILES[0]
        form = QFormLayout(self)

        self.name = QLineEdit(previous.label if previous else "")
        self.name.setPlaceholderText("z. B. Fernseher Wohnzimmer")
        form.addRow("Profilname", self.name)
        self._lists = {}
        for field, label, example in (
            ("containers", "Container", "mkv, mp4, webm, mpegts"),
            ("video_codecs", "Videocodecs", "h264, hevc, av1, vp9"),
            ("audio_codecs", "Audiocodecs", "aac, ac3, eac3, dts, truehd, flac"),
            ("subtitle_codecs", "Untertitelcodecs", "subrip, mov_text, ass, hdmv_pgs_subtitle"),
        ):
            entry = QLineEdit(", ".join(sorted(getattr(template, field))))
            entry.setPlaceholderText(example)
            entry.setToolTip(f"Kommagetrennte Formatnamen, z. B. {example}")
            self._lists[field] = entry
            form.addRow(label, entry)

        self._pairs = QLineEdit(", ".join(f"{container}/{codec}" for container, codec in sorted(template.container_codec_pairs)))
        self._pairs.setPlaceholderText("Optional, z. B. mkv/av1, mp4/h264")
        form.addRow("Container/Codec-Paare", self._pairs)

        self._hdr = {key: QCheckBox(label) for key, label in PLAYBACK_HDR_FORMATS.items()}
        signals = QHBoxLayout()
        for key, box in self._hdr.items():
            box.setChecked(key in template.hdr_formats)
            signals.addWidget(box)
        form.addRow("Bildsignale", signals)

        self._limits = {
            key: self._limit_widget(key, getattr(template, key), label, minimum, maximum, unit)
            for key, (minimum, maximum, label), unit in (
                ("max_width", PROFILE_LIMITS["max_width"], " px"),
                ("max_height", PROFILE_LIMITS["max_height"], " px"),
                ("max_depth", PROFILE_LIMITS["max_depth"], " Bit"),
                ("max_channels", PROFILE_LIMITS["max_channels"], ""),
                ("max_fps", PROFILE_LIMITS["max_fps"], " fps"),
                ("max_video_bitrate_kbps", PROFILE_LIMITS["max_video_bitrate_kbps"], " kbit/s"),
            )
        }
        for key, widget in self._limits.items():
            form.addRow(f"{PROFILE_LIMITS[key][2]} maximal", widget)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.name.setFocus()

    @staticmethod
    def _limit_widget(key, value, label, minimum, maximum, unit):
        if key == "max_fps":
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
        else:
            spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSuffix(unit)
        if key in {"max_fps", "max_video_bitrate_kbps"}:
            spin.setSpecialValueText("Ohne Limit")
        elif key == "max_channels":
            spin.setSpecialValueText("Kein Audio")
        spin.setAccessibleName(f"{label} maximal")
        spin.setValue(value)
        return spin

    def accept(self):
        data = {
            "key": self._previous.key if self._previous else None,
            "label": self.name.text(),
            "hdr_formats": [key for key, box in self._hdr.items() if box.isChecked()],
            "container_codec_pairs": self._pairs.text().split(","),
            **{key: entry.text().split(",") for key, entry in self._lists.items()},
            **{key: widget.value() for key, widget in self._limits.items()},
        }
        try:
            profile = parse_playback_profile(data, new=self._previous is None)
            self.profiles = self._store.change(self._previous, profile)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Geräteprofil konnte nicht gespeichert werden", str(exc))
            return
        self.saved_profile = profile
        super().accept()
