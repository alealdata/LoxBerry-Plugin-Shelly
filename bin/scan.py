# -*- coding: utf-8 -*-
"""Network scan: finds Shelly devices of all generations (GET /shelly works without login on every generation)."""
import concurrent.futures
import ipaddress
import json
import re
import socket
import subprocess
import time

import gen1
import gen2
import net

MAX_HOSTS = 4096


class ScanError(Exception):
    pass


def local_networks():
    """Private IPv4 networks of this machine (docker/vpn interfaces are skipped)"""
    out = []
    try:
        txt = subprocess.run(["ip", "-o", "-4", "addr", "show", "scope", "global"], capture_output=True, text=True, timeout=5).stdout
        for m in re.finditer(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+/\d+)", txt, re.M):
            if re.match(r"(docker|br-|veth|virbr|tun|tap|wg|lxc)", m.group(1)):
                continue
            n = ipaddress.ip_interface(m.group(2)).network
            if n.prefixlen < 22:             # huge networks: only the own /24
                n = ipaddress.ip_network("%s/24" % m.group(2).split("/")[0], strict=False)
            out.append(n)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if not out:
        ip = local_ip()
        if ip:
            out.append(ipaddress.ip_network(ip + "/24", strict=False))
    return [n for i, n in enumerate(out) if n not in out[:i] and not n.is_loopback]


def local_ip(target="192.168.255.1"):
    """Own address used to reach target"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((target, 9))
        ip = s.getsockname()[0]
        return "" if ip.startswith("127.") or ip == "0.0.0.0" else ip
    except OSError:
        return ""
    finally:
        s.close()


def parse_networks(text):
    """'192.168.1.0/24, 10.0.5.20-10.0.5.40, 10.0.0.7' -> list of address strings"""
    hosts = []
    for part in re.split(r"[\s,;]+", str(text or "").strip()):
        if not part:
            continue
        try:
            if "/" in part:
                n = ipaddress.ip_network(part, strict=False)
                if n.version != 4 or n.num_addresses > MAX_HOSTS:
                    raise ScanError("Netz %s ist zu groß (max. /20)" % part)
                hosts += [str(h) for h in n.hosts()]
            elif "-" in part:
                a, b = part.split("-", 1)
                if "." not in b:
                    b = a.rsplit(".", 1)[0] + "." + b
                x, y = int(ipaddress.IPv4Address(a)), int(ipaddress.IPv4Address(b))
                if y < x or y - x > MAX_HOSTS:
                    raise ScanError("Bereich %s ungültig" % part)
                hosts += [str(ipaddress.IPv4Address(i)) for i in range(x, y + 1)]
            else:
                hosts.append(str(ipaddress.IPv4Address(part)))
        except ValueError:
            raise ScanError("Ungültige Netzangabe: %s" % part)
    if len(hosts) > MAX_HOSTS:
        raise ScanError("Zu viele Adressen (%d, max. %d)" % (len(hosts), MAX_HOSTS))
    return list(dict.fromkeys(hosts))


def describe(info, ip):
    """/shelly answer -> device record, None if it is not a Shelly"""
    if not isinstance(info, dict) or not info.get("mac"):
        return None
    mac = re.sub(r"[^0-9A-F]", "", str(info["mac"]).upper())
    if len(mac) != 12:
        return None
    gen = info.get("gen")
    if isinstance(gen, int) and gen >= 2:
        app = str(info.get("app") or "")
        return {"gen": gen, "mac": mac, "ip": ip, "model": str(info.get("model") or ""), "app": app,
                "product": gen2.product_name(app, str(info.get("model") or ""), gen),
                "host": str(info.get("id") or ""), "name": str(info.get("name") or ""), "fw": str(info.get("ver") or ""),
                "auth": bool(info.get("auth_en")), "sleepy": gen2.is_sleepy(app, gen), "profile": str(info.get("profile") or "")}
    if info.get("type"):
        t = str(info["type"])
        m = re.search(r"v?(\d+\.\d+\.\d+)", str(info.get("fw") or ""))
        return {"gen": 1, "mac": mac, "ip": ip, "model": t, "app": t, "product": gen1.MODELS.get(t, t), "host": "", "name": "",
                "fw": m.group(1) if m else str(info.get("fw") or ""), "auth": bool(info.get("auth")),
                "sleepy": gen1.is_sleepy(t), "profile": ""}
    return None


def probe(ip, timeout=1.5, port=80):
    """Cheap TCP check first, then /shelly. Returns record or None."""
    host = ip if port == 80 else "%s:%d" % (ip, port)
    try:
        socket.create_connection((ip, port), timeout).close()
    except OSError:
        return None
    for attempt in (0, 1):                   # ESP8266 devices sometimes drop the first request
        try:
            code, text = net.http(host, "/shelly", timeout=4)
            if code != 200:
                return None
            return describe(json.loads(text), host)
        except net.NetError:
            if attempt:
                return None
        except ValueError:
            return None
    return None


def scan(hosts, workers=64, timeout=1.5, progress=None, stop=None):
    found, done = [], 0
    last = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(lambda h: None if stop and stop() else probe(h, timeout), h) for h in hosts]
        for f in concurrent.futures.as_completed(futs):
            done += 1
            r = f.result()
            if r:
                found.append(r)
            if progress and (r or time.time() - last > 1):
                last = time.time()
                progress(done, len(hosts), found)
    uniq = {}
    for r in found:
        uniq[r["mac"]] = r
    return sorted(uniq.values(), key=lambda r: tuple(int(x) if x.isdigit() else 0 for x in r["ip"].split(":")[0].split(".")))


def scan_hosts(extra=""):
    nets = local_networks()
    hosts = []
    for n in nets:
        hosts += [str(h) for h in n.hosts()]
    hosts += parse_networks(extra)
    return list(dict.fromkeys(hosts))[:MAX_HOSTS], [str(n) for n in nets]
