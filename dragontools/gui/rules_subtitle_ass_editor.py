"""Editor for the global SRT-to-ASS style."""

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QCheckBox, QComboBox, QFontComboBox, QFormLayout, QGroupBox, QSpinBox

from ..rules.subtitle_ass_style import ASS_STYLE_PRESETS, normalize_ass_style


class SubtitleAssEditor(QGroupBox):
    def __init__(self, value, parent=None):
        super().__init__("SRT als ASS speichern", parent)
        settings = normalize_ass_style(value)
        form = QFormLayout(self)
        self.enabled = QCheckBox("Ausgewählte SRT-Spuren in ASS umwandeln")
        self.enabled.setChecked(settings["enabled"])
        self.enabled.setToolTip("MKV erhält eine ASS-Spur. Bei MP4/MOV wird die ASS-Datei neben dem Video gespeichert.")
        form.addRow(self.enabled)

        self.preset = QComboBox()
        for label, key in (("Standard", "standard"), ("Schattiert", "shaded"), ("Hoher Kontrast", "contrast")):
            self.preset.addItem(label, key)
        self.preset.setCurrentIndex(self.preset.findData(settings["preset"]))
        form.addRow("Vorlage", self.preset)

        self.font = QFontComboBox()
        self.font.setCurrentFont(QFont(settings["font_family"]))
        form.addRow("Schriftart", self.font)
        self.alignment = QComboBox()
        for index, label in enumerate((
            "Unten links", "Unten mittig", "Unten rechts",
            "Mitte links", "Bildmitte", "Mitte rechts",
            "Oben links", "Oben mittig", "Oben rechts",
        ), start=1):
            self.alignment.addItem(label, index)
        self.alignment.setCurrentIndex(self.alignment.findData(settings["alignment"]))
        form.addRow("Position", self.alignment)

        self.numbers = {}
        for key, label, low, high in (
            ("font_size", "Schriftgröße", 8, 200), ("margin", "Randabstand", 0, 400),
            ("outline", "Kontur", 0, 12), ("shadow", "Schatten", 0, 12),
        ):
            field = QSpinBox()
            field.setRange(low, high)
            field.setValue(settings[key])
            self.numbers[key] = field
            form.addRow(label, field)
        self.bold = QCheckBox("Fett")
        self.bold.setChecked(settings["bold"])
        self.italic = QCheckBox("Kursiv")
        self.italic.setChecked(settings["italic"])
        form.addRow(self.bold, self.italic)
        self.preset.activated.connect(self._apply_preset)

    def _apply_preset(self):
        preset = ASS_STYLE_PRESETS[self.preset.currentData()]
        self.numbers["outline"].setValue(preset["outline"])
        self.numbers["shadow"].setValue(preset["shadow"])
        self.bold.setChecked(preset["bold"])

    def data(self):
        return {
            "enabled": self.enabled.isChecked(),
            "preset": self.preset.currentData(),
            "font_family": self.font.currentFont().family(),
            "alignment": self.alignment.currentData(),
            "bold": self.bold.isChecked(),
            "italic": self.italic.isChecked(),
            **{key: field.value() for key, field in self.numbers.items()},
        }
