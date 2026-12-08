#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shelly Manager for LoxBerry: daemon (device connections <-> MQTT) and CLI for the web UI.

Gen1            HTTP REST polling + CoIoT (push, battery devices)
Gen2/3/4        RPC over WebSocket (push) + HTTP (commands); battery devices via outbound WebSocket
BTHome / BLU    via the BTHome components of a Shelly gateway or via a small scanner script on any Gen2+ device
Zigbee          via Zigbee2MQTT (optional), Zigbee switch/steering of Gen4 devices via RPC
"""
import argparse
import copy
import json
import logging
import logging.handlers
import os
import queue
import re
import signal
import socket
import struct
import sys
import threading
import time
import urllib.parse

try:
    import fcntl
except ImportError:  # pragma: no cover - only on non-Linux test systems
    fcntl = None

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover
    mqtt = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup as BK  # noqa: E402
import bthome as BT  # noqa: E402
import actions as ACT  # noqa: E402
import catalog as CAT  # noqa: E402
import commands as CM  # noqa: E402
import gwsync as GW  # noqa: E402
import mqttcfg as MC  # noqa: E402
import udpports as UP  # noqa: E402
import verify as VF  # noqa: E402
import gen1 as G1  # noqa: E402
import gen2 as G2  # noqa: E402
import net  # noqa: E402
import scan as SC  # noqa: E402

BINDIR = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.basename(BINDIR)
LBHOME = os.environ.get("LBHOMEDIR") or os.path.abspath(os.path.join(BINDIR, "..", "..", ".."))
CONFIGDIR = os.path.join(LBHOME, "config", "plugins", FOLDER)
DATADIR = os.path.join(LBHOME, "data", "plugins", FOLDER)
LOGDIR = os.path.join(LBHOME, "log", "plugins", FOLDER)
CFG_FILE = os.path.join(CONFIGDIR, "shelly.json")
STATE_FILE = os.path.join(LOGDIR, "state.json")
SCAN_FILE = os.path.join(LOGDIR, "scan.json")
QUEUE_DIR = os.path.join(LOGDIR, "queue")          # RAM disk on LoxBerry (commands from api.php)
IPMAP_FILE = os.path.join(DATADIR, "ipmap.json")
LOG_FILE = os.path.join(LOGDIR, "shellymgr.log")
HEARTBEAT = os.path.join(LOGDIR, "heartbeat")
GENERAL_JSON = os.path.join(LBHOME, "config", "system", "general.json")

LOG = logging.getLogger("shellymgr")
DEVNAMES_FILE = os.path.join(DATADIR, "dev_names.json")        # last name seen in each device
G2.DATADIR = DATADIR
CATALOG_NEW = os.path.join(DATADIR, "catalog_new.json")        # result of the last check

DEFAULTS = {
    "topic": "shelly", "poll_gen1_s": 10, "poll_gen2_s": 60, "api_key": "",
    "api_enabled": False,       # api.php only when switched on
    "catalog_days": 0, "catalog_auto": False,      # look for new devices / API versions of the manufacturer (off: only when asked)
    "loglevel": "INFO", "default_password": "",
    "scan_networks": "", "autoscan_h": 24, "coiot": True, "ws_port": 8098, "allow_rpc": False,
    "mqtt_host": "", "mqtt_port": 0, "mqtt_user": "", "mqtt_pass": "",
    "z2m_enabled": False, "z2m_base": "zigbee2mqtt", "z2m_filter": "all",
    "friendly_names": False,        # topics/UDP/inputs use the friendly name instead of the fixed id
    "mq_subs": {},              # what the gateway subscribes to: {mode: all|pick, src: plugin|shelly, sel: {src: {device: {value: topic}}}}
    "style": "", "mq_base": "shellies",            # look of the UI; common topic of the MQTT clients inside the Shellys
    "loxone_inputs": {}, "lox_user": "", "lox_pass": "",      # names of the virtual inputs and login for Actions to the Miniserver
    "meta": {},                 # room, category, own names per device (key: s_<mac>, b_<address>, z_<ieee>)
    "loxone_ports": {},         # {Miniserver ip: {port: [names of the virtual UDP inputs]}}, read from a project file by the UI
    "udp_ms": "1",              # Miniserver the Shellys send to: number in LoxBerry or address
    "devices": [], "ble": [],
    "backup_target": "", "backup_target_kind": "config", "backup_target_keep": 30,
}
DEVICE_DEFAULTS = {"id": "", "name": "", "ip": "", "mac": "", "gen": 0, "model": "", "app": "", "product": "",
                   "host": "", "channels": {}, "password": "", "user": "admin", "sleepy": False, "enabled": True}
BLE_DEFAULTS = {"addr": "", "id": "", "name": "", "key": "", "enabled": True}
SLEEPY_TIMEOUT = 26 * 3600
BLE_TIMEOUT = 26 * 3600
PULSE_S = 0.5
OTA_ACTIVE = ("running", "restart", "step")
LONGSCAN_MAX_H = 36
LONGSCAN_FILE = os.path.join(DATADIR, "longscan.json")


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_text_atomic(path, text):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def write_json_atomic(path, data):
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=1, default=str))


def slug(s):
    s = str(s or "").strip().lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9_-]+", "_", s).strip("_")[:40]


def wire(payload):
    if payload is None:
        return ""
    if isinstance(payload, bool):
        return "1" if payload else "0"
    if isinstance(payload, float):
        return ("%.4f" % payload).rstrip("0").rstrip(".") if payload == payload else ""
    if isinstance(payload, (dict, list, int)):
        return json.dumps(payload, ensure_ascii=False)
    return str(payload)


def norm_mac(m):
    return re.sub(r"[^0-9A-F]", "", str(m or "").upper())


# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------
def load_config():
    cfg = read_json(CFG_FILE, {}) or {}
    out = copy.deepcopy(DEFAULTS)
    out.update({k: v for k, v in cfg.items() if k in DEFAULTS})
    devs, seen = [], set()
    for d in cfg.get("devices") or []:
        if not isinstance(d, dict):
            continue
        dd = dict(DEVICE_DEFAULTS)
        dd.update({k: v for k, v in d.items() if k in DEVICE_DEFAULTS})
        dd["id"] = slug(dd["id"] or dd["name"] or dd["mac"])
        if not dd["id"] or dd["id"] in seen or dd["id"] in ("all", "cmd", "plugin"):
            continue
        seen.add(dd["id"])
        dd["name"] = dd["name"] or dd["id"]
        dd["mac"] = norm_mac(dd["mac"])
        ch = dd["channels"] if isinstance(dd["channels"], dict) else {}        # PHP writes an empty list
        dd["channels"] = {str(k): str(v).strip()[:60] for k, v in ch.items() if re.fullmatch(r"[a-z0-9]+/\d+", str(k)) and str(v).strip()}
        dd["ip"] = str(dd["ip"]).strip()
        dd["password"] = dd["password"] or out["default_password"]
        try:
            dd["gen"] = int(dd["gen"] or 0)
        except (TypeError, ValueError):
            dd["gen"] = 0
        devs.append(dd)
    out["devices"] = devs
    ble, seen = [], set()
    for b in cfg.get("ble") or []:
        if not isinstance(b, dict):
            continue
        bb = dict(BLE_DEFAULTS)
        bb.update({k: v for k, v in b.items() if k in BLE_DEFAULTS})
        bb["addr"] = BT.norm_addr(bb["addr"])
        bb["key"] = BT.norm_addr(bb["key"])
        if len(bb["key"]) != 32:
            bb["key"] = ""
        if len(bb["addr"]) != 12 or bb["addr"] in seen:
            continue
        seen.add(bb["addr"])
        ble.append(bb)
    out["ble"] = ble
    out["topic"] = str(out["topic"] or "shelly").strip().strip("/") or "shelly"
    out["z2m_base"] = str(out["z2m_base"] or "zigbee2mqtt").strip().strip("/") or "zigbee2mqtt"
    return out


def friendly_ids(cfg):
    """{device id: name part in topics, UDP and Loxone inputs}: the id or - if switched on - the friendly name"""
    out, used = {}, set()
    for d in cfg["devices"]:
        t = slug(d["name"]) if cfg.get("friendly_names") else d["id"]
        if not t or t in ("all", "cmd", "plugin", "zigbee") or t.startswith(("ble_", "zb_")):
            t = d["id"]
        base, n = t, 2
        while t in used:
            t = "%s_%d" % (base[:36], n)
            n += 1
        used.add(t)
        out[d["id"]] = t
    return out


def apply_ipmap(devices):
    """Addresses found by a later scan (DHCP) replace the configured one until that is edited."""
    m = read_json(IPMAP_FILE, {}) or {}
    for d in devices:
        e = m.get(d["mac"]) if d["mac"] else None
        if isinstance(e, dict) and e.get("cfg") == d["ip"] and e.get("ip"):
            d["cfg_ip"], d["ip"] = d["ip"], e["ip"]
        else:
            d["cfg_ip"] = d["ip"]
    return devices


def mqtt_details(cfg=None):
    cfg = cfg or {}
    if cfg.get("mqtt_host"):
        return {"host": cfg["mqtt_host"], "port": int(cfg.get("mqtt_port") or 1883),
                "user": cfg.get("mqtt_user") or None, "password": cfg.get("mqtt_pass") or None}
    try:
        sys.path.insert(0, os.path.join(LBHOME, "libs", "pythonlib"))
        from loxberry import io as lbio  # type: ignore  # LoxBerry >= 4.0.1
        d = lbio.mqtt_connectiondetails()
        if d and d.get("brokerhost"):
            return {"host": d.get("brokerhost"), "port": int(d.get("brokerport") or 1883),
                    "user": d.get("brokeruser") or None, "password": d.get("brokerpass") or None}
    except Exception:  # noqa: BLE001
        pass
    g = read_json(GENERAL_JSON, {}) or {}
    m = g.get("Mqtt") or {}
    return {"host": m.get("Brokerhost") or "localhost", "port": int(m.get("Brokerport") or 1883),
            "user": m.get("Brokeruser") or None, "password": m.get("Brokerpass") or None}


def miniservers():
    """{"1": {"name", "ip"}} from LoxBerry's general.json"""
    out = {}
    for num, ms in ((read_json(GENERAL_JSON, {}) or {}).get("Miniserver") or {}).items():
        if isinstance(ms, dict):
            low = {k.lower(): v for k, v in ms.items()}
            out[str(num)] = {"name": low.get("name") or "Miniserver %s" % num, "ip": str(low.get("ipaddress") or low.get("ip") or "").strip()}
    return out


def resolve_miniserver(value):
    """'1' -> address of LoxBerry Miniserver 1, otherwise the value itself; '' when it cannot be resolved"""
    value = str(value or "").strip()
    ms = miniservers()
    host = ms[value]["ip"] if value in ms else value
    if host.count(":") == 1:
        host = host.split(":")[0]
    if not host or host.isdigit():
        return ""
    try:
        return socket.gethostbyname(host)
    except (OSError, UnicodeError):
        return ""


def new_mqtt_client(client_id):
    if mqtt is None:
        raise RuntimeError("python3-paho-mqtt fehlt")
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    except AttributeError:          # paho-mqtt < 2.0
        return mqtt.Client(client_id=client_id)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------
def execute(dev, action, payload, values=None):
    """Run a command on a Shelly with the API of its generation. Returns the device's answer."""
    if not dev.get("ip"):
        raise ValueError("Keine IP-Adresse bekannt")
    if action.startswith("rpc/"):
        if dev["gen"] < 2:
            raise ValueError("RPC gibt es erst ab Gen2")
        params = None
        if isinstance(payload, dict):
            params = payload
        elif str(payload or "").strip():
            params = json.loads(payload)
        return G2.rpc(dev, action[4:], params, timeout=15)
    if dev["gen"] >= 2:
        g = CAT.generic(CAT.load(DATADIR), action, payload, CM.KINDS)          # components learned by an update
        if g:
            return G2.rpc(dev, g[0], g[1])
    kind, ch, value, timer = CM.parse(action, payload, values)
    if dev["gen"] >= 2:
        method, params = G2.request_for(kind, ch, value, timer)
        return G2.rpc(dev, method, params)
    return G1.get(dev, G1.request_for(kind, ch, value, dev.get("model"), timer))


def catalog_status():
    r = read_json(CATALOG_NEW, {}) or {}
    cat = CAT.load(DATADIR)
    return {"api": cat["api"], "devices": len(cat["devices"]), "components": len(cat["components"]), "added": cat["added"],
            "checked": r.get("checked") or 0, "tried": r.get("tried") or 0, "error": r.get("error") or "", "new": CAT.valid(r.get("new"))}


def catalog_check():
    """compare with the pages of the manufacturer; nothing is changed"""
    old = read_json(CATALOG_NEW, {}) or {}
    now = int(time.time())
    try:
        new = CAT.check(CAT.load(DATADIR))
    except CAT.CatalogError as e:
        write_json_atomic(CATALOG_NEW, dict(old, tried=now, error=str(e)))
        raise ValueError(str(e))
    write_json_atomic(CATALOG_NEW, {"checked": now, "tried": now, "error": "", "new": new})
    return new


def catalog_apply():
    new = CAT.valid((read_json(CATALOG_NEW, {}) or {}).get("new"))
    if CAT.is_empty(new):
        raise ValueError("Es gibt nichts Neues zu übernehmen")
    CAT.apply(DATADIR, new, write_json_atomic)
    r = read_json(CATALOG_NEW, {}) or {}
    write_json_atomic(CATALOG_NEW, dict(r, new={}))
    return new


def device_snapshot(dev):
    """Complete configuration of a device (full backup)"""
    dd = dict(DEVICE_DEFAULTS)
    dd.update(dev)
    cfg = load_config()
    dd["password"] = dd["password"] or cfg["default_password"]
    dd = apply_ipmap([dd])[0]
    if dd["sleepy"] or not dd["ip"]:
        return None
    s = G2.rpc(dd, "Shelly.GetConfig") if int(dd["gen"] or 0) >= 2 else G1.get(dd, "/settings")
    return {"taken": int(time.time()), "gen": dd["gen"], "model": dd["model"], "settings": s}


# --------------------------------------------------------------------------
# device connections
# --------------------------------------------------------------------------
class Worker(threading.Thread):
    def __init__(self, daemon, dev):
        super().__init__(name="dev-" + dev["id"], daemon=True)
        self.d, self.dev = daemon, dev
        self.stop_flag = threading.Event()
        self.wake = threading.Event()
        self.ws = None
        self.verified = False
        self.fails = 0
        self.info_at = 0

    def stop(self):
        self.stop_flag.set()
        self.wake.set()
        if self.ws:
            self.ws.close()

    def stopped(self):
        return self.stop_flag.is_set() or self.d.stopping

    def pause(self, s):
        self.wake.wait(s)
        self.wake.clear()

    def run(self):
        while not self.stopped():
            try:
                if not self.verify():
                    continue
                if self.dev["gen"] >= 2:
                    self.run_gen2()
                else:
                    self.run_gen1()
            except net.AuthError as e:
                if self.stopped():
                    break
                self.d.device_error(self.dev, str(e))
                self.pause(60)                       # never hammer a device with wrong credentials
            except net.NetError as e:
                if self.stopped():
                    break
                self.lost(str(e))
            except Exception as e:  # noqa: BLE001
                if self.stopped():
                    break
                LOG.exception("%s: %s", self.dev["name"], e)
                self.pause(30)

    def refresh_info(self, every=600):
        """firmware version etc.; more often during an update"""
        o = self.d.dstate(self.dev["id"]).get("ota") or {}
        now = time.time()
        if now - self.info_at < (10 if o.get("state") in OTA_ACTIVE else every):
            return
        self.info_at = now
        info = SC.probe(self.dev["ip"], 3) if self.dev["ip"] else None
        if info and (not self.dev["mac"] or info["mac"] == self.dev["mac"]):
            self.d.device_info(self.dev, info)

    def lost(self, text):
        self.fails += 1
        if (self.d.dstate(self.dev["id"]).get("ota") or {}).get("state") == "running":
            self.d.ota(self.dev, "restart")          # the connection breaks when the device restarts
        if self.fails >= 3:
            self.verified = False
            self.d.device_error(self.dev, text, offline=True)
        else:
            self.d.device_error(self.dev, text)
        self.pause(min(60, 3 * self.fails))

    def verify(self):
        """The address must still belong to this device (DHCP)"""
        if self.verified:
            return True
        info = SC.probe(self.dev["ip"], 3) if self.dev["ip"] else None
        if not info:
            self.lost("nicht erreichbar")
            return False
        if self.dev["mac"] and info["mac"] != self.dev["mac"]:
            self.fails = max(self.fails, 2)
            self.lost("Unter %s antwortet ein anderes Gerät (%s)" % (self.dev["ip"], info["mac"]))
            return False
        self.dev["gen"], self.dev["model"], self.dev["app"] = info["gen"], info["model"], info["app"]
        self.d.device_info(self.dev, info)
        self.d.read_names(self.dev)
        self.d.push_name(self.dev)
        self.verified = True
        return True

    # ---- generation 1
    def run_gen1(self):
        while not self.stopped():
            st = G1.status(self.dev)
            self.fails = 0
            self.d.gen1_status(self.dev, st)
            self.d.names_due(self.dev)
            self.refresh_info()
            every = max(2, int(self.d.cfg["poll_gen1_s"] or 10))
            if time.time() - self.d.coiot_seen.get(self.dev["id"], 0) < 60:
                every = max(every, 60)              # CoIoT arrives: every change wakes this loop anyway
            self.pause(every)

    # ---- generation 2+
    def run_gen2(self):
        st = G2.rpc(self.dev, "Shelly.GetStatus")
        self.fails = 0
        self.d.gen2_status(self.dev, st, full=True)
        self.refresh_info(0)                         # (re)connected: maybe with a new firmware
        self.d.refresh_components(self.dev)
        try:
            self.ws = net.WebSocket.connect(self.dev["ip"])
        except net.NetError as e:
            LOG.info("%s: WebSocket nicht möglich (%s) - Abfrage per HTTP", self.dev["name"], e)
            self.d.set_link(self.dev, "HTTP")
            self.pause(15)
            return
        try:
            self.ws_loop()
        finally:
            ws, self.ws = self.ws, None
            ws.close()

    def ws_loop(self):
        src = "loxberry-%d" % os.getpid()
        frame = {"id": 1, "src": src, "method": "Shelly.GetDeviceInfo"}
        # GetDeviceInfo needs no login, GetStatus does - notifications start after an authorised frame
        frame["method"] = "Sys.GetStatus"
        self.ws.send(json.dumps(frame))
        last_rx = last_poll = last_comp = time.time()
        authed = False
        self.d.set_link(self.dev, "WebSocket")
        while not self.stopped():
            msg = self.ws.recv(10)
            now = time.time()
            if msg is not None:
                last_rx = now
            elif now - last_rx > 45:
                raise net.NetError("WebSocket antwortet nicht")
            else:
                self.ws.ping()
            if msg:
                try:
                    m = json.loads(msg)
                except ValueError:
                    continue
                err = m.get("error")
                if isinstance(err, dict) and err.get("code") == 401:
                    if authed or not self.dev["password"]:
                        raise net.AuthError("Benutzer/Passwort falsch" if authed else "Passwort erforderlich")
                    authed = True
                    frame["id"] = 2
                    frame["auth"] = G2.ws_auth(err.get("message"), self.dev["password"])
                    self.ws.send(json.dumps(frame))
                elif m.get("method"):
                    self.d.gen2_notify(self.dev, m, "comp")
            if self.wake.is_set():
                self.wake.clear()
                last_poll = 0
            if now - last_poll > max(10, int(self.d.cfg["poll_gen2_s"] or 60)):
                last_poll = now
                self.d.gen2_status(self.dev, G2.rpc(self.dev, "Shelly.GetStatus"), full=True)
            self.d.names_due(self.dev)
            self.refresh_info()
            if now - last_comp > 600 or self.d.comp_dirty.pop(self.dev["id"], None):
                last_comp = now
                self.d.refresh_components(self.dev)


