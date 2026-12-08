# -*- coding: utf-8 -*-
"""Shelly generation 2, 3 and 4 (and newer): JSON-RPC over HTTP / WebSocket.

Source: https://shelly-api-docs.shelly.cloud/gen2/
"""
import json
import random
import re

import catalog
import net

SLEEPY_APPS = {"PlusHT", "HTG3", "PlusSmoke", "SmokeG4", "FloodG4", "HTG4"}
APP_NAMES = {"PlusHT": "Plus H&T", "HTG3": "H&T Gen3", "S1G4": "1 Gen4", "BluGw": "BLU Gateway", "BluGwG3": "BLU Gateway Gen3"}
# components that carry no useful values
SKIP = {"cloud", "mqtt", "ws", "ble", "bthome", "script", "ui", "modbus", "knx", "matter", "eth", "plugs_ui",
        "bthomedevice", "bthomesensor", "bthomecontrol", "blutrv", "schedule", "webhook", "kvs", "http", "wifi", "sys", "dali"}
RENAME = {
    "apower": "power", "act_power": "power", "aprt_power": "apparent_power", "current_pos": "position",
    "aenergy/total": "energy", "ret_aenergy/total": "energy_returned", "temperature/tC": "device_temp",
    "total_act_power": "power", "total_aprt_power": "apparent_power", "total_act": "energy", "total_act_ret": "energy_returned",
    "total_act_energy": "energy", "total_act_ret_energy": "energy_returned",
    "battery/percent": "battery", "battery/V": "voltage", "external/present": "external",
    "last_direction": "direction", "flow_rate": "flow",
}
DROP = {"id", "tF", "minute_ts", "timer_started_at", "timer_duration", "move_started_at", "move_timeout", "source",
        "last_updated_ts", "last_update_ts", "started_at", "temperature/tF"}
MAX_PAGES = 60


class RpcError(net.NetError):
    pass


DATADIR = None            # set by the daemon: updates of the device catalogue


def product_name(app, model, gen=0):
    """'S1PMG3' -> '1PM Gen3', 'Plus1PM' -> 'Plus 1PM'"""
    if app in APP_NAMES:
        return APP_NAMES[app]
    cat = catalog.load(DATADIR)
    e = catalog.find(cat, app, gen) if cat["added"] else None
    if e and e["slug"] in cat["added"]:
        return re.sub(r"^Shelly ", "", e["title"]) + (" Gen%d" % e["gen"] if e["gen"] >= 3 and "Gen" not in e["title"] else "")
    m = re.match(r"(.*?)G([3-9])$", app)
    base, gen = (m.group(1), " Gen" + m.group(2)) if m else (app, "")
    base = re.sub(r"^S(?=\d)", "", base) if gen else base
    base = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", base)
    return (base + gen).strip() or model


def is_sleepy(app, gen=0):
    return app in SLEEPY_APPS or bool((catalog.find(catalog.load(DATADIR), app, gen) or {}).get("battery"))


# --------------------------------------------------------------------------
# HTTP RPC
# --------------------------------------------------------------------------
def rpc(dev, method, params=None, timeout=8):
    frame = {"id": random.randint(1, 1000000), "src": "loxberry", "method": method}
    if params:
        frame["params"] = params
    # firmware < 1.0 and >= 1.0 both accept full frames on POST /rpc
    code, text = net.http(dev["ip"], "/rpc", method="POST", body=json.dumps(frame), user="admin",
                          password=dev.get("password") or "", timeout=timeout)
    try:
        r = json.loads(text)
    except ValueError:
        raise RpcError("HTTP %d: %s" % (code, text[:120]), code)
    return result_of(r, code)


def result_of(r, code=0):
    if not isinstance(r, dict):
        raise RpcError("Ungültige Antwort", code)
    err = r.get("error")
    if isinstance(err, dict):
        raise RpcError("%s (%s)" % (err.get("message"), err.get("code")), err.get("code") or code)
    if "result" not in r and code >= 400:
        raise RpcError("%s (%s)" % (r.get("message", "Fehler"), r.get("code", code)), r.get("code") or code)
    return r.get("result")


