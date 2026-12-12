# DragonTools V10.0.5

Version 10.0.5 ergänzt Auto-Crop-Freigaben, den titelbasierten DVD-Fallback und benannte Verschiebeprotokolle. Der Stand vom 12.12.2026 ergänzt NVIDIA RTX Video HDR, drei ComfyUI-Auflösungsmodi, Farbraumanalyse, framegenauen HDR10+-Fortschritt, Profilanzeige und eine gemeinsame Timeout-Aktion. Neu hinzugefügte Dateien übernehmen den aktuellen SDR→HDR-Schalter. Die automatische Episodensuche wiederholt unvollständige TheTVDB-Abfragen. [Release-Hinweise](RELEASE_NOTES_v10.0.5.md)

Version 10.0.4 vom 10.12.2026 gleicht Stapelvorschau und tatsächliche Ausgabe ab. Standarduntertitel folgen der geplanten Tonspur. Geprüfte Zwischenstände sparen bei späten Fehlern einen erneuten Encode. Die Vorprüfung bündelt Schreib- und Speicherabfragen je Zielordner. Bildmetadaten verarbeitet bis zu drei Dateien gleichzeitig. Extraktion, Metadaten-Erzeugung und Injektion laufen je Datei in der erforderlichen Reihenfolge. Der Verschiebedialog gibt „Starten“ erst nach der Zielordnersuche und der Auswahl bei mehrdeutigen Treffern frei.

Version 10.0.3 ergänzt die verlustfreie HDR10+-Bearbeitung, Wiedergabeprofile für HEVC und die Jellyfin-Wiedergabeprüfung. HDR10+ lässt sich nachträglich entfernen, aus vorhandenen Szenendaten auf Profil B umstellen oder neu analysieren. Der DV-Generator ist direkt neben dem HDR+-Generator schaltbar.

Version 10.0.2 vom 06.12.2026 korrigiert den HDR-Metadaten-Remux: Videospurkennzeichen und das exakte Pixelseitenverhältnis bleiben erhalten. Auto-Crop berücksichtigt alle in der Analyse erkannten Bildbereiche und verhindert so den übermäßigen Beschnitt durch dunkle Vorspänne. Die neue statistische Mehrpunktanalyse verteilt eine einstellbare Zahl von Messfenstern über einen gewählten Bereich und berücksichtigt automatische oder eigene Abstände zu Intro und Abspann. Nur verschieben übernimmt namensgleiche Begleitdateien einschließlich Kapitel-XML, JSON, Bildern und Trickplay.

Version 10.0.1 vom 05.12.2026 ergänzt Dolby Vision 8.1, HDR10+ Profil B und den Tab Bildmetadaten. Die Aktualisierung verbessert außerdem Simulator, Protokolle, Verschiebeplanung und das Einfügen von Untertiteln.

Aktualisierung 9.9.8 vom 03.12.2026 ergänzt globale ASS-Formatierung für ausgewählte SRT-Spuren. MKV übernimmt die formatierte Spur, zu MP4/MOV kommt sie als ASS-Sidecar. Beim Einfügen setzen Dateinamenszusätze die Standard- und Forced-Kennzeichen. Der HDR10+-Generator verarbeitet auch geeignete HDR10-Quellen mit Dolby Vision Profil 8.

Aktualisierung 9.9.6 vom 01.12.2026. Fertige Dateien lassen sich nach jeder Datei, nach Abschluss des gesamten Laufs oder zu einer lokalen Uhrzeit verschieben. Bestätigte Transfers verschwinden sofort aus der Warteschlange. Die Medienanalyse nutzt gültige Ergebnisse erneut, und die automatische VMAF-Suche erhält ein Zeitlimit pro Datei. Bei einer einzigen erlaubten Audiospur bevorzugen die automatischen Regeln eine vorhandene gleichwertige Kopierspur. Der Regel-/Profil-Simulator prüft auch Dateien außerhalb der Warteschlange gegen Geräteprofile.

Aktualisierung 9.9.5 vom 01.12.2026. Beim laufwerksübergreifenden Verschieben wird die Hauptdatei einmal kopiert. DragonTools gleicht danach die Bytezahl ab und prüft die Identität von Quelle und Ziel vor der Quelllöschung. Für Sidecars wie NFO, Untertitel und Trickplay genügen Kopiererfolg und Dateinachweis. Die Verschiebeprüfung liest den Dateiinhalt dafür nicht erneut für SHA-256. „Verschieben abbrechen“ beendet den aktiven Verschiebeauftrag auch bei laufender Konvertierung. Noch nicht übernommene Kopien und gesicherte Zielkonflikte werden gemäß Verschiebejournal behandelt. „Alle“ leert die Warteliste. Solange eine Konvertierung läuft, fragt DragonTools vorher nach. Der bereits gestartete Konvertierungsauftrag läuft weiter. ffprobe liest zuerst die Spuren, Laufzeit und Containerdaten. Der Medieninfo-Dialog zeigt diese Daten, sobald sie vorliegen. MediaInfo ergänzt sie mit bis zu drei Versuchen von je zehn Sekunden. Es probiert die Standardeinstellung, dann ParseSpeed=0.1 und zuletzt ParseSpeed=0. MKVToolNix liefert bei Matroska-Dateien ohne nutzbare ffprobe-Spuren die Trackübersicht.

