# DragonTools 10.0.1 – Dolby Vision und Stabilisierung

## HDR10+ und Dolby Vision

- Dolby Vision 8.1 lässt sich für geeignete HDR10- und HDR10+-Quellen optional erzeugen. Vorhandenes HDR10+ kann als Grundlage dienen.
- Der Dragon HDR10+ Generator unterstützt Profil A mit Szenenstatistik und Profil B mit einstellbarer Referenzhelligkeit. Der Windows-Download enthält die Generator-Version 0.3.0.
- Der neue Tab **Bildmetadaten** ergänzt HDR10+, Dolby Vision 8.1 oder beides per Remux. Er zeigt Videodauer und Bearbeitungszeit. Nach Prüfung kann DragonTools die Quelldatei ersetzen.
- Ergebnisse können nach jeder Datei, am Ende des Auftrags oder zu einer Uhrzeit nach lokaler Computerzeit verschoben werden.

## Vorschau und Stabilität

- Die Regelvorschau zeigt geplante HDR10+- und Dolby-Vision-8.1-Erzeugung. Protokollnamen unterscheiden Auftragstyp, Kurzlog und Vollprotokoll.
- Mehrere wartende Dateien lassen sich auch bei laufender Konvertierung im Kontextmenü als **Nur verschieben** markieren. Die gewählte Verschieberegel gilt auch für diese Dateien.
- Beim Einfügen von Untertiteln kann der geprüfte Remux die Originaldatei unter ihrem bisherigen Namen ersetzen.
- ComfyUI startet nur bei aktivierter SDR→HDR-Verarbeitung mit entsprechend gewähltem Backend.

## Windows

Das ZIP vollständig entpacken und `DragonToolsV10.0.1.exe` neben `Daten` starten. Die Einrichtung externer Medienwerkzeuge steht in `Daten/TOOLS_INSTALLIEREN.txt`. Der Builder im Quellprojekt heißt `build.bat`.
