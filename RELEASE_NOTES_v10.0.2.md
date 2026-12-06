# DragonTools 10.0.2 – HDR-Metadaten und Auto-Crop

Veröffentlicht am 06.12.2026.

## HDR-Metadaten

Beim Ergänzen von HDR10+ und Dolby Vision 8.1 bleiben die MKV-Videospurkennzeichen erhalten, einschließlich Originalsprache, Synchronfassung, Kommentar und Barrierefreiheit. Ein nicht angegebenes Originalsprache-Kennzeichen bleibt nicht angegeben.

Der Metadaten-Remux übernimmt das Pixelseitenverhältnis exakt. Dadurch führen auch nach Crop und Skalierung entstandene rationale Seitenverhältnisse nicht mehr zum Abbruch der Ausgabeprüfung. Die Korrekturen gelten sowohl für die Konvertierung als auch für den Reiter Bildmetadaten. Die Prüfungen für Spuren, Videoformat, Zeitstempel und dynamische Metadaten bleiben aktiv.

## Auto-Crop

Auto-Crop erhält alle innerhalb der gewählten Analyse erkannten Bildbereiche. Dunkle Szenen oder Titel im Vorspann können dadurch einen später in der Analyse sichtbaren Bildbereich nicht mehr verdrängen. Beim Mehrpunktmodus werden die Bildbereiche aller erfolgreichen Prüfpunkte gemeinsam berücksichtigt.

Die Analyse prüft ausgewählte Ausschnitte. Bei wechselnden Bildformaten empfehlen sich mehrere Prüfpunkte oder die IMAX-Einstellung. Bereits abgeschnittene Bildinhalte lassen sich nur durch eine erneute Konvertierung der unbeschnittenen Quelle wiederherstellen.

## Statistische Mehrpunktanalyse

Unter Einstellungen → Auto-Crop steht neben Einzelpunkt und festem Prüfintervall die statistische Mehrpunktanalyse zur Verfügung. 2 bis 50 Messpunkte sind wählbar, standardmäßig fünf. Die Messfenster werden gleichmäßig im gewählten Bereich verteilt; das letzte Fenster endet an dessen Grenze.

Für Anfang und Ende gibt es die Vorgaben Film (5 / 15 Minuten), Serie (2 / 5 Minuten), frei einstellbare Abstände sowie eine Automatik nach Videolaufzeit:

| Laufzeit | Anfang ignorieren | Ende ignorieren |
| --- | ---: | ---: |
| unter 10 Minuten | Ein mittiger Messpunkt | Ein mittiger Messpunkt |
| 10 bis unter 20 Minuten | 30 Sekunden | 1 Minute |
| 20 bis unter 40 Minuten | 1 Minute | 3 Minuten |
| 40 bis unter 70 Minuten | 2 Minuten | 5 Minuten |
| 70 bis unter 115 Minuten | 5 Minuten | 10 Minuten |
| ab 115 Minuten | 8 Minuten | 15 Minuten |

Die Verteilung nutzt entweder den gesamten verbleibenden Bereich oder nur dessen mittleren Anteil. Dieser Anteil lässt sich zwischen 1 und 100 Prozent einstellen; vorgeschlagen werden 50 Prozent. Die Anfangs- und Endabstände werden zuerst abgezogen. Bei zwei Messpunkten liegen die Fenster am Anfang und Ende des gewählten Bereichs; weitere Punkte liegen dazwischen.

Messpunktzahl, Bereich und Zeitpositionen erscheinen im Protokoll. Ein leerer Bereich, eine unbekannte Laufzeit oder eine fehlgeschlagene statistische Probe führt zum Überspringen von Auto-Crop. Die Einstellungen werden gespeichert und von Encoderprofilen übernommen.

## Nur verschieben: Sidecars

Der Rechtsklick-Verschiebeweg und der Modus Nur verschieben nehmen namensgleiche Begleitdateien und Ordner aus demselben Quellordner mit. Dazu gehören auch beliebige XML-/JSON-Dateien, Bilder und Kapiteldateien wie Film_chapters.xml. Zusätze nach Punkt, Unterstrich oder Bindestrich bleiben erhalten. Andere Videos und Sidecars mit dem spezifischeren Namen eines anderen Videos werden nicht mitgenommen.

Bei einer konfliktbedingten Umbenennung folgt der Name der Begleitdateien dem Videonamen. Neu entdeckte Sidecars bleiben auch dann im Verschiebeauftrag, wenn die Datei bereits ein älteres Verarbeitungsergebnis besitzt. Abweichend benannte Dateien, etwa mit einem früheren Filmtitel, werden nicht automatisch zugeordnet.

## Installation

Das Windows-ZIP vollständig entpacken und die EXE neben dem Ordner Daten starten. Externe Medienwerkzeuge werden gemäß TOOLS_INSTALLIEREN.txt separat eingerichtet. Der Dragon HDR10+ Generator ist enthalten.

Das bestehende Handbuch bleibt als Referenz für die Bedienung enthalten; diese Release-Hinweise beschreiben die Korrekturen in 10.0.2.
