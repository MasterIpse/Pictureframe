# Pictureframe

Pictureframe soll die vorhandene Fotoanzeige auf einem Raspberry Pi 3B erhalten und sich bei Störungen selbst überwachen und wiederherstellen. Der Rahmen erzeugt die Uhrzeit lokal und blendet sie aus, wenn ihre Gültigkeit nicht gesichert ist. Bei anhaltenden Störungen übernimmt eine lokale, von Chromium unabhängige Ersatzanzeige.

## Projektstand

Die Pilotversion **v0.9.0** enthält den geprüften Softwarestand **1.0.0-rc2**. Die Hardwareabnahme auf dem Raspberry Pi 3B steht aus. [Prüfbericht und Freigabegrenzen](docs/RELEASE_REVIEW.md)

Das Repository enthält den Projektbrief, die Bestandsaufnahme und das technische Konzept. Der lesende SSH-Zugang zum Pi ist verifiziert. NetworkManager und der Broadcom-Hardware-Watchdog sind aktiv. Die X-Sitzung startet Chromium über das vorhandene `~/kiosk.sh`.

Der lesende Linux-Netzwerk-Watchdog und die native Offline-Anzeige sind lokal ausführbar. Der Watchdog liefert die Störungs- und Wiederherstellungssignale. Die Ersatzanzeige übernimmt bei anhaltender Störung und gibt den vorhandenen Kiosk bei stabiler Verbindung wieder frei.

| Dokument | Inhalt |
|---|---|
| [PROJECT_BRIEF.md](PROJECT_BRIEF.md) | Projektauftrag, Sollumfang und Abnahme |
| [AGENTS.md](AGENTS.md) | Arbeitsregeln für dieses Repository |
| [Anforderungen](docs/REQUIREMENTS.md) | Funktionsumfang, Standardwerte und Abnahmekriterien |
| [Aktueller Systembestand](docs/CURRENT_SYSTEM.md) | Verifizierte Angaben, SSH-Befund und offene Inventur |
| [Architektur](docs/ARCHITECTURE.md) | Uhr- und Anzeigeüberwachung, Fehlerzustände, Eskalationsgrenzen und offene Entscheidungen |
| [Implementierungsplan](docs/IMPLEMENTATION_PLAN.md) | Prüfbefunde, Arbeitspakete, Abhängigkeiten und messbare Kriterien für die erste Version |
| [Deployment](docs/DEPLOYMENT.md) | Planung für Einrichtung, Updates, Rollback und Wartung |
| [Testplan](docs/TEST_PLAN.md) | Testfälle, Messpunkte und Freigabe der ersten Produktivversion |
| [Gesamtprüfung des ersten Release-Kandidaten](docs/RELEASE_REVIEW.md) | Geprüfter Quellstand, behobene Fehler, Laborergebnisse und offene Hardwareabnahme |

Die erste Produktivversion umfasst FA-01 bis FA-16. Sie wird über einen freigegebenen Git-Tag bereitgestellt, nach dem Update geprüft und bei einem fehlgeschlagenen Funktionstest automatisch zurückgerollt.

## Netzwerk-Watchdog im Labor

Voraussetzungen sind Linux, Python ab 3.11 sowie `ip`, `iw`, `dig` und `curl`. Die [Beispielkonfiguration](config/network-watchdog.example.toml) verwendet reservierte Dokumentationsadressen. Für einen Versuch eine eigene TOML-Datei mit den Laborzielen verwenden.

```bash
PYTHONPATH=src python3 -m pictureframe.network_watchdog --config /pfad/zur/labor.toml --once
PYTHONPATH=src python3 -m unittest discover -s tests/unit -v
```

Ohne `--once` läuft die Prüfung fortlaufend. Ein Einzelzyklus prüft alle Ziele und wiederholt fehlgeschlagene Messungen einmal. Der JSON-Status enthält bestätigte Ursachen, Rohbefunde und unbekannte oder abhängige Prüfzustände. Eine Verbindungsstörung wird durch zwei aufeinanderfolgende negative Proben bestätigt. Die standardmäßigen 20 Sekunden für das Offline-Signal zählen ab dem ersten belegten Fehlersignal. Für die Rückkehr zum gesunden Zustand müssen alle Proben 30 Sekunden lang frisch und erfolgreich bleiben.

