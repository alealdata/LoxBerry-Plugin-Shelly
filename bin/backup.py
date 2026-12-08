# -*- coding: utf-8 -*-
"""Backup and restore of the Shelly plugin (modelled on the Stellantis plugin).

Two kinds:
  config  - settings: shelly.json (devices, Bluetooth, API key, passwords, broker settings) + mqtt_subscriptions.cfg
  full    - additionally a snapshot of the settings of every reachable device
Both contain the API key and - if entered - HTTP passwords of the devices / own broker password: keep the files safe.
A config backup is created automatically once a day (DATADIR/backups, the last 14 are kept) and, if a
backup target (PC/NAS share, USB stick) is configured, copied there once a day.
"""
import datetime as dt
import io
import json
import logging
import os
import re
import time
import zipfile

BINDIR = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.basename(BINDIR)
LBHOME = os.environ.get("LBHOMEDIR") or os.path.abspath(os.path.join(BINDIR, "..", "..", ".."))
CONFIGDIR = os.path.join(LBHOME, "config", "plugins", FOLDER)
DATADIR = os.path.join(LBHOME, "data", "plugins", FOLDER)

LOG = logging.getLogger("shellymgr")

BACKUP_DIR = os.path.join(DATADIR, "backups")
SNAPSHOT_DIR = os.path.join(DATADIR, "device_settings")
KEEP_AUTO = 14
FORMAT = 1
PLUGIN_ID = "loxberry-shelly"

CONFIG_FILES = ("shelly.json", "mqtt_subscriptions.cfg")
DATA_PATTERNS = (r"device_settings/[a-z0-9_-]{1,40}\.json",)
TARGET_NAME_RE = r"shelly_backup_(config|full)_\d{8}_\d{6}\.zip"
STORAGE_DIR = os.path.join(LBHOME, "system", "storage")       # LoxBerry: smb/<server>/<share>, usb/<device>
EXTERNAL_ROOTS = ("/media/", "/mnt/")
TARGET_STATUS_FILE = os.path.join(BACKUP_DIR, "target_status.json")


class BackupError(Exception):
    pass


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _config():
    return _read_json(os.path.join(CONFIGDIR, "shelly.json"), {}) or {}


def _data_files():
    out = []
    for sub in ("device_settings",):
        d = os.path.join(DATADIR, sub)
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            rel = sub + "/" + f
            if any(re.fullmatch(p, rel) for p in DATA_PATTERNS):
                out.append(rel)
    return out


# --------------------------------------------------------------------------
# create / inspect / restore
# --------------------------------------------------------------------------
def create(kind="config", snapshot=None):
    """Return (filename, zip bytes). snapshot(dev) -> settings dict or None (full backups only)."""
    if kind not in ("config", "full"):
        raise BackupError("Unbekannte Backup-Art: %s" % kind)
    cfg = _config()
    snaps = {}
    if kind == "full" and snapshot:
        for dev in cfg.get("devices") or []:
            try:
                s = snapshot(dev)
            except Exception as e:  # noqa: BLE001 - a dead device must not break the backup
                LOG.info("Backup: Einstellungen von %s nicht lesbar: %s", dev.get("name"), e)
                s = None
            if s:
                snaps[dev["id"]] = s
                _write_json(os.path.join(SNAPSHOT_DIR, dev["id"] + ".json"), s)   # newest snapshot also locally
    buf = io.BytesIO()
    files = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in CONFIG_FILES:
            p = os.path.join(CONFIGDIR, f)
            if os.path.exists(p):
                z.write(p, "config/" + f)
                files.append("config/" + f)
        if kind == "full":
            for rel in _data_files():
                z.write(os.path.join(DATADIR, *rel.split("/")), "data/" + rel)
                files.append("data/" + rel)
        manifest = {"format": FORMAT, "plugin": PLUGIN_ID, "kind": kind,
                    "created": dt.datetime.now().isoformat(timespec="seconds"),
                    "devices": [{"id": d.get("id"), "name": d.get("name"), "model": d.get("model"),
                                "firmware": d.get("firmware", "ng")} for d in cfg.get("devices") or []],
                    "ble": len(cfg.get("ble") or []),
                    "device_settings": sorted(snaps), "files": files}
        z.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    name = "shelly_backup_%s_%s.zip" % (kind, time.strftime("%Y%m%d_%H%M%S"))
    return name, buf.getvalue()


