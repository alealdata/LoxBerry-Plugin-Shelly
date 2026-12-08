# -*- coding: utf-8 -*-
"""Shelly Actions: the device itself calls a URL when something happens (Gen2+: Webhook.*, Gen1: /settings/actions).

Sources: https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Webhook and /gen1/ (settings/actions)
"""
import base64
import re
import urllib.error
import urllib.parse
import urllib.request

import bthome
import gen1
import gen2
import net

MAX_HOOKS, MAX_HOOKS_BATTERY, MAX_URLS = 20, 10, 5
MAX_LEN = {1: 256, 2: 300}
MASK = "•••"


def mask(url):
    """never show a password again"""
    return re.sub(r"^(https?://[^/@:]*):[^/@]*@", r"\1:%s@" % MASK, str(url))


def check_url(url, gen):
    url = str(url or "").strip()
    limit = MAX_LEN[1 if gen < 2 else 2]
    if not re.match(r"https?://[^/\s]+", url) or re.search(r"[\s\x00-\x1f\"<>]", url):
        raise ValueError("Ungültige Adresse (muss mit http:// beginnen und darf keine Leerzeichen enthalten)")
    if MASK in url:
        raise ValueError("Bitte das Passwort neu eingeben")
    if len(url) > limit:
        raise ValueError("Die Adresse ist zu lang (%d von höchstens %d Zeichen)" % (len(url), limit))
    return url


# ---------------------------------------------------------------- Gen2+
def supported(dev):
    """{"switch.on": [attrs]}"""
    out, offset = {}, 0
    try:
        for _ in range(30):
            r = gen2.rpc(dev, "Webhook.ListAllSupported", {"offset": offset} if offset else None) or {}
            part = r.get("types") or []
            for t in part if isinstance(part, list) else []:
                if isinstance(t, dict):
                    out.update(t)
            offset += len(part)
            if not part or offset >= (r.get("total") or 0):
                return out
        return out
    except gen2.RpcError as e:
        if isinstance(e, net.AuthError):
            raise
    return (gen2.rpc(dev, "Webhook.ListSupported") or {}).get("types") or {}          # firmware < 2.0


def list_gen2(dev, names=None):
    types, status = supported(dev), gen2.rpc(dev, "Shelly.GetStatus") or {}
    try:
        comps = gen2.components(dev)
    except net.NetError:
        comps = []
    cfg = {c.get("key"): c.get("config") or {} for c in comps}
    names = dict(names or {})
    addr = lambda c: re.sub(r"[^0-9a-f]", "", str(c.get("addr") or "").lower())  # noqa: E731
    for k, c in cfg.items():
        if str(k).startswith(("bthomedevice", "blutrv")) and c.get("name"):
            names.setdefault(addr(c), c["name"])
    keys = sorted(set(status) | set(cfg))
    events = []
    for ev, info in sorted(types.items()):
        comp = ev.split(".")[0]
        attrs = [{"name": a["name"], "type": a.get("type") or "", "desc": str(a.get("desc") or "")[:80]}
                 for a in ((info or {}).get("attrs") or []) if isinstance(a, dict) and re.fullmatch(r"\w{1,40}", str(a.get("name") or ""))]
        for key in keys:
            c, _, cid = str(key).partition(":")
            if c != comp or not (cid.isdigit() or not cid):
                continue
            cc = cfg.get(key) or {}
            name = names.get(addr(cc)) or cc.get("name") or ""
            prop = bthome.sensor_key(cc["obj_id"], cc.get("idx") or 0) if isinstance(cc.get("obj_id"), int) else ""
            events.append({"event": ev, "cid": int(cid or 0), "key": key, "attrs": attrs, "name": str(name), "prop": prop})
    hooks = []
    for h in (gen2.rpc(dev, "Webhook.List") or {}).get("hooks") or []:
        hooks.append({"id": str(h.get("id")), "event": h.get("event") or "", "cid": h.get("cid") or 0, "enable": bool(h.get("enable")), "name": h.get("name") or "",
                      "urls": [mask(u) for u in h.get("urls") or []], "condition": h.get("condition") or "", "repeat": h.get("repeat_period") or 0,
                      "between": h.get("active_between") or []})
    return {"events": events, "hooks": hooks, "max": MAX_HOOKS_BATTERY if dev.get("sleepy") else MAX_HOOKS, "gen": dev["gen"]}


def add_gen2(dev, a):
    p = {"event": str(a.get("event") or ""), "cid": int(a.get("cid") or 0), "enable": True, "urls": [check_url(a.get("url"), 2)]}
    if not re.fullmatch(r"[a-z0-9_]{1,40}\.[a-z0-9_]{1,40}", p["event"]):
        raise ValueError("Unbekanntes Ereignis")
    if a.get("name"):
        p["name"] = str(a["name"])[:60]
    cond = str(a.get("condition") or "").strip()
    if cond:
        # only the simple form the UI builds
        if not re.fullmatch(r"ev\.\w{1,40} (>|<|>=|<=|==|!=) (-?\d{1,9}(\.\d{1,4})?|true|false)", cond):
            raise ValueError("Ungültige Bedingung")
        p["condition"] = cond
    rep = int(a.get("repeat") or 0)
    if not -1 <= rep <= 86400:
        raise ValueError("Ungültiger Abstand")
    if rep:
        p["repeat_period"] = rep
    btw = a.get("between") or []
    if btw:
        if len(btw) != 2 or not all(re.fullmatch(r"([01]?\d|2[0-3]):[0-5]?\d", str(x)) for x in btw):
            raise ValueError("Ungültige Uhrzeit")
        p["active_between"] = btw
    if p["urls"][0].startswith("https://") and a.get("insecure"):
        p["ssl_ca"] = "*"                       # local servers with their own certificate
    return gen2.rpc(dev, "Webhook.Create", p)


