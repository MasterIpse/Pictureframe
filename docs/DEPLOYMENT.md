# Installation, Updates und Fernwartung

Die Verwaltungsbefehle und der unabhängige Rückrollhelfer sind im Repository implementiert. Die folgende Einrichtung gilt für ein freigegebenes Testgerät mit der inventarisierten X11-Sitzung. [Systembestand](CURRENT_SYSTEM.md)

## Einrichtung auf einem Laborgerät

1. Einen geprüften Release-Tag mit `deploy/` und `src/` bereitstellen. Auf der Freigabestation den vollständigen Commit mit `git rev-parse 'refs/tags/v1.0.0^{commit}'` ermitteln. Tag, Commit, Profil und eindeutige Freigabekennung über einen unabhängigen administrativen Weg nach `/etc/pictureframe/management.toml` übertragen. Nur Administratoren dürfen diese Datei und die Profile schreiben. Eine neue Freigabekennung erlaubt einen bewusst erneuerten Versuch. Der Standardtag steht in `selected`. [Vorlage](../config/management.example.toml)
2. Das Konto `pictureframe-fetch` mit privatem Home einrichten. Unter diesem Konto `ssh-keygen -t ed25519 -f ~/.ssh/github-pictureframe -C pictureframe-deploy` ausführen. Für unbeaufsichtigten Bezug einen verfügbaren Agenten verwenden oder einen dedizierten passphrasenlosen Schlüssel mit Dateimodus 0600. In den GitHub-Repository-Einstellungen unter **Deploy keys → Add deploy key** nur die öffentliche `.pub`-Zeile hinterlegen. **Allow write access** bleibt ausgeschaltet. Den öffentlichen GitHub-Hostschlüssel gegen die von GitHub veröffentlichten Fingerabdrücke prüfen und in der `known_hosts` dieses Kontos hinterlegen. [Deploy-Keys](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/managing-deploy-keys) · [GitHub-Hostschlüssel](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)
3. In der SSH-Konfiguration des Bezugskontos den folgenden Hostalias einrichten. Als dieses Konto einmal `git clone --bare git@pictureframe-source:MasterIpse/Pictureframe.git ~/pictureframe.git` ausführen. Der Verwaltungshelfer führt die weiteren Git-Aufrufe unter demselben Konto aus.
4. Den administrativen Bootstrap aus einer vertrauenswürdig bezogenen, gegen den freigegebenen Commit geprüften Arbeitskopie ausführen. Auf dem Testgerät zuerst die Pakete aus `deploy/packages.lock` mit `xargs -r -a deploy/packages.lock sudo apt-get --no-remove install --` installieren. Die Datei bindet die direkten Laufzeit- und Systemwerkzeuge an Debian-Versionen. Für einen später identischen Systemaufbau das geprüfte armhf-Image einschließlich Paketquellen oder Paketarchiv aufbewahren. Anschließend `sudo deploy/install-tools.sh` ausführen. Der Helper, die Befehlslinks und die Units liegen außerhalb der einzelnen Releases. Eine Änderung am Bootstrap ist ein eigener administrativer Vorgang.
5. Die Beispielverwaltung nach `/etc/pictureframe/management.toml` kopieren. Das Unterverzeichnis `profiles/rahmen1/` enthält `runtime.toml` mit den numerischen, auf dem Gerät kalibrierten Schlüsseln `initial_error` und `drift_ppm`, dazu `network.toml`, `display.toml` und die zugehörigen Ziffernmasken. Optionale Dateien heißen `mqtt.toml` und `recovery.toml`. Für Parameter und Kalibrierung siehe [README](../README.md). Neue Konfigurationsstände in einem eigenen Profilverzeichnis bereitstellen. Den Profilinhalt bindet der Helfer per SHA-256 an die Transaktion. Zugangsdaten über geschützte Dateien außerhalb des Profils referenzieren. Für MQTT verweist `version_file` auf `/opt/pictureframe/current/VERSION`.
6. `/var/lib/pictureframe` für das Konto `ilan` privat und beschreibbar anlegen. Bei aktivierter Recovery deren SQLite-Datei unter diesem Konto einmalig mit dem freigegebenen Quellstand initialisieren, etwa aus dessen Wurzel mit `sudo -u ilan env PYTHONPATH="$PWD/src" python3 -m pictureframe.recovery --init /var/lib/pictureframe/recovery.sqlite`. In beiden Konfigurationen denselben absoluten Datenbankpfad setzen. Wenn Recovery deaktiviert ist, den Eintrag `recovery_db` weglassen. `/var/lib/pictureframe-management` und die Release-Verzeichnisse gehören der Administration. Der Laufstatus wird einmal je Sekunde im flüchtigen `/run/pictureframe` ersetzt.
7. Die Sitzung nach der RC2-Anleitung unten vorbereiten. Displaynummer, Xauthority, Benutzer, UID und Sessionbus gegen das Laborsystem prüfen. Den alten Autostart und das Browserprofil vorher sichern.
8. Als Administrator `systemctl daemon-reload` und `systemctl enable --now pictureframe-resume.timer` ausführen. `systemctl enable pictureframe-display.service` richtet den Start bei vorhandenem Release ein. Den freigegebenen Stand mit `sudo pictureframe-check-update` prüfen und mit `sudo pictureframe-update` installieren. `pictureframe-status` und `pictureframe-diagnostics` dienen dem lesenden Zugriff. Update, Rückweg und kontrollierter Browserneustart erfordern administrative Rechte. Sudo-Regeln für delegierte Bedienung nur für die gewünschten installierten Befehle mit festem Argumentumfang vergeben. Insbesondere das Überschreiben des Konfigurationspfads ist der Administration vorbehalten.

