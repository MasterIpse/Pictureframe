# Anforderungen

Der [Projektbrief](../PROJECT_BRIEF.md) definiert den Umfang. Die nachfolgenden Kriterien machen die Anforderungen prüfbar. Die Test-IDs stehen im [Testplan](TEST_PLAN.md).

## Funktionaler Umfang

| ID | Anforderung und prüfbares Ergebnis | Tests |
|---|---|---|
| FA-01 | Bestehende Fotoanzeige einschließlich Google-Photos-Quelle, Position und Darstellung von Uhrzeit und Wetter erhalten. Referenz sind das vorhandene Dashboard und beobachtete Bildwechsel am Zieldisplay. | T01, T16 |
| FA-02 | Uhrzeit auf dem Pi aus der lokalen Systemzeit und Zeitzone erzeugen. Bei isoliertem Home Assistant läuft die Uhr bei gültiger Systemzeit weiter. | T05, T09 |
| FA-03 | Start ohne bestätigte Zeit, Verlust der Zeitgültigkeit und unplausible Zeitsprünge erkennen. Ungültige Uhrzeit und aus ihr abgeleitetes Datum verdecken und den Zeitstatus anzeigen. | T09, T11, T12 |
| FA-04 | WLAN-Assoziation und IP-Status, lokalen Pfad zum Gateway, DNS-Auflösung, Internetverbindung und Erreichbarkeit von Home Assistant getrennt erfassen. Abhängige und mangels Aussagekraft unbekannte Ergebnisse ausweisen. | T02–T05 |
| FA-05 | Eine anhaltende Verbindungsstörung unter den Standardwerten innerhalb von 20 Sekunden erkennen. Das Zeitbudget umfasst Probe-Timeouts. | T02–T05, T14 |
| FA-06 | Nach der vorgesehenen Schwelle lokal auf eine Ersatzanzeige mit Datum und Uhrzeit bei gültiger Zeit, Fehlerursache und Wiederherstellungsstatus umschalten. Sie muss bei Chromium-Ausfall sichtbar sein. | T02–T07, T09 |
| FA-07 | Chromium-Absturz und Chromium-Hänger durch einen separaten Prozess erkennen. Ein vorhandener Prozess allein genügt als Health-Nachweis nicht. | T06, T07 |
| FA-08 | Tatsächlich dargestellte Bildwechsel und sichtbare Uhraktualisierung überwachen. Ausfall der Messung als Diagnosezustand behandeln. | T01, T07–T09 |
| FA-09 | Nur zur nachgewiesenen Fehlerklasse passende Wiederherstellungsmaßnahmen auslösen. Neustartgrenzen und Sperrgründe protokollieren. | T02–T10, T14 |
| FA-10 | Nach mindestens 30 Sekunden stabiler Funktion automatisch zur regulären Anzeige zurückkehren. Die Anzeige selbst gehört zur Stabilitätsprüfung. | T02–T09, T14 |
| FA-11 | Den Watchdog beim Boot automatisch starten, von systemd überwachen und bei Absturz oder Hänger wieder starten. Den Hardware-Watchdog am Pi prüfen und bei belegter Eignung integrieren. | T10–T12 |
| FA-12 | Systemzustand, CPU, Speicher, Datenträger, Unterspannung und WLAN-Treiberfehler erfassen. Nicht verfügbare Messwerte als unbekannt ausweisen. | T11, T16, T18 |
| FA-13 | In Home Assistant per MQTT Verfügbarkeit, Zustände, Diagnose, Fehlerzähler, letzte Wiederherstellungsmaßnahme und Softwareversion sichtbar machen. Wiederanlauf nach Broker- und Home-Assistant-Neustart nachweisen. | T05, T13 |
| FA-14 | Bei anhaltender Störung ab der Benachrichtigungsschwelle und bei notwendigen Systemneustarts eine iPhone-Meldung bereitstellen. Bei vorübergehend fehlendem Übermittlungsweg nachliefern. | T13, T14, T17 |
| FA-15 | Diagnose, Browserneustart, Update und Rollback über abgesicherte Fernwartung mit begrenzten Berechtigungen ermöglichen. | T15, T19 |
| FA-16 | Zustandswechsel, Ursachen, Wiederherstellung und Ergebnis dauerhaft nachvollziehbar und mit begrenztem Speicher protokollieren. | T11, T14, T16, T18 |

## Konfigurierbare Standardwerte

