# -*- coding: utf-8 -*-
"""Runs the web UI without LoxBerry: simulated devices + real daemon + a small stand-in for ajax.php.
python ui_server.py [port]"""
import http.server
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["LBHOMEDIR"] = tempfile.mkdtemp()
sys.argv = sys.argv[:2]
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8123
sys.path.insert(0, HERE)
import test_shelly as T  # noqa: E402
S, F, SC = T.S, T.F, T.SC
WEB = os.path.join(HERE, "..", "webfrontend", "htmlauth")

g1 = F.Gen1()
g3 = F.Gen2(mac="AABBCC000003", gen=3, app="S1PMG3")
g4 = F.Gen2(mac="AABBCC000004", gen=4, app="S2PMG4")
g4.status.update({"zigbee": {"network_state": "joined"}, "cover:0": {"id": 0, "state": "open", "current_pos": 60, "apower": 0},
                  "rgbw:0": {"id": 0, "output": True, "brightness": 40, "rgb": [255, 120, 0], "white": 5}})
g3.mq["topic_prefix"], g3.mq["enable"], g4.mq["topic_prefix"] = "shellies/bad", True, "shellies/wohnen"
new = F.Gen2(mac="AABBCC000009", gen=2, app="Plus1PM")
d = T.make({"z2m_enabled": True, "devices": [
    {"id": "kueche", "name": "Küche <b>", "ip": g1.host, "mac": g1.mac, "gen": 1, "product": "2.5"},
    {"id": "bad", "name": "Bad", "ip": g3.host, "mac": g3.mac, "gen": 3, "product": "1PM Gen3"},
    {"id": "wohnen", "name": "Wohnen", "ip": g4.host, "mac": g4.mac, "gen": 4, "product": "2PM Gen4"},
    {"id": "ht", "name": "H&T Keller", "ip": "10.0.0.9", "mac": "AABBCC0000F1", "gen": 1, "product": "H&T", "sleepy": True}]})
for x in d.cfg["devices"]:
    x["enabled"] = True
S.write_json_atomic(S.CFG_FILE, dict(S.read_json(S.CFG_FILE), devices=[dict(x, enabled=True) for x in d.cfg["devices"]]))
d.merge_scan([SC.describe(new.info(), new.host)])
d.z2m_message("zigbee2mqtt/bridge/state", '{"state":"online"}')
d.z2m_message("zigbee2mqtt/bridge/devices", json.dumps([{"ieee_address": "0x1", "type": "Router", "friendly_name": "Stehlampe", "definition": {
    "vendor": "IKEA", "model": "L1", "exposes": [{"features": [{"property": "state"}, {"property": "brightness"}]}]}}]))
d.z2m_message("zigbee2mqtt/Stehlampe", '{"state":"ON","brightness":127,"linkquality":96}')


os.makedirs(S.SYSDIR, exist_ok=True)
S.write_json_atomic(os.path.join(S.SYSDIR, "mqttgateway.json"), {"Main": {"use_http": "1", "use_udp": "0"}, "subscriptions": [{"id": "fremd/#", "toMS": []}, {"id": "shelly/#", "toMS": []}]})


def loop():
    while True:
        d.process_queue()
        d.reload_config()
        d.sync_workers()
        d.state_dirty = True
        d.write_state()
        d.gateway_tick(time.time() + 30)
        time.sleep(.5)


threading.Thread(target=loop, daemon=True).start()


class A:
    def __init__(self, action, q):
        for k in ("dev", "cmd", "payload", "filter", "name", "file", "type", "src", "addr", "key", "host"):
            setattr(self, k, q.get(k, ""))
        self.seconds, self.action = 10, action


