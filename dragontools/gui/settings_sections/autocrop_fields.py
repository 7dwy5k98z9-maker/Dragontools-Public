"""Auto-crop sampling controls, persistence and mode-dependent availability."""
from PyQt6.QtWidgets import QComboBox, QDoubleSpinBox, QGridLayout, QGroupBox, QLabel, QSizePolicy, QSpinBox

from ...core import settings_conversion as cfg
from ...core.autocrop_sampling import STATISTICAL_AUTOCROP_FIELDS, statistical_autocrop_options
from ..info_button import InfoButton


def build_autocrop_fields(dialog, layout):
    d = dialog
    group = QGroupBox("Auto-Crop")
    d._section_widgets["autocrop"] = group
    grid = QGridLayout(group)
    description = QLabel("Auto-Crop entfernt schwarze Balken.")
    description.setWordWrap(True)
    grid.addWidget(description, 0, 0, 1, 3)
    d.autocrop_mode_combo = QComboBox()
    for label, value in (("Ein Prüfpunkt (schnell)", "single"), ("Mehrere Prüfpunkte (festes Intervall)", "multi"),
                         ("Statistische Mehrpunktanalyse", "statistical")):
        d.autocrop_mode_combo.addItem(label, value)
    grid.addWidget(QLabel("Analysemodus:"), 1, 0)
    grid.addWidget(d.autocrop_mode_combo, 1, 1)
    grid.addWidget(InfoButton("Die statistische Analyse verteilt eine gewählte Anzahl Messfenster gleichmäßig über den ausgewählten Bereich."), 1, 2)
    for row, name, label, low, high, step in (
        (2, "start", "Startpunkt:", 0, 3600, 1),
        (3, "duration", "Prüfdauer je Messpunkt:", 2, 120, 1),
        (4, "interval", "Intervall bei Mehrpunkt:", 60, 1800, 60),
    ):
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setSuffix(" s")
        setattr(d, f"autocrop_{name}_spin", spin)
        grid.addWidget(QLabel(label), row, 0)
        grid.addWidget(spin, row, 1)
    d.autocrop_stat_group = QGroupBox("Statistische Mehrpunktanalyse")
    d.autocrop_stat_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    stat = QGridLayout(d.autocrop_stat_group)
    d.autocrop_stat_points = QSpinBox()
    d.autocrop_stat_points.setRange(2, 50)
    stat.addWidget(QLabel("Anzahl Messpunkte:"), 0, 0)
    stat.addWidget(d.autocrop_stat_points, 0, 1)
    d.autocrop_stat_offsets = QComboBox()
    for label, value in (("Automatisch nach Laufzeit", "auto"), ("Film: 5 Min. Anfang / 15 Min. Ende", "film"),
                         ("Serie: 2 Min. Anfang / 5 Min. Ende", "series"), ("Eigene Abstände", "manual")):
        d.autocrop_stat_offsets.addItem(label, value)
    stat.addWidget(QLabel("Intro / Abspann aussparen:"), 1, 0)
    stat.addWidget(d.autocrop_stat_offsets, 1, 1)
    for row, name, label in ((2, "skip_start_s", "Am Anfang ignorieren:"), (3, "skip_end_s", "Am Ende ignorieren:")):
        spin = QDoubleSpinBox()
        spin.setRange(0, 240)
        spin.setDecimals(2)
        spin.setSingleStep(0.5)
        spin.setSuffix(" min")
        setattr(d, f"autocrop_stat_{name}", spin)
        stat.addWidget(QLabel(label), row, 0)
        stat.addWidget(spin, row, 1)
    d.autocrop_stat_region = QComboBox()
    d.autocrop_stat_region.addItem("Gesamter verbleibender Bereich", "full")
    d.autocrop_stat_region.addItem("Nur mittlerer Bereich", "central")
    stat.addWidget(QLabel("Messpunkte verteilen über:"), 4, 0)
    stat.addWidget(d.autocrop_stat_region, 4, 1)
    d.autocrop_stat_central_percent = QSpinBox()
    d.autocrop_stat_central_percent.setRange(1, 100)
    d.autocrop_stat_central_percent.setSuffix(" %")
    stat.addWidget(QLabel("Mittlerer Anteil:"), 5, 0)
    stat.addWidget(d.autocrop_stat_central_percent, 5, 1)
    stat.addWidget(InfoButton("Anfangs- und Endabstände werden zuerst abgezogen. Danach wird der mittlere Anteil dieses Bereichs verwendet. Bei zwei Messpunkten liegen die Fenster an dessen Anfang und Ende; weitere Punkte liegen gleichmäßig dazwischen."), 5, 2)
    d.autocrop_stat_note = QLabel()
    d.autocrop_stat_note.setWordWrap(True)
    stat.addWidget(d.autocrop_stat_note, 6, 0, 1, 3)
    grid.addWidget(d.autocrop_stat_group, 5, 0, 1, 3)
    d.autocrop_disagreement_combo = QComboBox()
    for key, label in cfg.AUTOCROP_DISAGREEMENT_OPTIONS.items():
        d.autocrop_disagreement_combo.addItem(label, key)
    grid.addWidget(QLabel("Bei abweichenden Messpunkten"), 6, 0)
    grid.addWidget(d.autocrop_disagreement_combo, 6, 1, 1, 2)
    grid.setRowStretch(7, 1)
    for widget in (d.autocrop_mode_combo, d.autocrop_stat_offsets, d.autocrop_stat_region):
        widget.currentIndexChanged.connect(d.sync_autocrop_mode)
    layout.addWidget(group)


