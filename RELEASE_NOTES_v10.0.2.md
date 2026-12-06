# DragonTools 10.0.2 – HDR-Metadaten und Auto-Crop

Veröffentlicht am 06.12.2026.

## HDR-Metadaten

Beim Ergänzen von HDR10+ und Dolby Vision 8.1 bleiben die MKV-Videospurkennzeichen erhalten, einschließlich Originalsprache, Synchronfassung, Kommentar und Barrierefreiheit. Ein nicht angegebenes Originalsprache-Kennzeichen bleibt nicht angegeben.

Der Metadaten-Remux übernimmt das Pixelseitenverhältnis exakt. Dadurch führen auch nach Crop und Skalierung entstandene rationale Seitenverhältnisse nicht mehr zum Abbruch der Ausgabeprüfung. Die Korrekturen gelten sowohl für die Konvertierung als auch für den Reiter Bildmetadaten. Die Prüfungen für Spuren, Videoformat, Zeitstempel und dynamische Metadaten bleiben aktiv.

## Auto-Crop

Auto-Crop erhält alle innerhalb der gewählten Analyse erkannten Bildbereiche. Dunkle Szenen oder Titel im Vorspann können dadurch einen später in der Analyse sichtbaren Bildbereich nicht mehr verdrängen. Beim Mehrpunktmodus werden die Bildbereiche aller erfolgreichen Prüfpunkte gemeinsam berücksichtigt.

Die Analyse prüft ausgewählte Ausschnitte. Bei wechselnden Bildformaten empfehlen sich mehrere Prüfpunkte oder die IMAX-Einstellung. Bereits abgeschnittene Bildinhalte lassen sich nur durch eine erneute Konvertierung der unbeschnittenen Quelle wiederherstellen.

## Installation

Das Windows-ZIP vollständig entpacken und die EXE neben dem Ordner Daten starten. Externe Medienwerkzeuge werden gemäß TOOLS_INSTALLIEREN.txt separat eingerichtet. Der Dragon HDR10+ Generator ist enthalten.

Das bestehende Handbuch bleibt als Referenz für die Bedienung enthalten; diese Release-Hinweise beschreiben die Korrekturen in 10.0.2.
