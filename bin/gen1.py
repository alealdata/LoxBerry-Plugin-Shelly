# -*- coding: utf-8 -*-
"""Shelly generation 1 (ESP8266): HTTP REST API + CoIoT. Values use the same names as generation 2+."""
import json
import re
import struct
import urllib.parse

import net

SLEEPY = {"SHHT-1", "SHWT-1", "SHDW-1", "SHDW-2", "SHSM-01", "SHBTN-1", "SHBTN-2"}
MODELS = {
    "SHSW-1": "1", "SHSW-PM": "1PM", "SHSW-L": "1L", "SHSW-21": "2", "SHSW-25": "2.5", "SHSW-44": "4Pro",
    "SHPLG-1": "Plug", "SHPLG2-1": "Plug E", "SHPLG-S": "Plug S", "SHPLG-U1": "Plug US", "SHIX3-1": "i3",
    "SHEM": "EM", "SHEM-3": "3EM", "SHUNI-1": "Uni", "SHDM-1": "Dimmer", "SHDM-2": "Dimmer 2",
    "SHRGBW2": "RGBW2", "SHBLB-1": "Bulb", "SHVIN-1": "Vintage", "SHBDUO-1": "Duo", "SHCB-1": "Duo RGBW",
    "SHHT-1": "H&T", "SHWT-1": "Flood", "SHDW-1": "Door/Window", "SHDW-2": "Door/Window 2", "SHSM-01": "Smoke",
    "SHGS-1": "Gas", "SHMOS-01": "Motion", "SHMOS-02": "Motion 2", "SHBTN-1": "Button1", "SHBTN-2": "Button1",
    "SHTRV-01": "TRV", "SHAIR-1": "Air", "SHSEN-1": "Sense", "SHSPOT-1": "Spot", "SHCL-255": "Bulb RGBW",
}
EVENTS = {"S": "single_push", "SS": "double_push", "SSS": "triple_push", "L": "long_push",
          "SL": "short_long_push", "LS": "long_short_push"}
ROLLER = {"open": "opening", "close": "closing", "stop": "stopped"}


