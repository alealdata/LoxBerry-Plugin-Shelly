# -*- coding: utf-8 -*-
"""Endurance test: the real daemon loop with devices that come and go, broken data and constant configuration changes.
python soak.py [seconds]"""
import json
import logging
import os
import random
import socket
import sys
import threading
import time

SECS = int(sys.argv[1]) if len(sys.argv) > 1 else 180
sys.argv = sys.argv[:1]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_shelly as T  # noqa: E402
S, F, SC = T.S, T.F, T.SC

PROBLEMS = []


class H(logging.Handler):
    def emit(self, r):
        if r.exc_info or r.levelno >= logging.ERROR:
            PROBLEMS.append(self.format(r))


S.LOG.setLevel(logging.INFO)
S.LOG.addHandler(H())
threading.excepthook = lambda a: PROBLEMS.append("Thread %s: %r" % (a.thread.name, a.exc_value)) if not isinstance(a.exc_value, (OSError, T.net.NetError)) else None
S.mqtt = None                                  # own client below
SC.scan_hosts = lambda extra="": (["127.0.0.%d" % i for i in range(2, 30)], ["test"])


class Client(T.FakeClient):
    def publish(self, t, p="", qos=0, retain=False):
        if len(self.pub) > 2000:
            del self.pub[:1000]
        super().publish(t, p, qos, retain)
        return self

    def wait_for_publish(self, t):
        pass

    def disconnect(self):
        pass

    def loop_stop(self):
        pass


g1 = [F.Gen1(mac="AABBCC0010%02X" % i) for i in range(4)]
g2 = [F.Gen2(mac="AABBCC0020%02X" % i, gen=2 + i % 3, password="pw" if i % 2 else "") for i in range(8)]
devs = [{"id": "a%d" % i, "name": "A %d" % i, "ip": g.host, "mac": g.mac, "gen": 1} for i, g in enumerate(g1)] + \
       [{"id": "b%d" % i, "name": "B %d" % i, "ip": g.host, "mac": g.mac, "gen": g.gen, "password": g.password} for i, g in enumerate(g2)] + \
       [{"id": "bat", "name": "Bat", "ip": "127.0.0.1:1", "mac": "AABBCC003000", "gen": 3, "sleepy": True}]
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    WS = s.getsockname()[1]
base = {"topic": "shelly", "poll_gen1_s": 2, "poll_gen2_s": 10, "autoscan_h": 0, "api_key": "k", "catalog_days": 0, "ws_port": WS, "devices": devs}
S.write_json_atomic(S.CFG_FILE, base)
d = S.Daemon()


def start_client():
    d.client, d.connected = Client(), True


d.mqtt_start = start_client
started, samples, maxgap, last_ts = time.time(), [], [0], [time.time()]