```sshconfig
Host pictureframe-source
    HostName github.com
    User git
    IdentityFile ~/.ssh/github-pictureframe
    IdentitiesOnly yes
    StrictHostKeyChecking yes
```

## Verhalten der installierten Werkzeuge

Der stabile Bootstrap und die Units gehören zur Prüfung des Kandidaten. Der Tag-Updater wechselt anschließend den Anwendungscode. Vor Aktivierung müssen beide lokalen Ziffernsätze, Geräteprofil, Hash des Releasearchivs, Paketquelle und der Bestandsrückweg reproduzierbar vorliegen. Die dauerhaft mitlaufende Wartungsfläche startet vor dem Anzeigedienst. Sie gibt die Fläche nach einem frischen Laufstatus mit `guard_required=false` frei. Ein Kandidat oder Rückweg muss dieses Statusformat unterstützen. Die Bootstrapeinrichtung am Laborgerät separat prüfen. Der Wiederanlauftimer versucht es nach fünf Minuten erneut. [Prüfprotokoll](RELEASE_REVIEW.md)

`pictureframe-check-update [tag]` prüft den ausgewählten Tag gegen den administrativ hinterlegten Commit. `pictureframe-update [tag]` erstellt das Release aus dem Git-Objekt, prüft Paketstände, Datenformat und Konfiguration und aktiviert es per atomarem Symlinkwechsel. Ein aktiver Vorgänger muss die Funktionsprüfung bestehen. Bei Ersteinrichtung werden der vorhandene Browser und die Netzwerkziele geprüft. Updates verändern weder OS-Pakete noch bestehende Profile. Ein geänderter Paketstand erfordert eigene, mit dem Rückweg kompatible Systemwartung.

Die Prüfung nach Aktivierung verlangt die neue Commit-ID, den aktiven systemd-Hauptprozess, aktuelle Bootzeit, Fortschritt des Netzwerk-Watchdogs, verifizierte Zeit, eine eingeblendete lokale Ersatzfläche im bisherigen Prozesslauf sowie korrekte Kioskuhr und einen neuen beobachteten Fotowechsel. Der Standard sind 180 Sekunden. Den Zeitraum bei der Freigabe anhand Fotozyklus, Kaltstart und Zeitabgleich festlegen. Fehlt der Nachweis, stellt der unabhängige Helfer den Vorgänger wieder her und prüft ihn. Beim ersten Rückweg setzt er den Bestandskiosk unter eine zeitlose Wartungsfläche. `pictureframe-restart` startet ausschließlich den konfigurierten Browser-Benutzerdienst neu und prüft die tatsächliche Anzeige erneut.

