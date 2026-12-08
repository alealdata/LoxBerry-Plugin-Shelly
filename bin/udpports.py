# -*- coding: utf-8 -*-
"""UDP ports known on this LoxBerry ("Who else sends to this Miniserver port?"), same logic as in the Abfallkalender plugin.

- Miniserver itself (7070/7071/7090/7091/7700/7777 are used by Loxone)
- LoxBerry MQTT Gateway: config/system/mqttgateway.json Main.udpport (to the Miniserver, default 11883)
  and general.json Mqtt.Udpinport (UDP-In on the LoxBerry, default 11884)
- every other plugin: keys containing "udp" and "port" in its config files (JSON, cfg/ini/conf/txt)
The Shellys themselves and the virtual UDP inputs of the Loxone project are added by shelly.py.
"""
import json
import os
import re

MINISERVER_PORTS = {7070: "Miniserver (Loxone Config)", 7071: "Miniserver (Loxone Config)", 7090: "Miniserver (Loxone-intern)",
                    7091: "Miniserver (Loxone-intern)", 7700: "Miniserver (Loxone-intern)", 7777: "Miniserver (Loxone Link/Air)"}
PLUGIN_NAMES = {"shellymgr": "Shelly Manager", "stellantis": "Stellantis Vehicles", "awtrixng": "AWTRIX Manager",
                "liveact": "Live Activities", "abfallkalender": "Abfallkalender", "mqttgateway": "MQTT Gateway"}
MAX_FILE = 512 * 1024


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def port(v):
    try:
        p = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return p if 0 < p < 65536 else None


def _scan_json(obj, path=""):
    """(key path, port) for keys containing udp+port"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kp = "%s.%s" % (path, k) if path else str(k)
            if not isinstance(v, (dict, list)) and "udp" in kp.lower() and "port" in str(k).lower():
                p = port(v)
                if p:
                    yield kp, p
            else:
                for x in _scan_json(v, kp):
                    yield x
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:500]):
            for x in _scan_json(v, "%s[%d]" % (path, i)):
                yield x


_KV = re.compile(r"^\s*([A-Za-z0-9_.\-]*udp[A-Za-z0-9_.\-]*port[A-Za-z0-9_.\-]*|[A-Za-z0-9_.\-]*port[A-Za-z0-9_.\-]*udp[A-Za-z0-9_.\-]*)\s*[=:]\s*\"?(\d{1,5})\"?\s*$", re.I | re.M)


def _scan_text(text):
    for k, v in _KV.findall(text):
        p = port(v)
        if p:
            yield k, p


def known_ports(lbhome, own_folder="shellymgr"):
    """[{"port", "ms": ip or "" (any Miniserver), "side": "miniserver"|"loxberry"|"ref" (only names the port of the MQTT gateway), "source", "what"}]"""
    out = []

    def add(p, source, what, ms="", side="miniserver"):
        p = port(p)
        if p and not any(x["port"] == p and x["source"] == source and x["what"] == what and x["ms"] == ms for x in out):
            out.append({"port": p, "ms": ms, "side": side, "source": source, "what": what})

    for p, what in MINISERVER_PORTS.items():
        add(p, "Loxone", what)
    sysdir = os.path.join(lbhome, "config", "system")
    gw = (_read_json(os.path.join(sysdir, "mqttgateway.json")) or {})
    gw = gw.get("Main") if isinstance(gw, dict) and isinstance(gw.get("Main"), dict) else {}
    gwport = port(gw.get("udpport")) or 11883
    add(gwport, "MQTT-Gateway", "UDP an den Miniserver")
    gen = _read_json(os.path.join(sysdir, "general.json")) or {}
    mq = gen.get("Mqtt") if isinstance(gen, dict) and isinstance(gen.get("Mqtt"), dict) else {}
    add(mq.get("Udpinport") or gw.get("udpinport") or 11884, "MQTT-Gateway", "UDP-Eingang am LoxBerry", side="loxberry")

    cfgroot = os.path.join(lbhome, "config", "plugins")
    try:
        folders = sorted(os.listdir(cfgroot))
    except OSError:
        folders = []
    for folder in folders:
        if folder == own_folder or folder.startswith("."):
            continue
        name = PLUGIN_NAMES.get(folder, "Plugin " + folder)
        base = os.path.join(cfgroot, folder)
        for dirpath, _dirs, files in os.walk(base):
            if dirpath.count(os.sep) - base.count(os.sep) > 2:
                continue
            for fn in files:
                path, low = os.path.join(dirpath, fn), fn.lower()
                try:
                    if os.path.getsize(path) > MAX_FILE:
                        continue
                    if low.endswith(".json"):
                        found = list(_scan_json(_read_json(path) or {}))
                    elif low.endswith((".cfg", ".ini", ".conf", ".txt")) or "." not in fn:
                        with open(path, encoding="utf-8", errors="replace") as f:
                            found = list(_scan_text(f.read()))
                    else:
                        continue
                except (OSError, ValueError):
                    continue
                for key, p in found:
                    kl = key.lower()
                    side = "loxberry" if any(w in kl for w in ("cmd", "in_port", "inport", "listen", "receive", "local")) else "miniserver"
                    what = "%s (%s)" % (key, os.path.relpath(path, base).replace(os.sep, "/"))
                    if "mqtt" in kl and p == gwport:
                        # e.g. Stellantis "mqtt_udp_port": the port of the gateway written into its Loxone template, the plugin sends nothing itself
                        side, what = "ref", what + " – Port des MQTT-Gateways, sendet nicht selbst"
                    add(p, name, what, side=side)
    return out
