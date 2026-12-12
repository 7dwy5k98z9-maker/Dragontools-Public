# DragonTools 10.0.5

Stand 12.12.2026

## ISO, Auto-Crop-Freigaben und Verschiebeprotokolle

- Der ISO-Tab liest den tatsächlichen DVD-Titel mit FFmpeg, wenn MakeMKV keine Titelliste liefert. ISO-/IMG-Dateien und Disc-Ordner lassen sich per Drag-and-drop hinzufügen. Bei leerem Zielpfad wird die MKV neben der jeweiligen Eingabe abgelegt.
- Bei unterschiedlichen Auto-Crop-Messpunkten kann DragonTools die gesamte Bildfläche schützen, nach Mehrheit entscheiden, IMAX aktivieren oder eine manuelle Freigabe anfordern. Bei Gleichstand schützt die Mehrheitsoption alle gleich häufig erkannten Bildbereiche.
- Die manuelle Freigabe zeigt Bildbeispiele mit Crop-Rahmen. Wartende Dateien geben ihren Worker-Platz frei und stehen nach der Freigabe wieder in der Warteschlange. IMAX erhält erzwungene Untertitel als MKV-Spuren.
- Verschiebeprotokolle tragen den jeweiligen Modus im Namen. Beim Verschieben nach jeder Datei werden die Einzelprotokolle in einem gemeinsamen datierten Ordner abgelegt. Das vollständige Protokoll heißt Complet Log mit Datum und Uhrzeit.
- Auto-Crop-Vorschau und kurzer Wiedergabetest sind im Kontextmenü an Symbolen erkennbar.

## SDR → HDR und Farbraumanalyse

- **NVIDIA RTX Video HDR (PQ)** ist neben **HDRTVDM / LSN** als ComfyUI-Modell auswählbar. Der eingebaute NVIDIA-Workflow verwendet den TrueHDR-Standard von 650 Nits. Die Ausgabe verwendet 10 Bit mit PQ und BT.2020.
- **Performance** skaliert auf die Zielauflösung vor dem HDR-Schritt. **Balanced** verarbeitet in einer begrenzten Zwischenauflösung. **Maximum Quality** verarbeitet in der zugeschnittenen Quellauflösung und skaliert anschließend. Die fortgeschrittenen Modi skalieren HDR im linearen Farbraum. Das Bild wird einmal mit dem gewählten Encoder komprimiert.
- Die optionale Farbraumanalyse protokolliert fehlende und widersprüchliche Angaben und kann eine Originaldatei daneben zum Vergleich nutzen. Fehlende Werte lassen sich bei hoher Sicherheit ergänzen oder manuell vorgeben. Bekannte BT.601-Quellen lassen sich für die HDR-Verarbeitung nach BT.709 umrechnen.
- Die Regelvorschau zeigt HDR10+ und Dolby Vision 8.1 für SDR-Quellen als geplante Folgeschritte, wenn ihre Voraussetzungen erfüllt sind. Die dynamischen Metadaten entstehen aus dem fertigen HDR-HEVC-Bild. Ein gemeinsamer Mux übernimmt die Metadaten und schützt das Pixelseitenverhältnis.

## ComfyUI-Start, Fortschritt und Timeouts

- Der ComfyUI-Autostart protokolliert die Ausgabe des Launchers und meldet den Pfad bei Startfehlern. Mehrere Aufträge teilen einen laufenden Startversuch.
- Die aktuelle ComfyUI-Bridge vergleicht die Zahl der gelesenen Bilder mit der Abschlussmeldung des FFmpeg-Encoders. DragonTools übernimmt auch die tatsächliche Bildzahl des Mux. So entfallen zusätzliche Voll-Decodes im normalen Ablauf. Bei fehlenden Abschlusszahlen greift eine Bildzahlprüfung mit sichtbarem Fortschritt. Bei fehlgeschlagener Prüfung bleiben der fertige HDR-Zwischenstream und sein Manifest für die Diagnose verfügbar.
- **Aktion bei Prozess-Timeout** legt für ComfyUI und die überwachten Medienwerkzeuge fest, ob DragonTools nachfragt oder automatisch abbricht. Während einer Nachfrage läuft der Schritt weiter. Neuer Fortschritt schließt eine offene Inaktivitätsnachfrage. Streamen, Bildzahlprüfung und Mux eines ComfyUI-Auftrags verwenden dessen Inaktivitätslimit.
- **HDR+ Generierung** zeigt den Prozentwert aus verarbeiteten Bildern und der exakten Bildzahl des Encodes oder Streams, sobald diese verfügbar ist. **HDR/DV Mux** bleibt als eigene Phase sichtbar.
- Dateien, die einem laufenden Stapel neu hinzugefügt werden, übernehmen den aktuellen SDR→HDR-Schalter. Bereits eingereihte Aufträge und ausdrückliche Dateivorgaben behalten ihre Auswahl.
- Die Medieninfo zeigt Dolby Vision und HDR10+ mit eigenen Profilzeilen. Fehlt die HDR10+-Profilangabe in den Containerdaten, prüft DragonTools eine kurze Stichprobe der dynamischen Bildmetadaten.

## Renamer

- Die automatische Episodensuche wiederholt einen unvollständigen TheTVDB-Abruf mit einem begrenzten eigenen Zeitbudget. Vorhandene Kandidaten bleiben erhalten.

## Programmhilfe

- Unter der Kopfzeile folgt direkt das Inhaltsverzeichnis. „Über Dragon Tools“ enthält wieder die Projektstatistik mit der Aufschlüsselung nach Quellbereichen.