class Daemon:
    def __init__(self):
        self.gw_seen, self.gw_at, self.gw_retry, self.gw_error, self.started, self.gw_sig = None, 0, 0, "", time.time(), None
        self.cfg = load_config()
        apply_ipmap(self.cfg["devices"])
        self.tids = friendly_ids(self.cfg)
        self.cfg_mtime = self._mtime()
        self.lock = threading.RLock()
        self.client, self.connected, self.broker = None, False, {"host": "", "port": 0}
        self.subs, self.pub_cache = set(), {}
        self.stopping, self.state_dirty = False, True
        self.devstate, self.raw, self.gen1_cnt = {}, {}, {}
        self.workers, self.cmdq = {}, {}
        self.discovered = {}
        self.ble, self.comp_map, self.comp_dirty = {}, {}, {}
        self.zigbee, self.z2m_info = {}, {}
        self.coiot_last, self.coiot_seen = {}, {}
        self.long = read_json(LONGSCAN_FILE, {}) or {}          # survives a restart of the LoxBerry
        if not isinstance(self.long, dict) or not isinstance(self.long.get("until"), (int, float)):
            self.long = {}
        for r in self.long.get("found") or []:
            if isinstance(r, dict) and r.get("mac"):
                self.discovered[r["mac"]] = r
        self.long_saved = len(self.discovered)
        self.long_skip, self.long_probing = {}, set()
        self.poke_busy, self.name_busy, self.names_at = set(), set(), {}
        self.last_scan = time.time()
        self.scan_thread = self.backup_thread = self.catalog_thread = None
        self.catalog_at = time.time() + 600
        self.catalog_info = catalog_status()
        self.backup_check_at = time.time() + 120
        self.ws_conns = 0
        self.ws_error = self.coiot_error = ""
        old = read_json(STATE_FILE, {}) or {}
        ids = {d["id"]: d for d in self.cfg["devices"]}
        for k, v in (old.get("devices") or {}).items():       # battery devices keep their last values
            if k in ids and ids[k]["sleepy"] and isinstance(v, dict):
                self.devstate[k] = v
        for k, v in (old.get("ble") or {}).items():
            if isinstance(v, dict):
                v["last_event_src"] = None
                self.ble[k] = v

    @staticmethod
    def _mtime():
        try:
            return os.path.getmtime(CFG_FILE)
        except OSError:
            return 0

    def devices(self):
        return [d for d in self.cfg["devices"] if d["enabled"]]

    def named(self, topic):
        """<device id>/... -> <friendly name>/..."""
        dev_id, sep, rest = topic.partition("/")
        return self.tids.get(dev_id, dev_id) + sep + rest

    def find_devices(self, ref):
        ref = str(ref)
        by_name = [d for d in self.devices() if self.tids.get(d["id"]) == slug(ref)]
        if by_name:
            return by_name
        if ref.lower() in ("all", "*"):
            return self.devices()
        r = slug(ref)
        return [d for d in self.devices() if d["id"] == r or (d["mac"] and d["mac"] == norm_mac(ref))]

    def by_mac(self, mac):
        for d in self.devices():
            if d["mac"] and (d["mac"] == mac or (len(mac) == 6 and d["mac"].endswith(mac))):
                return d
        return None

    def dstate(self, dev_id):
        return self.devstate.setdefault(dev_id, {"online": False, "values": {}})

    def set_link(self, dev, text):
        with self.lock:                     # the state file is written from another thread
            self.dstate(dev["id"])["link"] = text

    # ---- publishing -----------------------------------------------------------
    def publish(self, topic, value, retain=True, force=False):
        if not (self.client and self.connected):
            return
        payload = wire(value)
        full = "%s/%s" % (self.cfg["topic"], self.named(topic))
        if retain and not force and self.pub_cache.get(full) == payload:
            return
        if retain:
            self.pub_cache[full] = payload
        self.client.publish(full, payload, qos=0, retain=retain)

    def pulse(self, topic):
        self.publish(topic, 1, retain=False)
        t = threading.Timer(PULSE_S, self.publish, (topic, 0), {"retain": False})
        t.daemon = True
        t.start()

    def set_online(self, dev, online):
        st = self.dstate(dev["id"])
        if bool(st.get("online")) != bool(online):
            (LOG.info if online else LOG.warning)("%s ist %s", dev["name"], "online" if online else "offline")
        st["online"] = bool(online)
        if online:
            st["last_error"] = ""
        self.publish(dev["id"] + "/online", bool(online))
        self.state_dirty = True

    def device_error(self, dev, text, offline=False):
        with self.lock:
            st = self.dstate(dev["id"])
            if st.get("last_error") != text:
                LOG.info("%s: %s", dev["name"], text)
            st["last_error"] = text
            if offline:
                st.setdefault("offline_since", time.time())
                self.set_online(dev, False)
            self.state_dirty = True

    # ---- firmware updates: {"state": running|restart|step|done|error, "pct", "to", "since", "ts", "from", "text"} in the device state
    def ota(self, dev, state, pct=None, text="", to=""):
        with self.lock:
            st, now = self.dstate(dev["id"]), time.time()
            o = st.get("ota") or {}
            if o.get("state") not in OTA_ACTIVE:
                if state in ("restart", "done", "step"):    # nothing was running
                    return
                o = {"since": now, "from": st.get("fw") or "", "to": st.get("update_version") or "", "pct": None}
            if state != o.get("state"):
                LOG.info("%s: Firmware-Update %s %s", dev["name"], {"running": "läuft", "restart": "geladen, Neustart", "step": "Zwischenschritt", "done": "fertig", "error": "fehlgeschlagen"}[state], text)
            o.update({"state": state, "ts": now, "text": text})
            if to:                                      # chosen version ("-": own address, version unknown)
                o["to"] = "" if to == "-" else str(to)
            if state == "step":
                o["pct"] = None
            if isinstance(pct, (int, float)) and not isinstance(pct, bool):
                o["pct"] = int(CM.clamp(pct, 0, 100))
            st["ota"] = o
            self.state_dirty = True

    def ota_tick(self):
        now = time.time()
        for dev in self.devices():
            o = self.dstate(dev["id"]).get("ota")
            if not o:
                continue
            if o["state"] == "step" and now - o["ts"] > 300:             # the device does not go on by itself
                self.ota(dev, "done", text="%s, weiteres Update auf %s verfügbar" % (o["text"], o.get("to")))
            elif o["state"] in ("running", "restart") and now - o["ts"] > 900:
                self.ota(dev, "error", text="keine Rückmeldung seit 15 Minuten")
            elif o["state"] in ("done", "error") and now - o["ts"] > (600 if o["state"] == "done" else 3600):
                self.dstate(dev["id"]).pop("ota")
                self.state_dirty = True

    def set_host(self, dev, host):
        """mDNS name of the device (without .local): independent of its IP address"""
        host = str(host or "").strip().lower()
        if re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", host):
            self.dstate(dev["id"])["host"] = host

    def push_name(self, dev):
        """a device has come back: write a friendly name that could not be written before"""
        if not (read_json(PENDING_FILE, {}) or {}).get(dev["id"]) or dev["id"] in self.name_busy:
            return
        self.name_busy.add(dev["id"])

        def run():
            try:
                write_device_name(dev, wanted_name(load_config(), dev))
                set_pending(dev["id"], False)
                LOG.info("%s: Name im Gerät eingetragen", dev["name"])
                self.read_names(dev)
            except (net.NetError, ValueError, AttributeError) as e:
                LOG.debug("%s: Name: %s", dev["id"], e)
            finally:
                self.name_busy.discard(dev["id"])
        threading.Thread(target=run, name="name", daemon=True).start()

    def read_names(self, dev):
        """Names stored in the device itself (suggestions for the friendly names)"""
        try:
            s = G2.rpc(dev, "Shelly.GetConfig") if dev["gen"] >= 2 else G1.get(dev, "/settings")
            name, ch = (G2 if dev["gen"] >= 2 else G1).names(s)
        except (net.NetError, AttributeError, TypeError) as e:
            LOG.debug("%s: Namen: %s", dev["id"], e)
            return
        with self.lock:
            st = self.dstate(dev["id"])
            st["dev_name"], st["dev_channels"] = name, ch
            if dev["gen"] < 2:
                self.set_host(dev, (s.get("device") or {}).get("hostname"))
            self.names_at[dev["id"]] = time.time()
            try:
                self.sync_name(dev, name)
            except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
                LOG.warning("%s: Name übernehmen: %s", dev["id"], e)

    def sync_name(self, dev, name):
        """Device name entered in the Shelly -> name in the plugin"""
        name, key = str(name or "").strip()[:60], dev["mac"] or dev["id"]
        seen = read_json(DEVNAMES_FILE, {}) or {}
        last = seen.get(key)
        if last == name:
            return
        if (read_json(PENDING_FILE, {}) or {}).get(dev["id"]):
            return                                      # a name of the plugin is still to be written into the device
        cfg = read_json(CFG_FILE, None)
        entry = next((d for d in cfg.get("devices") or [] if isinstance(d, dict) and norm_mac(d.get("mac")) == dev["mac"] and slug(d.get("id")) == dev["id"]), None) if isinstance(cfg, dict) else None
        if entry is not None and name and entry.get("name") != name:
            metas = cfg.get("meta") if isinstance(cfg.get("meta"), dict) else {}
            m = dict(metas.get("s_" + key) or {})
            friendly = bool(m.get("alias")) and not m.get("orig")
            if last is None and friendly:
                return                                  # own name set here, but not in the device yet
            if last is None and cfg.get("friendly_names"):
                seen[key] = name                        # names are part of the MQTT topics: never change them by an update of the plugin
                write_json_atomic(DEVNAMES_FILE, seen)
                return
            if friendly:
                m["alias"] = name                       # changed in the Shelly: the new friendly name
            else:
                old = entry.get("name")
                if last is None and old and old != m.get("alias"):
                    m.setdefault("alias", old)          # the way back (check box "Originalname")
                m.update(orig=True, oname=name)
                if not m.get("alias"):
                    m.pop("orig")
            entry["name"] = name
            metas["s_" + key] = m
            cfg["meta"] = metas
            write_json_atomic(CFG_FILE, cfg)
            LOG.info("%s: Name aus dem Gerät übernommen: %s", dev["id"], name)
        seen[key] = name
        write_json_atomic(DEVNAMES_FILE, seen)

    def names_due(self, dev, every=600):
        if time.time() - self.names_at.get(dev["id"], 0) < every:
            return
        self.names_at[dev["id"]] = time.time()
        threading.Thread(target=self.read_names, args=(dev,), name="names", daemon=True).start()

    def device_info(self, dev, info):
        with self.lock:
            st = self.dstate(dev["id"])
            if info["gen"] >= 2:
                self.set_host(dev, info["host"])
            o = st.get("ota") or {}
            if o.get("state") in OTA_ACTIVE and o.get("from") and info["fw"] and info["fw"] != o["from"]:
                if o.get("to") and info["fw"] != o["to"] and not o["to"].startswith(info["fw"] + "-"):            # updates over several versions
                    o["from"] = info["fw"]
                    self.ota(dev, "step", None, info["fw"])
                else:
                    self.ota(dev, "done", 100, info["fw"])
            st.update({"gen": info["gen"], "product": info["product"], "fw": info["fw"], "ip": dev["ip"], "model": info["model"],
                       "app": info["app"], "mac": info["mac"]})
            self.publish(dev["id"] + "/version", info["fw"])
            self.publish(dev["id"] + "/ip", dev["ip"])

    def values(self, dev, flat):
        st = self.dstate(dev["id"])
        st["ts"] = time.time()
        st.pop("offline_since", None)
        if not st.get("online"):
            self.set_online(dev, True)
        st["last_error"] = ""
        vals = st.setdefault("values", {})
        for k, v in flat.items():
            vals[k] = v
            if k != "sys/uptime":
                self.publish("%s/%s" % (dev["id"], k), v)
        self.state_dirty = True

    def input_event(self, dev, ch, event):
        with self.lock:
            st = self.dstate(dev["id"])
            st["last_event"] = {"input": ch, "event": event, "ts": time.time()}
            LOG.debug("%s input %s: %s", dev["id"], ch, event)
            self.publish("%s/input/%s/event" % (dev["id"], ch), event, retain=False)
            if not event.startswith("btn_"):
                self.pulse("%s/input/%s/%s" % (dev["id"], ch, event))
            self.state_dirty = True

    # ---- generation 1 -----------------------------------------------------------
    def gen1_status(self, dev, st):
        with self.lock:
            self.raw[dev["id"]] = st
            flat = G1.flatten(st, dev["model"])
            self.values(dev, flat)
            up = st.get("update") or {}
            if up.get("new_version") and up.get("has_update"):
                m = re.search(r"v?(\d+\.\d+\.\d+)", up["new_version"])
                self.dstate(dev["id"])["update_version"] = m.group(1) if m else up["new_version"]
            else:
                self.dstate(dev["id"])["update_version"] = ""
            if up.get("status") == "updating":
                self.ota(dev, "running")
            else:
                o = self.dstate(dev["id"]).get("ota") or {}
                if o.get("state") in OTA_ACTIVE and time.time() - o["since"] > 20 and up.get("status") == "idle" and not up.get("has_update"):
                    self.ota(dev, "done", 100)
            cnt = G1.input_events(st)
            self.dstate(dev["id"])["inputs"] = sorted(cnt)
            old = self.gen1_cnt.get(dev["id"])
            self.gen1_cnt[dev["id"]] = cnt
        for ch, (n, ev) in cnt.items():
            if ev and old is not None and ch in old and n != old[ch][0]:
                self.input_event(dev, ch, ev)
            elif ev and old is None and dev["sleepy"] and n > 0:      # button woke the device up
                self.input_event(dev, ch, ev)

    def coiot_packet(self, data, ip):
        p = G1.parse_coiot(data)
        if not p:
            return
        with self.lock:
            dev = self.by_mac(p["mac"])
            if not dev:
                if p["mac"] and p["mac"] not in self.discovered:
                    LOG.info("Unbekanntes Gen1-Gerät %s meldet sich von %s", p["model"], ip)
                if len(self.discovered) < 200 or p["mac"] in self.discovered:
                    self.discovered[p["mac"]] = {
                        "gen": 1, "mac": p["mac"], "ip": ip, "model": p["model"], "app": p["model"],
                        "product": G1.MODELS.get(p["model"], p["model"]), "host": "", "name": "", "fw": "", "auth": False,
                        "sleepy": G1.is_sleepy(p["model"]), "seen": time.time(), "via": "CoIoT"}
                return
            self.coiot_seen[dev["id"]] = time.time()
            last = self.coiot_last.get(dev["id"])
            if last == p["values"]:
                return
            self.coiot_last[dev["id"]] = p["values"]
            if not dev["sleepy"]:
                w = self.workers.get(dev["id"])
                if w:
                    w.wake.set()                        # change -> read /status immediately
                return
            if dev["ip"] != ip:
                self.remember_ip(dev, ip)
            self.values(dev, G1.coiot_flat(p["values"]))
        self.poke(dev)

    def poke(self, dev):
        """A battery device is awake right now: read its complete status in the background."""
        with self.lock:
            if dev["id"] in self.poke_busy:
                return
            self.poke_busy.add(dev["id"])

        def run():
            try:
                for _ in range(3):
                    try:
                        self.gen1_status(dev, G1.status(dev))
                        break
                    except net.AuthError as e:
                        self.device_error(dev, str(e))
                        break
                    except net.NetError:
                        time.sleep(0.7)
                info = SC.probe(dev["ip"], 2)
                if info and info["mac"] == dev["mac"]:
                    self.push_name(dev)
                    self.device_info(dev, info)
                    self.read_names(dev)
            finally:
                self.poke_busy.discard(dev["id"])
        threading.Thread(target=run, daemon=True).start()

    def coiot_loop(self):
        while not self.stopping:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if hasattr(socket, "SO_REUSEPORT"):
                    try:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                    except OSError:
                        pass
                s.bind(("", G1.COIOT_PORT))
                try:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                 struct.pack("4sl", socket.inet_aton(G1.COIOT_GROUP), socket.INADDR_ANY))
                except OSError as e:
                    LOG.warning("CoIoT-Multicast nicht möglich (%s) - Unicast funktioniert weiterhin", e)
                s.settimeout(2)
                self.coiot_error = ""
                LOG.info("CoIoT lauscht auf UDP %d", G1.COIOT_PORT)
            except OSError as e:
                self.coiot_error = str(e)
                LOG.warning("CoIoT: Port %d nicht verfügbar: %s", G1.COIOT_PORT, e)
                time.sleep(60)
                continue
            while not self.stopping:
                try:
                    data, addr = s.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not self.cfg["coiot"]:
                    continue
                try:
                    self.coiot_packet(data, addr[0])
                except Exception as e:  # noqa: BLE001
                    LOG.debug("CoIoT-Paket von %s: %s", addr[0], e)
            s.close()

    # ---- generation 2+ ----------------------------------------------------------
    def gen2_status(self, dev, st, full=False):
        if not isinstance(st, dict):
            return
        with self.lock:
            if full:
                self.raw[dev["id"]] = copy.deepcopy(st)
                part = st
            else:
                G2.merge(self.raw.setdefault(dev["id"], {}), st)
                part = {k: self.raw[dev["id"]][k] for k in st}
            self.values(dev, G2.flatten(part))
            state = self.dstate(dev["id"])
            if "available_updates" in (part.get("sys") or {}):
                state["update_version"] = ((part["sys"]["available_updates"] or {}).get("stable") or {}).get("version") or ""
            if full and dev["sleepy"] and state.get("host"):
                remember_rows(dev["id"], [{k: v for k, v in r.items() if k != "cfg"} for r in G2.udp_rows(state["host"], st)])
            if full:
                state["components"] = sorted(k for k in st)
                state["inputs"] = sorted(int(k[6:]) for k in st if re.fullmatch(r"input:\d+", k))
                state["ble_gateway"] = "bthome" in st or any(k.startswith("blutrv:") for k in st)
                state["zigbee"] = (st.get("zigbee") or {}).get("network_state") if "zigbee" in st else None
            for k, v in part.items():
                if isinstance(v, dict) and k.startswith(("bthomedevice:", "bthomesensor:", "blutrv:")):
                    self.ble_component(dev, k, v)

    def gen2_notify(self, dev, m, src):
        method, p = m.get("method"), m.get("params")
        if not isinstance(p, dict):
            return
        if method in ("NotifyStatus", "NotifyFullStatus"):
            self.gen2_status(dev, {k: v for k, v in p.items() if k != "ts"}, full=method == "NotifyFullStatus")
        elif method == "NotifyEvent":
            for e in p.get("events") or []:
                if isinstance(e, dict):
                    self.gen2_event(dev, e)

    def gen2_event(self, dev, e):
        comp, ev = str(e.get("component") or ""), str(e.get("event") or "")
        if comp == "sys" and ev in ("ota_begin", "ota_progress", "ota_success", "ota_error"):
            self.ota(dev, {"ota_success": "restart", "ota_error": "error"}.get(ev, "running"), 100 if ev == "ota_success" else 0 if ev == "ota_begin" else e.get("progress_percent"),
                     str(e.get("msg") or "")[:120] if ev == "ota_error" else "")
        elif ev == "lb_bthome" and comp.startswith("script:"):
            self.ble_advert(dev, e.get("data") or {})
        elif comp.startswith("input:") and re.fullmatch(r"[a-z_]{3,30}", ev) and ev != "config_changed":
            self.input_event(dev, comp.split(":")[1], ev)
        elif comp.startswith("bthomedevice:") and re.fullmatch(r"[a-z_]{3,30}", ev) and ev.endswith(("push", "left", "right", "press", "release")):
            info = self.comp_map.get((dev["id"], comp))
            if info:
                idx = e.get("idx")
                ch = e.get("channel")
                self.ble_event(info["addr"], idx if isinstance(idx, int) else 0, ev, "comp:" + dev["id"],
                               channel=ch if isinstance(ch, int) and ch >= 0 else None)
        elif ev in ("component_added", "component_removed", "config_changed") and (comp.startswith(("bthome", "blutrv")) or comp == "sys"):
            self.comp_dirty[dev["id"]] = True
            if comp == "sys":
                self.names_due(dev, 2)                  # device name changed in the Shelly
        elif comp == "sys" and ev == "sys_btn_push":
            self.input_event(dev, "sys", "btn_push")

    def refresh_components(self, dev):
        """Names/addresses of the BTHome devices, sensors and BLU TRVs a gateway knows"""
        if not self.dstate(dev["id"]).get("ble_gateway"):
            return
        try:
            comps = G2.components(dev)
        except net.AuthError:
            raise
        except net.NetError as e:
            LOG.debug("%s: Komponentenliste: %s", dev["id"], e)
            return
        with self.lock:
            for k in [k for k in self.comp_map if k[0] == dev["id"]]:
                self.comp_map.pop(k)
            keys = {c.get("key") for c in comps}
            for b in self.ble.values():
                if b.get("gateways", {}).get(dev["id"], "script") not in keys | {"script"}:
                    self.ble_unlink(b, dev["id"])
            for c in comps:
                key, cfg = c.get("key") or "", c.get("config") or {}
                addr = BT.norm_addr(cfg.get("addr"))
                if len(addr) != 12 or not key.startswith(("bthomedevice:", "bthomesensor:", "blutrv:")):
                    continue
                self.comp_map[(dev["id"], key)] = {"addr": addr, "obj_id": cfg.get("obj_id"), "idx": cfg.get("idx") or 0,
                                                   "name": cfg.get("name") or ""}
                if not key.startswith("bthomesensor:"):
                    b = self.ble_entry(addr)
                    b["comp"] = True
                    b["gw_name"] = cfg.get("name") or b.get("gw_name") or ""
                    b.setdefault("gateways", {})[dev["id"]] = key
                    if key.startswith("blutrv:"):
                        b["type"] = "trv"
            self.ble_ids()                              # active before the first values are published
            for c in comps:
                if isinstance(c.get("status"), dict):
                    self.ble_component(dev, c.get("key") or "", c["status"])
            self.ble_ids()

    # ---- Bluetooth -----------------------------------------------------------
    def ble_entry(self, addr):
        return self.ble.setdefault(addr, {"addr": addr, "values": {}, "gateways": {}, "comp": False, "type": "", "ts": 0})

    def ble_unlink(self, b, gw):
        """no longer known to this gateway"""
        b["gateways"].pop(gw, None)
        b["comp"] = any(v != "script" for v in b["gateways"].values())
        was = b.get("active")
        self.ble_ids()
        if was and not b["active"]:
            self.clear_topics(b["id"])
        self.state_dirty = True

    def ble_cfg(self, addr):
        for b in self.cfg["ble"]:
            if b["addr"] == addr:
                return b
        return None

    def ble_ids(self):
        """Stable, unique ids: own id, own name, name on the gateway, address"""
        used = set()
        for addr in sorted(self.ble, key=lambda a: (self.ble_cfg(a) is None, a)):
            b, c = self.ble[addr], self.ble_cfg(addr)
            base = slug((c or {}).get("id") or (c or {}).get("name") or b.get("gw_name") or addr)
            if base.startswith("ble_"):
                base = base[4:]
            if base in used:
                base = "%s_%s" % (base, addr[-4:])
            used.add(base)
            b["id"] = "ble_" + base
            b["name"] = (c or {}).get("name") or b.get("gw_name") or b.get("local_name") or addr
            b["active"] = c["enabled"] if c else bool(b.get("comp"))

    def ble_values(self, addr, vals, ts=None, gw=None, rssi=None):
        b = self.ble_entry(addr)
        if "id" not in b:
            self.ble_ids()
        if isinstance(rssi, (int, float)) and not isinstance(rssi, bool) and rssi < 0:
            old, now = b["values"].get("rssi"), time.time()
            b["rssi"] = rssi
            if old is None or abs(old - rssi) >= 3 or now - (b.get("rssi_ts") or 0) > 300:
                b["rssi_ts"] = now
                vals = dict(vals, rssi=int(round(rssi)))
        if gw:
            b["last_gw"] = gw
        b["ts"] = max(b.get("ts") or 0, ts or time.time())
        b["values"].update(vals)
        if b.get("active"):
            for k, v in vals.items():
                self.publish("%s/%s" % (b["id"], k), v)
            self.publish(b["id"] + "/online", True)
            b["online"] = True
        self.state_dirty = True

    def ble_component(self, dev, key, st):
        info = self.comp_map.get((dev["id"], key))
        if not info:
            self.comp_dirty[dev["id"]] = True
            return
        ts = st.get("last_updated_ts") or st.get("last_update_ts") or 0
        if not ts:
            return                                  # never received anything
        ts = min(ts, time.time())                   # a gateway whose clock is ahead must not block the others
        seen = self.ble_entry(info["addr"]).setdefault("seen", {})
        if key.startswith("bthomesensor:"):
            if st.get("value") is None or not isinstance(info["obj_id"], int):
                return
            name = BT.sensor_key(info["obj_id"], info["idx"])
            # several gateways: only the newest reading counts
            if ts < seen.get(name, 0):
                return
            seen[name] = ts
            self.ble_values(info["addr"], {name: st["value"]}, ts, dev["id"])
            return
        if ts < seen.get("dev", 0):
            return
        seen["dev"] = ts
        vals = {}
        for k in ("battery",) + (("target_C", "current_C", "pos") if key.startswith("blutrv:") else ()):
            if isinstance(st.get(k), (int, float)):
                vals["position" if k == "pos" else k] = st[k]
        errors = st.get("errors")
        if isinstance(errors, list) or "error" in self.ble_entry(info["addr"])["values"]:
            vals["error"] = ",".join(str(x) for x in errors or [])
        b = self.ble_entry(info["addr"])
        if st.get("fw_ver"):
            b["fw"] = st["fw_ver"]
        self.ble_values(info["addr"], vals, ts, dev["id"], st.get("rssi"))

    def ble_event(self, addr, idx, event, src, channel=None, packet=None):
        with self.lock:
            b = self.ble_entry(addr)
            if "id" not in b:
                self.ble_ids()
            now = time.time()
            last = b.get("last_event_src")
            if last and last["event"] == event and last["idx"] == idx:
                if src != last["src"] and now - last["t"] < 3:
                    return                          # same press, received by a second gateway
                if src == last["src"] and packet is not None and packet == last["packet"] and now - last["t"] < 30:
                    return
            b["last_event_src"] = {"event": event, "idx": idx, "src": src, "t": now, "packet": packet}
            b["last_event"] = {"input": idx, "event": event, "ts": now}
            b["ts"] = now
            sub = "button/%s" % idx if channel is None else "channel/%s/button/%s" % (channel, idx)
            note_event(b, "%s/%s" % (sub, event))
            if b.get("active"):
                base = "%s/%s" % (b["id"], sub)
                if channel is not None:
                    self.publish(b["id"] + "/channel", channel)
                self.publish(base + "/event", event, retain=False)
                self.pulse(base + "/" + event)
                self.publish(b["id"] + "/online", True)
            self.state_dirty = True

    def ble_advert(self, dev, d):
        if not isinstance(d, dict):
            return
        addr = BT.norm_addr(d.get("addr"))
        if len(addr) != 12:
            return
        with self.lock:
            if addr not in self.ble and len(self.ble) > 300:
                return
            b = self.ble_entry(addr)
            b["gateways"].setdefault(dev["id"], "script")
            if d.get("name"):
                b["local_name"] = str(d["name"])[:40]
            c = self.ble_cfg(addr)
            try:
                r = BT.decode(str(d.get("data") or ""), addr, (c or {}).get("key") or "")
                b["decode_error"] = ""
            except Exception as e:  # noqa: BLE001 - radio data is untrusted
                b["decode_error"] = str(e)
                b["ts"] = time.time()
                self.ble_ids()
                self.state_dirty = True
                return
            b["encrypted"] = r["encrypted"]
            # the same packet is usually received by several gateways
            pk = (r["packet_id"], json.dumps(r["values"], sort_keys=True))
            fresh = r["packet_id"] is None or b.get("last_packet") != pk or time.time() - (b.get("ts") or 0) > 60
            b["last_packet"] = pk
            rssi = d.get("rssi")
            self.ble_values(addr, r["values"], None, dev["id"], rssi if isinstance(rssi, (int, float)) else None)
            if fresh:
                for idx, ev, _steps in r["events"]:
                    self.ble_event(addr, idx, ev, "script:" + dev["id"], packet=r["packet_id"])

    def ble_command(self, b, action, payload):
        """Only BLU TRVs accept commands (via their gateway)"""
        for gw, key in (b.get("gateways") or {}).items():
            if key.startswith("blutrv:"):
                dev = next((d for d in self.devices() if d["id"] == gw), None)
                if dev:
                    kind, _ch, value, _t = CM.parse(action, payload)
                    if kind != "thermostat":
                        raise ValueError("BLU TRV: nur target, boost, valve, ext_temp")
                    method, params = G2.request_for("blutrv", int(key.split(":")[1]), value)
                    return dev, method, params
        raise ValueError("Dieses Bluetooth-Gerät nimmt keine Befehle an")

    # ---- outbound WebSocket server (Gen2+ battery devices) --------------------------
    def ws_server(self):
        port = int(self.cfg["ws_port"] or 0)
        if not port:
            return
        while not self.stopping:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("", port))
                s.listen(20)
                s.settimeout(2)
                self.ws_error = ""
                LOG.info("WebSocket-Server für Batteriegeräte auf Port %d", port)
                break
            except OSError as e:
                self.ws_error = str(e)
                LOG.warning("WebSocket-Server: Port %d nicht verfügbar: %s", port, e)
                time.sleep(60)
        while not self.stopping:
            try:
                c, addr = s.accept()
            except socket.timeout:
                continue
            except OSError as e:             # e.g. too many open files: keep serving
                LOG.warning("WebSocket-Server: %s", e)
                time.sleep(5)
                continue
            if self.ws_conns >= 100:
                c.close()
                continue
            threading.Thread(target=self.ws_client, args=(c, addr[0]), daemon=True).start()
        s.close()

    def ws_client(self, sock, ip):
        with self.lock:
            self.ws_conns += 1
        try:
            ws = net.ws_accept(sock)
            idle = 0
            while not self.stopping:
                msg = ws.recv(30)
                if msg is None:
                    idle += 1
                    if idle > 4:
                        break
                    ws.ping()
                    continue
                idle = 0
                if msg:
                    self.ws_message(json.loads(msg), ip)
        except (net.NetError, OSError, ValueError):
            pass
        except Exception as e:  # noqa: BLE001
            LOG.exception("WebSocket %s: %s", ip, e)
        finally:
            with self.lock:
                self.ws_conns -= 1
            try:
                sock.close()
            except OSError:
                pass

    def ws_message(self, m, ip):
        if not isinstance(m, dict) or not m.get("method"):
            return
        src = str(m.get("src") or "")
        mm = re.search(r"-([0-9a-fA-F]{12})$", src)
        if not mm:
            return
        mac = mm.group(1).upper()
        with self.lock:
            dev = self.by_mac(mac)
            if not dev:
                if mac not in self.discovered:
                    LOG.info("Unbekanntes Gerät %s meldet sich per WebSocket von %s", src, ip)
                if len(self.discovered) < 200 or mac in self.discovered:
                    info = self.discovered.setdefault(mac, {
                        "gen": 2, "mac": mac, "ip": ip, "model": "", "app": "", "product": src.rsplit("-", 1)[0], "host": src,
                        "name": "", "fw": "", "auth": False, "sleepy": True, "via": "WebSocket"})
                    info.update({"ip": ip, "seen": time.time()})
                return
            if dev["sleepy"] and dev["ip"] != ip:
                self.remember_ip(dev, ip)
            self.dstate(dev["id"])["link"] = "WebSocket (Gerät)"
            self.set_host(dev, src)
        # an always-on device with an own connection must not report twice
        if dev["sleepy"] or not dev["ip"]:
            self.gen2_notify(dev, m, "ws")
            if dev["ip"]:
                self.push_name(dev)
                self.names_due(dev, 3600)

    # ---- addresses / scan -----------------------------------------------------------
    def remember_ip(self, dev, ip):
        docker = r"172\.(1[6-9]|2\d|3[01])\."
        if dev["ip"] and re.match(docker, ip) and not re.match(docker, dev["ip"]):
            return
        m = read_json(IPMAP_FILE, {}) or {}
        m[dev["mac"]] = {"cfg": dev.get("cfg_ip", dev["ip"]), "ip": ip, "ts": int(time.time())}
        try:
            write_json_atomic(IPMAP_FILE, m)
        except OSError as e:
            LOG.warning("ipmap: %s", e)
        LOG.info("%s: neue Adresse %s (bisher %s)", dev["name"], ip, dev["ip"])
        dev["ip"] = ip
        self.dstate(dev["id"])["ip"] = ip
        self.publish(dev["id"] + "/ip", ip)
        w = self.workers.get(dev["id"])
        if w:
            w.verified = False
            w.wake.set()

    def auto_scan(self):
        try:
            hosts, nets = SC.scan_hosts(self.cfg["scan_networks"])
            LOG.info("Netzwerksuche: %s (%d Adressen)", ", ".join(nets), len(hosts))
            found = SC.scan(hosts, workers=32)
            self.merge_scan(found)
            LOG.info("Netzwerksuche fertig: %d Shelly-Geräte", len(found))
        except Exception as e:  # noqa: BLE001
            LOG.warning("Netzwerksuche: %s", e)

    def auto_catalog(self):
        try:
            new = catalog_check()
            if not CAT.is_empty(new):
                LOG.info("Neu beim Hersteller: %d Geräte, %d Komponenten%s", len(new["devices"]) + len(new["blu"]), len(new["components"]),
                         ", API %s" % new["api"] if new["api"] else "")
                if self.cfg["catalog_auto"]:
                    catalog_apply()
                    LOG.info("Gerätekatalog aktualisiert")
        except Exception as e:  # noqa: BLE001
            LOG.warning("Prüfung auf neue Geräte: %s", e)
        self.catalog_info = catalog_status()
        self.state_dirty = True

    def merge_scan(self, found):
        with self.lock:
            for r in found:
                dev = self.by_mac(r["mac"])
                if dev:
                    if dev["ip"] != r["ip"]:
                        self.remember_ip(dev, r["ip"])
                elif not any(d["mac"] == r["mac"] for d in self.cfg["devices"]):
                    self.discovered[r["mac"]] = dict(r, seen=time.time(), via="Suche")
            self.state_dirty = True

    # ---- long search: battery devices that report once a day -----------------------
    def long_active(self):
        return time.time() < self.long.get("until", 0)

    def long_start(self, hours):
        with self.lock:
            hours = max(0.0, min(float(LONGSCAN_MAX_H), hours))
            now = time.time()
            if hours:
                self.long = {"started": now, "until": now + hours * 3600}
                self.long_skip.clear()
                self.long_saved = -1
                LOG.info("Langzeitsuche gestartet (%g h)", hours)
            else:
                self.long["until"] = now
                LOG.info("Langzeitsuche beendet")
            self.long_save(True)
            self.state_dirty = True

    def long_save(self, force=False):
        """only when something was found: the SD card is written rarely"""
        if not self.long or (not force and len(self.discovered) == self.long_saved):
            return
        self.long_saved = len(self.discovered)
        try:
            write_json_atomic(LONGSCAN_FILE, dict(self.long, found=list(self.discovered.values())))
        except OSError as e:
            LOG.warning("longscan.json: %s", e)

    def long_found(self, r, via):
        with self.lock:
            if any(d["mac"] == r["mac"] for d in self.cfg["devices"]):
                dev = self.by_mac(r["mac"])
                if dev and dev["ip"] != r["ip"]:
                    self.remember_ip(dev, r["ip"])
                return
            if len(self.discovered) >= 200 and r["mac"] not in self.discovered:
                return
            if r["mac"] not in self.discovered:
                LOG.info("Langzeitsuche: %s unter %s gefunden (%s)", r["product"], r["ip"], via)
            self.discovered[r["mac"]] = dict(r, seen=time.time(), via=via)
            self.state_dirty = True

    def long_awake(self, ip, name=""):
        """a device has just been heard: ask it immediately, it sleeps again within seconds"""
        if ip in self.long_probing or len(self.long_probing) > 20:
            return
        self.long_probing.add(ip)

        def run():
            try:
                for _ in range(3):
                    r = SC.probe(ip, 1)
                    if r:
                        return self.long_found(r, "Langzeitsuche")
                    time.sleep(0.5)
                m = re.match(r"(shelly[a-z0-9]*)-([0-9a-f]{12})$", name)       # already asleep again: the name tells the MAC
                if m and m.group(2).upper() not in self.discovered:
                    self.long_found({"gen": 2, "mac": m.group(2).upper(), "ip": ip, "model": "", "app": "", "product": m.group(1), "host": name,
                                     "name": "", "fw": "", "auth": False, "sleepy": True}, "mDNS")
            finally:
                self.long_probing.discard(ip)
        threading.Thread(target=run, name="awake", daemon=True).start()

    def mdns_packet(self, data, ip):
        m = re.search(rb"(shelly[a-z0-9]*-[0-9a-f]{6,12})(?![0-9a-f])", data.lower())
        if not m or not data[2:3] or not data[2] & 0x80:             # announcements only, no queries of others
            return
        name = m.group(1).decode()
        with self.lock:
            known = any(d["mac"] and d["mac"].endswith(name.rsplit("-", 1)[1].upper()) for d in self.cfg["devices"])
        if not known:
            self.long_awake(ip, name)

    def mdns_loop(self):
        s = None
        while not self.stopping:
            if not self.long_active():
                if s:
                    s.close()
                    s = None
                time.sleep(2)
                continue
            try:
                if s is None:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)      # next to avahi
                    if hasattr(socket, "SO_REUSEPORT"):
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                    s.bind(("", 5353))
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack("4sl", socket.inet_aton("224.0.0.251"), socket.INADDR_ANY))
                    s.settimeout(2)
                data, addr = s.recvfrom(9000)
                self.mdns_packet(data, addr[0])
            except socket.timeout:
                continue
            except OSError as e:
                LOG.debug("mDNS: %s", e)
                if s:
                    s.close()
                    s = None
                time.sleep(60)

    def long_sweep(self):
        """One quick round through the network. Addresses that answer but are no new Shelly are asked again only every hour."""
        hosts, _ = SC.scan_hosts(self.cfg["scan_networks"])
        now = time.time()
        hosts = [h for h in hosts if self.long_skip.get(h, 0) < now]

        def one(h):
            if not self.long_active() or self.stopping:
                return
            try:
                socket.create_connection((h, 80), 0.8).close()
            except ConnectionRefusedError:
                self.long_skip[h] = now + 3600
                return
            except OSError:
                return
            r = SC.probe(h, 1)
            if r:
                self.long_found(r, "Langzeitsuche")
            if not r or not r["sleepy"]:
                self.long_skip[h] = now + 3600
        with SC.concurrent.futures.ThreadPoolExecutor(max_workers=32) as ex:
            list(ex.map(one, hosts))
        return len(hosts)

    def long_loop(self):
        while not self.stopping:
            if self.long_active():
                t = time.time()
                try:
                    self.long_sweep()
                except Exception as e:  # noqa: BLE001
                    LOG.debug("Langzeitsuche: %s", e)
                    time.sleep(30)
                with self.lock:
                    self.long_save()
                pause = max(15, 2 * (time.time() - t))          # at most a third of the time under load
            else:
                pause = 2
            end = time.time() + pause
            while time.time() < end and not self.stopping:
                time.sleep(0.5)

    # ---- Zigbee2MQTT -----------------------------------------------------------
    def z2m_message(self, topic, payload):
        sub = topic[len(self.cfg["z2m_base"]) + 1:]
        if sub == "bridge/state":
            try:
                s = json.loads(payload)
                s = s.get("state") if isinstance(s, dict) else s
            except ValueError:
                s = payload
            self.z2m_info["state"] = s
            self.state_dirty = True
            return
        if sub == "bridge/info":
            try:
                i = json.loads(payload)
            except ValueError:
                return
            if not isinstance(i, dict):
                return
            self.z2m_info.update({"version": i.get("version"), "permit_join": bool(i.get("permit_join")),
                                  "coordinator": (i.get("coordinator") or {}).get("type")})
            self.state_dirty = True
            return
        if sub == "bridge/devices":
            self.z2m_devices(payload)
            return
        if sub.startswith("bridge/"):
            return
        if sub.endswith("/availability"):
            z = self.zigbee.get(sub[:-13])
            if z:
                try:
                    s = json.loads(payload)
                    s = s.get("state") if isinstance(s, dict) else s
                except ValueError:
                    s = payload
                z["online"] = s == "online"
                self.publish(z["id"] + "/online", z["online"])
                self.state_dirty = True
            return
        z = self.zigbee.get(sub)
        if not z:
            return
        try:
            d = json.loads(payload)
        except ValueError:
            return
        if not isinstance(d, dict):
            return
        z["ts"] = time.time()
        for k, v in flatten_z2m(d).items():
            z["values"][k] = v
            self.publish("%s/%s" % (z["id"], k), v)
        if isinstance(d.get("action"), str) and d["action"]:
            act = slug(d["action"])
            self.publish("%s/action" % z["id"], d["action"], retain=False)
            if act:
                note_event(z, "action/" + act)
                self.pulse("%s/action/%s" % (z["id"], act))
        self.state_dirty = True

    def z2m_devices(self, payload):
        try:
            lst = json.loads(payload)
        except ValueError:
            return
        new, used = {}, set()
        for d in lst if isinstance(lst, list) else []:
            if not isinstance(d, dict) or d.get("type") == "Coordinator" or not d.get("friendly_name"):
                continue
            df = d.get("definition") if isinstance(d.get("definition"), dict) else {}
            vendor = str(df.get("vendor") or d.get("manufacturer") or "")
            if self.cfg["z2m_filter"] == "shelly" and "shelly" not in vendor.lower():
                continue
            fn = str(d["friendly_name"])
            zid = "zb_" + (slug(fn) or slug(d.get("ieee_address")))
            if zid in used:
                zid += "_" + slug(d.get("ieee_address"))[-4:]
            used.add(zid)
            old = self.zigbee.get(fn) or {}
            new[fn] = {"id": zid, "name": fn, "ieee": d.get("ieee_address"), "type": d.get("type"), "vendor": vendor,
                       "model": df.get("model") or d.get("model_id") or "", "description": df.get("description") or "",
                       "power": d.get("power_source") or "", "values": old.get("values", {}), "ts": old.get("ts", 0),
                       "online": old.get("online"), "events": old.get("events", []), "exposes": sorted(z2m_props(df.get("exposes") or []))}
        self.zigbee = new
        self.z2m_info["devices_ts"] = time.time()
        if self.client and self.connected:
            for fn in new:
                if z2m_safe(fn) and "state" in new[fn]["exposes"]:
                    self.client.publish("%s/%s/get" % (self.cfg["z2m_base"], fn), '{"state": ""}')
        self.state_dirty = True

    def z2m_command(self, z, action, payload):
        fn = z["name"]
        if not z2m_safe(fn):
            raise ValueError("Ungültiger Gerätename")
        body = z2m_body(action, payload)
        self.client.publish("%s/%s/set" % (self.cfg["z2m_base"], fn), json.dumps(body))

    # ---- MQTT ---------------------------------------------------------------
    def mqtt_start(self):
        d = mqtt_details(self.cfg)
        self.broker = d
        if mqtt is None:
            LOG.error("python3-paho-mqtt fehlt - keine MQTT-Verbindung")
            return
        c = new_mqtt_client("shellymgr-%s-%d" % (socket.gethostname(), os.getpid()))
        if d.get("user"):
            c.username_pw_set(d["user"], d.get("password") or "")
        c.will_set(self.cfg["topic"] + "/plugin/online", "0", qos=0, retain=True)
        c.on_connect, c.on_disconnect, c.on_message = self.on_connect, self.on_disconnect, self.on_message
        c.reconnect_delay_set(1, 60)
        LOG.info("Verbinde mit MQTT-Broker %s:%s", d["host"], d["port"])
        self.client = c                     # before the thread starts: on_connect uses it
        c.connect_async(d["host"], int(d["port"]), 60)
        c.loop_start()

    def mqtt_stop(self):
        """Must not be called with the lock held: the network thread may be waiting for it"""
        c, up, self.client, self.connected = self.client, self.connected, None, False
        if c:
            try:
                if up:
                    c.publish(self.cfg["topic"] + "/plugin/online", "0", retain=True).wait_for_publish(2)
                c.disconnect()
                c.loop_stop()
            except Exception as e:  # noqa: BLE001
                LOG.debug("MQTT beenden: %s", e)

    def on_connect(self, client, userdata, flags, rc, *args):
        if client is not self.client:
            return                          # replaced in the meantime
        if rc != 0:
            LOG.error("MQTT-Verbindung abgelehnt: %s", rc)
            return
        LOG.info("MQTT verbunden")
        with self.lock:
            self.connected = True
            self.subs, self.pub_cache = set(), {}
            client.publish(self.cfg["topic"] + "/plugin/online", "1", retain=True)
            self.resubscribe()
            self.republish()
            self.state_dirty = True

    def on_disconnect(self, client, userdata, *args):
        if client is not self.client:
            return
        if self.connected:
            LOG.warning("MQTT-Verbindung getrennt")
        self.connected = False
        self.state_dirty = True

    def republish(self):
        for dev in self.devices():
            st = self.devstate.get(dev["id"])
            if not st:
                continue
            self.publish(dev["id"] + "/online", bool(st.get("online")))
            for k, v in (st.get("values") or {}).items():
                if k != "sys/uptime":
                    self.publish("%s/%s" % (dev["id"], k), v)
        for b in self.ble.values():
            if b.get("active"):
                for k, v in b["values"].items():
                    self.publish("%s/%s" % (b["id"], k), v)
                self.publish(b["id"] + "/online", bool(b.get("online")))
        for z in self.zigbee.values():
            for k, v in z["values"].items():
                self.publish("%s/%s" % (z["id"], k), v)

    def wanted_subs(self):
        w = {self.cfg["topic"] + "/cmd/#"}
        if self.cfg["z2m_enabled"]:
            w.add(self.cfg["z2m_base"] + "/#")
        return w

    def resubscribe(self):
        if not (self.client and self.connected):
            return
        want = self.wanted_subs()
        for t in sorted(want - self.subs):
            self.client.subscribe(t, qos=0)
        for t in sorted(self.subs - want):
            self.client.unsubscribe(t)
        self.subs = want

    def on_message(self, client, userdata, msg):
        try:
            payload = msg.payload.decode("utf-8", "replace")
            with self.lock:
                base = self.cfg["topic"] + "/cmd/"
                if msg.topic.startswith(base):
                    if not getattr(msg, "retain", False):
                        self.plugin_command(msg.topic[len(base):], payload, self.cfg["allow_rpc"])
                elif self.cfg["z2m_enabled"] and msg.topic.startswith(self.cfg["z2m_base"] + "/"):
                    self.z2m_message(msg.topic, payload)
        except Exception as e:  # noqa: BLE001
            LOG.exception("Fehler bei Nachricht %s: %s", msg.topic, e)

    # ---- commands -----------------------------------------------------------
    def plugin_command(self, path, payload, allow_rpc=False):
        ref, _, action = path.partition("/")
        if not action:
            LOG.warning("Befehl ohne Aktion: %s", path)
            return
        try:
            if ref == "zigbee" and action == "permit_join":
                if not self.cfg["z2m_enabled"]:
                    raise ValueError("Zigbee2MQTT ist nicht aktiviert")
                t = int(CM.clamp(payload or 0, 0, 254))
                self.client.publish(self.cfg["z2m_base"] + "/bridge/request/permit_join", json.dumps({"time": t, "value": t > 0}))
                return
            if ref.startswith("zb_"):
                z = next((z for z in self.zigbee.values() if z["id"] == ref), None)
                if not z or not self.client:
                    raise ValueError("Zigbee-Gerät %s unbekannt" % ref)
                self.z2m_command(z, action, payload)
                return
            if ref.startswith("ble_"):
                b = next((b for b in self.ble.values() if b.get("id") == ref), None)
                if not b:
                    raise ValueError("Bluetooth-Gerät %s unbekannt" % ref)
                dev, method, params = self.ble_command(b, action, payload)
                self.enqueue(dev, "rpc/" + method, params)
                return
            if action.startswith("rpc/") and not allow_rpc:
                raise ValueError("RPC-Befehle sind in den Einstellungen nicht freigegeben")
            devs = self.find_devices(ref)
            if not devs:
                raise ValueError("Gerät %s unbekannt" % ref)
            if len(devs) > 1 and ref.lower() in ("all", "*") and action.split("/")[0] not in ("on", "off", "reboot", "update", "check", "open", "close", "stop"):
                raise ValueError("Aktion %s ist für alle Geräte nicht erlaubt" % action)
            for dev in devs:
                vals = self.dstate(dev["id"]).get("values") or {}
                if len(devs) > 1 and not applicable(action, vals):
                    continue
                self.enqueue(dev, action, payload)
        except (ValueError, KeyError) as e:
            LOG.warning("Befehl %s: %s", path, e)

    def enqueue(self, dev, action, payload):
        q = self.cmdq.get(dev["id"])
        if q is None:
            q = self.cmdq[dev["id"]] = queue.Queue(50)
            threading.Thread(target=self.cmd_loop, args=(dev["id"], q), name="cmd-" + dev["id"], daemon=True).start()
        try:
            q.put_nowait((time.time(), action, payload))
        except queue.Full:
            LOG.warning("%s: zu viele wartende Befehle", dev["name"])

    def cmd_loop(self, dev_id, q):
        while not self.stopping:
            try:
                ts, action, payload = q.get(timeout=2)
            except queue.Empty:
                if not any(d["id"] == dev_id for d in self.cfg["devices"]):
                    with self.lock:
                        if self.cmdq.get(dev_id) is q:
                            self.cmdq.pop(dev_id)
                    return
                continue
            if time.time() - ts > 30:               # never switch something minutes later
                LOG.warning("%s: Befehl %s verworfen (zu alt)", dev_id, action)
                continue
            dev = next((d for d in self.devices() if d["id"] == dev_id), None)
            if not dev:
                continue
            with self.lock:
                vals = dict(self.dstate(dev_id).get("values") or {})
            try:
                execute(dev, action, payload, vals)
                LOG.info("%s: %s %s", dev_id, action, wire(payload)[:80])
                if action == "update":
                    self.ota(dev, "running")
                w = self.workers.get(dev_id)
                if w and dev["gen"] < 2:
                    w.wake.set()
            except Exception as e:  # noqa: BLE001
                LOG.warning("%s: Befehl %s fehlgeschlagen: %s", dev_id, action, e)
                with self.lock:
                    self.dstate(dev_id)["last_error"] = "Befehl %s: %s" % (action, e)
                    self.state_dirty = True

    def process_queue(self):
        try:
            files = sorted(f for f in os.listdir(QUEUE_DIR) if f.endswith(".json"))
        except OSError:
            return
        for f in files[:50]:
            path = os.path.join(QUEUE_DIR, f)
            job = read_json(path, None)
            try:
                os.remove(path)
            except OSError:
                pass
            if not isinstance(job, dict) or not job.get("action"):
                continue
            if job["action"] == "__scan_done":
                self.merge_scan((read_json(SCAN_FILE, {}) or {}).get("found") or [])
                continue
            if job["action"] == "__names":
                dev = next((d for d in self.devices() if d["id"] == job.get("dev")), None)
                if dev:
                    threading.Thread(target=self.read_names, args=(dev,), name="names", daemon=True).start()
                continue
            if job["action"] == "__ota":
                dev = next((d for d in self.devices() if d["id"] == job.get("dev")), None)
                if dev:
                    self.ota(dev, "running", to=job.get("payload"))
                continue
            if job["action"] == "__catalog":
                self.catalog_info, self.state_dirty = catalog_status(), True
                continue
            if job["action"] == "__longscan":
                self.long_start(CM.to_number(job.get("payload") or 0) or 0)
                continue
            if job["action"] == "__poll":
                w = self.workers.get(job.get("dev"))
                if w:
                    w.wake.set()
                continue
            if time.time() - float(job.get("ts") or time.time()) > 60:
                continue
            with self.lock:
                self.plugin_command("%s/%s" % (job.get("dev") or "all", job["action"]), job.get("payload"))

    # ---- housekeeping ----------------------------------------------------------
    def sync_workers(self):
        want = {d["id"]: d for d in self.devices() if not d["sleepy"] and d["ip"]}
        for k in list(self.workers):
            if k not in want or worker_key(self.workers[k].dev) != worker_key(want[k]):
                self.workers.pop(k).stop()
        for k, d in want.items():
            w = self.workers.get(k)
            if w is None or not w.is_alive():
                w = self.workers[k] = Worker(self, d)
                w.start()
            else:
                w.dev["name"], w.dev["channels"] = d["name"], d["channels"]
                # config reload created a new dict: use the one the worker keeps up to date
                self.cfg["devices"][self.cfg["devices"].index(d)] = w.dev

    def reload_config(self):
        m = self._mtime()
        if m == self.cfg_mtime:
            return
        self.cfg_mtime = m
        if os.path.exists(CFG_FILE) and read_json(CFG_FILE, None) is None:
            LOG.error("Konfiguration %s ist kein gültiges JSON - bisherige Einstellungen bleiben aktiv", CFG_FILE)
            return
        new = load_config()
        restart = mqtt_details(self.cfg) != mqtt_details(new) or self.cfg["topic"] != new["topic"]
        if restart:
            self.mqtt_stop()
        with self.lock:
            old, self.cfg = self.cfg, new
            apply_ipmap(self.cfg["devices"])
            set_loglevel(self.cfg.get("loglevel"))
            LOG.info("Konfiguration neu geladen (%d Geräte)", len(self.cfg["devices"]))
            if restart:
                self.mqtt_start()
            active = {d["id"] for d in self.devices()}
            old_tids, self.tids = self.tids, friendly_ids(self.cfg)
            for k, t in old_tids.items():           # renamed: remove the retained values under the old name
                if k in active and self.tids.get(k) != t:
                    self.clear_topics(t)
            for d in old["devices"]:                # remove retained values of deleted devices
                if d["id"] not in active and d["id"] in self.devstate:
                    self.clear_topics(old_tids.get(d["id"], d["id"]))
                    self.devstate.pop(d["id"], None)
            before = {a: (b.get("id"), b.get("active")) for a, b in self.ble.items()}
            ids = {d["id"] for d in self.cfg["devices"]}
            for b in self.ble.values():                 # gateway deleted
                for g in [g for g in b.get("gateways") or {} if g not in ids]:
                    b["gateways"].pop(g)
                    b["comp"] = any(v != "script" for v in b["gateways"].values())
            self.ble_ids()
            for a, (bid, act) in before.items():
                b = self.ble[a]
                if act and (b["id"] != bid or not b["active"]):
                    self.clear_topics(bid)
            if old["z2m_enabled"] and (not self.cfg["z2m_enabled"] or old["z2m_base"] != self.cfg["z2m_base"]
                                       or old["z2m_filter"] != self.cfg["z2m_filter"]):
                for z in self.zigbee.values():
                    self.clear_topics(z["id"])
                self.zigbee, self.z2m_info = {}, {}
                if self.client and self.connected:
                    self.client.unsubscribe(old["z2m_base"] + "/#")
                    self.subs.discard(old["z2m_base"] + "/#")       # subscribing again delivers bridge/devices
            self.resubscribe()
            for mac in [m for m in self.discovered if any(d["mac"] == m for d in self.cfg["devices"])]:
                self.discovered.pop(mac)
            self.sync_workers()
            self.republish()
            self.state_dirty = True

    def clear_topics(self, dev_id):
        prefix = "%s/%s/" % (self.cfg["topic"], dev_id)
        for t in [t for t in self.pub_cache if t.startswith(prefix)]:
            self.pub_cache.pop(t)
            if self.client and self.connected:
                self.client.publish(t, "", retain=True)

    def gateway_tick(self, now):
        """subscriptions changed here or in the MQTT gateway; also once a minute (new values)"""
        if now < self.gw_retry:
            return
        m, sig = gw_mtimes(), self.value_sig()
        if m == self.gw_seen and 0 <= now - self.gw_at < (600 if sig == self.gw_sig else 60):
            return
        if now - self.started < 20:                     # state of the devices is not complete yet
            return
        try:
            r = gw_sync()
            if r["error"] and r["error"] != self.gw_error:
                LOG.warning("MQTT-Gateway: %s", r["error"])
            self.gw_error = r["error"]
            self.gw_retry = now + 30 if r["error"] else 0
        except Exception as e:  # noqa: BLE001
            LOG.warning("Abgleich mit dem MQTT-Gateway: %s", e)
            self.gw_retry = now + 60
        self.gw_seen, self.gw_at, self.gw_sig = gw_mtimes(), now, sig

    def value_sig(self):
        """changes when values of devices appear or disappear (new subscriptions with "Alles")"""
        with self.lock:
            return (sum(len(v.get("values") or {}) for v in self.devstate.values()), len(self.ble), len(self.zigbee))

    def periodic(self):
        now = time.time()
        with self.lock:
            self.sync_workers()
            self.ota_tick()
            active = {d["id"] for d in self.devices()}
            for k in [k for k in self.devstate if k not in active]:      # reported while it was being removed
                self.devstate.pop(k)
                self.clear_topics(k)
            for dev in self.devices():
                st = self.dstate(dev["id"])
                if dev["sleepy"] and st.get("online") and now - (st.get("ts") or 0) > SLEEPY_TIMEOUT:
                    self.set_online(dev, False)
            for b in self.ble.values():
                if b.get("online") and now - (b.get("ts") or 0) > BLE_TIMEOUT:
                    b["online"] = False
                    if b.get("active"):
                        self.publish(b["id"] + "/online", False)
            for a in [a for a, b in self.ble.items() if not b.get("active") and not self.ble_cfg(a) and now - (b.get("ts") or 0) > (48 * 3600 if now - self.long.get("until", 0) < 12 * 3600 else 3600)]:
                self.ble.pop(a)
            for m in [m for m, v in self.discovered.items() if now - v.get("seen", 0) > 48 * 3600]:
                self.discovered.pop(m)
            lost = any(d["mac"] and now - self.dstate(d["id"]).get("offline_since", now) > 600 for d in self.devices() if not d["sleepy"])
            every = float(self.cfg.get("autoscan_h") or 0) * 3600
            due = every and (now - self.last_scan > every or (lost and now - self.last_scan > 1800))
            if due and not (self.scan_thread and self.scan_thread.is_alive()):
                self.last_scan = now
                self.scan_thread = threading.Thread(target=self.auto_scan, name="scan", daemon=True)
                self.scan_thread.start()
            days = float(self.cfg.get("catalog_days") or 0)
            if now >= self.catalog_at and not (self.catalog_thread and self.catalog_thread.is_alive()):
                self.catalog_at = now + 3600
                last = self.catalog_info
                if days and now - last["checked"] > days * 86400 and now - last["tried"] > 86400:
                    self.catalog_thread = threading.Thread(target=self.auto_catalog, name="catalog", daemon=True)
                    self.catalog_thread.start()
            if now >= self.backup_check_at and not (self.backup_thread and self.backup_thread.is_alive()):
                self.backup_check_at = now + 3600
                self.backup_thread = threading.Thread(target=self._auto_backup, name="backup", daemon=True)
                self.backup_thread.start()

    def _auto_backup(self):
        try:
            BK.auto_all(read_json(CFG_FILE, {}) or {}, device_snapshot)
        except Exception as e:  # noqa: BLE001
            LOG.warning("Automatisches Backup: %s", e)

    def write_state(self):
        if not self.state_dirty:
            return
        self.state_dirty = False
        with self.lock:
            for k, v in self.devstate.items():
                v["tid"] = self.tids.get(k, k)
            st = {"ts": time.time(), "mqtt": self.connected, "broker": "%s:%s" % (self.broker["host"], self.broker["port"]),
                  "devices": self.devstate, "ble": self.ble, "zigbee": list(self.zigbee.values()), "z2m": self.z2m_info,
                  "discovered": list(self.discovered.values()), "ws_error": self.ws_error, "coiot_error": self.coiot_error,
                  "longscan": {"started": self.long.get("started", 0), "until": self.long.get("until", 0)} if self.long else None,
                  "catalog_new": sum(len(self.catalog_info["new"][g]) for g in ("devices", "blu", "components")) + bool(self.catalog_info["new"]["api"]),
                  "catalog_busy": bool(self.catalog_thread and self.catalog_thread.is_alive()),
                  "scanning": bool(self.scan_thread and self.scan_thread.is_alive())}
            text = json.dumps(st, ensure_ascii=False, default=str)
        try:
            write_text_atomic(STATE_FILE, text)
        except OSError as e:
            LOG.warning("state.json nicht schreibbar: %s", e)

    def run(self):
        os.makedirs(QUEUE_DIR, exist_ok=True)
        lockf = open(os.path.join(DATADIR, "daemon.lock"), "w")
        if fcntl:
            try:
                fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                LOG.error("Daemon läuft bereits")
                return 1
        with open(os.path.join(DATADIR, "daemon.pid"), "w") as f:
            f.write(str(os.getpid()))

        def stop(*_):
            self.stopping = True
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)

        LOG.info("Shelly Manager startet (%d Geräte)", len(self.cfg["devices"]))
        self.mqtt_start()
        self.ble_ids()
        threading.Thread(target=self.coiot_loop, name="coiot", daemon=True).start()
        threading.Thread(target=self.ws_server, name="ws-server", daemon=True).start()
        threading.Thread(target=self.mdns_loop, name="mdns", daemon=True).start()
        threading.Thread(target=self.long_loop, name="longscan", daemon=True).start()
        last_hb = last_cfg = last_state = 0
        errors = 0
        while not self.stopping:
            now = time.time()
            try:
                self.process_queue()
                if now - last_cfg >= 2:
                    last_cfg = now
                    self.reload_config()
                    self.periodic()
                    self.gateway_tick(now)
                if now - last_state >= 2 or now < last_state:
                    last_state = now
                    if int(now) % 20 < 2:
                        self.state_dirty = True     # fresh timestamp for the web UI
                    self.write_state()
                errors = 0
            except Exception as e:  # noqa: BLE001 - never let one bad cycle kill the daemon
                errors += 1
                LOG.exception("Fehler in der Hauptschleife: %s", e)
                if errors > 50:
                    LOG.error("Zu viele Fehler in Folge - Daemon beendet sich (Watchdog startet neu)")
                    break
                time.sleep(1)
            if now - last_hb >= 10 and errors == 0:
                last_hb = now
                try:
                    with open(HEARTBEAT, "w") as f:
                        f.write(str(int(now)))
                except OSError:
                    pass
            time.sleep(0.1)
        LOG.info("Shelly Manager wird beendet")
        self.stopping = True
        for w in self.workers.values():
            w.stop()
        self.state_dirty = True
        self.write_state()
        self.mqtt_stop()
        return 0


