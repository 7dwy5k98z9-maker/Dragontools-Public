# Dragon Tools – Integrationstests

Dieses Dokument beschreibt die realen Qt- sowie DV/HDR-Integrationstests des Quellprojekts. Die normale Anwendung benötigt **keine laufende Testüberwachung**. Die Tests dienen der Entwicklung und Release-Prüfung.

## Standardtests

```powershell
python -m pip install -r requirements-test.txt
$env:QT_QPA_PLATFORM = "offscreen"
$env:DRAGONTOOLS_REQUIRE_QT_TESTS = "1"
python -m pytest -m "not dv_hdr_integration"
```

`DRAGONTOOLS_REQUIRE_QT_TESTS=1` sorgt dafür, dass fehlendes PyQt6/pytest-qt nicht still als Skip behandelt wird. Der GitHub-Workflow führt diese Suite bei Push/Pull-Request auf Windows und Linux aus. Zusätzlich prüft Ruff Syntax- und Undefined-Name-Fehler (`E9,F821,F822,F823`).

## Eigene Geräteprofile im Simulator

```powershell
python -m pytest -q dragontools/tests/test_device_playback.py
```

Die Prüfung legt ein Profil aus einer Vorlage im Qt-Simulator an, bearbeitet es und öffnet den Dialog mit den gespeicherten Werten erneut. Dabei werden Status, Bericht und Löschung geprüft. Weitere Fälle decken die fünf Bildsignale, rationale Bildraten, variable Bildraten, fehlende Videobitraten und den Schutz vor konkurrierenden Änderungen ab.

## Renamer-Laufzeit messen

Im Git-Arbeitsordner mit installierter PyQt6-Laufzeit ausführen.

```powershell
python -m scripts.benchmark_renamer --sizes 10 100 --repeats 3 --latency-ms 20 --slow-first-ms 800
```

Der Benchmark verwendet temporäre lokale Dateien mit je einer SRT- und NFO-Begleitdatei. Er misst die Ordneraufnahme einschließlich Tabellenaufbau, die Vorschlagssuche und das Umbenennen über die Qt-Oberfläche. Nach jedem Lauf prüft er die Namen von Videos und Begleitdateien.

TMDB und TheTVDB liefern simulierte Filmtreffer über die normalen Client- und Cachepfade. Der warme Lauf verwendet mit neu erzeugten Clients den zuvor gefüllten Festplattencache. Beim dritten Lauf beginnt die Suche wieder mit leerem Cache und die erste TheTVDB-Antwort wartet länger.

Die JSON-Ausgabe enthält Mediane in Sekunden und Aufrufzahlen pro Provider. `first_s` misst bis zum ersten angezeigten Vorschlag, `last_s` bis zum letzten und `finished_s` bis zum Ende des Workers. Für Vorher-nachher-Vergleiche dieselben Parameter auf demselben Rechner und Laufwerk verwenden.

Lokale Windows-Baseline für 9.9.6, Stand `b959f89`. Alle Zeiten in Sekunden.

| Dateien | Ordneraufnahme | Letzter Vorschlag, kalt | Letzter Vorschlag, warm | Erster Vorschlag, langsamer Provider | Umbenennen |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 0,005 | 0,519 | 0,064 | 0,839 | 0,511 |
| 100 | 0,023 | 5,164 | 0,651 | 0,842 | 7,945 |

Die kalte Suche mit 100 Filmen löste je 100 simulierte Aufrufe bei TMDB und TheTVDB aus. Die warme Suche kam mit null Aufrufen aus. Diese Werte wurden mit synthetischen Filmnamen und lokalen Testdateien gemessen. Serienbestände, NAS-Zugriffe und echte Providerlatenzen können davon abweichen.

Nach der gebündelten Ordnersuche und dem Pfadindex ergab derselbe Windows-Lauf folgende Mediane in Sekunden.

| Dateien | Ordneraufnahme | Letzter Vorschlag, kalt | Letzter Vorschlag, warm | Erster Vorschlag, langsamer Provider | Umbenennen |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 0,018 | 0,531 | 0,080 | 0,863 | 0,661 |
| 100 | 0,031 | 5,556 | 0,646 | 0,843 | 5,305 |

Beim Umbenennen zählt die Begleitdateiliste, die für jeden beteiligten Quellordner beim ersten Zugriff erfasst wird. Vor der Übernahme prüft die Transaktion die erfassten Begleitdateien und ihre Zielnamen erneut.

Mit parallel abgefragten Providern ergab derselbe Windows-Lauf für die Vorschlagssuche folgende Mediane in Sekunden.

| Dateien | Erster Vorschlag, kalt | Letzter Vorschlag, kalt | Letzter Vorschlag, warm | Erster Vorschlag, langsamer Provider | Letzter Vorschlag, langsamer Provider |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 0,050 | 0,314 | 0,073 | 0,812 | 1,091 |
| 100 | 0,053 | 2,981 | 0,483 | 0,837 | 3,665 |

