# DragonTools 10.0.4

Stand 10.12.2026

## Stapelprüfung und Wiederaufnahme

- Die Stapelvorschau verwendet den Codec der einzelnen Datei, reserviert Ausgabenamen innerhalb des Stapels und meldet mehrfach geplante endgültige Ziele.
- Schreibprobe und freier Speicher werden je Zielordner und Vorprüfung einmal ermittelt. Zielkonflikte werden weiterhin je Datei geprüft.
- Standarduntertitel folgen der geplanten Standardtonspur im Ausgabecontainer. Die Konvertierung und der Simulator verwenden den bereits berechneten Audioplan.
- Abgeschlossene Zwischenstände können bei gleicher Quelle und gleichen Verarbeitungseinstellungen erneut geprüft werden. Der Auftrag setzt bei Ausgabeprüfung, Dolby-Vision-8.1-Erzeugung oder Dateiübernahme an. Ein neuer Encode ist dann entbehrlich.

## Verschiebedialog und Bildmetadaten

- Bildmetadaten verarbeitet bis zu drei Dateien gleichzeitig. Extraktion, Metadaten-Erzeugung und Injektion laufen je Datei in der erforderlichen Reihenfolge.
- Der Verschiebedialog gibt „Starten“ erst nach der Zielordnersuche und der Auswahl bei mehrdeutigen Treffern frei.

## Audio und Renamer

- In den Audioregeln bleibt die Einstellung Alle erhalten. Die automatische Auswahl setzt eine Standardspur und erklärt ausgelassene Spuren. Als Sprachrückfall kann DragonTools die beste vorhandene Spur wählen.
- Automatische und manuelle Renamer-Suchen verwenden dieselben Zeitgrenzen. Unvollständige Antworten der Metadatenanbieter werden angezeigt.
- Seit dem letzten öffentlichen Stand ergänzen Bildmetadaten das Entfernen und Umstellen von HDR10+ ohne erneuten Encode, getrennte DV- und HDR+-Schalter, HEVC-Wiedergabeprofile sowie kurze Wiedergabetests. Die HDR10+-Analyse zeigt ihren Fortschritt an.
