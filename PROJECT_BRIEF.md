# Pictureframe – Initialisierung und Bestandsaufnahme

## Ausgangssituation

- Entwicklungsumgebung: Ubuntu-VM auf Unraid.
- Repository: `MasterIpse/Pictureframe`, privat.
- Produktivsystem: Raspberry Pi 3B, `192.168.2.50`, Benutzer `ilan`.
- Betriebssystem: Raspberry Pi OS Trixie, ARMv7, 32 Bit.
- Anzeige: Chromium im Kiosk-Modus.
- Home Assistant: `192.168.2.7:8123`.
- Bestehende Fotoanzeige über Home Assistant mit Google-Photos-Integration.
- WLAN-Profil: `netplan-wlan0-WeAll`.
- Zuletzt verifiziert: WLAN-Energiesparmodus deaktiviert, feste BSSID `AC:8B:A9:D8:C3:F5`. Neustartfestigkeit noch prüfen.

## Projektziel

Entwicklung eines ausfallsicheren, selbstüberwachenden und selbstheilenden Bilderrahmens unter Beibehaltung der bestehenden Funktionalität. Eine eingefrorene oder ungültige Uhrzeit darf nicht unbemerkt angezeigt werden.

## Fachlicher Funktionsumfang

- FA-01: Bestehende Fotoanzeige, Uhrzeit und Wetter funktional und optisch erhalten.
- FA-02: Uhrzeit unabhängig von Home Assistant lokal erzeugen.
- FA-03: Gültigkeit der Systemzeit überwachen; bei ungültiger Zeit keine scheinbar verlässliche Uhrzeit anzeigen.
- FA-04: WLAN, Gateway, DNS, Internet und Home Assistant getrennt überwachen.
- FA-05: Anhaltende Verbindungsstörungen innerhalb von 20 Sekunden erkennen.
- FA-06: Lokale Ersatzanzeige mit Uhrzeit (sofern gültig), Datum, Fehlerursache und Wiederherstellungsstatus.
- FA-07: Browserabsturz und eingefrorenen Browser unabhängig vom Browser selbst erkennen.
- FA-08: Tatsächliche Aktualisierung der Anzeige, Bildwechsel und Uhrzeit überwachen.
- FA-09: Automatische, ursachenbezogene Fehlerbehebung.
- FA-10: Automatische Rückkehr zur normalen Anzeige.
- FA-11: Watchdog automatisch starten, unabhängig überwachen und bei Absturz neu starten. Hardware-Watchdog prüfen und gegebenenfalls integrieren.
- FA-12: Systemzustand, Ressourcenverbrauch, Unterspannung und WLAN-Treiberfehler erfassen.
- FA-13: MQTT-Integration in Home Assistant einschließlich Verfügbarkeitsüberwachung, Zuständen, Diagnose, Fehlerzählern, letzter Wiederherstellungsmaßnahme und Softwareversion.
- FA-14: iPhone-Benachrichtigungen bei länger anhaltenden Störungen und notwendigen Systemneustarts, sobald Übermittlung möglich ist.
- FA-15: Abgesicherte Fernwartung für Diagnose, Browserneustart, Update und Rollback.
- FA-16: Dauerhafte, nachvollziehbare und speicherbegrenzte Protokollierung.

## Konfigurierbare Standardparameter

| Parameter | Standardwert |
|---|---|
| Prüfintervall | 10 Sekunden |
| Offline-Anzeige | Nach 20 Sekunden anhaltender Störung |
| WLAN-Wiederverbindung | Nach 30 Sekunden |
| Netzwerkdienst-Neustart | Nach 2 Minuten |
| Systemneustart | Frühestens nach 5 Minuten nachgewiesener lokaler Netzwerkstörung |
| Mindestabstand automatischer Systemneustarts | 60 Minuten |
| Maximal softwareseitig ausgelöste Systemneustarts | 3 in 24 Stunden, neustartübergreifend gespeichert |
| Rückkehr zur regulären Anzeige | Nach 30 Sekunden stabiler Funktion |
| Benachrichtigung | Nach 5 Minuten Störung |

Externe Internet- oder Home-Assistant-Ausfälle dürfen keine unnötigen Systemneustarts verursachen. DNS-Fehler, lokale WLAN-Fehler, Browserfehler und ungültige Zeit unterscheiden. Bei vollständigem Systemstillstand Grenzen des Software-Watchdogs berücksichtigen.

## Nichtfunktionale Anforderungen

