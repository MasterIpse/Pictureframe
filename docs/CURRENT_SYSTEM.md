# Aktueller Systembestand

Erstaufnahme vom 8. Dezember 2026 (UTC). **Verifiziert** bezeichnet eigene Beobachtungen aus diesem Auftrag. **Laut Projektbrief** bezeichnet überlieferte Angaben. **Offen** bezeichnet fehlende Messungen oder Nachweise. Die lesende Nachprüfung vom 9. Dezember bestätigt ARMv7/armhf, Python 3.13.5, 1920×1080 und den aktiven BCM2835-Watchdog. Paketlücken und die Prüfung des finalen Codes stehen im [Freigabeprotokoll](RELEASE_REVIEW.md).

## Verifizierter lokaler Bestand

| Bereich | Befund |
|---|---|
| Entwicklungsumgebung | Die Shell meldete Ubuntu 26.04.1 LTS, Linux `7.0.0-48-generic` und `x86_64`. Die Zuordnung zu Unraid stammt aus dem Projektbrief. |
| Repository | Arbeitsverzeichnis `/home/ilan/projects/Pictureframe`. Branch `main` mit Tracking-Referenz `origin/main`, HEAD `b63b8ad`. Der Arbeitsbaum war zu Beginn sauber. Die Tracking-Referenz ist der lokal bekannte Stand. |
| Dateien vor dem Auftrag | Git verfolgte `.gitignore`, `PROJECT_BRIEF.md` und ein einzeiliges `README.md`. `docs/` war leer. Es gab keinen Anwendungscode, keine Tests und keine Installationsdateien im Checkout. |
| Arbeitsregeln | `/home/ilan/.codex/AGENTS.md` wurde vollständig gelesen. Der Inhalt entspricht den bereitgestellten globalen Arbeitsregeln. In den geprüften übergeordneten Projektpfaden und im Repository lag vor dem Auftrag keine weitere `AGENTS.md`. |
| Lokaler Netzwerkpfad | Interface `enp1s0` war aktiv. `ip route get` meldete die Zieladresse `192.168.2.50` als direkt erreichbar über `enp1s0` mit Quelladresse `192.168.2.173`. |

## Lesender Zugriff auf den Raspberry Pi

Die Anmeldung aus der Entwicklungs-VM mit strikter Hostschlüsselprüfung als `ilan` ist verifiziert. Die lesende Inventur vom 8. Dezember 2026 ergab folgende Befunde.

| Bereich | Messung am Pi |
|---|---|
| System | Raspberry Pi 3 Model B Rev 1.2, Raspbian GNU/Linux 13 (trixie), Kernel 6.18.60+rpt-rpi-v7, armhf. Momentaufnahme 410 MiB verfügbar bei 920 MiB Gesamtspeicher. |
| Hardware-Watchdog | `watchdog0`, Broadcom BCM2835 Watchdog timer, aktiv. Geräte-Timeout 60 s, systemd meldet `RuntimeWatchdogUSec=1min`. Bootstatus und nowayout jeweils 0. Ein echter Reset und sein Wiederanlauf bleiben ungeprüft. |
| Netzwerk | NetworkManager aktiv, Profil `netplan-wlan0-WeAll`, konfigurierte BSSID wie im Projektbrief, WLAN-Energiesparen aus. `iw` liegt in `/usr/sbin` und war über den SSH-Standardpfad nicht aufrufbar. Dienst-PATH bei der Integration prüfen. |
| Anzeige | Xorg, Openbox und Chromium 156 laufen. HDMI verbunden, Framebuffer 1920×1080. Chromium läuft in einem App-Scope des Benutzers. Die Beispiel-Unit `pictureframe-kiosk.service` existiert auf dem Pi nicht. Die Login-Shell startet X mit `startx`. `~/.xinitrc` führt `~/kiosk.sh` aus, das Openbox startet und Chromium per `exec` im Kioskmodus aufruft. Die physische Displaygeometrie bleibt offen. |
| Zeit | systemd-timesyncd aktiv, NTP synchronisiert, Zeitzone Europe/Berlin. |

### Frühere Verbindungsversuche

Der Zielhost wurde zweimal gezielt per SSH auf Port 22 angesprochen. Die Tests nutzten Batch-Modus, strikte Hostschlüsselprüfung und einen lesenden Remote-Befehl. Die Aktualisierung der Hostschlüssel war deaktiviert. SSH endete beide Male mit Status 255 und `No route to host`. Der IPv4-Nachbareintrag zum Ziel stand jeweils auf `FAILED`. Damit war die Nachbarauflösung auf dem direkten LAN-Pfad aus Sicht der VM gescheitert. SSH erreichte weder den Schlüsselaustausch noch die Anmeldung. Ob die Adresse noch stimmt, der Pi eingeschaltet ist, das WLAN verbunden ist und SSH lauscht, bleibt offen.

Eine ergänzende Abfrage des vorhandenen UniFi-Zugangs scheiterte beim Abruf der verfügbaren Lesefunktionen mit einem internen MCP-Fehler. Es liegt kein zusätzlicher Nachweis aus dem Controller vor.