def note_event(entry, path):
    """Pulse topics seen so far (for the copy list in the web UI)"""
    ev = entry.setdefault("events", [])
    if path not in ev and len(ev) < 60:
        ev.append(path)
        ev.sort()


def worker_key(d):
    return d.get("cfg_ip"), d["mac"], d["password"], d["user"], d["enabled"], d["sleepy"]


def applicable(action, values):
    """for 'all': only devices that have the addressed component"""
    a = action.split("/")[0]
    if a in ("on", "off"):
        return any(k.endswith("/output") for k in values)
    if a in ("open", "close", "stop"):
        return any(k.startswith("cover/") for k in values)
    return True


# --------------------------------------------------------------------------
# Zigbee2MQTT helpers
# --------------------------------------------------------------------------
def z2m_safe(name):
    return bool(name) and not re.search(r"[#+]", name)


def z2m_props(exposes):
    out = set()
    for e in exposes:
        if isinstance(e, dict):
            if e.get("property"):
                out.add(e["property"])
            out |= z2m_props(e.get("features") or [])
    return out


def flatten_z2m(d, prefix=""):
    out = {}
    for k, v in d.items():
        k = slug(k)
        if not k or k in ("action", "update") or v is None:
            continue
        if isinstance(v, dict):
            out.update(flatten_z2m(v, prefix + k + "/"))
        elif isinstance(v, str) and v.upper() in ("ON", "OFF") and k.startswith("state"):
            out[prefix + k] = v.upper() == "ON"
        elif isinstance(v, (bool, int, float, str)):
            out[prefix + k] = v
    return out


