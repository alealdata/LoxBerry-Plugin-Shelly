# -*- coding: utf-8 -*-
"""Device and API catalogue: what the manufacturer documents, compared with what this plugin knows.

Source: https://shelly-api-docs.shelly.cloud (sitemap, device pages, component pages, changelog).
bin/catalog.json is the state of the plugin release, data/catalog.json the state after an update by the user.
Everything read from the web is reduced to names matching strict patterns.
"""
import html
import json
import os
import re
import time
import urllib.error
import urllib.request

BASE = "https://shelly-api-docs.shelly.cloud"
BUILTIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog.json")
MAX_PAGES = 60                      # per check
EMPTY = {"api": "", "devices": {}, "components": {}, "blu": {}}
# verbs that may be called on a component learned by an update (no configuration, no deletion)
VERBS = re.compile(r"(Set|Toggle|Open|Close|Stop|Start|Pause|Resume|Mute|Trigger|GoToPosition|Identify|Play|Dim\w{0,10})$")
_cache = {}


class CatalogError(Exception):
    pass


def fetch(path, limit=4000000):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "LoxBerry-Plugin"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read(limit + 1)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise CatalogError("Die Seite des Herstellers ist nicht erreichbar (%s)" % e)
    if len(data) > limit:
        raise CatalogError("Unerwartet große Antwort")
    return data.decode("utf-8", "replace")


def valid(c):
    """only well-formed entries, whatever the file or the web contains"""
    out = {"api": "", "devices": {}, "components": {}, "blu": {}}
    if not isinstance(c, dict):
        return out
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){1,3}", str(c.get("api") or "")):
        out["api"] = c["api"]
    names = lambda l, rx: sorted({x for x in l if isinstance(x, str) and re.fullmatch(rx, x)})[:80] if isinstance(l, list) else []  # noqa: E731
    for group in ("devices", "blu"):
        for k, v in (c.get(group) or {}).items() if isinstance(c.get(group), dict) else []:
            if re.fullmatch(r"[A-Za-z0-9_]{2,60}", str(k)) and isinstance(v, dict):
                out[group][k] = {"title": re.sub(r"[^\w &+.()/-]", "", str(v.get("title") or k))[:60], "gen": v["gen"] if isinstance(v.get("gen"), int) else 0,
                                 "path": v["path"] if re.fullmatch(r"/[A-Za-z0-9_/-]{3,120}", str(v.get("path") or "")) else "",
                                 "components": names(v.get("components"), r"[A-Za-z0-9]{1,40}"), "battery": bool(v.get("battery"))}
    for k, v in (c.get("components") or {}).items() if isinstance(c.get("components"), dict) else []:
        if re.fullmatch(r"[A-Za-z0-9]{1,40}", str(k)):
            out["components"][k] = names(v, r"[A-Z][A-Za-z0-9]{1,40}")
    return out


def load(datadir=None):
    """release + updates taken over by the user"""
    paths = [BUILTIN] + ([os.path.join(datadir, "catalog.json")] if datadir else [])
    key = tuple(paths)
    stamp = tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in paths)
    if _cache.get(key, (None,))[0] == stamp:
        return _cache[key][1]
    out = {"api": "", "devices": {}, "components": {}, "blu": {}, "added": []}
    for i, p in enumerate(paths):
        try:
            with open(p, encoding="utf-8") as fh:
                c = valid(json.load(fh))
        except (OSError, ValueError):
            continue
        if i:
            out["added"] = [k for k in c["devices"] if k not in out["devices"]]
        if c["api"]:
            out["api"] = max(out["api"], c["api"], key=version)
        for g in ("devices", "components", "blu"):
            out[g].update(c[g])
    _cache[key] = (stamp, out)
    return out


def version(v):
    return [int(x) for x in str(v).split(".") if x.isdigit()]


def index():
    """what exists according to the sitemap -> {"devices": {slug: (gen, path)}, "components": {name: path}, "blu": {...}}"""
    paths = re.findall(r"<loc>%s(/[A-Za-z0-9_/.-]+?)/?</loc>" % re.escape(BASE), fetch("/sitemap.xml"))
    out = {"devices": {}, "components": {}, "blu": {}}
    for p in paths:
        m = re.fullmatch(r"/gen2/Devices/(Gen(\d)|PoweredByShelly|ShellyX/XT1)/([A-Za-z0-9_]{2,60})", p)
        if m:
            out["devices"][m.group(3)] = (int(m.group(2) or 0), p)
        m = re.fullmatch(r"/gen2/(?:ComponentsAndServices|DynamicComponents(?:/[A-Za-z]+)?)/([A-Za-z0-9]{1,40})", p)
        if m and m.group(1) not in ("Introduction", "BTHome", "Virtual", "LNM", "SheLr"):
            out["components"][m.group(1)] = p
        m = re.fullmatch(r"/docs-ble/Devices/(?:BLU|BLU_ZB)/([A-Za-z0-9_]{2,60})", p)
        if m and m.group(1) != "schedules":
            out["blu"][m.group(1)] = (0, p)
    if len(out["devices"]) < 20 or len(out["components"]) < 10:
        raise CatalogError("Die Geräteliste des Herstellers wurde nicht erkannt (Aufbau geändert?)")
    return out


