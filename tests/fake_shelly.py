# -*- coding: utf-8 -*-
"""Simulated Shelly devices (Gen1 REST with Basic auth, Gen2+ RPC/WebSocket with SHA-256 digest) for tests."""
import base64
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
import net  # noqa: E402


class Base:
    def __init__(self, port=0):
        self.s = socket.socket()
        self.s.bind(("127.0.0.1", port))
        self.s.listen(50)
        self.port = self.s.getsockname()[1]
        self.host = "127.0.0.1:%d" % self.port
        self.log, self.up = [], True
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while self.up:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    def serve(self, c):
        try:
            c.settimeout(60)
            head, rest = net.read_head(c)
            line = head.split("\r\n")[0].split(" ")
            hd = {k.lower(): v for k, v in (x.split(": ", 1) for x in head.split("\r\n")[1:] if ": " in x)}
            if hd.get("upgrade", "").lower() == "websocket":
                return self.websocket(c, hd)
            n = int(hd.get("content-length", 0))
            while len(rest) < n:
                rest += c.recv(65536)
            code, body, extra = self.handle(line[0], line[1], hd, rest.decode())
            b = body if isinstance(body, str) else json.dumps(body)
            c.sendall(("HTTP/1.1 %d X\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n%s\r\n" % (
                code, len(b.encode()), extra)).encode() + b.encode())
        except (OSError, net.NetError):
            pass
        finally:
            c.close()

    def stop(self):
        self.up = False
        self.s.close()


class Gen1(Base):
    def __init__(self, mac="AABBCC000001", type_="SHSW-25", password="", port=0):
        self.mac, self.type, self.password = mac, type_, password
        self.status = {"wifi_sta": {"rssi": -60}, "relays": [{"ison": False}, {"ison": True}],
                       "meters": [{"power": 0, "is_valid": True, "total": 600}, {"power": 12.5, "is_valid": True, "total": 60}],
                       "inputs": [{"input": 0, "event": "", "event_cnt": 0}, {"input": 1, "event": "S", "event_cnt": 3}],
                       "temperature": 41.2, "uptime": 5, "update": {"has_update": True, "new_version": "20230913-112003/v1.14.0-gcb84623"}}
        super().__init__(port)

    def handle(self, method, path, hd, body):
        u = urllib.parse.urlparse(path)
        q = dict(urllib.parse.parse_qsl(u.query))
        self.log.append(path)
        if u.path == "/shelly":
            return 200, {"type": self.type, "mac": self.mac, "auth": bool(self.password), "fw": "20200101-000000/v1.9.0-x"}, ""
        if self.password:
            want = "Basic " + base64.b64encode(("admin:" + self.password).encode()).decode()
            if hd.get("authorization") != want:
                return 401, "401 Unauthorized", 'WWW-Authenticate: Basic realm="Shelly"\r\n'
        if u.path == "/status":
            return 200, self.status, ""
        if u.path == "/ota":
            return 200, {"status": "idle", "has_update": True, "new_version": "20230913-112003/v1.14.0-gcb84623", "old_version": "20200101-000000/v1.9.0-x", "beta_version": "20231107-162940/v1.14.1-rc1-g0617c15"}, ""
        if u.path == "/settings/actions":
            self.acts = getattr(self, "acts", {"out_on_url": [{"index": i, "urls": [], "enabled": False} for i in (0, 1)], "shortpush_url": [{"index": 0, "urls": ["http://u:pw@10.0.0.9/x"], "enabled": True}]})
            if "name" in q:
                e = next(x for x in self.acts[q["name"]] if x["index"] == int(q["index"]))
                e["enabled"], e["urls"] = q["enabled"] == "true", [v for k, v in urllib.parse.parse_qsl(u.query) if k == "urls[]"]
            return 200, {"actions": self.acts}, ""
        if u.path == "/settings":
            self.mqq = {k: v for k, v in q.items() if k.startswith("mqtt_")} or getattr(self, "mqq", {})
            if "name" in q:
                self.devname = q["name"]
            return 200, {"mqtt": {"enable": self.mqq.get("mqtt_enable") == "true", "server": self.mqq.get("mqtt_server", ""), "user": "", "id": self.mqq.get("mqtt_id", "shelly25-000001")}, "coiot": {"enabled": True, "peer": getattr(self, "peer", "mcast")}, "name": getattr(self, "devname", "x"), "relays": [{"name": "Licht"}, {"name": None}], "device": {"hostname": "shelly25-" + self.mac[-6:]}}, ""
        m = re.match(r"/relay/(\d)", u.path)
        if m:
            r = self.status["relays"][int(m.group(1))]
            r["ison"] = {"on": True, "off": False}.get(q.get("turn"), not r["ison"])
            return 200, r, ""
        return 200, {}, ""


