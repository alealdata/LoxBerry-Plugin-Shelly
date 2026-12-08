# -*- coding: utf-8 -*-
"""The MQTT client inside the Shellys: central settings, topics and commands.

Sources: https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Mqtt and /gen1/ (MQTT support).
Gen1 always publishes under shellies/<mqtt_id>/..., Gen2+ under its topic prefix. With prefixes like shellies/<name>
one subscription (shellies/#) is enough for all devices.
"""
import re

import gen1
import gen2
import net

BASE1 = "shellies"


def get(dev):
    """current settings (never the password)"""
    if dev["gen"] >= 2:
        c = gen2.rpc(dev, "Mqtt.GetConfig", timeout=6) or {}
        try:
            up = bool((gen2.rpc(dev, "Mqtt.GetStatus", timeout=6) or {}).get("connected"))
        except net.NetError:
            up = False
        return {"enable": bool(c.get("enable")), "server": c.get("server") or "", "user": c.get("user") or "",
                "prefix": c.get("topic_prefix") or c.get("client_id") or dev.get("host") or "", "status": bool(c.get("status_ntf")),
                "control": bool(c.get("enable_control", True)), "connected": up}
    s = gen1.get(dev, "/settings") or {}
    m, st = s.get("mqtt") or {}, gen1.get(dev, "/status") or {}
    return {"enable": bool(m.get("enable")), "server": m.get("server") or "", "user": m.get("user") or "",
            "prefix": "%s/%s" % (BASE1, m.get("id") or (s.get("device") or {}).get("hostname") or ""), "status": True, "control": True,
            "connected": bool((st.get("mqtt") or {}).get("connected"))}


def check(a):
    """validated settings from the UI"""
    out = {"enable": bool(a.get("enable")), "reboot": bool(a.get("reboot"))}
    if not out["enable"]:
        return out
    server = str(a.get("server") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,100}:\d{1,5}", server) or not 1 <= int(server.rsplit(":", 1)[1]) <= 65535:
        raise ValueError("Ungültiger Broker (Adresse:Port, z. B. 192.168.1.10:1883)")
    if server.lower().startswith(("localhost", "127.")):
        raise ValueError("Als Broker die IP-Adresse des LoxBerry eintragen, nicht localhost")
    base = str(a.get("base") or "").strip().strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_/-]{1,60}", base):
        raise ValueError("Ungültiges gemeinsames Topic")
    out.update(server=server, user=str(a.get("user") or ""), password=str(a.get("password") or ""), base=base,
               naming=a.get("naming") if a.get("naming") in ("id", "name", "keep") else "id", control=bool(a.get("control", True)))
    if len(out["user"]) > 100 or len(out["password"]) > 200:
        raise ValueError("Benutzer oder Passwort zu lang")
    return out


def apply(dev, o, leaf):
    """leaf = last part of the prefix. -> {"restart", "prefix"}"""
    if dev["gen"] >= 2:
        cfg = {"enable": o["enable"]}
        if o["enable"]:
            cfg.update(server=o["server"], user=o["user"] or None, rpc_ntf=False, status_ntf=True, enable_control=o["control"])
            cfg["pass"] = o["password"] or None
            if o["naming"] != "keep":
                cfg["topic_prefix"] = "%s/%s" % (o["base"], leaf)
        r = gen2.rpc(dev, "Mqtt.SetConfig", {"config": cfg}, timeout=10) or {}
        restart = bool(r.get("restart_required"))
        if restart and o["reboot"]:
            gen2.rpc(dev, "Shelly.Reboot")
        return {"restart": restart and not o["reboot"], "prefix": cfg.get("topic_prefix", "")}
    q = {"mqtt_enable": "true" if o["enable"] else "false"}
    if o["enable"]:
        q.update(mqtt_server=o["server"], mqtt_user=o["user"], mqtt_pass=o["password"])
        if o["naming"] != "keep":
            q["mqtt_id"] = leaf[:25]
    gen1.get(dev, "/settings?" + gen1.urllib.parse.urlencode(q))
    if o["reboot"]:
        gen1.get(dev, "/reboot")
    return {"restart": not o["reboot"], "prefix": "%s/%s" % (BASE1, q["mqtt_id"]) if "mqtt_id" in q else ""}


