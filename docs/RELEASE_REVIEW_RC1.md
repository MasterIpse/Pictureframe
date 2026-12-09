# Gesamtprüfung für Pictureframe 1.0.0-rc1

**Entscheidung vom 9. Dezember 2026: Die Hardwareabnahme steht aus.** Der Arbeitsstand ist als lokaler Quellkandidat vorbereitet. Die Abnahmekriterien für eine Produktivfreigabe umfassen den sichtbaren HDMI-Ausgang, den Wiederanlauf nach Stromverlust und 72 Stunden Dauerbetrieb. Für diese drei Punkte liegen noch keine Messungen vor. Maßstab sind [Anforderungen](REQUIREMENTS.md) und [Testplan](TEST_PLAN.md).

## Prüfgegenstand und Nachweise

Geprüft wurden Laufzeitcode, Systemdienste, Sitzungsstart, Updatehelfer, Rechte an den Schnittstellen, Beispielprofile, MQTT-Blueprint, Tests und Betriebsdokumente. Der lokale Branch steht auf `b63b8ad`. Der Commit allein bezeichnet den Kandidaten nicht, da die Implementierung im Arbeitsbaum liegt. Der SHA-256-Fingerabdruck der 39 Dateien aus Code, Betriebsmitteln, Beispielprofilen und Tests lautet `a43a084128314953d507e0728f0c279cf2bf58a0f1dd0eee09f1ee5298ad8272`. Zur Berechnung in der Projektwurzel:

```python
import hashlib
from pathlib import Path

patterns = ("src/pictureframe/*.py", "config/*.example.toml", "deploy/*",
            "deploy/journal/*.conf", "deploy/home-assistant/*.yaml", "tests/unit/test_*.py")
files = sorted({p for pattern in patterns for p in Path(".").glob(pattern) if p.is_file()})
digest = hashlib.sha256()
for path in files:
    digest.update(str(path).encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
print(digest.hexdigest())
```

**Laborergebnis.** Auf der x86-64-Entwicklungs-VM bestanden alle 81 Tests zweimal, ohne Fehler oder Überspringungen.

| Xvfb-Bildschirm | Bestandene Tests | Laufzeit |
|---|---:|---:|
| 800×480, 24 Bit | 81 von 81 | 57,267 s |
| 1920×1080, 24 Bit | 81 von 81 | 57,558 s |

Der Aufruf war `PYTHONPATH=src python3 -m unittest discover -s tests/unit` je Xvfb-Sitzung, mit den zusätzlichen Laborbibliotheken für Tk, Xlib und Paho, PyYAML und Jinja, `DISPLAY`, `PICTUREFRAME_TEST_CHROME`, `PICTUREFRAME_TEST_MOSQUITTO` und `PICTUREFRAME_TEST_SYSTEMD=1`. Chromium lief im isolierten VM-Test mit `PICTUREFRAME_TEST_CHROME_NO_SANDBOX=1`. Der Broker lauschte auf Loopback. SQLite und die Git-Repositories lagen in temporären Verzeichnissen. Für den Hängertest lief die Anzeige unter einer eigenen temporären systemd-Benutzer-Unit. Netzwerkdienst- und Systemneustarts wurden über Testadapter ausgeführt. Die fünf mitgelieferten systemd-Units bestanden zusätzlich die statische Prüfung in einem temporären Verzeichnisbaum mit bereitgestellten Programmpfaden. Beide Shellskripte bestanden `sh -n`.

**Zielgerät, lesend verifiziert.** Raspberry Pi 3 Model B Rev 1.2, ARMv7 mit armhf-Benutzerland, Kernel `6.18.60+rpt-rpi-v7`, Python 3.13.5, SQLite 3.46.1 und `CLOCK_BOOTTIME`. Der Compiler des Pi hat alle 13 Python-Dateien aus Laufzeit und Verwaltung direkt im Speicher akzeptiert. Der Framebuffer meldet 1920×1080. Bei der Stichprobe waren rund 475 MiB RAM verfügbar und rund 22 GiB auf dem Dateisystem frei. Der BCM2835-Watchdog war aktiv, systemd meldete 60 s. Sämtliche 16 Paket-Pins entsprachen dem jeweiligen Kandidaten im vorhandenen APT-Cache. Elf waren in der vorgesehenen Version installiert. Für den Vollbetrieb fehlen Tk, Python-Xlib, Paho MQTT, `bind9-dnsutils` und Git. Paketinstallation, grafischer Programmstart und Lastverhalten auf armhf benötigen einen Labor-Pi. [Paketliste](../deploy/packages.lock) · [Systembestand](CURRENT_SYSTEM.md)

## Befunde und Korrekturen

