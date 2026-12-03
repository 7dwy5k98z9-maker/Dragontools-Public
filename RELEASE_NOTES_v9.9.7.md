# DragonTools 9.9.7 – 03.12.2026

## Warteschlange und Verschieben

- Wähle im Rechtsklickmenü **Nur verschieben …** für eine Datei oder **Nur Auswahl verschieben …** für markierte Einträge. Prüfe danach die Zielordner und bestätige den Lauf. Erfolgreich verschobene Dateien verschwinden aus der Liste. Die anderen Einträge behalten ihre Einstellungen und Ziele.
- Vorübergehend abgelehnte Starts fälliger gespeicherter Verschiebepläne werden frühestens nach 15 Sekunden erneut geprüft. Geänderte Dateien und Zielkonflikte bleiben zur Prüfung stehen.

## Vorschau und Qualität

- Der Regel-/Profil-Simulator zeigt Fortschritt und lässt sich abbrechen. Medieninfo und Simulator bilden globales und dateibezogenes Strip-Only ab.
- Geräteprofile vergleichen Quelle und erwartete Ausgabe. Eigene Profile unterstützen Container-/Codec-Paare. Fehlende Angaben zu aktiven Grenzwerten erscheinen als „Manuell prüfen“.
- Gültige Paketstichproben für kopierte Audio-Bitraten werden zwischen Vorschau und Konvertierung wiederverwendet. Der Speichercheck bezieht das Dateigrößenziel mit Reserven ein.
- Der Qualitätstester zeigt Clipgröße, Ziel- und Ist-Videobitrate, Encodezeit und VMAF. CPU und NVENC können einen aus dem Dateigrößenziel berechneten Testlauf verwenden. Die VMAF-Zielsuche unterstützt Mindestwerte pro Ausschnitt. Für SVT-AV1 kann Filmkorn-Synthese gewählt werden.

## Dateien umbenennen

- Der Reiter **Dateien umbenennen** führt Text- oder Regex-Ersetzungen in einer eigenen Dateiliste aus und zeigt Zielkonflikte in der Vorschau. Benannte Regelsätze werden im Einstellungsbackup gesichert.
- **Rücknahme …** zeigt die protokollierten Dateinamen eines Stapels. DragonTools prüft Identität und Namenskonflikte und benennt die geeigneten Dateien zurück.
- Der Film-/Serien-Renamer verwendet vorhandene Sidecar-Nachweise und schreibt beim Umbenennen ein dauerhaftes Wiederherstellungsjournal vor der ersten Änderung. Das spart Dateizugriffe.