def inspect(path):
    """Validate a backup file and return its manifest."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise BackupError("Keine gültige Backup-Datei (%s)" % e)
    with z:
        names = z.namelist()
        if "manifest.json" not in names or "config/shelly.json" not in names:
            raise BackupError("Keine Backup-Datei dieses Plugins (manifest/shelly.json fehlt)")
        for n in names:
            if n.startswith("/") or ".." in n.split("/") or "\\" in n:
                raise BackupError("Ungültiger Pfad im Backup: %s" % n)
        try:
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            cfg = json.loads(z.read("config/shelly.json").decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise BackupError("Backup beschädigt: %s" % e)
        if manifest.get("plugin") != PLUGIN_ID or not isinstance(cfg, dict):
            raise BackupError("Backup gehört nicht zu diesem Plugin")
        if not isinstance(cfg.get("devices", []), list) or not isinstance(cfg.get("ble", []), list):
            raise BackupError("Backup enthält keine gültige Konfiguration")
        if int(manifest.get("format") or 0) > FORMAT:
            raise BackupError("Backup stammt aus einer neueren Plugin-Version – bitte zuerst das Plugin aktualisieren")
        manifest["entries"] = names
    return manifest


def restore(path, what="all"):
    """Restore a backup. what = all (settings + device snapshots) | config (settings only)."""
    manifest = inspect(path)
    restored = []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.startswith("config/"):
                f = n[len("config/"):]
                if f not in CONFIG_FILES:
                    continue
                target = os.path.join(CONFIGDIR, f)
            elif n.startswith("data/") and what == "all":
                rel = n[len("data/"):]
                if not any(re.fullmatch(p, rel) for p in DATA_PATTERNS):
                    continue
                target = os.path.join(DATADIR, *rel.split("/"))
            else:
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            tmp = target + ".restore.tmp"
            with open(tmp, "wb") as fh:
                fh.write(z.read(n))
            os.replace(tmp, target)
            restored.append(n)
    LOG.info("Backup wiederhergestellt (%s, %d Dateien, erstellt %s)", manifest.get("kind"), len(restored),
             manifest.get("created"))
    return {"restored": restored, "manifest": manifest}


def device_snapshot(dev_id):
    """Stored settings snapshot of a device (from the last full backup / restore)."""
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", dev_id or ""):
        return None
    return _read_json(os.path.join(SNAPSHOT_DIR, dev_id + ".json"), None)


# --------------------------------------------------------------------------
# local backups (download files, daily auto backup)
# --------------------------------------------------------------------------
def cleanup_downloads(max_age=3600):
    removed = 0
    try:
        names = os.listdir(BACKUP_DIR)
    except OSError:
        return 0
    for f in names:
        p = os.path.join(BACKUP_DIR, f)
        if (f.startswith("download_") or f.endswith(".tmp")) and time.time() - os.path.getmtime(p) > max_age:
            try:
                os.remove(p)
                removed += 1
            except OSError:
                pass
    return removed


def auto_backup():
    """Daily config backup; keeps the last KEEP_AUTO files. Called hourly by the daemon."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    cleanup_downloads()
    today = time.strftime("%Y%m%d")
    if any(f.startswith("auto_config_%s" % today) for f in os.listdir(BACKUP_DIR)):
        return None
    _name, data = create("config")
    path = os.path.join(BACKUP_DIR, "auto_config_%s.zip" % today)
    with open(path + ".tmp", "wb") as fh:
        fh.write(data)
    os.replace(path + ".tmp", path)
    autos = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("auto_config_") and f.endswith(".zip"))
    for old in autos[:-KEEP_AUTO]:
        try:
            os.remove(os.path.join(BACKUP_DIR, old))
        except OSError:
            pass
    LOG.info("Automatisches Einstellungs-Backup erstellt: %s", os.path.basename(path))
    return path


