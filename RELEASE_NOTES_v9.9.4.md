# DragonTools 9.9.4 – 17.11.2026

- Neue, standardmäßig aktivierte Checkbox „HDR10-Optimierung automatisch“ neben Lookahead im erweiterten CPU/x265-Bereich.
- Die Einstellung wird dauerhaft gespeichert und in Profilen, Datei-Overrides und Qualitätstests berücksichtigt.
- hdr10-opt=1 wird ausschließlich für libx265 mit bestätigten BT.2020/PQ-Bilddaten und 10 Bit 4:2:0 gesetzt. HLG, SDR, fehlende oder widersprüchliche Farbangaben werden ohne echte PQ-Konvertierung ausgeschlossen.
- Die vorhandene DV5/libplacebo-Konvertierung und SDR→HDR-Ausgabepfade werden nach ihrer Bildkonvertierung berücksichtigt; bloßes Umkennzeichnen oder RPU-Normalisieren aktiviert die Optimierung nicht.
- Pro Auftrag wird die Entscheidung neu berechnet und im Konvertierungsprotokoll mit Begründung ausgegeben. GPU-Encoder und Remux bleiben unverändert.
- Regressionsprüfungen decken HDR-/SDR-/HLG-Fälle, Pipeline-Argumente, gespeicherte Einstellungen und Qt-Bedienelemente ab.

Die Option optimiert die HDR-Quantisierung. Dateigröße und Rechenzeit können steigen; derselbe CRF bedeutet keinen identischen Qualitätseindruck mit und ohne Optimierung.

Die Änderung führt keine neue HLG→PQ-Konvertierung ein. Unverändertes HLG bleibt von der Optimierung ausgeschlossen. Die vorhandene Farbkonvertierung und die vorhandene DV-/HDR10+-Metadatenverarbeitung werden nicht durch diesen Parameter ersetzt.
