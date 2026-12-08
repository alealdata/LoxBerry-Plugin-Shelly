# -*- coding: utf-8 -*-
"""Subscriptions of the plugin <-> list of the MQTT gateway of the LoxBerry, in both directions.

Gateway V1: config/system/mqttgateway.json  {"subscriptions": [{"id": topic, "toMS": []}]}, wildcards allowed
Gateway V2: config/system/subscriptions.json {"Subscriptions": [{"Id", "Toms", "Noncached", "resetaftersend", "Jsonexpand", "Json": [{"Id": "a@@b"}]}]},
            exact topics only, single values of a JSON message
Sources: sbin/mqttgateway.pl, sbin/mqtt_gateway.py and ajax-mqtt.php of the LoxBerry.

An entry is "topic" or "topic|json@@path" (V2). Three-way merge: what was added on one side since the last run is added on
the other, what was removed on one side is removed on the other. Foreign entries and all other settings stay as they are.
"""
import json
import os
import re
import shutil

import mqttcfg as MC

PUSH = ("single_push", "double_push", "triple_push", "long_push")
BAD = re.compile(r"[#+|\s\x00-\x1f]")


class GatewayError(ValueError):
    pass


def version(general):
    v = MC._map(MC._map(general).get("Mqtt")).get("Gatewayversion")
    return 2 if str(v) == "2" else 1


def path_of(sysdir, ver):
    return os.path.realpath(os.path.join(sysdir, "subscriptions.json" if ver == 2 else "mqttgateway.json"))


def load(sysdir, ver):
    """-> (whole file, list of the entries); GatewayError when it cannot be used"""
    p = path_of(sysdir, ver)
    if ver == 2 and not os.path.exists(p) and os.path.isdir(os.path.dirname(p)):
        return {"Subscriptions": []}, []
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise GatewayError("Die Einstellungen des MQTT-Gateways sind nicht lesbar: %s" % e)
    key = "Subscriptions" if ver == 2 else "subscriptions"
    if not isinstance(data, dict) or not isinstance(data.get(key, []), list):
        raise GatewayError("Die Einstellungen des MQTT-Gateways haben ein unbekanntes Format")
    return data, data.get(key) or []


def entries(lst, ver):
    out = set()
    for e in lst:
        e = {"id": e} if isinstance(e, str) else MC._map(e)
        t = str(e.get("Id" if ver == 2 else "id") or "").strip()
        if not t:
            continue
        if ver == 2 and e.get("Jsonexpand"):
            out.update("%s|%s" % (t, MC._map(j).get("Id")) for j in e.get("Json") or [] if MC._map(j).get("Id"))
        else:
            out.add(t)
    return out


def change(lst, ver, add, remove):
    """new list: same order and settings, only the given entries added/removed"""
    out = []
    for e in lst:
        d = {"id": e} if isinstance(e, str) else e
        t = str(MC._map(d).get("Id" if ver == 2 else "id") or "").strip()
        if ver == 2 and MC._map(d).get("Jsonexpand"):
            js = [j for j in d.get("Json") or [] if "%s|%s" % (t, MC._map(j).get("Id")) not in remove]
            if len(js) != len(d.get("Json") or []):
                if not js:
                    continue
                d = dict(d, Json=js)
            out.append(d)
        elif t not in remove:
            out.append(e)
    for a in sorted(add):
        t, _, p = a.partition("|")
        if ver == 1:
            out.append({"id": t, "toMS": []})
            continue
        old = next((i for i, x in enumerate(out) if MC._map(x).get("Id") == t), None)
        if not p:
            if old is None:
                out.append({"Id": t, "Toms": [], "Noncached": False, "resetaftersend": False, "Jsonexpand": False, "Json": []})
            continue
        js = {"Id": p, "Toms": [], "Noncached": False, "resetaftersend": False}
        if old is None:
            out.append({"Id": t, "Toms": [], "Noncached": False, "resetaftersend": False, "Jsonexpand": True, "Json": [js]})
        else:
            x = out[old]
            out[old] = dict(x, Jsonexpand=True, Json=(x.get("Json") or []) + [js] if x.get("Jsonexpand") else [js])
    return out


