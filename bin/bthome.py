# -*- coding: utf-8 -*-
"""BTHome v2: decoder for advertisements (service data 0xFCD2) and names of the object ids."""
import base64


# --------------------------------------------------------------------------
# AES-128-CCM (decryption of short radio packets; no extra package needed)
# --------------------------------------------------------------------------
def _make_sbox():
    p = q = 1
    s = [0] * 256
    while True:
        p = p ^ (p << 1) & 0xFF ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        r = q | q << 8
        s[p] = (q ^ r >> 7 ^ r >> 6 ^ r >> 5 ^ r >> 4) & 0xFF ^ 0x63
        if p == 1:
            s[0] = 0x63
            return s


SBOX = _make_sbox()


def _xtime(a):
    return (a << 1 ^ (0x1B if a & 0x80 else 0)) & 0xFF


def _expand(key):
    w, rcon = [list(key[i:i + 4]) for i in range(0, 16, 4)], 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xtime(rcon)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    return [sum(w[i:i + 4], []) for i in range(0, 44, 4)]


def _aes(rk, block):
    s = [a ^ b for a, b in zip(block, rk[0])]
    for rnd in range(1, 11):
        s = [SBOX[s[(i + 4 * (i % 4)) % 16]] for i in range(16)]          # SubBytes + ShiftRows
        if rnd < 10:
            o = []
            for c in range(0, 16, 4):
                a = s[c:c + 4]
                x = a[0] ^ a[1] ^ a[2] ^ a[3]
                o += [a[i] ^ x ^ _xtime(a[i] ^ a[(i + 1) % 4]) for i in range(4)]
            s = o
        s = [a ^ b for a, b in zip(s, rk[rnd])]
    return bytes(s)


