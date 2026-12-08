# -*- coding: utf-8 -*-
"""Feedback for test commands: what should change, and did the device really do it?

The device is asked before and after the command (status of the device itself, not the cache of the daemon).
"""
import json
import re
import time
import urllib.parse

import commands as CM
import gen1
import gen2
import net

RPC_KIND = {"Switch": "switch", "Light": "light", "RGB": "rgb", "RGBW": "rgbw", "CCT": "cct", "RGBCCT": "rgbcct"}
MOVING = ("opening", "closing")


def read(dev):
    """values of the device itself"""
    if dev["gen"] < 2:
        return gen1.flatten(gen1.status(dev), dev.get("model"))
    st = gen2.rpc(dev, "Shelly.GetStatus", timeout=5) or {}
    out = gen2.flatten(st)
    for key, v in st.items():
        if key.startswith("blutrv:") and isinstance(v, dict):
            out.update({"%s/%s" % (key.replace(":", "/"), k): x for k, x in v.items() if isinstance(x, (bool, int, float))})
    return out


# ---------------------------------------------------------------- what a command wants: (kind, channel, value) or None
def _rpc(method, p):
    comp, _, verb = str(method).partition(".")
    try:
        ch = int(p.get("id") or 0)
    except (TypeError, ValueError):
        return None
    if comp in RPC_KIND and verb in ("Set", "Toggle"):
        v = {}
        if verb == "Toggle":
            v["op"] = "toggle"
        elif "on" in p:
            v["op"] = "on" if p["on"] in (True, 1) else "off"
        if CM.to_number(p.get("brightness")) is not None:
            v["brightness"] = CM.to_number(p["brightness"])
        return (RPC_KIND[comp], ch, v) if v else None
    if comp == "Cover" and verb in ("Open", "Close", "Stop"):
        return "cover", ch, {"op": verb.lower()}
    if comp == "Cover" and verb == "GoToPosition" and CM.to_number(p.get("pos")) is not None:
        return "cover", ch, {"op": "position", "pos": CM.to_number(p["pos"])}
    if comp in ("Boolean", "Number") and verb == "Set" and "value" in p:
        return comp.lower(), ch, {"value": p["value"]}
    if method == "Thermostat.SetConfig" and isinstance(p.get("config"), dict) and CM.to_number(p["config"].get("target_C")) is not None:
        return "thermostat", ch, {"op": "target", "target": CM.to_number(p["config"]["target_C"])}
    if method == "BluTrv.Call" and p.get("method") == "TRV.SetTarget" and isinstance(p.get("params"), dict) and CM.to_number(p["params"].get("target_C")) is not None:
        return "blutrv", ch, {"op": "target", "target": CM.to_number(p["params"]["target_C"])}
    return None


def _json(s):
    try:
        return json.loads(s)
    except ValueError:
        return s


def _gen1(path, q):
    m = re.fullmatch(r"/(relay|light|color|white|roller)/(\d)", path)
    if m and m.group(1) == "roller":
        go = q.get("go")
        if go in ("open", "close", "stop"):
            return "cover", int(m.group(2)), {"op": go}
        if go == "to_pos" and CM.to_number(q.get("roller_pos")) is not None:
            return "cover", int(m.group(2)), {"op": "position", "pos": CM.to_number(q["roller_pos"])}
        return None
    if m:
        v = {}
        if q.get("turn") in ("on", "off", "toggle"):
            v["op"] = q["turn"]
        b = CM.to_number(q.get("gain", q.get("brightness")))
        if b is not None:
            v["brightness"] = b
        return ({"relay": "switch", "color": "rgbw"}.get(m.group(1), "light"), int(m.group(2)), v) if v else None
    m = re.fullmatch(r"/settings/thermostats/(\d)", path)
    if m and CM.to_number(q.get("target_t")) is not None:
        return "thermostat", int(m.group(1)), {"op": "target", "target": CM.to_number(q["target_t"])}
    return None


def http_intent(url):
    p = urllib.parse.urlsplit(url)
    q = dict(urllib.parse.parse_qsl(p.query))
    if p.path.startswith("/rpc/"):
        return _rpc(p.path[5:], {k: _json(v) for k, v in q.items()})
    return _gen1(p.path, q)


def topic_intent(gen, rest, payload):
    """native topics, rest = part behind the prefix of the device"""
    text = str(payload).strip()
    if gen >= 2:
        if rest == "rpc":
            f = _json(text)
            return _rpc(f.get("method"), f.get("params") or {}) if isinstance(f, dict) and isinstance(f.get("params") or {}, dict) else None
        m = re.fullmatch(r"command/(switch|light|cover):(\d+)", rest)
        if not m:
            return None
        kind, ch, a = m.group(1), int(m.group(2)), text.split(",")
        if kind == "cover":
            if a[0] == "pos" and len(a) > 1 and CM.to_number(a[1]) is not None:
                return kind, ch, {"op": "position", "pos": CM.to_number(a[1])}
            return (kind, ch, {"op": a[0]}) if a[0] in ("open", "close", "stop") else None
        if a[0] in ("on", "off", "toggle"):
            return kind, ch, {"op": a[0]}
        if kind == "light" and a[0] == "set":
            v = {"op": "on" if a[1] == "true" else "off"} if len(a) > 1 and a[1] in ("true", "false") else {}
            if len(a) > 2 and CM.to_number(a[2]) is not None:
                v["brightness"] = CM.to_number(a[2])
            return (kind, ch, v) if v else None
        return None
    m = re.fullmatch(r"(relay|light|color|white|roller)/(\d)/(command|set|command/pos)", rest)
    if not m:
        return None
    if m.group(3) == "command/pos":
        return _gen1("/roller/" + m.group(2), {"go": "to_pos", "roller_pos": text})
    if m.group(3) == "set":
        f = _json(text)
        return _gen1("/%s/%s" % m.group(1, 2), {k: str(v) for k, v in f.items()}) if isinstance(f, dict) else None
    return _gen1("/%s/%s" % m.group(1, 2), {"go" if m.group(1) == "roller" else "turn": text})