Aktualisierung 9.9.4 vom 17.11.2026: Automatische, abschaltbare HDR10-Optimierung für CPU/libx265. Die Bilddaten am Encoder müssen BT.2020/PQ in 10 Bit 4:2:0 entsprechen. Die Checkbox neben Lookahead wird gespeichert und von Profilen und Datei-Overrides übernommen.


Aktualisierung 9.9.3 vom 08.11.2026: Verkürzte Serientitel: Suchtexte ab drei Wörtern und zehn Zeichen werden zusätzlich mit gleich langen Wortabschnitten längerer Titel verglichen. Ab 85 % Teilübereinstimmung erscheinen passende Provider-Treffer als Fallback zur manuellen Prüfung; der Teiltreffer-Prozentsatz wird angezeigt. Umlautsuche: Bei Filmen werden alle erzeugten Schreibvarianten gesucht und die Provider-Ergebnisse zusammengeführt. Ein früher TheTVDB-Treffer verhindert damit nicht mehr den passenden TMDB-Treffer mit Umlauten. Doppelte identische Ergebnisse werden entfernt. Trefferbewertung: Ein übereinstimmendes Filmjahr gibt keinen pauschalen Bonus mehr auf die Titelähnlichkeit. Unterschiedliche Titel erhalten dadurch keine falschen 100 %. Ein abweichendes Jahr senkt die Bewertung weiterhin. Untertitel extrahieren: Alle Sprachen oder mehrere einzelne Sprachen wählen. Je Video werden alle Spuren der gewählten Sprachen extrahiert. Ist keine gewählte Sprache vorhanden, werden alle Untertitel extrahiert und der Fallback protokolliert. Alle Sprachen ist die Voreinstellung; eine leere Auswahl extrahiert ebenfalls alle. Film-Zielordner ändern: Entspricht der gewählte Ordner dem geplanten Filmordner einschließlich Jahr, werden die Dateien direkt darin gespeichert. Andernfalls wird der geplante Filmordner darunter angelegt. Beispiel: Film (2026) direkt verwenden oder unter Film den Unterordner Film (2026) anlegen. Serien behalten ihre Staffelstruktur.

DragonTools ist eine Windows-Anwendung zur Analyse, Konvertierung und Verwaltung von Video-, Audio- und Untertiteldateien. Profile und Regeln helfen bei wiederkehrenden Aufgaben. Die Vorschau zeigt die geplanten Änderungen vor der Verarbeitung.

## Verarbeitung und Medienprüfung

- Video, Audio und Untertitel werden anhand der gewählten Profile verarbeitet. Dolby Vision, HDR10+ und SDR→HDR besitzen eigene Einstellungen und Ausgabeprüfungen.
- Video und ausgewählte Audiospuren werden mit ihren jeweiligen Quelldauern geprüft. Ein passender Audio-Nachlauf gilt auch bei Strip-Only als gültig.
- Bei einer unplausiblen MKV-Laufzeit folgt auf den normalen Remux die Prüfung einer Timestamp-Reparatur anhand der verlässlichen Bildrate und Dauer des Originals.
- Untertitel lassen sich als interne Spuren oder Begleitdateien verwalten. Sprache, Titel und Default-/Forced-Kennzeichnungen werden bei der Ausgabe berücksichtigt.

## Renamer und Metadaten

- Filme und Serien erhalten Namensvorschläge aus TMDB oder TheTVDB. Der Metadaten-Browser unterstützt die manuelle Zuordnung von Titeln und Episoden.
- **Staffel prüfen** und **Serie prüfen** vergleichen erkannte Einträge mit ihrer gewählten Metadatenquelle. Die Tabelle zeigt vollständige und fehlende Staffeln, Specials und fehlende Folgen; sie lässt sich als CSV exportieren.
- Das Umbenennen läuft im Hintergrund. Dabei bleiben die Dateiendung und vorhandene Zieldateien geschützt. Der Videoinhalt wird für diese Namensänderung nicht vollständig eingelesen.
- **Dateien umbenennen** wendet eine Textsuche oder ein reguläres Muster auf eine eigene Liste mit beliebigen Dateitypen an. Die Vorschau zeigt die Zielnamen und Konflikte vor der Bestätigung.

## Bedienung und Vorschau

Neben den Pfeilen der Warteschlange stehen die Schnellschalter **HDR+ Generator**, **SDR → HDR** und **Watch-Folder**. Der Regel-/Profil-Simulator und die Medieninfo zeigen den geplanten **Ausgabecontainer** anhand derselben Dateieinstellungen wie die Verarbeitung.