def z2m_body(action, payload):
    """Normalised command -> Zigbee2MQTT /set payload. Channel 1..n = state_l1 ..."""
    text = str(payload if payload is not None else "").strip()
    if action == "raw":
        body = payload if isinstance(payload, dict) else json.loads(text)
        if not isinstance(body, dict):
            raise ValueError("JSON-Objekt erwartet")
        return body
    if action.startswith("set/"):
        prop = action[4:]
        if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", prop):
            raise ValueError("Ungültige Eigenschaft")
        n = CM.to_number(text)
        return {prop: (int(n) if n == int(n) else n) if n is not None else text}
    if action.split("/")[0] == "switch" and "/" in action and action.split("/")[1].isdigit() and action.split("/")[1] != "0":
        return {"state_l" + action.split("/")[1]: CM.onoff(text).upper()}
    kind, _ch, v, timer = CM.parse(action, payload, {"light/0/output": 1} if action.split("/")[0] in ("brightness", "color", "loxcolor", "ct") else {})
    body = {}
    if kind == "cover":
        if v["op"] == "position":
            return {"position": int(v["pos"])}
        return {"state": v["op"].upper()}
    if kind == "thermostat":
        if v.get("op") == "target":
            return {"occupied_heating_setpoint": v["target"]}
        raise ValueError("Für Zigbee nur target")
    if v.get("op") in ("on", "off", "toggle"):
        body["state"] = v["op"].upper()
    if "brightness" in v:
        body["brightness"] = int(round(v["brightness"] * 2.54))
    if "red" in v:
        body["color"] = {"r": v["red"], "g": v["green"], "b": v["blue"]}
    if "ct" in v:
        body["color_temp"] = int(1000000 / v["ct"])
    if timer:
        body["on_time"] = int(timer)
    if not body:
        raise ValueError("Unbekannte Aktion: %s" % action)
    return body


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def set_loglevel(level):
    LOG.setLevel(getattr(logging, str(level or "INFO").upper(), logging.INFO))