def plugin_intent(action, payload, values):
    """commands of the plugin (<topic>/cmd/<device>/<action>)"""
    try:
        if action.startswith("rpc/"):
            p = json.loads(payload) if str(payload).strip() else {}
            return _rpc(action[4:], p) if isinstance(p, dict) else None
        kind, ch, v, _timer = CM.parse(action, payload, values)
    except (ValueError, KeyError, TypeError):
        return None
    return kind, ch, v


# ---------------------------------------------------------------- comparison
def expect(intent, before):
    """[(key, what, wanted)]; empty = there is nothing that could be observed"""
    if not intent:
        return []
    kind, ch, v = intent
    if kind in CM.OUTPUTS:
        if "%s/%d/output" % (kind, ch) not in before:
            kind = CM.pick_output(before, ch)
        out, key = [], "%s/%d/output" % (kind, ch)
        if key not in before:
            return []
        op = v.get("op")
        if op in ("on", "off"):
            out.append((key, "bool", op == "on"))
        elif op == "toggle":
            out.append((key, "bool", not before[key]))
        b = CM.to_number(v.get("brightness"))
        if b and "%s/%d/brightness" % (kind, ch) in before:
            out.append(("%s/%d/brightness" % (kind, ch), "num", b))
        return out
    if kind == "cover" and "cover/%d/state" % ch in before:
        if v.get("op") in ("open", "close", "stop"):
            return [("cover/%d/state" % ch, v["op"], None)]
        if v.get("op") == "position" and CM.to_number(before.get("cover/%d/position" % ch)) is not None:
            return [("cover/%d/position" % ch, "pos", float(v["pos"]))]
    key = {"thermostat": "thermostat/%d/target_C", "blutrv": "blutrv/%d/target_C", "boolean": "boolean/%d/value", "number": "number/%d/value"}.get(kind)
    if not key:
        return []
    key %= ch
    if kind == "thermostat" and key not in before and "target_C" in before:         # BLU TRV as own device
        key = "target_C"
    if key not in before:
        return []
    if kind == "boolean":
        return [(key, "bool", v.get("value") in (True, 1))]
    want = CM.to_number(v.get("target") if kind != "number" else v.get("value"))
    return [] if want is None else [(key, "num", want)]


def reached(e, vals, before):
    key, what, want = e
    now = vals.get(key)
    if what == "bool":
        return bool(now) == want
    if what == "num":
        n = CM.to_number(now)
        return n is not None and abs(n - want) <= (2 if key.endswith("brightness") else 0.11)
    state = vals.get(key.rsplit("/", 1)[0] + "/state")
    if what == "open":
        return state in ("opening", "open")
    if what == "close":
        return state in ("closing", "closed")
    if what == "stop":
        return state not in MOVING
    n, old = CM.to_number(now), CM.to_number(before.get(key))                        # position: there, or moving towards it
    if n is None:
        return False
    return abs(n - want) <= 3 or (state == "opening" and want > old) or (state == "closing" and want < old)


def watch(reader, intent_of, send, secs=6, step=.4):
    """reader() -> values; intent_of(values) -> intent; send() -> False: not accepted.  -> verdict
    state: ok (changed as wanted) | same (was already so) | no (not reached) | unknown (why)"""
    try:
        before = reader()
    except (net.NetError, OSError, ValueError, KeyError) as e:
        send()
        return {"state": "unknown", "why": "Der Zustand des Geräts war nicht lesbar: %s" % e, "items": []}
    ex = expect(intent_of(before), before)
    if send() is False:
        return {"state": "no", "why": "Der Befehl wurde nicht angenommen", "items": []}
    if not ex:
        return {"state": "unknown", "why": "Für diesen Befehl meldet das Gerät keinen Zustand, der sich vergleichen lässt", "items": []}
    was = all(reached(e, before, before) for e in ex)
    t0, now, done, err = time.time(), {}, False, ""
    while True:
        time.sleep(step)
        try:
            now, err = reader(), ""
            done = all(reached(e, now, before) for e in ex)
        except (net.NetError, OSError, ValueError, KeyError) as e:
            err = str(e)
        if done or time.time() - t0 > secs:
            break
    show = [e[0] for e in ex] + [k for e in ex if e[0].startswith("cover/") for k in (e[0].rsplit("/", 1)[0] + "/state", e[0].rsplit("/", 1)[0] + "/position")]
    items = [{"k": k, "before": before.get(k), "now": now.get(k)} for k in dict.fromkeys(show) if k in now or k in before]
    out = {"state": ("same" if was else "ok") if done else "no", "why": "", "items": items if now else [], "secs": round(time.time() - t0, 1)}
    if not done and err:
        out.update(state="unknown", why="Nach dem Befehl war das Gerät nicht erreichbar: %s" % err)
    return out