class Gen2(Base):
    def __init__(self, mac="AABBCC000002", gen=3, app="S1PMG3", password="", port=0, legacy=False):
        self.mac, self.gen, self.app, self.password, self.legacy = mac, gen, app, password, legacy
        self.id = "shelly-" + mac.lower()
        self.status = {"sys": {"uptime": 10, "available_updates": {"stable": {"version": "1.7.1"}}, "restart_required": False},
                       "wifi": {"rssi": -50}, "cloud": {"connected": False}, "bthome": {}, "ble": {},
                       "switch:0": {"id": 0, "output": False, "apower": 0.0, "voltage": 230.1, "current": 0.0,
                                    "aenergy": {"total": 1234.5, "by_minute": [0, 0, 0], "minute_ts": 1}, "temperature": {"tC": 40.1, "tF": 104.2}},
                       "input:0": {"id": 0, "state": False},
                       "em:0": {"id": 0, "a_act_power": 10, "total_act_power": 30.5}, "emdata:0": {"id": 0, "total_act": 100.0, "total_act_ret": 5},
                       "bthomedevice:200": {"id": 200, "rssi": -61, "battery": 88, "packet_id": 4, "last_updated_ts": time.time()},
                       "bthomesensor:200": {"id": 200, "value": 21.5, "last_updated_ts": time.time()},
                       "bthomesensor:201": {"id": 201, "value": True, "last_updated_ts": time.time()},
                       "blutrv:201": {"id": 201, "target_C": 21, "current_C": 20.3, "pos": 35, "rssi": -70, "battery": 90, "last_updated_ts": time.time()}}
        self.comp_cfg = {"bthomedevice:200": {"id": 200, "addr": "11:22:33:44:55:66", "name": "Fenster Bad"},
                         "bthomesensor:200": {"id": 200, "addr": "11:22:33:44:55:66", "obj_id": 69, "idx": 0},
                         "bthomesensor:201": {"id": 201, "addr": "11:22:33:44:55:66", "obj_id": 45, "idx": 0},
                         "blutrv:201": {"id": 201, "addr": "aa:aa:aa:aa:aa:01", "name": "TRV Büro"}}
        self.hooks = []
        self.mq = {"enable": False, "server": None, "client_id": None, "user": None, "topic_prefix": None, "rpc_ntf": True, "status_ntf": False, "enable_control": True}
        self.name = "Shelly Bad"
        self.udp = {"dst_addr": None, "listen_port": None}
        self.nonces, self.clients, self.calls, self.scripts = {}, [], [], {}
        super().__init__(port)

    # --- auth
    def challenge(self):
        n = int(time.time()) if self.legacy else os.urandom(8).hex()
        self.nonces[str(n)] = 0
        return {"auth_type": "digest", "nonce": n, "nc": 1, "realm": self.id, "algorithm": "SHA-256"}

    def check_http(self, hd, method, path):
        a = net.parse_challenge(hd.get("authorization", ""))
        if not a.get("nonce") in self.nonces or int(a["nc"], 16) <= self.nonces[a["nonce"]]:
            return False
        self.nonces[a["nonce"]] = int(a["nc"], 16)                # replay protection
        h = lambda s: hashlib.sha256(s.encode()).hexdigest()  # noqa: E731
        want = h("%s:%s:%s:%s:auth:%s" % (h("admin:%s:%s" % (self.id, self.password)), a["nonce"], a["nc"], a["cnonce"], h(method + ":" + path)))
        return want == a["response"]

    def check_ws(self, a):
        if not a or str(a.get("nonce")) not in self.nonces:
            return False
        h = lambda s: hashlib.sha256(s.encode()).hexdigest()  # noqa: E731
        want = h("%s:%s:%s:%s:auth:%s" % (h("admin:%s:%s" % (self.id, self.password)), a["nonce"], a.get("nc", 1), a["cnonce"], h("dummy_method:dummy_uri")))
        return want == a["response"]

    def info(self):
        return {"id": self.id, "mac": self.mac, "model": "X", "gen": self.gen, "app": self.app, "ver": "1.7.0", "auth_en": bool(self.password),
                "name": "Test", "auth_domain": self.id}

    def handle(self, method, path, hd, body):
        if path == "/shelly":
            return 200, self.info(), ""
        if path.startswith("/rpc/"):                         # GET form
            u = urllib.parse.urlparse(path)
            p = {}
            for k, v in urllib.parse.parse_qsl(u.query):
                try:
                    p[k] = json.loads(v)
                except ValueError:
                    p[k] = v
            f = self.frame({"id": 1, "method": u.path[5:], "params": p})
            return (200, f["result"], "") if "result" in f else (500, f["error"], "")
        if path != "/rpc":
            return 404, "nope", ""
        f = json.loads(body)
        if self.password and f["method"] != "Shelly.GetDeviceInfo" and not self.check_http(hd, method, path):
            c = self.challenge()
            return 401, "", 'WWW-Authenticate: Digest qop="auth", realm="%s", nonce="%s", algorithm=SHA-256\r\n' % (c["realm"], c["nonce"])
        return 200, self.frame(f), ""

    def frame(self, f):
        try:
            return {"id": f.get("id"), "src": self.id, "dst": f.get("src"), "result": self.call(f["method"], f.get("params") or {})}
        except KeyError as e:
            return {"id": f.get("id"), "src": self.id, "error": {"code": 404, "message": "No handler for %s" % e}}

    def call(self, m, p):
        self.calls.append((m, p))
        if m in ("Shelly.GetStatus",):
            return self.status
        if m == "Sys.GetConfig":
            return {"device": {"name": self.name}, "rpc_udp": dict(self.udp)}
        if m == "Sys.SetConfig" and "device" in p["config"]:
            self.name = p["config"]["device"]["name"]
            return None
        if m == "Sys.SetConfig" and "rpc_udp" in p["config"]:
            self.udp.update(p["config"]["rpc_udp"])
            return {"restart_required": True}
        if m == "Shelly.GetDeviceInfo":
            return self.info()
        if m == "Shelly.ListMethods":
            return {"methods": ["Switch.Set", "Switch.Toggle", "Switch.GetStatus", "Switch.GetConfig", "Shelly.GetStatus", "Shelly.Reboot", "Shelly.ListMethods", "EM.GetStatus", "BluTrv.Call", "BluTrv.GetStatus"]}
        if m == "Sys.GetStatus":
            return self.status["sys"]
        if m == "Shelly.GetConfig":
            return {"sys": {"device": {"name": self.name}}, "switch:0": {"id": 0, "name": "Pumpe"}, "input:0": {"name": None}, "script:1": {"name": "x"}}
        if m == "Shelly.GetComponents":
            keys = sorted(self.comp_cfg)
            part = keys[p.get("offset", 0):p.get("offset", 0) + 2]           # paging
            return {"components": [{"key": k, "status": self.status.get(k, {}), "config": self.comp_cfg[k]} for k in part],
                    "offset": p.get("offset", 0), "total": len(keys), "cfg_rev": 1}
        if m == "Switch.Set":
            self.status["switch:%d" % p["id"]]["output"] = p["on"]
            self.notify("NotifyStatus", {"switch:%d" % p["id"]: {"id": p["id"], "output": p["on"]}})
            return {"was_on": False}
        if m in ("Sys.SetConfig", "Switch.SetConfig", "Cover.GoToPosition", "BluTrv.Call", "Shelly.Reboot", "Light.Set", "Switch.Toggle", "Zigbee.StartNetworkSteering", "BTHome.DeleteSensor", "BTHome.DeleteDevice", "Script.Stop"):
            return None
        if m == "BLE.GetConfig":
            return {"rpc": {"enable": True}}
        if m == "Script.List":
            return {"scripts": [dict(v, id=k) for k, v in self.scripts.items()]}
        if m == "Script.Create":
            self.scripts[1] = {"name": p["name"], "running": False, "code": ""}
            return {"id": 1}
        if m == "Script.PutCode":
            self.scripts[p["id"]]["code"] = (self.scripts[p["id"]]["code"] if p["append"] else "") + p["code"]
            return {"len": 1}
        if m == "Script.SetConfig":
            return {"restart_required": False}
        if m == "Script.Start":
            self.scripts[p["id"]]["running"] = True
            return {}
        if m == "Script.Delete":
            self.scripts.pop(p["id"])
            return None
        if m == "Mqtt.GetConfig":
            return dict({k: v for k, v in self.mq.items() if k != "pass"})
        if m == "Mqtt.SetConfig":
            self.mq.update(p["config"])
            return {"restart_required": True}
        if m == "Mqtt.GetStatus":
            return {"connected": bool(self.mq.get("enable"))}
        if m == "Shelly.CheckForUpdate":
            return {"stable": {"version": "1.7.1"}, "beta": {"version": "1.8.0-beta2"}, "alt": {"S1PMG3ZB": {"name": "Zigbee", "desc": "Zigbee-Firmware", "stable": {"version": "1.7.1"}}}}
        if m == "Shelly.Update":
            return None
        if m == "Webhook.ListAllSupported":
            if self.legacy:
                raise KeyError(m)
            t = [{"switch.on": {}}, {"switch.off": {}}, {"input.button_push": {}}, {"bthomesensor.value_change": {"attrs": [{"name": "value", "type": "number", "desc": "x"}]}},
                 {"switch.apower_change": {"attrs": [{"name": "apower", "type": "number", "desc": "W"}]}}]
            o = p.get("offset", 0)
            return {"types": t[o:o + 2], "offset": o, "total": len(t)}
        if m == "Webhook.ListSupported":
            return {"types": {"switch.on": {}, "temperature.change": {"attrs": []}}}
        if m == "Webhook.List":
            return {"hooks": self.hooks, "rev": 1}
        if m == "Webhook.Create":
            self.hooks.append(dict(p, id=len(self.hooks) + 1))
            return {"id": len(self.hooks), "rev": 2}
        if m == "Webhook.Update":
            next(h for h in self.hooks if h["id"] == p["id"]).update(p)
            return {"rev": 3}
        if m == "Webhook.Delete":
            self.hooks[:] = [h for h in self.hooks if h["id"] != p["id"]]
            return {"rev": 4}
        if m == "Ws.GetConfig":
            return {"enable": bool(getattr(self, "ws", "")), "server": getattr(self, "ws", "") or None}
        if m == "Ws.SetConfig":
            return {"restart_required": True}
        if m == "Zigbee.GetStatus":
            return {"network_state": "joined"}
        if m == "Zigbee.GetConfig":
            return {"enable": True}
        if m == "BTHome.StartDeviceDiscovery":
            def later():
                time.sleep(.3)
                self.notify("NotifyEvent", {"ts": 1, "events": [{"component": "bthome", "event": "device_discovered", "device": {
                    "addr": "77:77:77:77:77:77", "local_name": "SBHT-003C", "rssi": -40, "encrypted": False, "shelly_mfdata": {"model_id": 3}}}]})
                self.notify("NotifyEvent", {"ts": 1, "events": [{"component": "bthome", "event": "discovery_done", "device_count": 1}]})
            threading.Thread(target=later, daemon=True).start()
            return None
        if m == "BTHome.AddDevice":
            self.comp_cfg["bthomedevice:205"] = dict(p["config"], id=205)
            return {"added": "bthomedevice:205"}
        if m == "BTHomeDevice.GetKnownObjects":
            return {"id": p["id"], "objects": [{"obj_id": 1, "idx": 0, "component": None}, {"obj_id": 46, "idx": 0, "component": None}, {"obj_id": 58, "idx": 0, "component": None}]}
        if m == "BTHome.AddSensor":
            return {"added": "bthomesensor:210"}
        raise KeyError(m)

    # --- websocket
    def websocket(self, c, hd):
        acc = base64.b64encode(hashlib.sha1((hd["sec-websocket-key"] + net.GUID).encode()).digest()).decode()
        c.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % acc).encode())
        ws = net.WebSocket(c, False)
        while self.up:
            m = ws.recv(60)
            if not m:
                continue
            f = json.loads(m)
            if self.password and not self.check_ws(f.get("auth")):
                ws.send(json.dumps({"id": f["id"], "src": self.id, "error": {"code": 401, "message": json.dumps(self.challenge())}}))
                continue
            if ws not in self.clients:
                self.clients.append(ws)
            ws.send(json.dumps(self.frame(f)))

    def notify(self, method, params):
        for ws in list(self.clients):
            try:
                ws.send(json.dumps({"src": self.id, "dst": "x", "method": method, "params": params}))
            except net.NetError:
                self.clients.remove(ws)