Bei der anschließenden Architekturprüfung endete ein weiterer lesender SSH-Versuch ebenfalls vor der Anmeldung mit Status 255 und `No route to host`. Für CPU-Last, freien RAM, Bildausgabe und Zeitdienst liegen weiterhin keine Messungen dieses Geräts vor. Das Modell 3B hat laut Hersteller 1 GB RAM und vier CPU-Kerne mit 1,2 GHz. Für die Budgetplanung zählt der gemessene Spielraum bei laufendem Kiosk. [Modellspezifikation](https://www.raspberrypi.com/products/raspberry-pi-3-model-b/)

## Angaben aus dem Projektbrief

| Bereich | Überlieferte Angabe | Status in dieser Inventur |
|---|---|---|
| Produktivgerät | Raspberry Pi 3B, Ziel `192.168.2.50`, Benutzer `ilan` | Angaben aus dem Projektbrief. Die Adresse wurde für den Verbindungsversuch verwendet. Geräteidentität und Benutzerzugang inzwischen bestätigt. |
| Betriebssystem | Raspberry Pi OS Trixie, ARMv7, 32 Bit | Kernel, Architektur und Distribution inzwischen bestätigt |
| Anzeige | Chromium im Kiosk-Modus, Fotos aus Home Assistant mit Google-Photos-Integration | Ausgeliefertes Dashboard, URL ohne Parameter, Profil, Layout und Wechselintervall offen |
| Home Assistant | `192.168.2.7:8123` | HTTP-/TLS-Verhalten, Dashboard-Typ, Authentifizierung und MQTT offen |
| WLAN | Profil `netplan-wlan0-WeAll`, zuletzt deaktivierter WLAN-Energiesparmodus und feste BSSID `AC:8B:A9:D8:C3:F5` | Profil, konfigurierte BSSID und Energiesparmodus bestätigt. Neustartfestigkeit offen. |
| GitHub | Privates Repository `MasterIpse/Pictureframe` | Angabe aus dem Projektbrief. Lokaler Branch-Stand geprüft, GitHub-Status und Deploy-Key im Produktivsystem offen. |

## Ausstehende Inventur nach Wiederherstellung des Zugangs

Gezielt Befehle und Felder auswählen. Pfade und Versionsdaten genügen oft. Prozessargumente, Dienstdateien, Journalzeilen, Netzwerkkonfigurationen, URLs und Bildschirmbilder bei Bedarf vor der Dokumentation auf Zugangsdaten, Sitzungsinformationen und private Inhalte prüfen. Keine Rohdaten aus Browserprofilen oder per Shell eingebundene Konfigurationen kopieren.

| Bereich | Lesender Nachweis und erwartete Ergebnisse |
|---|---|
| Gerät, OS und Boot | Gerätemodell aus dem Device Tree, `uname -smr`, `dpkg --print-architecture`, `/etc/os-release`, Boot-ID, Uptime und ausgewählte Bootkonfiguration. Pi-Modell und ARMv7/armhf unterscheiden. |
| Autostart und Sitzungen | Aktives Boot-Ziel, Displaymanager, Autologin, Sitzungsbenutzer, produktiver Startpfad der Kiosk-Sitzung und Startreihenfolge ermitteln. System- und Benutzerdienste, Desktop-Autostart und bei Anzeichen weitere Startmechanismen abgleichen. |
| Chromium und Dashboard | Paketversion, zugehörige Prozessgruppe, gezielt bereinigte Kiosk-Flags, Profilverwendung, Anmeldung und Dashboard-Technik ermitteln. Mit Sichtprüfung Layout, Fotoquelle, Bildwechsel, Zeitformat und Wetteranzeige als Referenz dokumentieren. |
| Display | Sitzungstyp und Compositor per `loginctl` und Prozessmetadaten, aktiver DRM-Ausgang, Auflösung, Rotation, Bildskalierung sowie Energiespar- und Bildschirmabschaltung prüfen. Verfahren für sichtbare Ersatzanzeige und Bildrücklesung ableiten. |
| Netzwerk | Aktive Geräte und Profile, Netzwerkmanager, Adresse, Standardroute, Resolver, Treiber und WLAN-Assoziation prüfen. `iw`-Ausgaben zu Link und Energiesparen sowie profilbezogene Werte selektiv lesen. Schrittweise WLAN, Gateway, DNS, Internet und Home Assistant getrennt prüfen. Neustartfestigkeit beim nächsten freigegebenen Neustart prüfen. |
| Dienste und Zeit | Aktive beziehungsweise aktivierte Dienste für Grafik, Netzwerk, SSH, Zeit und vorhandene Überwachung erfassen. `timedatectl`, tatsächlich aktiven Zeitdienst, Synchronisationsstatus, lokale Zeitzone und vorhandene RTC prüfen. |
| Pakete | Mit `dpkg-query` relevante Versionen für Chromium, Kiosk, Grafik, Netzwerk, Zeit, systemd und Wartung erfassen. Verfügbarkeit geeigneter ARMv7-Abhängigkeiten für die Architektur prüfen. |
| Verbrauch und Hardwarezustand | Speicher, Dateisystem und Last im typischen Anzeigenbetrieb mehrfach messen. CPU der Browserprozesse sowie Temperatur, Unterspannung und WLAN-Treiberfehler erfassen, sofern lesbar. Mögliche Watchdog-Geräte über sysfs und Dateimetadaten prüfen. Ein Watchdog-Gerät zur Inventur keinesfalls öffnen. |
| Integration und Betrieb | MQTT-Broker und Erreichbarkeit, HA-Dashboard, erreichbare Messschnittstellen, Systemprotokollierung und vorhandene Fernwartung anhand ausgewählter Metadaten klären. |

Die weitere Inventur betrifft insbesondere Browser-Autostart, sichtbare Referenzanzeige und Langzeitmessungen. Offene Entscheidungen stehen in der [Architektur](ARCHITECTURE.md#offene-entscheidungen-und-risiken).

Die zusätzliche lesende Release-Inventur ermittelte fehlende Laufzeitpakete für Tk, Python-Xlib, Paho MQTT, dig und Git. Paketstände und verfügbare Kandidaten des Zielgeräts sind in [packages.lock](../deploy/packages.lock) erfasst. Eine Installation oder Gerätestartprüfung ist damit noch nicht belegt.