def setup_logging(daemon=False):
    os.makedirs(LOGDIR, exist_ok=True)
    os.makedirs(DATADIR, exist_ok=True)
    # only the daemon rotates the file: other processes would keep writing into the renamed one
    h = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=512 * 1024 if daemon else 0, backupCount=1 if daemon else 0, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    LOG.addHandler(h)
    set_loglevel(load_config().get("loglevel"))


def queue_job(dev, action, payload):
    os.makedirs(QUEUE_DIR, exist_ok=True)
    p = os.path.join(QUEUE_DIR, "%.6f_%d.json" % (time.time(), os.getpid()))
    write_json_atomic(p[:-5] + ".job", {"dev": dev, "action": action, "payload": payload, "ts": time.time()})
    os.replace(p[:-5] + ".job", p)


def cli_dev(args):
    cfg = load_config()
    dev = next((d for d in apply_ipmap(cfg["devices"]) if d["id"] == slug(args.dev)), None)
    if not dev:
        raise ValueError("Gerät '%s' unbekannt" % args.dev)
    return dev


def cli_gen2(args):
    dev = cli_dev(args)
    if dev["gen"] < 2:
        raise ValueError("Diese Funktion gibt es erst ab Gen2")
    return dev


def cli_scan(args):
    cfg = load_config()
    started = time.time()

    def progress(done, total, found, running=True, error=""):
        write_json_atomic(SCAN_FILE, {"running": running, "done": done, "total": total, "found": found, "nets": nets,
                                      "ts": time.time(), "started": started, "error": error})
    nets = []
    try:
        if args.filter:
            hosts, nets = SC.parse_networks(args.filter), [args.filter]
        else:
            hosts, nets = SC.scan_hosts(cfg["scan_networks"])
        if not hosts:
            raise SC.ScanError("Kein Netzwerk gefunden – bitte in den Einstellungen angeben")
        progress(0, len(hosts), [])
        found = SC.scan(hosts, progress=progress)
        progress(len(hosts), len(hosts), found, False)
        queue_job("plugin", "__scan_done", "")
        return {"ok": True, "found": found, "nets": nets, "hosts": len(hosts)}
    except Exception as e:  # noqa: BLE001
        progress(0, 0, [], False, str(e))
        return {"ok": False, "error": str(e)}


def cli_send(args):
    if args.dev.startswith(("zb_", "ble_", "zigbee")) or args.dev == "all":
        queue_job(args.dev, args.cmd, args.payload)
        return {"ok": True, "result": "an Dienst übergeben"}
    dev = cli_dev(args)
    state = read_json(STATE_FILE, {}) or {}
    vals = ((state.get("devices") or {}).get(dev["id"]) or {}).get("values") or {}
    res = execute(dev, args.cmd, args.payload, vals)
    if args.cmd == "update":
        queue_job(dev["id"], "__ota", "")
    if dev["gen"] < 2:
        queue_job(dev["id"], "__poll", "")      # Gen1 does not push: let the daemon read the new state at once
    return {"ok": True, "result": res}


