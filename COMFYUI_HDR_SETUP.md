# DragonTools – SDR→HDR mit ComfyUI

## NVIDIA RTX Video HDR

Wähle unter **Einstellungen → SDR → HDR / ComfyUI** das Backend **ComfyUI** und bei **AI-HDR-Modell** den Eintrag **NVIDIA RTX Video HDR (PQ)**. Aktiviere **SDR BT.709 nach HDR10/PQ erweitern** und verwende H.265 oder AV1 als Zielcodec. Lass das Feld **ComfyUI Workflow (API-JSON)** leer, um den eingebauten Streaming-Workflow zu verwenden.

Mit **ComfyUI-Start testen** prüfst du vor der Konvertierung die Werte im geöffneten Dialog. Ist die API noch nicht erreichbar, startet DragonTools den gewählten Launcher und wartet bis zur eingestellten Start-Wartezeit. Die Rückmeldung zeigt separat, ob die API erreichbar und der gewählte Workflow bereit ist.

Für dieses Profil benötigt ComfyUI eine CUDA-fähige NVIDIA-RTX-GPU, die Python-Bindings `nvidia-vfx` und den aktualisierten Bridge-Ordner aus Abschnitt 3. Nach einem Neustart von ComfyUI heißt der Voll-Datei-Knoten in der API `DragonRTXVideoHDRConvert`. Die Ausgabe verwendet 10 Bit mit PQ/BT.2020. Die HDRTVDM-Pfade sind für dieses Profil nicht erforderlich.

