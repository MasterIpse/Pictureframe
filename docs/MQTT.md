# MQTT-Diagnose im Labor

Pictureframe sendet die Diagnose aus einem Hintergrundarbeiter. Die Oberfläche übergibt den jeweils jüngsten Status. Broker-Verbindungsversuche, Diagnosedateien und die Ereigniswarteschlange liegen außerhalb der Zeichenschleife. Voraussetzung ist Paho MQTT ab Version 2, unter Debian etwa `python3-paho-mqtt`.

Eine eigene TOML-Datei nach [Beispiel](../config/mqtt.example.toml) erstellen und die vorhandene Offline-Anzeige mit `--mqtt /pfad/zur/mqtt.toml` starten. Ein stabiles `device_id` pro Rahmen verwenden. Das Verzeichnis der SQLite-Datei muss für den Dienstbenutzer schreibbar sein und Releasewechsel überstehen. Die Versionsdatei enthält genau eine Zeile mit der installierten Release-Version. Fehlt sie, meldet Pictureframe die Version als unbekannt. Zugangsdaten stehen in einer separat geschützten Passwortdatei. Die Beispielverbindung ohne TLS ist für einen Broker auf Loopback gedacht.

| Topic | Verwendung |
|---|---|
| `homeassistant/sensor/<id>/<merkmal>/config` | Retained Discovery mit stabilen Entitäts-IDs und gemeinsamem Gerät |
| `pictureframe/<id>/availability` | Retained Online/Offline, MQTT Last Will und reguläre Abmeldung |
| `pictureframe/<id>/state` | Aktuelle, nicht gespeicherte Momentaufnahme alle 5 s. Entitäten verfallen nach 25 s ohne neue Daten. Die Sequenz stammt aus dem Fortschritt der Anzeigesteuerung. |
| `homeassistant/status` | Bei `online` Discovery und aktuellen Zustand erneut senden |
| `pictureframe/<id>/event` | Nicht retained, QoS 1. Längere Störung oder dauerhaft gebuchter Systemneustart. |
| `pictureframe/<id>/ack` | Home Assistant quittiert die verarbeitete Ereignis-ID als Text, QoS 1, ohne Retain. |

Die Diagnose enthält WLAN, IPv4, Gateway, DNS, Internet, Home Assistant, Anzeige, Zeitgültigkeit und den Fortschritt des Netzwerk-Watchdogs. Sie erfasst CPU-Auslastung aus den Differenzen in `/proc/stat`, Systemlast, verfügbaren RAM und freien Speicher. Die RX-/TX-Fehlerzähler stammen vom konfigurierten WLAN-Interface. Ein Defekt des Treibers lässt sich aus einem Zähleranstieg allein nicht ableiten. Der Drosselungswert kommt von `vcgencmd get_throttled`, soweit der Dienst ihn lesen kann. Zähler bestätigter Störungen und die letzte Wiederherstellungsmaßnahme überstehen Prozessneustarts. Nach Brokerverbindung oder HA-Birth wartet die Online-Meldung auf einen neuen Zustand der Anzeige. [Home Assistant MQTT](https://www.home-assistant.io/integrations/mqtt/) · [MQTT-Sensoren](https://www.home-assistant.io/integrations/sensor.mqtt/)

## Benachrichtigung vorbereiten

Der Nachrichtenvertrag enthält `id` und `kind`. `prolonged_fault` enthält `causes`, `display` und `time_valid`. `reboot` enthält `reason` und steht für die dauerhaft gebuchte Entscheidung. Diese Buchung liegt vor dem Neustartaufruf. Der MQTT-Arbeiter kann sie nach ausgeschaltetem Netz oder unmittelbar ausgeführtem Neustart später übernehmen. Ein Broker-PUBACK entfernt das Ereignis nicht. Pro Gerät hält der Rahmen 64 Einträge vor, davon 16 ausschließlich für Neustartmeldungen. Ein Sensor zählt Verwerfungen bei Überlauf.

Für die spätere HA-Automation auf das Ereignis-Topic des konkreten Geräts hören. Payload und Typ prüfen, schon verarbeitete IDs aus einem persistenten Speicher erkennen und neue IDs nach dem ausgewählten `notify.mobile_app_…`-Aufruf verbuchen. Für das iPhone denselben Benachrichtigungs-Tag wie die Ereignis-ID verwenden. Danach die ID auf `ack` senden. Bereits verbuchte IDs erneut quittieren. Ein Abbruch zwischen iPhone-Aufruf und Verbuchung kann eine doppelte Zustellung verursachen. Die Broker-ACL erlaubt dem Rahmen nur Discovery und Schreibzugriff auf eigene Ausgangstopics sowie Leserechte für Birth und eigene ACKs.

Der lokale Blueprint benötigt für jedes Gerät das genaue Ereignis-Topic, die iPhone-Aktion und einen eigenen persistenten `input_text` mit Maximallänge 255. Den Helfer beim Start aus seinem letzten Zustand wiederherstellen lassen. Die Automation speichert die zuletzt verarbeitete ID jeder der beiden Ereignisklassen und prüft diesen Beleg vor dem ACK. Bleibt die MQTT-Warteschlange voll, hält das Recovery-Journal bis zu 16 noch zu übernehmende Neustartmeldungen. Danach sperrt es weitere automatische Systemneustarts. [Blueprint](../deploy/home-assistant/pictureframe-notification.yaml) · [Home-Assistant-Blueprintschema](https://www.home-assistant.io/docs/blueprint/schema/) · [Companion-Benachrichtigungen](https://companion.home-assistant.io/docs/notifications/notifications-basic/)

## Fernwartung vorbereiten

Die Diagnoseentitäten dienen als lesender Einstieg für Fernwartung. Betriebsmaßnahmen laufen über die lokalen Verwaltungsbefehle und SSH. Der MQTT-Client abonniert ausschließlich Birth und Bestätigung. Broker-ACL, Geräteberechtigungen, HA-Automation und iPhone-Zustellung sind am Labor-HA abzunehmen. [Verwaltungsbefehle](DEPLOYMENT.md)

RC2 liefert zusätzlich CPU-Temperatur, Kernel-Messstatus und die erkannte SDIO-Fehlerklasse. Der externe HA-Beobachter bewertet die Änderung der Sequenz unabhängig vom Gerät und erkennt auch vollständigen Geräteverlust. Ein persistenter Helfer hält Beginn, Alarm und Ende des Ausfallfensters. HA prüft im 10-s-Raster. Eine wieder frische Sequenz nach Alarm erzeugt eine Rückkehrmeldung. Der Ereignis-Blueprint quittiert zeitlich eindeutig überlappende Transportmeldungen ohne erneuten Push. Unklare Zeit und Neustartbuchungen werden eigenständig verarbeitet. Die Funktionen setzen ein laufendes HA und einen erreichbaren Benachrichtigungsweg voraus.