def load_autocrop_fields(d, settings):
    value = settings.value(cfg.SET_KEY_AUTOCROP_MODE, cfg.DEFAULT_AUTOCROP_MODE, type=str)
    index = d.autocrop_mode_combo.findData(value)
    d.autocrop_mode_combo.setCurrentIndex(max(0, index))
    policy = settings.value(cfg.SET_KEY_AUTOCROP_DISAGREEMENT, "protect", type=str)
    d.autocrop_disagreement_combo.setCurrentIndex(max(0, d.autocrop_disagreement_combo.findData(policy)))
    for widget, key, default in (
        (d.autocrop_start_spin, cfg.SET_KEY_AUTOCROP_PROBE_START, cfg.DEFAULT_AUTOCROP_PROBE_START_S),
        (d.autocrop_duration_spin, cfg.SET_KEY_AUTOCROP_PROBE_DURATION, cfg.DEFAULT_AUTOCROP_PROBE_DURATION_S),
        (d.autocrop_interval_spin, cfg.SET_KEY_AUTOCROP_PROBE_INTERVAL, cfg.DEFAULT_AUTOCROP_PROBE_INTERVAL_S),
    ):
        widget.setValue(int(settings.value(key, default, type=int)))
    values = statistical_autocrop_options(settings)
    for _key, name, default, *_ in STATISTICAL_AUTOCROP_FIELDS:
        widget = getattr(d, name)
        value = values[name]
        if isinstance(default, str):
            widget.setCurrentIndex(widget.findData(value))
        else:
            widget.setValue(value / 60 if name.endswith("_s") else value)
    sync_autocrop_fields(d)


def save_autocrop_fields(d, settings):
    settings.setValue(cfg.SET_KEY_AUTOCROP_MODE, d.autocrop_mode_combo.currentData() or cfg.DEFAULT_AUTOCROP_MODE)
    settings.setValue(cfg.SET_KEY_AUTOCROP_DISAGREEMENT, d.autocrop_disagreement_combo.currentData() or "protect")
    for widget, key in ((d.autocrop_start_spin, cfg.SET_KEY_AUTOCROP_PROBE_START),
                        (d.autocrop_duration_spin, cfg.SET_KEY_AUTOCROP_PROBE_DURATION),
                        (d.autocrop_interval_spin, cfg.SET_KEY_AUTOCROP_PROBE_INTERVAL)):
        settings.setValue(key, widget.value())
    for key, name, default, *_ in STATISTICAL_AUTOCROP_FIELDS:
        widget = getattr(d, name)
        value = widget.currentData() if isinstance(default, str) else widget.value()
        settings.setValue(key, round(value * 60) if name.endswith("_s") else value)


def sync_autocrop_fields(d):
    statistical = d.autocrop_mode_combo.currentData() == "statistical"
    d.autocrop_disagreement_combo.setEnabled(d.autocrop_mode_combo.currentData() != "single")
    d.autocrop_start_spin.setEnabled(not statistical)
    d.autocrop_interval_spin.setEnabled(d.autocrop_mode_combo.currentData() == "multi")
    d.autocrop_stat_group.setVisible(statistical)
    manual = d.autocrop_stat_offsets.currentData() == "manual"
    d.autocrop_stat_skip_start_s.setEnabled(manual)
    d.autocrop_stat_skip_end_s.setEnabled(manual)
    d.autocrop_stat_central_percent.setEnabled(d.autocrop_stat_region.currentData() == "central")
    if d.autocrop_stat_offsets.currentData() == "auto":
        note = ("Automatik (Anfang / Ende): unter 10 Min. ein Messpunkt in der Mitte; "
                "10–<20 Min.: 0,5 / 1 Min.; 20–<40 Min.: 1 / 3 Min.; "
                "40–<70 Min.: 2 / 5 Min.; 70–<115 Min.: 5 / 10 Min.; "
                "ab 115 Min.: 8 / 15 Min.")
    else:
        note = "Die gewählten Abstände werden von der Videolaufzeit abgezogen. Bei einem leeren Analysebereich wird Auto-Crop übersprungen."
    d.autocrop_stat_note.setText(note + " Alle Messfenster bleiben im gewählten Bereich.")