Kompatibilität mit Raspberry Pi 3B und ARMv7 (32 Bit); ressourcenschonender Betrieb; keine Cloudabhängigkeit für Überwachung und Ersatzanzeige; automatischer Start nach Stromausfall; Schutz gegen Neustartschleifen; Logrotation; keine Geheimnisse im Repository; modulare, wartbare und automatisiert testbare Architektur; Erhalt bestehender WLAN-, Bildschirm- und Chromium-Konfiguration; reproduzierbare Installation; keine ungefragten Updates; vom überwachten Browser unabhängige Überwachung und Notfallanzeige.

## Versionsverwaltung und Deployment

- Entwicklung ausschließlich auf der Entwicklungs-VM.
- GitHub als zentrale Quellcodeverwaltung.
- Freigegebene Produktivversionen über Git-Tags statt ungeprüfter Pulls vom Entwicklungsbranch.
- Raspberry Pi erhält einen separaten Read-only Deploy-Key.
- Quellcode, installierte Software, Konfiguration und Betriebsdaten getrennt verwalten.
- Updates nur nach ausdrücklicher Freigabe.
- Funktionstest nach jedem Update.
- Automatischer Rollback bei fehlgeschlagenem Update.
- Vorgesehene Verwaltungsbefehle: `pictureframe-update [version]`, `pictureframe-rollback`, `pictureframe-status`, `pictureframe-diagnostics`, `pictureframe-restart`, `pictureframe-check-update`.
- Vorgeschlagene Pfade: `~/pictureframe/` (Repository), `/opt/pictureframe/` (Installation), `/etc/pictureframe/` (Konfiguration), `/var/lib/pictureframe/` (Betriebsdaten).

## Verbindliche Arbeitsregeln für AGENTS.md

- Auf Deutsch kommunizieren.
- Eigenständig und evidenzbasiert arbeiten.
- Bestehende Installation und Änderungen respektieren.
- Keine ungefragten Produktivdeployments, Git-Pushes oder Neustarts produktiver Systeme.
- Keine Zugangsdaten, privaten Schlüssel oder Tokens im Repository.
- Bestehende Funktionen vor Änderungen inventarisieren.
- Änderungen automatisiert testen und verifizieren.
- Fehlerursachen nicht ohne Nachweis als gesichert darstellen.
- Entscheidungen und offene Punkte dokumentieren.
- Bei eindeutigen Aufgaben selbstständig handeln.

## Aktueller Arbeitsauftrag

1. Untersuche das lokale Repository und bereits vorhandene globale Codex-Arbeitsregeln.
2. Erstelle eine projektspezifische `AGENTS.md`.
3. Erstelle beziehungsweise aktualisiere `README.md`, `docs/REQUIREMENTS.md`, `docs/CURRENT_SYSTEM.md`, `docs/ARCHITECTURE.md`, `docs/DEPLOYMENT.md` und `docs/TEST_PLAN.md`.
4. Prüfe, ob ein lesender SSH-Zugriff auf den Raspberry Pi möglich ist.
5. Inventarisiere bei verfügbarem SSH-Zugriff die bestehende Installation einschließlich Autostart, Chromium-Konfiguration, Display, Netzwerk, Systemdiensten, Zeitsynchronisation, installierten Paketen und Ressourcenverbrauch. Keine Geheimnisse erfassen oder speichern.
6. Entwickle ein technisches Architekturkonzept anhand des tatsächlichen Systembestands.
7. Definiere Repository-Struktur und Implementierungsreihenfolge.
8. Dokumentiere alle offenen Fragen und technischen Risiken. Nicht verifizierte Bestandsdaten ausdrücklich kennzeichnen.

## Abnahme

Testfälle: WLAN-Ausfall, Internet-Ausfall bei funktionierendem LAN, DNS-Ausfall, Home-Assistant-Ausfall, Chromium beenden und einfrieren, Diashow einfrieren, ungültige Systemzeit, Watchdog-Ausfall, Raspberry-Pi-Neustart, Stromausfall, MQTT-Ausfall, wiederholte Netzwerkfehler, Update und Rollback sowie 72 Stunden störungsfreier Dauerbetrieb. Störungstests auf produktiven Systemen nur nach Freigabe.

Der gesamte Funktionsumfang soll in einer zusammenhängenden ersten Produktivversion umgesetzt werden. Definition of Done: vollständig implementiert, dokumentiert, reproduzierbar installierbar, getestet und rückrollbar; Abnahmekriterien erfüllt.

## Abgrenzung dieses Arbeitsauftrags

Jetzt ausschließlich Bestandsaufnahme, Dokumentation und Architekturplanung. Noch keine Implementierung der produktiven Software, keine Änderungen am Raspberry Pi oder Home Assistant und kein Git-Push. Berichte abschließend über die erstellten Dateien, den ermittelten Systembestand, die vorgeschlagene Architektur und bestehende Hindernisse.