# ---------------------------------------------------------------- Gen1
def _actions1(dev):
    r = gen1.get(dev, "/settings/actions")
    acts = (r or {}).get("actions")
    if not isinstance(acts, dict):
        raise ValueError("Dieses Gerät unterstützt keine Actions (Firmware aktualisieren?)")
    return acts


def _entry(acts, name, index):
    for x in acts.get(name) or []:
        if isinstance(x, dict) and int(x.get("index") or 0) == index:
            return x
    raise ValueError("Unbekanntes Ereignis")


def list_gen1(dev):
    acts, events, hooks = _actions1(dev), [], []
    for name, lst in sorted(acts.items()):
        for x in lst if isinstance(lst, list) else []:
            if not isinstance(x, dict) or not re.fullmatch(r"[a-z0-9_]{1,40}", name):
                continue
            i = int(x.get("index") or 0)
            events.append({"event": name, "cid": i, "key": "", "attrs": [], "name": ""})
            for n, u in enumerate(x.get("urls") or []):
                if u:
                    hooks.append({"id": "%s|%d|%d" % (name, i, n), "event": name, "cid": i, "enable": bool(x.get("enabled")), "name": "", "urls": [mask(u)],
                                  "condition": "", "repeat": 0, "between": []})
    return {"events": events, "hooks": hooks, "max": 0, "gen": 1}


def _set1(dev, name, index, enabled, urls):
    q = [("index", index), ("name", name), ("enabled", "true" if enabled else "false")] + [("urls[]", u) for u in (urls or [""])]
    return gen1.get(dev, "/settings/actions?" + urllib.parse.urlencode(q))


def add_gen1(dev, a):
    name, index, url = str(a.get("event") or ""), int(a.get("cid") or 0), check_url(a.get("url"), 1)
    x = _entry(_actions1(dev), name, index)
    urls = [u for u in x.get("urls") or [] if u]
    if url in urls:
        raise ValueError("Diese Action gibt es schon")
    if len(urls) >= MAX_URLS:
        raise ValueError("Höchstens %d Adressen je Ereignis" % MAX_URLS)
    return _set1(dev, name, index, True, urls + [url])


# ---------------------------------------------------------------- both
def listing(dev, names=None):
    return list_gen2(dev, names) if dev["gen"] >= 2 else list_gen1(dev)


def add(dev, a):
    return add_gen2(dev, a) if dev["gen"] >= 2 else add_gen1(dev, a)


def change(dev, hook, what):
    """what: on | off | delete"""
    if dev["gen"] >= 2:
        if not re.fullmatch(r"\d{1,6}", str(hook)):
            raise ValueError("Unbekannte Action")
        if what == "delete":
            return gen2.rpc(dev, "Webhook.Delete", {"id": int(hook)})
        return gen2.rpc(dev, "Webhook.Update", {"id": int(hook), "enable": what == "on"})
    m = re.fullmatch(r"([a-z0-9_]{1,40})\|(\d{1,3})\|(\d{1,2})", str(hook))
    if not m:
        raise ValueError("Unbekannte Action")
    name, index, n = m.group(1), int(m.group(2)), int(m.group(3))
    x = _entry(_actions1(dev), name, index)
    urls = list(x.get("urls") or [])
    if what == "delete":
        if n >= len(urls):
            raise ValueError("Unbekannte Action")
        urls.pop(n)
        return _set1(dev, name, index, bool(x.get("enabled")) and bool(urls), urls)
    return _set1(dev, name, index, what == "on", urls)          # Gen1 switches all addresses of an event together


def test(url, limit=300):
    """call the URL once from the LoxBerry -> readable result"""
    url = check_url(url, 2)
    if "${" in url:
        raise ValueError("Adressen mit Platzhaltern (${…}) kann nur der Shelly selbst aufrufen")
    p = urllib.parse.urlsplit(url)
    host = p.hostname or ""
    if ":" in host:
        host = "[%s]" % host
    req = urllib.request.Request(urllib.parse.urlunsplit((p.scheme, host + (":%d" % p.port if p.port else ""), p.path or "/", p.query, "")))
    if p.username is not None:
        cred = "%s:%s" % (urllib.parse.unquote(p.username), urllib.parse.unquote(p.password or ""))
        req.add_header("Authorization", "Basic " + base64.b64encode(cred.encode()).decode())
    try:
        with net._OPENER.open(req, timeout=6) as r:
            code, text = r.status, r.read(max(2000, limit * 2)).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            text = e.read(2000).decode("utf-8", "replace") if code not in (401, 403) else ""          # reason of the device
        except OSError:
            text = ""
    except (OSError, ValueError) as e:
        raise ValueError("Keine Antwort: %s" % getattr(e, "reason", e))
    m = re.search(r'Code"?\s*[=:]\s*"?(\d{3})', text)           # Miniserver: <LL ... Code="200"/>
    if m:
        code = int(m.group(1))
    hint = {401: "Benutzer oder Passwort falsch", 403: "Der Benutzer hat keine Rechte für diesen Eingang", 404: "Pfad oder Name nicht gefunden",
            500: "Fehler auf der Gegenseite"}.get(code, "")
    ll = re.search(r'<LL\b[^>]*\bvalue="([^"]*)"', text)         # answer of the Miniserver
    if ll:
        text = "Wert " + ll.group(1)
    body = re.sub(r"\s+", " ", re.sub(r"<[^>]{0,200}>", " ", text)).strip()
    body = body if len(body) <= limit else body[:limit] + " …"
    return {"code": code, "body": body, "text": hint or ("Angekommen" if 200 <= code < 300 else "Antwort %d" % code), "good": 200 <= code < 300}