`pictureframe-rollback` aktiviert den letzten geprüften Vorgänger samt gespeichertem Profil. Persistente Phasen, Verzeichnis-Synchronisation und dieselbe Recovery-Dateisperre schützen die Umschaltung. Bei Prozessverlust übernimmt der Timer. Eine neue Boot-ID sperrt den Start eines unbestätigten Kandidaten. Ein bereits begonnener Prüfversuch des Rückwegs wird nach Unterbrechung geprüft. Nach fehlgeschlagener Rückwegprüfung bleibt die Verwaltung gesperrt. Diagnose prüfen, die Ursache beheben und dann bewusst `sudo pictureframe-rollback` zum erneuten Rückweg aufrufen. Bei jeder erneuten Bereitstellung werden überholte Release-Verzeichnisse bereinigt. Aktiver Stand, Rückweg und aktueller Kandidat bleiben geschützt.

Die Projektpakete verwenden Betriebsdatenformat 1. Inkompatible Releases müssen einen neuen, geprüften Migrationsweg mitbringen. Das Verfahren schützt Konfiguration und Betriebsdaten über Softwarewechsel. Eine beschädigte SD-Karte erfordert die separate Systemsicherung.

## Pfade und Rechte

| Pfad | Zweck |
|---|---|
| `/home/pictureframe-fetch/pictureframe.git/` | Git-Objektspeicher des dedizierten Kontos für Release-Bezug auf dem Pi |
| `/opt/pictureframe/releases/<version>/` | Installierte, nach der Bereitstellung unveränderliche Releases |
| `/opt/pictureframe/current` | Atomar austauschbarer Verweis auf die aktive Version |
| `/etc/pictureframe/` | Lokale Konfiguration, Zugriffsrechte und geschützte Zugangsdaten beziehungsweise Verweise darauf |
| `/var/lib/pictureframe/` | Persistente Geräte-ID, Ereigniswarteschlange, Fehlerzähler, Neustartbudget und Neustarthistorie |
| `/var/lib/pictureframe-management/` | Root-eigene Transaktionshistorie und Verwaltungssperre |
| `/run/pictureframe/` | Flüchtige lokale IPC-Sockets und Laufzustände |

Der Pi erhält einen separaten Read-only-Deploy-Key für das private GitHub-Repository. Sein privater Schlüssel bleibt außerhalb des Repositorys und ist nur für das Release-Bezugskonto lesbar. Die Kiosk-Sitzung, der Watchdog und Home Assistant benötigen keinen GitHub-Schlüssel. SSH-Hostschlüssel werden gegen eine vertrauenswürdige Quelle geprüft. Die Fernwartung nutzt eigene SSH-Berechtigungen im vorgesehenen internen Verwaltungsnetz. [GitHub-Dokumentation zu Deploy-Keys](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/managing-deploy-keys)

Diagnose und Status laufen unprivilegiert. Chromium-Neustart, Release-Umschaltung und erforderliche Betriebssystemaktionen erhalten jeweils eng begrenzte Rechte über fest definierte Aufrufe. Konfiguration und Schlüssel liegen mit restriktiven Eigentümer- und Leserechten außerhalb der Anwendung. Die Diagnose gibt ausgewählte Zustände und Zeitstempel aus und bereinigt URLs, Sitzungsdaten und andere Geheimnisse. Die MQTT-Integration stellt Status und Ereignisse bereit. Administrationsbefehle laufen über SSH.

## Erstinstallation nach Freigabe

1. Exakten Pi-, Paket-, Sitzungs-, Display- und Netzbestand verifizieren. Aktiven Autostartpfad, dessen Zuständigkeit und systemnahe Einstellungen erfassen. Referenzanzeige und funktionsfähigen SSH-Pfad vorab prüfen.
2. Geschützte lokale Sicherung und Wiederanlaufanleitung für die bisherige Kiosk-Sitzung vorbereiten. Wiederherstellung mit einer Kopie auf dem Testsystem erproben. Bereinigte Ergebnisse dokumentieren.
3. Eindeutigen Release-Tag auf der VM erstellen und über den freigegebenen Workflow bereitstellen. Auf ARMv7 getestete Abhängigkeiten und Integritätsnachweise müssen zum Tag gehören. Klären, wie die Signatur beziehungsweise Freigabe an den Ziel-Commit gebunden wird.
4. Nur nach Freigabe den Read-only-Zugriff und lokale Rechte einrichten. Versionspfade und Dienstanbindung idempotent installieren. Für Kiosk und Ersatzanzeige den in der Inventur ermittelten Startpfad nutzen. Vor Aktivierung Startskripte, Display-, Profil- und WLAN-Werte mit der Bestandsaufnahme vergleichen.
5. Den ersten Funktionscheck durchführen. Bei Fehlschlag die bisherige Kiosk-Sitzung samt originalem Autostartpfad wiederherstellen und deren Funktion prüfen. Der Erstinstallations-Rückweg ist im Labor zu belegen.