def ws_auth(challenge, password):
    """auth object for an RPC frame from the 401 error message"""
    ch = json.loads(challenge) if isinstance(challenge, str) else challenge
    nonce = ch.get("nonce")
    cnonce = random.randint(1, 2 ** 31)
    ha1 = net.sha256("admin:%s:%s" % (ch.get("realm"), password))
    ha2 = net.sha256("dummy_method:dummy_uri")
    nc = "1" if isinstance(nonce, int) else "00000001"          # firmware < 2.0: numeric nonce, nc = 1
    auth = {"realm": ch.get("realm"), "username": "admin", "nonce": nonce, "cnonce": cnonce,
            "response": net.sha256("%s:%s:%s:%s:auth:%s" % (ha1, nonce, nc, cnonce, ha2)), "algorithm": "SHA-256"}
    if nc != "1":
        auth["nc"] = nc
    return auth


def components(dev, dynamic_only=True):
    """All (dynamic) components with status and config -> list of {"key","status","config"}"""
    out, offset = [], 0
    for _ in range(MAX_PAGES):
        r = rpc(dev, "Shelly.GetComponents", {"offset": offset, "include": ["status", "config"], "dynamic_only": dynamic_only})
        part = (r or {}).get("components") or []
        out += part
        offset += len(part)
        if not part or offset >= (r.get("total") or 0):
            break
    return out


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------
def merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge(dst[k], v)
        else:
            dst[k] = v
    return dst


def _walk(prefix, obj, out):
    for k, v in obj.items():
        path = "%s/%s" % (prefix, k) if prefix else k
        if k in DROP or path in DROP:
            continue
        if isinstance(v, dict):
            _walk(path, v, out)
        elif isinstance(v, (bool, int, float, str)):
            out[RENAME.get(path, path)] = v
        elif k == "errors" and isinstance(v, list):
            out[path] = ",".join(str(x) for x in v)
        elif k in ("rgb",) and isinstance(v, list) and len(v) == 3:
            out["red"], out["green"], out["blue"] = v


def flatten(status):
    o = {}
    for key, st in (status or {}).items():
        comp, _, cid = key.partition(":")
        if not isinstance(st, dict) or comp in SKIP:
            continue
        vals = {}
        _walk("", st, vals)
        base = {"emdata": "em", "em1data": "em1"}.get(comp, comp)
        for k, v in vals.items():
            o["%s/%s/%s" % (base, cid, k) if cid else "%s/%s" % (base, k)] = v
    wifi, sysst = (status or {}).get("wifi") or {}, (status or {}).get("sys") or {}
    if wifi.get("rssi"):
        o["wifi/rssi"] = wifi["rssi"]
    if "uptime" in sysst:
        o["sys/uptime"] = sysst["uptime"]
    if "available_updates" in sysst:
        o["sys/update"] = bool((sysst.get("available_updates") or {}).get("stable"))
    if "restart_required" in sysst:
        o["sys/restart_required"] = bool(sysst["restart_required"])
    return o


def udp_rows(src, status, comps=()):
    """Loxone patterns for the notifications a device sends itself over UDP (JSON frames with the changed values only)
    -> [{"k", "v", "check"}]; "bool": the check reads the first letter (f = 102 -> 0, t = 116 -> 1); key presses have no value"""
    rows, start = [], '"src":"%s"' % src
    info = {c.get("key"): c.get("config") or {} for c in comps}

    def walk(key, k, obj, path, tags):
        for p, v in obj.items():
            full = path + [p]
            if p in DROP or "/".join(full) in DROP:
                continue
            if isinstance(v, dict):
                walk(key, k, v, full, tags + '\\i"%s"\\i' % p)
                continue
            name = "/".join(full)
            row = {"k": "%s/%s" % (k, RENAME.get(name, name)), "comp": key, "v": v, "cfg": info.get(key) or {}}
            pat = start + tags + '\\i"%s":' % p
            if isinstance(v, bool):
                rows.append(dict(row, check=pat + "\\i\\1", bool=True))
            elif isinstance(v, (int, float)):
                rows.append(dict(row, check=pat + "\\i\\v"))

    for key in sorted(status or {}):
        st, (comp, _, cid) = status[key], key.partition(":")
        if not isinstance(st, dict) or (comp in SKIP and comp not in ("bthomedevice", "bthomesensor", "blutrv")):
            continue
        st = {p: v for p, v in st.items() if p not in ("packet_id", "rpc", "rsv")}
        walk(key, "%s/%s" % ({"emdata": "em", "em1data": "em1"}.get(comp, comp), cid) if cid else comp, st, [], '\\i"%s":\\i' % key)
        if comp in ("input", "bthomedevice"):
            # ..."component":"bthomedevice:200","id":200,"event":"single_push","idx":0,"channel":1  (idx = button)
            for i in range(4 if comp == "bthomedevice" else 0):
                for ev in ("single_push", "double_push", "triple_push", "long_push"):
                    rows.append({"k": "button%s/%s" % (i + 1, ev), "comp": key, "v": None, "cfg": info.get(key) or {},
                                 "check": start + '\\i"%s"\\i\\i"%s","idx":%d\\i' % (key, ev, i)})
        if comp == "input":
            for ev in ("single_push", "double_push", "triple_push", "long_push"):
                rows.append({"k": "%s/%s/%s" % (comp, cid, ev), "comp": key, "v": None, "cfg": info.get(key) or {},
                             "check": start + '\\i"component":"%s"\\i\\i"event":"%s"\\i' % (key, ev)})
    return rows


