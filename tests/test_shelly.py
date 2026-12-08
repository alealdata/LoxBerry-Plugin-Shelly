# -*- coding: utf-8 -*-
"""python test_shelly.py  - end-to-end tests against simulated devices (no hardware, no broker)"""
import base64
import json
import os
import struct
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["LBHOMEDIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
sys.path.insert(0, HERE)
import bthome as BT  # noqa: E402
import commands as CM  # noqa: E402
import fake_shelly as F  # noqa: E402
import gen1 as G1  # noqa: E402
import gen2 as G2  # noqa: E402
import net  # noqa: E402
import scan as SC  # noqa: E402
import shelly as S  # noqa: E402

for d in (S.CONFIGDIR, S.DATADIR, S.LOGDIR, S.QUEUE_DIR):
    os.makedirs(d, exist_ok=True)


def eq(a, b):
    assert a == b, "%r != %r" % (a, b)


def wait(cond, secs=8, what=""):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return
        time.sleep(.05)
    raise AssertionError("Timeout: %s" % what)


def raises(exc, fn, *a):
    try:
        fn(*a)
    except exc:
        return
    raise AssertionError("%s nicht ausgelöst" % exc)


# ---------------------------------------------------------------- pure functions
def test_commands():
    p = CM.parse
    eq(p("switch/0", "1"), ("switch", 0, {"op": "on"}, None))
    eq(p("switch/1", "1;60"), ("switch", 1, {"op": "on"}, 60.0))
    eq(p("on/1", "1", {"light/1/output": False}), ("light", 1, {"op": "on"}, None))
    eq(p("power", "0.0"), ("switch", 0, {"op": "off"}, None))
    eq(p("light/0", "0"), ("light", 0, {"op": "off"}, None))
    eq(p("light/0", "40"), ("light", 0, {"op": "on", "brightness": 40.0}, None))
    eq(p("light/0/brightness", "0"), ("light", 0, {"op": "off"}, None))
    eq(p("light/0", '{"on":true,"brightness":20,"transition":2000}')[2], {"op": "on", "brightness": 20, "transition": 2000})
    eq(p("rgb/0/color", "#FF8000")[2], {"op": "on", "red": 255, "green": 128, "blue": 0})
    eq(p("rgb/0/loxcolor", "100")[2], {"op": "on", "red": 255, "green": 0, "blue": 0, "brightness": 100})
    eq(p("rgb/0/loxcolor", "50025000")[2], {"op": "on", "red": 0, "green": 127, "blue": 255, "brightness": 50})
    eq(p("rgb/0/loxcolor", "200502700")[2], {"op": "on", "brightness": 50, "ct": 2700})
    eq(p("rgb/0/loxcolor", "0")[2], {"op": "off"})
    eq(p("cover/0", "open")[2], {"op": "open"})
    eq(p("cover/0", "30")[2], {"op": "position", "pos": 30.0})
    eq(p("cover/0/loxposition", "30")[2], {"op": "position", "pos": 70.0})
    eq(p("loxposition", "0")[2], {"op": "position", "pos": 100})
    eq(p("target", "21,5")[2], {"op": "target", "target": 21.5})
    eq(p("boolean/200", "1"), ("boolean", 200, {"value": True}, None))
    eq(p("text/200", "hallo")[2], {"value": "hallo"})
    eq(p("button/200", "1")[2], {"value": ""})
    for a, v in (("foo", "1"), ("switch/0/bar", "1"), ("switch/0", "abc"), ("cover/0", "xyz"), ("light/0", "{kaputt"), ("", "")):
        raises(ValueError, p, a, v)
    # requests per generation
    eq(G1.request_for("switch", 1, {"op": "on"}, "SHSW-25", 60), "/relay/1?turn=on&timer=60")
    eq(G1.request_for("cover", 0, {"op": "position", "pos": 30.0}), "/roller/0?go=to_pos&roller_pos=30")
    eq(G1.request_for("light", 0, {"op": "on", "brightness": 40.0}, "SHDM-2"), "/light/0?turn=on&brightness=40")
    eq(G1.request_for("rgbw", 0, {"op": "on", "red": 1, "green": 2, "blue": 3, "brightness": 9}, "SHRGBW2"),
       "/color/0?turn=on&red=1&green=2&blue=3&gain=9")
    eq(G1.request_for("light", 2, {"op": "off"}, "SHRGBW2"), "/white/2?turn=off")
    eq(G1.request_for("thermostat", 0, {"op": "target", "target": 21.5}), "/settings/thermostats/0?target_t_enabled=1&target_t=21.5")
    eq(G2.request_for("switch", 0, {"op": "on"}, 5), ("Switch.Set", {"id": 0, "on": True, "toggle_after": 5.0}))
    eq(G2.request_for("rgb", 0, {"op": "on", "red": 1, "green": 2, "blue": 3}), ("RGB.Set", {"id": 0, "on": True, "rgb": [1, 2, 3]}))
    eq(G2.request_for("cover", 0, {"op": "position", "pos": 55.0}), ("Cover.GoToPosition", {"id": 0, "pos": 55}))
    eq(G2.request_for("blutrv", 201, {"op": "target", "target": 21.0}), ("BluTrv.Call", {"id": 201, "method": "TRV.SetTarget", "params": {"target_C": 21.0, "id": 0}}))
    raises(ValueError, G1.request_for, "boolean", 200, {"value": True})


def test_flatten():
    f = G1.flatten(F.Gen1().status, "SHSW-25")
    eq(f["switch/1/output"], True)
    eq(f["switch/0/energy"], 10.0)
    eq(f["input/1/state"], True)
    eq(f["sys/device_temp"], 41.2)
    eq(f["sys/update"], True)
    f = G1.flatten({"tmp": {"tC": 21.4, "is_valid": True}, "hum": {"value": 55, "is_valid": True}, "bat": {"value": 80, "voltage": 2.9}}, "SHHT-1")
    eq(f, {"temperature/0/tC": 21.4, "humidity/0/rh": 55, "devicepower/0/battery": 80, "devicepower/0/voltage": 2.9})
    f = G1.flatten({"rollers": [{"state": "open", "current_pos": 40, "power": 90, "positioning": True}], "meters": [{"power": 90, "is_valid": True, "total": 6}]}, "SHSW-25")
    eq((f["cover/0/state"], f["cover/0/position"], f["cover/0/energy"]), ("opening", 40, .1))
    f = G1.flatten({"emeters": [{"power": 5, "total": 99, "is_valid": True}], "relays": [{"ison": True}], "total_power": 5}, "SHEM-3")
    eq((f["em1/0/energy"], f["em/0/power"], f["switch/0/output"]), (99, 5, True))
    f = G1.flatten({"lights": [{"ison": True, "mode": "color", "gain": 60, "red": 9}], "mode": "color", "meters": [{"power": 3, "is_valid": True}]}, "SHRGBW2")
    eq((f["rgbw/0/output"], f["rgbw/0/brightness"], f["rgbw/0/power"]), (True, 60, 3))
    f = G1.flatten({"sensor": {"state": "open", "is_valid": True}, "lux": {"value": 5, "is_valid": True}, "accel": {"tilt": 10, "vibration": 0}}, "SHDW-2")
    eq((f["door/0/open"], f["illuminance/0/lux"], f["vibration/0/state"]), (True, 5, False))
    f = G2.flatten(F.Gen2().status)
    eq((f["switch/0/power"], f["switch/0/energy"], f["switch/0/device_temp"]), (0.0, 1234.5, 40.1))
    eq((f["em/0/power"], f["em/0/energy"], f["em/0/energy_returned"]), (30.5, 100.0, 5))
    eq((f["wifi/rssi"], f["sys/update"]), (-50, True))
    assert not any(k.startswith(("bthome", "blutrv", "cloud")) for k in f), f
    eq(G2.flatten({"devicepower:0": {"id": 0, "battery": {"V": 5.1, "percent": 77}, "external": {"present": False}}}),
       {"devicepower/0/voltage": 5.1, "devicepower/0/battery": 77, "devicepower/0/external": False})


def test_bthome():
    r = BT.decode(bytes([0x40, 0x00, 5, 0x01, 100, 0x02]) + struct.pack("<h", -512) + bytes([0x2D, 1, 0x3A, 4]))
    eq(r["values"], {"battery": 100, "temperature": -5.12, "window": True})
    eq((r["events"], r["packet_id"]), ([(0, "long_push", 0)], 5))
    r = BT.decode(base64.b64encode(bytes([0x44, 0x00, 9, 0x3A, 0, 0x3A, 1, 0x3A, 0, 0x3A, 0])).decode())
    eq(r["events"], [(1, "single_push", 0)])
    eq(BT.decode(bytes([0x40, 0x01]))["values"], {})                # truncated
    raises(BT.BTHomeError, BT.decode, b"")
    raises(BT.BTHomeError, BT.decode, b"\x20\x01")
    raises(BT.BTHomeError, BT.decode, b"\x41" + b"1" * 20)
    # example of the BTHome specification
    data = bytes.fromhex("41a47266c95f730011223378237214")
    r = BT.decode(data, "54:48:E6:8F:80:A5", "231d39c1d7cc1ab1aee224cd096db932")
    eq(r["values"], {"temperature": 25.06, "humidity": 50.55})
    raises(BT.BTHomeError, BT.decode, data, "54:48:E6:8F:80:A5", "0" * 32)
    eq(BT._aes(BT._expand(bytes(range(16))), bytes.fromhex("00112233445566778899aabbccddeeff")).hex(), "69c4e0d86a7b0430d8cdb78070b4c55a")
    for a, n in (("S1PMG3", "1PM Gen3"), ("S1G4", "1 Gen4"), ("Plus1PM", "Plus 1PM"), ("Pro4PM", "Pro 4PM"), ("MiniPMG3", "Mini PM Gen3"),
                 ("PlugSG3", "Plug S Gen3"), ("PlusHT", "Plus H&T"), ("FourPro", "Four Pro")):
        eq(G2.product_name(a, ""), n)


def coiot(model, mac, values, serial=1):
    def opt(delta, val):
        n = len(val)
        out = b""
        d = delta if delta < 13 else 13 if delta < 269 else 14
        ln = n if n < 13 else 13
        out += bytes([d << 4 | ln])
        if d == 13:
            out += bytes([delta - 13])
        elif d == 14:
            out += struct.pack("!H", delta - 269)
        if ln == 13:
            out += bytes([n - 13])
        return out + val
    dev = ("%s#%s#2" % (model, mac)).encode()
    return (b"\x50\x1e\x00\x01" + opt(11, b"cit") + opt(0, b"s") + opt(3332 - 11, dev) + opt(3412 - 3332, b"\x00\x10") +
            opt(8, struct.pack("!H", serial)) + b"\xff" + json.dumps({"G": [[0, k, v] for k, v in values.items()]}).encode())


def test_coiot():
    p = G1.parse_coiot(coiot("SHHT-1", "AABBCC0000F1", {3101: 21.5, 3103: 44, 3111: 90}, 7))
    eq((p["model"], p["mac"], p["serial"]), ("SHHT-1", "AABBCC0000F1", 7))
    eq(G1.coiot_flat(p["values"]), {"temperature/0/tC": 21.5, "humidity/0/rh": 44, "devicepower/0/battery": 90})
    eq(G1.coiot_flat({3101: 999, 3108: -1}), {})
    for junk in (b"", b"\x50", b"\x50\x1e\x00\x01\xff{}", os.urandom(60)):
        try:
            G1.parse_coiot(junk)
        except IndexError:
            pass


def test_networks():
    eq(SC.parse_networks("10.0.0.5-7, 10.0.0.9"), ["10.0.0.5", "10.0.0.6", "10.0.0.7", "10.0.0.9"])
    eq(len(SC.parse_networks("192.168.1.0/24")), 254)
    for bad in ("abc", "10.0.0.0/8", "10.0.0.9-10.0.0.1", "10.0.0.1-99999"):
        raises(SC.ScanError, SC.parse_networks, bad)


# ---------------------------------------------------------------- HTTP / auth
def test_auth():
    d = F.Gen2(password="geheim")
    dev = {"ip": d.host, "password": "geheim"}
    for _ in range(3):
        eq(G2.rpc(dev, "Sys.GetStatus")["uptime"], 10)      # nonce reuse with counter
    raises(net.AuthError, G2.rpc, {"ip": d.host, "password": "falsch"}, "Sys.GetStatus")
    raises(net.AuthError, G2.rpc, {"ip": d.host, "password": ""}, "Sys.GetStatus")
    raises(G2.RpcError, G2.rpc, dev, "Foo.Bar")
    d.nonces.clear()                                        # nonce expired -> renegotiated
    eq(G2.rpc(dev, "Sys.GetStatus")["uptime"], 10)
    g = F.Gen1(password="pw1")
    eq(G1.status({"ip": g.host, "user": "admin", "password": "pw1"})["uptime"], 5)
    raises(net.AuthError, G1.status, {"ip": g.host, "password": "x"})
    raises(net.NetError, G1.status, {"ip": "127.0.0.1:1"})


def test_probe():
    a, b = F.Gen1(), F.Gen2(gen=4, app="S1G4")
    r = SC_PROBE("127.0.0.1", port=a.port)
    eq((r["gen"], r["product"], r["fw"], r["mac"]), (1, "2.5", "1.9.0", "AABBCC000001"))
    r = SC_PROBE("127.0.0.1", port=b.port)
    eq((r["gen"], r["product"], r["fw"]), (4, "1 Gen4", "1.7.0"))
    for junk in ({}, [], {"mac": "zz"}, {"mac": "AABBCC000001"}, {"gen": 2, "mac": 5}):
        eq(SC.describe(junk, "x"), None)


# ---------------------------------------------------------------- daemon
class FakeClient:
    def __init__(self):
        self.pub, self.subs = [], set()

    def publish(self, t, p="", qos=0, retain=False):
        self.pub.append((t, p, retain))

    def subscribe(self, t, qos=0):
        self.subs.add(t)

    def unsubscribe(self, t):
        self.subs.discard(t)

    def last(self, t):
        for a, p, _r in reversed(self.pub):
            if a == t:
                return p
        return None

    def all(self, t):
        return [p for a, p, _r in self.pub if a == t]


SC_PROBE = SC.probe


def probe_with_port(ip, timeout=1.5, port=80):          # "host:port" addresses of the simulators
    h, _, p = ip.partition(":")
    return SC_PROBE(h, timeout, int(p or 80))


SC.probe = probe_with_port


def make(cfg):
    base = {"topic": "shelly", "poll_gen1_s": 2, "autoscan_h": 0, "api_key": "k"}
    base.update(cfg)
    S.write_json_atomic(S.CFG_FILE, base)
    d = S.Daemon()
    d.client, d.connected, d.broker = FakeClient(), True, {"host": "x", "port": 1}
    return d


def test_daemon_gen1():
    g = F.Gen1(password="pw")
    d = make({"devices": [{"name": "Küche", "ip": g.host, "mac": g.mac, "gen": 1, "password": "pw"}]})
    d.sync_workers()
    c = d.client
    wait(lambda: c.last("shelly/kueche/switch/1/output") == "1", what="gen1 status")
    eq(c.last("shelly/kueche/online"), "1")
    eq(d.dstate("kueche")["host"], "shelly25-000001")
    eq((d.dstate("kueche")["dev_name"], d.dstate("kueche")["dev_channels"]), ("x", {"switch/0": "Licht"}))
    eq(c.last("shelly/kueche/switch/0/energy"), "10")
    eq(c.all("shelly/kueche/input/1/single_push"), [])          # old counter is no event
    g.status["inputs"][1].update(event_cnt=4, event="L")
    wait(lambda: c.all("shelly/kueche/input/1/long_push") == [1, 0] or c.all("shelly/kueche/input/1/long_push") == ["1", "0"], what="event")
    d.plugin_command("kueche/switch/0", "1;30")
    wait(lambda: "/relay/0?turn=on&timer=30" in g.log, what="relay command")
    wait(lambda: c.last("shelly/kueche/switch/0/output") == "1", 3, "immediate status after command")
    # CoIoT wakes the poller
    d.cfg["poll_gen1_s"] = 60
    time.sleep(2.2)
    g.status["relays"][1]["ison"] = False
    d.coiot_packet(coiot("SHSW-25", g.mac[-6:], {1101: 0}), "127.0.0.1")
    wait(lambda: c.last("shelly/kueche/switch/1/output") == "0", 3, "coiot wake")
    # a command of the web UI (own process) is visible at once as well
    g.status["relays"][1]["ison"] = True
    S.queue_job("kueche", "__poll", "")
    d.process_queue()
    wait(lambda: c.last("shelly/kueche/switch/1/output") == "1", 3, "poll job")
    d.cfg["poll_gen1_s"] = 2
    n = g.port
    g.stop()
    d.workers["kueche"].wake.set()
    wait(lambda: c.last("shelly/kueche/online") == "0", 30, "offline")
    F.Gen1(password="pw", port=n)
    d.workers["kueche"].wake.set()
    wait(lambda: c.last("shelly/kueche/online") == "1", 30, "online again")
    d.stopping = True
    d.workers["kueche"].stop()


def test_gen1_poll_saving():
    """CoIoT arrives: every change wakes the poller, the routine poll drops to once a minute"""
    g = F.Gen1()
    d = make({"poll_gen1_s": 2, "devices": [{"name": "Flur", "ip": g.host, "mac": g.mac, "gen": 1}]})
    d.sync_workers()
    wait(lambda: d.client.last("shelly/flur/online") == "1", what="online")
    polls = lambda: sum("/status" in x for x in g.log)  # noqa: E731
    d.coiot_seen["flur"] = time.time()
    d.workers["flur"].wake.set()
    time.sleep(0.6)
    n = polls()
    time.sleep(3)
    eq(polls(), n)                                  # no routine poll while CoIoT is alive
    d.coiot_seen.clear()                            # CoIoT gone: back to poll_gen1_s
    d.workers["flur"].wake.set()
    time.sleep(0.6)
    n = polls()
    wait(lambda: polls() > n, 4, "poll without CoIoT")
    # gateway: the minute run only when values appear or disappear
    sig = d.value_sig()
    eq(d.value_sig(), sig)
    d.ble["aa"] = {"id": "ble_aa"}
    eq(d.value_sig() != sig, True)
    d.ble.pop("aa")
    d.stopping = True
    d.workers["flur"].stop()


def gen2_daemon(legacy):
    g = F.Gen2(password="geheim", legacy=legacy)
    d = make({"default_password": "geheim", "devices": [{"name": "Bad", "ip": g.host, "mac": g.mac, "gen": 3}]})
    d.sync_workers()
    c = d.client
    wait(lambda: g.clients, what="websocket auth")
    eq(c.last("shelly/bad/switch/0/voltage"), "230.1")
    # BTHome devices of the gateway
    eq(c.last("shelly/ble_fenster_bad/temperature"), "21.5")
    eq(c.last("shelly/ble_fenster_bad/window"), "1")
    eq(c.last("shelly/ble_fenster_bad/battery"), "88")
    eq(c.last("shelly/ble_trv_buero/target_C"), "21")
    # push
    d.plugin_command("bad/switch/0/on", "")
    wait(lambda: c.last("shelly/bad/switch/0/output") == "1", 3, "push after command")
    g.notify("NotifyStatus", {"ts": 1, "switch:0": {"id": 0, "apower": 99.5}})
    wait(lambda: c.last("shelly/bad/switch/0/power") == "99.5", 3, "push")
    eq(c.last("shelly/bad/switch/0/output"), "1")                # merged, not replaced
    g.notify("NotifyEvent", {"ts": 1, "events": [{"component": "input:0", "id": 0, "event": "double_push", "ts": 1}]})
    wait(lambda: len(c.all("shelly/bad/input/0/double_push")) == 2, 3, "input event")
    eq(d.dstate("bad")["update_version"], "1.7.1")
    # BTHome button + sensor push
    g.notify("NotifyEvent", {"events": [{"component": "bthomedevice:200", "id": 200, "event": "single_push", "idx": 1, "channel": -1, "ts": 1, "sensors": None}]})
    wait(lambda: len(c.all("shelly/ble_fenster_bad/button/1/single_push")) == 2, 3, "ble button")
    eq(d.ble["112233445566"]["events"], ["button/1/single_push"])
    eq(d.dstate("bad")["inputs"], [0])
    eq(d.dstate("bad")["host"], "shelly-aabbcc000002")
    eq((d.dstate("bad")["dev_name"], d.dstate("bad")["dev_channels"]), ("Shelly Bad", {"switch/0": "Pumpe"}))
    d.set_host(d.devices()[0], "x.evil/<b>")
    eq(d.dstate("bad")["host"], "shelly-aabbcc000002")
    g.notify("NotifyStatus", {"bthomesensor:200": {"id": 200, "value": 19.25, "last_updated_ts": time.time() + 1}})
    wait(lambda: c.last("shelly/ble_fenster_bad/temperature") == "19.25", 3, "ble push")
    g.notify("NotifyStatus", {"bthomesensor:200": {"id": 200, "value": 5, "last_updated_ts": 5}})        # stale reading
    time.sleep(.3)
    eq(c.last("shelly/ble_fenster_bad/temperature"), "19.25")
    # TRV command through the gateway
    d.plugin_command("ble_trv_buero/target", "22.5")
    wait(lambda: ("BluTrv.Call", {"id": 201, "method": "TRV.SetTarget", "params": {"target_C": 22.5, "id": 0}}) in g.calls, 3, "trv")
    # rpc is locked unless enabled
    d.plugin_command("bad/rpc/Shelly.Reboot", "")
    time.sleep(.4)
    assert not any(m == "Shelly.Reboot" for m, _ in g.calls)
    d.plugin_command("bad/rpc/Shelly.Reboot", "", True)
    wait(lambda: any(m == "Shelly.Reboot" for m, _ in g.calls), 3, "rpc")
    return d, g, c


def test_daemon_gen2():
    d, g, c = gen2_daemon(False)
    # scanner script: unknown devices are only listed, adopted ones published, duplicates suppressed
    adv = bytes([0x40, 0x00, 7, 0x01, 50, 0x3A, 1])
    ev = {"component": "script:1", "id": 1, "event": "lb_bthome", "data": {"addr": "99:88:77:66:55:44", "rssi": -44, "name": "SBBT", "data": base64.b64encode(adv).decode()}}
    g.notify("NotifyEvent", {"events": [ev]})
    wait(lambda: "998877665544" in d.ble, 3, "advert")
    assert not any("998877665544" in t for t, _, _ in c.pub)
    cfg = S.read_json(S.CFG_FILE)
    cfg["ble"] = [{"addr": "99:88:77:66:55:44", "name": "Taster Flur", "enabled": True}]
    S.write_json_atomic(S.CFG_FILE, cfg)
    d.cfg_mtime = 0
    d.reload_config()
    wait(lambda: c.last("shelly/ble_taster_flur/battery") == "50", 3, "adopted")
    w1 = d.workers["bad"]
    assert w1.is_alive() and w1.dev is d.devices()[0], "worker survives reload"
    for gw in ("bad", "other"):            # two gateways, same packet
        d.ble_advert(dict(d.devices()[0], id=gw), dict(ev["data"], data=base64.b64encode(bytes([0x40, 0x00, 8, 0x3A, 1])).decode()))
    wait(lambda: len(c.all("shelly/ble_taster_flur/button/0/single_push")) == 2, 3, "one pulse")
    time.sleep(.7)
    eq(len(c.all("shelly/ble_taster_flur/button/0/single_push")), 2)
    d.ble_advert(d.devices()[0], {"addr": "99:88:77:66:55:44", "data": "%%%"})
    d.ble_advert(d.devices()[0], {"addr": 5})
    # removing the device clears retained topics
    cfg["devices"] = []
    S.write_json_atomic(S.CFG_FILE, cfg)
    d.cfg_mtime = 0
    d.reload_config()
    eq(c.last("shelly/bad/online"), "")
    eq(d.workers, {})
    d.write_state()
    json.load(open(S.STATE_FILE, encoding="utf-8"))
    d.stopping = True


def test_daemon_gen2_legacy_auth():
    d, _g, _c = gen2_daemon(True)
    d.stopping = True
    for w in d.workers.values():
        w.stop()


def test_wrong_device_and_dhcp():
    a, b = F.Gen2(mac="AABBCC0000AA"), F.Gen2(mac="AABBCC0000BB")
    d = make({"devices": [{"name": "X", "ip": b.host, "mac": "AABBCC0000AA", "gen": 3}]})
    d.sync_workers()
    wait(lambda: "anderes Gerät" in d.dstate("x").get("last_error", ""), 5, "mac mismatch")
    d.merge_scan([SC.describe(a.info(), a.host), SC.describe(b.info(), b.host)])
    wait(lambda: d.dstate("x").get("online"), 8, "found at new address")
    eq(d.devices()[0]["ip"], a.host)
    eq(list(d.discovered), ["AABBCC0000BB"])
    eq(S.apply_ipmap(S.load_config()["devices"])[0]["ip"], a.host)          # survives a restart
    d.stopping = True
    for w in d.workers.values():
        w.stop()


def test_sleepy():
    d = make({"ws_port": 0, "devices": [{"name": "HT2", "ip": "127.0.0.1", "mac": "AABBCC00DD01", "gen": 2, "sleepy": True},
                                        {"name": "HT1", "ip": "127.0.0.1:1", "mac": "AABBCC00DD02", "gen": 1, "sleepy": True}]})
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    d.cfg["ws_port"] = port
    threading.Thread(target=d.ws_server, daemon=True).start()
    time.sleep(.3)
    ws = net.WebSocket.connect("127.0.0.1:%d" % port, "/")
    ws.send(json.dumps({"src": "shellyplusht-aabbcc00dd01", "dst": "ws", "method": "NotifyFullStatus", "params": {
        "ts": 1, "temperature:0": {"id": 0, "tC": 19.9, "tF": 67}, "humidity:0": {"id": 0, "rh": 51}, "devicepower:0": {"id": 0, "battery": {"V": 5, "percent": 70}}}}))
    c = d.client
    wait(lambda: c.last("shelly/ht2/temperature/0/tC") == "19.9", 3, "outbound ws")
    eq(d.dstate("ht2")["host"], "shellyplusht-aabbcc00dd01")
    eq((c.last("shelly/ht2/devicepower/0/battery"), c.last("shelly/ht2/online")), ("70", "1"))
    ws.send(json.dumps({"src": "shellyplusht-aabbcc00dd99", "method": "NotifyFullStatus", "params": {}}))
    wait(lambda: "AABBCC00DD99" in d.discovered, 3, "unknown device listed")
    ws.send("kein json")
    d.coiot_packet(coiot("SHHT-1", "AABBCC00DD02", {3101: 7.5}), "127.0.0.1")
    eq(c.last("shelly/ht1/temperature/0/tC"), "7.5")
    d.coiot_packet(coiot("SHHT-1", "AABBCC00DD77", {3101: 7.5}), "127.0.0.1")
    assert "AABBCC00DD77" in d.discovered
    d.dstate("ht2")["ts"] = time.time() - 27 * 3600
    d.backup_check_at = time.time() + 999
    d.periodic()
    eq(c.last("shelly/ht2/online"), "0")
    d.stopping = True


def test_zigbee():
    d = make({"z2m_enabled": True})
    c = d.client
    d.resubscribe()
    assert "zigbee2mqtt/#" in c.subs
    devs = [{"ieee_address": "0x1", "type": "Coordinator", "friendly_name": "Coordinator"},
            {"ieee_address": "0x00aa", "type": "Router", "friendly_name": "Büro/Lampe", "definition": {"vendor": "IKEA", "model": "L1", "exposes": [
                {"type": "light", "features": [{"property": "state"}, {"property": "brightness"}]}]}},
            {"ieee_address": "0x00bb", "type": "EndDevice", "friendly_name": "Taster", "definition": {"vendor": "Shelly", "model": "BLU ZB", "exposes": []}}]
    d.z2m_message("zigbee2mqtt/bridge/devices", json.dumps(devs))
    eq(sorted(z["id"] for z in d.zigbee.values()), ["zb_buero_lampe", "zb_taster"])
    d.z2m_message("zigbee2mqtt/Büro/Lampe", '{"state":"ON","brightness":127,"color":{"x":0.3,"y":0.2},"update":{"state":"idle"}}')
    eq((c.last("shelly/zb_buero_lampe/state"), c.last("shelly/zb_buero_lampe/brightness"), c.last("shelly/zb_buero_lampe/color/x")), ("1", "127", "0.3"))
    d.z2m_message("zigbee2mqtt/Büro/Lampe/availability", '{"state":"offline"}')
    eq(c.last("shelly/zb_buero_lampe/online"), "0")
    d.z2m_message("zigbee2mqtt/Taster", '{"action":"single_push","battery":80}')
    wait(lambda: len(c.all("shelly/zb_taster/action/single_push")) == 2, 3, "zigbee action")
    eq(d.zigbee["Taster"]["events"], ["action/single_push"])
    d.z2m_message("zigbee2mqtt/bridge/devices", json.dumps(devs))
    eq(d.zigbee["Taster"]["events"], ["action/single_push"])
    for a, p, want in (("on", "", {"state": "ON"}), ("power", "0", {"state": "OFF"}), ("brightness", "50", {"brightness": 127, "state": "ON"}),
                       ("loxposition", "20", {"position": 80}), ("switch/2", "1", {"state_l2": "ON"}), ("set/countdown", "5", {"countdown": 5}),
                       ("raw", '{"a":1}', {"a": 1}), ("color", "FF0000", {"state": "ON", "color": {"r": 255, "g": 0, "b": 0}}), ("open", "", {"state": "OPEN"})):
        d.plugin_command("zb_buero_lampe/" + a, p)
        eq(json.loads(c.last("zigbee2mqtt/Büro/Lampe/set")), want)
    d.plugin_command("zigbee/permit_join", "240")
    eq(json.loads(c.last("zigbee2mqtt/bridge/request/permit_join")), {"time": 240, "value": True})
    d.z2m_message("zigbee2mqtt/bridge/devices", "kaputt")
    d.plugin_command("zb_gibtsnicht/on", "")
    cfg = S.read_json(S.CFG_FILE)
    cfg["z2m_enabled"] = False
    S.write_json_atomic(S.CFG_FILE, cfg)
    d.cfg_mtime = 0
    d.reload_config()
    eq((d.zigbee, c.last("shelly/zb_taster/battery")), ({}, ""))


def test_cli():
    g = F.Gen2()
    make({"devices": [{"name": "GW", "ip": g.host, "mac": g.mac, "gen": 3}]})

    class A:
        dev, cmd, payload, filter, name, file, type, src, addr, key, host, seconds, action = "gw", "", "", "", "", "", "", "", "", "", "", 10, ""

    def args(**kw):
        a = A()
        for k, v in kw.items():
            setattr(a, k, v)
        return a
    r = S.cli_ble(args(action="ble-discover"))
    eq((r["found"][0]["name"], r["found"][0]["known"]), ("SBHT-003C", False))
    r = S.cli_ble(args(action="ble-add", addr="77:77:77:77:77:77", name="Neu"))
    eq((r["added"], r["sensors"]), ("bthomedevice:205", ["battery", "humidity"]))
    S.cli_ble(args(action="ble-remove", addr="112233445566", key="bthomedevice:200"))
    eq([p["id"] for m, p in g.calls if m == "BTHome.DeleteSensor"], [200, 201])
    S.cli_ble(args(action="ble-script", type="install"))
    eq((g.scripts[1]["code"], g.scripts[1]["running"]), (G2.SCRIPT_CODE, True))
    assert S.cli_ble(args(action="ble-script", type="status"))["running"]
    S.cli_ble(args(action="ble-script", type="install"))
    eq(len(g.scripts), 1)
    S.cli_ble(args(action="ble-script", type="remove"))
    eq(g.scripts, {})
    eq(S.cli_zigbee(args(type="status"))["status"]["network_state"], "joined")
    assert "ws://10.0.0.9:8098/" in S.cli_connect(args(filter="10.0.0.9"))["result"]
    raises(ValueError, S.cli_connect, args(filter="http://boese"))
    eq(S.cli_send(args(cmd="switch/0/on"))["ok"], True)
    raises(ValueError, S.cli_send, args(dev="nix", cmd="on"))
    eq(S.cli_probe(args(filter=g.host))["device"]["gen"], 3)
    assert "switch:0" in S.cli_raw(args())["data"]


def test_friendly():
    cfg = {"friendly_names": True, "devices": [{"id": "a", "name": "Küche Licht"}, {"id": "b", "name": "Küche-Licht!"}, {"id": "c", "name": "Küche Licht"},
                                               {"id": "d", "name": "all"}, {"id": "e", "name": "ble_x"}, {"id": "f", "name": "???"}]}
    eq(S.friendly_ids(cfg), {"a": "kueche_licht", "b": "kueche-licht", "c": "kueche_licht_2", "d": "d", "e": "e", "f": "f"})
    eq(S.friendly_ids(dict(cfg, friendly_names=False))["a"], "a")
    g = F.Gen2()
    d = make({"devices": [{"id": "dev1", "name": "Bad Pumpe", "ip": g.host, "mac": g.mac, "gen": 3, "channels": {"switch/0": "Zirkulation", "x": "y", "input/0": " "}},
                          {"id": "dev2", "name": "Z", "ip": "127.0.0.1:1", "mac": "AABBCC0000EE", "gen": 2, "sleepy": True, "channels": []}]})
    c = d.client
    eq((d.cfg["devices"][0]["channels"], d.cfg["devices"][1]["channels"]), ({"switch/0": "Zirkulation"}, {}))
    d.sync_workers()
    wait(lambda: c.last("shelly/dev1/switch/0/output") == "0", what="id topics")
    cfg = S.read_json(S.CFG_FILE)
    cfg["friendly_names"] = True
    S.write_json_atomic(S.CFG_FILE, cfg)
    d.cfg_mtime = 0
    d.reload_config()
    eq((c.last("shelly/bad_pumpe/switch/0/output"), c.last("shelly/dev1/switch/0/output"), c.last("shelly/bad_pumpe/online")), ("0", "", "1"))
    n = len(c.pub)
    d.plugin_command("bad_pumpe/switch/0/on", "")
    wait(lambda: c.last("shelly/bad_pumpe/switch/0/output") == "1", 5, "command by name")
    d.plugin_command("dev1/switch/0/off", "")                       # the id keeps working
    wait(lambda: c.last("shelly/bad_pumpe/switch/0/output") == "0", 5, "command by id")
    assert not any(t.startswith("shelly/dev1/") for t, _, _ in c.pub[n:])
    d.state_dirty = True
    d.write_state()
    eq(S.read_json(S.STATE_FILE)["devices"]["dev1"]["tid"], "bad_pumpe")
    # rename: old name is cleaned up
    cfg["devices"][0]["name"] = "Pumpe Neu"
    S.write_json_atomic(S.CFG_FILE, cfg)
    d.cfg_mtime = 0
    d.reload_config()
    eq((c.last("shelly/pumpe_neu/online"), c.last("shelly/bad_pumpe/online")), ("1", ""))
    # store the names in the device

    class A:
        dev = "dev1"
    assert "2 Name(n)" in S.cli_names_write(A)["result"]
    assert ("Switch.SetConfig", {"id": 0, "config": {"name": "Zirkulation"}}) in g.calls
    assert ("Sys.SetConfig", {"config": {"device": {"name": "Pumpe Neu"}}}) in g.calls
    d.stopping = True
    for w in d.workers.values():
        w.stop()


def test_udp_device():
    """UDP notifications of the Shelly itself: show, suggest a port, switch on/off, patterns"""
    g, h = F.Gen2(), F.Gen2(mac="AABBCC0000D2")
    os.makedirs(os.path.dirname(S.GENERAL_JSON), exist_ok=True)
    S.write_json_atomic(S.GENERAL_JSON, {"Miniserver": {"1": {"Name": "Haus", "Ipaddress": "127.0.0.1"}}})
    make({"udp_ms": "1", "udp_port": 7061, "ble": [{"addr": "112233445566", "id": "x", "name": "Fenster", "enabled": True}], "devices": [
        {"id": "g", "name": "G", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "h", "name": "H", "ip": h.host, "mac": h.mac, "gen": 3},
        {"id": "old", "name": "O", "ip": "127.0.0.1:1", "mac": "AABBCC0000D3", "gen": 1}, {"id": "off", "name": "F", "ip": "127.0.0.1:1", "mac": "AABBCC0000D4", "gen": 2},
        {"id": "bat", "name": "B", "ip": "127.0.0.1:1", "mac": "AABBCC0000D5", "gen": 2, "sleepy": True}]})

    def run(action, dev="", **kw):
        class A:
            pass
        a = A()
        a.action, a.dev, a.type, a.key, a.host = action, dev, kw.get("type", ""), kw.get("key", ""), kw.get("host", "")
        return S.cli_udp(a)
    r = run("udp-list")
    eq((r["ms"], 11883 in r["taken"], r["devices"]["g"], r["duplicates"]), ("127.0.0.1", True, {"dst": "", "listen": 0}, []))
    eq(r["miniservers"], [{"id": "1", "name": "Haus", "ip": "127.0.0.1"}])      # 7061 = plugin
    eq((r["devices"]["old"]["error"], r["devices"]["bat"]["asleep"], bool(r["devices"]["off"]["error"])), ("gen1", True, True))
    r = run("udp-set", "g", type="on", key="7062")
    eq((r["restart"], g.udp["dst_addr"]), (True, "127.0.0.1:7062"))
    h.udp.update(dst_addr="10.9.9.9:5000", listen_port=1010)
    r = run("udp-list")
    eq((7062 in r["used"]["127.0.0.1"], r["used"]["10.9.9.9"], r["devices"]["h"]), (True, [5000], {"dst": "10.9.9.9:5000", "listen": 1010}))
    # no port twice on one Miniserver: other Shelly, MQTT gateway; another Miniserver is fine
    for port in ("7062", "11883"):
        raises(ValueError, lambda: run("udp-set", "h", type="on", key=port))
    cfg = S.read_json(S.CFG_FILE)
    run("udp-set", "h", type="on", key="7062", host="10.0.0.50")
    run("udp-set", "g", type="on", key="7062")                     # its own port again
    h.udp["dst_addr"] = "127.0.0.1:7062"                           # set elsewhere
    eq(run("udp-list")["duplicates"], [{"ms": "127.0.0.1", "port": 7062, "names": ["G", "H"]}])
    # ports of the Loxone project; devices that cannot be asked keep their last known target
    S.write_json_atomic(S.CFG_FILE, dict(cfg, loxone_ports={"127.0.0.1": {"7123": ["A", "B"], "7124": ["C"]}}))
    r = run("udp-list")
    eq((r["duplicates"][-1], 7124 in r["used"]["127.0.0.1"]), ({"ms": "127.0.0.1", "port": 7123, "names": ["A", "B"], "loxone": True}, True))
    S.write_json_atomic(S.CFG_FILE, dict(cfg, loxone_ports=[]))
    h.stop()
    time.sleep(.1)
    eq(run("udp-list")["devices"]["h"]["dst"], "127.0.0.1:7062")
    h = F.Gen2(mac="AABBCC0000D2", port=h.port)
    for bad in ("", "0", "70000", "7099;x"):
        raises(ValueError, lambda: run("udp-set", "g", type="on", key=bad))
    for bad in ("10.0.0.300", "x", "10.0.0.1;x"):
        raises(ValueError, lambda: run("udp-set", "h", type="on", key="7099", host=bad))
    run("udp-set", "h", type="on", key="7099", host="10.0.0.77")
    eq(h.udp["dst_addr"], "10.0.0.77:7099")
    raises(ValueError, lambda: run("udp-set", "old", type="on", key="7099"))
    rows = run("udp-values", "g")["rows"]
    by = {(x["comp"], x["k"]): x for x in rows}
    src = '"src":"%s"' % g.id
    eq(by["switch:0", "switch/0/power"]["check"], src + '\\i"switch:0":\\i\\i"apower":\\i\\v')
    eq(by["switch:0", "switch/0/energy"]["check"], src + '\\i"switch:0":\\i\\i"aenergy"\\i\\i"total":\\i\\v')
    b = by["switch:0", "switch/0/output"]
    eq((b["check"], b["bool"]), (src + '\\i"switch:0":\\i\\i"output":\\i\\1', True))
    eq(by["bthomedevice:200", "button1/single_push"]["check"], src + '\\i"bthomedevice:200"\\i\\i"single_push","idx":0\\i')
    import xml.dom.minidom as X
    t = run("udp-values", "g", type="template")
    cmds = {c.getAttribute("Check"): c for c in X.parseString(t["content"].encode()).getElementsByTagName("VirtualInUdpCmd")}
    c = cmds[b["check"]]
    eq([c.getAttribute(x) for x in ("SourceValLow", "DestValLow", "SourceValHigh", "DestValHigh", "Analog")], ["102", "0", "116", "1", "true"])
    assert "Check='" not in t["content"] and 'Check="&quot;src&quot;:' in t["content"]
    assert 'Port="7062"' in t["content"]
    eq(len(cmds), len(rows))                                   # all values
    c2 = S.read_json(S.CFG_FILE)
    c2["devices"][0].update(name="Mein Keller", channels={"switch/0": "Pumpe & Co"}, product="1PM Gen3")
    mt = {"s_" + g.mac: {"alias": "Mein Keller", "oname": "Shelly Bad", "names": {"em/0/power": "Gesamt"}}, "b_112233445566": {"alias": "Fenster", "names": {"temperature": "Scheibe"}}}
    S.write_json_atomic(S.CFG_FILE, dict(c2, meta=mt))
    t2 = run("udp-values", "g", type="template")["content"]          # friendly names never get into the template
    for x in ("Shelly Bad switch/0/power", "Shelly Bad em/0/power", "Fenster Bad temperature", "Shelly Shelly Bad direkt"):
        assert 'Title="%s"' % x in t2, x
    assert not any(x in t2 for x in ("Pumpe", "Gesamt", "Scheibe", "Mein Keller"))
    mt["s_" + g.mac]["oname"] = ""
    S.write_json_atomic(S.CFG_FILE, dict(c2, meta=mt))
    assert 'Title="1PM Gen3 %s switch/0/power"' % g.mac[-4:] in run("udp-values", "g", type="template")["content"]
    for bad in ([], {"s_" + g.mac: []}, {"s_" + g.mac: {"names": []}}):
        S.write_json_atomic(S.CFG_FILE, dict(c2, meta=bad))
        assert "switch/0/power" in run("udp-values", "g", type="template")["content"]
    S.write_json_atomic(S.CFG_FILE, c2)
    # battery device: patterns are remembered when it reports, the template works while it sleeps
    d = S.Daemon()
    bat = next(x for x in d.cfg["devices"] if x["id"] == "bat")
    raises(ValueError, lambda: run("udp-values", "bat"))
    d.dstate("bat")["host"] = "shellyhtg3-aabbcc0000d5"
    d.gen2_status(bat, {"temperature:0": {"id": 0, "tC": 21.5}, "humidity:0": {"id": 0, "rh": 40}}, full=True)
    eq([r["check"] for r in run("udp-values", "bat")["rows"]][1], '"src":"shellyhtg3-aabbcc0000d5"\\i"temperature:0":\\i\\i"tC":\\i\\v')
    raises(ValueError, lambda: run("udp-values", "bat", type="template"))
    S.write_json_atomic(S.UDP_FILE, dict(S.read_json(S.UDP_FILE), **{"AABBCC0000D5": "127.0.0.1:7110"}))
    assert 'Port="7110"' in run("udp-values", "bat", type="template")["content"]
    # an existing peer is not replaced silently

    class C:
        dev, filter, type = "g", "10.0.0.9", ""
    g.ws = "ws://10.0.0.5:8123/api"
    assert S.cli_connect(C).get("ask")
    C.type = "force"
    assert S.cli_connect(C)["ok"]
    eq(G1.coiot_peer({"ip": F.Gen1().host}), "")
    eq(by["input:0", "input/0/single_push"]["check"], src + '\\i"component":"input:0"\\i\\i"event":"single_push"\\i')
    t = by["bthomesensor:200", "temperature"]
    eq((t["name"], t["check"]), ("Fenster", src + '\\i"bthomesensor:200":\\i\\i"value":\\i\\v'))
    assert ("bthomesensor:201", "window") in by and ("blutrv:201", "target_C") in by and not any(x["comp"].startswith(("sys", "wifi")) for x in rows)
    run("udp-set", "g", type="off")
    eq(g.udp["dst_addr"], None)
    os.remove(S.GENERAL_JSON)


def test_catalog():
    C = S.CAT
    cat = C.load(S.DATADIR)
    assert len(cat["devices"]) > 70 and "Switch" in cat["components"] and cat["api"], cat["api"]
    # battery flag: only real battery devices
    for app, want in (("HTG3", True), ("PlusHT", True), ("FloodSG4", True), ("S1PMG3", False), ("Plus1PM", False), ("Pro3EM", False), ("Mini1G4", False), ("", False), ("Neu", False)):
        eq((app, G2.is_sleepy(app)), (app, want))
    eq(G2.product_name("S1PMG3", "x", 3), "1PM Gen3")
    pages = {"/sitemap.xml": "".join("<loc>%s%s</loc>" % (C.BASE, p) for p in [d["path"] for d in cat["devices"].values()] + [
        "/gen2/ComponentsAndServices/" + c for c in cat["components"]] + ["/gen2/Devices/Gen5/ShellyNeuG5", "/gen2/ComponentsAndServices/Garden", "/gen2/0.14/Devices/ShellyAlt", "/docs-ble/Devices/BLU/neu"]),
        "/gen2/changelog": "<h2 class=x>[99.1.0]<a>", "/gen2/Devices/Gen5/ShellyNeuG5": '<h1>Shelly <b>Neu</b> &amp; Co<script>x</script></h1><a href="/gen2/ComponentsAndServices/DevicePower#x"><a href="/gen2/ComponentsAndServices/Garden">',
        "/gen2/ComponentsAndServices/Garden": "Garden.Set Garden.SetConfig Garden.Delete <b>Garden.Start</b> Other.Set", "/docs-ble/Devices/BLU/neu": "<h1>BLU Neu</h1>"}
    old, C.fetch = C.fetch, lambda p, limit=0: pages[p]
    try:
        new = S.catalog_check()
        eq((list(new["devices"]), new["devices"]["ShellyNeuG5"]["gen"], new["devices"]["ShellyNeuG5"]["battery"], new["api"]), (["ShellyNeuG5"], 5, True, "99.1.0"))
        assert "<" not in new["devices"]["ShellyNeuG5"]["title"]
        eq((new["components"], list(new["blu"])), ({"Garden": ["Delete", "Set", "SetConfig", "Start"]}, ["neu"]))
        eq(G2.is_sleepy("NeuG5"), False)                         # only a check so far
        S.catalog_apply()
        eq((G2.is_sleepy("NeuG5", 5), G2.product_name("NeuG5", "", 5), S.catalog_status()["added"]), (True, "Neu & Cox Gen5", ["ShellyNeuG5"]))
        raises(ValueError, S.catalog_apply)
        assert C.is_empty(S.catalog_check())
        pages["/sitemap.xml"] = "<html>umgebaut"
        raises(ValueError, S.catalog_check)
        assert S.catalog_status()["error"] and S.catalog_status()["checked"]
    finally:
        C.fetch = old
    cat = C.load(S.DATADIR)
    gen = lambda a, p="": C.generic(cat, a, p, CM.KINDS)  # noqa: E731
    eq(gen("garden/0/on"), ("Garden.Set", {"id": 0, "on": True}))
    eq(gen("garden/1", "0"), ("Garden.Set", {"id": 1, "on": False}))
    eq(gen("garden/0/start", '{"duration": 5}'), ("Garden.Start", {"id": 0, "duration": 5}))
    for bad in ("garden/0/delete", "garden/0/setconfig", "garden/0/foo"):
        raises(ValueError, gen, bad)
    eq((gen("switch/0/on"), gen("on"), gen("unbekannt/0/on")), (None, None, None))
    S.write_json_atomic(os.path.join(S.DATADIR, "catalog.json"), {"devices": {"../x": {}, "Ok": []}, "components": {"A B": ["x"]}, "api": "<b>"})
    C._cache.clear()
    assert "../x" not in C.load(S.DATADIR)["devices"]
    d = make({"devices": []})
    d.state_dirty = True
    d.write_state()
    eq(S.read_json(S.STATE_FILE)["catalog_new"], 0 if C.is_empty(d.catalog_info["new"]) else S.read_json(S.STATE_FILE)["catalog_new"])
    eq(S.load_config()["api_enabled"], False)
    os.remove(os.path.join(S.DATADIR, "catalog.json"))
    os.remove(S.CATALOG_NEW)


def test_device_name():
    g, g1 = F.Gen2(), F.Gen1()
    with __import__("socket").socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    d = make({"devices": [{"id": "a", "name": "Küche Licht", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "b", "name": "Alt", "ip": g1.host, "mac": g1.mac, "gen": 1},
                          {"id": "c", "name": "Später", "ip": "127.0.0.1:%d" % port, "mac": "AABBCC0000F9", "gen": 3}]})

    class A:
        dev = "a"
    r = S.cli_name_set(A)
    eq((g.name, r["prev"], bool(r.get("pending"))), ("Küche Licht", "Shelly Bad", False))
    A.dev = "b"
    S.cli_name_set(A)
    eq(g1.devname, "Alt")
    # back to the original name; "" = the device had none
    cfg = S.read_json(S.CFG_FILE)
    for o, want in (("Shelly Bad", "Shelly Bad"), ("", None)):
        S.write_json_atomic(S.CFG_FILE, dict(cfg, meta={"s_" + g.mac: {"orig": True, "oname": o}}))
        A.dev = "a"
        S.cli_name_set(A)
        eq(g.name, want)
    S.write_json_atomic(S.CFG_FILE, dict(cfg, devices=[dict(x, name="ä" * 60) if x["id"] == "a" else x for x in cfg["devices"]]))
    S.cli_name_set(A)
    eq(len(g.name.encode()) <= 63 and set(g.name), {"ä"})
    # not reachable: written by the daemon as soon as the device is back
    S.write_json_atomic(S.CFG_FILE, cfg)
    A.dev = "c"
    assert S.cli_name_set(A)["pending"]
    late = F.Gen2(mac="AABBCC0000F9", port=port)
    d.sync_workers()
    wait(lambda: late.name == "Später", 15, "late name")
    wait(lambda: not S.read_json(S.PENDING_FILE), 5, "pending removed")
    wait(lambda: d.dstate("c").get("dev_name") == "Später", 5, "name read back")
    for f in os.listdir(S.QUEUE_DIR):
        os.remove(os.path.join(S.QUEUE_DIR, f))
    d.stopping = True
    for w in d.workers.values():
        w.stop()


def test_name_from_device():
    if os.path.exists(S.DEVNAMES_FILE):
        os.remove(S.DEVNAMES_FILE)
    g, g1 = F.Gen2(), F.Gen1()
    d = make({"devices": [{"id": "a", "name": "Plugin", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "b", "name": "B", "ip": g1.host, "mac": g1.mac, "gen": 1}]})
    cfg = lambda: S.read_json(S.CFG_FILE)  # noqa: E731
    nm = lambda i=0: cfg()["devices"][i]["name"]  # noqa: E731
    mt = lambda: cfg().get("meta", {}).get("s_" + g.mac, {})  # noqa: E731
    a, b = d.devices()
    d.read_names(a)                                             # entry in the Shelly -> plugin; the old name stays available
    eq((nm(), mt()), ("Shelly Bad", {"alias": "Plugin", "orig": True, "oname": "Shelly Bad"}))
    d.read_names(b)
    eq(nm(1), "x")
    g.name = "Neu in Shelly"                                    # changed in the device
    d.gen2_event(a, {"component": "sys", "event": "config_changed"})
    time.sleep(2.1)
    d.gen2_event(a, {"component": "sys", "event": "config_changed"})
    wait(lambda: nm() == "Neu in Shelly", 5, "config_changed")
    eq((mt()["oname"], mt()["alias"]), ("Neu in Shelly", "Plugin"))
    d.cfg_mtime = 0
    d.reload_config()
    eq(d.devices()[0]["name"], "Neu in Shelly")
    g.name = ""                                                 # no entry: the name in the plugin stays
    d.read_names(a)
    eq(nm(), "Neu in Shelly")
    # friendly name of the plugin, not written yet: the device must not overwrite it
    c = cfg()
    c["devices"][0]["name"] = "Mein Name"
    c["meta"]["s_" + g.mac] = {"alias": "Mein Name", "oname": "Neu in Shelly"}
    S.write_json_atomic(S.CFG_FILE, c)
    d.read_names(a)
    eq(nm(), "Mein Name")

    class A:
        dev = "a"
    S.cli_name_set(A)
    d.read_names(a)
    eq((g.name, nm(), mt()["oname"]), ("Mein Name", "Mein Name", "Neu in Shelly"))
    g.name = "In der App geändert"                              # later changed in the Shelly: new friendly name
    d.read_names(a)
    eq((nm(), mt()["alias"], mt()["oname"]), ("In der App geändert", "In der App geändert", "Neu in Shelly"))
    # names in MQTT topics are not changed by the first contact
    os.remove(S.DEVNAMES_FILE)
    S.write_json_atomic(S.CFG_FILE, dict(c, friendly_names=True, meta={}))
    d.read_names(a)
    eq(nm(), "Mein Name")
    os.remove(S.DEVNAMES_FILE)
    for f in os.listdir(S.QUEUE_DIR):
        os.remove(os.path.join(S.QUEUE_DIR, f))
    d.stopping = True


def test_actions():
    AC = S.ACT
    g, old, g1 = F.Gen2(), F.Gen2(mac="AABBCC0000F7", legacy=True), F.Gen1()
    make({"ble": [{"addr": "112233445566", "id": "x", "name": "Fenster", "enabled": True}], "devices": [
        {"id": "g", "name": "G", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "o", "name": "O", "ip": old.host, "mac": old.mac, "gen": 2}, {"id": "e", "name": "E", "ip": g1.host, "mac": g1.mac, "gen": 1}]})

    def run(action, dev="", data=None, **kw):
        class A:
            pass
        a = A()
        a.action, a.dev, a.type, a.key, a.file = action, dev, kw.get("type", ""), kw.get("key", ""), os.path.join(S.LOGDIR, "t.json")
        S.write_json_atomic(a.file, data or {})
        return S.cli_actions(a)
    r = run("action-list", "g")
    ev = {(e["event"], e["cid"]): e for e in r["events"]}
    assert ("switch.on", 0) in ev and ("input.button_push", 0) in ev and ("bthomesensor.value_change", 201) in ev, ev.keys()
    eq((ev["bthomesensor.value_change", 200]["name"], ev["switch.apower_change", 0]["attrs"][0]["name"], r["max"]), ("Fenster", "apower", 20))
    eq([e["event"] for e in run("action-list", "o")["events"]], ["switch.on"])                      # older firmware
    run("action-add", "g", {"event": "switch.apower_change", "cid": 0, "url": "http://lox:ge%40heim@10.0.0.3/dev/sps/io/K%C3%BCche/${ev.apower}", "condition": "ev.apower > 20", "repeat": 60})
    eq(g.hooks[0], {"event": "switch.apower_change", "cid": 0, "enable": True, "urls": ["http://lox:ge%40heim@10.0.0.3/dev/sps/io/K%C3%BCche/${ev.apower}"], "condition": "ev.apower > 20", "repeat_period": 60, "id": 1})
    h = run("action-list", "g")["hooks"][0]
    assert "geheim" not in json.dumps(h) and "ge%40" not in json.dumps(h) and "lox:" in h["urls"][0], h
    run("action-set", "g", key="1", type="off")
    eq(g.hooks[0]["enable"], False)
    for bad in ({"url": "ftp://x/"}, {"url": "http://a b/"}, {"url": "http://x/" + "a" * 300}, {"url": h["urls"][0]}, {"url": "http://x/", "condition": "ev.a > 1; Shelly.call()"}, {"url": "http://x/", "event": "boese"},
                {"url": "http://x/", "repeat": 999999}, {"url": "http://x/", "between": ["25:00", "1:00"]}):
        raises(ValueError, lambda: run("action-add", "g", dict({"event": "switch.on", "cid": 0}, **bad)))
    run("action-set", "g", key="1", type="delete")
    eq(g.hooks, [])
    raises(ValueError, lambda: run("action-set", "g", key="1;x", type="delete"))
    raises(ValueError, lambda: run("action-set", "g", key="1", type="reset"))
    # Gen1
    r = run("action-list", "e")
    eq((len(r["events"]), r["hooks"][0]["urls"], r["hooks"][0]["id"]), (3, ["http://u:•••@10.0.0.9/x"], "shortpush_url|0|0"))
    run("action-add", "e", {"event": "out_on_url", "cid": 1, "url": "http://10.0.0.3/a?x=1&y=2"})
    eq(g1.acts["out_on_url"][1], {"index": 1, "urls": ["http://10.0.0.3/a?x=1&y=2"], "enabled": True})
    raises(ValueError, lambda: run("action-add", "e", {"event": "out_on_url", "cid": 1, "url": "http://10.0.0.3/a?x=1&y=2"}))
    run("action-add", "e", {"event": "shortpush_url", "cid": 0, "url": "http://10.0.0.3/b"})          # the existing one stays
    eq(g1.acts["shortpush_url"][0]["urls"], ["http://u:pw@10.0.0.9/x", "http://10.0.0.3/b"])
    run("action-set", "e", key="shortpush_url|0|0", type="delete")
    eq(g1.acts["shortpush_url"][0]["urls"], ["http://10.0.0.3/b"])
    run("action-set", "e", key="out_on_url|1|0", type="off")
    eq(g1.acts["out_on_url"][1]["enabled"], False)
    # test call with login
    t = F.Gen1(password="p@ss")
    eq(run("action-test", "", {"url": "http://admin:p%40ss@" + t.host + "/status"})["good"], True)
    x = run("action-test", "", {"url": "http://admin:falsch@" + t.host + "/status"})
    eq((x["good"], x["code"]), (False, 401))
    raises(ValueError, lambda: run("action-test", "", {"url": "http://127.0.0.1:1/"}))
    # reception strength as value
    d = make({"devices": []})
    d.ble.clear()
    d.ble_values("112233445566", {"battery": 50}, None, "gw", -60)
    b = d.ble["112233445566"]
    eq(b["values"]["rssi"], -60)
    d.ble_values("112233445566", {}, None, "gw", -61)
    eq((b["values"]["rssi"], b["rssi"]), (-60, -61))            # no noise
    d.ble_values("112233445566", {}, None, "gw", -70)
    eq(b["values"]["rssi"], -70)
    d.ble_values("112233445566", {}, None, "gw", 0)
    eq(b["values"]["rssi"], -70)


def test_stability():
    # MQTT is restarted while its network thread waits for the lock: no deadlock
    g = F.Gen2()
    d = make({"devices": [{"id": "gw", "name": "GW", "ip": g.host, "mac": g.mac, "gen": 3}]})

    class C(FakeClient):
        def __init__(self, *a):
            super().__init__()
            self.t = None

        def publish(self, *a, **k):
            super().publish(*a, **k)
            return self

        def wait_for_publish(self, t):
            pass

        def disconnect(self):
            def run():
                with d.lock:
                    time.sleep(.05)
                d.on_disconnect(self, None, 0)
            self.t = threading.Thread(target=run)
            self.t.start()

        def loop_stop(self):
            self.t.join(5)
            assert not self.t.is_alive(), "deadlock"

        def username_pw_set(self, *a):
            pass

        def will_set(self, *a, **k):
            pass

        def reconnect_delay_set(self, *a):
            pass

        def connect_async(self, *a):
            pass

        def loop_start(self):
            d.on_connect(self, None, {}, 0)          # immediately: the client must already be known
    old_new, old_mqtt = S.new_mqtt_client, S.mqtt
    S.new_mqtt_client, S.mqtt = C, S.mqtt or object()
    try:
        d.client = first = C()
        cfg = S.read_json(S.CFG_FILE)
        S.write_json_atomic(S.CFG_FILE, dict(cfg, topic="neu"))
        d.cfg_mtime = 0
        t = threading.Thread(target=d.reload_config)
        t.start()
        t.join(8)
        assert not t.is_alive() and d.client is not first
        eq((d.connected, "neu/cmd/#" in d.client.subs), (True, True))
        d.on_disconnect(first, None, 0)              # late message of the old client
        assert d.connected
    finally:
        S.new_mqtt_client, S.mqtt = old_new, old_mqtt
    d.client = FakeClient()
    # reconnect: everything again, also Zigbee and Bluetooth
    d.zigbee = {"L": {"id": "zb_l", "name": "L", "values": {"state": True}}}
    d.ble.clear()
    wait(lambda: any(b.get("active") for b in d.ble.values()), what="ble")
    d.client.pub.clear()
    d.pub_cache = {}
    with d.lock:
        d.republish()
    assert d.client.last("neu/zb_l/state") == "1" and any(t.endswith("/online") and "/ble_" in t for t, _, _ in d.client.pub)
    # sensor unpaired from the gateway: disappears, its retained values are removed
    b = d.ble["112233445566"]
    eq((b["active"], list(b["gateways"])), (True, ["gw"]))
    for k in [k for k in g.comp_cfg if "bthome" in k]:
        g.comp_cfg.pop(k)
    d.refresh_components(d.devices()[0])
    eq((b["active"], b["gateways"], d.client.last("neu/%s/temperature" % b["id"])), (False, {}, ""))
    # gateway deleted: no ghost entry, no link left
    t = next(x for x in d.ble.values() if x["gateways"])
    S.write_json_atomic(S.CFG_FILE, dict(cfg, topic="neu", devices=[]))
    d.cfg_mtime = 0
    d.reload_config()
    time.sleep(1)
    eq((t["gateways"], "gw" in d.devstate, d.workers), ({}, False, {}))
    dev = {"id": "x", "ip": "10.0.0.5", "mac": "AABBCC0000AB", "name": "X"}
    d.remember_ip(dev, "172.17.0.1")                 # Docker bridge
    eq(dev["ip"], "10.0.0.5")
    S.queue_job("plugin", "__longscan", "kaputt")
    d.process_queue()
    assert not d.long_active()


def test_ota():
    d = make({"devices": [{"id": "a", "name": "A", "ip": "127.0.0.1:1", "mac": "AABBCC0000C1", "gen": 3, "sleepy": True},
                          {"id": "b", "name": "B", "ip": "127.0.0.1:1", "mac": "AABBCC0000C2", "gen": 1, "sleepy": True}]})
    a, b = d.devices()
    ota = lambda x: (d.dstate(x["id"]).get("ota") or {})  # noqa: E731
    ev = lambda **e: d.gen2_event(a, dict(e, component="sys"))  # noqa: E731
    info = lambda fw: {"gen": 3, "host": "", "product": "", "fw": fw, "model": "", "app": "", "mac": a["mac"]}  # noqa: E731
    d.device_info(a, info("1.0.0"))
    ev(event="ota_success")                                   # nothing was running
    eq(ota(a), {})
    S.queue_job("a", "__ota", "")
    d.process_queue()
    eq((ota(a)["state"], ota(a)["pct"]), ("running", None))
    ev(event="ota_progress", progress_percent=42)
    eq(ota(a)["pct"], 42)
    d.device_info(a, info("1.0.0"))
    eq(ota(a)["state"], "running")
    ev(event="ota_success")
    eq(ota(a)["state"], "restart")
    # several versions: 1.0.0 -> 1.0.5 -> 1.1.0
    ota(a)["to"] = "1.1.0"
    d.device_info(a, info("1.0.5"))
    eq((ota(a)["state"], ota(a)["text"], ota(a)["pct"]), ("step", "1.0.5", None))
    d.device_info(a, info("1.0.5"))
    eq(ota(a)["state"], "step")
    ev(event="ota_begin")
    eq((ota(a)["state"], ota(a)["pct"]), ("running", 0))
    ev(event="ota_success")
    d.device_info(a, info("1.1.0"))
    eq((ota(a)["state"], ota(a)["text"]), ("done", "1.1.0"))
    d.dstate("a")["ota"]["ts"] -= 700
    d.ota_tick()
    eq(ota(a), {})
    d.dstate("a")["update_version"] = "2.0.0"                 # stops after the first step
    ev(event="ota_begin")
    d.device_info(a, info("1.5.0"))
    d.dstate("a")["ota"]["ts"] -= 400
    d.ota_tick()
    eq((ota(a)["state"], "1.5.0" in ota(a)["text"], "2.0.0" in ota(a)["text"]), ("done", True, True))
    ev(event="ota_begin")
    ev(event="ota_error", msg="no space")
    eq((ota(a)["state"], ota(a)["text"]), ("error", "no space"))
    ev(event="ota_begin")
    d.dstate("a")["ota"]["ts"] -= 1000
    d.ota_tick()
    eq(ota(a)["state"], "error")
    d.gen1_status(b, {"update": {"status": "updating", "has_update": True}})
    eq(ota(b)["state"], "running")
    d.gen1_status(b, {"update": {"status": "idle", "has_update": False}})
    eq(ota(b)["state"], "running")                            # too early
    d.dstate("b")["ota"]["since"] -= 60
    d.gen1_status(b, {"update": {"status": "idle", "has_update": False}})
    eq(ota(b)["state"], "done")


def test_mqtt_devices():
    g, g1 = F.Gen2(), F.Gen1()
    make({"mqtt_host": "10.0.0.2", "mqtt_user": "lox", "mqtt_pass": "ge:heim", "devices": [{"id": "a", "name": "Küche Licht", "ip": g.host, "mac": g.mac, "gen": 3, "host": "shelly1g3-aabb"},
          {"id": "b", "name": "Küche Licht", "ip": g1.host, "mac": g1.mac, "gen": 1}, {"id": "c", "name": "Weg", "ip": "127.0.0.1:1", "mac": "AABBCC0000C9", "gen": 3}]})
    S.write_json_atomic(S.STATE_FILE, {"devices": {"a": {"values": {"switch/0/output": True, "cover/0/state": "open", "light/0/output": True, "rgbw/0/output": False}}, "b": {"values": {"switch/0/output": True, "switch/0/power": 3, "cover/0/state": "open", "rgbw/0/output": True}}}})

    def run(action, dev="", **data):
        class A:
            pass
        x = A()
        x.action, x.dev, x.file = action, dev, os.path.join(S.LOGDIR, "t.json")
        S.write_json_atomic(x.file, data)
        return S.cli_mqtt(x)
    r = run("mqtt-list")
    eq((r["devices"]["a"]["enable"], "error" in r["devices"]["c"], r["broker"]["host"], r["broker"]["haspw"]), (False, True, "10.0.0.2", True))
    assert "ge:heim" not in json.dumps(r)
    o = dict(devices=["a", "b", "c"], enable=True, server="10.0.0.2:1883", lbauth=True, base="shellies", naming="name", reboot=False)
    r = run("mqtt-set", **o)["results"]
    eq((r["a"]["ok"], r["a"]["restart"], r["b"]["ok"], r["c"]["ok"]), (True, True, True, False))
    eq((g.mq["topic_prefix"], g.mq["server"], g.mq["user"], g.mq["pass"], g.mq["status_ntf"], g.mq["rpc_ntf"]), ("shellies/kueche_licht", "10.0.0.2:1883", "lox", "ge:heim", True, False))
    eq((g1.mqq["mqtt_server"], g1.mqq["mqtt_pass"], g1.mqq["mqtt_id"]), ("10.0.0.2:1883", "ge:heim", "kueche_licht_0001"))      # unique
    run("mqtt-set", **dict(o, naming="id", devices=["a"]))
    eq(g.mq["topic_prefix"], "shellies/shelly1g3-aabb")
    run("mqtt-set", **dict(o, naming="keep", base="x", devices=["a"], lbauth=False, user="", password=""))
    eq((g.mq["topic_prefix"], g.mq["user"], g.mq["pass"]), ("shellies/shelly1g3-aabb", None, None))
    for bad in ({"server": "localhost:1883"}, {"server": "10.0.0.2"}, {"server": "a b:1"}, {"base": "a/#"}, {"base": ""}, {"devices": []}):
        raises(ValueError, lambda: run("mqtt-set", **dict(o, **bad)))
    r = run("mqtt-rows", "a")
    by = {x["k"]: x for x in r["rows"]}
    P = "shellies/shelly1g3-aabb"
    eq((by["switch/0/power"]["check"], by["switch/0/energy"]["topic"]), ("MQTT:\\i%s/status/switch:0/apower=\\i\\v" % P, P + "/status/switch:0/aenergy_total"))
    eq((by["em/0/a_act_power"]["check"], by["em/0/a_act_power"]["topic"]), ("MQTT:\\i%s/status/em:0/a\\i\\i_act\\i\\i_power=\\i\\v" % P, ""))          # "#_" of the gateway
    c = {(x["k"], x["label"]): x for x in r["cmds"]}
    eq((c["switch/0/output", ""]["topic"], c["switch/0/output", ""]["on"], c["switch/0/output", ""]["off"]), (P + "/command/switch:0", "on", "off"))
    eq((c["cover/0/state", "Position (100 = offen)"]["on"], c["light/0/output", "Helligkeit (1–100)"]["on"]), ("pos,<v>", "set,true,<v>"))
    json.loads(c["rgbw/0/output", ""]["on"])
    json.loads(c["rgbw/0/output", "Helligkeit (1–100)"]["on"].replace("<v>", "5"))
    r = run("mqtt-rows", "b")
    eq([x["topic"] for x in r["rows"] if "color" not in x["topic"]][:3], ["shellies/kueche_licht_0001/online", "shellies/kueche_licht_0001/relay/0", "shellies/kueche_licht_0001/relay/0/power"])
    eq([(x["topic"].split("/", 2)[2], x["on"]) for x in r["cmds"] if x["k"] == "cover/0/state"][-1], ("roller/0/command/pos", "<v>"))
    run("mqtt-set", enable=False, devices=["a", "b"])
    eq((g.mq["enable"], g.mq["server"], g1.mqq["mqtt_enable"]), (False, "10.0.0.2:1883", "false"))
    for t, p in (("a/#", "1"), ("", "1"), ("a b", "1"), ("$SYS/x", "1"), ("x", "y" * 5000)):
        raises(ValueError, S.MC.valid_publish, t, p)
    eq(S.MC.valid_publish("/shelly/cmd/a/switch/0/", 1), ("shelly/cmd/a/switch/0", "1"))
    os.remove(S.STATE_FILE)


def test_subs():
    g = F.Gen2()
    S.write_json_atomic(S.CFG_FILE, {"devices": [{"id": "a", "name": "Küche", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "b", "name": "B", "ip": "1.1.1.1", "mac": "AABBCC0000B1", "gen": 1}]})
    def run(action, **subs):
        class A:
            pass
        x = A()
        x.action, x.dev, x.file = action, "", ""
        if subs:
            S.write_json_atomic(S.CFG_FILE, dict(S.read_json(S.CFG_FILE), mq_subs=subs))
        return S.cli_mqtt(x)
    with open(S.SUBS_FILE, "w") as f:
        f.write("shelly/#\n")
    eq(run("mqtt-subs-set")["topics"], ["shelly/#"])                                  # nothing chosen: untouched
    sel = {"plugin": {"a": {"switch/0/output": "", "input/0/single_push": ""}, "weg": {"x": ""}, "ble_x": {"window": ""}, "b": {"bad/#": ""}}, "shelly": {"a": {"switch/0/output": "shellies/k/status/switch:0", "switch/0/power": "shellies/k/status/switch:0"}}}
    eq(run("mqtt-subs-set", mode="pick", src="plugin", sel=sel)["topics"], ["shelly/a/input/0/single_push", "shelly/a/switch/0/output", "shelly/ble_x/window"])
    eq(run("mqtt-subs-set", mode="pick", src="shelly", sel=sel)["topics"], ["shellies/k/status/switch:0"])
    eq(run("mqtt-subs-set", mode="all", src="shelly", sel=sel)["topics"], ["shellies/#"])
    raises(ValueError, lambda: run("mqtt-subs-set", mode="pick", src="plugin", sel=[]))
    raises(ValueError, lambda: run("mqtt-subs-set", mode="pick", src="plugin", sel={"plugin": []}))
    S.write_json_atomic(S.CFG_FILE, dict(S.read_json(S.CFG_FILE), friendly_names=True))
    run("mqtt-subs-set", mode="pick", src="plugin", sel=sel)
    assert "shelly/kueche/switch/0/output" in S.read_subs()
    GI = S.MC.gateway_info
    eq(GI({"Main": {"use_http": "true", "use_udp": "false"}, "subscriptions": [{"id": "shelly/#"}, "a/b", {}, 5]}), {"use": "http", "manual": ["a/b", "shelly/#"], "udpin": 11884})
    eq(GI({"Main": {"use_udp": 1, "Use_HTTP": True}})["use"], "both")
    eq(GI({"Main": {"udpinport": "11999"}})["udpin"], 11999)
    for p in ("0", "70000", "x", ""):
        eq(GI({"Main": {"udpinport": p}})["udpin"], 11884)
    for bad in ({}, [], None, {"Main": []}, {"Subscriptions": "x"}):
        eq(GI(bad), {"use": "", "manual": [], "udpin": 11884})
    os.remove(S.SUBS_FILE)
    GW, gwfile, v2file = S.GW, os.path.join(S.SYSDIR, "mqttgateway.json"), os.path.join(S.SYSDIR, "subscriptions.json")
    os.makedirs(S.SYSDIR, exist_ok=True)
    cfgsubs = lambda: S.read_json(S.CFG_FILE)["mq_subs"]  # noqa: E731
    gwids = lambda: [x["id"] for x in S.read_json(gwfile)["subscriptions"]]  # noqa: E731

    def setgw(ids):
        S.write_json_atomic(gwfile, dict(S.read_json(gwfile), subscriptions=[x for x in S.read_json(gwfile)["subscriptions"] if x["id"] in ids] + [{"id": i, "toMS": []} for i in ids if i not in gwids()]))
    S.write_json_atomic(S.CFG_FILE, dict(S.read_json(S.CFG_FILE), friendly_names=False))
    S.write_json_atomic(gwfile, {"Main": {"use_http": "1", "x": "y"}, "conversions": ["a=b"], "subscriptions": [{"id": "fremd/#", "toMS": ["2"]}, {"id": "shelly/#", "toMS": []}, {"id": "shellies/#", "toMS": []}]})
    sel = {"plugin": {"a": {"switch/0/output": "", "input/0/state": ""}}}
    # V1: the selection replaces shelly/#, foreign entries and settings stay
    r = run("mqtt-subs-set", mode="pick", src="plugin", v=2, sel=sel)
    eq((r["ver"], r["active"], r["error"], r["topics"]), (1, True, "", ["shelly/a/input/0/state", "shelly/a/switch/0/output"]))
    eq(gwids(), ["fremd/#", "shellies/#", "shelly/a/input/0/state", "shelly/a/switch/0/output"])
    g0 = S.read_json(gwfile)
    eq((g0["Main"], g0["conversions"], g0["subscriptions"][0], S.read_subs()), ({"use_http": "1", "x": "y"}, ["a=b"], {"id": "fremd/#", "toMS": ["2"]}, []))
    # added and removed in the gateway
    setgw(["fremd/#", "shellies/#", "shelly/a/switch/0/output", "shelly/a/switch/0/power", "shelly/ble_x/window", "shelly/cmd/a/x", "shelly/unbekannt/x"])
    S.gw_sync()
    eq(cfgsubs()["sel"]["plugin"], {"a": {"switch/0/output": "", "switch/0/power": ""}, "ble_x": {"window": ""}})
    eq(len(gwids()), 7)
    m = os.stat(gwfile).st_mtime_ns
    S.gw_sync()
    eq(os.stat(gwfile).st_mtime_ns, m)                                              # nothing to do: no write
    # both sides at once
    c = S.read_json(S.CFG_FILE)
    c["mq_subs"]["sel"]["plugin"]["a"] = {"switch/0/output": "", "online": ""}        # here: power out, online in
    S.write_json_atomic(S.CFG_FILE, c)
    setgw([x for x in gwids() if x != "shelly/ble_x/window"] + ["shelly/a/wifi/rssi"])
    S.gw_sync()
    eq(sorted(cfgsubs()["sel"]["plugin"]["a"]), ["online", "switch/0/output", "wifi/rssi"])
    eq(("ble_x" in cfgsubs()["sel"]["plugin"], "shelly/a/switch/0/power" in gwids(), "shelly/a/online" in gwids()), (False, False, True))
    # everything, then removed in the gateway
    run("mqtt-subs-set", mode="all", src="plugin", v=2, sel={})
    assert "shelly/#" in gwids() and "shelly/a/online" not in gwids(), gwids()
    setgw([x for x in gwids() if x != "shelly/#"] + ["shelly/a/online"])
    S.gw_sync()
    eq((cfgsubs()["mode"], cfgsubs()["sel"]["plugin"]), ("pick", {"a": {"online": ""}}))
    setgw(gwids() + ["shelly/#"])
    S.gw_sync()
    eq((cfgsubs()["mode"], "shelly/#" in gwids()), ("all", True))
    # topics of the Shelly itself; shellies/# was there before and is never removed
    S.remember_prefix({"a": "shellies/k"})
    run("mqtt-subs-set", mode="all", src="shelly", v=2, sel={})
    assert "shelly/#" not in gwids()
    run("mqtt-subs-set", mode="pick", src="shelly", v=2, sel={"shelly": {"a": {"switch/0/output": "shellies/k/status/switch:0|output"}}})
    assert "shellies/#" in gwids() and "shellies/k/status/switch:0" in gwids()
    setgw(gwids() + ["shellies/k/status/input:0", "shellies/k/rpc", "shellies/fremd/x"])
    S.gw_sync()
    eq(sorted(cfgsubs()["sel"]["shelly"]["a"]), ["shellies/k/status/input:0", "switch/0/output"])
    # the topic of the Shelly changes: selection and gateway follow
    S.remember_prefix({"a": "haus/kueche"})
    S.gw_sync()
    eq(sorted(cfgsubs()["sel"]["shelly"]["a"].values()), ["haus/kueche/status/input:0", "haus/kueche/status/switch:0|output"])
    eq(("haus/kueche/status/switch:0" in gwids(), "shellies/k/status/switch:0" in gwids(), "shellies/k/rpc" in gwids()), (True, False, True))
    S.remember_prefix({"a": "shellies/k"})
    S.gw_sync()
    # broken file: untouched
    good = open(gwfile).read()
    for bad in ("{", "[]", '{"subscriptions": 5}'):
        open(gwfile, "w").write(bad)
        before = cfgsubs()
        assert S.gw_sync()["error"]
        eq((open(gwfile).read(), cfgsubs()), (bad, before))
    open(gwfile, "w").write(good)
    GW.clean(S.SYSDIR, 1, S.read_json(S.SYNC_FILE)["1"])
    eq(gwids(), ["fremd/#", "shellies/#", "shelly/cmd/a/x", "shelly/unbekannt/x", "shellies/k/rpc", "shellies/fremd/x"])
    # V2: exact topics, single JSON values
    S.write_json_atomic(S.GENERAL_JSON, {"Mqtt": {"Gatewayversion": 2}})
    run("mqtt-subs-set", mode="pick", src="shelly", v=2, sel={"shelly": {"a": {"switch/0/output": "shellies/k/status/switch:0|output", "switch/0/energy": "shellies/k/status/switch:0|aenergy@@total"}}})
    v2 = S.read_json(v2file)["Subscriptions"]
    eq((len(v2), v2[0]["Id"], v2[0]["Jsonexpand"], sorted(j["Id"] for j in v2[0]["Json"])), (1, "shellies/k/status/switch:0", True, ["aenergy@@total", "output"]))
    v2[0]["Json"] = [dict(j, Toms=["2"]) for j in v2[0]["Json"] if j["Id"] == "output"] + [{"Id": "apower", "Toms": []}]
    S.write_json_atomic(v2file, {"Subscriptions": v2 + [{"Id": "fremd/x", "Toms": [], "Jsonexpand": False, "Json": []}], "X": 1})
    S.gw_sync()
    eq(sorted(cfgsubs()["sel"]["shelly"]["a"].values()), ["shellies/k/status/switch:0|apower", "shellies/k/status/switch:0|output"])
    d2 = S.read_json(v2file)
    eq((d2["X"], d2["Subscriptions"][0]["Json"][0]["Toms"], len(d2["Subscriptions"])), (1, ["2"], 2))
    S.write_json_atomic(S.STATE_FILE, {"devices": {"a": {"values": {"switch/0/output": True}, "inputs": [0]}}})
    r = run("mqtt-subs-set", mode="all", src="plugin", v=2, sel={})
    eq((len(r["topics"]), "shelly/a/input/0/single_push" in r["topics"], any("#" in t for t in r["topics"])), (6, True, False))
    S.write_json_atomic(S.STATE_FILE, {"devices": {"a": {"values": {"switch/0/power": 1}}}})        # new value; others missing for a moment
    eq(len(S.gw_sync()["topics"]), 7)
    d2 = S.read_json(v2file)
    S.write_json_atomic(v2file, dict(d2, Subscriptions=[x for x in d2["Subscriptions"] if x["Id"] != "shelly/a/switch/0/power"]))
    r = S.gw_sync()
    eq((len(r["topics"]), cfgsubs()["mode"], S.gw_sync()["topics"] == r["topics"]), (6, "pick", True))
    for f in (gwfile, v2file, S.SYNC_FILE, S.STATE_FILE, S.GENERAL_JSON):
        os.remove(f)


def test_verify():
    g, g1 = F.Gen2(), F.Gen1()
    g.status["cover:0"] = {"id": 0, "state": "stopped", "current_pos": 40}
    make({"devices": [{"id": "a", "name": "A", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "b", "name": "B", "ip": g1.host, "mac": g1.mac, "gen": 1}]})
    V, cfg = S.VF, S.load_config()
    for d in cfg["devices"]:
        d["enabled"] = True
    eq(V.http_intent("http://x/rpc/Switch.Set?id=1&on=true"), ("switch", 1, {"op": "on"}))
    eq(V.http_intent("http://x/rpc/Light.Set?id=0&on=true&brightness=40"), ("light", 0, {"op": "on", "brightness": 40}))
    eq(V.http_intent("http://x/roller/0?go=to_pos&roller_pos=30"), ("cover", 0, {"op": "position", "pos": 30}))
    eq(V.http_intent("http://x/rpc/BluTrv.Call?id=201&method=%22TRV.SetTarget%22&params=%7B%22id%22:0,%22target_C%22:22%7D"), ("blutrv", 201, {"op": "target", "target": 22}))
    eq(V.http_intent("http://x/status"), None)
    eq(V.topic_intent(3, "command/switch:0", "on"), ("switch", 0, {"op": "on"}))
    eq(V.topic_intent(3, "rpc", '{"id":1,"method":"RGBW.Set","params":{"id":0,"on":false}}'), ("rgbw", 0, {"op": "off"}))
    eq(V.topic_intent(1, "relay/1/command", "off"), ("switch", 1, {"op": "off"}))
    eq(V.topic_intent(1, "roller/0/command/pos", "70"), ("cover", 0, {"op": "position", "pos": 70}))
    for bad in ("", "{", "[1]", '{"params":5}', "pos,x"):
        V.topic_intent(3, "rpc", bad), V.topic_intent(3, "command/cover:0", bad), V.topic_intent(1, "light/0/set", bad)
    b = {"cover/0/state": "stopped", "cover/0/position": 40, "switch/0/output": True}
    chk = lambda i, now: all(V.reached(e, now, b) for e in V.expect(i, b))  # noqa: E731
    eq(chk(("cover", 0, {"op": "position", "pos": 80}), {"cover/0/state": "opening", "cover/0/position": 41}), True)
    eq(chk(("cover", 0, {"op": "position", "pos": 80}), {"cover/0/state": "closing", "cover/0/position": 39}), False)
    eq(V.expect(("switch", 0, {"op": "toggle"}), b), [("switch/0/output", "bool", False)])
    # Gen1 over HTTP
    r = S.http_check(cfg, "http://%s/relay/0?turn=on" % g1.host)
    eq((r["verify"]["state"], r["verify"]["items"], r["verify"]["dev"]), ("ok", [{"k": "switch/0/output", "before": False, "now": True}], "b"))
    eq(S.http_check(cfg, "http://%s/relay/0?turn=on" % g1.host)["verify"]["state"], "same")
    eq(S.http_check(cfg, "http://%s/status" % g1.host)["verify"]["state"], "unknown")
    eq("verify" in S.http_check(cfg, "http://%s/status" % F.Gen1().host), False)                # not one of the devices
    # MQTT: the command arrives / gets lost
    real, sent, heard = S.mqtt_send, [], []
    try:
        def broker(c, topic, payload, listen=()):
            heard[:] = listen
            sent.append(topic)
            if "lost" not in payload:
                g.call("Switch.Set", {"id": 0, "on": payload in ("1", "on")})
            return True
        S.mqtt_send = broker
        r = S.mqtt_check(cfg, "shelly/cmd/a/switch/0", "1")
        eq((r["verify"]["state"], r["verify"]["dev"], r["delivered"], heard), ("ok", "a", True, ["shelly/a/#"]))
        S.mqtt_send = lambda *x: True
        r = S.mqtt_check(cfg, "shelly/cmd/a/switch/0", "0")["verify"]
        eq((r["state"], r["items"]), ("no", [{"k": "switch/0/output", "before": True, "now": True}]))
        S.mqtt_send = broker
        g.mq["topic_prefix"] = "shellies/x"
        eq(S.mqtt_check(cfg, "shellies/x/command/switch:0", "off")["verify"]["state"], "ok")
        eq(S.mqtt_check(cfg, "foo/bar", "1")["verify"]["state"], "unknown")
        eq(S.mqtt_check(cfg, "shelly/cmd/zb_nix/switch/0", "1")["verify"]["state"], "unknown")
        eq(S.mqtt_check(cfg, "shelly/cmd/all/off", "1")["verify"]["state"], "unknown")
        n = len(sent)
        g.stop()
        eq(S.mqtt_check(cfg, "shelly/cmd/a/switch/0", "1")["verify"]["state"], "unknown")       # sent exactly once
        eq(len(sent), n + 1)
    finally:
        S.mqtt_send = real


def test_firmware():
    g, g1 = F.Gen2(), F.Gen1()
    d = make({"devices": [{"id": "a", "name": "A", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "b", "name": "B", "ip": g1.host, "mac": g1.mac, "gen": 1}]})

    def run(action, dev, **data):
        class A:
            pass
        a = A()
        a.action, a.dev, a.file = action, dev, os.path.join(S.LOGDIR, "t.json")
        S.write_json_atomic(a.file, data)
        return S.cli_firmware(a)
    r = run("fw-list", "a")
    eq((r["current"], r["stable"], r["beta"], r["alt"][0]["name"]), ("1.7.0", "1.7.1", "1.8.0-beta2", "Zigbee"))
    r = run("fw-list", "b")
    eq((r["current"], r["stable"], r["beta"]), ("1.9.0", "1.14.0", "1.14.1-rc1"))
    run("fw-install", "a", stage="beta", to="1.8.0-beta2")
    assert ("Shelly.Update", {"stage": "beta"}) in g.calls
    d.process_queue()
    eq((d.dstate("a")["ota"]["state"], d.dstate("a")["ota"]["to"]), ("running", "1.8.0-beta2"))
    run("fw-install", "a", stage="url", url="http://10.0.0.5/fw.zip", to="9")
    assert ("Shelly.Update", {"url": "http://10.0.0.5/fw.zip"}) in g.calls
    d.process_queue()
    eq(d.dstate("a")["ota"]["to"], "")
    for st, want in (("stable", "/ota?update=true"), ("beta", "/ota?beta=true")):
        run("fw-install", "b", stage=st)
        assert want in g1.log, g1.log[-3:]
    run("fw-install", "b", stage="url", url="http://10.0.0.5/a.zip?x=1")
    assert "/ota?url=http%3A%2F%2F10.0.0.5%2Fa.zip%3Fx%3D1" in g1.log
    for bad in ({"stage": "alt"}, {}, {"stage": "url"}, {"stage": "url", "url": "file:///etc"}):
        raises(ValueError, lambda: run("fw-install", "a", **bad))
    for f in os.listdir(S.QUEUE_DIR):
        os.remove(os.path.join(S.QUEUE_DIR, f))


def test_firmware_all():
    g, g1 = F.Gen2(), F.Gen1()
    d = make({"devices": [{"id": "a", "name": "A", "ip": g.host, "mac": g.mac, "gen": 3}, {"id": "b", "name": "B", "ip": g1.host, "mac": g1.mac, "gen": 1},
                          {"id": "c", "name": "C", "ip": "127.0.0.1", "mac": "AABBCC000001", "gen": 3, "sleepy": True},
                          {"id": "e", "name": "E", "ip": "127.0.0.1:9", "mac": "AABBCC000002", "gen": 3},
                          {"id": "f", "name": "F", "ip": g.host, "mac": "AABBCC000003", "gen": 3, "enabled": False}]})

    def run(action, **data):
        class A:
            pass
        a = A()
        a.action, a.dev, a.file = action, "", os.path.join(S.LOGDIR, "t.json")
        S.write_json_atomic(a.file, data)
        return S.cli_firmware(a)
    r = run("fw-check-all")
    eq([(x["id"], x["current"], x["to"]) for x in r["update"]], [("a", "1.7.0", "1.7.1"), ("b", "1.9.0", "1.14.0")])
    eq([x["id"] for x in r["skip"]], ["c"])                       # battery device
    eq([x["id"] for x in r["fail"]], ["e"])                       # not reachable
    eq(r["current"], [])                                          # "f" is switched off: not asked
    n = len([c for c in g.calls if c[0] == "Shelly.Update"])
    r = run("fw-all", ids={"a": "1.7.1", "c": "9", "zz": "1"})
    eq([(x["id"], x["to"]) for x in r["started"]], [("a", "1.7.1")])
    eq([x["id"] for x in r["skip"]], ["c"])
    eq(len([c for c in g.calls if c[0] == "Shelly.Update"]), n + 1)
    assert ("Shelly.Update", {"stage": "stable"}) in g.calls
    assert not any("/ota?update=true" in x for x in g1.log)       # "b" was not ticked
    d.process_queue()
    eq((d.dstate("a")["ota"]["state"], d.dstate("a")["ota"]["to"]), ("running", "1.7.1"))
    raises(ValueError, lambda: run("fw-all", ids={}))
    for f in os.listdir(S.QUEUE_DIR):
        os.remove(os.path.join(S.QUEUE_DIR, f))


def test_ota_reconnect():
    """restart after the update without an offline phase: the new version must be noticed"""
    g = F.Gen2()
    d = make({"devices": [{"id": "x", "name": "X", "ip": g.host, "mac": g.mac, "gen": 3}]})
    d.sync_workers()
    wait(lambda: g.clients and d.dstate("x").get("fw") == "1.7.0", what="connected")
    old = F.Gen2.info
    try:
        d.ota(d.devices()[0], "running", 88)
        F.Gen2.info = lambda self: dict(old(self), ver="2.1.1")
        for ws in list(g.clients):
            ws.close()
        g.clients.clear()
        wait(lambda: d.dstate("x")["ota"]["state"] in ("done", "step") and d.dstate("x")["fw"] == "2.1.1", 20, "new version")
    finally:
        F.Gen2.info = old
        d.stopping = True
        for w in d.workers.values():
            w.stop()


def test_longscan():
    g = F.Gen2(mac="AABBCC0000E1", app="HTG3")
    d = make({"devices": []})
    S.queue_job("plugin", "__longscan", "99")
    d.process_queue()
    assert d.long_active() and 35.9 < (d.long["until"] - time.time()) / 3600 <= 36
    old, SC.scan_hosts, probe = SC.scan_hosts, lambda extra="": (["127.0.0.1"], []), SC.probe
    SC.probe = lambda ip, timeout=1, port=80: SC.describe(g.info(), ip)
    conn = S.socket.create_connection

    class K:
        def close(self):
            pass
    try:
        S.socket.create_connection = lambda *a: K()
        eq(d.long_sweep(), 1)
        eq((d.discovered["AABBCC0000E1"]["sleepy"], d.discovered["AABBCC0000E1"]["via"]), (True, "Langzeitsuche"))
        eq(d.long_sweep(), 1)                                  # battery device: address is asked again
        g.app = "S1PMG3"
        d.long_sweep()
        eq(d.long_sweep(), 0)                                  # always on: only once per hour
    finally:
        S.socket.create_connection, SC.scan_hosts = conn, old
    d.long_save()
    eq(S.Daemon().discovered["AABBCC0000E1"]["product"], d.discovered["AABBCC0000E1"]["product"])      # survives a restart
    # mDNS announcement: asked at once; already asleep again -> recorded by its name
    SC.probe = lambda *a, **k: None
    q = b"\0\0\0\0" + b"\0" * 8 + b"\x16shellyhtg3-aabbcc0000e2\x05local"
    d.mdns_packet(q, "10.0.0.8")                               # query of somebody else
    d.mdns_packet(b"\0\0\x84\0" + q[4:], "10.0.0.8")
    wait(lambda: "AABBCC0000E2" in d.discovered, 6, "mdns")
    eq((d.discovered["AABBCC0000E2"]["ip"], d.discovered["AABBCC0000E2"]["sleepy"]), ("10.0.0.8", True))
    d.mdns_packet(b"", "10.0.0.8")
    SC.probe = probe
    d.long_start(0)
    assert not d.long_active()
    d.state_dirty = True
    d.write_state()
    assert S.read_json(S.STATE_FILE)["longscan"]["until"] <= time.time()
    os.remove(S.LONGSCAN_FILE)


def test_backup():
    import backup as BK
    g = F.Gen2()
    make({"devices": [{"id": "gw", "name": "GW", "ip": g.host, "mac": g.mac, "gen": 3}], "ble": []})
    name, data = BK.create("full", S.device_snapshot)
    p = os.path.join(S.DATADIR, name)
    open(p, "wb").write(data)
    m = BK.inspect(p)
    eq(m["device_settings"], ["gw"])
    os.remove(S.CFG_FILE)
    eq(len(BK.restore(p)["restored"]) >= 2, True)
    eq(S.load_config()["devices"][0]["id"], "gw")
    open(p, "wb").write(b"kaputt")
    raises(BK.BackupError, BK.inspect, p)
    BK.auto_all(S.read_json(S.CFG_FILE))
    eq(len(BK.list_backups()), 1)


def test_queue_and_reload():
    g = F.Gen2()
    d = make({"devices": [{"name": "GW", "ip": g.host, "mac": g.mac, "gen": 3}]})
    S.queue_job("gw", "switch/0/on", "")
    S.write_json_atomic(os.path.join(S.QUEUE_DIR, "0_old.json"), {"dev": "gw", "action": "switch/0/off", "ts": time.time() - 100})
    open(os.path.join(S.QUEUE_DIR, "1_x.json"), "w").write("{kaputt")
    d.process_queue()
    wait(lambda: any(m == "Switch.Set" for m, _ in g.calls), 3, "queue")
    eq([p["on"] for m, p in g.calls if m == "Switch.Set"], [True])
    eq(os.listdir(S.QUEUE_DIR), [])
    open(S.CFG_FILE, "w").write("{kaputt")
    d.cfg_mtime = 0
    d.reload_config()
    eq(len(d.cfg["devices"]), 1)            # broken file does not wipe the devices
    d.stopping = True


def test_udp_known():
    import udpports as UP
    home = tempfile.mkdtemp()
    mk = lambda *p: os.makedirs(os.path.join(home, *p), exist_ok=True)  # noqa: E731
    mk("config", "system")
    mk("config", "plugins", "abfallkalender")
    mk("config", "plugins", "stellantis")
    mk("config", "plugins", "shellymgr")
    json.dump({"Main": {"udpport": "11883"}}, open(os.path.join(home, "config", "system", "mqttgateway.json"), "w"))
    json.dump({"Mqtt": {"Udpinport": "11885"}}, open(os.path.join(home, "config", "system", "general.json"), "w"))
    json.dump({"udp_enabled": "1", "udp_port": "7063", "udp_ms": "1"}, open(os.path.join(home, "config", "plugins", "abfallkalender", "abfall.json"), "w"))
    open(os.path.join(home, "config", "plugins", "stellantis", "stellantis.cfg"), "w").write("UDP_PORT=7064\nudp_cmd_port = 7065\nfoo=1\n")
    json.dump({"mqtt_udp_port": 11883, "udp_port": 7050}, open(os.path.join(home, "config", "plugins", "stellantis", "stellantis.json"), "w"))
    json.dump({"udp_ms": 7099}, open(os.path.join(home, "config", "plugins", "shellymgr", "shelly.json"), "w"))
    k = UP.known_ports(home, "shellymgr")
    by = {(x["source"], x["port"]): x for x in k}
    eq(by[("Abfallkalender", 7063)]["side"], "miniserver")
    eq(by[("Stellantis Vehicles", 7064)]["side"], "miniserver")
    eq(by[("Stellantis Vehicles", 7065)]["side"], "loxberry")             # command port: received on the LoxBerry
    eq(by[("MQTT-Gateway", 11885)]["side"], "loxberry")
    eq(by[("Stellantis Vehicles", 11883)]["side"], "ref")              # only names the port of the gateway
    eq(by[("Stellantis Vehicles", 7050)]["side"], "miniserver")
    eq(("Loxone", 7777) in by, True)
    eq(any(x["source"] == "Shelly Manager" for x in k), False)            # own config is not scanned
    eq(UP.known_ports(os.path.join(home, "gibtsnicht"))[0]["source"], "Loxone")
    # a Shelly on the port of another plugin: duplicate, and the port is used
    old = S.miniservers, S.resolve_miniserver
    S.miniservers = lambda: {"1": {"name": "MS", "ip": "10.1.1.1"}}
    S.resolve_miniserver = lambda v: "10.1.1.1"
    try:
        cfg = {"devices": [{"id": "a", "name": "Shelly A"}], "loxone_ports": {}}
        dup, used = S.port_check(cfg, {"a": {"dst": "10.1.1.1:7063"}}, k)
        eq([sorted(d["names"]) for d in dup if d["port"] == 7063], [["Abfallkalender: udp_port (abfall.json)", "Shelly A"]])
        eq(7064 in used["10.1.1.1"] and 7065 not in used["10.1.1.1"], True)
        eq([d for d in dup if d["port"] == 11883], [])                  # gateway + Stellantis template: no duplicate
    finally:
        S.miniservers, S.resolve_miniserver = old


if __name__ == "__main__":
    only = sys.argv[1:]
    failed = 0
    for n, fn in [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and (not only or n in only)]:
        try:
            fn()
            print("OK  ", n)
        except Exception:  # noqa: BLE001
            import traceback
            failed += 1
            print("FAIL", n)
            traceback.print_exc(limit=-4)
    sys.exit(1 if failed else 0)