def auto_all(cfg, snapshot=None):
    """Hourly from the daemon: local daily backup + daily copy to the backup target (PC/NAS/USB)."""
    try:
        auto_backup()
    finally:
        auto_target(cfg, snapshot)


def list_backups():
    if not os.path.isdir(BACKUP_DIR):
        return []
    out = []
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if f.endswith(".zip") and not f.startswith("download_"):
            p = os.path.join(BACKUP_DIR, f)
            out.append({"name": f, "size": os.path.getsize(p), "ts": int(os.path.getmtime(p))})
    return out


def backup_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.zip", name or "") or name.startswith("download_"):
        raise BackupError("Ungültiger Backup-Name")
    p = os.path.join(BACKUP_DIR, name)
    if not os.path.exists(p):
        raise BackupError("Backup nicht gefunden")
    return p


def delete_backup(name):
    os.remove(backup_path(name))


# --------------------------------------------------------------------------
# backup target on a PC / NAS (LoxBerry network share), USB stick or any other folder
# --------------------------------------------------------------------------
def _mount_point(path):
    p = os.path.abspath(path)
    while not os.path.ismount(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def _is_external_location(path):
    p = os.path.abspath(path).replace("\\", "/") + "/"
    storage = os.path.abspath(STORAGE_DIR).replace("\\", "/") + "/"
    return p.startswith(storage) or p.startswith(EXTERNAL_ROOTS)


def validate_target(path):
    """Check a backup target folder. Returns (normalised path, info text); raises BackupError."""
    path = (path or "").strip()
    if not path:
        raise BackupError("Kein Pfad angegeben")
    if not os.path.isabs(path) or ".." in path.replace("\\", "/").split("/"):
        raise BackupError("Bitte einen absoluten Pfad ohne „..“ angeben, z. B. %s/smb/192.168.1.10/Backup" % STORAGE_DIR)
    path = os.path.normpath(path)
    if not os.path.isdir(path):
        raise BackupError("Ordner nicht gefunden: %s – Freigabe eingehängt bzw. Ordner vorhanden?" % path)
    mount = _mount_point(path)
    if _is_external_location(path) and mount in ("/", os.path.abspath(os.sep)):
        # an unmounted share / USB stick: the empty mount point lives on the SD card -> never write there
        raise BackupError("%s ist keine eingehängte Freigabe bzw. kein eingesteckter Datenträger (liegt auf der SD-Karte)" % path)
    for own in (DATADIR, CONFIGDIR):
        if os.path.abspath(path).startswith(os.path.abspath(own)):
            raise BackupError("Der Plugin-Ordner selbst ist kein sinnvolles Sicherungsziel")
    if not os.access(path, os.W_OK):
        raise BackupError("Keine Schreibrechte für %s (Benutzer loxberry)" % path)
    info = "Netzwerkfreigabe/Datenträger" if mount not in ("/", os.path.abspath(os.sep)) else "lokaler Ordner"
    return path, "%s, eingehängt unter %s" % (info, mount)


def test_target(path):
    """Validate and really write + delete a small file (catches read-only shares)."""
    path, info = validate_target(path)
    probe = os.path.join(path, ".shelly_test_%d" % os.getpid())
    try:
        with open(probe, "wb") as f:
            f.write(b"LoxBerry Shelly Plugin - Schreibtest")
        os.remove(probe)
    except OSError as e:
        raise BackupError("Schreiben nach %s fehlgeschlagen: %s" % (path, e))
    free = None
    try:
        st = os.statvfs(path)
        free = st.f_bavail * st.f_frsize
    except (AttributeError, OSError):
        pass
    return {"path": path, "info": info, "free": free}


def _target_files(path):
    out = []
    try:
        names = os.listdir(path)
    except OSError:
        return out
    for f in names:
        if re.fullmatch(TARGET_NAME_RE, f):
            p = os.path.join(path, f)
            try:
                out.append({"name": f, "size": os.path.getsize(p), "ts": int(os.path.getmtime(p))})
            except OSError:
                pass
    return sorted(out, key=lambda x: x["name"][-19:], reverse=True)      # newest first (timestamp in the name)


def copy_to_target(cfg, kind=None, snapshot=None):
    path, _info = validate_target(cfg.get("backup_target"))
    kind = kind or cfg.get("backup_target_kind") or "config"
    name, data = create(kind, snapshot)
    final = os.path.join(path, name)
    tmp = final + ".part"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise BackupError("Schreiben nach %s fehlgeschlagen: %s" % (path, e))
    keep = max(1, min(365, int(cfg.get("backup_target_keep") or 30)))
    for old in _target_files(path)[keep:]:
        try:
            os.remove(os.path.join(path, old["name"]))
        except OSError:
            pass
    return name


def _target_status():
    return _read_json(TARGET_STATUS_FILE, {}) or {}


def _set_target_status(ok, path, file=None, error=None):
    st = _target_status()
    st.update({"ts": int(time.time()), "ok": ok, "path": path, "error": error})
    if ok:
        st.update({"last_ok": int(time.time()), "last_file": file, "error": None})
    _write_json(TARGET_STATUS_FILE, st)


def target_now(cfg, kind=None, snapshot=None):
    path = cfg.get("backup_target") or ""
    try:
        name = copy_to_target(cfg, kind, snapshot)
    except BackupError as e:
        _set_target_status(False, path, error=str(e))
        raise
    _set_target_status(True, path, file=name)
    LOG.info("Backup auf Sicherungsziel geschrieben: %s", os.path.join(path, name))
    return name


def auto_target(cfg, snapshot=None):
    """Daily copy to the target (checked hourly: retried until it worked once that day)."""
    path = (cfg.get("backup_target") or "").strip()
    if not path:
        return None
    st = _target_status()
    if st.get("path") == path and st.get("last_ok") and \
            time.strftime("%Y%m%d", time.localtime(st["last_ok"])) == time.strftime("%Y%m%d"):
        return None
    try:
        return target_now(cfg, None, snapshot)
    except BackupError as e:
        LOG.warning("Backup auf Sicherungsziel: %s (neuer Versuch in 1 h)", e)
        return None


def target_info(cfg):
    path = (cfg.get("backup_target") or "").strip()
    info = {"path": path, "kind": cfg.get("backup_target_kind") or "config",
            "keep": int(cfg.get("backup_target_keep") or 30), "status": _target_status(), "files": [], "error": None}
    if path:
        try:
            p, info["info"] = validate_target(path)
            info["files"] = _target_files(p)
        except BackupError as e:
            info["error"] = str(e)
    return info


def target_backup_path(cfg, name):
    if not re.fullmatch(TARGET_NAME_RE, name or ""):
        raise BackupError("Ungültiger Backup-Name")
    path, _info = validate_target(cfg.get("backup_target"))
    p = os.path.join(path, name)
    if not os.path.exists(p):
        raise BackupError("Backup nicht gefunden")
    return p


def _safe_listdir(p):
    try:
        return [d for d in os.listdir(p) if not d.startswith(".")]
    except OSError:
        return []


def list_storages():
    """Folders that can serve as backup target: LoxBerry network shares (PC/NAS), USB sticks, /media, /mnt."""
    out = []

    def add(p, label):
        if os.path.isdir(p):
            out.append({"path": p, "label": label, "writable": os.access(p, os.W_OK),
                        "mounted": _mount_point(p) not in ("/", os.path.abspath(os.sep))})

    smb = os.path.join(STORAGE_DIR, "smb")
    for server in sorted(_safe_listdir(smb)):
        for share in sorted(_safe_listdir(os.path.join(smb, server))):
            add(os.path.join(smb, server, share), "Netzwerkfreigabe %s / %s" % (server, share))
    usb = os.path.join(STORAGE_DIR, "usb")
    for dev in sorted(_safe_listdir(usb)):
        add(os.path.join(usb, dev), "USB-Datenträger %s" % dev)
    for root in ("/media", "/mnt"):
        for d in sorted(_safe_listdir(root)):
            p = os.path.join(root, d)
            if root == "/media" and not os.path.ismount(p):          # /media/<user>/<label>
                for sub in sorted(_safe_listdir(p)):
                    add(os.path.join(p, sub), "Datenträger %s" % sub)
            else:
                add(p, "Datenträger %s" % p)
    return out