Für das WLAN-Interface werden Assoziation und IPv4-Adresse getrennt geprüft. Das konfigurierte Gateway muss als Standardroute am Interface eingetragen sein. Für den Pfadnachweis ein TCP-Ziel auf dem Gateway wählen, das zuverlässig antwortet. Auch eine explizite TCP-Ablehnung zeigt Erreichbarkeit. Die DNS-Probe fragt einen konfigurierten Resolver direkt nach einem stabilen A-Eintrag. Der Internettest verwendet zwei unabhängig betriebene numerische TCP-Ziele. Für Home Assistant eine direkt im LAN erreichbare IPv4-Adresse und einen bekannten HTTP-Status konfigurieren. Bei HTTPS kann der Zertifikatsname über `ha_tls_name` ohne DNS-Abfrage an diese Adresse gebunden werden. Die HTTP-Prüfung prüft den Dienstendpunkt. Der Zustand der Fotoanzeige benötigt einen eigenen Nachweis.

## Offline-Anzeige im Labor

Die separate Vollbildfläche läuft in der vorhandenen Grafiksitzung mit Python-Tk und X11 beziehungsweise einer kompatiblen XWayland-Sitzung. Sie skaliert große Ziffern und Text zur Fenstergröße und nutzt kontrastreiche Farben. Der Aufruf startet einen eigenen lesenden Netzwerk-Watchdog und kann mit Esc beendet werden.

```bash
PYTHONPATH=src python3 -m pictureframe.offline_display --config /pfad/zur/labor.toml
```

Zeit und Datum erfordern einen bestätigten timesyncd-Abgleich und gemessene Fehlergrenzen. Ein separater Leser stellt den bootgebundenen Anker über Anzeigeneustarts bereit. Ohne erweitertes Geräteprofil gelten 1 h und 2 s. Die Einrichtung für das Ziel 24 h und 30 s beschreibt [Deployment](docs/DEPLOYMENT.md).

Der Pi meldet einen Framebuffer mit 1920×1080 Pixeln. Das Freigabeprofil zeichnet die lokale Uhr in das kalibrierte Uhrfeld des Kiosks. Position, Fensterreihenfolge und HDMI-Ausgabe müssen am Gerät gegen das vorhandene Dashboard geprüft werden.

## Kiosk-Ausgabe überwachen