def cli_ble_discover(args):
    """Pairing search on a gateway: collect device_discovered events over an own WebSocket"""
    dev = cli_gen2(args)
    secs = max(10, min(90, args.seconds))
    ws = net.WebSocket.connect(dev["ip"])
    found = {}
    try:
        frame = {"id": 1, "src": "loxberry-ble-%d" % os.getpid(), "method": "BTHome.StartDeviceDiscovery", "params": {"duration": secs}}
        ws.send(json.dumps(frame))
        end, authed = time.time() + secs + 8, False
        while time.time() < end:
            msg = ws.recv(3)
            if not msg:
                continue
            m = json.loads(msg)
            err = m.get("error")
            if isinstance(err, dict):
                if err.get("code") == 401 and dev["password"] and not authed:
                    authed = True
                    frame["auth"] = G2.ws_auth(err.get("message"), dev["password"])
                    ws.send(json.dumps(frame))
                    continue
                if err.get("code") in (404, -114):
                    raise ValueError("Dieses Gerät unterstützt keine BTHome-Komponenten (nur Gen2 Pro, Gen3, Gen4; nicht im Zigbee-Modus)")
                raise ValueError(str(err.get("message")))
            if m.get("method") != "NotifyEvent":
                continue
            for e in (m.get("params") or {}).get("events") or []:
                if e.get("event") == "device_discovered":
                    dd = e.get("device") or {}
                    a = BT.norm_addr(dd.get("addr"))
                    if len(a) == 12:
                        found[a] = {"addr": dd.get("addr"), "name": dd.get("local_name") or "", "rssi": dd.get("rssi"),
                                    "encrypted": bool(dd.get("encrypted")), "model_id": (dd.get("shelly_mfdata") or {}).get("model_id")}
                elif e.get("event") == "discovery_done":
                    end = 0
    finally:
        ws.close()
    known = {BT.norm_addr((c.get("config") or {}).get("addr")) for c in G2.components(dev)}
    for a, f in found.items():
        f["known"] = a in known
    return {"ok": True, "found": sorted(found.values(), key=lambda x: -(x["rssi"] or -999))}


def cli_ble_add(args):
    dev = cli_gen2(args)
    addr = BT.norm_addr(args.addr)
    if len(addr) != 12:
        raise ValueError("Ungültige Adresse")
    pretty = ":".join(addr[i:i + 2] for i in range(0, 12, 2))
    conf = {"addr": pretty}
    if args.name:
        conf["name"] = args.name
    if args.key:
        key = BT.norm_addr(args.key)
        if len(key) != 32:
            raise ValueError("Der Schlüssel muss 32 Hex-Zeichen haben")
        conf["key"] = key
    key = (G2.rpc(dev, "BTHome.AddDevice", {"config": conf}) or {}).get("added") or ""
    added = add_sensors(dev, key, pretty)
    return {"ok": True, "added": key, "sensors": added}


def add_sensors(dev, key, addr):
    """Create a sensor component for every object the gateway has received from the device"""
    cid = int(key.split(":")[1])
    added = []
    for _ in range(8):                         # objects are known after the first advertisement
        objs = (G2.rpc(dev, "BTHomeDevice.GetKnownObjects", {"id": cid}) or {}).get("objects") or []
        for o in objs:
            if o.get("component") or o.get("obj_id") in (0, 0x3A, 0x3C, 0xF0, 0xF1, 0xF2, 0x65, None):
                continue
            try:
                G2.rpc(dev, "BTHome.AddSensor", {"config": {"addr": addr, "obj_id": o["obj_id"], "idx": o.get("idx") or 0}})
                added.append(BT.sensor_key(o["obj_id"], o.get("idx") or 0))
            except net.NetError as e:
                LOG.info("AddSensor %s: %s", o, e)
        if objs:
            break
        time.sleep(2)
    return added


def cli_ble(args):
    a = args.action
    if a == "ble-discover":
        return cli_ble_discover(args)
    if a == "ble-add":
        return cli_ble_add(args)
    dev = cli_gen2(args)
    if a == "ble-sensors":                     # complete missing sensors of an already added device
        return {"ok": True, "sensors": add_sensors(dev, args.key, ":".join(re.findall("..", BT.norm_addr(args.addr))))}
    if a == "ble-remove":
        comp, cid = args.key.split(":")
        addr = BT.norm_addr(args.addr)
        if comp == "bthomedevice":
            for c in G2.components(dev):       # sensors first, otherwise they stay behind as orphans
                if str(c.get("key")).startswith("bthomesensor:") and BT.norm_addr((c.get("config") or {}).get("addr")) == addr:
                    try:
                        G2.rpc(dev, "BTHome.DeleteSensor", {"id": int(c["key"].split(":")[1])})
                    except net.NetError:
                        pass
            G2.rpc(dev, "BTHome.DeleteDevice", {"id": int(cid)})
        elif comp == "blutrv":
            G2.rpc(dev, "BluTrv.Delete", {"id": int(cid)})
        return {"ok": True}
    if a == "ble-trv-pair":
        G2.rpc(dev, "BLE.StartBluTrvAssociations", {"duration": 60})
        return {"ok": True}
    if a == "ble-script":
        if args.type == "remove":
            return {"ok": True, "result": G2.script_remove(dev)}
        if args.type == "status":
            s = G2.script_find(dev)
            return {"ok": True, "installed": bool(s), "running": bool(s and s.get("running"))}
        return {"ok": True, "result": G2.script_install(dev)}
    return {"ok": False, "error": "unbekannte Aktion %s" % a}


def cli_zigbee(args):
    dev = cli_gen2(args)
    if args.type == "status":
        out = {"ok": True, "status": G2.rpc(dev, "Zigbee.GetStatus"), "config": G2.rpc(dev, "Zigbee.GetConfig")}
        return out
    if args.type == "join":
        G2.rpc(dev, "Zigbee.StartNetworkSteering")
        return {"ok": True, "result": "Suche nach Zigbee-Netz gestartet – am Koordinator das Anlernen erlauben."}
    r = G2.rpc(dev, "Zigbee.SetConfig", {"config": {"enable": args.type == "on"}}) or {}
    if r.get("restart_required"):
        G2.rpc(dev, "Shelly.Reboot")
    return {"ok": True, "result": "Zigbee %s%s" % ("eingeschaltet" if args.type == "on" else "ausgeschaltet",
                                                    " – Gerät startet neu." if r.get("restart_required") else ".")}


def cli_connect(args):
    """Configure the push connection of a (battery) device to this plugin"""
    cfg = load_config()
    dev = cli_dev(args)
    host = args.filter or SC.local_ip(dev["ip"].split(":")[0])
    if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", host):
        raise ValueError("Adresse des LoxBerry unbekannt")
    other = ""
    if args.type != "force":
        if dev["gen"] >= 2:
            try:
                w = G2.rpc(dev, "Ws.GetConfig") or {}
                other = w.get("server") if w.get("enable") else ""
            except G2.RpcError:
                pass
        else:
            other = G1.coiot_peer(dev)
        if other and other.split("//")[-1].split("/")[0].split(":")[0] != host:
            return {"ok": False, "ask": True, "error": "Das Gerät meldet sich bereits bei %s. Diese Einstellung wird ersetzt." % other}
    if dev["gen"] >= 2:
        if not int(cfg["ws_port"] or 0):
            raise ValueError("WebSocket-Port ist in den Einstellungen deaktiviert")
        reboot = G2.ws_setup(dev, "ws://%s:%s/" % (host, cfg["ws_port"]))
        return {"ok": True, "result": "Gerät meldet jetzt an ws://%s:%s/%s" % (host, cfg["ws_port"], " (startet neu)" if reboot else "")}
    G1.coiot_setup(dev, "%s:%d" % (host, G1.COIOT_PORT))
    G1.get(dev, "/reboot")
    return {"ok": True, "result": "CoIoT sendet jetzt an %s:%d (Gerät startet neu)" % (host, G1.COIOT_PORT)}


def native_template(dev, rows, port):
    """Inputs for the notifications the Shelly sends itself; true/false is converted to 1/0 by the correction values"""
    from xml.sax.saxutils import quoteattr as qa
    def dq(s):                                          # always "..." (quoteattr would switch to '...')
        return '"%s"' % s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    metas = load_config()["meta"]

    def own(key):
        m = metas.get(key) if isinstance(metas, dict) else None
        return m if isinstance(m, dict) else {}

    # templates always carry the original names; friendly names are a matter of the UI
    m = own("s_" + (dev["mac"] or dev["id"]))
    orig = (str(m.get("oname") or "") or ("%s %s" % (dev["product"] or dev["model"] or "Shelly", dev["mac"][-4:])).strip()) if m.get("alias") else dev["name"]

    def title(r):
        name = r.get("name")
        if r.get("addr") and own("b_" + r["addr"]).get("alias"):
            name = r.get("oname") or r["addr"]
        return "%s %s" % (name or orig, r["k"])

    xml = ['<?xml version="1.0" encoding="utf-8"?>',
           '<VirtualInUdp Title=%s Comment="LoxBerry Shelly Manager" Address="" Port="%d">' % (qa("Shelly %s direkt" % orig), port)]
    for r in rows:
        press = r["v"] is None
        low, high, to = (102, 116, 1) if r.get("bool") else (0, 100, 100)
        xml.append('\t<VirtualInUdpCmd Title=%s Comment="" Address="" Check=%s Signed="true" Analog="%s" SourceValLow="%d" DestValLow="0" '
                   'SourceValHigh="%d" DestValHigh="%d" DefVal="0" MinVal="-2147483648" MaxVal="2147483647"/>'
                   % (qa(title(r)), dq(r["check"]), "false" if press else "true", low, high, to))
    return {"name": "VIU_Shelly_direkt_%s.xml" % slug(dev["id"]), "content": "\r\n".join(xml + ["</VirtualInUdp>"]) + "\r\n"}


def short_version(v):
    """20230913-112003/v1.14.0-gcb84623 -> 1.14.0"""
    m = re.search(r"v?(\d+\.\d+\.\d+(?:-?(?:beta|rc)\d*)?)", str(v or ""))
    return m.group(1) if m else str(v or "")[:40]


def mq_leaf(cfg, dev, naming, used):
    """last part of the topic prefix: device id of the manufacturer or the friendly name; unique"""
    st = ((read_json(STATE_FILE, {}) or {}).get("devices") or {}).get(dev["id"]) or {}
    host = st.get("host") or dev.get("host") or ""
    leaf = slug(dev["name"]) if naming == "name" else slug(host)
    leaf = leaf or slug(host) or slug(dev["mac"]) or dev["id"]
    if leaf in used:
        leaf = "%s_%s" % (leaf[:30], slug(dev["mac"])[-4:] or dev["id"][:6])
    used.add(leaf)
    return leaf


SUBS_FILE = os.path.join(os.path.dirname(CFG_FILE), "mqtt_subscriptions.cfg")         # read by the gateway of the LoxBerry


def read_subs():
    try:
        with open(SUBS_FILE, encoding="utf-8") as f:
            return [x.strip() for x in f if x.strip()]
    except OSError:
        return []


def write_subs(cfg, topics):
    """file for the gateway V1; only written when something changed"""
    if topics == read_subs():
        return
    tmp = SUBS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("".join(t + "\n" for t in topics))
    os.replace(tmp, SUBS_FILE)
    LOG.info("Abonnements: %d Topics", len(topics))


SYSDIR = os.path.join(LBHOME, "config", "system")
SYNC_FILE = os.path.join(DATADIR, "mq_sync.json")           # {"1"|"2": last common state with the gateway, "prefix": {device: topic prefix}, "snap": [...]}
SYNC_LOCK = threading.Lock()


def remember_prefix(found):
    """topic prefixes of the Shellys: needed to recognise their topics in the gateway"""
    with sync_lock():
        mem = read_json(SYNC_FILE, {}) or {}
        old = MC._map(mem.get("prefix"))
        new = dict(old, **{k: v.strip("/") for k, v in found.items() if v and v.strip("/")})
        moved = {k: (old[k], v) for k, v in new.items() if k in old and old[k] != v}
        if new != old:
            swap = lambda t, a, b: b + t[len(a):] if t.startswith(a + "/") else t  # noqa: E731
            snap = [next((swap(t, a, b) for a, b in moved.values() if t.startswith(a + "/")), t) for t in mem.get("snap") or []]
            write_json_atomic(SYNC_FILE, dict(mem, prefix=new, snap=snap))
            raw = read_json(CFG_FILE, None) if moved else None
            sel = MC._map(MC._map(MC._map(raw).get("mq_subs")).get("sel")).get("shelly")
            if isinstance(sel, dict):
                for k, (a, b) in moved.items():
                    if isinstance(sel.get(k), dict):
                        sel[k] = {swap(str(x), a, b): swap(str(t), a, b) for x, t in sel[k].items()}
                write_json_atomic(CFG_FILE, raw)
                LOG.info("MQTT-Topics geändert: %s", ", ".join("%s -> %s" % m for m in moved.values()))


class sync_lock:
    """one process at a time (daemon and web interface)"""
    def __enter__(self):
        SYNC_LOCK.acquire()
        self.f = None
        try:
            os.makedirs(DATADIR, exist_ok=True)
            self.f = open(os.path.join(DATADIR, "mq_sync.lock"), "w")
            if fcntl:
                fcntl.flock(self.f, fcntl.LOCK_EX)
        except OSError as e:
            LOG.debug("mq_sync.lock: %s", e)

    def __exit__(self, *_):
        if self.f:
            self.f.close()
        SYNC_LOCK.release()


def gw_version():
    return GW.version(read_json(GENERAL_JSON, {}))


def gw_mtimes():
    out = []
    for p in (GW.path_of(SYSDIR, gw_version()), CFG_FILE, GENERAL_JSON):
        try:
            out.append(os.stat(p).st_mtime_ns)
        except OSError:
            out.append(0)
    return out


def gw_sync(explicit=False):
    """compare the subscriptions with the gateway. -> {"topics", "ver", "error", ...}"""
    with sync_lock():
        cfg, ver = load_config(), gw_version()
        topics = MC.sub_topics(cfg, friendly_ids(cfg))
        if topics is None:                                  # nothing chosen yet
            return {"topics": read_subs(), "ver": ver, "error": "", "active": False}
        mem = read_json(SYNC_FILE, None)
        if mem is None and os.path.exists(SYNC_FILE):
            return {"topics": topics, "ver": ver, "error": "Der Abgleich-Speicher ist nicht lesbar", "active": False}
        mem, state = mem or {}, read_json(STATE_FILE, {}) or {}
        # everything: the state of a daemon that just started is not complete yet, base keeps the rest
        try:
            r = GW.run(cfg, friendly_ids(cfg), state, SYSDIR, ver, mem.get(str(ver)), MC._map(mem.get("prefix")), mem.get("snap") or [], explicit,
                       os.path.join(DATADIR, "gateway_original_v%d.json" % ver))
        except (GW.GatewayError, OSError) as e:
            if ver == 1:
                write_subs(cfg, topics)                     # the gateway reads this file by itself
            return {"topics": topics, "ver": ver, "error": str(e), "active": False}
        if r["subs"] is not None:
            raw = read_json(CFG_FILE, None)
            if isinstance(raw, dict):
                raw["mq_subs"] = r["subs"]
                write_json_atomic(CFG_FILE, raw)
        if r["mem"] != mem.get(str(ver)):
            write_json_atomic(SYNC_FILE, dict(mem, **{str(ver): r["mem"]}))
        write_subs(cfg, [])                                 # now in the list of the gateway itself
        if r["added"] or r["removed"] or r["subs"] is not None:
            LOG.info("MQTT-Gateway V%d: %d Abonnements eingetragen, %d entfernt%s", ver, len(r["added"]), len(r["removed"]), ", Auswahl vom Gateway übernommen" if r["subs"] is not None else "")
        return {"topics": r["topics"], "ver": ver, "error": "", "active": True}


def mqtt_send(cfg, topic, payload, listen=()):
    """publish once -> (did the broker hand the message out again?, answers on the topics "listen")"""
    d = mqtt_details(cfg)
    if mqtt is None:
        raise ValueError("python3-paho-mqtt fehlt")
    c = new_mqtt_client("shellymgr-test-%d" % os.getpid())
    if d.get("user"):
        c.username_pw_set(d["user"], d.get("password") or "")
    up, subbed, seen = threading.Event(), threading.Event(), threading.Event()
    c.on_connect = lambda cl, u, f, rc, *x: up.set() if rc == 0 else None
    c.on_subscribe = lambda *x: subbed.set()
    replies, answered = [], threading.Event()

    def got(cl, u, m):
        if m.retain:
            return                                      # an old value, not an answer
        if m.topic == topic:
            if m.payload == payload.encode("utf-8"):
                seen.set()
        elif len(replies) < 8:
            replies.append([m.topic, m.payload.decode("utf-8", "replace")[:6000]])
            answered.set()
    c.on_message = got
    try:
        c.connect(d["host"], int(d["port"]), 10)
        c.loop_start()
        if not up.wait(6):
            raise ValueError("Der MQTT-Broker nimmt die Verbindung nicht an")
        for t in [topic] + [x for x in listen if x]:
            c.subscribe(t, qos=0)
        subbed.wait(2)
        if listen:
            time.sleep(.3)                               # all subscriptions confirmed
        replies.clear()
        c.publish(topic, payload, qos=1).wait_for_publish(5)
        ok = seen.wait(2)
        if listen and answered.wait(3):
            time.sleep(.3)                               # what belongs together
        return ok, list(replies)
    except OSError as e:
        raise ValueError("Der MQTT-Broker ist nicht erreichbar: %s" % e)
    finally:
        c.disconnect()
        c.loop_stop()


def with_password(cfg, dev):
    return dict(dev, password=dev["password"] or cfg["default_password"])


def state_item(ref):
    """Bluetooth/Zigbee device in the state of the daemon"""
    st = read_json(STATE_FILE, {}) or {}
    return next((x for x in list((st.get("ble") or {}).values()) + list(st.get("zigbee") or []) if isinstance(x, dict) and x.get("id") == ref), None)