| Ausfall oder Schwachstelle | Änderung und Prüfung |
|---|---|
| Nach Verlust des Netzwerk-Kindprozesses konnte die GUI weiterlaufen und dauerhaft ohne neue Messungen bleiben. Eine neue Ausgabe konnte alte Messwerte frisch aussehen lassen. | Zustandsmeldungen tragen den tatsächlichen Messzeitpunkt. Die Aufsicht begrenzt Größe und Alter der Nachrichten und startet das Kind nach Ausstieg oder ausbleibendem Fortschritt mit 1–60 s Abstand neu. Beide Fehler wurden mit einem echten Kindprozess injiziert. |
| Ein angehaltener GUI-Prozess behielt sein Fenster und seine PID. Hinter dem Fenster konnte weiterhin die alte Kioskuhr stehen. | Heartbeats kommen aus der grafischen Ereignisschleife. Eine eigene, vor der Anzeige gestartete Wartungsfläche verdeckt einen veralteten Laufstatus. Der systemd-Test hält den Hauptprozess mit SIGSTOP an, fordert innerhalb von 4 s die sichtbare Wartungsfläche und prüft anschließend einen neuen Hauptprozess und die Freigabe der Fläche. |
| Ein veralteter Browserbefund konnte bei Netzwiederkehr zu früh den Kiosk freigeben. Bewegte Bilder oder ein blinkender Doppelpunkt belegten für sich keinen korrekten Ziffernwert. | Rückkehr nach zusammenhängender Stabilitätsfrist, frischer Pixelprobe, korrekter Uhr und beobachtetem Fotowechsel. Lokale Kiosk- und Ersatzuhr verwenden getrennte Kalibrierungen. Vier Sekunden ohne bestätigte Ersatzuhr lösen die externe Verdeckung aus. Beobachtete Zeitabweichung und Drift teilen sich das Fehlerbudget. Eine entzogene Zeitfreigabe benötigt einen neuen Abgleich. |
| Eine frühere Fehlerursache konnte zur Eskalationsdauer einer neuen Ursache beitragen. Ein voller Meldepuffer konnte die Nachvollziehbarkeit eines Systemneustarts verlieren. | Störungsdauer je Ursache. Dauerhafte Buchung von Neustart und Zustellplatz in einer Transaktion. Bis zu 64 Einträge im MQTT-Ausgang plus 16 im Recovery-Journal wartende Neustartmeldungen. Ohne freien Zustellplatz bleibt der Neustart gesperrt. |
| Ein Commit-Pin allein prüfte die vom Bezugskonto gelieferten Archivbytes nicht. Ein ungeprüfter Laufstatus konnte die Updateentscheidung beeinflussen. | Vor Entpacken unabhängigen SHA-256-Wert prüfen, Archivgröße begrenzen, Status nur aus begrenzter regulärer Datei lesen und Typ, Zeit, Boot, PID, Commit sowie Fortschritt prüfen. Eine angeforderte Schutzfläche verhindert die Freigabe. Geprüft sind falscher Hash, überlanger Status und automatischer Rückweg. |
| Große Fotoausschnitte belasteten die X11-Rücklesung. Nach einer Brokerverbindung konnte ein alter Anzeigezustand als verfügbar erscheinen. | Für große Fotofelder genügen zwölf Messzeilen. Bei 1920 Pixeln Breite fallen 92.160 Byte Pixeldaten an, gegenüber 8.294.400 Byte für das Vollbild. MQTT verlangt nach Brokerverbindung und HA-Birth eine jüngere Anzeigeprobe. Broker-Wiederanlauf, Zustellbestätigung und Ausbleiben neuer Proben sind im Labor geprüft. |

## Abdeckung und ausstehende Abnahme

