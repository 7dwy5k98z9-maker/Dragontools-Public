"""Controls for color analysis and independent SDR standardization."""
from __future__ import annotations

from PyQt6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QGroupBox, QLabel, QSpinBox

from ...core.video_color import COLOR_PRESETS
from ...core.video_color_settings import COLOR_ACTIONS, COLOR_SAMPLE_SETTINGS, COLOR_SETTING_KEYS, MANUAL_COLOR_FIELDS, SDR_COLOR_TARGETS, read_color_options
from ..info_button import InfoButton


def build_video_color_fields(dialog, layout):
    group = QGroupBox("Farbraumanalyse und SDR-Standardisierung")
    dialog._section_widgets["video_color"] = group
    grid = QGridLayout(group)
    widgets = {}
    enabled = QCheckBox("Intelligente Farbraumanalyse bei fehlenden Farbparametern")
    widgets["color_analysis_enabled"] = enabled
    grid.addWidget(enabled, 0, 0, 1, 2)
    grid.addWidget(InfoButton("Vergleicht Stichproben bei fehlenden oder widersprüchlichen Farbparametern. "
        "Bildwerte allein können den ursprünglichen Farbraum nicht beweisen. Die Ergebnisse stehen im VerboseLog."), 0, 2)
    choice_fields = (
        ("color_analysis_action", "Verhalten bei Farbanalyse", COLOR_ACTIONS),
        ("color_manual_source", "Manueller Eingangsfarbraum", {key: label for key, (label, _) in COLOR_PRESETS.items()}),
        ("color_standardize_sdr", "SDR-Farbraum standardisieren", SDR_COLOR_TARGETS),
    )
    for row, (key, title, choices) in enumerate(choice_fields, 1):
        combo = QComboBox()
        for value, label in choices.items():
            combo.addItem(label, value)
        widgets[key] = combo
        grid.addWidget(QLabel(title), row, 0)
        grid.addWidget(combo, row, 1)
    original = QCheckBox("Mit Originaldatei im selben Ordner vergleichen")
    widgets["color_compare_original"] = original
    grid.addWidget(original, 4, 0, 1, 2)
    grid.addWidget(InfoButton("Die Referenzdatei muss zusätzlich zum gleichen Namen den Zusatz „Original“ tragen. "
        "Eine automatische Ergänzung erfordert eine verlässlich gekennzeichnete Referenz und passende Bildinhalte."), 4, 2)
    for row, (kind, label, default) in enumerate(COLOR_SAMPLE_SETTINGS, 5):
        spin = QSpinBox()
        spin.setRange(1, 120)
        spin.setValue(default)
        spin.setSuffix(" Frames")
        widgets[f"color_samples_{kind}"] = spin
        grid.addWidget(QLabel(label), row, 0)
        grid.addWidget(spin, row, 1)
    for row, (name, (title, values)) in enumerate(MANUAL_COLOR_FIELDS.items(), 8):
        widget = QComboBox()
        widget.addItem("Aus dem gewählten Eingangsprofil", "")
        for value in values:
            widget.addItem({"tv": "Limited", "pc": "Full"}.get(value, value), value)
        widgets[f"color_manual_{name}"] = widget
        grid.addWidget(QLabel(title), row, 0)
        grid.addWidget(widget, row, 1)

    def update_manual_fields():
        manual = enabled.isChecked() and widgets["color_analysis_action"].currentData() == "manual"
        widgets["color_manual_source"].setEnabled(manual)
        for name in MANUAL_COLOR_FIELDS:
            widgets[f"color_manual_{name}"].setEnabled(manual)

    enabled.toggled.connect(update_manual_fields)
    widgets["color_analysis_action"].currentIndexChanged.connect(update_manual_fields)
    update_manual_fields()
    dialog.video_color_fields = widgets
    layout.addWidget(group)


def load_video_color_fields(dialog, settings):
    for key, value in read_color_options(settings).items():
        widget = dialog.video_color_fields[key]
        if isinstance(widget, QCheckBox):
            widget.setChecked(value)
        elif isinstance(widget, QComboBox):
            widget.setCurrentIndex(max(0, widget.findData(value)))
        else:
            widget.setValue(value)


def save_video_color_fields(dialog, settings):
    for key, widget in dialog.video_color_fields.items():
        if isinstance(widget, QCheckBox):
            value = widget.isChecked()
        elif isinstance(widget, QComboBox):
            value = widget.currentData()
        else:
            value = widget.value()
        settings.setValue(COLOR_SETTING_KEYS[key], value)