def is_sleepy(model):
    return model in SLEEPY


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def flatten(status, model=""):
    """/status -> {'switch/0/output': True, ...}"""
    o = {}

    def put(k, v):
        if v is not None:
            o[k] = v

    st = status or {}
    meters, relays, rollers = st.get("meters") or [], st.get("relays") or [], st.get("rollers") or []
    lights = st.get("lights") or []
    for i, r in enumerate(relays):
        put("switch/%d/output" % i, r.get("ison"))
        put("switch/%d/overpower" % i, r.get("overpower"))
        put("switch/%d/overtemperature" % i, r.get("overtemperature"))
    for i, r in enumerate(rollers):
        put("cover/%d/state" % i, ROLLER.get(r.get("state"), r.get("state")))
        if r.get("positioning", True) and _num(r.get("current_pos")) is not None and r["current_pos"] >= 0:
            put("cover/%d/position" % i, r["current_pos"])
        put("cover/%d/power" % i, r.get("power"))
        put("cover/%d/direction" % i, r.get("last_direction"))
        put("cover/%d/stop_reason" % i, r.get("stop_reason"))
    rgbw_color = model == "SHRGBW2" and st.get("mode", (lights or [{}])[0].get("mode")) == "color"
    ltype = "rgbw" if rgbw_color else "light"
    for i, li in enumerate(lights):
        p = "%s/%d/" % (ltype, i)
        put(p + "output", li.get("ison"))
        put(p + "brightness", li.get("gain") if li.get("mode") == "color" and "gain" in li else li.get("brightness"))
        for a, b in (("red", "red"), ("green", "green"), ("blue", "blue"), ("white", "white"), ("temp", "ct"),
                     ("mode", "mode"), ("effect", "effect"), ("power", "power"), ("overpower", "overpower")):
            put(p + b, li.get(a))
    # assign meters to their channel
    target = "switch" if relays and not rollers else "cover" if rollers else ltype if lights else "pm1"
    count = len(relays) if target == "switch" else len(rollers) if target == "cover" else len(lights)
    for i, m in enumerate(meters):
        if not m.get("is_valid", True) or (model == "SHSW-1" and not m.get("power")):
            continue
        p = "%s/%d/" % (target, i) if i < count else "pm1/%d/" % i
        if p + "power" not in o:
            put(p + "power", m.get("power"))
        if _num(m.get("total")) is not None:
            put(p + "energy", round(m["total"] / 60.0, 2))          # watt minutes -> Wh
    for i, m in enumerate(st.get("emeters") or []):
        if not m.get("is_valid", True):
            continue
        p = "em1/%d/" % i
        for a, b in (("power", "power"), ("reactive", "reactive_power"), ("pf", "pf"), ("voltage", "voltage"),
                     ("current", "current"), ("total", "energy"), ("total_returned", "energy_returned")):
            put(p + b, m.get(a))
    if st.get("emeters") and _num(st.get("total_power")) is not None:
        put("em/0/power", st["total_power"])
    for i, x in enumerate(st.get("inputs") or []):
        if x.get("input") in (0, 1):
            put("input/%d/state" % i, bool(x["input"]))
    if isinstance(st.get("tmp"), dict) and st["tmp"].get("is_valid", True):
        put("temperature/0/tC", st["tmp"].get("tC", st["tmp"].get("value")))
    elif _num(st.get("temperature")) is not None and not isinstance(st.get("tmp"), dict):
        put("sys/device_temp", st["temperature"])
    if isinstance(st.get("hum"), dict) and st["hum"].get("is_valid", True):
        put("humidity/0/rh", st["hum"].get("value"))
    if isinstance(st.get("lux"), dict) and st["lux"].get("is_valid", True):
        put("illuminance/0/lux", st["lux"].get("value"))
        put("illuminance/0/illumination", st["lux"].get("illumination"))
    for k, v in (st.get("ext_temperature") or {}).items():
        if isinstance(v, dict):
            put("temperature/%d/tC" % (100 + int(k)), v.get("tC"))
    for k, v in (st.get("ext_humidity") or {}).items():
        if isinstance(v, dict):
            put("humidity/%d/rh" % (100 + int(k)), v.get("hum"))
    for i, v in enumerate(st.get("adcs") or []):
        put("voltmeter/%d/voltage" % (100 + i), v.get("voltage"))
    bat = st.get("bat") or st.get("batt")
    if isinstance(bat, dict):
        put("devicepower/0/battery", bat.get("value"))
        put("devicepower/0/voltage", bat.get("voltage"))
    put("devicepower/0/external", st.get("charger"))
    sens = st.get("sensor")
    if isinstance(sens, dict) and sens.get("is_valid", True):
        if sens.get("state") in ("open", "close"):
            put("door/0/open", sens["state"] == "open")
        put("motion/0/state", sens.get("motion"))
        if "vibration" in sens:
            put("vibration/0/state", bool(sens["vibration"]))
    if isinstance(st.get("motion"), bool):
        put("motion/0/state", st["motion"])
    if isinstance(st.get("accel"), dict):
        put("door/0/tilt", st["accel"].get("tilt"))
        if st["accel"].get("vibration") in (0, 1):
            put("vibration/0/state", bool(st["accel"]["vibration"]))
    if isinstance(st.get("flood"), bool):
        put("flood/0/alarm", st["flood"])
    if isinstance(st.get("smoke"), bool):
        put("smoke/0/alarm", st["smoke"])
    if isinstance(st.get("gas_sensor"), dict):
        put("gas/0/alarm", st["gas_sensor"].get("alarm_state") not in (None, "none", "unknown"))
        put("gas/0/state", st["gas_sensor"].get("alarm_state"))
    if isinstance(st.get("concentration"), dict):
        put("gas/0/ppm", st["concentration"].get("ppm"))
    for i, t in enumerate(st.get("thermostats") or []):
        p = "thermostat/%d/" % i
        put(p + "position", t.get("pos"))
        put(p + "target_C", (t.get("target_t") or {}).get("value"))
        put(p + "enable", (t.get("target_t") or {}).get("enabled"))
        put(p + "current_C", (t.get("tmp") or {}).get("value"))
        put(p + "window_open", t.get("window_open"))
        put(p + "boost_minutes", t.get("boost_minutes"))
        put(p + "schedule", t.get("schedule"))
    put("wifi/rssi", (st.get("wifi_sta") or {}).get("rssi"))
    put("sys/uptime", st.get("uptime"))
    up = st.get("update") or {}
    put("sys/update", up.get("has_update", st.get("has_update")))
    return {k: v for k, v in o.items() if v is not None}