def chaos():
    rnd = random.Random(1)
    while time.time() - started < SECS:
        try:
            k = rnd.randrange(12)
            g = rnd.choice(g2)
            if k == 0:                             # device reboots
                port = g.port
                g.stop()
                for ws in list(g.clients):
                    ws.close()
                g.clients.clear()
                time.sleep(rnd.random() * 2)
                i = g2.index(g)
                g2[i] = F.Gen2(mac=g.mac, gen=g.gen, password=g.password, port=port)
            elif k in (1, 2):
                g.notify("NotifyStatus", {"ts": 1, "switch:0": {"id": 0, "apower": rnd.random() * 100, "output": rnd.random() > .5}})
            elif k == 3:
                g.notify("NotifyEvent", {"ts": 1, "events": [{"component": rnd.choice(["input:0", "sys", "bthomedevice:200", "script:1", 5, None]), "event": rnd.choice(
                    ["single_push", "ota_progress", "ota_success", "config_changed", "lb_bthome", None]), "progress_percent": rnd.choice([5, "x", None]), "data": rnd.choice([{}, None, {"addr": "zz", "data": "!!"}])}, "kaputt"]})
            elif k == 4:                           # broken frames
                g.notify(rnd.choice(["NotifyStatus", "NotifyEvent", "Foo"]), rnd.choice([None, [], {"switch:0": None}, {"events": {}}, {"em:0": {"a": {"b": {}}}}, {"sys": {"available_updates": None}}]))
            elif k == 5:                           # configuration saved
                cfg = json.loads(json.dumps(base))
                rnd.shuffle(cfg["devices"])
                cfg["devices"] = cfg["devices"][:rnd.randrange(5, len(devs) + 1)]
                cfg["topic"] = rnd.choice(["shelly", "shelly2"])
                cfg["friendly_names"] = rnd.random() > .5
                for x in cfg["devices"]:
                    x["enabled"] = rnd.random() > .1
                S.write_json_atomic(S.CFG_FILE, cfg)
                os.utime(S.CFG_FILE, (time.time(), time.time() + rnd.random()))
            elif k == 6:
                for i in range(20):
                    S.queue_job(rnd.choice(["a0", "b1", "all", "nix"]), rnd.choice(["switch/0/on", "off", "foo", "rpc/Sys.GetStatus", "update", "cover/0/open", "__poll", "__ota"]), rnd.choice(["", "1", "{", None, "x;y"]))
            elif k == 7:
                d.coiot_packet(T.coiot("SHHT-1", "AABBCC00%02X%02X" % (rnd.randrange(256), rnd.randrange(256)), {3101: rnd.random()}), "127.0.0.1")
                d.coiot_packet(bytes(rnd.randrange(256) for _ in range(rnd.randrange(60))), "127.0.0.1")
                d.mdns_packet(bytes(rnd.randrange(256) for _ in range(rnd.randrange(60))), "127.0.0.9")
            elif k == 8:                           # battery device reports, garbage clients
                try:
                    ws = T.net.WebSocket.connect("127.0.0.1:%d" % WS, "/")
                    ws.send(json.dumps({"src": "shellyhtg3-aabbcc003000", "method": "NotifyFullStatus", "params": {"ts": 1, "temperature:0": {"id": 0, "tC": rnd.random()}}}))
                    ws.send("{kaputt")
                    ws.close()
                except T.net.NetError:
                    pass
                c = socket.create_connection(("127.0.0.1", WS), 2)
                c.sendall(b"\x00\xff" * 10)
                c.close()
            elif k == 9:
                d.long_start(rnd.choice([0, 1, 36]))
            elif k == 10:                          # broker lost and back
                c = d.client
                if c:
                    d.on_disconnect(c, None, 0)
                    time.sleep(.1)
                    d.on_connect(c, None, {}, 0)
            else:
                d.z2m_message("zigbee2mqtt/" + rnd.choice(["bridge/devices", "bridge/info", "bridge/state", "x", "x/availability"]), rnd.choice(["[]", "{}", "null", "kaputt", '[{"friendly_name":"x","definition":{"exposes":[{"property":"state"}]}}]', '{"state":"ON","action":"single"}', "[1,2]", '"x"']))
        except Exception as e:  # noqa: BLE001
            PROBLEMS.append("chaos %d: %r" % (k, e))
        st = S.read_json(S.STATE_FILE, {}) or {}
        maxgap[0] = max(maxgap[0], time.time() - (st.get("ts") or time.time()))
        samples.append(threading.active_count())
        time.sleep(.15)
    d.stopping = True


threading.Thread(target=chaos, daemon=True).start()
d.run()
third = max(1, len(samples) // 3)
print("Runden %d, Threads Mittel Anfang %.0f / Ende %.0f, max %d" % (len(samples), sum(samples[:third]) / third, sum(samples[-third:]) / third, max(samples)))
print("größter Abstand der Statusdatei: %.1f s, WebSocket-Zähler: %d, Geräte im Status: %d, entdeckt: %d" % (maxgap[0], d.ws_conns, len(d.devstate), len(d.discovered)))
ghosts = set(d.devstate) - {x["id"] for x in d.cfg["devices"]}
print("Geistereinträge:", ghosts or "keine")
uniq = {}
for p in PROBLEMS:
    uniq[p[:300] if "Traceback" not in p else p[-600:]] = uniq.get(p[:300] if "Traceback" not in p else p[-600:], 0) + 1
print("Probleme:", len(PROBLEMS))
for p, n in sorted(uniq.items(), key=lambda x: -x[1])[:12]:
    print("%dx %s" % (n, p))