def has_battery_only(status):
    dp = (status or {}).get("devicepower:0")
    return isinstance(dp, dict) and bool(dp.get("battery")) and not (dp.get("external") or {}).get("present", False)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------
NAMES = {"switch": "Switch", "light": "Light", "rgb": "RGB", "rgbw": "RGBW", "cct": "CCT", "rgbcct": "RGBCCT"}


def request_for(kind, ch, value, timer=None):
    """Normalised command -> (method, params)"""
    op = value.get("op")
    if kind == "switch":
        if op == "toggle" and not timer:
            return "Switch.Toggle", {"id": ch}
        p = {"id": ch, "on": op == "on"}
        if timer:
            p["toggle_after"] = float(timer)
        return "Switch.Set", p
    if kind in NAMES:
        if op == "toggle":
            return NAMES[kind] + ".Toggle", {"id": ch}
        p = {"id": ch}
        if op in ("on", "off"):
            p["on"] = op == "on"
        if "brightness" in value and value["brightness"] > 0:
            p["brightness"] = int(value["brightness"])
        if "red" in value and kind in ("rgb", "rgbw", "rgbcct"):
            p["rgb"] = [int(value["red"]), int(value["green"]), int(value["blue"])]
            if kind == "rgbcct":
                p["mode"] = "rgb"
        if "white" in value and kind == "rgbw":
            p["white"] = int(value["white"])
        if "ct" in value and kind in ("cct", "rgbcct"):
            p["ct"] = int(value["ct"])
            if kind == "rgbcct":
                p["mode"] = "cct"
        if "transition" in value:
            p["transition_duration"] = max(0.5, value["transition"] / 1000.0)
        if timer:
            p["toggle_after"] = float(timer)
        return NAMES[kind] + ".Set", p
    if kind == "cover":
        if op == "position":
            return "Cover.GoToPosition", {"id": ch, "pos": int(value["pos"])}
        if op == "calibrate":
            return "Cover.Calibrate", {"id": ch}
        p = {"id": ch}
        if timer and op in ("open", "close"):
            p["duration"] = float(timer)
        return {"open": "Cover.Open", "close": "Cover.Close", "stop": "Cover.Stop"}[op], p
    if kind == "thermostat":
        if op in ("on", "off"):
            return "Thermostat.SetConfig", {"id": ch, "config": {"enable": op == "on"}}
        if op == "target":
            return "Thermostat.SetConfig", {"id": ch, "config": {"target_C": value["target"]}}
    if kind == "blutrv":
        m, p = {"target": ("TRV.SetTarget", {"target_C": value.get("target")}),
                "valve": ("TRV.SetPosition", {"pos": value.get("pos")}),
                "boost": ("TRV.SetBoost", {"duration": int(value.get("minutes") or 0) * 60}),
                "ext_temp": ("TRV.SetExternalTemperature", {"t_C": value.get("t")})}.get(op, (None, None))
        if op == "boost" and not value.get("minutes"):
            m, p = "TRV.ClearBoost", {}
        if m:
            return "BluTrv.Call", {"id": ch, "method": m, "params": dict(p, id=0)}
    if kind in ("boolean", "number", "enum", "text"):
        return kind.capitalize() + ".Set", {"id": ch, "value": value["value"]}
    if kind == "button":
        return "Button.Trigger", {"id": ch, "event": value.get("value") or "single_push"}
    if kind == "device":
        if op == "reboot":
            return "Shelly.Reboot", None
        if op == "update":
            return "Shelly.Update", {"stage": "stable"}
        if op == "check":
            return "Shelly.CheckForUpdate", None
    raise ValueError("Befehl %s/%s wird nicht unterstützt" % (kind, op))