def ajax(a, q, body):
    if a in ("get", "state"):
        return {"ok": True, "cfg": S.read_json(S.CFG_FILE), "state": S.read_json(S.STATE_FILE), "daemon": "running", "stale": False}
    if a == "save":
        cfg = S.read_json(S.CFG_FILE)
        cfg.update({k: v for k, v in body.items() if k in ("devices", "ble")})
        cfg.update(body.get("general") or {})
        S.write_json_atomic(S.CFG_FILE, cfg)
        return {"ok": True, "cfg": cfg}
    try:
        if a == "scan":
            S.write_json_atomic(S.SCAN_FILE, {"running": False, "done": 3, "total": 3, "found": [SC.describe(new.info(), new.host)], "nets": ["127.0.0.1/32"], "ts": time.time()})
            return {"ok": True}
        if a == "scan_status":
            return {"ok": True, "scan": S.read_json(S.SCAN_FILE)}
        if a.startswith("ble_script"):
            return S.cli_ble(A("ble-script", dict(q, type="status" if a.endswith("status") else q.get("type", ""))))
        if a.startswith("ble_"):
            return S.cli_ble(A(a.replace("_", "-"), q))
        if a.startswith("zigbee"):
            return S.cli_zigbee(A("zigbee", dict(q, type="status" if a.endswith("status") else q["type"])))
        if a == "probe":
            return S.cli_probe(A(a, {"filter": q["ip"]}))
        if a == "backups":
            return S.cli_backup(A("backups", q))
        if a == "names_write":
            return S.cli_names_write(A(a, q))
        if a == "miniservers":
            return {"ok": True, "miniservers": {"1": {"name": "Haus", "ip": "10.0.0.3"}}}
        if a == "mqtt_stamp":               # like ajax.php: modification times only
            import hashlib
            fs = [S.CFG_FILE] + [os.path.join(S.SYSDIR, n) for n in ("mqttgateway.json", "subscriptions.json", "general.json")]
            m = "|".join("%s:%s" % (int(os.path.getmtime(p)), os.path.getsize(p)) if os.path.exists(p) else ":" for p in fs)
            return {"ok": True, "stamp": hashlib.md5(m.encode()).hexdigest()}
        if a.startswith("mqtt_"):
            f = os.path.join(S.LOGDIR, "mq.json")
            S.write_json_atomic(f, body or {})
            if a == "mqtt_test":
                def fake_broker(cfg, topic, payload, listen=()):            # no broker here: straight to the daemon
                    base = cfg["topic"] + "/cmd/"
                    if topic.startswith(base) and "broken" not in topic:
                        with d.lock:
                            d.plugin_command(topic[len(base):], payload)
                    return True, [[listen[0].replace('#', 'switch/0/output'), '1']] if listen else []
                S.mqtt_send = fake_broker
            x = A(a.replace("_", "-"), q)
            x.file = f
            return S.cli_mqtt(x)
        if a.startswith("fw_"):
            f = os.path.join(S.LOGDIR, "fw.json")
            S.write_json_atomic(f, body or {})
            x = A(a.replace("_", "-"), dict(q, dev=(body or q).get("dev", "")))
            x.file = f
            return S.cli_firmware(x)
        if a.startswith("action_"):
            f = os.path.join(S.LOGDIR, "act.json")
            S.write_json_atomic(f, body or {})
            x = A(a.replace("_", "-"), dict(q, dev=(body or q).get("dev", ""), key=q.get("hook", "")))
            x.file = f
            return S.cli_actions(x)
        if a == "gwfile":                   # test only: look at / change the file of the gateway
            p = S.GW.path_of(S.SYSDIR, S.gw_version())
            if body is not None:
                S.write_json_atomic(p, body)
            return {"ok": True, "data": S.read_json(p)}
        if a == "gwver":
            S.write_json_atomic(S.GENERAL_JSON, dict(S.read_json(S.GENERAL_JSON, {}), Mqtt={"Gatewayversion": int(q["v"])}))
            return {"ok": True}
        if a == "devname":                  # test only: rename in the device itself
            g3.name = q["name"]
            g3.notify("NotifyEvent", {"ts": 1, "events": [{"component": "sys", "event": "config_changed"}]})
            return {"ok": True}
        if a == "name_set":
            return S.cli_name_set(A("name-set", q))
        if a.startswith("catalog"):
            if a == "catalog_check":
                S.catalog_check()
            if a == "catalog_apply":
                S.catalog_apply()
            return {"ok": True, "catalog": S.catalog_status()}
        if a == "longscan":
            d.long_start(float(q.get("hours") or 0))
            return {"ok": True, "result": "Langzeitsuche läuft"}
        if a.startswith("udp_"):
            S.miniservers = lambda: {"1": {"name": "Haus", "ip": "10.0.0.3"}, "2": {"name": "Garage", "ip": "10.0.0.4"}}
            S.resolve_miniserver = lambda v: {"1": "10.0.0.3", "2": "10.0.0.4"}.get(str(v), str(v))
            return S.cli_udp(A(a.replace("_", "-"), dict(q, key=q.get("port", ""))))
        if a == "log":
            return {"ok": True, "log": "Testlog"}
        fn = {"send": S.cli_send, "raw": S.cli_raw, "connect": S.cli_connect}[a]
        return fn(A(a, q))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def out(self, ctype, data):
        self.send_response(200)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if getattr(self, "fname", ""):
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % self.fname)
        self.end_headers()
        self.wfile.write(data if isinstance(data, bytes) else data.encode())

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        n = int(self.headers.get("Content-Length") or 0)
        raw, body = self.rfile.read(n).decode() if n else "", None
        if "json" in (self.headers.get("Content-Type") or ""):
            body = json.loads(raw)
        else:
            q.update(urllib.parse.parse_qsl(raw))
        if q.get("a") == "template":
            try:
                if q["type"] == "in_shelly":
                    r = S.cli_udp(A("udp-values", dict(q, type="template")))
                    name, x = r["name"], r["content"]
            except ValueError as e:
                return self.out("text/plain", "Fehler: %s" % e)
            self.fname = name
            return self.out("application/xml", x)
        if u.path.endswith("ajax.php"):
            return self.out("application/json", json.dumps(ajax(q.get("a"), q, body), default=str))
        if u.path.endswith("ui.js"):
            return self.out("application/javascript", open(os.path.join(WEB, "ui.js"), encoding="utf-8").read())
        if u.path.endswith("ui.css"):
            return self.out("text/css", open(os.path.join(WEB, "ui.css"), encoding="utf-8").read())
        html = open(os.path.join(WEB, "index.php"), encoding="utf-8").read()
        for k, v in (("tab", q.get("tab", "overview")), ("sub", q.get("sub", "")), ("apiBase", "http://lb/plugins/shellymgr/api.php"), ("pluginVersion", "test"), ("lbIp", "10.0.0.2")):
            html = html.replace("<?= json_encode($%s, $js) ?>" % k, json.dumps(v))
        html = re.sub(r"<\?.*?\?>", "", html, flags=re.S)
        nav = " | ".join('<a href="index.php?tab=%s">%s</a>' % (t, t) for t in ("overview", "devices", "sensors", "loxone", "settings"))
        self.out("text/html", "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><body style='font-family:sans-serif'>%s%s" % (nav, html))
    do_POST = do_GET


http.server.ThreadingHTTPServer.request_queue_size = 64
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