def mqtt_check(cfg, topic, payload, hint=""):
    """send a message and watch the device it is meant for"""
    devs, sent, listen = [d for d in apply_ipmap(cfg["devices"]) if d["enabled"]], {}, []
    state = (read_json(STATE_FILE, {}) or {}).get("devices") or {}

    def send():
        r = mqtt_send(cfg, topic, payload, listen)
        sent["ok"], sent["replies"] = r if isinstance(r, tuple) else (bool(r), [])

    def result(v):
        return {"ok": True, "result": "Gesendet: %s" % topic, "delivered": sent.get("ok", False), "replies": sent.get("replies") or [], "verify": v}
    base = cfg["topic"] + "/cmd/"
    if topic.startswith(base):
        ref, _, action = topic[len(base):].partition("/")
        if ref not in ("all", "*"):
            listen.append("%s/%s/#" % (cfg["topic"], ref))          # values the plugin publishes for this device
        if ref.startswith(("zb_", "ble_")):
            x = state_item(ref)
            if not x:
                send()
                return result({"state": "unknown", "why": "Gerät unbekannt", "items": [], "dev": ""})
            ts0 = x.get("ts") or 0
            v = VF.watch(lambda: dict((state_item(ref) or {}).get("values") or {}), lambda vals: VF.plugin_intent(action, payload, vals), send, secs=12, step=.7)
            if v["state"] == "unknown":                # Zigbee: the report of the device after the command counts
                end = time.time() + 6
                while time.time() < end:
                    y = state_item(ref) or {}
                    if (y.get("ts") or 0) > ts0:
                        old, new = x.get("values") or {}, y.get("values") or {}
                        ch = [{"k": k, "before": old.get(k), "now": new[k]} for k in sorted(new) if new[k] != old.get(k) and k not in ("rssi", "linkquality")][:4]
                        v = {"state": "ok" if ch else "reported", "why": "Das Gerät hat sich nach dem Befehl gemeldet", "items": ch}
                        break
                    time.sleep(.7)
            return result(dict(v, dev=ref))
        r = slug(ref)
        dev = next((d for d in devs if (state.get(d["id"]) or {}).get("tid") == r), None) or next((d for d in devs if d["id"] == r or (d["mac"] and d["mac"] == norm_mac(ref))), None)
        if not dev:
            send()
            return result({"state": "unknown", "why": "Der Befehl gilt für mehrere Geräte" if ref.lower() in ("all", "*") else "Das Topic gehört zu keinem deiner Geräte", "items": [], "dev": ""})
        err0 = (state.get(dev["id"]) or {}).get("last_error") or ""
        d = with_password(cfg, dev)
        v = VF.watch(lambda: VF.read(d), lambda vals: VF.plugin_intent(action, payload, vals), send, secs=9)
        if v["state"] == "no":
            now = ((read_json(STATE_FILE, {}) or {}).get("devices") or {}).get(dev["id"]) or {}
            err = now.get("last_error") or ""
            v["why"] = err if err and err != err0 else "Läuft der Dienst des Plugins und ist er mit dem Broker verbunden?"
        return result(dict(v, dev=dev["id"]))
    if topic.endswith("/rpc") or re.search(r"/command(/|$)|/set$", topic):                # topics of the Shellys
        found = []

        def one(x):
            try:
                p = MC.get(x)["prefix"]
                if p and topic.startswith(p + "/"):
                    found.append((x, p))
            except (net.NetError, ValueError, AttributeError):
                pass
        first = [d for d in devs if d["id"] == hint]
        for group in (first, [d for d in devs if d["id"] != hint and not d["sleepy"]]):
            if not found:
                run_all(one, [with_password(cfg, d) for d in group], 8)
        if found:
            dev, p = found[0]
            try:
                who = json.loads(payload).get("src") if topic.endswith("/rpc") else ""
            except (ValueError, AttributeError):
                who = ""
            listen.append("%s/rpc" % who if who and not re.search(r"[#+\s]", str(who)) else p + "/#")
            v = VF.watch(lambda: VF.read(dev), lambda vals: VF.topic_intent(dev["gen"], topic[len(p) + 1:], payload), send, secs=6)
            if v["state"] == "no" and not v["why"]:
                v["why"] = "Ist MQTT in diesem Shelly eingerichtet und verbunden?"
            return result(dict(v, dev=dev["id"]))
    send()
    return result({"state": "unknown", "why": "Das Topic gehört zu keinem deiner Geräte", "items": [], "dev": ""})


LONG = 6000                                                  # characters of an answer shown in a test


def http_check(cfg, url):
    """call a URL; when it belongs to one of the devices, watch whether the command took effect"""
    url = ACT.check_url(url, 2)
    host = (urllib.parse.urlsplit(url).netloc.rpartition("@")[2]).lower()
    host = host[:-3] if host.endswith(":80") else host
    state, dev = (read_json(STATE_FILE, {}) or {}).get("devices") or {}, None
    for d in apply_ipmap(cfg["devices"]):
        st = state.get(d["id"]) or {}
        names = [x for x in (d["ip"], st.get("ip"), st.get("host") and st["host"] + ".local", d.get("host") and d["host"] + ".local") if x]
        if host in [str(x).lower() for x in names]:
            dev = with_password(cfg, d)
            break
    if not dev or dev["sleepy"]:
        return ACT.test(url, LONG)
    res, fail = {}, []

    def send():
        try:
            res.update(ACT.test(url, LONG))
        except ValueError as e:
            fail.append(e)
        return bool(res.get("good"))
    v = VF.watch(lambda: VF.read(dev), lambda vals: VF.http_intent(url), send, secs=5)
    if fail:
        raise fail[0]
    if dev["gen"] < 2:
        queue_job(dev["id"], "__poll", "")
    return dict(res, verify=dict(v, dev=dev["id"]))


def mq_rows(cfg, dev):
    m = MC.get(dev)
    prefix = m["prefix"]
    if not prefix.strip("/"):
        raise ValueError("In diesem Shelly ist kein MQTT-Topic eingestellt (Einstellungen → MQTT der Shellys)")
    remember_prefix({dev["id"]: prefix})
    vals = ((read_json(STATE_FILE, {}) or {}).get("devices") or {}).get(dev["id"], {}).get("values") or {}
    rows = MC.rows_gen2(prefix, G2.rpc(dev, "Shelly.GetStatus")) if dev["gen"] >= 2 else MC.rows_gen1(prefix, vals or G1.flatten(G1.status(dev), dev["model"]))
    return m, prefix, rows, vals


def mq_snapshot(cfg):
    """all values of all Shellys (gateway V2 knows no wildcards)"""
    out = set()

    def one(d):
        try:
            out.update(r["sub"] + ("|" + r["path"] if r.get("path") else "") for r in mq_rows(cfg, d)[2])
        except (net.NetError, ValueError, AttributeError):
            pass
    run_all(one, [d for d in apply_ipmap(cfg["devices"]) if d["enabled"] and not d["sleepy"]])
    if not out:
        raise ValueError("Kein Shelly erreichbar, bei dem MQTT eingerichtet ist")
    return sorted(out)


def cli_mqtt(args):
    """MQTT settings of the Shellys themselves; test messages"""
    cfg = load_config()
    if args.action == "mqtt-test":
        a = read_json(args.file, {}) or {}
        topic, payload = MC.valid_publish(a.get("topic"), a.get("payload"))
        return mqtt_check(cfg, topic, payload, str(a.get("dev") or ""))
    if args.action in ("mqtt-subs", "mqtt-subs-set"):
        if args.action == "mqtt-subs-set":
            t, s = MC.sub_topics(cfg, friendly_ids(cfg)), MC._map(cfg["mq_subs"])
            if t is not None and not t:
                raise ValueError("Bitte mindestens einen Wert anhaken")
            if gw_version() == 2 and s.get("mode") == "all" and s.get("src") == "shelly":
                snap = mq_snapshot(cfg)
                with sync_lock():
                    write_json_atomic(SYNC_FILE, dict(read_json(SYNC_FILE, {}) or {}, snap=snap))
        r = gw_sync(args.action == "mqtt-subs-set")
        gw = read_json(os.path.join(SYSDIR, "mqttgateway.json"), {})
        info = MC.gateway_info(gw)
        p = str(MC._map(MC._map(read_json(GENERAL_JSON, {})).get("Mqtt")).get("Udpinport") or "").strip()     # LoxBerry 2.2+: port of the gateway
        if p.isdigit() and 0 < int(p) < 65536:
            info["udpin"] = int(p)
        if r["ver"] == 2:
            info["manual"] = []                             # V2 ignores wildcards
            info["use"] = info["use"] or ("http" if isinstance(gw, dict) and gw else "")
        return dict(info, ok=True, topics=r["topics"], ver=r["ver"], error=r["error"], active=r["active"], subs=load_config()["mq_subs"])
    devs = [d for d in apply_ipmap(cfg["devices"]) if d["enabled"]]
    if args.action == "mqtt-list":
        d, out = mqtt_details(cfg), {}

        def one(x):
            try:
                out[x["id"]] = MC.get(x)
            except (net.NetError, ValueError, AttributeError) as e:
                out[x["id"]] = {"error": str(e), "asleep": bool(x["sleepy"])}
        run_all(one, devs)
        remember_prefix({k: v.get("prefix") or "" for k, v in out.items()})
        host = "" if str(d["host"]).lower() in ("localhost", "127.0.0.1", "") else d["host"]
        return {"ok": True, "devices": dict(out), "broker": {"host": host, "port": d["port"], "user": d.get("user") or "", "haspw": bool(d.get("password"))},
                "base": cfg["mq_base"]}
    if args.action == "mqtt-set":
        a = read_json(args.file, {}) or {}
        if a.get("lbauth"):                            # login of the LoxBerry broker: never passes through the browser
            d = mqtt_details(cfg)
            a.update(user=d.get("user") or "", password=d.get("password") or "")
        o, out, used = MC.check(a), {}, set()
        wanted = [x for x in devs if x["id"] in (a.get("devices") or [])]
        if not wanted:
            raise ValueError("Bitte mindestens ein Gerät anhaken")
        leafs = {x["id"]: mq_leaf(cfg, x, o.get("naming"), used) for x in wanted}

        def one(x):
            try:
                out[x["id"]] = dict(MC.apply(x, o, leafs[x["id"]]), ok=True)
            except (net.NetError, ValueError) as e:
                out[x["id"]] = {"ok": False, "error": str(e)}
        run_all(one, wanted)
        remember_prefix({k: v.get("prefix") or "" for k, v in out.items() if v.get("ok")})        # subscriptions follow the new topics
        return {"ok": True, "results": dict(out)}
    dev = cli_dev(args)                                # mqtt-rows
    m, prefix, rows, vals = mq_rows(cfg, dev)
    return {"ok": True, "prefix": prefix, "enable": m["enable"], "rows": rows, "cmds": MC.commands(dev["gen"], prefix, vals)}


def run_all(fn, items, secs=25):
    ts = [threading.Thread(target=fn, args=(x,), daemon=True) for x in items]
    for t in ts:
        t.start()
    end = time.time() + secs
    for t in ts:
        t.join(max(0.1, end - time.time()))


def fw_all(args):
    """all Shellys at once: fw-check-all -> who has a newer stable version; fw-all -> start these updates"""
    cfg = load_config()
    devs = [with_password(cfg, d) for d in apply_ipmap(cfg["devices"]) if d["enabled"]]
    res, lock = {"ok": True, "update": [], "current": [], "skip": [], "fail": [], "started": []}, threading.Lock()
    if args.action == "fw-all":
        a = read_json(args.file, {}) or {}
        want = {str(k): str(v or "")[:40] for k, v in (a.get("ids") or {}).items()} if isinstance(a.get("ids"), dict) else {}
        devs = [d for d in devs if d["id"] in want]
        if not devs:
            raise ValueError("Keine Geräte ausgewählt")

    def one(d):
        item = {"id": d["id"], "name": d["name"]}
        try:
            if d["sleepy"]:
                raise LookupError("Batteriegerät – nur einzeln, solange es wach ist")
            if not d["ip"]:
                raise LookupError("keine Adresse bekannt")
            if args.action == "fw-check-all":
                info = fw_info(d)
                item.update(current=info.get("current") or "", to=info["stable"])
                key = "update" if info["stable"] else "current"
            else:
                fw_start(d, "stable", "", want[d["id"]])
                item["to"], key = want[d["id"]], "started"
        except LookupError as e:
            item["why"], key = str(e), "skip"
        except (net.NetError, ValueError, OSError) as e:
            item["why"], key = str(e), "fail"
        with lock:
            res[key].append(item)
    run_all(one, devs, 45)
    done = {x["id"] for k in ("update", "current", "skip", "fail", "started") for x in res[k]}
    res["fail"] += [{"id": d["id"], "name": d["name"], "why": "keine Antwort"} for d in devs if d["id"] not in done]
    for k in ("update", "current", "skip", "fail", "started"):
        res[k].sort(key=lambda x: x["name"].lower())
    if res["started"]:
        LOG.info("Update gestartet für %d Geräte: %s", len(res["started"]), ", ".join(x["name"] for x in res["started"]))
    return res


def fw_info(dev):
    """installed version, stable and beta update, alternative firmware"""
    out = {"ok": True, "gen": dev["gen"], "stable": "", "beta": "", "alt": []}
    if dev["gen"] >= 2:
        out["current"] = (G2.rpc(dev, "Shelly.GetDeviceInfo") or {}).get("ver") or ""
        r = G2.rpc(dev, "Shelly.CheckForUpdate", timeout=20) or {}
        for k in ("stable", "beta"):
            out[k] = str((r.get(k) or {}).get("version") or "")[:40] if isinstance(r.get(k), dict) else ""
        for app, a in (r.get("alt") or {}).items() if isinstance(r.get("alt"), dict) else []:
            if isinstance(a, dict):
                v = next((a[k].get("version") for k in ("stable", "beta") if isinstance(a.get(k), dict)), "")
                out["alt"].append({"app": str(app)[:40], "name": str(a.get("name") or app)[:80], "desc": str(a.get("desc") or "")[:160], "version": str(v or "")[:40]})
        return out
    try:
        G1.get(dev, "/ota/check")
        time.sleep(2)
    except net.NetError:
        pass                                        # older firmware
    r = G1.get(dev, "/ota") or {}
    out["current"] = short_version(r.get("old_version"))
    out["stable"] = short_version(r.get("new_version")) if r.get("has_update") else ""
    out["beta"] = short_version(r.get("beta_version")) if r.get("beta_version") and r.get("beta_version") != r.get("old_version") else ""
    return out


def fw_start(dev, stage, url, to):
    if dev["gen"] >= 2:
        G2.rpc(dev, "Shelly.Update", {"url": url} if url else {"stage": stage}, timeout=20)
    else:
        G1.get(dev, "/ota?" + G1.urllib.parse.urlencode({"url": url} if url else {"update" if stage == "stable" else "beta": "true"}))
    queue_job(dev["id"], "__ota", "-" if url else to)


def cli_firmware(args):
    """which firmware the device offers; install the stable or beta version, or one from an own address"""
    if args.action in ("fw-check-all", "fw-all"):
        return fw_all(args)
    dev = cli_dev(args)
    if args.action == "fw-list":
        return fw_info(dev)
    a = read_json(args.file, {}) or {}
    stage, url, to = a.get("stage"), "", str(a.get("to") or "")[:40]
    if stage not in ("stable", "beta", "url"):
        raise ValueError("Unbekannte Firmware-Auswahl")
    if stage == "url":
        url, to = ACT.check_url(a.get("url"), 2), ""
    fw_start(dev, stage, url, to)
    return {"ok": True, "result": "Update gestartet – das dauert ein paar Minuten."}


def cli_actions(args):
    """Actions (webhooks) stored in the device itself"""
    if args.action == "action-test":
        a = read_json(args.file, {}) or {}
        return dict(http_check(load_config(), a.get("url")) if a.get("verify") else ACT.test(a.get("url")), ok=True)
    dev = cli_dev(args)
    if args.action == "action-list":
        return dict(ACT.listing(dev, {b["addr"]: b["name"] for b in load_config()["ble"] if b["name"]}), ok=True)
    if args.action == "action-add":
        a = read_json(args.file, None)
        if not isinstance(a, dict):
            raise ValueError("Ungültige Daten")
        ACT.add(dev, a)
        return {"ok": True, "result": "Action im Shelly gespeichert"}
    if args.type not in ("on", "off", "delete"):
        raise ValueError("Unbekannte Aktion")
    ACT.change(dev, args.key, args.type)
    return {"ok": True, "result": {"on": "Action eingeschaltet", "off": "Action ausgeschaltet", "delete": "Action gelöscht"}[args.type]}


PENDING_FILE = os.path.join(DATADIR, "pending_names.json")                # names to be written when the device is reachable
UDP_TAKEN = {7070, 7071, 7090, 7091, 7700, 7777, 11883, 11884}      # never suggested: Miniserver, MQTT gateway
UDP_FILE = os.path.join(DATADIR, "udp_ports.json")                        # last known targets (devices that are asleep or offline)


def split_dst(dst):
    m = re.fullmatch(r"(?:udp://)?([^:/]+):(\d+)/?", str(dst or ""))
    return (m.group(1), int(m.group(2))) if m else None


def udp_users(cfg, devices):
    """{(ip, port): [{"id", "name"}]}: everything known to send to a UDP port of a Miniserver"""
    users = {}
    names = {d["id"]: d["name"] for d in cfg["devices"]}
    for did, x in devices.items():
        key = split_dst(x.get("dst"))
        if key and did in names:
            users.setdefault(key, []).append({"id": did, "name": names[did]})
    gw = (read_json(os.path.join(LBHOME, "config", "system", "mqttgateway.json"), {}) or {}).get("Main") or {}
    try:
        gwport = int(gw.get("udpport") or 11883)
    except (TypeError, ValueError):
        gwport = 11883
    for n in miniservers():
        ip = resolve_miniserver(n)
        if ip and not any(u["id"] == "__mqtt" for u in users.get((ip, gwport), [])):
            users.setdefault((ip, gwport), []).append({"id": "__mqtt", "name": "MQTT-Gateway"})
    return users


def loxone_ports(cfg):
    """ports of the virtual UDP inputs in the Loxone project: {(ip, port): [title]}"""
    out = {}
    for ip, ports in (cfg["loxone_ports"].items() if isinstance(cfg["loxone_ports"], dict) else []):
        for p, titles in (ports.items() if isinstance(ports, dict) else []):
            if str(p).isdigit():
                out[(ip, int(p))] = [str(t) for t in titles] if isinstance(titles, list) else []
    return out