Mit `--display-monitor /pfad/zur/anzeige.toml` überwacht die Offline-Anzeige zusätzlich das vorhandene Chromium-Fenster und die sichtbare Ausgabe. Der Adapter benötigt eine X11-Sitzung mit 24-Bit-TrueColor und `python3-xlib`. Er prüft Prozesszustand und X11-Ping getrennt von den Bildpunkten. Ein fehlendes, angehaltenes oder nicht antwortendes Chromium-Fenster schaltet direkt auf die Ersatzanzeige. Ein abgelaufenes Bildwechsel-Zeitfenster meldet „Bildwechsel nicht bestätigt“. Nach stabiler Erholung wird der Kiosk zur Sichtprüfung eingeblendet. Der Monitor verlangt wieder passende Uhrziffern und einen beobachteten Fotowechsel. [Chromium und X11-Ping](https://chromium.googlesource.com/chromium/src/ui/platform_window/x11/x11_window.cc)

Die [Beispielkonfiguration](config/display-monitor.example.toml) auf die tatsächliche `WM_CLASS`, Foto-Wechselperiode und Bildschirmgeometrie abstimmen. Den Bildausschnitt innerhalb der Fotos ohne Uhr, Wetter oder Animationen wählen. Vier Ziffernrechtecke prüfen `HH:MM`, sechs prüfen `HH:MM:SS`. Pro Kalibrierlauf die gerade sichtbaren Ziffern in Leserichtung ohne Doppelpunkte eingeben. Die JSON-Ausgaben zu einer lokalen `clock-glyphs.json` mit einem Eintrag für jede Ziffer von 0 bis 9 zusammenführen. Der Kalibrierlauf gibt nur Ziffernmasken aus.

```bash
PYTHONPATH=src python3 -m pictureframe.display_probe --config /pfad/zur/anzeige.toml --learn 1234
```

Für den gemeinsamen Betrieb den Aufruf aus „Offline-Anzeige im Labor“ um `--display-monitor` sowie die kalibrierten Werte für `--initial-error` und `--drift-ppm` ergänzen. Ein gültiger lokaler Zeitbezug ist für die Prüfung der Kiosk-Uhr erforderlich. Bei der sichtbaren Wiederanlaufprüfung kann ein fehlerhafter Kiosk kurz erscheinen, bis erneut ausreichend sichtbare Messwerte vorliegen.

Gleiche aufeinanderfolgende Fotos und dauerhaft statische Bilder können einen Bildwechsel anhand der Pixel allein nicht belegen. Die Überwachung liest die X11-Ausgabe des Kiosks. Eine stehende Grafiksitzung, die Ersatzuhr selbst und das physische Panel brauchen einen separaten Beobachter und Ausweichpfad. Automatische Chromium-Neustarts gehören zum Wiederherstellungsdienst.

## Automatische Wiederherstellung im Labor

Die Wiederherstellung wird über `--recovery /pfad/zur/recovery.toml` im Aufruf der Offline-Anzeige aktiviert. Für Browsermaßnahmen ist zusätzlich der konfigurierte `--display-monitor` erforderlich. Die [Beispielkonfiguration](config/recovery.example.toml) benennt das vorhandene WLAN-Profil, die für Chromium zuständige systemd-Benutzer-Unit und die dauerhafte Zustandsdatei. Die Unit muss den bestehenden Kiosk-Aufruf verwalten. Für das gezielte Neuladen braucht sie ein funktionierendes `ExecReload`. Die grafische Sitzung läuft unter dem Kiosk-Benutzer. Die Berechtigungen für Profilaktivierung, NetworkManager-Neustart und regulären Systemneustart sind vor einem Gerätetest separat zu prüfen.

Die Zustandsdatei bei der **Ersteinrichtung eines Testgeräts** einmal unter dem Dienstkonto in einem vorhandenen privaten, persistenten Verzeichnis anlegen. Den Pfad auch als `state_file` konfigurieren.

```bash
PYTHONPATH=src python3 -m pictureframe.recovery --init /pfad/zu/betriebsdaten/recovery.sqlite
PYTHONPATH=src python3 -m pictureframe.recovery --hardware-status
```

Ein bestätigter Assoziationsverlust löst nach 30 s einen Verbindungsversuch aus. Für höhere Eskalation muss zusätzlich ein dauerhafter lokaler Manager- oder SDIO-Defekt belegt sein. Für einen Systemneustart müssen die Zeit gültig und derselbe lokale Fehler nach dem Dienstneustart frisch bestätigt sein. Bei isolierten Gateway-Erreichbarkeits-, DNS-, Internet- und HA-Fehlern laufen die Prüfungen weiter. Die Ersatzanzeige meldet die Ursache.

Für Chromium gelten maximal zwei automatische Neustarts in zehn Minuten mit mindestens 30 s Abstand. Für das System gelten mindestens 60 min Abstand und maximal drei Neustarts in rollierenden 24 h. Auch ein fehlgeschlagener oder unterbrochener Aufruf verbraucht seine Reservierung. Die Datenbank muss über Releasewechsel und Boots hinweg erhalten bleiben. Nach Verlust der Historie bleibt die Wiederherstellung gesperrt. Die Anzeige gibt das letzte Ergebnis oder den Sperrgrund aus. Die [Architektur](docs/ARCHITECTURE.md) beschreibt Zeitbasis und Wartungssperre.

## MQTT und Home Assistant

[MQTT-Diagnose, Einrichtung und Nachrichtenvertrag](docs/MQTT.md)

## Installation und Releasewechsel

Die [Einrichtungsanleitung](docs/DEPLOYMENT.md) beschreibt den Read-only Deploy-Key, die sechs Verwaltungsbefehle, den automatischen Funktionscheck und den geprüften Rückweg.

### Lokale Uhr im Normalbetrieb

Ein Freigabeprofil enthält im Display-TOML einen Abschnitt `[clock_overlay]`. Die native Uhr belegt das kalibrierte Rechteck der bisherigen Kioskuhr. Die Ziffernfelder müssen gleich groß sein und auf derselben Höhe liegen. Position, Schrift, Kontrast und Hintergrund am Testdisplay an die Referenz anpassen. Die Bildschirmprobe liest die sichtbaren Ziffern unabhängig vom zeichnenden Prozess. Bei ungültiger Zeit übernimmt die zeitlose Ersatzfläche.

Für die Kalibrierung allein auf dem freigegebenen Testdisplay `PYTHONPATH=src python3 -m pictureframe.clock_overlay --config /pfad/zur/anzeige.toml` ausführen und die erzeugte JSON-Ausgabe nach erfolgreichem Lauf als konfigurierte Ziffernmaskendatei speichern. Währenddessen erscheinen dort Testziffern. Eine unkalibrierte Übernahme der Beispielgeometrie kann Teile des Dashboards verdecken.

Für die Ersatzuhr denselben Kalibrierlauf mit `--fallback` wiederholen und die JSON-Ausgabe als `fallback_glyph_file` des Geräteprofils speichern. Bei geänderter Auflösung, Skalierung oder Schrift beide Läufe wiederholen. Bleibt ein korrekter Pixelnachweis der Ersatzuhr vier Sekunden lang aus, verdeckt die Anwendung Zeit und Datum und fordert die unabhängige Wartungsfläche an. Bei Stillstand der ganzen Anwendung erkennt die Wartungsfläche den abgelaufenen Laufstatus selbst.