def _pattern(topic, parts):
    """Loxone pattern for the MQTT gateway. The gateway flattens JSON with "_" and marks an underscore inside a key ("#_")"""
    return "MQTT:\\i%s/%s=\\i\\v" % (topic, "_".join(p.replace("_", "\\i\\i_") for p in parts))


def rows_gen2(prefix, status):
    """values: [{"k", "v", "topic", "check"}]"""
    out = [{"k": "online", "v": True, "topic": prefix + "/online", "sub": prefix + "/online", "check": "MQTT:\\i%s/online=\\i\\v" % prefix}]

    def walk(key, k, obj, path):
        for p, v in obj.items():
            full = path + [p]
            if p in gen2.DROP or "/".join(full) in gen2.DROP:
                continue
            if isinstance(v, dict):
                walk(key, k, v, full)
            elif isinstance(v, (bool, int, float)):
                name, topic = "/".join(full), "%s/status/%s" % (prefix, key)
                # the name of a virtual input cannot contain a wildcard
                out.append({"k": "%s/%s" % (k, gen2.RENAME.get(name, name)), "v": v, "check": _pattern(topic, full),
                            "topic": "" if any("_" in x for x in full) else "%s/%s" % (topic, "_".join(full)), "sub": topic, "path": "@@".join(full)})

    for key in sorted(status or {}):
        st, (comp, _, cid) = status[key], key.partition(":")
        if not isinstance(st, dict) or (comp in gen2.SKIP and comp not in ("bthomedevice", "bthomesensor", "blutrv")):
            continue
        st = {p: v for p, v in st.items() if p not in ("packet_id", "rpc", "rsv")}
        walk(key, "%s/%s" % ({"emdata": "em", "em1data": "em1"}.get(comp, comp), cid) if cid else comp, st, [])
    return out


# value of the plugin -> topic of a Gen1 device
MAP1 = (("switch/(\\d+)/output", "relay/%s"), ("switch/(\\d+)/power", "relay/%s/power"), ("input/(\\d+)/state", "input/%s"),
        ("cover/(\\d+)/position", "roller/%s/pos"), ("cover/(\\d+)/power", "roller/%s/power"), ("em1/(\\d+)/power", "emeter/%s/power"),
        ("em1/(\\d+)/voltage", "emeter/%s/voltage"), ("em1/(\\d+)/energy", "emeter/%s/total"), ("light/(\\d+)/output", "light/%s"),
        ("rgbw/(\\d+)/output", "color/%s"), ("temperature/0/tC", "sensor/temperature"), ("humidity/0/rh", "sensor/humidity"),
        ("devicepower/0/battery", "sensor/battery"), ("flood/0/alarm", "sensor/flood"), ("smoke/0/alarm", "sensor/smoke"),
        ("illuminance/0/lux", "sensor/lux"), ("door/0/tilt", "sensor/tilt"))


def rows_gen1(prefix, values):
    out = [{"k": "online", "v": True, "topic": prefix + "/online"}]
    for k in sorted(values or {}):
        for rx, t in MAP1:
            m = re.fullmatch(rx, k)
            if m:
                out.append({"k": k, "v": values[k], "topic": "%s/%s" % (prefix, t % m.group(1) if m.groups() else t)})
    for r in out:
        r["check"] = "MQTT:\\i%s=\\i\\v" % r["topic"]
        r["sub"] = r["topic"]
    return out