## Update und automatischer Rollback

1. **Freigabe prüfen.** Ein autorisierter Aufruf startet das Update. Mit Versionsargument wird genau der gewünschte freigegebene Tag gewählt. Ohne Argument wird nur eine zuvor eindeutig freigegebene Version verwendet. Der Tag wird im Transaktionsstatus an seinen geprüften Commit gebunden.
2. **Vorbereiten.** Verwaltungsvorgänge serialisieren. Tag und Abhängigkeiten verifizieren, freien Speicher und Rechte prüfen, neue Version in eigenem Verzeichnis installieren und Konfiguration validieren. Die laufende Version bleibt während der Vorbereitung aktiv. Einen brauchbaren Rückweg und eine kompatible Konfigurations- und Datenversion vor dem Umschalten prüfen.
3. **Aktivieren.** Bisheriges Release und zugehörigen Konfigurationsstand persistent als Rückweg festhalten. `current` atomar wechseln und nur die betroffenen Dienste und die Anzeige neu starten. Versionsgebundene Dienstdefinitionen werden mit der Umschaltung koordiniert.
4. **Prüfen.** Lokaler Komponententest mit Versionsgleichheit, systemd-Status und fortschreitendem Watchdog, gültiger Start-/Zeitstatusbehandlung, nativer Ersatzanzeige und regulärer Anzeige nach den vereinbarten Kriterien. Vor der Umschaltung Baseline für externe Abhängigkeiten und nötige Testbedingungen erheben. Bei fehlenden Voraussetzungen Aktivierung zurückstellen. Wenn nach Umschaltung kein vollständiger Erfolg im Health-Check-Fenster nachgewiesen wird, automatisiert zurückrollen und den tatsächlich beobachteten Fehlergrund protokollieren.
5. **Abschließen oder zurückrollen.** Bei Erfolg aktives Release bestätigen und den letzten geprüften Rückweg behalten. Bei Fehler den vorherigen Release-Verweis sowie benötigte Konfigurations- und Dienststände wiederherstellen, Dienste starten und Rückkehr prüfen. Scheitert diese Prüfung, Ersatzanzeige und Diagnosepfad soweit verfügbar erhalten und die Transaktion als fehlgeschlagen markieren. Eine unterbrochene, noch nicht bestätigte Umschaltung wird beim nächsten Start anhand des Transaktionsstatus auf den vorherigen Stand zurückgeführt.

Neustartbudget, Zustellereignisse und betriebliche Historie laufen über Releasegrenzen fort. Release-Migrationen müssen mit dem bisherigen Stand kompatibel sein oder einen getesteten Rückweg für ausschließlich migrationsbetroffene Daten anbieten. Ein Rollback setzt den Verbrauch des Neustartbudgets und die Empfangsbestätigungen nicht zurück. Anzahl und Speicherbedarf vorgehaltener Versionen werden nach Messung auf dem Pi begrenzt.

### Ausfall während Update oder Rollback

Ein kleiner, außerhalb des Kandidaten installierter Start- und Rollbackhelfer liest den dauerhaften Transaktionsstand vor dem Kiosk-Start. Marker und Verweiswechsel müssen auch bei Stromverlust wiederherstellbar sein. Bei dateibasierter Umsetzung Datei und Elternverzeichnis nach atomarem Ersetzen synchronisieren. Der Helfer erfasst vorherigen und neuen Commit sowie die Phasen vorbereitet, aktiviert, bestätigt, Rollback begonnen und abgeschlossen oder gesperrt. Die Wiederaufnahme prüft den tatsächlichen Verweis und die zugehörigen Dienste. Sie setzt einen begonnenen Rückweg idempotent fort. Während einer offenen Transaktion sperrt dieselbe Koordination automatische Systemneustarts und konkurrierende Kiosk-Reparaturen. Der Zeitentzug bleibt aktiv.