| Anforderungen und Testfälle | Verifiziert im Labor | Auf Zielgerät oder mit externem Empfänger offen |
|---|---|---|
| FA-01, FA-02, FA-03, FA-06, FA-08, FA-10 · T01, T08, T09, T20, T22 | Fotosignatur, falsche und stehende Ziffern, Zeitentzug, begrenzte Offline-Gültigkeit, kalibrierte X11-Ziffern, Mitternacht und beide Zeitumstellungen. Sichtbare Wiederkehr verlangt frischen Fotowechsel. | Referenz mit drei echten Motiven, Wetter, Uhrposition und Fotozyklus erfassen. Beide Uhren bei 1920×1080 auf dem Testgerät kalibrieren. Mit externer Zeitreferenz bei unberechtigter Uhrfreigabe, fehlendem Wechsel und eingefrorenem Xorg filmen. T20 fordert ≤1 s bei explizitem Entzug und ≤5 s bei verpasstem Wechsel. |
| FA-04, FA-05, FA-09, FA-10 · T02, T03, T04, T05, T14, T21 | WLAN, Adresse, Gateway, DNS, Internet und HA werden getrennt geprüft. Zehn simulierte Phasenlagen je Prüfdimension halten das 20-s-Erkennungsziel ein. Abhängige Folgefehler und ungeklärte externe Ursachen sperren lokale Eskalationen. | Mit realem AP, Gateway, DNS und HA Störungen auslösen und Kontrollpfade zeitgleich messen. Erkennung ab physischer Trennung und Umschaltung ab erster belegter Störung einzeln protokollieren. Bezugspunkt E-05 bestätigen. |
| FA-06, FA-07, FA-11 · T06, T07, T10, T11, T12, T24 | Test-Chromium angehalten und beendet, Browserreaktion und Pixelfortschritt separat geprüft. GUI-Hänger mit echter Dienstaufsicht und sichtbarer Verdeckung getestet. | Kaltstart ohne Internet, reale X-Sitzung, Openbox-Fensterreihenfolge und sichtbarer Rückweg. Frühen Bootfehler, dreifache Dienststartsperre, verzögerten Wiederanlauf und Hardware-Reset nur auf freigegebenem Testgerät untersuchen. |
| FA-09, FA-11, FA-14, FA-16 · T14, T23, T26 | SQLite-Konkurrenz, Unterbrechung nach Buchung, Sperren bei Zeit- und Speicherfehlern, neue Boot-IDs und rollierende Budgets. Maximal drei automatische Systemneustarts in 24 h bei mindestens 60 min Abstand. | Stromunterbrechung vor und nach dauerhafter Reservierung sowie beim Versionswechsel auf einer gesicherten Test-SD. Aktion, Melde-ID und verbleibendes Budget über echte Boots verfolgen. |
| FA-12, FA-13, FA-14, FA-16 · T13, T16, T17, T18, T25 | CPU-Deltas, Diagnosezähler, begrenzte Queues, Broker-Neustart, HA-Birth und Anwendungs-ACK. Lokaler YAML-/Jinja-Test prüft die Blueprint-Zweige, doppelte IDs und Quittierung nach Speicherung. | Labor-HA neu starten, verlorenes ACK und Abbruch zwischen Push und Verbuchung prüfen, Empfang auf einem iPhone nachweisen. RX-/TX-Fehler, Unterspannung und Logrotation gegen Gerätemessung vergleichen. |
| FA-15, FA-16 · T15, T19, T26 | Sechs Verwaltungsbefehle, Tag-/Archivprüfung, Dateisperre, defekter Kandidat, unterbrochene Aktivierung, defekter Rückweg und persistente Sperre. | Erstaufbau und Rückweg aus demselben armhf-Abbild mit realem Benutzerbus, Read-only Deploy-Key, sudo-/Polkit-Rechten und bestehendem Kioskprofil. Unberechtigte Wartung muss scheitern, das freigegebene Konto muss den festgelegten Befehl ausführen können. |

## Entscheidung vor dem ersten Git-Tag

1. **Sichtbarkeit und Zeit.** Eine positive X11-Rücklesung belegt den Inhalt des X-Servers. Ein eingefrorener Compositor, ein stehendes HDMI-Signal oder ein Panel mit altem Bild kann diesem Nachweis entgehen. Das Laborprotokoll muss die tatsächliche Restanzeige und den verfügbaren Rückweg zeigen. Die Kalibrierung muss die bisherige Dashboard-Uhr auch bei Fensterwechsel vollständig abdecken. Ausgangsfehler und Drift des Pi messen. Ein Dienstneustart wartet auf einen neuen timesyncd-Abgleich. Das Update-Prüffenster muss dessen Latenz und den Fotozyklus abdecken.
2. **Ressourcen.** Je 30 min mit derselben Bildfolge im Normal- und Ersatzbetrieb gegen die Kiosk-Baseline messen, danach T16 über 72 h auf demselben Kandidaten. Ziele sind zusätzlich ≤64 MiB PSS im 95. Perzentil, ≥100 MiB verfügbares RAM im 5. Perzentil und im Mittel ≤10 % eines Kerns für die Zusatzprozesse. Keine OOM-Ereignisse. Zwischen zweiter und letzter Stunde ≤8 MiB Zunahme der PSS-Mediane. Protokolle ≤16 MiB, Meldepuffer ≤2 MiB und projektbedingte Schreibmenge ≤8 MiB pro Tag überprüfen. Die einzelne RAM-Stichprobe entscheidet diese Kriterien nicht. [Messverfahren](IMPLEMENTATION_PLAN.md)
3. **Wiederherstellung und Rechte.** Kernel-Watchdog und systemd sind auf dem Bestandsgerät bereits aktiv. Ein Hardware-Reset fällt außerhalb der Softwarebudgets. E-07 benötigt einen nachgewiesenen Rückweg aus frühen Reset-Schleifen. Recovery, Autostart und Deploy-Key an einem separaten, wiederherstellbaren Gerät mit eingeschränkten Konten abnehmen. Netzwerk- und Sitzungsänderungen sind nicht Teil der lesenden Inventur.
4. **Freigabestand.** Die lokale Bezeichnung `1.0.0-rc1` dient der Laborzuordnung. Das Quellarchiv enthält die geprüften Eingaben und Betriebsdokumente. Die Produktivfreigabe benötigt danach einen ausdrücklich bestätigten Commit und Tag, den unabhängig berechneten Hash des Git-Releasearchivs, die geprüften Geräteprofile, das verfügbare armhf-Abbild und den protokollierten Rückweg. Die SHA-256-Prüfsumme des lokalen Quellpakets und der für den Updater benötigte Archivhash beziehen sich auf unterschiedliche Dateimengen. [Freigabeverfahren](DEPLOYMENT.md)