def commands(gen, prefix, values):
    """[{"k", "label", "topic", "on", "off"}]; payload with <v> = analog"""
    out = []

    def add(k, label, topic, on, off=""):
        out.append({"k": k, "label": label, "topic": "%s/%s" % (prefix, topic), "on": on, "off": off})

    for k in sorted(values or {}):
        m = re.fullmatch(r"(switch|light|rgb|rgbw|cct|rgbcct)/(\d+)/output", k)
        if m and gen >= 2:
            t, n = m.groups()
            if t == "switch":
                add(k, "", "command/switch:%s" % n, "on", "off")
            elif t == "light":
                add(k, "", "command/light:%s" % n, "set,true", "set,false")
                add(k, "Helligkeit (1–100)", "command/light:%s" % n, "set,true,<v>")
            else:
                name = {"rgb": "RGB", "rgbw": "RGBW", "cct": "CCT", "rgbcct": "RGBCCT"}[t]
                rpc = '{"id":1,"src":"loxone","method":"%s.Set","params":{"id":%s,%%s}}' % (name, n)
                add(k, "", "rpc", rpc % '"on":true', rpc % '"on":false')
                add(k, "Helligkeit (1–100)", "rpc", rpc % '"on":true,"brightness":<v>')
        elif m:
            t, n = m.groups()
            path = {"switch": "relay", "rgbw": "color", "rgb": "color"}.get(t, "light")
            add(k, "", "%s/%s/command" % (path, n), "on", "off")
            if t != "switch":
                add(k, "Helligkeit (1–100)", "%s/%s/set" % (path, n), '{"turn":"on","%s":<v>}' % ("gain" if path == "color" else "brightness"))
        m = re.fullmatch(r"cover/(\d+)/state", k)
        if m:
            n = m.group(1)
            topic = "command/cover:%s" % n if gen >= 2 else "roller/%s/command" % n
            add(k, "auf", topic, "open", "stop")
            add(k, "zu", topic, "close", "stop")
            if gen >= 2:
                add(k, "Position (100 = offen)", topic, "pos,<v>")
            else:
                add(k, "Position (100 = offen)", topic + "/pos", "<v>")
    return out


def valid_publish(topic, payload):
    topic, payload = str(topic or "").strip().strip("/"), str(payload if payload is not None else "")
    if not topic or len(topic) > 300 or re.search(r"[#+\s\x00-\x1f]", topic) or topic.startswith("$"):
        raise ValueError("Ungültiges Topic (ohne Leerzeichen, # und +)")
    if len(payload) > 4000:
        raise ValueError("Der Wert ist zu lang")
    return topic, payload


# ---------------------------------------------------------------- subscriptions of the LoxBerry gateway
def _map(x):
    return x if isinstance(x, dict) else {}                     # PHP writes an empty list


def sub_topics(cfg, names):
    """topics the gateway should subscribe to; None = nothing chosen yet (the file stays as it is)"""
    s = _map(cfg.get("mq_subs"))
    if s.get("mode") not in ("all", "pick"):
        return None
    shelly = s.get("src") == "shelly"
    if s["mode"] == "all":
        if not shelly:
            return [cfg["topic"] + "/#"]
        base = cfg.get("mq_base") or BASE1
        return [base + "/#"] + ([BASE1 + "/#"] if base != BASE1 and any(d["gen"] == 1 for d in cfg["devices"]) else [])
    ids, out = {d["id"] for d in cfg["devices"]}, set()
    for dev, keys in _map(_map(s.get("sel")).get("shelly" if shelly else "plugin")).items():
        if dev not in ids and not str(dev).startswith(("ble_", "zb_")):
            continue                                            # deleted
        for k, topic in _map(keys).items():
            t = str(topic) if shelly else "%s/%s/%s" % (cfg["topic"], names.get(dev, dev), k)
            if t and len(t) < 400 and not re.search(r"[#+\s\x00-\x1f]", t):
                out.add(t)
    return sorted(out)


def gateway_info(gw):
    """mqttgateway.json -> how it sends to the Miniserver, subscriptions entered by hand"""
    gw = _map(gw)
    main = {str(k).lower(): v for k, v in _map(gw.get("Main")).items()}
    on = lambda k: str(main.get(k, "")).lower() in ("1", "true", "on", "yes")  # noqa: E731
    udp, http, manual = on("use_udp"), on("use_http"), []
    for part in (gw, _map(gw.get("Main"))):
        for k, v in part.items():
            if str(k).lower() == "subscriptions":
                for e in v if isinstance(v, list) else list(v.values()) if isinstance(v, dict) else []:
                    t = e if isinstance(e, str) else str(_map(e).get("id") or _map(e).get("topic") or "")
                    if t.strip():
                        manual.append(t.strip())
    port = str(main.get("udpinport") or "").strip()
    return {"use": "both" if udp and http else "udp" if udp else "http" if http else "", "manual": sorted(set(manual))[:200],
            "udpin": int(port) if port.isdigit() and 0 < int(port) < 65536 else 11884}