Ein Kandidat erhält genau einen automatischen Rückweg zum zuvor geprüften Stand. Schlägt dessen Prüfung ebenfalls fehl, den Fall sichtbar melden, automatische Versionswechsel sperren und den lokalen Diagnosezugang offenhalten. Eine erneute Aktivierung des Kandidaten benötigt eine neue Freigabe. Beim allerersten Rückweg kann der alte Kiosk die neue Zeitüberwachung noch nicht leisten. Dieser Betriebszustand muss für den Betreiber erkennbar sein. Bis zur manuellen Übernahme ist eine uhrlose Störanzeige vorzusehen, wenn die bisherige Uhr nicht überwacht werden kann.

Für den Labortest beträgt das vorgeschlagene Kandidaten-Prüffenster 180 s ab Aktivierung. Vor Freigabe muss es mindestens den gemessenen Kaltstart, 30 s Stabilisierung, einen vollständigen Foto-Wechseltermin und die Sichtprüfung abdecken. Währenddessen müssen Status und Ersatzanzeige schon ohne HA funktionieren. Den tatsächlichen Wert im Releaseprotokoll festhalten. Die Fehlerfälle sind in T15 und T26 beschrieben. [Testplan](TEST_PLAN.md)

## Vorgesehene Verwaltungsbefehle

| Befehl | Verhalten |
|---|---|
| `pictureframe-status` | Zeigt aktive Version, Anzeige, Zeitgültigkeit, Zustände, letzte Aktion, Update-Status und Neustart-Sperrgründe. |
| `pictureframe-diagnostics` | Stellt bereinigte Proben, Systemwerte und relevante Journalereignisse zusammen. |
| `pictureframe-restart` | Startet den Kiosk-Browser kontrolliert neu und prüft die Anzeige. |
| `pictureframe-check-update` | Prüft und meldet Versionen und Freigabestatus. Die aktive Version bleibt unverändert. |
| `pictureframe-update [version]` | Startet die geprüfte Update-Transaktion für eine ausdrücklich freigegebene Version. |
| `pictureframe-rollback` | Aktiviert den letzten geprüften Rückweg und prüft dessen Funktion. |

Die Vertrauensquelle ist die administrativ gepflegte Zuordnung von Tag zu vollständigem Commit. Freigabeberechtigte, konkretes Prüffenster und Verteilung der Zugangsdaten sind betrieblich festzulegen. Die Abnahmekriterien stehen im [Testplan](TEST_PLAN.md).

## Prüfsumme für die erste Freigabe

Auf der Freigabestation den vollständigen, geprüften Commit anstelle von COMMIT einsetzen und den SHA-256-Wert unabhängig vom Bezugskonto als `archive_sha256` im Freigabeeintrag hinterlegen. Beide Seiten verwenden dasselbe Git-Archivformat und dieselbe tar-Maske.

```bash
git --no-replace-objects -c tar.umask=0002 archive --format=tar COMMIT src/pictureframe deploy/packages.lock deploy/data-format | sha256sum
```

Der Freigabehelfer begrenzt das unkomprimierte Archiv auf 16 MiB. Bereits mit dem früheren Laborhelfer bereitgestellte Versionen besitzen keinen Archivnachweis. Solche Verzeichnisse vor der ersten Produktivfreigabe in einer separaten Laborinstallation neu aus dem geprüften Commit aufbauen. Der stabile Bootstrap gehört zur Freigabeprüfung.

## RC2 auf einem freigegebenen Laborabbild einrichten

