# -*- coding: utf-8 -*-
"""Tab-, Lazy-Loading- und Converter-Handoff-Logik des MainWindow."""
from __future__ import annotations

from .dialog_ownership import exec_owned_dialog

import logging
import traceback

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QInputDialog,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .tab_manager import TabManagerDialog, get_visible_tabs
from .tab_lazy_loading import cached_tab_widget, find_tab_index, replace_tab_content, show_tab_load_error


def _choose_renamer_converter(window, tab_label, ensure_converter):
    keys = [key for key in ("h265", "h264", "av1") if find_tab_index(window, key) >= 0]
    if len(keys) > 1:
        labels = {tab_label(key): key for key in keys}
        label, ok = QInputDialog.getItem(
            window, "Konverter wählen", "Warteschlange", list(labels), editable=False,
        )
        if not ok:
            return None
        key = labels[label]
    else:
        key = keys[0] if keys else "h265"

    def enqueue(paths):
        widget = ensure_converter(key)
        if widget is None:
            QMessageBox.warning(window, "Übergabe fehlgeschlagen", "Der gewählte Konverter konnte nicht geöffnet werden.")
            return
        added = widget.add_dropped_files(paths, already_listed=False) or []
        message = f"{len(added)} von {len(paths)} umbenannten Dateien zur Konverter-Warteschlange hinzugefügt."
        window.statusBar().showMessage(message, 6000)

    return enqueue


_LOG = logging.getLogger(__name__)


class _TabBar(QTabBar):
    """Tab-Leiste, die die Mindestbreite des Hauptfensters nicht diktiert.

    Dragon Tools besitzt inzwischen viele, teils lange Tab-Namen. Qt kann die
    aufsummierte Breite aller Tabs sonst als ``minimumSizeHint`` bis zum
    ``QMainWindow`` propagieren. Das Fenster lässt sich dann trotz ScrollArea
    im eigentlichen Inhalt kaum noch verkleinern.

    Die Tabs behalten ihre normale Wunschbreite; wenn der Platz nicht reicht,
    übernimmt QTabBar mit Scrollbuttons/Elide. Horizontal darf die Leiste daher
    bis auf eine kleine Bedienbreite schrumpfen.
    """

    _MINIMUM_USABLE_WIDTH = 240

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self._MINIMUM_USABLE_WIDTH), hint.height())

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton:
            # A middle-click close mutates the tab bar synchronously through
            # tabCloseRequested.  Do not pass the same release event to
            # QTabBar afterwards: after removal another tab may already occupy
            # the same geometry and Qt can process the release against that
            # new tab as well.  One physical click must produce one close only.
            idx = self.tabAt(e.position().toPoint())
            if idx >= 0:
                e.accept()
                self.tabCloseRequested.emit(idx)
                return
        super().mouseReleaseEvent(e)



def ensure_one_visible_tab(owner, visible: dict[str, bool]) -> dict[str, bool]:
    """Garantiert mindestens einen sichtbaren Haupt-Tab."""
    state = dict(visible or {})
    keys = [key for key, _label in owner._tab_defs]
    if any(state.get(key, True) for key in keys):
        return state

    preferred = owner._settings.value("defaults/codec", "h265", type=str)
    fallback = preferred if preferred in keys else (keys[0] if keys else "")
    if fallback:
        state[fallback] = True
        owner.set_tab_visible_setting(fallback, True)
    return state