def udp_survey(cfg):
    """ask all Shellys for their UDP target (parallel); sleeping ones: last known"""
    out, known = {}, read_json(UDP_FILE, {}) or {}

    def one(d):
        if d["sleepy"] and d["gen"] >= 2:
            try:
                out[d["id"]] = dict(udp_state(d), awake=True)
            except (net.NetError, ValueError):
                out[d["id"]] = {"asleep": True, "dst": known.get(d["mac"] or d["id"], ""), "listen": 0}
        elif d["sleepy"]:
            out[d["id"]] = {"error": "sleepy", "dst": known.get(d["mac"] or d["id"], "")}
        elif d["gen"] < 2:
            try:
                peer = G1.coiot_peer(d)
            except (net.NetError, ValueError):
                peer = known.get(d["mac"] or d["id"], "")
            out[d["id"]] = {"error": "gen1", "dst": peer}
        else:
            try:
                out[d["id"]] = udp_state(d)
            except (net.NetError, ValueError) as e:
                out[d["id"]] = {"error": str(e), "dst": known.get(d["mac"] or d["id"], "")}
    devs = [d for d in apply_ipmap(cfg["devices"]) if d["enabled"]]
    ts = [threading.Thread(target=one, args=(d,), daemon=True) for d in devs]
    for t in ts:
        t.start()
    for t in ts:
        t.join(15)
    out = dict(out)
    new = dict(known, **{d["mac"] or d["id"]: out[d["id"]]["dst"] for d in devs if d["id"] in out})
    if new != known:
        try:
            write_json_atomic(UDP_FILE, new)
        except OSError as e:
            LOG.debug("udp_ports: %s", e)
    return out


def other_ports(others):
    """ports of other plugins that send to a Miniserver: {(ip, port): [name]}; no Miniserver given = all of them"""
    out, ips = {}, [ip for ip in (resolve_miniserver(n) for n in miniservers()) if ip]
    for k in others:
        if k["side"] != "miniserver" or k["source"] in ("Loxone", "MQTT-Gateway"):
            continue                                    # Loxone: never suggested anyway; gateway: in udp_users
        for ip in [k["ms"]] if k["ms"] else ips:
            n = "%s: %s" % (k["source"], k["what"])
            if n not in out.setdefault((ip, k["port"]), []):
                out[(ip, k["port"])].append(n)
    return out


def port_check(cfg, devices, others=()):
    """-> (duplicates, used ports per Miniserver)"""
    users, lox, dup, used = udp_users(cfg, devices), loxone_ports(cfg), [], {}
    for key, names in other_ports(others).items():
        users.setdefault(key, []).extend({"id": "__plugin", "name": n} for n in names)
    for (ip, port), u in sorted(users.items()):
        used.setdefault(ip, set()).add(port)
        if len(u) > 1:
            dup.append({"ms": ip, "port": port, "names": sorted(x["name"] for x in u)})
    for (ip, port), titles in sorted(lox.items()):
        used.setdefault(ip, set()).add(port)
        if len(titles) > 1:
            dup.append({"ms": ip, "port": port, "names": titles, "loxone": True})
    return dup, {k: sorted(v) for k, v in used.items()}


def udp_state(dev):
    """rpc_udp settings of one device: where it sends its notifications, on which port it listens"""
    u = (G2.rpc(dev, "Sys.GetConfig", timeout=5) or {}).get("rpc_udp") or {}
    return {"dst": u.get("dst_addr") or "", "listen": u.get("listen_port") or 0}


ROWS_FILE = os.path.join(DATADIR, "udp_rows.json")          # patterns of battery devices, usable while they sleep


def remember_rows(dev_id, rows):
    known = read_json(ROWS_FILE, {}) or {}
    if [r["check"] for r in known.get(dev_id) or []] != [r["check"] for r in rows]:      # seldom: SD card
        known[dev_id] = rows
        try:
            write_json_atomic(ROWS_FILE, known)
        except OSError as e:
            LOG.debug("udp_rows: %s", e)


def native_rows(cfg, dev):
    """everything the device sends itself"""
    src = (G2.rpc(dev, "Shelly.GetDeviceInfo") or {}).get("id") or ""
    try:
        comps = G2.components(dev)
    except net.NetError:
        comps = []                                  # older firmware
    status = dict(G2.rpc(dev, "Shelly.GetStatus") or {})
    for c in comps:
        if c.get("key") and c["key"] not in status:
            status[c["key"]] = c.get("status") or {}
    names, onames = {b["addr"]: b["name"] for b in cfg["ble"] if b["name"]}, {}
    for c in comps:
        if str(c.get("key")).startswith(("bthomedevice", "blutrv")):
            onames[BT.norm_addr((c.get("config") or {}).get("addr") or "")] = (c.get("config") or {}).get("name") or ""
            names.setdefault(BT.norm_addr((c.get("config") or {}).get("addr") or ""), (c.get("config") or {}).get("name") or "")
    rows = G2.udp_rows(src, status, comps)
    keep = []
    for r in rows:
        c = r.pop("cfg")
        if c.get("addr"):
            r["addr"] = BT.norm_addr(c["addr"])
            r["name"], r["oname"] = names.get(r["addr"]) or c["addr"], onames.get(r["addr"]) or ""
            if r["k"].endswith("/value") and isinstance(c.get("obj_id"), int):
                r["k"] = BT.sensor_key(c["obj_id"], c.get("idx") or 0)
            elif r["k"].startswith(("bthome", "blutrv")):
                r["k"] = r["k"].split("/", 2)[-1]
        keep.append(dict(r, more=True) if re.match(r"button[234]/|button1/[dtl]", r["k"]) else r)      # rarely needed
    if dev["sleepy"]:
        remember_rows(dev["id"], keep)
    return keep


def cli_udp(args):
    """UDP notifications of the Shellys (Gen2+) straight to the Miniserver"""
    cfg = load_config()
    ms = resolve_miniserver(cfg["udp_ms"])
    if args.action == "udp-list":
        out = udp_survey(cfg)
        others = UP.known_ports(LBHOME, "shellymgr")
        dup, used = port_check(cfg, out, others)
        known, names = list(others), {d["id"]: d["name"] for d in cfg["devices"]}
        for did, x in sorted(out.items()):
            key = split_dst(x.get("dst"))
            if key and did in names:
                known.append({"port": key[1], "ms": key[0], "side": "miniserver", "source": "Shelly Manager", "what": "Shelly " + names[did]})
        for (ip, p), t in sorted(loxone_ports(cfg).items()):
            known.append({"port": p, "ms": ip, "side": "miniserver", "source": "Loxone-Projekt", "what": "virtueller UDP-Eingang " + (", ".join(t) or "(ohne Namen)")})
        known.sort(key=lambda k: (k["port"], k["source"], k["what"]))
        # an own port per Shelly: existing inputs often search for "apower": without naming the device
        lox = {}
        for (ip, p), t in loxone_ports(cfg).items():
            lox.setdefault(ip, {})[p] = t
        return {"ok": True, "ms": ms, "devices": out, "duplicates": dup, "used": used, "taken": sorted(UDP_TAKEN), "loxone": lox, "known": known[:400],
                "miniservers": [{"id": n, "name": m["name"], "ip": resolve_miniserver(n)} for n, m in sorted(miniservers().items())]}
    dev = cli_gen2(args)
    if args.action == "udp-values":
        try:
            keep, dst = native_rows(cfg, dev), udp_state(dev)["dst"]
        except (net.NetError, ValueError) as e:
            keep = (read_json(ROWS_FILE, {}) or {}).get(dev["id"])
            if not dev["sleepy"] or not keep:
                raise ValueError("Das Batteriegerät schläft – bitte aufwecken (Taste drücken) und sofort noch einmal versuchen.") if dev["sleepy"] else ValueError(str(e))
            dst = (read_json(UDP_FILE, {}) or {}).get(dev["mac"] or dev["id"]) or ""
        if args.type != "template":
            return {"ok": True, "rows": keep}
        port = re.search(r":(\d+)$", dst)
        if not port:
            raise ValueError("Zuerst den UDP-Port in diesem Shelly freigeben")
        return dict(native_template(dev, keep, int(port.group(1))), ok=True)
    dst = None
    if args.type == "on":
        ms = args.host or ms
        if not re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}", ms) or any(int(x) > 255 for x in ms.split(".")):
            raise ValueError("Ungültige Empfänger-IP")
        if not re.fullmatch(r"\d{1,5}", args.key) or not 1 <= int(args.key) <= 65535:
            raise ValueError("Ungültiger UDP-Port")
        key = (ms, int(args.key))
        dst = "%s:%d" % key
        # no port twice on one Miniserver
        others = [u["name"] for u in udp_users(cfg, udp_survey(cfg)).get(key, []) if u["id"] != dev["id"]]
        if others:
            raise ValueError("Port %d wird an %s schon verwendet von: %s. Bitte einen anderen Port wählen." % (key[1], ms, ", ".join(others)))
    r = G2.rpc(dev, "Sys.SetConfig", {"config": {"rpc_udp": {"dst_addr": dst}}}) or {}
    if udp_state(dev)["dst"] != (dst or ""):
        raise ValueError("Das Gerät hat die Einstellung nicht übernommen")
    known = read_json(UDP_FILE, {}) or {}
    known[dev["mac"] or dev["id"]] = dst or ""
    try:
        write_json_atomic(UDP_FILE, known)
    except OSError as e:
        LOG.debug("udp_ports: %s", e)
    return {"ok": True, "restart": bool(r.get("restart_required")),
            "result": "Shelly sendet jetzt an %s" % dst if dst else "UDP im Shelly ausgeschaltet"}


def device_name(dev):
    """name stored in the device ("" = none)"""
    if dev["gen"] >= 2:
        return ((G2.rpc(dev, "Sys.GetConfig", timeout=5) or {}).get("device") or {}).get("name") or ""
    return G1.get(dev, "/settings").get("name") or ""


def write_device_name(dev, name):
    """Settings -> Device name of the Shelly. Returns the previous name."""
    name = str(name or "").strip()
    while len(name.encode("utf-8")) > 63:           # limit of the firmware
        name = name[:-1]
    prev = device_name(dev)
    if prev != name:
        if dev["gen"] >= 2:
            G2.rpc(dev, "Sys.SetConfig", {"config": {"device": {"name": name or None}}})
        else:
            G1.get(dev, "/settings?" + G1.urllib.parse.urlencode({"name": name}))
    return prev


def wanted_name(cfg, dev):
    """friendly name, or the original one when the user went back to it"""
    m = cfg["meta"].get("s_" + (dev["mac"] or dev["id"])) if isinstance(cfg["meta"], dict) else None
    m = m if isinstance(m, dict) else {}
    return str(m.get("oname") or "") if m.get("orig") and "oname" in m else dev["name"]


def set_pending(dev_id, on):
    p = read_json(PENDING_FILE, {}) or {}
    if bool(p.get(dev_id)) != on:
        p.pop(dev_id, None)
        if on:
            p[dev_id] = int(time.time())
        write_json_atomic(PENDING_FILE, p)


def cli_name_set(args):
    """write the friendly name into the device; when it sleeps or is offline the daemon does it later"""
    dev, name = cli_dev(args), ""
    name = wanted_name(load_config(), dev)
    try:
        prev = write_device_name(dev, name)
    except net.AuthError:
        raise
    except net.NetError:
        set_pending(dev["id"], True)
        return {"ok": True, "pending": True, "result": "Das Gerät ist gerade nicht erreichbar – der Name wird eingetragen, sobald es sich meldet."}
    set_pending(dev["id"], False)
    queue_job(dev["id"], "__names", "")
    return {"ok": True, "prev": prev, "result": "Name im Shelly eingetragen: %s" % (name or "(ohne)")}


def cli_names_write(args):
    """Store the friendly names of the plugin in the Shelly itself"""
    dev = cli_dev(args)
    done, failed = 1, []
    if dev["gen"] >= 2:
        G2.rpc(dev, "Sys.SetConfig", {"config": {"device": {"name": dev["name"]}}})
    else:
        G1.get(dev, "/settings?" + G1.urllib.parse.urlencode({"name": dev["name"]}))
    for c, n in sorted(dev["channels"].items()):
        comp, cid = c.split("/")
        try:
            if dev["gen"] >= 2:
                if comp not in G2.NAMED:
                    raise ValueError("nicht unterstützt")
                G2.rpc(dev, G2.NAMED[comp] + ".SetConfig", {"id": int(cid), "config": {"name": n}})
            elif comp == "switch":
                G1.get(dev, "/settings/relay/%s?" % cid + G1.urllib.parse.urlencode({"name": n}))
            else:
                raise ValueError("nicht unterstützt")
            done += 1
        except (ValueError, net.NetError) as e:
            failed.append("%s (%s)" % (n, e))
    return {"ok": True, "result": "%d Name(n) im Shelly gespeichert%s" % (done, ", nicht möglich: " + ", ".join(failed) if failed else "")}


def cli_probe(args):
    r = SC.probe(args.filter.strip(), 4)
    return {"ok": True, "device": r} if r else {"ok": False, "error": "Unter dieser Adresse antwortet kein Shelly (Batteriegeräte vorher aufwecken)"}


def cli_raw(args):
    dev = cli_dev(args)
    if dev["gen"] >= 2:
        m = {"status": "Shelly.GetStatus", "settings": "Shelly.GetConfig", "info": "Shelly.GetDeviceInfo", "methods": "Shelly.ListMethods"}[args.type or "status"]
        return {"ok": True, "data": G2.rpc(dev, m)}
    return {"ok": True, "data": G1.get(dev, {"status": "/status", "settings": "/settings", "info": "/shelly"}.get(args.type or "status", "/shelly"))}


def cli_backup(args):
    a = args.action
    cfg = read_json(CFG_FILE, {}) or {}
    kind = "full" if args.type == "full" else "config"
    if a == "backup":                       # new backup as download file
        name, data = BK.create(kind, device_snapshot)
        os.makedirs(BK.BACKUP_DIR, exist_ok=True)
        BK.cleanup_downloads()
        path = os.path.join(BK.BACKUP_DIR, "download_" + name)
        with open(path, "wb") as fh:
            fh.write(data)
        return {"ok": True, "path": path, "name": name}
    if a == "backups":
        return {"ok": True, "backups": BK.list_backups(), "target": BK.target_info(cfg)}
    if a == "backup-path":
        return {"ok": True, "path": BK.target_backup_path(cfg, args.name) if args.src == "target" else BK.backup_path(args.name)}
    if a == "backup-delete":
        BK.delete_backup(args.name)
        return {"ok": True}
    if a == "backup-targets":
        return {"ok": True, "targets": BK.list_storages(), "storage_dir": BK.STORAGE_DIR}
    if a == "backup-target-test":
        return dict(BK.test_target(args.file), ok=True)
    if a == "backup-target-now":
        return {"ok": True, "file": BK.target_now(cfg, args.type or None, device_snapshot), "path": cfg.get("backup_target")}
    if a == "backup-inspect":
        m = BK.inspect(args.file)
        m.pop("entries", None)
        return dict(m, ok=True)
    if a == "restore":
        if args.src == "target":
            path = BK.target_backup_path(cfg, args.name)
        else:
            path = args.file if args.file and os.path.isabs(args.file) else BK.backup_path(args.name)
        res = BK.restore(path, "config" if args.type == "config" else "all")
        return {"ok": True, "restored": len(res["restored"]), "kind": res["manifest"].get("kind"),
                "created": res["manifest"].get("created")}
    return {"ok": False, "error": "unbekannte Aktion %s" % a}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action")
    for o in ("dev", "cmd", "payload", "filter", "name", "file", "type", "src", "addr", "key", "host"):
        ap.add_argument("--" + o, default="")
    ap.add_argument("--seconds", type=int, default=30)
    args = ap.parse_args()
    setup_logging(args.action == "daemon")
    if args.action == "daemon":
        return Daemon().run()
    try:
        a = args.action
        if a == "scan":
            res = cli_scan(args)
        elif a == "send":
            res = cli_send(args)
        elif a == "probe":
            res = cli_probe(args)
        elif a == "raw":
            res = cli_raw(args)
        elif a == "connect":
            res = cli_connect(args)
        elif a.startswith("ble-"):
            res = cli_ble(args)
        elif a == "zigbee":
            res = cli_zigbee(args)
        elif a == "name-set":
            res = cli_name_set(args)
        elif a == "names-write":
            res = cli_names_write(args)
        elif a in ("udp-list", "udp-values", "udp-set"):
            res = cli_udp(args)
        elif a == "miniservers":
            res = {"ok": True, "miniservers": miniservers()}
        elif a in ("catalog-get", "catalog-check", "catalog-apply"):
            if a == "catalog-check":
                catalog_check()
            elif a == "catalog-apply":
                catalog_apply()
            if a != "catalog-get":
                queue_job("plugin", "__catalog", "")
            res = {"ok": True, "catalog": catalog_status()}
        elif a in ("mqtt-list", "mqtt-set", "mqtt-rows", "mqtt-test", "mqtt-subs", "mqtt-subs-set"):
            res = cli_mqtt(args)
        elif a == "gw-clean":                           # uninstall
            GW.clean(SYSDIR, gw_version(), (read_json(SYNC_FILE, {}) or {}).get(str(gw_version())))
            res = {"ok": True}
        elif a in ("fw-list", "fw-install", "fw-check-all", "fw-all"):
            res = cli_firmware(args)
        elif a in ("action-list", "action-add", "action-set", "action-test"):
            res = cli_actions(args)
        elif a == "longscan":
            hours = max(0, min(LONGSCAN_MAX_H, int(args.key or 0)))
            queue_job("plugin", "__longscan", str(hours))
            res = {"ok": True, "result": "Langzeitsuche läuft für %d Stunden" % hours if hours else "Langzeitsuche beendet"}
        elif a == "template" and args.type == "in_shelly":
            args.action, args.type = "udp-values", "template"
            res = cli_udp(args)
        elif a == "template":
            raise ValueError("Unbekannte Vorlage")
        elif a.startswith(("backup", "restore")):
            res = cli_backup(args)
        elif a == "mqtt-info":
            d = mqtt_details(load_config())
            res = {"ok": True, "host": d["host"], "port": d["port"], "user": d.get("user") or ""}
        else:
            res = {"ok": False, "error": "unbekannte Aktion %s" % a}
    except (ValueError, net.NetError, BK.BackupError, SC.ScanError, KeyError) as e:
        res = {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        LOG.exception("CLI %s", args.action)
        res = {"ok": False, "error": str(e)}
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