Der Renamer verarbeitet jeweils einen Dateiauftrag. Bei zwei Providern kann pro Anbieter ein Aufruf gleichzeitig laufen. Identische erzwungene Abfragen innerhalb einer Suche verwenden die bereits erhaltene Antwort. Für Stapelaufträge gelten 8 Sekunden Suchbudget und bis zu 3 Sekunden HTTP-Timeout je Versuch. Priorisierte Einzel- und Auswahlsuchen verwenden 12 Sekunden Suchbudget und bis zu 5 Sekunden HTTP-Timeout. Wiederholungen und das Lesen der Antwort berücksichtigen die verbleibende Zeit. Teilergebnisse bei ausgeschöpftem Budget sind in der Liste zur Prüfung sichtbar.

Manuelle Suchänderungen unterbrechen einen automatischen Auftrag am nächsten Prüfpunkt. Eine laufende Wiederholungswartezeit wird aufgeweckt. Antwortet ein Provider mit HTTP 429 oder einem Wartehinweis, gilt die Provider-Pause auch für die nächsten Renamer-Aufträge. Die vorhandenen Caches und der andere Provider bleiben verfügbar.

## Qualitätstester und automatische VMAF-Geometrie

```powershell
python -m pytest -q dragontools/tests/test_patch23_quality_contracts.py dragontools/tests/test_patch_k_quality_target.py
```

Die Qt-Prüfung lädt dieselben Testordner über den Dateidialog und über den Drag-and-drop-Einstieg. Sie prüft verschachtelte Videodateien, das Überspringen anderer Dateitypen und das Zusammenführen relativer und absoluter Pfadangaben.

Die Workflow-Prüfung vergleicht die Filter in den FFmpeg-Aufrufen für Testencode, VMAF-Referenz und finalen Encode. Sie deckt Auto-Crop, Crop-Normalisierung, Downscale und IMAX ab und prüft, dass die Crop-Erkennung höchstens einmal je Datei läuft. Im nativen Windows-Lauf mit FFmpeg/libvmaf wurden bei einer synthetischen SDR-Quelle mit 1280×960 Pixeln für Testencode und finale Ausgabe jeweils dieselben Abmessungen bestätigt.

| Geometrie | Ausgabe |
| --- | ---: |
| Original | 1280×960 |
| Crop | 1280×800 |
| Downscale auf 480p | 640×480 |
| Crop mit Downscale auf 480p | 768×480 |

## Gemessene H.265-Profile

Im H.265-Tab stehen unter **Profil-Assistent** die Profile **Schnell (NVENC)**, **Ausgewogen (CPU)** und **Platz sparen (CPU)**. Der Vergleich nutzt den Encoder-Argumentbau des Converters. Die drei H.265-Profile können einzeln auf Dateien der Warteschlange angewendet werden.

```powershell
python -m scripts.benchmark_quality_profiles --repeats 3
```

Der Lauf verwendet vier verlustfrei gespeicherte synthetische Szenen mit 1920×1080 Pixeln, 24 Bildern pro Sekunde und vier Sekunden Länge. Die Clips enthalten bewegte Flächen mit leichter Textur, kontrastreiche Animationsflächen, stärkeres simuliertes Korn und einen synthetischen BT.2020/PQ-Farbverlauf. Der Test kodiert jeweils ausschließlich das Video als HEVC Main 10 ohne Skalierung. Er prüft die Bildanzahl und bei HDR die PQ-Signalisierung. SDR misst er mit VMAF und SSIM, den HDR-Clip separat mit 10-Bit-SSIM auf den PQ-Signalwerten.

Lokaler Lauf auf AMD Ryzen 9 9950X3D und NVIDIA GeForce RTX 4080 SUPER mit FFmpeg `2026-09-02-git-9fc8c785e2`. Die Zeit ist je Clip der Median aus drei Encodes. Dateigröße und Qualität stammen jeweils aus dem letzten Encode. Die Zeit in der Übersicht summiert die Mediane der vier Clips. Der VMAF-Mittelwert und der niedrigste VMAF beziehen sich auf die drei SDR-Clips.

| Profil | Einstellung | Encode-Zeit | Ausgabedateien | VMAF Ø | VMAF min. |
| --- | --- | ---: | ---: | ---: | ---: |
| Schnell | NVENC `p6`, CQ 26, Multipass `qres` | 8,89 s | 8,08 MiB | 95,52 | 90,00 |
| Ausgewogen | x265 `medium`, CRF 22 | 39,93 s | 17,66 MiB | 96,56 | 94,21 |
| Platz sparen | x265 `medium`, CRF 25 | 32,28 s | 5,38 MiB | 94,92 | 91,01 |