def device_page(slug, gen, path):
    t = fetch(path)
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", t, re.S)
    title = html.unescape(re.sub(r"<[^>]+>", "", h1.group(1))).strip() if h1 else slug
    comps = re.findall(r'href="/gen2/(?:ComponentsAndServices|DynamicComponents(?:/[A-Za-z]+)?)/([A-Za-z0-9]{1,40})', t)
    return {"title": title, "gen": gen, "path": path, "components": sorted(set(comps)), "battery": "DevicePower" in comps}


def component_page(name, path):
    t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", "", fetch(path), flags=re.S)))
    return sorted(set(re.findall(r"\b%s\.([A-Z][A-Za-z0-9]{1,40})\b" % re.escape(name), t)))


def api_version():
    m = re.search(r"<h2[^>]*>\s*\[?(\d{1,3}(?:\.\d{1,3}){1,3})\]?", fetch("/gen2/changelog"))
    return m.group(1) if m else ""


def check(known):
    """-> entries that are not in 'known'"""
    idx, new, pages = index(), {"api": "", "devices": {}, "components": {}, "blu": {}}, 0
    api = api_version()
    if api and version(api) > version(known["api"]):
        new["api"] = api
    for g in ("devices", "blu"):
        for slug, (gen, path) in sorted(idx[g].items()):
            if slug not in known[g] and pages < MAX_PAGES:
                pages += 1
                new[g][slug] = device_page(slug, gen, path)
    for name, path in sorted(idx["components"].items()):
        if name not in known["components"] and pages < MAX_PAGES:
            pages += 1
            new["components"][name] = component_page(name, path)
    return valid(new)


def is_empty(c):
    return not (c["api"] or c["devices"] or c["components"] or c["blu"])


def apply(datadir, new, write):
    """take over the result of a check"""
    path = os.path.join(datadir, "catalog.json")
    try:
        with open(path, encoding="utf-8") as fh:
            cur = valid(json.load(fh))
    except (OSError, ValueError):
        cur = valid({})
    new = valid(new)
    cur["api"] = new["api"] or cur["api"]
    for g in ("devices", "components", "blu"):
        cur[g].update(new[g])
    write(path, dict(cur, ts=int(time.time())))
    _cache.clear()
    return cur


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def find(cat, app, gen=0):
    """entry of a device by its 'app' from /shelly: S1PMG3 -> Shelly1PMG3, FloodSG4 -> ShellyFloodS (Gen4)"""
    a = _norm(app)
    if not a:
        return None
    bases = {a, re.sub(r"^s(?=\d)", "", a)}
    for slug, d in cat["devices"].items():
        s = re.sub(r"^shelly", "", _norm(slug))
        if s in bases or (d["gen"] >= 3 and s + "g%d" % d["gen"] in bases):
            if not gen or not d["gen"] or d["gen"] == gen:
                return dict(d, slug=slug)
    return None


def generic(cat, action, payload, native):
    """'newcomp/0/on' -> ("NewComp.Set", {"id": 0, "on": True}); None when the component is handled natively or unknown"""
    m = re.fullmatch(r"([a-z0-9]{1,40})/(\d{1,4})(?:/([A-Za-z]{1,20}))?", action)
    if not m or m.group(1) in native:
        return None
    name = next((n for n in cat["components"] if n.lower() == m.group(1)), None)
    if not name:
        return None
    methods = {x.lower(): x for x in cat["components"][name] if VERBS.match(x)}
    verb, text, params = (m.group(3) or "").lower(), str(payload if payload is not None else "").strip(), {"id": int(m.group(2))}
    if isinstance(payload, dict) or text.startswith("{"):
        body = payload if isinstance(payload, dict) else json.loads(text)
        if not isinstance(body, dict):
            raise ValueError("JSON-Objekt erwartet")
        params = dict(body, **params)
        verb = verb or "set"
    if verb in ("on", "off") or (verb in ("", "set") and text.lower() in ("0", "1", "on", "off", "true", "false")):
        on = verb == "on" or (verb != "off" and text.lower() in ("1", "on", "true"))
        verb, params = "set", dict(params, on=on)
    if verb not in methods:
        raise ValueError("%s kennt %s nicht (möglich: %s)" % (name, verb or "diesen Befehl", ", ".join(sorted(methods.values())) or "nichts"))
    return "%s.%s" % (name, methods[verb]), params


def build():
    """release file: everything documented today (python catalog.py)"""
    global MAX_PAGES
    MAX_PAGES = 1000
    c = check(valid({}))
    with open(BUILTIN, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(c, fh, ensure_ascii=False, indent=0, sort_keys=True)
    print(c["api"], len(c["devices"]), len(c["components"]), len(c["blu"]))


if __name__ == "__main__":
    build()