## Warteschlange und Dateiverwaltung

- Entfernte, abgeschlossene oder abgebrochene Dateien lassen sich wieder hinzufügen, sobald kein aktiver Auftrag dieselbe Datei verarbeitet.
- Wiederherstellung, Verschieben und Nachbearbeitung berücksichtigen Video und Begleitdateien gemeinsam. Die Journal-Wiederherstellung läuft beim Programmstart im Hintergrund.
- Erfolgreiche Serienumbenennungen geben ihre bestätigte Metadatenzuordnung innerhalb derselben Sitzung an die Zielordner-Vorabprüfung weiter.
- Nach erfolgreicher Ausgabeübernahme werden die unveränderten, verworfenen Timestamp-Reparaturkopien desselben Auftrags bereinigt.
- Beim Verschieben auf ein anderes Laufwerk prüft DragonTools die Hauptdatei anhand der Bytezahl. Für Begleitdateien genügt ein erfolgreicher Kopiervorgang.
- Beim Ersetzen eines Films werden vorhandene Trickplay-Daten vor dem Video gesichert. Fehlende optionale Trickplay-Daten verhindern das Verschieben nicht.

## Dokumentation und Windows-Paket

Die HTML-Hilfe beschreibt die Bedienung des aktuellen Programms. Das eigenständig aufgebaute Anwender-, Referenz- und Entwicklerhandbuch wird aus seiner Word-Quelle gepflegt; Kapitel, Tabellen und technische Referenzen bleiben erhalten. Das V9-Changelog ist nach technischen Fachbereichen und Unterpunkten gegliedert. Die Historien älterer Hauptversionen bleiben separat verfügbar.

Externe Medienwerkzeuge sind nicht im Git-Repository oder im öffentlichen Windows-Paket enthalten. Sie werden anhand von `TOOLS_INSTALLIEREN.txt` separat eingerichtet. Die Anwendung besteht aus der EXE und dem zugehörigen Ordner `Daten`; beide bleiben beim Entpacken zusammen.

## Voraussetzungen

- Windows 10 oder neuer
- Python 3.12 oder 3.13

Die CI prüft beide Python-Versionen unter Linux und Windows. Zusätzlich wird unter Windows eine eingefrorene `DragonToolsSmoke.exe` mit PyInstaller gebaut und über `--smoke-test` gestartet; HDRTVDM besitzt einen verpflichtenden CPU-Lifecycle-Test. Reale DV/HDR-Roundtrips laufen auf dem gelabelten self-hosted Windows-Runner bei `v*`-Release-Tags oder manuell, sobald `DRAGONTOOLS_MEDIA_RUNNER_ENABLED=true` für das Repository gesetzt ist. Ohne diesen Runner erfolgt die native Freigabeprüfung lokal.
- Git zum Klonen und Aktualisieren des Projekts
- FFmpeg und FFprobe für die grundlegende Medienanalyse und -verarbeitung
- weitere Werkzeuge abhängig von den verwendeten Funktionen

Die Python-Abhängigkeiten sind nach Einsatzzweck aufgeteilt:

- `requirements-runtime.txt`: Anwendung starten
- `requirements-optional.txt`: optionale Bildanalyse; bindet die Whisper-Abhängigkeiten ein
- `requirements-whisper.txt`: freigegebene `faster-whisper`-/CTranslate2-Versionen für Spracherkennung und EXE-Build
- `requirements-test.txt`: Tests ausführen
- `requirements-build.txt`: vollständigen Windows-Build erstellen

## Projekt herunterladen und starten

```powershell
git clone https://github.com/7dwy5k98z9-maker/Dragontools.git
cd Dragontools
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-runtime.txt
python DragonToolsV9.py
```

Für optionale Bildanalyse und Audio-Spracherkennung bei einem Quellstart zusätzlich:

```powershell
python -m pip install -r requirements-optional.txt
```

Beim offiziellen Windows-Build prüft `build.bat` vor PyInstaller `faster_whisper` und `ctranslate2` **inklusive der freigegebenen Versionsgrenzen**. Fehlen die Pakete oder liegen sie außerhalb der Constraints, installiert/repariert der Builder ausschließlich `requirements-whisper.txt` per `pip` und prüft danach erneut. NumPy/OpenCV werden dabei nicht verändert. PyInstaller sammelt beide Whisper-Pakete anschließend explizit ein. Die fertige EXE installiert beim Benutzer **keine Python-Pakete**. Nur das konfigurierte Whisper-Modell wird beim ersten tatsächlichen Einsatz heruntergeladen und danach aus dem lokalen Cache verwendet.

## Externe Werkzeuge

Die Programme werden bewusst nicht mit diesem Repository verteilt. Lade sie ausschließlich von den verlinkten Projektseiten herunter und beachte ihre jeweiligen Lizenzen und Nutzungsbedingungen.