| Parameter | Standard | Bezug |
|---|---:|---|
| Prüfintervall | 10 s | Regelmäßiger Netzwerkzyklus. Die 20 s für FA-05 laufen ab tatsächlichem Fehlerbeginn und umfassen Timeouts und Zustandsentscheidung. Die sichtbare Uhrprüfung richtet sich nach dem Ziffernwechsel. |
| Offline-Anzeige | 20 s | Planungsannahme für rein abgefragte Pfade ist eine Dauer von 20 s ab erstem belegtem Fehlersignal. Sichtbarkeit und Gesamtlatenz ab tatsächlichem Ausfall getrennt messen. Die Betreiberentscheidung zur Bezugszeit ist offen. Siehe [E-05](ARCHITECTURE.md#offene-entscheidungen-und-risiken). |
| WLAN-Wiederverbindung | 30 s | Nachgewiesene lokale WLAN-Störung |
| Netzwerkdienst-Neustart | 2 min | Anhaltende lokale WLAN- oder Netzwerkstörung nach geeigneter milderer Maßnahme |
| Systemneustart | Frühestens 5 min | Ausschließlich bei fortbestehender nachgewiesener lokaler Netzwerkstörung nach milderen Maßnahmen |
| Abstand automatischer Systemneustarts | Mindestens 60 min | Neustartübergreifend für softwareseitig ausgelöste automatische Systemneustarts |
| Automatische Systemneustarts | Maximal 3 in rollierenden 24 h | Neustartübergreifend für softwareseitig ausgelöste automatische Systemneustarts |
| Rückkehr zur regulären Anzeige | 30 s | Durchgehend frische, stabile Netz- und Browserproben, dann sichtbare Prüfung des Kiosks. Der gesunde Endzustand erfordert den Ausgabenachweis. |
| Benachrichtigung | 5 min | Anhaltende Störung. Notwendige Neustarts haben ein eigenes Ereignis. |

Isolierte DNS-, Internet-, Home-Assistant-, MQTT-, Browser- und Zeitfehler lösen keinen automatischen Systemneustart aus. Die Klassifikation muss einen lokalen Fehler separat belegen. Ein physischer Stromausfall oder ein Hardware-Watchdog-Reset liegt außerhalb des softwareseitigen Neustartbudgets.

## Betriebsanforderungen

- Raspberry Pi 3B, Raspberry Pi OS Trixie und ARMv7 mit 32 Bit als Zielplattform. CPU-, RAM- und Speicherkosten auf Zielhardware gegen die Bestandsmessung bewerten.
- Überwachung, Ersatzanzeige und lokale Fehlerbehebung funktionieren ohne Cloud. Der normale Google-Photos-Pfad und die Zustellung von iPhone-Meldungen können externe Abhängigkeiten haben.
- Nach Kaltstart und Stromausfall selbstständig starten. Modulare Komponenten und Zeit- sowie Fehleradapter sollen reproduzierbare automatisierte Tests erlauben.
- WLAN-, Bildschirm- und Chromium-Konfiguration beim Übergang erhalten. Protokolle rotieren und Geheimnisse außerhalb von Git verwalten.
- Installation reproduzierbar halten. Nur ausdrücklich freigegebene, versionierte Updates durchführen und nach jedem Update einen Funktionstest mit automatischem Rollback vorsehen.

Ergänzende Prüffälle für kombinierte Fehler, Wiederanlauf und die Grenzen der Messbarkeit sind den Anforderungen im [Testplan](TEST_PLAN.md#vertiefende-abnahmetests) zugeordnet. Die zusätzlichen Zeit- und Ressourcenbudgets dienen bis zur Messung am Pi als Entwurfsziele. [Implementierungsplan](IMPLEMENTATION_PLAN.md)

Die Definition of Done gilt für die gesamte erste Produktivversion. Sie ist erreicht, wenn FA-01 bis FA-16 umgesetzt und dokumentiert sind, die Version auf dem Zielsystem reproduzierbar installierbar und rückrollbar ist und die Abnahmetests einschließlich 72 Stunden Dauerbetrieb bestanden sind.

## Präzisierungen für 1.0.0-rc2

- **FA-02/03.** Das Geräteprofil darf nach Kalibrierung bis zu 24 h offline innerhalb eines geschätzten Fehlers unter 30 s anzeigen. Beide Grenzen gelten gleichzeitig. Ein frischer Zeitanker desselben Boots übersteht einen Dienstneustart. Ohne bestätigte Quelle im aktuellen Boot bleiben Ziffern und Datum verdeckt.
- **FA-06/07/08/10.** Nach vorübergehendem Ausfall der Rücklesung muss sich die Ersatzuhr auch bei dauerhaft fehlendem Netz erholen. Zeitlich begrenzte Sichtprobe und zwei unterschiedliche korrekte Ziffernwerte sind erforderlich. Der Browser erhält einen eigenen Startverantwortlichen. Ein nativer Uhrfehler wird lokal behandelt. Gleiche Fotos belegen allein keinen Rendererdefekt.
- **FA-09/11/12.** Frische, wiederholte SDIO-Transportfehler des lokalen WLAN-Adapters zusammen mit lokaler Netzstörung können bei aktivem NetworkManager eskalieren. Fehlende Messrechte, ein historischer Kernelbefund oder ein isolierter externer Fehler reichen nicht. CPU-Temperatur, Messstatus und Fehlerklasse gehören zur Diagnose. Alle vorherigen Sperren und Budgets gelten weiter.
- **FA-13/14/15.** HA meldet selbstständig fünf Minuten ohne Statusfortschritt und die Rückkehr. Nachlieferung und Neustartmeldungen bleiben quittierbar. Der Anzeigedienst erhält ausschließlich zweckgebundene Betriebsrechte. Die [RC2-Abnahme](RELEASE_REVIEW.md) legt die offenen Zielhardwareversuche fest.
