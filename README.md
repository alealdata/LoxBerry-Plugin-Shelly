# Shelly Manager (LoxBerry-Plugin)

Bindet Shelly-Geräte **aller Generationen**, **BTHome-/BLU-Geräte** und **Zigbee-Geräte** lokal (ohne Cloud) an MQTT und Loxone an.

## Netzwerksuche und API je Generation
Die Suche prüft das Heimnetz (plus eingetragene Netze/VLANs) über `GET /shelly`. Die Antwort verrät die Generation:

| Generation | Steuerung | Status | Anmeldung |
|---|---|---|---|
| Gen1 | HTTP REST (`/relay`, `/roller`, `/light` …) | Abfrage + CoIoT-Push (UDP 5683) | Basic |
| Gen2 / 3 / 4 | RPC über HTTP | WebSocket-Push, sonst HTTP-Abfrage | Digest SHA-256 (alte und neue Firmware) |
| Gen1 Batterie (H&T, Flood, Door/Window …) | – | CoIoT, beim Aufwachen zusätzlich `/status` | Basic |
| Gen2+ Batterie (Plus H&T, H&T Gen3 …) | – | Outbound WebSocket an den Plugin-Port 8098 | – |

Alle Generationen liefern dieselben Topics (`shelly/<id>/switch/0/output`, `power` in W, `energy` in Wh …).
Geräte werden über die MAC erkannt; ändert sich die IP (DHCP), findet die automatische Suche sie wieder.

**Langzeitsuche** (1–36 h) für Batteriegeräte, die sich nur einmal am Tag melden: lauscht auf CoIoT, WebSocket und mDNS und fragt das Netz laufend ab;
läuft im Dienst weiter, auch nach einem Neustart.

## Bluetooth (BTHome / Shelly BLU)
- **Weg A – Gateway:** BTHome-Komponenten von Gen2 Pro, Gen3, Gen4 (nicht im Zigbee-Modus). Suchen, Anlernen und Sensoren
  anlegen aus der Oberfläche; BLU TRV über das BLU Gateway Gen3 (Solltemperatur, Boost, Ventil, externe Temperatur).
- **Weg B – Skript:** `loxberry-ble` auf beliebigen netzversorgten Geräten ab Gen2 (auch Plus, BLU Gateway Gen2) leitet alle
  BTHome-v2-Pakete weiter, auch von Fremdherstellern; das Plugin dekodiert selbst, auch verschlüsselt.
- Mehrere Gateways: der neueste Messwert zählt, Tastendrücke werden nur einmal gemeldet.

## Zigbee
Shelly Gen4 ist Zigbee-Router/Endgerät, **kein Koordinator** – fremde Zigbee-Sensoren lassen sich nicht direkt an einem Shelly anlernen.
- Gen4: Zigbee ein/aus, Netzbeitritt und Status aus der Oberfläche
- Zigbee2MQTT (mit eigenem Koordinator): alle oder nur Shelly-Geräte als `zb_<name>`, Befehle, Tasten, Anlernen

## Loxone
Zwei Wege, im Reiter „Loxone“ wählbar; Vorlagen und Kopierwerte richten sich danach:

| Weg | Eingänge (Werte) | Ausgänge (Befehle) |
|---|---|---|
| Direkt vom Shelly | je Shelly eine UDP-Vorlage mit allen Werten (`Sys.SetConfig rpc_udp.dst_addr`, ab Gen2) | je Shelly eine HTTP-Vorlage (`.local` oder IP) |
| MQTT | zum Kopieren: UDP-Erkennung oder Name | zum Kopieren: `publish shelly/cmd/<id>/<aktion>` |

Gen1-Werte, Zigbee und per Skript empfangene Bluetooth-Geräte gibt es über MQTT; Batteriegeräte ab Gen2 einrichten, solange sie wach sind. Ausgangsvorlagen enthalten immer die Adresse
des Shelly (BLU TRV: des Gateways), nie die des LoxBerry. Portprüfung: kein UDP-Port doppelt je Miniserver (Shellys, MQTT-Gateway, Loxone-Standardports, die Einstellungen anderer Plugins
wie im Abfallkalender – `bin/udpports.py` –, auf Wunsch auch die UDP-Eingänge einer .Loxone-Projektdatei); Tabelle „Bekannte UDP-Ports“. Später hinzugekommene Werte und
Befehle sind unter „Einzeln ergänzen“ mit „neu“ markiert und einzeln kopierbar.

Tasten als Impulse (`single_push` 1→0), Loxone-Farben (`loxcolor`) und -Beschattung (`loxposition`).
Einzelne Befehle gehen auf Wunsch auch direkt an die `.local`-Adresse des Shelly.

## Oberfläche
Übersicht · Geräte · Bluetooth & Zigbee · Loxone · Einstellungen (mit Sicherung und Protokoll). Technische Optionen (IDs, Topics, RPC, Rohdaten,
Referenz) zeigt der **Expertenmodus** in den Einstellungen (je Browser gespeichert).

Datenschutz: Das Plugin arbeitet nur im Heimnetz und sendet nichts an Dritte. Verbindungen ins Internet gibt es nur, wenn man sie einschaltet: Produktbilder (vom Browser bei shelly.cloud geladen, nicht mitgeliefert) und die Prüfung auf neue Geräte. Beides ist ab Werk aus.

## Neue Geräte und API
Einstellungen → Updates: vergleicht auf Klick oder regelmäßig (ab Werk aus) den Gerätekatalog mit shelly-api-docs.shelly.cloud. Neue Geräte, Komponenten und
API-Versionen werden angezeigt und auf Wunsch übernommen (Name, Batterieerkennung, Befehle `<komponente>/<id>/<methode>`). Für ein Release:
`python bin/catalog.py` erzeugt `bin/catalog.json` neu.

## Actions
Geräte → ⚡ Actions: Ereignisse (Taster, Schalter, Messwerte, BTHome) speichert der Shelly selbst als Webhook (Gen2+) bzw. `/settings/actions` (Gen1).
Ziele: Miniserver (`http://<user>:<pass>@<ip>/dev/sps/io/<Eingang>/<Pulse|On|Off|Wert>`), anderer Shelly, beliebiger Server.

## Friendly Names
Geräte und Kanäle lassen sich frei benennen (Geräte → Bearbeiten), Namen vom Shelly übernehmen oder in den Shelly schreiben. Mit
„Friendly Names verwenden“ (Einstellungen) stehen die Namen in Topics und MQTT-Befehlen; Befehle mit der ID funktionieren weiter.

Firmware-Hinweis und -Update, RPC-Konsole, Backups (lokal, PC/NAS/USB), Watchdog. Nur `python3-paho-mqtt` nötig.
Plugin-Ordner: `shellymgr`. Die Abonnements werden mit dem MQTT-Gateway (V1 und V2) in beide Richtungen abgeglichen (`bin/gwsync.py`).
Docker: UDP 5683 und TCP 8098 freigeben; CoIoT-Multicast braucht `network_mode: host`, sonst „Verbinden“ (Unicast).

## Quellen
- [Shelly API-Dokumentation Gen2+](https://shelly-api-docs.shelly.cloud/gen2/) (RPC, Komponenten, BTHome, Zigbee – Gen2, Gen3 und Gen4)
- [Shelly API-Dokumentation Gen1](https://shelly-api-docs.shelly.cloud/gen1/)
- [BTHome-v2-Format](https://bthome.io/format/)

## Build und Tests
```powershell
.\build.ps1
```
`python tests/test_shelly.py` – Tests gegen simulierte Gen1/Gen2+-Geräte. `python tests/ui_server.py` – Oberfläche ohne LoxBerry.