Der eingebaute Workflow setzt `luminance` auf **650 Nits**, den Standard von NVIDIA TrueHDR für die Ziel-Spitzenhelligkeit bei der SDR→HDR-Umrechnung. Der Wert wird auch ohne angeschlossenen HDR-Bildschirm verwendet. Er beeinflusst die berechneten Bildwerte. 1.000 Nits sind ein möglicher Zielwert, den der Voll-Datei-Knoten in einem eigenen API-Workflow annimmt. Die Dropdown-Auswahl allein setzt weiterhin 650 Nits. Die Referenzhelligkeit der HDR10+-Profil-B-Kurve wird separat eingestellt. [NVIDIA TrueHDR](https://docs.nvidia.com/maxine/vfx/latest/Filters/TrueHDR.html)

Die Eingabe muss als SDR BT.709 erkennbar sein und eine konstante Bildrate haben. Bei fehlenden Primärfarben oder einer fehlenden Transferkennlinie wird die HDR-Erweiterung übersprungen. Für DVD-Quellen mit anderer Colorimetry wird die bekannte Quellmatrix vorab korrekt nach BT.709 konvertiert.

## Empfohlenes Modell für RTX 4080 16 GB

DragonTools verwendet als erstes ausführbares ComfyUI-SDR→HDR-Profil **HDRTVDM / LSN**.

Empfohlener Checkpoint:

- Repository: `https://github.com/AndreGuo/HDRTVDM`
- Modell: `method/params_3DM.pth`
- Fallback/Alternative: `method/params.pth`
- Lizenz des HDRTVDM-Quellcodes: MPL-2.0

Das Profil ist für **SDR/BT.709 → HDR/WCG mit PQ/BT.2020** vorgesehen. `params_3DM.pth` ist der DragonTools-Default. Die tatsächliche Geschwindigkeit und Peak-VRAM-Auslastung werden erst auf der realen RTX 4080 gemessen; DragonTools behauptet dafür keine auf anderer Hardware extrapolierten Werte.

## 1. ComfyUI installieren

Empfohlen: offizielle **ComfyUI Windows Portable – NVIDIA**.

Beispiel:

```text
C:\AI\ComfyUI_windows_portable\
```

ComfyUI lokal starten. Standardadresse:

```text
http://127.0.0.1:8188
```

## 2. HDRTVDM installieren

Repository herunterladen/klonen, zum Beispiel:

```powershell
git clone https://github.com/AndreGuo/HDRTVDM.git C:\AI\HDRTVDM
```

Mindestens benötigt:

```text
C:\AI\HDRTVDM\method\network.py
C:\AI\HDRTVDM\method\params_3DM.pth
```

Wichtig: In DragonTools wird bei **HDRTVDM Repository** der Repository-Root eingetragen, also `C:\AI\HDRTVDM`, nicht `...\HDRTVDM\method`.

Bei einem expliziten Checkpoint wird die konkrete Datei angegeben, z. B.:

```text
C:\AI\HDRTVDM\method\params_3DM.pth
```

Bleibt das Checkpoint-Feld leer, sucht DragonTools zuerst `method\params_3DM.pth` und danach `method\params.pth`.

## 3. DragonTools-ComfyUI-Bridge installieren/aktualisieren

Aus dem DragonTools-Quellcode den kompletten Ordner

```text
extras\comfyui\DragonTools_HDRTVDM
```

nach

```text
<ComfyUI>\ComfyUI\custom_nodes\DragonTools_HDRTVDM
```

kopieren. Eine ältere Bridge durch den aktuellen Ordner ersetzen. Der Voll-Datei-Worker nutzt je nach Modell `DragonRTXVideoHDRConvert` oder `DragonHDRTVDMVideoConvert`.

Danach mit der Python-Umgebung von ComfyUI die Zusatzabhängigkeiten installieren. Bei Portable zum Beispiel:

```powershell
<ComfyUI>\python_embeded\python.exe -m pip install -r <ComfyUI>\ComfyUI\custom_nodes\DragonTools_HDRTVDM\requirements.txt
```

ComfyUI anschließend **neu starten**.

Für NVIDIA RTX Video HDR zusätzlich `nvidia-vfx` in derselben Python-Umgebung installieren. Der Eintrag `DragonRTXVideoHDRConvert` muss danach in `/object_info` verfügbar sein.

Für den produktiven Voll-Datei-Pfad prüft DragonTools über `/object_info` mindestens:

```text
DragonHDRTVDMModelLoader
DragonHDRTVDMVideoConvert
```

Die älteren Frame-/TIFF-Nodes bleiben nur als Debug-/Entwicklungswerkzeuge enthalten.

## 4. DragonTools-Einstellungen

Der Bereich ist direkt über **Einstellungen → 🌈 SDR → HDR / ComfyUI** erreichbar und bleibt zusätzlich im globalen Einstellungsfenster unter Video vorhanden.
Der HDR10+-Generator besitzt zusätzlich einen eigenen Direkteintrag **Einstellungen → ✨ Dragon HDR10+ Generator**; sein EXE-Pfad wird weiterhin zentral unter **Werkzeugpfade** gepflegt.

```text
SDR→HDR aktivieren:             ja/nein
Backend:                         ComfyUI / AI HDR
ComfyUI API:                     http://127.0.0.1:8188
ComfyUI automatisch starten:     ja
ComfyUI Startdatei:              C:\...\ComfyUI_windows_portable\run_nvidia_gpu.bat
Start-Wartezeit:                 30 s
AI-HDR-Modell:                   HDRTVDM LSN / params_3DM.pth
HDRTVDM Repository:              C:\AI\HDRTVDM
HDRTVDM Checkpoint:              leer oder konkrete params_3DM.pth
ComfyUI Workflow:                leer
```

Ist die ComfyUI-API beim Auftragsstart bereits erreichbar, startet DragonTools keinen zweiten Prozess. Ist sie nicht erreichbar und Auto-Start ist aktiviert, wird die konfigurierte `.bat`, `.cmd` oder `.exe` gestartet und die API bis zur eingestellten Frist wiederholt geprüft. Für die Portable-Version ist `run_nvidia_gpu.bat` die empfohlene Startdatei. Wenn kein expliziter Launcher eingetragen ist, versucht DragonTools bei einer erkannten Portable-Installation die üblichen `run_nvidia_gpu*.bat`-Launcher automatisch zu finden. `ComfyUI\main.py` allein ist bewusst kein Launcher, weil dafür Interpreter und Startparameter fehlen.

Bei einem fehlgeschlagenen Autostart nennt DragonTools im Fehlerbericht das Startprotokoll des Launchers. Falls eine Ausgabeprüfung fehlschlägt, bleiben ein fertig encodierter HDR-Zwischenstream und sein Manifest im Auftragsordner erhalten. Dessen Pfad steht im Fehlerbericht.

Die Bridge erstellt zunächst einen Video-Zwischenstream und vergleicht die gelesenen Bilder mit der tatsächlichen Bildzahl aus der Abschlussmeldung des Encoders. Danach übernimmt DragonTools Ton und Untertitel aus der Originaldatei und prüft die Bildzahl aus der Abschlussmeldung des Mux. Mit beiden Zahlen genügt für die übrigen Ausgabeeigenschaften ein kurzes Spur-Inventar. Fehlen Abschlusszahlen, dekodiert DragonTools zur Kontrolle mit sichtbarem Prozentfortschritt. HDR10+ und Dolby Vision folgen auf die geprüfte Ausgabe.

Unter **Timeout-Einstellungen** legt **Aktion bei Prozess-Timeout** gemeinsam für ComfyUI und die Medienwerkzeuge fest, ob DragonTools nachfragt oder automatisch abbricht. Während einer Nachfrage läuft der betroffene Schritt weiter. Neuer Fortschritt schließt eine offene Inaktivitätsnachfrage automatisch. Manuelle Abbrüche wirken weiterhin sofort.

Die FFmpeg-Schritte des ComfyUI-Auftrags einschließlich Bildzahlprüfung und Mux verwenden das eingestellte ComfyUI-Inaktivitätslimit. Die mitgelieferte Streaming-Bridge überlässt DragonTools auch die Timeout-Entscheidung für ihre Decoder- und Encoder-Pipes. Bei FFmpeg gelten neue Bildzahlen, fortschreitende Videozeit oder eine wachsende Ausgabe als Fortschritt. Die gewählten Zeitgrenzen anderer Werkzeuge bleiben pro Schritt einstellbar. Technische Verbindungs- und Aufräumfristen sichern weiterhin die Anwendung ab.

Bei leerem Workflow verwendet DragonTools den eingebauten Voll-Datei-Workflow für das gewählte Modell. Ein eigenes API-JSON muss den DragonTools-Voll-Datei-Vertrag erfüllen (`{{INPUT_VIDEO}}`, `{{OUTPUT_VIDEO}}`, `{{MANIFEST_PATH}}` sowie die zum Modell passenden Nodes). Beim HDRTVDM-Profil wechselt DragonTools bei einem inkompatiblen Workflow wie einem statischen `Load Image` zum eingebauten Voll-Datei-Workflow.

### Farbraumanalyse und SDR-Standardisierung

Unter **Farbraumanalyse und SDR-Standardisierung** lässt sich die Stichprobenanalyse separat einschalten. Per Vorgabe prüft sie 30 Bilder bei Filmen und 10 pro Serien- oder Anime-Episode. Bei aktiver Analyse zeigt das VerboseLog die einzelnen Farbangaben, mögliche Konflikte und die Bewertung der Stichproben. Mit **Nur analysieren und protokollieren** ändern die Ergebnisse keine Farbwerte.

Für den Referenzvergleich kann die Originaldatei mit dem Namenszusatz „Original“ neben der Quelle liegen, etwa `Film - Original.mkv`. Bei einem PAL- oder NTSC-DVD-Original ohne Farbtags protokolliert DragonTools die angenommene Referenz. Eine automatische Ergänzung setzt eine verlässlich gekennzeichnete Referenz und einen ausreichend eindeutigen Vergleich voraus.

**Manueller Eingangsfarbraum** legt die Interpretation der vorhandenen Bildwerte fest. **SDR-Farbraum standardisieren → BT.709 · Limited** rechnet die Bildwerte beim Encode mit `zscale` um. Bei ComfyUI erfolgt die BT.709-Normalisierung bei Bedarf vor der HDR-Verarbeitung. Der FFmpeg/libplacebo-Pfad kann unterstützte SDR-Farbräume direkt nach BT.2020/PQ umrechnen.

### SDR→HDR pro Datei

SDR→HDR muss nicht global für alle Quellen aktiviert sein. Im Datei-Override unter **HDR Policy (per Datei)** stehen für `🌈 SDR → HDR` drei Zustände bereit:

```text
Global-Standard   globale SDR→HDR-Einstellung übernehmen
Aktiv             SDR→HDR nur für diese Datei anfordern
Deaktivieren      diese Datei bewusst SDR lassen
```

Bei `Aktiv` werden weiterhin das global gewählte Backend, Repository, Checkpoint und die ComfyUI-Verbindung verwendet. Dadurch kann SDR→HDR global ausgeschaltet bleiben und nur für ausgewählte Queue-Dateien aktiviert werden.

Fügst du Dateien während eines laufenden Stapels hinzu, übernehmen sie die aktuelle Position des SDR→HDR-Schnellschalters. Eine ausdrückliche Dateivorgabe hat Vorrang. Bereits eingereihte Dateien behalten ihre Auswahl.

### HDR-Verarbeitungsauflösung

| Modus | Bilder für ComfyUI | Skalierung nach der HDR-Konvertierung |
|---|---|---|
| Performance | Finale Zielauflösung nach Crop und Downscaling | Entfällt |
| Balanced | 1080p, 1440p (Standard) oder 2160p nach Crop | Auf die finale Zielgröße, falls kleiner |
| Maximum Quality | Volle Auflösung nach Crop | Auf die finale Zielgröße, falls kleiner |

Historische Profile verwenden **Performance**. Die Balanced-Zwischenauflösung wird durch die nutzbare Quellgröße und die finale Ausgabe begrenzt. Die Auflösungsangaben beziehen sich auf das gespeicherte Raster. Bei anamorphem Material bleibt das dargestellte Seitenverhältnis erhalten. Das Skalieren vor dem Modell erfolgt mit FFmpeg. Das Skalieren nach dem Modell erfolgt in linearem BT.2020-RGB mit Lanczos. Anschließend wendet FFmpeg PQ an und gibt YUV 4:2:0 mit 10 Bit und Fehlerdiffusions-Dithering aus. [FFmpeg-Dokumentation zu zscale](https://ffmpeg.org/ffmpeg-filters.html#zscale)

Der konfigurierte Encoder verarbeitet die Bilder einmal. RTX Video HDR läuft unabhängig von der Wahl zwischen NVENC und CPU/x265 auf der GPU. HDR10+ und Dolby Vision 8.1 werden anhand des final encodierten HEVC-Streams erzeugt. Wenn beide aktiviert sind, dient dieselbe HDR10+-Analyse als Basis für die Dolby-Vision-RPU. Die Metadaten werden anschließend per Streamcopy gemuxt.

Balanced und Maximum Quality verwenden einen aktualisierten DragonTools-Streaming-Node. Ein eigener API-Workflow muss dazu den Eingang `post_hdr_filters_json` an `{{POST_HDR_FILTERS_JSON}}` binden. Bei fehlender Unterstützung oder einem Speicherfehler wird der betroffene Auftrag mit einer Meldung beendet. Die Bridge verarbeitet einen Frame pro Batch. Die Modi gelten für ComfyUI.

Eingebrannte Textuntertitel in Balanced und Maximum Quality werden nach der KI als eigene Ebene mit bis ungefähr 100 Nits eingemischt. ASS/SSA wird in den Koordinaten der Quelle gerendert, damit Crop und Skalierung die Position der Beschriftungen berücksichtigen. Eingebrannte PGS-/VobSub-Bilduntertitel verwenden den bestehenden Performance-Pfad. Für Balanced und Maximum Quality stehen sie als separate Spur zur Verfügung, soweit der gewählte Container dieses Format unterstützt.

Die Farb- und Auflösungsplanung liegt in `encode_plan_service.py` und `comfyui_hdr_geometry.py`. `comfyui_render_plan.py` übergibt die Filter an die Bridge in `extras/comfyui/DragonTools_HDRTVDM/nodes.py`. `comfyui_video_contract.py` prüft die tatsächliche Ausgabegröße, das Seitenverhältnis, die Farbkennungen und die Framezahl. Die Modi werden in `comfyui_fields.py` und den Profileinstellungen gespeichert. Das VerboseLog enthält die Filter, Encodereinstellungen und gemessene Framezahl sowie die bestätigte Ausgabegröße.

### Welche Einstellungen beeinflussen die HDR-Qualität?

Der HDRTVDM-Pfad besitzt aktuell bewusst keinen künstlichen „HDR-Stärke“-Regler. Die relevanten Qualitäts-/Look-Faktoren sind:

- **Checkpoint:** größter modellseitiger Einfluss. Standard ist `params_3DM.pth`; `params.pth` und `params_DaVinci.pth` können explizit gewählt werden und erzeugen je nach Training einen anderen HDR-Look.
- **Encoderqualität:** CQ/CRF/QP, Preset und Codec des normalen DragonTools-Encoders bestimmen die Kompressionsqualität des erzeugten HDR-Videostreams und gelten auch für HDRTVDM. Diese Parameter werden daher nicht doppelt im ComfyUI-Bereich geführt.
- **FP16/FP32:** betrifft primär Rechenaufwand, Speicherverbrauch und numerische Präzision, nicht einen kreativen HDR-Look. Der eingebaute Workflow bleibt deshalb zunächst auf FP16.
- **Batchgröße:** beeinflusst Durchsatz und VRAM, nicht die gewünschte Bildcharakteristik. Standard bleibt 1.
- **BT.2020 / PQ / 10 Bit:** sind Teil des fest definierten HDR10-Ausgabevertrags und werden nicht als freie Qualitätsregler angeboten.
- **Kontrast-Recovery:** gehört ausschließlich zum alternativen FFmpeg/libplacebo-Backend und wirkt nicht auf HDRTVDM/ComfyUI.

Ein zusätzlicher pauschaler Brightness-/Contrast-/„HDR Strength“-Regler nach dem neuronalen Netz würde die trainierte Abbildung verändern und kann Highlights oder Gamut unkontrolliert verschieben. Er wird deshalb erst dann ergänzt, wenn dafür eine validierte HDR-Nachbearbeitung mit Mess-/Clipping-Grenzen definiert ist.

## 5. Aktueller ausführbarer Workflow

Für eine geeignete SDR-BT.709-CFR-Quelle läuft der normale DragonTools-Auftrag vollständig durch:

```text
Quelle
→ vorhandene DragonTools-Bildfilter (z. B. Crop / Scale / Burn-in)
→ FFmpeg decodiert SDR nach RGB-Frames
→ Frames werden per Pipe an den DragonTools-ComfyUI-Node geliefert
→ NVIDIA TrueHDR oder HDRTVDM verarbeitet die Bilder auf der GPU
→ PQ/BT.2020-RGB wird direkt per Pipe an FFmpeg zurückgegeben
→ vorhandener DragonTools-Encoder erzeugt 10-Bit HDR10/PQ
→ Original-Audio/Untertitel werden nach den bestehenden Regeln gemuxt
→ normale DragonTools-Outputvalidierung
```

Es wird **keine komplette PNG-/TIFF-Sequenz auf Platte geschrieben**. Dadurch bleibt der Voll-Datei-Betrieb auch bei langen Filmen handhabbar.

Der eingebaute HDRTVDM-Workflow verwendet:

```text
batch_size = 1
precision = fp16
GPU = cuda
```

Das ist der sichere Startpunkt für die RTX 4080 16 GB. Erst die reale Hardwaremessung entscheidet, ob eine größere Batchgröße sinnvoll ist.

## 6. Preflight-Fallback und Laufzeitfehler

Bei aktivem SDR→HDR prüft DragonTools die Eignung der Quelle. ComfyUI benötigt BT.709-Colorimetry nach der optionalen Standardisierung, eine konstante Bildrate und das gewählte Modell mit passenden Bridge-Nodes.

Wenn die Quelle ungeeignet ist, protokolliert DragonTools den Grund. Bei **Performance** kann ein noch nicht gestarteter HDR-Auftrag auf SDR zurückfallen. **Balanced** und **Maximum Quality** melden ein fehlendes Backend oder eine ungeeignete Bridge als Auftragsfehler. Scheitert ein bereits gestarteter ComfyUI-Job, meldet DragonTools ebenfalls einen Auftragsfehler.

Der FFmpeg/libplacebo-Backendpfad bleibt davon unabhängig und unverändert nutzbar.

## 7. Timing-Grenze

Der Streaming-Worker erwartet eindeutig erkannte **CFR-Quellen** mit bekannter Framerate. Bei VFR oder unbekannter Framerate protokolliert DragonTools den Grund und überspringt den AI-HDR-Schritt.

Der Grund ist die framegenaue Zuordnung zwischen Decoder → AI → finalem Encoder. Eine spätere VFR-Unterstützung benötigt einen Timestamp-Vertrag statt einer festen CFR-Framerate und wird nicht durch implizite Frame-Duplikation/-Drops vorgetäuscht.

## 8. Abbruch und temporäre Dateien

DragonTools merkt sich die von ihm gestartete ComfyUI-`prompt_id`. Beim Benutzerabbruch wird gezielt dieser Job abgebrochen. Der Custom Node prüft ComfyUIs Interruptzustand zwischen Frames/Batches und beendet seine FFmpeg-Unterprozesse.

Das video-only HDR-Zwischenergebnis und Manifest liegen in einem eigenen temporären DragonTools-Ordner neben dem Ziel. Ausgabe, Manifest und lokale Abbruchdatei dürfen weder denselben Pfad noch dieselbe Datei (auch als Hardlink) wie die Quelle bezeichnen.

Eine erfolgreiche HTTP-Abbruchantwort bedeutet zunächst nur, dass ComfyUI den Abbruch angenommen hat. Wenn die Historie das Ende des konkreten Auftrags noch nicht bestätigt, bleiben dessen temporäre Dateien erhalten. DragonTools schreibt zusätzlich eine auftragsbezogene `.cancel`-Datei; die aktuelle Bridge prüft sie beim Start, zwischen Batches und beim Warten auf Decoder-/Encoder-Pipes. Das verhindert verspätete Schreibzugriffe auch bei einer unterbrochenen API-Verbindung. Der erhaltene Ordner wird in der Fehlermeldung genannt. Auch bei einem fehlgeschlagenen oder nicht verifizierten abschließenden Mux bleibt das HDR-Zwischenergebnis erhalten. Ein erneuter Queue-Lauf erhält einen neuen Ordner und verarbeitet die vollständige Quelldatei; eine Fortsetzung ab einem einzelnen AI-Frame wird nicht angeboten.

Erst nach erfolgreicher Prüfung des abschließenden Mux wird der temporäre Ordner bereinigt. Die Prüfung liest die tatsächlich erzeugten Frames und kontrolliert Codec, Framezahl, Framerate, mindestens 10 Bit, PQ/BT.2020, den Container und die geplanten Audio-/Untertitelanzahlen. Die normale abschließende Medienvertragsprüfung bleibt zusätzlich aktiv. Ungültige oder nicht endliche Modellpixel führen zum Abbruch.

Vorhandene Bild-Ton-Versätze werden aus der Quellzeitachse übernommen. Der ComfyUI-Mux normalisiert die beiden Eingänge gemeinsam auf den ermittelten Ursprung; für MP4/MOV bleiben AAC-Vorlauf und Edit-Lists erhalten. Zeitverändernde Filter wie FPS-Umstellung, `setpts`, Reverse oder Trim sind im CFR-AI-Pfad derzeit nicht zulässig. Crop, Scale und Burn-in bleiben möglich.

## 9. Reale RTX-4080-Abnahme

Für den ersten echten Lauf zunächst eine kurze **vollständige Testdatei** verwenden. Es gibt keinen separaten Testmodus; kurze und lange Dateien laufen über denselben Codepfad.

Zu protokollieren:

```text
Quellauflösung / FPS / CFR
Checkpoint
Ausgabecodec / Encoder
verarbeitete Frames
Gesamtzeit
Frames pro Sekunde
Peak-VRAM
Output-Pixelformat
BT.2020 Primaries
SMPTE ST2084 / PQ
Audio-/Untertitel-Mux
visuelle Stabilität / Flicker
```

DragonTools schreibt die vom Node gemessene Peak-CUDA-Speichernutzung und Framezahl ins Manifest und protokolliert sie nach erfolgreichem Job.

### Gemessener Praxiswert

Ein realer 1080p-Test mit `params_3DM.pth` auf einer NVIDIA RTX 4080 SUPER 16 GB lag bei ungefähr **4:1 Konvertierungsdauer zu Filmdauer** (z. B. rund 70 Minuten Rechenzeit für 17:49 Minuten Video). Dabei lagen die beobachtete GPU-Auslastung typischerweise bei etwa 85–90 % und der VRAM-Bedarf bei ungefähr 4,3–4,4 GB. Diese Werte sind ein Praxisbeispiel, keine feste Leistungszusage; Auflösung, Quelle, Modell, Batchgröße und Hardware können deutlich abweichen.

## 10. HDR10+

ComfyUI erzeugt das HDR-Bild. Der separate Dragon HDR10+ Generator analysiert danach den fertigen HEVC-Stream.

Die Zielarchitektur bleibt:

```text
SDR
→ ComfyUI mit NVIDIA TrueHDR oder HDRTVDM
→ finaler HDR10/PQ-Bildstrom
→ Dragon HDR10+ Generator
→ ST-2094-40 JSON
→ hdr10plus_tool
→ HDR10+
```

Der eigenständige **Dragon HDR10+ Generator 0.3.0** scannt den finalen PQ/BT.2020-Stream framegenau, erkennt Szenen und schreibt ein `hdr10plus_tool`-kompatibles ST-2094-40-JSON für **Profil A** oder **Profil B**. Sobald die exakte Gesamtbildzahl vorliegt, zeigt DragonTools während der Analyse einen Prozentwert. DragonTools übernimmt danach Injektion, Remux und Endverifikation.

Ist unter **Einstellungen → ✨ Dragon HDR10+ Generator** die Erzeugung aktiviert – oder wurde sie für eine einzelne Datei per Override `HDR10+ erzeugen = Aktiv` eingeschaltet – läuft die Kette nach erfolgreichem SDR→HDR automatisch weiter. Analysiert wird ausdrücklich **der bereits erzeugte HDR-Output**, nicht die ursprüngliche SDR-Quelle. Für geeignete vorhandene HDR10-HEVC-Dateien ohne HDR10+ kann derselbe Generator auch nach Strip-Only/Remux verwendet werden, ohne das Video erneut zu encodieren.

Die Generator-CLI kann unabhängig von DragonTools aus PowerShell genutzt werden:

```powershell
HDRPlusGenerator.exe analyze `
  --input "D:\Videos\Film.mkv" `
  --output "D:\Videos\Film_hdr10plus.json"
```

Standardwerte: `analysis-width=256`, `scene-threshold=0.32`, `min-scene-frames=6`. Mit `--analysis-width 512` oder `1024` lässt sich die räumliche Analyseauflösung erhöhen; zeitlich wird unabhängig davon weiterhin jeder Frame analysiert.

## Windows: Manifest-Zugriffsfehler bei laufender DragonTools-Konvertierung

Falls eine ältere Version des Custom Nodes mit

```text
[WinError 5] Zugriff verweigert: hdrtvdm_manifest.json.tmp -> hdrtvdm_manifest.json
```

abbricht, ist noch die alte Manifest-Schreiblogik installiert. Aktualisiere den kompletten Ordner

```text
extras/comfyui/DragonTools_HDRTVDM/
```

nach

```text
ComfyUI/custom_nodes/DragonTools_HDRTVDM/
```

und starte ComfyUI vollständig neu. Die aktuelle Version verwendet für die ephemere Progress-Datei keinen Windows-anfälligen Rename/Replace mehr und reduziert die Schreibfrequenz zusätzlich auf höchstens etwa zwei Manifest-Updates pro Sekunde.