| Clip | Profil | Encode-Zeit (s) | Größe (MiB) | VMAF | SSIM |
| --- | --- | ---: | ---: | ---: | ---: |
| Bewegung | Schnell | 2,44 | 2,248 | 98,06 | 0,97794 |
| Bewegung | Ausgewogen | 9,01 | 1,077 | 97,24 | 0,97696 |
| Bewegung | Platz sparen | 8,73 | 0,699 | 95,74 | 0,97604 |
| Animation | Schnell | 1,83 | 0,023 | 98,49 | 0,99994 |
| Animation | Ausgewogen | 5,70 | 0,028 | 98,24 | 0,99989 |
| Animation | Platz sparen | 5,46 | 0,025 | 98,00 | 0,99988 |
| Korn | Schnell | 2,82 | 5,548 | 90,00 | 0,74693 |
| Korn | Ausgewogen | 17,67 | 16,419 | 94,21 | 0,79855 |
| Korn | Platz sparen | 10,75 | 4,547 | 91,01 | 0,72915 |
| HDR-PQ | Schnell | 1,80 | 0,263 | – | 0,99976 |
| HDR-PQ | Ausgewogen | 7,55 | 0,133 | – | 0,99969 |
| HDR-PQ | Platz sparen | 7,34 | 0,114 | – | 0,99961 |

Bei Bewegung lieferte NVENC `p6/qres` mit CQ 26 im Vorvergleich 2,25 MiB bei VMAF 98,06. CQ 23 lag bei 4,35 MiB und VMAF 98,50. `p4` war bei CQ 23 nur geringfügig schneller als `p6`. Für Korn erzielte x265 CRF 22 den besten VMAF und SSIM im Profilvergleich. CRF 25 ergab für denselben Korn-Clip rund 72 Prozent weniger Speicherbedarf bei einem niedrigeren SSIM. Für die eigenen Filme sind die drei Profile Startwerte.

## VMAF-Untergrenze, Dateigrößenziel und AV1-Filmkorn

```powershell
python -m pytest -q dragontools/tests/test_patch_k_quality_target.py dragontools/tests/test_video_rate_control.py
```

Die VMAF-Tests prüfen die Untergrenze je Ausschnitt, das vorzeitige Verwerfen anhand des bestmöglichen Mittelwerts und den Rückfall auf die vorgegebene Qualität am Zeitlimit. Der Workflow-Test vergleicht den aus den ausgewählten Audiospuren berechneten Wert im Simulator mit den tatsächlichen FFmpeg-Argumenten der Standardpipeline. Im nativen Windows-Lauf wurden Dateigrößenziel, Spitzenbitrate und deren Kombination für H.264, H.265 und AV1 jeweils auf CPU und NVENC geprüft. Bei SVT-AV1 wird der Puffer intern auf Millisekunden gerundet.

Eine kurze ffprobe-Paketstichprobe ergänzt fehlende Bitraten ausgewählter kopierter Audiospuren. Bei einer zwölf Sekunden langen FFmpeg-MKV-Quelle mit AAC-Audio ohne Bitratenangabe im Spurheader ergab ein Ziel von 2 MiB eine Ausgabe von 1,997 MiB. Die Planung ergab 1.244 kbit/s für das Video. Der FFmpeg-Prüflauf kopierte die ausgewählte Audiospur.

Der Kornclip aus dem H.265-Vergleich wurde zusätzlich bei SVT-AV1, Preset 6, CRF 28 und 10 Bit codiert. Die Zeit ist je Option der Median aus zwei lokalen Encodes. Die Vergleiche beziehen sich auf das synthetische Korn dieses Clips.

| Filmkorn-Stärke | Encode-Zeit | Ausgabedatei | VMAF | SSIM |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 5,50 s | 45,24 MiB | 94,05 | 0,88140 |
| 8 | 5,59 s | 43,77 MiB | 93,67 | 0,87321 |
| 16 | 5,51 s | 39,31 MiB | 92,34 | 0,84084 |

## Dateiübernahme und SHA-Durchsatz

```powershell
python -m pytest -q dragontools/tests/test_move_transaction_core.py dragontools/tests/test_patch17_second_review.py dragontools/tests/test_timestamp_commit_safety.py
```

Der Replace-Test vergleicht die Zahl und Bytezahl der tatsächlichen SHA-Lesungen mit dem Auftragsbericht. Er verändert Quelle oder Staging zwischen Journal und Commit bei gleicher Dateigröße und wiederhergestellter Änderungszeit. Ein zusätzlicher Windows-Test hält einen Schreibgriff offen und prüft dann den Rückfall auf eine vollständige SHA-Lesung. Ein Journal enthält weiterhin vollständige SHA-256-Nachweise für die Wiederherstellung.

Lokaler Windows-NTFS-Lauf mit einer synthetischen 128-MiB-Quelle und einer 96-MiB-Ausgabe. Gemessen wurde nur die Dateiübernahme einschließlich Journal und Cleanup. Die Läufe mit und ohne Wiederverwendung wechselten sich ab. Die Zeiten sind Mediane aus jeweils fünf Durchläufen.

| Dateiübernahme | SHA-Lesungen vorher → nachher | Gelesene Daten vorher → nachher | Laufzeit vorher → nachher |
| --- | ---: | ---: | ---: |
| Gleicher Dateiname | 7 → 4 | 800 → 448 MiB | 1,143 → 0,661 s |
| Containerwechsel | 5 → 3 | 544 → 320 MiB | 0,777 → 0,481 s |

Die Wiederverwendung gilt während einer einzelnen Übernahme und setzt unter Windows einen NTFS-Dateigriff voraus, der beim Prüfen parallele Datenzugriffe zum Schreiben ausschließt. Ist der Griff oder der zusätzliche NTFS-Änderungszeitpunkt nicht verfügbar, wird die Datei vollständig gehasht. Gemessene Zeiten können je nach Laufwerk, Cache und Dateigröße abweichen.