| Werkzeug | Verwendung in DragonTools | Offizielle Downloadquelle | Erwarteter Speicherort |
| --- | --- | --- | --- |
| FFmpeg und FFprobe | Medienanalyse, Konvertierung, Remuxing und zahlreiche Kernfunktionen | [FFmpeg Download](https://ffmpeg.org/download.html) – unter Windows einen dort verlinkten Windows-Build verwenden | `third_party/FFmpeg/ffmpeg.exe` und `third_party/FFmpeg/ffprobe.exe` |
| MKVToolNix | MKV-Remuxing, Extraktion und Bearbeitung von Track-Metadaten | [MKVToolNix Downloads](https://mkvtoolnix.download/downloads.html) – portable 64-Bit-Ausgabe empfohlen | kompletter Inhalt unter `third_party/MKVToolNix/`, darunter `mkvmerge.exe`, `mkvextract.exe`, `mkvinfo.exe` und `mkvpropedit.exe` |
| MediaInfo CLI | Erweiterte Medien-, HDR- und Dolby-Vision-Erkennung | [MediaInfo für Windows](https://mediaarea.net/en/MediaInfo/Download/Windows) – die 64-Bit-CLI-Ausgabe wählen | `third_party/Mediainfo/MediaInfo.exe` |
| GPAC / MP4Box | MP4-Muxing und MP4-Timestamp-Reparatur | [GPAC Downloads](https://gpac.io/downloads/gpac-nightly-builds/) – stabilen Windows-64-Bit-Build verwenden | `third_party/GPAC/mp4box.exe` |
| dovi_tool | Dolby-Vision-RPU extrahieren, bearbeiten und injizieren | [dovi_tool Releases](https://github.com/quietvoid/dovi_tool/releases) – `x86_64-pc-windows-msvc` für übliche 64-Bit-PCs | `third_party/dovi_tool/dovi_tool.exe` |
| hdr10plus_tool | HDR10+-Metadaten extrahieren und injizieren | [hdr10plus_tool Releases](https://github.com/quietvoid/hdr10plus_tool/releases) – `x86_64-pc-windows-msvc` für übliche 64-Bit-PCs | `third_party/hdr10plus_tool/hdr10plus_tool.exe` |
| HandBrake | Externes Konvertierungswerkzeug und HandBrake-Profile | [HandBrake Downloads](https://handbrake.fr/downloads.php) | kompletter Programmordner unter `third_party/HandBrake/`, mit `HandBrake.exe` oder `HandBrakeCLI.exe` |
| MakeMKV | ISO-, DVD- und Blu-ray-Workflows | [MakeMKV Download](https://www.makemkv.com/download/) | kompletter Programmordner unter `third_party/MakeMKV/`, mit `makemkvcon64.exe` oder `makemkvcon.exe` |
| Rename My TV Series | Optionales externes Werkzeug zur Serienumbenennung | [Rename My TV Series 2](https://www.tweaking4all.com/home-theatre/rename-my-tv-series-v2/) | kompletter Programmordner unter `third_party/rmts/`, mit `RenameMyTVSeries.exe` |

Nicht jede Funktion benötigt alle Werkzeuge. Fehlende optionale Werkzeuge deaktivieren oder begrenzen nur die zugehörigen Arbeitsabläufe. Der vollständige EXE-Build erwartet hingegen sämtliche oben genannten Ordner und Programme.

Der eigenständige **Dragon HDR10+ Generator** ist ein DragonTools-Unterprojekt mit eigener EXE/CLI. Er wird getrennt gebaut und lässt sich direkt aus PowerShell nutzen.

Unter **Einstellungen → SDR → HDR / ComfyUI** stehen **NVIDIA RTX Video HDR (PQ)** und **HDRTVDM / LSN** zur Auswahl. Die lokale Bridge verarbeitet CFR-Video frameweise, erzeugt 10-Bit-PQ/BT.2020 und übernimmt danach die Audio- und Untertitelregeln. **Performance**, **Balanced** und **Maximum Quality** bestimmen, an welcher Stelle die Skalierung erfolgt. Die optionale Farbraumanalyse unterstützt fehlende SDR-Farbkennungen und die Umrechnung von bekanntem BT.601 nach BT.709. [ComfyUI einrichten](COMFYUI_HDR_SETUP.md)

Der konfigurierbare Autostart schreibt ein eigenes Startprotokoll. Unter **Timeout-Einstellungen → Aktion bei Prozess-Timeout** kann DragonTools bei überwachten Medienprozessen nachfragen oder automatisch abbrechen. Im ComfyUI-Auftrag gilt das gleiche Inaktivitätslimit auch für FFmpeg. Die HDR10+-Generierung zeigt bei bekannter exakter Bildzahl ihren eigenen Prozentfortschritt.

### Dragon HDR10+ Generator direkt per PowerShell

Der Generator akzeptiert einen normalen Video-Container wie MKV/MP4, prüft PQ/ST2084 und BT.2020, scannt jeden Frame zeitlich vollständig und schreibt nur die dynamische HDR10+-JSON. Injection und Remux sind bei direkter CLI-Nutzung separate Schritte.

```powershell
HDRPlusGenerator.exe analyze `
  --input "D:\Videos\Film.mkv" `
  --output "D:\Videos\Film_hdr10plus.json"
```

Optional können die Analysebreite, Szenenerkennung und konkrete FFmpeg-Pfade gesetzt werden:

```powershell
HDRPlusGenerator.exe analyze `
  --input "D:\Videos\Film.mkv" `
  --output "D:\Videos\Film_hdr10plus.json" `
  --analysis-width 512 `
  --scene-threshold 0.32 `
  --min-scene-frames 6 `
  --ffmpeg "C:\Tools\ffmpeg.exe" `
  --ffprobe "C:\Tools\ffprobe.exe"
```

Defaults: `analysis-width=256`, `scene-threshold=0.32`, `min-scene-frames=6`. Höhere Analysebreiten erhöhen die räumliche Messgenauigkeit, nicht die zeitliche Abtastrate; jeder Frame wird weiterhin analysiert. Die Ausgabe ist ein klassisches ST-2094-40-**Profile-A**-JSON. Der Generator erfindet bewusst keine Profile-B-Knee-/Bezier-Kurven.

In DragonTools kann die Erzeugung global oder per Datei (`HDR10+ erzeugen`) aktiviert werden. Der Bereich ist direkt über **Einstellungen → ✨ Dragon HDR10+ Generator** erreichbar; der EXE-Pfad bleibt zentral unter **Einstellungen → Werkzeugpfade**. Bei SDR→HDR wird erst der fertige PQ/BT.2020-HEVC-Stream erzeugt und danach analysiert. Bei einem vorhandenen HDR10-HEVC ohne HDR10+ kann derselbe Ablauf auch nach Strip-Only/Remux erfolgen, ohne das Video erneut zu encodieren.

## Alternative Werkzeugkonfiguration

Beim Start aus dem Quellcode sucht DragonTools Werkzeuge in dieser Reihenfolge:

1. in den innerhalb von DragonTools konfigurierten Werkzeugordnern,
2. im Windows-`PATH`,
3. in den bekannten Unterordnern von `third_party`.

Die Pfade können in DragonTools unter den Einstellungen für externe Werkzeuge ausgewählt werden. Das ist praktisch, wenn die Programme bereits an anderer Stelle installiert sind. Für `build.bat` müssen sie trotzdem in der oben beschriebenen `third_party`-Struktur vorhanden sein.

## Empfohlene Ordnerstruktur

```text
Dragontools/
├── DragonToolsV9.py
├── build.bat
├── dragontools/
├── dragon_hdr10plus_generator/
├── Handbuch/
├── Bilder/
├── icon/
└── third_party/
    ├── FFmpeg/
    │   ├── ffmpeg.exe
    │   └── ffprobe.exe
    ├── MKVToolNix/
    ├── MakeMKV/
    ├── GPAC/
    │   └── mp4box.exe
    ├── HandBrake/
    ├── Mediainfo/
    │   └── MediaInfo.exe
    ├── dovi_tool/
    │   └── dovi_tool.exe
    ├── hdr10plus_tool/
    │   └── hdr10plus_tool.exe
    └── rmts/
        └── RenameMyTVSeries.exe
```

## Tests

```powershell
python -m pip install -r requirements-test.txt
python -m pytest -m "not dv_hdr_integration"
```

Die echten Dolby-Vision-/HDR10+-Integrationstests benötigen zusätzlich `dovi_tool`, `hdr10plus_tool` und MP4Box sowie geeignete Testmedien.


## Architektur und Laufzeitverhalten

DragonTools folgt im aktuellen Stand einer Fassaden-/Fachmodul-Struktur. Öffentliche Widgets, Worker und Core-Einstiegspunkte bleiben klein und delegieren an Module mit klarer Verantwortung. Das ist insbesondere bei sicherheitskritischen Bereichen wie Move/Replace, Output-Commit, Backup/Restore und Duration-Repair wichtig, weil Dateisystemoperationen und Datenbankänderungen dadurch separat geprüft werden können.

Einige Laufzeitregeln sind bewusst festgelegt:

- SQLite-Suchen laufen ohne unnötige Schema-Writes; die GUI-Suche wird in einem Worker ausgeführt und übergibt nur die Ergebnisse an den GUI-Thread.
- Serien-Lookups nutzen zuerst den indexierten `normalized_title`; langsame Legacy-Vergleiche sind nur Fallback für alte oder inkonsistente Datenbanken.
- NFO-Scans führen NAS-/XML-I/O außerhalb langer SQLite-Schreibtransaktionen aus und committen Ergebnisse in kurzen Batches.
- Online-Metadaten unterscheiden zwischen längerlebigem Suchcache und einem frischen Batch-Cache für finale Verarbeitung. Mehrere Folgen derselben Serie können dadurch eine frisch geladene Episodenliste gemeinsam verwenden.
- Externe Tool-Prozesse laufen über zentrale Timeout-/Abort-/Lifecycle-Grenzen. Diagnosemarker enthalten nach Möglichkeit die konkrete Mediendatei statt nur den Prozessnamen.

## Trickplay und asynchrones Postprocessing

Jellyfin-NFO und Trickplay laufen nach erfolgreicher Medienverarbeitung als Postprocessing. Trickplay wird transaktional über eine Partial-Struktur erzeugt und erst nach erfolgreichem Abschluss committed; bei Problemen bleibt ein vorhandener Bestand geschützt bzw. wird zurückgerollt.

Der aktuelle Async-Koordinator behandelt einen erfolgreich an den ThreadPool übergebenen Auftrag als eindeutig gestartet. Ein Fehler in Logging oder GUI-Signalweitergabe darf deshalb keinen zweiten synchronen NFO-/Trickplay-Lauf derselben Datei auslösen. Native PyQt-Signale werden über `.emit(...)` angesprochen; der frühere Fehler `TypeError: native Qt signal is not callable` wird damit an der zentralen Logging-Grenze verhindert.

`crash_state.json` ist primär ein **Aktivitätsmarker** für den zuletzt überwachten Toolzustand. Eine vorhandene Datei mit `active: true` beweist für sich allein keinen FFmpeg-Absturz. Für echte unbehandelte Ausnahmen sind die Crash-/ErrorReports maßgeblich.

## Sichere Timestamp-Reparatur

Bei einer unplausiblen Ausgabelaufzeit versucht DragonTools zuerst einen verlustfreien Container-Remux. Für eindeutig erkannte MKV-Timestampfehler folgt eine Reparatur mit dem FFmpeg-`setts`-Bitstreamfilter; steht dieser Filter nicht zur Verfügung oder scheitert der Versuch, kann DragonTools auf einen ebenfalls verlustfreien `+genpts+igndts`-Remux ausweichen.

Jeder Reparaturkandidat wird vor dem Ersetzen erneut auf Laufzeit, Lesbarkeit, Video-, Audio- und Untertitelspuren sowie Attachments geprüft. FFprobe und MediaInfo dienen dabei als voneinander unabhängige Gegenprüfung. Ein Werkzeugfehler, ein Streamverlust oder widersprüchliche Ergebnisse verwerfen den Kandidaten. Die Quelldatei wird in diesem Fall weder ersetzt noch anschließend verschoben. Verworfene Timestamp-Kandidaten werden, soweit möglich, unter `Archiv\Timestamp_Reparatur` abgelegt, damit fehlerhafte Reparaturversuche später nachvollzogen werden können.

## Jellyfin-Mediathek importieren

DragonTools liest aktuelle Jellyfin-Datenbanken mit `BaseItems` und `MediaStreamInfos` ausschließlich als Quelle und erzeugt daraus eine eigene funktionale SQLite-Mediathek. Übernommen werden Filme, Serien, Staffeln, vorhandene Episoden und sonstige Videodateien einschließlich Pfad, Dateigröße, Laufzeit, Container, Auflösung, Video- und Gesamtbitrate, Video-Codec, Profil, Pixelformat, Bittiefe, Bildrate, Bildratenmodus, Frameanzahl, Farbraum, Transferfunktion, Farbprimärwerte, HDR/SDR, HDR10+ und Dolby Vision. Für Audio und Untertitel werden unter anderem Sprache, Codec, Kanäle, Kanalbelegung, Bitrate, Forced-Status, Streamdauer und vorhandene Eventanzahlen gespeichert. Seit Schema 6 werden zusätzlich Originaltitel, Provider-IDs (z. B. TMDB/TheTVDB/IMDb), Genres, Tags, Studios, Collections/Filmreihen und schlanke Personenbeziehungen importiert. Personen werden einmalig gespeichert und nur mit den Medien verknüpft; Biografien, Bilder und andere Personendetails werden nicht übernommen. Playlists und reine Metadatenpfade bleiben ausgeschlossen.

Vor dem Import wird ein konsistenter Read-only-Snapshot einschließlich vorhandener WAL-Daten erzeugt und mit SQLite geprüft. Eine beschädigte oder unvollständig kopierte Jellyfin-Datenbank ersetzt die vorhandene DragonTools-Mediathek nicht. Gleichwertige Windows-/UNC-Pfade werden beim Neuaufbau nur einmal übernommen.

Neue und bestehende DragonTools-Mediatheken werden kompatibel auf Schema 6 gebracht. Migrationen ergänzen fehlende Spalten vor davon abhängigen Indizes. Der Serien-Lookup nutzt zuerst den indexierten normalisierten Serientitel; ältere `series_title`-/`title`-Vergleiche bleiben nur als Legacy-Fallback. Die GUI-Suche läuft asynchron und reichert Streamdaten gebündelt an, damit große Bestände die Oberfläche nicht durch wiederholte Einzelabfragen blockieren. Zusätzlich zum vollständigen Speicherpfad-Scan gibt es einen leichten NFO-Scan, der ausschließlich bereits bekannte Mediathek-Pfade prüft und weder MediaInfo noch ffprobe noch einen rekursiven NAS-Scan startet. Er speichert NFO-Status, Pfad, Typ und Zeitstempel und unterscheidet unter anderem `present`, `missing`, `unreachable`, `invalid` und `unreadable`. Ein offline gegangener NAS-/Share-Pfad wird als `unreachable` behandelt; vorhandene NFO-Prüfdaten bleiben erhalten. Aus NFOs gelesene Titel, Staffel/Folge, Jahr und Provider-IDs werden getrennt gespeichert und mit der Mediathek verglichen, ohne deren Metadaten zu überschreiben. Die NFO-Erstellung selbst verwendet weiterhin die Online-Metadatenabfrage und nicht die Mediathek-DB. Die Suche unterstützt gespeicherte GUI-/SQL-Abfragen; eine eingebaute SQL-Hilfe zeigt Tabellen, Spalten, Datentypen und Beispielabfragen. Trefferlisten bleiben in der GUI aus Performancegründen begrenzt; der CSV-Export führt dieselbe zuletzt ausgeführte Suche ohne Anzeigelimit aus und exportiert alle passenden Datensätze. CSV-Exporte enthalten die erweiterten technischen und NFO-bezogenen Felder.

## Renamer: Staffel und Serie auf Vollständigkeit prüfen

Neben **Metadaten-Browser** stehen **Staffel prüfen** und **Serie prüfen**. Die Auswahl enthält nur erkannte Serien mit einer konkreten TMDB-/TheTVDB-Serien-ID. Im Popup können eine oder mehrere Staffeln beziehungsweise Serien angehakt werden; **Prüfen** fragt ihre jeweilige Metadatenquelle frisch ab und vergleicht die konkreten Folgennummern mit den Zuordnungen der aktuellen Renamer-Liste.

Die Tabelle zeigt vollständige Staffeln, vollständig fehlende Staffeln und einzelne fehlende Folgen. Specials erscheinen als **Staffel 0**. Mehrfachfolgen pro Datei werden berücksichtigt; doppelte Dateien zählen nicht mehrfach. Unterschiedliche Provider und Serien-IDs bleiben getrennt. Alle bei der Quelle gelisteten Folgen werden berücksichtigt, einschließlich angekündigter Folgen. Nicht erkannte Dateien werden nicht einer Serie zugerechnet. Fehlende Zugangsdaten, Abfragefehler oder uneindeutige Providerdaten erscheinen als **Nicht prüfbar**.

**CSV exportieren** speichert die Tabelle mit UTF-8-BOM und Semikolon-Trennzeichen für Tabellenprogramme. Die Funktion vergleicht die Renamer-Liste, keine vorhandene Mediathek außerhalb dieser Liste, und benennt keine Dateien um.

## Renamer: mehrstufige Suche und manuelle Korrektur

Der Film-/Serien-Renamer bewertet Metadatenkandidaten in konfigurierbaren Stufen. Standardmäßig wird zuerst die normale Mindestübereinstimmung von **60 %** verwendet. Gibt es dort keinen Kandidaten, folgen automatisch die Fallback-Stufen **45 %** und **30 %**. Alle drei Grenzwerte sind unter **Regeln → Renamer-Regeln** separat einstellbar. Treffer aus reduzierten Stufen werden sichtbar als Fallback markiert und bleiben prüfbedürftig; die letzte Stufe behandelt mehrere ähnlich schwache Kandidaten bewusst als mehrdeutig statt blind zu raten.

Konfigurierbare Releasegruppen werden nur an den Namensrändern entfernt: `STARS.Show.S01E01`, `[STARS] Show S01E01` und `Show.S01E01-STARS` können bereinigt werden, während ein echter Titel wie `A STARS Story` unangetastet bleibt. Zusätzlich werden `E05S06`/`E05 S06` als Staffel 6, Episode 5 erkannt. `EP01`/`EPISODE01` ohne Staffel bleibt absichtlich unvollständig und löst vor der Providerabfrage eine Staffelabfrage aus; DragonTools rät keine Staffel.

Wenn die automatische Typ-Erkennung falsch liegt, kann eine markierte Zeile gezielt **als Serie** oder **als Film** gesucht werden. Der Suchbegriff kann manuell geändert werden; außerdem lassen sich auf Wunsch alle Provider-Kandidaten ohne Fuzzy-Grenze anzeigen. Die Ergebnistabelle zeigt den tatsächlich gewählten Provider (**TMDB** oder **TheTVDB**) in einer eigenen Spalte.

Wenn der Metadatencache für eine Serienfolge nur einen generischen Platzhalter wie **Folge 10** enthält, fragt der Renamer den Provider einmal frisch am Cache vorbei ab. Liefert TMDB oder TheTVDB inzwischen einen echten Episodentitel, wird der Cache erneuert und der neue Zielname verwendet. Bei TheTVDB kann eine vorhandene Episode ohne brauchbaren Titel zusätzlich über die konfigurierte Fallback-Sprache ergänzt werden. Für finale Rename-/NFO-Läufe kann eine frisch geladene Serien-/Episodenliste innerhalb desselben Batches wiederverwendet werden, sodass zwanzig Folgen nicht zwanzig identische Providerabfragen auslösen. Serienfolgen bleiben dabei im Standard **Serienname - SXXEXX - Episodenname.ext**.

## Regel-/Profil-Simulator

Der Regel-/Profil-Simulator zeigt neben Quelle, Pipeline, HDR/DV, Audio, Untertiteln und Ziel jetzt auch die **berechnete Endauflösung**. Dabei wird dieselbe Downscale-only-Logik wie im Encode-Pfad verwendet. Wenn Auto-Crop aktiv ist und der konkrete Crop erst während der Medienverarbeitung ermittelt werden kann, kennzeichnet der Simulator die Auflösung ausdrücklich als **vor Auto-Crop** statt eine nicht bekannte endgültige Crop-Auflösung zu erfinden.

## Windows-Anwendung bauen

Nach dem abschließenden Verschieben wird die Dateiliste nach Bestätigung des Batch-Abschlussdialogs zuverlässig geleert. Die bis zum Ende gehaltene Startsperre wird während der Abschlussbereinigung nicht als neuer Startvorgang gewertet. Tatsächlich laufende Verschiebevorgänge und doppelte Starts bleiben gesperrt; fehlgeschlagene Dateien können weiterhin gezielt erneut eingereiht werden.

Installiere zunächst die Build-Abhängigkeiten:

```powershell
python -m pip install -r requirements-build.txt
```

Kontrolliere anschließend, dass alle externen Werkzeuge unter `third_party` vorhanden sind, und starte den Build aus einer Eingabeaufforderung im Projektordner:

```cmd
build.bat
```

Ohne Argumente (auch beim Doppelklick) erstellt der Builder einen privaten Build: Die PDF-Datenschutzprüfung wird ausgelassen, sodass ein fehlendes `pypdf` den Build nicht blockiert. `build.bat --private` wählt denselben Modus ausdrücklich. Alle übrigen Release-, Konfigurations- und EXE-Smoke-Prüfungen bleiben aktiv.

Für einen öffentlichen Build verwende `build.bat --public`. Dann prüft der Builder PDF-Inhalte und installiert oder repariert bei Bedarf `pypdf>=5,<7` automatisch in der verwendeten Python-Umgebung. Danach prüft er Import und Version erneut; Installations- oder PDF-Prüffehler brechen den öffentlichen Build ab. Öffentliche Quellarchive behalten ihre verpflichtende PDF-Prüfung unabhängig vom privaten Builder-Modus.

Der fertige Build wird unter `dist/DragonToolsV9.9.3/` abgelegt. `build/` und `dist/` sind lokale Ausgaben und werden nicht in Git gespeichert.

## Programm-Updates über GitHub

DragonTools prüft nach dem Programmstart verzögert und ohne Blockierung der Oberfläche, ob im vorgesehenen öffentlichen Release-Repository eine neuere Version bereitsteht. Die Prüfung kann außerdem jederzeit über **Hilfe → Nach Updates suchen** gestartet werden.

Bei einer neueren Version zeigt DragonTools die Versionsnummer und die Release-Hinweise an. Erst nach Zustimmung wird die GitHub-Downloadseite im Browser geöffnet. Es werden weder Dateien automatisch ersetzt noch Updates ohne Nachfrage installiert.

Ist GitHub nicht erreichbar oder liefert die Releasequelle keine gültige Version, bleibt die automatische Prüfung still. Die private Quellcode-Historie und persönliche Zugangsdaten werden dafür weder benötigt noch übertragen. Ein ausgetauschtes Paket mit derselben Versionsnummer wird nicht als neueres Update erkannt; dafür ist eine höhere Versionsnummer erforderlich.

## Projekt aktualisieren

Lokale Änderungen sollten vor dem Aktualisieren gespeichert oder committed werden. Danach kann der aktuelle Stand abgerufen werden:

```powershell
git pull
```

Eigene Änderungen werden so gespeichert und hochgeladen:

```powershell
git add -A
git commit -m "Änderungen kurz beschreiben"
git push
```

## Hinweise

- API-Schlüssel, Passwörter, lokale Einstellungen und persönliche Daten gehören nicht in Git.
- Die Drittanbieterprogramme werden durch `.gitignore` ausgeschlossen.
- Große fertige Programmpakete gehören später in einen GitHub Release und nicht direkt in die Git-Historie.
- Medien dürfen nur im Rahmen der jeweils geltenden Rechte und Gesetze verarbeitet werden.