def ccm_decrypt(key, nonce, data, tag):
    """Returns the plain text or None when the tag does not match"""
    rk, n, m = _expand(key), 15 - len(nonce), len(tag)

    def stream(i):
        return _aes(rk, bytes([n - 1]) + nonce + i.to_bytes(n, "big"))
    plain = b""
    for i in range(0, len(data), 16):
        plain += bytes(a ^ b for a, b in zip(data[i:i + 16], stream(i // 16 + 1)))
    mac = _aes(rk, bytes([(m - 2) // 2 << 3 | n - 1]) + nonce + len(plain).to_bytes(n, "big"))
    for i in range(0, len(plain), 16):
        mac = _aes(rk, bytes(a ^ b for a, b in zip(plain[i:i + 16].ljust(16, b"\0"), mac)))
    return plain if bytes(a ^ b for a, b in zip(mac, stream(0)))[:m] == tag else None


# id: (name, bytes, signed, factor, unit)
SENSORS = {
    0x01: ("battery", 1, 0, 1, "%"), 0x02: ("temperature", 2, 1, .01, "°C"), 0x03: ("humidity", 2, 0, .01, "%"),
    0x04: ("pressure", 3, 0, .01, "hPa"), 0x05: ("illuminance", 3, 0, .01, "lx"), 0x06: ("mass", 2, 0, .01, "kg"),
    0x07: ("mass_lb", 2, 0, .01, "lb"), 0x08: ("dewpoint", 2, 1, .01, "°C"), 0x09: ("count", 1, 0, 1, ""),
    0x0A: ("energy", 3, 0, .001, "kWh"), 0x0B: ("power", 3, 0, .01, "W"), 0x0C: ("voltage", 2, 0, .001, "V"),
    0x0D: ("pm25", 2, 0, 1, "µg/m³"), 0x0E: ("pm10", 2, 0, 1, "µg/m³"), 0x12: ("co2", 2, 0, 1, "ppm"),
    0x13: ("tvoc", 2, 0, 1, "µg/m³"), 0x14: ("moisture", 2, 0, .01, "%"), 0x2E: ("humidity", 1, 0, 1, "%"),
    0x2F: ("moisture", 1, 0, 1, "%"), 0x3D: ("count", 2, 0, 1, ""), 0x3E: ("count", 4, 0, 1, ""),
    0x3F: ("rotation", 2, 1, .1, "°"), 0x40: ("distance_mm", 2, 0, 1, "mm"), 0x41: ("distance", 2, 0, .1, "m"),
    0x42: ("duration", 3, 0, .001, "s"), 0x43: ("current", 2, 0, .001, "A"), 0x44: ("speed", 2, 0, .01, "m/s"),
    0x45: ("temperature", 2, 1, .1, "°C"), 0x46: ("uv_index", 1, 0, .1, ""), 0x47: ("volume", 2, 0, .1, "L"),
    0x48: ("volume_ml", 2, 0, 1, "mL"), 0x49: ("flow", 2, 0, .001, "m³/h"), 0x4A: ("voltage", 2, 0, .1, "V"),
    0x4B: ("gas_volume", 3, 0, .001, "m³"), 0x4C: ("gas_volume", 4, 0, .001, "m³"), 0x4D: ("energy", 4, 0, .001, "kWh"),
    0x4E: ("volume", 4, 0, .001, "L"), 0x4F: ("water", 4, 0, .001, "L"), 0x50: ("timestamp", 4, 0, 1, ""),
    0x51: ("acceleration", 2, 0, .001, "m/s²"), 0x52: ("gyroscope", 2, 0, .001, "°/s"),
    0x55: ("volume_storage", 4, 0, .001, "L"), 0x56: ("conductivity", 2, 0, 1, "µS/cm"), 0x57: ("temperature", 1, 1, 1, "°C"),
    0x58: ("temperature", 1, 1, .35, "°C"), 0x59: ("count", 1, 1, 1, ""), 0x5A: ("count", 2, 1, 1, ""),
    0x5B: ("count", 4, 1, 1, ""), 0x5C: ("power", 4, 1, .01, "W"), 0x5D: ("current", 2, 1, .001, "A"),
    0x5E: ("direction", 2, 0, .01, "°"), 0x5F: ("precipitation", 2, 0, .1, "mm"), 0x60: ("channel", 1, 0, 1, ""),
    0x61: ("rpm", 2, 0, 1, "rpm"), 0x62: ("speed", 4, 1, .000001, "m/s"), 0x63: ("acceleration", 4, 1, .000001, "m/s²"),
    0x64: ("light_level", 1, 0, 1, ""), 0x65: ("settings_revision", 1, 0, 1, ""),
}
BINARY = {
    0x0F: "generic", 0x10: "power_on", 0x11: "opening", 0x15: "battery_low", 0x16: "battery_charging",
    0x17: "carbon_monoxide", 0x18: "cold", 0x19: "connectivity", 0x1A: "door", 0x1B: "garage_door", 0x1C: "gas",
    0x1D: "heat", 0x1E: "light", 0x1F: "lock", 0x20: "moisture_detected", 0x21: "motion", 0x22: "moving",
    0x23: "occupancy", 0x24: "plug", 0x25: "presence", 0x26: "problem", 0x27: "running", 0x28: "safety",
    0x29: "smoke", 0x2A: "sound", 0x2B: "tamper", 0x2C: "vibration", 0x2D: "window",
}
BUTTON = {1: "single_push", 2: "double_push", 3: "triple_push", 4: "long_push", 5: "long_double_push",
          6: "long_triple_push", 0x80: "hold_press", 0x81: "hold_release", 0xFE: "hold_press"}
DIMMER = {1: "rotate_left", 2: "rotate_right"}
HIDDEN = {"settings_revision", "timestamp"}


class BTHomeError(Exception):
    pass


def norm_addr(a):
    return "".join(c for c in str(a or "").lower() if c in "0123456789abcdef")


def obj_name(oid):
    if oid in SENSORS:
        return SENSORS[oid][0]
    return BINARY.get(oid) or {0x3A: "button", 0x3C: "dimmer"}.get(oid) or "obj_%s" % oid


def unit(name):
    for n, _l, _s, _f, u in SENSORS.values():
        if n == name:
            return u
    return ""


def sensor_key(oid, idx=0):
    return obj_name(oid) + ("_%d" % idx if idx else "")


def decode(data, addr="", key=""):
    """bytes (or base64 text) -> {"values": {name: value}, "events": [(idx, event, steps)], "packet_id": n, "encrypted": bool}"""
    if isinstance(data, str):
        data = base64.b64decode(data)
    if len(data) < 1 or data[0] >> 5 != 2:
        raise BTHomeError("keine BTHome-v2-Daten")
    info, body = data[0], data[1:]
    enc = bool(info & 1)
    if enc:
        if not key:
            raise BTHomeError("verschlüsselt – Schlüssel fehlt")

        if len(body) < 9:
            raise BTHomeError("Daten zu kurz")
        nonce = bytes.fromhex(norm_addr(addr)) + b"\xd2\xfc" + bytes([info]) + body[-8:-4]
        body = ccm_decrypt(bytes.fromhex(key), nonce, body[:-8], body[-4:])
        if body is None:
            raise BTHomeError("Entschlüsselung fehlgeschlagen (Schlüssel falsch?)")
    res = {"values": {}, "events": [], "packet_id": None, "encrypted": enc}
    seen, pos, btn, dim = {}, 0, 0, 0
    while pos < len(body):
        oid = body[pos]
        pos += 1
        if oid == 0x00:
            if pos >= len(body):
                break
            res["packet_id"] = body[pos]
            pos += 1
            continue
        if oid == 0x3A:
            if pos >= len(body):
                break
            ev = BUTTON.get(body[pos])
            if ev:
                res["events"].append((btn, ev, 0))
            btn += 1
            pos += 1
            continue
        if oid == 0x3C:
            ev = DIMMER.get(body[pos]) if pos < len(body) else None
            steps = body[pos + 1] if pos + 1 < len(body) else 0
            if ev:
                res["events"].append((dim, ev, steps))
            dim += 1
            pos += 2
            continue
        if oid in BINARY:
            if pos >= len(body):
                break
            raw, size = bool(body[pos]), 1
        elif oid in SENSORS:
            _n, size, signed, factor, _u = SENSORS[oid]
            if pos + size > len(body):
                break
            raw = int.from_bytes(body[pos:pos + size], "little", signed=bool(signed))
            raw = round(raw * factor, 6) if factor != 1 else raw
        elif oid in (0x53, 0x54):
            n = body[pos] if pos < len(body) else 0
            raw = body[pos + 1:pos + 1 + n]
            raw = raw.decode("utf-8", "replace") if oid == 0x53 else raw.hex()
            size = n + 1
        elif oid == 0xF0:
            pos += 2
            continue
        elif oid == 0xF1:
            pos += 4
            continue
        elif oid == 0xF2:
            pos += 3
            continue
        else:
            break                    # unknown object: length unknown, rest cannot be parsed
        pos += size
        name = {0x53: "text", 0x54: "raw"}.get(oid) or obj_name(oid)
        n = seen.get(name, 0)
        seen[name] = n + 1
        if name not in HIDDEN:
            res["values"][name + ("_%d" % n if n else "")] = raw
    return res