Reparaturkandidaten mit abgelehntem Zeit- oder Spurvertrag werden vor dem Paket-SHA-Scan verworfen. Ein akzeptierter Kandidat muss weiterhin die Paketanzahl und die Nutzdaten seiner Streams nachweisen.

## Verschiebeplanung und Auftragsverlauf nach Neustart

```powershell
python -m pytest -q dragontools/tests/test_scheduled_move_recovery_and_history.py dragontools/tests/test_conversion_job_report.py dragontools/tests/test_conversion_move_schedule.py
```

Der Neustarttest speichert eine fertige Videodatei samt Untertitel und geplantem Ziel. Ein neuer Controller wartet bis zum gespeicherten Datum und zur lokalen Rechnerzeit. Danach übernimmt der reguläre Move-Worker. Er legt sein Transferjournal an, bevor die Vormerkung entfernt wird. Der Test prüft die tatsächliche Zieldatei, den Untertitel und den gemeinsamen Verlaufsdatensatz. Geänderte Quelle, fehlender Untertitel, ausgetauschter Zielordner und verspätet belegter Dateiname bleiben zur Prüfung vorgemerkt. Auf NTFS deckt ein Test auch eine inhaltlich geänderte Datei mit gleicher Bytezahl und zurückgesetzter Änderungszeit ab. Der reguläre Move verwendet weiterhin die Bytezahl und Dateiidentität. Die Neustartprüfung ergänzt Dateisystem-Metadaten und liest keine Videodaten für SHA-256.

Unter **Datei → Geplante Verschiebeaufträge** stehen die gespeicherten Pläne. Bereits fällige Pläne laufen nach erfolgreicher Prüfung weiter. Bei der Option **Sobald alle Dateien fertig sind** erfordert ein unterbrochener Konvertierungslauf die Auswahl des Plans, bevor die bereits fertigen Dateien verschoben werden.

Unter **Datei → Auftragsverlauf** zeigt DragonTools Konvertierung, Nachbearbeitung und Verschiebeversuche anhand der vorhandenen Journale. Beim regulären Converter enthalten neue Einträge die gemessenen Phasen, Werkzeugstarts und SHA-Zähler. Der Export bietet CSV für die tabellarische Ansicht und JSON für die vollständigen erfassten Einträge. Der Test prüft auch den sicheren CSV-Export von Hinweisen, die wie eine Tabellenformel beginnen.

## Reale Dolby-Vision-/HDR10+-Roundtrips

Die Tests in `dragontools/tests/test_real_dv_hdr_integration.py` erzeugen kleine synthetische HEVC-Teststreams. Es werden keine urheberrechtlich geschützten Testvideos benötigt. Geprüft werden:

- Dolby Vision: RPU erzeugen → injizieren → extrahieren → MP4Box muxen → erneut extrahieren und Hash vergleichen.
- HDR10+: Metadaten injizieren → extrahieren/verifizieren.
- Dragon-Tools-Pfade über `DVRpuService`, `DVMP4BoxMuxer`, `HDR10PlusBitstreamService` und den zentralen ToolRunner.

Benötigt werden `ffmpeg`, `ffprobe`, `dovi_tool`, `hdr10plus_tool`, `MP4Box` und `mkvmerge`. Die Werkzeuge können über PATH, die bekannten Dragon-Tools-Werkzeugordner oder explizit über folgende Variablen bereitgestellt werden:

```text
DRAGONTOOLS_FFMPEG
DRAGONTOOLS_FFPROBE
DRAGONTOOLS_DOVI_TOOL
DRAGONTOOLS_HDR10PLUS_TOOL
DRAGONTOOLS_MP4BOX
DRAGONTOOLS_MKVMERGE
```

Strikter lokaler Lauf unter Windows:

```powershell
$env:DRAGONTOOLS_REQUIRE_QT_TESTS = "1"
$env:DRAGONTOOLS_REQUIRE_DV_HDR_INTEGRATION = "1"
python -m pytest -m dv_hdr_integration
```

Im GitHub-Workflow läuft dieser reale Medienlauf auf dem vorgesehenen self-hosted Windows-Runner mit Label `dragontools-media` entweder manuell (`workflow_dispatch`) oder automatisch bei `v*`-Release-Tags. Damit ist er ein striktes Release-Gate, bleibt aber außerhalb normaler Push-/PR-Läufe.

## Move-/Jellyfin-Härtung (Patch AD)

### Transienter Move-Source-Fall

Bei einem Zwischenmove darf ein kurzzeitig nicht erreichbarer Output nicht mehr aus dem Session-State verschwinden. Im Log muss stattdessen eine Warnung mit `bleibt für späteres Verschieben vorgemerkt` erscheinen. Der spätere/finale Move prüft die Quelle erneut.

Für die Diagnose enthält der Warnblock Quelle, echten Dateisystemfehler, Elternordnerstatus, Größe, geplantes Ziel und bekannte Companion-Dateien. Ein erneutes Auftreten sollte daher mit dem vollständigen Dragon-Tools-Log dokumentiert werden; ein manueller Workaround ist für die Ursachenanalyse nicht mehr nötig.