def save(sysdir, ver, data, lst, keep=""):
    p = path_of(sysdir, ver)
    data = dict(data)
    data["Subscriptions" if ver == 2 else "subscriptions"] = lst
    st = os.stat(p) if os.path.exists(p) else None
    if st and keep and not os.path.exists(keep):
        shutil.copyfile(p, keep)                        # original before the first change
    tmp = "%s.shellymgr.tmp" % p
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=3)
    if st:
        os.chmod(tmp, st.st_mode & 0o777)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            os.chown(tmp, st.st_uid, st.st_gid)
    os.replace(tmp, p)


# ---------------------------------------------------------------- what the plugin wants
def published(cfg, names, state):
    """all topics of the plugin with a value"""
    out, base = set(), cfg["topic"]

    def add(name, vals, events):
        for k in ["online"] + [k for k, v in MC._map(vals).items() if v is None or isinstance(v, (bool, int, float, str))] + list(events):
            out.add("%s/%s/%s" % (base, name, k))
    st = MC._map(state.get("devices"))
    for d in cfg["devices"]:
        s = MC._map(st.get(d["id"]))
        if s.get("values"):
            add(names.get(d["id"], d["id"]), s["values"], list(s.get("events") or []) + ["input/%s/%s" % (i, p) for i in s.get("inputs") or [] for p in PUSH])
    for b in MC._map(state.get("ble")).values():
        if MC._map(b).get("active"):
            add(b["id"], b.get("values"), b.get("events") or [])
    for z in state.get("zigbee") or []:
        if MC._map(z).get("id"):
            add(z["id"], z.get("values"), z.get("events") or [])
    return {t for t in out if not BAD.search(t)}


def locate(cfg, names, topic):
    """topic of the plugin -> (device, value)"""
    base = cfg["topic"] + "/"
    if not topic.startswith(base) or BAD.search(topic.partition("|")[0]):
        return None
    name, _, k = topic[len(base):].partition("/")
    if not k or name in ("cmd", "plugin") or "|" in topic:
        return None
    dev = next((i for i, n in names.items() if n == name), None)
    if not dev and name.startswith(("ble_", "zb_")):
        dev = name
    return (dev, k) if dev else None


def native(prefixes, topic):
    """topic of a Shelly itself -> device"""
    t = topic.partition("|")[0]
    return next((d for d, p in prefixes.items() if p and t.startswith(p + "/") and not BAD.search(t) and not re.search(r"/(command|rpc|set)(/|$)", t[len(p):])), None)


def picked(cfg, names, sel, which, ver):
    ids, out = {d["id"] for d in cfg["devices"]}, set()
    for dev, keys in MC._map(MC._map(sel).get(which)).items():
        if dev not in ids and not str(dev).startswith(("ble_", "zb_")):
            continue
        for k, t in MC._map(keys).items():
            if which == "plugin":
                t = "%s/%s/%s" % (cfg["topic"], names.get(dev, dev), k)
            topic, _, p = str(t).partition("|")
            if not topic or BAD.search(topic) or len(topic) > 400:
                continue
            if ver == 1:
                out.add(topic)
            elif p or "/status/" not in topic or which == "plugin":         # V2 takes single values out of the JSON message
                out.add(topic + ("|" + p if p else ""))
    return out


def wilds(cfg):
    return {"plugin": {cfg["topic"] + "/#"}, "shelly": set(MC.sub_topics(dict(cfg, mq_subs={"mode": "all", "src": "shelly"}), {}))}


def wanted(cfg, names, state, ver, base, snap):
    s = MC._map(cfg.get("mq_subs"))
    src = "shelly" if s.get("src") == "shelly" else "plugin"
    other = "plugin" if src == "shelly" else "shelly"
    out = set()
    if s.get("mode") == "all":
        if ver == 1:
            out |= wilds(cfg)[src]
        elif src == "plugin":                           # no wildcards: every value; one that is missing for a moment stays
            out |= published(cfg, names, state) | {a for a in base if locate(cfg, names, a)}
        else:
            out |= set(snap)
    else:
        out |= picked(cfg, names, s.get("sel"), src, ver)
    if s.get("v") == 2:
        out |= picked(cfg, names, s.get("sel"), other, ver)
    return out


def merge(want, gw, base):
    return (want & gw) | (want - base) | (gw - base)