# --------------------------------------------------------------------------
# BLE gateway script: forwards all BTHome advertisements as NotifyEvent "lb_bthome"
# (also for devices whose firmware has no BTHome component, e.g. Gen2 Plus)
# --------------------------------------------------------------------------
NAMED = dict(NAMES, cover="Cover", input="Input", temperature="Temperature", humidity="Humidity", em="EM", em1="EM1", pm1="PM1",
             voltmeter="Voltmeter", boolean="Boolean", number="Number", text="Text", enum="Enum", button="Button", smoke="Smoke")


def names(config):
    """Shelly.GetConfig -> (device name, {"switch/0": name})"""
    ch = {}
    for key, c in config.items():
        comp, _, cid = key.partition(":")
        if cid.isdigit() and comp not in SKIP and isinstance(c, dict) and c.get("name"):
            ch["%s/%s" % (comp, cid)] = str(c["name"])[:60]
    return str(((config.get("sys") or {}).get("device") or {}).get("name") or "")[:60], ch


SCRIPT_NAME = "loxberry-ble"
SCRIPT_CODE = """// LoxBerry Shelly Manager: BTHome gateway
let last = {}, count = 0;
function cb(ev, res) {
  if (ev !== BLE.Scanner.SCAN_RESULT || !res || !res.service_data || !res.service_data["fcd2"]) return;
  let d = btoa(res.service_data["fcd2"]);
  if (last[res.addr] === d) return;
  if (last[res.addr] === undefined && ++count > 40) { last = {}; count = 1; }
  last[res.addr] = d;
  Shelly.emitEvent("lb_bthome", {addr: res.addr, rssi: res.rssi, data: d, name: res.local_name || ""});
}
function start() {
  if (!BLE.Scanner.isRunning()) BLE.Scanner.Start({duration_ms: BLE.Scanner.INFINITE_SCAN, active: false});
}
BLE.Scanner.Subscribe(cb);
start();
Timer.set(60000, true, start);
"""


def script_find(dev):
    r = rpc(dev, "Script.List") or {}
    for s in r.get("scripts") or []:
        if s.get("name") == SCRIPT_NAME:
            return s
    return None


def script_install(dev):
    """Install/refresh the script and start it. Returns a hint text."""
    hint = ""
    cfg = rpc(dev, "BLE.GetConfig") or {}
    if cfg.get("enable") is False:
        r = rpc(dev, "BLE.SetConfig", {"config": {"enable": True}}) or {}
        if r.get("restart_required"):
            hint = "Bluetooth wurde eingeschaltet – Gerät startet neu."
    s = script_find(dev)
    sid = s["id"] if s else (rpc(dev, "Script.Create", {"name": SCRIPT_NAME}) or {})["id"]
    if s and s.get("running"):
        rpc(dev, "Script.Stop", {"id": sid})
    for i in range(0, len(SCRIPT_CODE), 512):
        rpc(dev, "Script.PutCode", {"id": sid, "code": SCRIPT_CODE[i:i + 512], "append": i > 0})
    rpc(dev, "Script.SetConfig", {"id": sid, "config": {"name": SCRIPT_NAME, "enable": True}})
    if hint:
        rpc(dev, "Shelly.Reboot")
    else:
        rpc(dev, "Script.Start", {"id": sid})
    return hint or "Skript installiert und gestartet."


def script_remove(dev):
    s = script_find(dev)
    if not s:
        return "Kein Skript vorhanden."
    if s.get("running"):
        rpc(dev, "Script.Stop", {"id": s["id"]})
    rpc(dev, "Script.Delete", {"id": s["id"]})
    return "Skript entfernt."


def ws_setup(dev, url):
    """Outbound WebSocket -> plugin (battery devices report on their own)"""
    r = rpc(dev, "Ws.SetConfig", {"config": {"enable": True, "server": url, "ssl_ca": "*"}}) or {}
    if r.get("restart_required"):
        rpc(dev, "Shelly.Reboot")
    return bool(r.get("restart_required"))