class MainWindowTabsMixin:
    """Kapselt Tab-Lifecycle, Lazy Loading und Tab-Handoffs."""

    def _init_tabs(self):
        self.tabs = QTabWidget()
        tab_bar = _TabBar()
        tab_bar.setMovable(True)
        tab_bar.setExpanding(False)
        tab_bar.setUsesScrollButtons(True)
        tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        tab_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.tabs.setTabBar(tab_bar)
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._on_tab_close)
        self.tabs.currentChanged.connect(self._on_tab_activate)
        self.setCentralWidget(self.tabs)

        # Tabs in fester Reihenfolge anlegen – aber Widget erst bei Aktivierung laden
        self._tab_defs = [
            ("h265",     "H.265 / DV / HDR10+"),
            ("h264",     "H.264"),
            ("av1",      "AV1"),
            ("iso",      "ISO"),
            ("merge",    "Merge"),
            ("mp4_remux", "MP4-Remux"),
            ("audio_muxer", "Audio Muxer"),
            ("audio_video_matcher", "Audio-Video-Matcher"),
            ("subtitle", "Untertitel"),
            ("hdr_metadata", "Bildmetadaten"),
            ("movie_renamer", "Renamer"),
            ("general_rename", "Dateien umbenennen"),
            ("quality_tester", "Qualitätstester"),
        ]

        visible = ensure_one_visible_tab(self, get_visible_tabs())

        for key, label in self._tab_defs:
            if not visible.get(key, True):
                continue
            placeholder = self._make_placeholder(label)
            self._tab_widgets[key] = None   # None = noch nicht geladen
            self.tabs.addTab(placeholder, label)
            self.tabs.tabBar().setTabData(self.tabs.count()-1, key)

        # Start-Tab anhand von defaults/codec bestimmen.
        # "defaults/codec" (h265 / h264 / av1) legt fest, welcher Converter-Tab
        # beim App-Start aktiv ist. Ist der gewünschte Tab nicht sichtbar oder
        # nicht vorhanden, fällt die App auf den ersten verfügbaren Tab zurück.
        default_codec = self._settings.value("defaults/codec", "h265", type=str)
        start_idx = 0  # Fallback: erster Tab
        for i in range(self.tabs.count()):
            if self.tabs.tabBar().tabData(i) == default_codec:
                start_idx = i
                break
        if self.tabs.count() > 0:
            self.tabs.setCurrentIndex(start_idx)
            self._ensure_tab_loaded(start_idx)

    def _make_placeholder(self, label: str) -> QWidget:
        """Leerer Platzhalter mit Banner – wird beim ersten Klick ersetzt."""
        w = QWidget()
        lbl = QLabel(f"🐉  {label} wird geladen …")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("font-size:16px;color:#888;")
        v = QVBoxLayout(w); v.addWidget(lbl)
        return w

    def _on_tab_activate(self, idx: int) -> None:
        self._ensure_tab_loaded(idx)

    def _ensure_tab_loaded(self, idx: int) -> None:
        """Lädt einen Tab fail-soft und lässt fehlgeschlagene Initialisierung erneut zu."""
        if idx < 0 or idx >= self.tabs.count():
            return
        key = self.tabs.tabBar().tabData(idx)
        if key is None:
            return
        if cached_tab_widget(self, key) is not None:
            return   # schon erfolgreich geladen

        pending = getattr(self, "_tab_load_in_progress", None)
        if pending is None:
            pending = self._tab_load_in_progress = set()
        if key in pending:
            return
        pending.add(key)

        label = self._tab_label(key)
        try:
            widget = self._create_tab_widget(key)
        except Exception as exc:
            idx = find_tab_index(self, str(key))
            if idx < 0:
                _LOG.exception("Ausgeblendeter Lazy-Tab '%s' konnte nicht geladen werden", key)
                return
            show_tab_load_error(
                self, idx=idx, key=str(key), label=label, error=exc,
                traceback_text=traceback.format_exc(), logger=_LOG,
                retry_callback=lambda _checked=False, tab_key=str(key): self._ensure_tab_loaded(
                    find_tab_index(self, tab_key)
                ),
            )
            return
        finally:
            pending.discard(key)

        if widget is None:
            _LOG.error("Unbekannter Lazy-Tab-Key '%s' – Factory lieferte kein Widget", key)
            return

        self._tab_widgets[key] = widget
        idx = find_tab_index(self, str(key))
        if idx >= 0:
            replace_tab_content(self, idx, widget, str(key), label)
        else:
            # A constructor may process Qt events; the user can hide this tab
            # before it returns. Keep its state owned and cached without
            # replacing the unrelated tab that now occupies the old index.
            widget.setParent(self.tabs)
            widget.hide()

    def _tab_label(self, key: str) -> str:
        return {
            "h265":     "H.265 / DV / HDR10+",
            "h264":     "H.264",
            "av1":      "AV1",
            "iso":      "ISO",
            "merge":    "Merge",
            "mp4_remux": "MP4-Remux",
            "audio_muxer": "Audio Muxer",
            "audio_video_matcher": "Audio-Video-Matcher",
            "subtitle": "Untertitel",
            "hdr_metadata": "Bildmetadaten",
            "movie_renamer": "Renamer",
            "general_rename": "Dateien umbenennen",
            "quality_tester": "Qualitätstester",
        }.get(key, key)

    def _create_tab_widget(self, key: str) -> QWidget | None:
        """Factory: erzeugt das echte Widget; Fehler behandelt der Lifecycle-Aufrufer."""
        if key in ("h265", "h264", "av1"):
            from .convert_widget import ConvertWidget
            return ConvertWidget(key)
        elif key == "iso":
            from .iso_widget import ISOWidget
            widget = ISOWidget()
            widget.handoff_requested.connect(self._handoff_iso_to_converter)
            return widget
        elif key == "merge":
            from .merge_widget import MergeWidget
            return MergeWidget()
        elif key == "mp4_remux":
            from .mp4_remux_widget import MP4RemuxWidget
            return MP4RemuxWidget()
        elif key == "audio_muxer":
            from .audio_muxer_widget import AudioMuxerWidget
            return AudioMuxerWidget()
        elif key == "audio_video_matcher":
            from .audio_video_matcher_widget import AudioVideoMatcherWidget
            return AudioVideoMatcherWidget()
        elif key == "subtitle":
            from .subtitle_widget import SubtitleWidget
            return SubtitleWidget()
        elif key == "hdr_metadata":
            from .hdr_metadata_widget import HDRMetadataWidget
            return HDRMetadataWidget(on_move_scheduled=lambda run: self._enqueue_hdr_move(run))
        elif key == "movie_renamer":
            from .movie_renamer_widget import MovieRenamerWidget
            return MovieRenamerWidget(
                choose_converter=lambda: _choose_renamer_converter(self, self._tab_label, self._ensure_converter_widget),
            )
        elif key == "general_rename":
            from .general_rename_widget import GeneralRenameWidget
            return GeneralRenameWidget()
        elif key == "quality_tester":
            from .quality_tester_widget import QualityTesterWidget
            return QualityTesterWidget()
        return None

    def _enqueue_hdr_move(self, run: dict) -> None:
        from .scheduled_move_recovery import scheduled_move_recovery_for

        scheduled_move_recovery_for(self, self._ensure_converter_widget).enqueue(run)

    def _on_tab_close(self, idx: int):
        if self.tabs.count() <= 1:
            return   # letzten Tab nicht schließen
        key = self.tabs.tabBar().tabData(idx)
        removed_widget = self.tabs.widget(idx)
        if key:
            self._closed_tabs.append((key, idx))
        self.tabs.removeTab(idx)
        # Echte geladene Tabs bleiben im Lazy-Cache und koennen direkt wieder
        # eingehangen werden. Placeholder/Fehlerwidgets sind nicht gecacht und
        # muessen explizit freigegeben werden; removeTab() loescht sie nicht.
        if removed_widget is not None and self._tab_widgets.get(key) is None:
            removed_widget.deleteLater()
        self._set_tab_visible_setting(key, False)

    def _close_current_tab(self):
        self._on_tab_close(self.tabs.currentIndex())

    def _reopen_last_tab(self):
        if not self._closed_tabs:
            return
        key, preferred_idx = self._closed_tabs.pop()
        self._reopen_tab(key, preferred_idx)

    def _reopen_all_tabs(self):
        if self._closed_tabs:
            closed = sorted(self._closed_tabs, key=lambda item: item[1])
            self._closed_tabs.clear()
            existing_keys = {self.tabs.tabBar().tabData(i) for i in range(self.tabs.count())}
            for key, preferred_idx in closed:
                if key not in existing_keys:
                    self._reopen_tab(key, preferred_idx)
                    existing_keys.add(key)
            return
        visible = get_visible_tabs()
        existing_keys = {self.tabs.tabBar().tabData(i) for i in range(self.tabs.count())}
        for key, _ in self._tab_defs:
            if key not in existing_keys and visible.get(key, True):
                self._reopen_tab(key, self.tabs.count())

    def _reopen_tab(self, key: str, preferred_idx: int):
        self._set_tab_visible_setting(key, True)
        visible_index = find_tab_index(self, key)
        if visible_index >= 0:
            self.tabs.setCurrentIndex(visible_index)
            self._ensure_tab_loaded(visible_index)
            return
        label    = self._tab_label(key)
        existing = cached_tab_widget(self, key)
        if existing is not None:
            idx = min(preferred_idx, self.tabs.count())
            self.tabs.insertTab(idx, existing, label)
            self.tabs.tabBar().setTabData(idx, key)
            self.tabs.setCurrentIndex(idx)
        else:
            placeholder = self._make_placeholder(label)
            self._tab_widgets[key] = None
            idx = min(preferred_idx, self.tabs.count())
            self.tabs.insertTab(idx, placeholder, label)
            self.tabs.tabBar().setTabData(idx, key)
            self.tabs.setCurrentIndex(idx)
            self._ensure_tab_loaded(idx)

    def _set_tab_visible_setting(self, key: str | None, visible: bool) -> None:
        self.set_tab_visible_setting(key, visible)

    def set_tab_visible_setting(self, key: str | None, visible: bool) -> None:
        if not key:
            return
        self._settings.setValue(f"tabs/visible/{key}", bool(visible))
        self._settings.sync()
        action = getattr(self, "_tab_actions", {}).get(key)
        if action is not None:
            try:
                previous = action.blockSignals(True)
                action.setChecked(bool(visible))
                action.blockSignals(previous)
            except Exception:
                action.setChecked(bool(visible))

    def _toggle_tab(self, key: str, visible: bool) -> None:
        """Tab direkt aus Ansicht-Menü ein-/ausblenden."""
        self._set_tab_visible_setting(key, visible)
        self._apply_tab_visibility()

    def _open_tab_manager(self):
        dlg = TabManagerDialog(self)
        if exec_owned_dialog(dlg):
            self._apply_tab_visibility()

    def _apply_tab_visibility(self):
        visible = ensure_one_visible_tab(self, get_visible_tabs())
        existing_keys = {self.tabs.tabBar().tabData(i) for i in range(self.tabs.count())}

        # Tabs ausblenden die deaktiviert wurden
        for i in range(self.tabs.count() - 1, -1, -1):
            key = self.tabs.tabBar().tabData(i)
            if key and not visible.get(key, True):
                removed_widget = self.tabs.widget(i)
                self.tabs.removeTab(i)
                if removed_widget is not None and self._tab_widgets.get(key) is None:
                    removed_widget.deleteLater()
                existing_keys.discard(key)

        # Tabs hinzufügen die aktiviert wurden
        for key, _ in self._tab_defs:
            if visible.get(key, True) and key not in existing_keys:
                self._reopen_tab(key, self.tabs.count())
                existing_keys.add(key)

    def _ensure_converter_widget(self, key: str):
        for i in range(self.tabs.count()):
            if self.tabs.tabBar().tabData(i) == key:
                self.tabs.setCurrentIndex(i)
                self._ensure_tab_loaded(i)
                return self._tab_widgets.get(key)

        self._reopen_tab(key, self.tabs.count())
        for i in range(self.tabs.count()):
            if self.tabs.tabBar().tabData(i) == key:
                self.tabs.setCurrentIndex(i)
                self._ensure_tab_loaded(i)
                return self._tab_widgets.get(key)
        return None

    def _handoff_iso_to_converter(self, paths: list[str]) -> None:
        """Übergibt extrahierte MKV-Dateien aus dem ISO-Tab an einen ConvertWidget-Tab."""
        if not paths:
            return
        # Bevorzugte Reihenfolge: h265 → h264 → av1
        priority = ("h265", "h264", "av1")
        loaded = [key for key in priority if cached_tab_widget(self, key) is not None]
        visible = [key for key in priority if find_tab_index(self, key) >= 0]
        for key in loaded or visible or ("h265",):
            widget = self._ensure_converter_widget(key)
            if widget is not None and widget.__class__.__name__ == "ConvertWidget":
                widget.add_dropped_files(paths)
                self.statusBar().showMessage(
                    f"✅ {len(paths)} Datei(en) vom ISO-Tab an {self._tab_label(key)} übergeben.", 5000
                )
                return
        QMessageBox.warning(
            self,
            "Übergabe fehlgeschlagen",
            "Kein Konverter-Tab (H.265/H.264/AV1) gefunden.\n"
            "Bitte einen Konverter-Tab öffnen und erneut versuchen.",
        )

    def _open_movie_renamer_tab(self) -> None:
        key = "movie_renamer"
        self._settings.setValue(f"tabs/visible/{key}", True)
        if key in getattr(self, "_tab_actions", {}):
            self._tab_actions[key].setChecked(True)
        for i in range(self.tabs.count()):
            if self.tabs.tabBar().tabData(i) == key:
                self.tabs.setCurrentIndex(i)
                self._ensure_tab_loaded(i)
                return
        self._reopen_tab(key, self.tabs.count())

    def _open_quality_tester_tab(self) -> None:
        key = "quality_tester"
        self._settings.setValue(f"tabs/visible/{key}", True)
        if key in getattr(self, "_tab_actions", {}):
            self._tab_actions[key].setChecked(True)
        for i in range(self.tabs.count()):
            if self.tabs.tabBar().tabData(i) == key:
                self.tabs.setCurrentIndex(i)
                self._ensure_tab_loaded(i)
                return
        self._reopen_tab(key, self.tabs.count())

    def _open_audio_video_matcher_tab(self) -> None:
        key = "audio_video_matcher"
        self._settings.setValue(f"tabs/visible/{key}", True)
        if key in getattr(self, "_tab_actions", {}):
            self._tab_actions[key].setChecked(True)
        for i in range(self.tabs.count()):
            if self.tabs.tabBar().tabData(i) == key:
                self.tabs.setCurrentIndex(i)
                self._ensure_tab_loaded(i)
                return
        self._reopen_tab(key, self.tabs.count())