1. Stabilen Bootstrap, Displayprobe, beide Reader und Units aus demselben geprüften Quellstand bereitstellen. Die Display-Unit zieht die Zeit- und Kernel-Units als optionale Abhängigkeiten nach. Für einen Adapter mit anderem Namen das Argument der Kernel-Unit und das Netzwerkprofil gemeinsam anpassen. Der Benutzer der Kernel-Unit ist dynamisch und hat ausschließlich zum Lesen des Journals die Zusatzgruppe systemd-journal. Die Ausgabe nach /run/pictureframe-kernel enthält keine Logtexte.
2. Als Sitzungsbenutzer den zuvor gesicherten Starter aufteilen: `python3 deploy/prepare-session.py ~/kiosk.sh ~/.config/pictureframe`. Das Ziel muss neu sein. Die zwei privaten ausführbaren Dateien erhalten die vorhandenen Displaykommandos und Chromium-Argumente. Zusätzliche Startlogik manuell prüfen. Der neue xinitrc führt session-init einmal aus, startet openbox-session, wartet auf den schutzbereiten Systemdienst und dessen PID-Markierung im aktuellen X-Server und startet dann die Browser-Unit. Den bisherigen parallel gestarteten Kiosk deaktivieren. Bei neuem X-Server wird die Kette erneut durchlaufen. Zur Rückkehr die gesicherte .xinitrc wiederherstellen.
3. Das Beispiel [49-pictureframe.rules](../deploy/polkit/49-pictureframe.rules) nach Prüfung der lokalen Identitäten separat als Root nach /etc/polkit-1/rules.d kopieren. Der Bootstrap aktiviert diese Rechte nicht. Das lokale aktive Sitzungskonto kann den Schutzdienst starten. Die feste System-Unit pictureframe-display.service mit NoNewPrivileges darf den NetworkManager neu starten, NetworkManager-Verbindungssteuerung aufrufen und einen gewöhnlichen login1-Neustart anfordern. Das Recht network-control ist bei NetworkManager breiter als ein einzelnes Profil. Der Adapter bindet Profil und Interface. Kein Recht für Paketinstallation, freie systemctl-Ziele, mehrere Sitzungen oder Umgehung von Inhibitoren. Bestehende effektive Gruppen, sudo- und Distributionsregeln prüfen. Die Journal-Lesergruppe gehört ausschließlich an den Kernelleser. Positive und negative Berechtigungstests für die realen Dienste bleiben Voraussetzung. [Polkit-Subject und Regeln](https://polkit.pages.freedesktop.org/polkit/polkit.8.html)
4. In runtime.toml gelten ohne Änderung die bisherigen Grenzen. Nach Geräteabnahme explizit `clock_max_age = 86400` und `clock_max_error = 30` setzen, dazu die gemessenen konservativen Werte für initial_error und drift_ppm. Keine Beispiel-Driftrate als Kalibrierung übernehmen. Bei 1 s Anfangsfehler und 2 s Reserve für beobachtete Abweichung bleiben 27 s für Drift, also höchstens 312,5 ppm über einen Tag. Die beiden nativen Ziffernsätze am Gerät kalibrieren. Für bekannte Wiederholungen max_identical_intervals festlegen. repair_photo_stall nur mit dokumentierter Obergrenze für absichtlich identische Szenen einschalten.
5. Zusätzlich zum [Ereignis-Blueprint](../deploy/home-assistant/pictureframe-notification.yaml) auf Labor-HA den [Erreichbarkeits-Blueprint](../deploy/home-assistant/pictureframe-availability.yaml) mit Sequenzsensor, notify-Ziel und eigenem persistentem input_text ohne initial-Wert konfigurieren. Im Ereignis-Blueprint denselben Helfer als outage_helper eintragen. Das Projektpaket installiert keine HA-Automation.

Am vorhandenen Pi ruft .bash_profile den Befehl startx in Zeile 4 auf. Bei der späteren Labormigration ausschließlich diesen Aufruf innerhalb der vorhandenen TTY-/DISPLAY-Bedingung durch `/usr/local/libexec/pictureframe/start-session` ersetzen. Die Login-Shell und das Kioskskript vorher sichern. Der Starter versucht eine verlorene X-Sitzung nach 10, 30 und anschließend 300 s wieder aufzubauen. Eine mindestens 60 s laufende Sitzung setzt die Wartefolge zurück. Wartung an der Konsole oder per SSH muss den Starter beenden, bevor X absichtlich gestoppt wird. Für den Rückweg beide Startdateien zurückspielen.