def input_events(status):
    """{channel: (counter, event)} of all inputs with an event counter"""
    out = {}
    for i, x in enumerate((status or {}).get("inputs") or []):
        if isinstance(x.get("event_cnt"), int):
            out[i] = (x["event_cnt"], EVENTS.get(x.get("event"), ""))
    return out


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def get(dev, path, timeout=6):
    return net.http_json(dev["ip"], path, user=dev.get("user") or "admin", password=dev.get("password") or "",
                         timeout=timeout)


def status(dev):
    return get(dev, "/status")


def _q(path, **params):
    return path + ("?" + urllib.parse.urlencode(params) if params else "")


def request_for(kind, ch, value, model="", timer=None):
    """Normalised command -> URL path. value is a parsed dict from commands.parse()."""
    op = value.get("op")
    if kind == "switch":
        p = {"turn": op}
        if timer:
            p["timer"] = int(timer)
        return _q("/relay/%d" % ch, **p)
    if kind == "cover":
        if op == "position":
            return _q("/roller/%d" % ch, go="to_pos", roller_pos=int(value["pos"]))
        if op == "calibrate":
            return "/roller/%d/calibrate" % ch
        return _q("/roller/%d" % ch, go=op)
    if kind in ("light", "rgb", "rgbw", "cct"):
        p = {}
        if op in ("on", "off", "toggle"):
            p["turn"] = op
        color = "red" in value
        if color:
            for k in ("red", "green", "blue", "white"):
                if k in value:
                    p[k] = int(value[k])
            if model in ("SHBLB-1", "SHCB-1", "SHCL-255"):
                p["mode"] = "color"
        if "brightness" in value:
            p["gain" if color or kind in ("rgb", "rgbw") else "brightness"] = int(value["brightness"])
        if "ct" in value:
            p["temp"] = int(value["ct"])
            if model in ("SHBLB-1", "SHCB-1", "SHCL-255"):
                p["mode"] = "white"
        if "transition" in value:
            p["transition"] = int(value["transition"])
        if timer:
            p["timer"] = int(timer)
        base = "light"
        if model == "SHRGBW2":
            base = "color" if kind in ("rgb", "rgbw") else "white"
        return _q("/%s/%d" % (base, ch), **p)
    if kind == "thermostat":
        if op == "boost":
            return _q("/settings/thermostats/%d" % ch, boost_minutes=int(value["minutes"]))
        if op == "valve":
            return _q("/thermostats/%d" % ch, pos=int(value["pos"]))
        if op == "ext_temp":
            return _q("/ext_t", temp=value["t"])
        if op in ("on", "off"):
            return _q("/settings/thermostats/%d" % ch, target_t_enabled=1 if op == "on" else 0)
        return _q("/settings/thermostats/%d" % ch, target_t_enabled=1, target_t=value["target"])
    if kind == "device":
        if op == "reboot":
            return "/reboot"
        if op == "update":
            return "/ota?update=true"
        if op == "check":
            return "/ota/check"
    raise ValueError("Befehl %s/%s wird von Gen1 nicht unterstützt" % (kind, op))


