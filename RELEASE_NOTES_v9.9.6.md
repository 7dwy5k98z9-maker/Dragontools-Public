# DragonTools 9.9.6 – 01.12.2026

## Warteschlange und Verschieben

- Unter **Optionen → Verschieben** stehen drei Zeitpunkte zur Wahl. Nach jeder fertigen Datei, nach Abschluss aller Dateien oder zur lokalen Uhrzeit im Format `HH:mm`.
- Im Uhrzeitmodus bearbeitet DragonTools zum Termin die fertigen Ausgaben. Später fertige Dateien folgen direkt. Eine bereits verstrichene Uhrzeit gilt am Folgetag. DragonTools muss bis dahin geöffnet bleiben.
- **Alle** entfernt wartende Einträge. Laufende Konvertierungen und Nachbearbeitungen bleiben erhalten und ihre Ausgaben werden wie geplant verschoben.
- Erfolgreiche Transfers verschwinden einzeln aus der Warteschlange. **Fertige verschieben** zählt die ausstehenden fertigen Dateien, auch nach einem manuellen Teilverschieben.

## Audio, Remux und Qualität

- Wenn die automatische Regel pro Sprache nur eine Spur zulässt, kann DragonTools eine bereits passende Spur kopieren. Eine gleichwertige E-AC-3-Spur mit 5.1 und 640 kbit/s hat dann Vorrang vor einer DTS-Spur, die dafür neu codiert werden müsste. Bei Übernahme beider Spuren bleibt ihre Reihenfolge erhalten.
- Audio-Mux übernimmt Kapitel und wandelt MP4-Textuntertitel bei der Ausgabe als MKV in SubRip um. Bei der MP4-Ausgabe wird der Kapitel-Datenstrom von übrigen Datenspuren unterschieden.
- Für die automatische VMAF-Zielsuche geeigneter SDR-Quellen lässt sich ein Gesamtzeitlimit je Datei setzen. Nach Ablauf verwendet der Converter den eingestellten Qualitätswert.

## Analyse, Diagnose und Dateisicherheit

- Die Medienanalyse speichert gültige Ergebnisse im laufenden Programm und nutzt sie für unveränderte Dateien, Werkzeuge und Prüfoptionen erneut. MediaInfo-Reihenfolge, ParseSpeed und Zeitlimit pro Versuch sind einstellbar.
- **Werkzeuge → Mediendateien nach Geräteprofil prüfen** bewertet Dateien aus dem Dateisystem. Die Tabelle zeigt Container-, Video-, Audio- und Untertitelabweichungen. Ausgewählte Dateien lassen sich in die Warteschlange übernehmen.
- Der Auftragsbericht zeigt Phasendauern, gezählte Werkzeugstarts, Datei-SHA-Lesungen und Paket-SHA-Scans. Parallelverarbeitung und Watch-Folder halten die Zuordnung aktiver Jobs und Profile konsistent.
- Die Dateiübernahme verwendet vorhandene Identitätsnachweise erneut. Nach einer fehlgeschlagenen Prüfung kann DragonTools ein eindeutig identifizierbares Original zurückstellen. Andernfalls bleiben Backup und Journal zur Wiederherstellung erhalten.