def adopt(cfg, names, prefixes, new, want, ver):
    """-> new mq_subs after changes made in the gateway"""
    s = MC._map(cfg.get("mq_subs"))
    src = "shelly" if s.get("src") == "shelly" else "plugin"
    wild = cfg["topic"] + "/#"
    old = MC._map(MC._map(s.get("sel")).get("shelly"))
    sel = {"plugin": {}, "shelly": {}}
    for a in sorted(new):
        x = locate(cfg, names, a)
        if x:
            sel["plugin"].setdefault(x[0], {})[x[1]] = ""
            continue
        if a.endswith("#"):
            continue
        hit = False
        for dev, keys in old.items():
            for k, t in MC._map(keys).items():
                if (str(t).partition("|")[0] if ver == 1 else str(t)) == a:
                    sel["shelly"].setdefault(dev, {})[k] = t
                    hit = True
        dev = None if hit else native(prefixes, a)
        if dev:
            sel["shelly"].setdefault(dev, {})[a] = a
    mode = s.get("mode")
    if ver == 1 and wild in new:
        mode, src = "all", "plugin"
    elif mode == "all" and want - new:
        mode = "pick"
    if mode == "all" and ver == 2:
        sel[src] = MC._map(MC._map(s.get("sel")).get(src))
    if mode == "pick" and not sel[src] and sel["plugin" if src == "shelly" else "shelly"]:
        src = "plugin" if src == "shelly" else "shelly"
    return {"mode": mode, "src": src, "v": 2, "sel": sel}


def run(cfg, names, state, sysdir, ver, mem, prefixes, snap=(), explicit=False, keep=""):
    """one comparison. mem = what was remembered for this gateway version.
    -> {"topics", "mem", "subs" (changed selection or None), "added", "removed"}"""
    data, lst = load(sysdir, ver)
    allgw = entries(lst, ver)
    mem = MC._map(mem)
    first = "base" not in mem
    base, foreign, ignored = set(mem.get("base") or []), set(mem.get("foreign") or []), set(mem.get("ignored") or [])
    want = wanted(cfg, names, state, ver, base, snap)
    w = wilds(cfg)
    foreign |= {a for a in w["shelly"] if a in want and a in allgw and a not in base}         # was there before: never removed by us
    whole = ver == 1 and any(a in allgw or a not in base for a in (w["plugin"] | w["shelly"]) & want)
    own = cfg["topic"] + "/#"

    def ours(a):
        if a in base or a in want:
            return True
        if whole or (ver == 2 and a.endswith("#")):
            return False                                # everything is subscribed anyway
        if a == own:
            return True
        return bool(locate(cfg, names, a) or native(prefixes, a))
    if own in allgw and own not in want:
        if explicit:
            base = base | {own}                         # "Abonnieren" was pressed: the selection counts
        elif first:
            ignored.add(own)
    if explicit:
        ignored = set()
    ignored &= allgw
    gw = {a for a in allgw if ours(a) and a not in ignored}
    new = merge(want, gw, base)
    if ver == 1 and own in new and own not in want:
        new = {own} | {a for a in new if not locate(cfg, names, a)}
    subs = None
    if new != want:
        subs = adopt(cfg, names, prefixes, new, want, ver)
        new2 = wanted(dict(cfg, mq_subs=subs), names, state, ver, new, [a for a in snap if a in new])
        new = {a for a in new2 if a in new or a in w["plugin"]}                 # only what can be represented
    add, remove = new - allgw, (gw - new) - foreign
    if add or remove:
        save(sysdir, ver, data, change(lst, ver, add, remove), keep)
    return {"topics": sorted(new), "subs": subs, "added": sorted(add), "removed": sorted(remove),
            "mem": {"base": sorted(new), "foreign": sorted(foreign & (allgw | new)), "ignored": sorted(ignored)}}


def clean(sysdir, ver, mem):
    """uninstall: take our entries out of the gateway again"""
    mem = MC._map(mem)
    mine = set(mem.get("base") or []) - set(mem.get("foreign") or [])
    data, lst = load(sysdir, ver)
    if mine & entries(lst, ver):
        save(sysdir, ver, data, change(lst, ver, (), mine))
