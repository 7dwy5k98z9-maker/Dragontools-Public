# DragonTools 9.9.8 – 03.12.2026

## Untertitel

- Unter Regeln → Untertitel lässt sich SRT → ASS global aktivieren. Voreinstellungen sowie Schrift, Größe, Position, Rand, Kontur und Schatten sind konfigurierbar.
- MKV ersetzt die ausgewählte SubRip-Spur durch formatiertes ASS. Bei MP4/MOV liegt die ASS-Datei neben dem Video. Der Konverter verschiebt sie zusammen mit dem Video.
- Untertitel → Einfügen erkennt .default und .forced. MKV erhält bei der Übernahme zusätzliche Coveranhänge. Sprache, Titel und gewählte Kennzeichen bleiben bei der neuen Spur erhalten.

Beispiel für einen Sidecar mit beiden Kennzeichen ist `Serie - S17E17.de.default.forced.ass`.

## HDR10+

- HDR10+-Generierung erkennt geeignete HDR10-Quellen mit Dolby Vision Profil 8 und zusätzlicher MediaInfo-Farbbeschreibung. Strip-Only kann HDR10+ beim Remux ergänzen. Die Vorschau zeigt Sperrgründe.
- Bei kurzzeitigen Windows-Dateisperren wiederholt DragonTools die Übernahme des HDR-Diagnosearchivs und der geprüften MKV-Ausgabe mit ASS-Spuren.

## Build und Tests

- GitHub Actions installiert die Qt-Systembibliotheken unter Linux und PyInstaller in der Windows-Testumgebung. Die Tests protokollieren blockierte Aufrufe und berücksichtigen die aktuellen pytest-Vergleichsregeln.
