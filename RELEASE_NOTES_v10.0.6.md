# DragonTools 10.0.6

13. Dezember 2026

- **ComfyUI-Starttest.** In den SDR→HDR-Einstellungen startet „ComfyUI-Start testen“ bei Bedarf den gewählten Launcher und prüft die API und die benötigten Workflow-Komponenten. Der Test verwendet die Werte im geöffneten Dialog.
- **Warteschlange.** „Original überschreiben“ und „Nach Abschluss verschieben“ gelten ab Start der nächsten Datei. Im Rechtsklickmenü unter „Datei-Einstellungen“ können beide Optionen für einzelne Dateien gesetzt werden. Der gewählte Zeitpunkt für automatisches Verschieben wird pro Datei übernommen.
- **Encoder.** Symbole kennzeichnen das Wiedergabeprofil und die automatische HDR10-Optimierung.
- **Gespeicherte Einstellungen.** Der Reiter Bildmetadaten speichert Modus, HDR10+-Profil, Referenzhelligkeit, Analysebreite, Ausgabe und Verschiebeoptionen. Untertitel → Einfügen speichert Sprache, Forced, Titel und Ausgabe.
- **HDR-Bildzahl.** Der eingebaute ComfyUI-Workflow verwendet die Bildzahl aus dem Streaming-Durchlauf. Der anschließende Mux prüft diese Zahl. Zwei vollständige Dekodierprüfungen für ältere Bridge-Manifeste entfallen. Eigene Workflows mit fehlenden Encoder-Zahlen werden weiterhin vollständig geprüft.
- **Renamer.** „Umbenennen und zur Konverter-Warteschlange“ fügt die neuen Dateipfade über den regulären Konverter-Import ein. Bei mehreren offenen Konverter-Tabs lässt sich das Ziel wählen. Wenn nur der alternative Provider einen passenden Treffer findet, sucht die optionale zweite Abfrage beim bevorzugten Provider zuerst mit dem Anzeigetitel der Umbenennung. Bei Bedarf folgt der Originaltitel.
- **Mediathek-Datenbank.** Im SQL-Reiter lassen sich Tabellen öffnen, Einträge suchen und ausgewählte Datensätze nach Rückfrage löschen. DragonTools sichert die eigene Datenbank vor der Löschung.
- **Protokolle.** Unter Werkzeuge → Protokolle durchsuchen lassen sich gespeicherte Logs nach Datum, Dateiname, Stichwort und Vorgang filtern.
- **Strip-Only.** AVI-Videos mit fehlenden Pakettimestamps können in MKV übernommen werden. Der AVI-Fallback rekonstruiert die Zeitstempel unter Beibehaltung der Videospur.
