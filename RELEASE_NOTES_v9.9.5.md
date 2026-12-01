# DragonTools 9.9.5 · 01.12.2026

## Verschieben und Warteliste

- Beim laufwerksübergreifenden Verschieben wird die Hauptdatei einmal kopiert. DragonTools gleicht danach die Bytezahl ab und prüft die Identität von Quelle und Ziel vor der Quelllöschung. Für Sidecars wie NFO, Untertitel und Trickplay genügen Kopiererfolg und Dateinachweis. Die Verschiebeprüfung liest den Dateiinhalt dafür nicht erneut für SHA-256.
- „Verschieben abbrechen“ beendet den aktiven Verschiebeauftrag auch bei laufender Konvertierung. Noch nicht übernommene Kopien und gesicherte Zielkonflikte werden gemäß Verschiebejournal behandelt.
- „Alle“ leert die Warteliste. Solange eine Konvertierung läuft, fragt DragonTools vorher nach. Der bereits gestartete Konvertierungsauftrag läuft weiter.
- Zielordnernamen für Film und Serie verwenden die Windows-kompatible Bereinigung von Ordnerzeichen.

## Medienanalyse und HDR

- ffprobe liest zuerst die Spuren, Laufzeit und Containerdaten. Der Medieninfo-Dialog zeigt diese Daten, sobald sie vorliegen. MediaInfo ergänzt sie mit bis zu drei Versuchen von je zehn Sekunden. Es probiert die Standardeinstellung, dann ParseSpeed=0.1 und zuletzt ParseSpeed=0. MKVToolNix liefert bei Matroska-Dateien ohne nutzbare ffprobe-Spuren die Trackübersicht.
- Dolby Vision lässt sich aus einem strukturierten DOVI-Datensatz von ffprobe auch ohne MediaInfo erkennen. Bei HDR10+ ergänzt bei Bedarf eine kurze Frame-Probe die Streamdaten. MKVToolNix-Tracknummern dienen der Anzeige. Die Konvertierung benötigt verlässliche globale FFmpeg-Streamindizes.
- Aus 9.9.4 enthalten ist die standardmäßig aktive HDR10-Optimierung für CPU/libx265. DragonTools setzt hdr10-opt=1 nur bei bestätigtem BT.2020/PQ und 10 Bit 4:2:0. Die Option wird in Profilen, Datei-Overrides und Qualitätstests berücksichtigt.

## Windows-Paket

- Der Windows-Build prüft die nativen x64-Laufzeitbibliotheken vor dem Paketbau und kontrolliert die eingebundenen OpenSSL- und UCRT-Dateien.
- Die ZIP enthält DragonTools und den Datenordner mit Python- und Qt-Laufzeit, Hilfe, Handbuch und Änderungshistorie. Externe Medienprogramme werden separat installiert. Die Einrichtung ist in `TOOLS_INSTALLIEREN.txt` beschrieben.
- Die SHA-256-Dateien im Release dienen zur Prüfung von ZIP und EXE.