def names(settings):
    """/settings -> (device name, {"switch/0": name})"""
    ch = {}
    for key, comp in (("relays", "switch"), ("rollers", "cover"), ("lights", "light"), ("emeters", "em1"), ("inputs", "input")):
        for i, x in enumerate(settings.get(key) or []):
            if isinstance(x, dict) and x.get("name"):
                ch["%s/%d" % (comp, i)] = str(x["name"])[:60]
    return str(settings.get("name") or "")[:60], ch


def coiot_peer(dev):
    """unicast target of the CoIoT messages, "" = multicast/off"""
    c = (get(dev, "/settings") or {}).get("coiot") or {}
    peer = str(c.get("peer") or "") if c.get("enabled", True) else ""
    return "" if peer == "mcast" else peer


def coiot_setup(dev, peer):
    return get(dev, _q("/settings", coiot_enable="true", coiot_peer=peer))


# --------------------------------------------------------------------------
# CoIoT (CoAP, UDP 5683, multicast 224.0.1.187)
# --------------------------------------------------------------------------
COIOT_GROUP, COIOT_PORT = "224.0.1.187", 5683
# property ids of CoIoT v2; only used when a battery device is asleep again before /status could be read
COIOT_IDS = {3101: "temperature/0/tC", 3103: "humidity/0/rh", 3106: "illuminance/0/lux", 3108: "door/0/open",
             3109: "door/0/tilt", 3111: "devicepower/0/battery", 3112: "devicepower/0/external",
             6105: "smoke/0/alarm", 6106: "flood/0/alarm", 6107: "motion/0/state", 6110: "vibration/0/state"}
COIOT_BOOL = {3108, 3112, 6105, 6106, 6107, 6110}


def parse_coiot(data):
    try:
        return _parse_coiot(data)
    except (IndexError, struct.error, ValueError, TypeError):          # cut off or foreign packet
        return None


def _parse_coiot(data):
    """UDP datagram -> {"model", "mac", "serial", "values": {id: [value, ..]}} or None"""
    if len(data) < 5 or data[0] >> 6 != 1:
        return None
    pos, number, devid, serial, path = 4 + (data[0] & 0x0F), 0, None, 0, []
    while pos < len(data) and data[pos] != 0xFF:
        delta, length = data[pos] >> 4, data[pos] & 0x0F
        pos += 1
        ext = []
        for x in (delta, length):
            if x == 13:
                x, pos = data[pos] + 13, pos + 1
            elif x == 14:
                x, pos = struct.unpack("!H", data[pos:pos + 2])[0] + 269, pos + 2
            elif x == 15:
                return None
            ext.append(x)
        number += ext[0]
        val = data[pos:pos + ext[1]]
        pos += ext[1]
        if number == 11:
            path.append(val.decode("latin-1"))
        elif number == 3332:
            devid = val.decode("latin-1")
        elif number == 3420 and len(val) == 2:
            serial = struct.unpack("!H", val)[0]
    if not devid or devid.count("#") < 2 or path != ["cit", "s"] or pos >= len(data):
        return None
    model, mac, _ver = devid.split("#")[:3]
    try:
        body = json.loads(data[pos + 1:].decode("utf-8", "replace"))
    except ValueError:
        return None
    values = {}
    for t in body.get("G") or []:
        if isinstance(t, list) and len(t) == 3:
            values[t[1]] = t[2]
    return {"model": model, "mac": re.sub(r"[^0-9A-F]", "", mac.upper()), "serial": serial, "values": values}


def coiot_flat(values):
    out = {}
    for i, name in COIOT_IDS.items():
        if i in values and _num(values[i]) is not None:
            v = values[i]
            if v == 999 or (i in COIOT_BOOL and v not in (0, 1)) or (i == 3109 and v < 0) or (i == 3111 and v < 0):
                continue
            out[name] = bool(v) if i in COIOT_BOOL else v
    return out
