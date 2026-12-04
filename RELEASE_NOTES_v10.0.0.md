# DragonTools 10.0.0 – 04.12.2026

## Update und Installation

- Die Updateprüfung meldet stabile GitHub-Releases mit vollständig hochgeladenem Windows-ZIP und SHA-256-Datei. Sie zeigt die Downloadgröße und öffnet die Release-Seite.
- Das Windows-ZIP vollständig in einen eigenen Ordner entpacken und `DragonToolsV10.0.0.exe` neben `Daten` starten. Externe Medienwerkzeuge stehen separat bereit.

## Verarbeitung und Auftragsverlauf

- Der Regel-/Profil-Simulator und der Batch-Preflight halten bis zu 1.024 erfolgreiche Quellanalysen für die anschließende Verarbeitung bereit.
- Die Speicherprüfung berücksichtigt die zweite temporäre MKV beim Einbetten von ASS. Mehrere SRT-Spuren werden gemeinsam extrahiert.
- Unter Datei → Auftragsverlauf lassen sich Fehler und offene Nachbearbeitung filtern. Der Dialog zeigt Protokolle an und reiht fehlgeschlagene Konvertierungen mit ihren Dateivorgaben und einem gespeicherten Encoderprofil erneut ein.

## Enthaltene Änderungen aus 9.9.8

- Globale SRT-zu-ASS-Formatierung mit verstellbarer Schrift, Größe, Position, Kontur und Schatten. MKV übernimmt die formatierte Spur, MP4/MOV erhält eine ASS-Sidecar-Datei.
- Der Untertitel-Tab übernimmt Standard- und Forced-Kennzeichen aus den Zusätzen `.default` und `.forced`. Das Einfügen in MKV erhält zusätzliche Coveranhänge.
- Der HDR10+-Generator verarbeitet geeignete HDR10-Quellen mit Dolby Vision Profil 8. Strip-Only kann HDR10+ beim Remux ergänzen.

## Build und Tests

- Die automatischen Prüfungen berücksichtigen Qt-Einstellungen unter Python 3.12 und die nativen Dateioperationen unter Windows und Linux.
