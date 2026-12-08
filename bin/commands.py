# -*- coding: utf-8 -*-
"""Parses Loxone/MQTT commands into a generation independent form: (kind, channel, value dict, timer)."""
import json
import re

OUTPUTS = ("switch", "light", "rgb", "rgbw", "cct", "rgbcct")
KINDS = OUTPUTS + ("cover", "thermostat", "boolean", "number", "enum", "text", "button")


def to_number(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def onoff(v):
    s = str(v).strip().lower()
    if s in ("on", "true", "ein", "an", "yes"):
        return "on"
    if s in ("off", "false", "aus", "no", ""):
        return "off"
    if s in ("toggle", "um"):
        return "toggle"
    n = to_number(s)
    if n is None:
        raise ValueError("Ungültiger Wert: %s" % v)
    return "on" if n else "off"


def clamp(v, lo, hi):
    n = to_number(v)
    if n is None:
        raise ValueError("Zahl erwartet: %s" % v)
    return max(lo, min(hi, n))


def color(v):
    """'#FF8800', 'FF8800', 'r,g,b[,w]' -> dict. Loxone RGB numbers (RRRGGGBBB in %) via lox_color()"""
    s = str(v).strip().lstrip("#")
    if re.fullmatch(r"[0-9A-Fa-f]{6}", s):
        return {"red": int(s[0:2], 16), "green": int(s[2:4], 16), "blue": int(s[4:6], 16)}
    p = re.split(r"[,; ]+", s)
    if len(p) in (3, 4):
        out = dict(zip(("red", "green", "blue", "white"), (int(clamp(x, 0, 255)) for x in p)))
        return out
    raise ValueError("Ungültige Farbe: %s" % v)


def lox_color(v):
    """Loxone analog colour output: BBBGGGRRR in percent, 20bbbtttt = brightness + colour temperature"""
    n = int(clamp(v, 0, 201009999))
    if n >= 200000000:
        n -= 200000000
        b, t = n // 10000, n % 10000
        return {"op": "on" if b else "off", "brightness": min(100, b), "ct": max(2700, min(6500, t))}
    r, g, b = n % 1000, n // 1000 % 1000, n // 1000000
    top = max(r, g, b)
    if not top:
        return {"op": "off"}
    f = 255.0 / top
    return {"op": "on", "red": min(255, round(r * f)), "green": min(255, round(g * f)), "blue": min(255, round(b * f)),
            "brightness": min(100, top)}


def pick_output(values, ch):
    """First switchable component type the device really has for this channel"""
    for k in OUTPUTS:
        if "%s/%d/output" % (k, ch) in values:
            return k
    return "switch"


def parse(action, payload, values=None):
    """action: 'switch/0', 'on', 'cover/0/position', ... -> (kind, ch, value, timer)"""
    values = values or {}
    parts = [p for p in str(action).strip("/").lower().split("/") if p]
    if not parts:
        raise ValueError("Aktion fehlt")
    data = None
    if isinstance(payload, (dict, list)):
        data = payload
    elif str(payload or "").strip()[:1] == "{":
        try:
            data = json.loads(payload)
        except ValueError:
            raise ValueError("Payload ist kein gültiges JSON")
    text = "" if payload is None else str(payload).strip()
    name = parts.pop(0)
    ch = int(parts.pop(0)) if parts and parts[0].isdigit() else None
    sub = parts.pop(0) if parts else ""
    if ch is None and sub.isdigit():
        ch, sub = int(sub), ""
    if parts:
        raise ValueError("Unbekannte Aktion: %s" % action)

    timer = None
    if isinstance(data, dict):
        timer = to_number(data.get("timer")) or None
    elif ";" in text:                           # "1;60" = on for 60 s
        text, t = text.split(";", 1)
        timer = to_number(t) or None
    val = data.get("value", data.get("on", "")) if isinstance(data, dict) else text

    if name in ("reboot", "update", "check"):
        return "device", 0, {"op": name}, None
    c = ch or 0
    out = pick_output(values, c)
    if name in ("on", "off", "toggle"):
        return out, c, {"op": name}, timer
    if name == "power":
        return out, c, {"op": onoff(val)}, timer
    if name in ("brightness", "color", "loxcolor", "ct", "white"):
        kind = out if out != "switch" else "light"
        return (kind, c) + _light(name, val, data) + (timer,)
    if name in ("open", "close", "stop", "calibrate"):
        return "cover", c, {"op": name}, timer
    if name in ("position", "loxposition"):
        return "cover", c, {"op": "position", "pos": _pos(name, val)}, None
    if name in ("target", "boost", "valve", "ext_temp"):
        return "thermostat", c, _thermostat(name, val), None
    if name not in KINDS:
        raise ValueError("Unbekannte Aktion: %s" % action)

    if name in OUTPUTS:
        if sub in ("on", "off", "toggle"):
            return name, c, {"op": sub}, timer
        if sub in ("brightness", "color", "loxcolor", "ct", "white"):
            return (name, c) + _light(sub, val, data) + (timer,)
        if sub and sub not in ("power", "output"):
            raise ValueError("Unbekannte Aktion: %s" % action)
        if name != "switch" and (isinstance(data, dict) or (not sub and (to_number(val) or 0) > 1)):
            return (name, c) + _light("brightness", val, data) + (timer,)
        return name, c, {"op": onoff(val)}, timer
    if name == "cover":
        word = sub or str(val).lower()
        word = {"up": "open", "down": "close", "auf": "open", "zu": "close", "ab": "close"}.get(word, word)
        if word in ("open", "close", "stop", "calibrate"):
            return "cover", c, {"op": word}, timer
        if sub and sub not in ("position", "loxposition"):
            raise ValueError("Unbekannte Aktion: %s" % action)
        return "cover", c, {"op": "position", "pos": _pos(sub, val)}, None
    if name == "thermostat":
        if sub in ("on", "off", "enable"):
            return "thermostat", c, {"op": sub if sub != "enable" else onoff(val)}, None
        return "thermostat", c, _thermostat(sub or "target", val), None
    if name == "boolean":
        op = onoff(val)
        return "boolean", c, {"value": op == "on"}, None
    if name == "number":
        n = to_number(val)
        if n is None:
            raise ValueError("Zahl erwartet")
        return "number", c, {"value": n}, None
    return name, c, {"value": sub if name == "button" and sub else str(val) if name != "button" or str(val) not in ("1", "") else ""}, None


def _pos(name, val):
    p = clamp(val, 0, 100)
    return 100 - p if name == "loxposition" else p      # Loxone: 100 % = closed, Shelly: 100 % = open


def _thermostat(op, val):
    if op == "target":
        return {"op": op, "target": clamp(val, 4, 35)}
    if op == "boost":
        return {"op": op, "minutes": int(clamp(val, 0, 1440))}
    if op == "valve":
        return {"op": op, "pos": int(clamp(val, 0, 100))}
    if op == "ext_temp":
        return {"op": op, "t": clamp(val, -50, 80)}
    raise ValueError("Unbekannte Aktion: %s" % op)


def _light(name, val, data):
    if isinstance(data, dict):
        v = {}
        if "on" in data:
            v["op"] = onoff(data["on"])
        if "brightness" in data:
            v["brightness"] = clamp(data["brightness"], 0, 100)
            v.setdefault("op", "on" if v["brightness"] else "off")
        if "color" in data:
            v.update(color(data["color"]))
        if "white" in data:
            v["white"] = clamp(data["white"], 0, 255)
        if "ct" in data:
            v["ct"] = clamp(data["ct"], 2700, 6500)
        if "transition" in data:
            v["transition"] = clamp(data["transition"], 0, 60000)
        if not v:
            raise ValueError("JSON ohne bekannte Felder")
        v.setdefault("op", "on")
        return (v,)
    if name == "brightness":
        b = clamp(val, 0, 100)
        return ({"op": "on", "brightness": b} if b >= 1 else {"op": "off"},)
    if name == "loxcolor":
        return (lox_color(val),)
    if name == "color":
        return (dict(color(val), op="on"),)
    if name == "white":
        return ({"op": "on", "white": clamp(val, 0, 255)},)
    return ({"op": "on", "ct": clamp(val, 2700, 6500)},)
