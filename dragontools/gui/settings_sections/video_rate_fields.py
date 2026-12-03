"""Controls for estimated file size, peak video rate and AV1 film grain."""
from PyQt6.QtWidgets import QGridLayout, QGroupBox, QLabel, QSpinBox

from ...core import settings_conversion as cfg
from ...core.video_rate_control import MAX_AV1_FILM_GRAIN, MAX_OUTPUT_SIZE_MIB, MAX_VIDEO_BUFFER_KBIT, MAX_VIDEO_RATE_KBPS
from ..info_button import InfoButton


def build_video_rate_fields(dialog):
    group = QGroupBox("Dateigröße, Videobitrate und Filmkorn")
    layout = QGridLayout(group)
    dialog.video_rate_spins = {}
    for row, (key, label, maximum, suffix, off, detail) in enumerate((
        (cfg.SET_KEY_OUTPUT_SIZE_MIB, "Dateigrößenziel", MAX_OUTPUT_SIZE_MIB, " MiB", "Aus",
         "Schätzt eine mittlere Videobitrate anhand der Laufzeit und geplanten Audiospuren. "
         "CPU und NVENC nutzen dafür den Bitratenmodus. Die tatsächliche Dateigröße kann abweichen."),
        (cfg.SET_KEY_VIDEO_PEAK_KBPS, "Video-Spitzenbitrate", MAX_VIDEO_RATE_KBPS, " kbit/s", "Aus",
         "Obergrenze für die encoderseitige Videodatenrate mit Puffer. Verfügbar für CPU und NVENC. "
         "NVENC nutzt dafür VBR und SVT-AV1 CBR mit Videobitrate bis zur eingestellten Obergrenze."),
        (cfg.SET_KEY_VIDEO_BUFFER_KBIT, "Videopuffer", MAX_VIDEO_BUFFER_KBIT, " kbit", "Automatisch",
         "Gilt bei aktiver Spitzenbitrate. Automatisch entsprechen zwei Sekunden der eingestellten Spitzenbitrate."),
        (cfg.SET_KEY_AV1_FILM_GRAIN, "AV1-Filmkorn-Synthese", MAX_AV1_FILM_GRAIN, "", "Aus",
         "Nur für AV1 auf der CPU. SVT-AV1 reduziert Korn beim Encodieren und signalisiert rekonstruiertes Korn für die Wiedergabe."),
    )):
        spin = QSpinBox()
        spin.setRange(0, maximum)
        spin.setSuffix(suffix)
        spin.setSpecialValueText(off)
        dialog.video_rate_spins[key] = spin
        layout.addWidget(QLabel(label), row, 0)
        layout.addWidget(spin, row, 1)
        layout.addWidget(InfoButton(detail), row, 2)
    return group