### Zwei direkte Jellyfin-Fallbacks

Wenn zwei Episoden fast gleichzeitig einen Targeted-Refresh-Fehler auslösen, darf nur **ein** `/Library/Refresh` gestartet werden. Der zweite Worker muss entweder den auf Jellyfin bereits laufenden Scan erkennen oder den unmittelbar zuvor von Dragon Tools gestarteten Scan wiederverwenden.

Erwartetes Log-Muster:

```text
⚠️ Gezielte Jellyfin-Aktualisierung fehlgeschlagen; vollständiger Scan gestartet: ...
⚠️ Gezielte Jellyfin-Aktualisierung fehlgeschlagen; bereits laufender vollständiger Scan wird weiterverwendet: ...
```

Ein Fallback ist absichtlich eine Warnung; ein `✅` ist nur für den erfolgreichen Targeted-Refresh bzw. einen explizit konfigurierten Full-Refresh vorgesehen.

## ComfyUI + HDRTVDM Vorbereitung (Patch AI; durch Patch AL erweitert)

Patch AI führte API-, Modell-, Node- und Workflow-Readiness zunächst fail-closed ein. Der damalige TIFF-/Vorbereitungsstand ist historisch und wird ab Patch AL durch den unten beschriebenen ausführbaren Voll-Datei-Streaming-Worker ersetzt. Eine echte AI-HDR-Bildqualitätsabnahme benötigt weiterhin Windows + NVIDIA-GPU + lokale ComfyUI/HDRTVDM-Installation. Der Bridge-/Prozesslebenszyklus wird dagegen in der normalen CI zusätzlich mit CPU-Torch, ImageIO und FFmpeg verpflichtend getestet.

## ComfyUI + HDRTVDM Voll-Datei-Abnahme (Patch AL)

Ab Patch AL ist der ComfyUI/HDRTVDM-Pfad nicht mehr nur Readiness-Vorbereitung, sondern als Voll-Datei-Worker ausführbar. Die Bridge aus `extras/comfyui/DragonTools_HDRTVDM` muss deshalb auf der Testinstallation **aktualisiert** und ComfyUI neu gestartet werden.

Automatisiert geprüft werden unter anderem:

- CFR-Quelle wird bei vollständiger Readiness als angewendetes ComfyUI-Backend gewählt,
- VFR/unklare Framerate startet kein AI-HDR und fällt mit klarer Warnung auf normalen SDR-Encode zurück,
- Voll-Datei-Workflow enthält `DragonHDRTVDMVideoConvert`,
- Pfade mit Leerzeichen/Umlauten und JSON-Argumentlisten werden unverändert übertragen,
- Job-Abbruch adressiert genau die von DragonTools erzeugte `prompt_id`,
- Standardpipeline übernimmt danach Video per `-c:v copy` und wendet bestehende Audio-/Untertitelregeln an,
- fehlende Colorimetry bzw. ComfyUI-Readiness wird klar geloggt und führt kontrolliert zum normalen SDR-Encode,
- Fehler eines bereits gestarteten ComfyUI-HDR-Jobs bleiben harte Auftragsfehler ohne automatischen SDR-Neustart,
- optionaler CPU/PyTorch-Smoke führt mit realem FFmpeg einen kompletten kurzen Stream durch und prüft PQ/BT.2020-Signalisierung.

Für die reale RTX-4080-Abnahme eine kurze vollständige SDR-BT.709-CFR-Datei durch denselben normalen Workflow verarbeiten. Kein separater Testmodus ist nötig. Prüfen/protokollieren:

- ComfyUI-/PyTorch-/CUDA-Version,
- Checkpoint `params_3DM.pth`,
- Input-/Output-Framezahl,
- Peak-VRAM und Laufzeit,
- 10-Bit-Ausgabe, BT.2020, SMPTE ST2084,
- keine temporäre Vollbildsequenz auf Platte,
- Audio-/Untertitelregeln und Burn-in,
- Benutzerabbruch/Cleanup,
- visuelle temporale Stabilität.

Der eingebaute Workflow nutzt zunächst Batchgröße 1 / FP16. Größere Batches oder 2160p-Tiling werden erst nach der realen 16-GB-RTX-4080-Messung festgelegt.

## SDR→HDR Einstellungen / ComfyUI-Autostart / Override (Patch AP)

Zusätzlich zu den Patch-AL-Voll-Datei-Tests wird automatisiert geprüft:

- `sdr_hdr` wird als echtes Tri-State-Per-Datei-Override normalisiert,
- `Aktiv` kann global deaktiviertes SDR→HDR nur für die gewählte Quelle einschalten,
- `Deaktivieren` kann eine einzelne Quelle trotz global aktivem SDR→HDR ausnehmen,
- ein explizit konfigurierter ComfyUI-Launcher hat Vorrang,
- bei einer erkannten Portable-Installation mit `ComfyUI/main.py` wird `run_nvidia_gpu.bat` gefunden,
- `main.py` allein wird nicht fälschlich als vollständiger Launcher gestartet,
- nach Autostart wird die API innerhalb der konfigurierten Frist wiederholt geprüft,
- bei global deaktiviertem SDR→HDR, aber vorhandenem per-Datei-Override `Aktiv`, wird die ComfyUI-Runtime trotzdem vorbereitet,
- der direkte Hauptmenüeintrag `🌈 SDR → HDR / ComfyUI` bleibt vorhanden.
- der direkte Hauptmenüeintrag `✨ Dragon HDR10+ Generator` öffnet ausschließlich den Generator-Einstellungsbereich; der Tool-Pfad bleibt unter `Werkzeugpfade` zentral verwaltet.

Für einen realen Portable-Test ComfyUI vor dem DragonTools-Start schließen, Auto-Start aktivieren, `run_nvidia_gpu.bat` konfigurieren und einen geeigneten BT.709-CFR-Auftrag mit SDR→HDR starten. Im Log muss zuerst der Launcher-Start und danach die erfolgreiche API-Erkennung erscheinen; ein bereits laufendes ComfyUI darf nicht erneut gestartet werden.

## Dragon HDR10+ Generator 0.2.0 / Patch AQ

Der eigenständige Generator gehört fachlich zum DragonTools-Projekt, wird aber separat als CLI/EXE gebaut. Die automatisierten Foundation-Tests liegen unter `dragon_hdr10plus_generator/tests/` und prüfen Probe-Vertrag, PQ/BT.2020-Grenzen, Szenenerkennung und ST-2094-40-Profile-A-JSON.

Direkter Test des Generator-Unterprojekts:

```powershell
python -m pytest dragon_hdr10plus_generator/tests -q
```

Manueller Realtest mit einer kurzen PQ/BT.2020-Datei:

```powershell
HDRPlusGenerator.exe analyze `
  --input "D:\Test\hdr10_test.mkv" `
  --output "D:\Test\hdr10_test_hdr10plus.json"
```

Zu prüfen sind:

- stdout enthält genau ein JSON-Ergebnisobjekt mit `success=true`, Frame-/Szenenzahl und `profile=A`,
- die Zieldatei enthält `JSONInfo.HDR10plusProfile = A`, `SceneInfo` und `SceneInfoSummary`,
- `SequenceFrameIndex` ist lückenlos und stimmt mit der dekodierten Framezahl überein,
- eine SDR-/BT.709-Quelle wird mit `SOURCE_NOT_PQ` abgewiesen,
- eine PQ-Quelle mit explizit anderem Primärfarbraum wird fail-closed abgewiesen,
- `--analysis-width` verändert nur die räumliche Analyseoberfläche; zeitlich wird weiterhin jeder Frame gescannt.

DragonTools-Integration zusätzlich mit zwei Pfaden prüfen:

1. **SDR→HDR→HDR10+:** geeignete SDR-BT.709-CFR-Datei mit ComfyUI/HDRTVDM verarbeiten, HDR10+-Generator global oder per Datei aktivieren und danach am finalen PQ/BT.2020-HEVC-Output HDR10+ nachweisen.
2. **HDR10 ohne HDR10+ / Strip-Only:** vorhandene PQ/BT.2020-HEVC-Datei ohne HDR10+ mit `HDR10+ erzeugen = Aktiv` remuxen. Das Video darf nicht neu encodiert werden; Generatoranalyse, `hdr10plus_tool`-Injection, finaler Mux und Endverifikation müssen durchlaufen.

Die Generator-JSON allein ist noch keine finale Medienausgabe. Für den DragonTools-End-to-End-Test gehört immer die anschließende Injection mit `hdr10plus_tool`, der finale MKV/MP4-Mux und die semantische Nachprüfung dazu.


## Help-Struktur und direkter HDR10+-Generator-Zugriff (Patch AU)

Statisch und im GUI-Smoketest prüfen:

- `Einstellungen → 🌈 SDR → HDR / ComfyUI` öffnet nur `sdr_hdr`,
- `Einstellungen → ✨ Dragon HDR10+ Generator` öffnet nur `hdr10plus_generator`,
- die Help-Datei enthält eigenständige Kapitel `SDR → HDR mit ComfyUI / HDRTVDM`, `Dragon HDR10+ Generator` und `HDR-Erkennung, Datei-Overrides & Strip-Only`,
- das Inhaltsverzeichnis verlinkt alle drei Kapitel und die nachfolgenden Kapitelnummern bleiben fortlaufend,
- Projektstatistik/Über-Dialog zählen DragonTools und den eigenständigen Generator gemeinsam, ohne `build`/`dist` zu zählen.

## Renamer-Metadaten-Browser (Patch BT/BU)

Diese Fälle ergänzen die automatischen Unit-/Contract-Tests und sollten in einer echten Windows-/PyQt6-Sitzung als GUI-Smoke ausgeführt werden:

1. Renamer mit **leerer Dateiliste** öffnen und den Metadaten-Browser starten. Nach einer Serie suchen, für die TMDB und TheTVDB mehrere gleichnamige Treffer/Jahre liefern. Prüfen, dass Provider, Jahr und ID getrennt bleiben.
2. Einen Serien-Treffer laden, während der Request läuft auf keinen anderen Treffer/keine Staffel mappen können. Direkt nach dem Umschalten müssen alte Episodenzeilen verschwinden; verspätete Antworten dürfen die neue Auswahl nicht überschreiben.
3. Staffel **S00/Specials** sowie eine normale Staffel laden. Eine Datei per Drag & Drop einer Episode zuordnen und danach 2-, 3- und 4-fache Folgen erzeugen. Nicht zusammenhängende/gap-behaftete Episodennummern müssen als kontrollierte Warnung abgewiesen werden, ohne ein vorher gültiges Mapping zu verlieren.
4. Einen Film suchen und mit **Film auswählen** explizit aktivieren. Danach eine andere Ergebniszeile markieren und eine lokale Datei zuordnen. Das Mapping muss weiterhin auf dem explizit aktivierten Film liegen.
5. Eine Datei zunächst als Film zuordnen und anschließend **automatisch ab Episode zuordnen** ausführen. Bereits als Film gemappte Dateien dürfen nicht in ein Serien-Mapping überschrieben werden.
6. Einen Ordner mit natürlich zu sortierenden Namen (`1`, `2`, `10`) droppen, automatisch mappen und anschließend **Zuordnung in Renamer übernehmen**. Dort Zielnamen, Provider-ID, Mehrfachfolgen-Schreibweise und Collision-Check kontrollieren. Erst danach den normalen Rename in einem isolierten Testordner ausführen.
7. Dialog während einer laufenden TMDB/TheTVDB-Anfrage schließen. Späte Worker-Rückgaben dürfen keinen Zugriff auf zerstörte Widgets oder nachträgliche Mappings verursachen.

## Converter-Doppelstart / Watch-Folder-Stress (Patch BS)

1. Eine einzige Testdatei in die Queue legen und Startbutton sowie Watch-Folder-Auto-Start möglichst im selben Qt-Eventloop-Tick auslösen. Es darf genau **ein** realer Worker für den Pfad entstehen.
2. Den Test mit mehreren Dateien wiederholen. Nach Abschluss darf keine Datei erneut in einem zweiten Worker anlaufen und kein Folgejob wegen bereits verschobener/gelöschter Quelle fehlschlagen.
3. Dieselbe Datei über unterschiedlich geschriebene Windows-Pfade einspeisen. Die Queue muss sie vor Worker-Erzeugung deduplizieren.

## Ausgabecontainer in Regeltester / Medieninfo (Patch BT)

Jeweils vor dem Öffnen der Vorschau den Ausgabecontainer umstellen und prüfen:

- Dolby Vision + **MKV** → Regeltester, Medieninfo/DragonTools und Batch-Preflight zeigen `.mkv`.
- Dolby Vision + **MP4** → alle drei zeigen `.mp4`.
- Standard + **MP4** → alle drei zeigen `.mp4`.
- Standard + **MKV** → alle drei zeigen `.mkv`.
## Patch BV – Änderungshistorie / Release-Validierung

- `Aenderungshistorie/CHANGELOG.json` über `load_changelog()` laden; alle Einträge unter `sections` müssen strukturierte JSON-Objekte sein.
- Im Dialog `Hilfe → Änderungshistorie V9` muss der erste Bereich `00 Aktuelle Änderungen` sichtbar sein und BV/BU/BS-BT/BJ/BI enthalten.
- Source-, App- und Dist-Release-Validierung müssen ein syntaktisch gültiges, aber strukturell falsches `CHANGELOG.json` als Fehler melden statt nur dessen Existenz zu bestätigen.
- Ungültige Typen in `format_version` dürfen den Release-Validator nicht abstürzen lassen; das Ergebnis muss ein kontrollierter Fehlercheck sein.
- `CHANGELOG.txt` bleibt als Fallback synchron zum JSON-Stand.


## Patch BY – Watchfolder / PGS
- Watchfolder: EXE starten, Watchfolder aktivieren und manuellen Scan auslösen; unmittelbar danach zweiten Scan/Settings-Refresh provozieren. Kein QThread-Absturz, keine doppelte Queue.
- PGS→SRT aus: Original-PGS bleibt je nach Regel intern im MKV bzw. als `.sup`-Sidecar; keine OCR-Aktivität.
- PGS→SRT an: gültige PGS erzeugt zusätzlich `.srt`; Original-PGS bleibt unverändert erhalten.
- Defekte PGS (`Not enough data` / `Invalid data found when processing input`): OCR/SRT wird mit Warnung übersprungen, Datei-Encoding läuft weiter; Original-PGS bleibt gemäß Speicherregel erhalten.
- DV→MKV mit PGS: keine FFmpeg-SUP-Zwischenextraktion der Originalspur; PGS wird direkt in mkvmerge übernommen.
- Standard-Encoding und Strip/Remux jeweils mit `pgs_original_storage=internal_mkv` und `sidecar` gegenprüfen.


## V9.8.7 – Manueller Watchfolder-Sofortscan

Zusätzlich zu den automatisierten Watch-Folder-Tests in einer echten Windows-/PyQt6-Sitzung prüfen:

1. Globale Watch-Automatik **aus**, mindestens eine Watch-Regel **aktiv**. Eine vollständig geschriebene neue Videodatei ablegen und **Watchfolder durchsuchen** drücken. Die Datei muss genau einmal in der passenden Converter-Queue erscheinen.
2. Dieselbe Suche erneut ausführen. Die bereits eingereihte Datei darf nicht dupliziert werden.
3. Während eines laufenden Batches eine weitere vollständige Datei ablegen und manuell scannen. Sie muss über die bestehende Live-Queue nachgereicht werden, ohne den laufenden Worker neu zu starten.
4. Im Leerlauf manuell scannen: Treffer werden nur eingereiht; der Batch darf nicht selbstständig starten.
5. Einen Scan auslösen, während bereits ein Watch-Scan läuft. Es darf genau ein manueller Folgescan vorgemerkt werden.
6. Nach terminalem Erfolg denselben unveränderten Pfad erneut scannen. Die persistente Signatur muss ihn ausschließen. Nach einem Fehler/Skip muss er erneut versuchbar bleiben.
7. Der Sofortscan überspringt absichtlich die Stabilitätswartezeit. Deshalb zusätzlich mit einer noch wachsenden Testdatei prüfen, dass diese Betriebsgrenze im UI/Handbuch eindeutig dokumentiert ist; produktiv nur vollständig geschriebene Dateien manuell nachziehen.

## V9.8.7 – Dolby Vision Direct-MKV / Frame-Recovery

1. Je eine kurze DV5-, DV7- und DV8-MKV verarbeiten. Im Log darf der normale Bildpfad keine erste `source.hevc`-/`p8.hevc`-Arbeitskopie als Encoderquelle mehr verwenden.
2. RPU wird direkt aus der MKV extrahiert/normalisiert; `encoded.hevc` ist der erste reguläre rohe HEVC-Bildoutput.
3. DV5 muss weiterhin denselben libplacebo-ICtCp→BT.2020/PQ-Pfad verwenden.
4. Einen kontrollierten Frame-Mismatch nur in isoliertem Testmaterial provozieren. Eine Teilreparatur darf ausschließlich bei bewiesenem Alignment, zulässiger Fehlbildzahl, sicherem GOP-/IRAP-Fenster und erfolgreicher vollständiger Decode-/Frame-/Übergangsprüfung übernommen werden.
5. Kann das Reparaturfenster nicht sicher bestimmt werden, muss der Auftrag fehlschlagen und diagnostisch archiviert werden; kein stiller Voll-Reencode und kein fragwürdiger Commit.


## V9.9.0 – Review-Nachprüfung und neue Verträge

Die Regressionstests test_review01_ bis test_review24_ decken die 24 Reviewbereiche ab. Zusätzlich prüfen test_tvdb_bearer_auto_refresh_persistence.py die Token-Erneuerung und test_dv_corrupt_rpu_fallback.py die eng begrenzte DV-Neuplanung. test_release_990_startup.py initialisiert echte Qt-Tabs mit regulären sowie vollständig ausgeblendeten Hauptregisterkarten.

Vor Veröffentlichung: komplette Windows-/Qt-Suite, unveränderte Architekturgrenzen, Source-ZIP-Roundtrip, Frozen-EXE-Smoke und reale DV/HDR-Roundtrips mit der konfigurierten Toolkette prüfen. ComfyUI/DaVinci und echte defekte PGS-OCR-Medien benötigen eigene Laufzeitabnahmen. Frische Testergebnisse und verbleibende Prüfbefunde stehen im Reviewbericht.

## Abschlussprüfung 9.9.0 – 07.10.2026

Die abschließende Gesamtsuite besteht mit 5.152 Tests; 14 sind übersprungen und 24 native DV/HDR-Fälle separat abgewählt. Separat bestehen 23 native DV/HDR-Tests; zwei Skips betreffen eine optionale Generator-EXE und die beim Einsammeln fehlende optionale PyTorch-Komponente. Das ist eine Source-Abnahme, keine vollständige neue Release-EXE- oder Hardware-/Live-Online-Abnahme.

46 eingeschränkte Pairwise-Vertragsfälle, zusätzliche AV1-Beta-Planungsnachweise, 3 × 48 Queue-Jobs mit Reorder/Pause/stale callbacks und sechs gleichzeitig native Medien-/Move-Ketten sind im Abschlusslauf enthalten. Quellen, Befehle und Grenzen: PATCH_26_CONTRACT_MATRIX.md, PATCH_27_STAGE_MATRIX.md und PATCH_29_REPORT.md. Keine native vollständige kartesische Matrix oder erneute vollständige Release-EXE-/Hardware-Abnahme wird behauptet.

Der native GitHub-Job setzt einen einsatzbereiten Windows-Runner mit dem Label `dragontools-media` voraus. Setze die Repository-Variable `DRAGONTOOLS_MEDIA_RUNNER_ENABLED` dann auf `true`. Ohne Runner wird der Job übersprungen. Vor der Veröffentlichung bleibt der lokale native DV/HDR-Test erforderlich.
