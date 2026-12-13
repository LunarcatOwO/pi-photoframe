#!/usr/bin/env python3
"""PhotoFrame server: slideshow, uploads, settings, WiFi and screen control.

Runs on Raspberry Pi OS (Bookworm / Trixie) with NetworkManager.
Serves:
  /          phone/laptop upload page
  /frame     the fullscreen slideshow (shown by the kiosk browser)
  /settings  touch friendly settings (works on the Pi screen and remotely)
"""
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime

from flask import Flask, abort, jsonify, redirect, request, send_file, send_from_directory
from PIL import Image, ImageOps

try:  # optional HEIC support if pillow-heif happens to be installed
    from pillow_heif import register_heif_opener  # type: ignore
    register_heif_opener()
except Exception:
    pass

try:
    import qrcode
    import qrcode.image.svg
except Exception:  # QR codes are a nice-to-have
    qrcode = None

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
DATA_DIR = os.environ.get("PHOTOFRAME_DATA", "/var/lib/photoframe")
ORIG_DIR = os.path.join(DATA_DIR, "originals")
DISP_DIR = os.path.join(DATA_DIR, "display")
THUMB_DIR = os.path.join(DATA_DIR, "thumbs")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
HIDDEN_FILE = os.path.join(DATA_DIR, "hidden.json")  # photos left out of the slideshow
PORT = int(os.environ.get("PHOTOFRAME_PORT", "80"))
HOTSPOT_CON = "PhotoFrame-Hotspot"
HOTSPOT_IP = "10.42.0.1"  # NetworkManager "shared" default
DISPLAY_MAX = 2560
THUMB_MAX = 400
ALLOWED_EXT = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif"}

for d in (ORIG_DIR, DISP_DIR, THUMB_DIR):
    os.makedirs(d, exist_ok=True)

DEFAULTS = {
    "device_name": "Our Photo Frame",
    "message": "",              # a personal note shown on the welcome screen and upload page
    "interval": 15,             # seconds per photo
    "transition": "fade",       # fade | slide | zoom | kenburns | none
    "transition_ms": 1200,
    "order": "shuffle",         # shuffle | newest | oldest
    "fit": "contain",           # contain | cover
    "blur_bg": True,            # blurred fill behind letterboxed photos
    "show_clock": False,
    "brightness": 100,          # percent, needs a backlight-capable display
    "sleep_enabled": False,
    "sleep_start": "22:30",
    "sleep_end": "07:00",
    "wake_minutes": 10,         # how long a tap wakes the screen during sleep
    "rotation": 0,              # 0 | 90 | 180 | 270 (applied on the Pi screen only)
    "hotspot_ssid": "PhotoFrame-Setup",
    "hotspot_password": "",     # empty = open network (setup page pops up by itself)
    "upload_pin": "",           # optional PIN for uploads/changes from other devices
}

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024  # 1 GB per request

lock = threading.RLock()
changed = threading.Condition(lock)  # notified when photos or settings change
_boot = int(time.time()) % 100000 * 1000  # so versions don't repeat after a restart
state = {
    "settings_version": _boot,
    "photos_version": _boot,
    "net_mode": "unknown",       # connected | hotspot | connecting | offline | unknown
    "connect_result": None,      # {ssid, ok, message, time}
    "wake_until": 0.0,
    "sleeping": False,
    "scan_cache": [],
}


# --------------------------------------------------------------------------- utils
def sh(args, timeout=30):
    """Run a command, return (returncode, stdout, stderr). Never raises."""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{args[0]} not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def has_nmcli():
    return shutil.which("nmcli") is not None


def split_terse(line):
    """Split an `nmcli -t` line, honouring backslash escapes."""
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur += ch
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE) as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except Exception:
        pass
    return s


def save_settings(s):
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)


settings = load_settings()


def is_local():
    return request.remote_addr in ("127.0.0.1", "::1")


def pin_ok():
    pin = settings.get("upload_pin") or ""
    if not pin or is_local():
        return True
    return (request.headers.get("X-PIN") or request.args.get("pin") or "") == pin


def require_pin():
    if not pin_ok():
        abort(401)


# --------------------------------------------------------------------------- photos
def load_hidden():
    try:
        with open(HIDDEN_FILE) as f:
            return set(json.load(f))
    except Exception:
        return set()


def save_hidden(h):
    tmp = HIDDEN_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(sorted(h), f)
    os.replace(tmp, HIDDEN_FILE)


def list_photos():
    hidden = load_hidden()
    items = []
    for name in os.listdir(DISP_DIR):
        if name.endswith(".jpg"):
            p = os.path.join(DISP_DIR, name)
            try:
                items.append((os.path.getmtime(p), name[:-4]))
            except OSError:
                pass
    items.sort()
    return [{"id": pid, "added": int(t), "hidden": pid in hidden} for t, pid in items]


def process_upload(fs):
    raw = fs.read()
    if not raw:
        raise ValueError("empty file")
    ext = (fs.filename or "").rsplit(".", 1)[-1].lower() if "." in (fs.filename or "") else "jpg"
    if ext not in ALLOWED_EXT:
        ext = "jpg"
    pid = hashlib.sha1(raw).hexdigest()[:16]
    disp = os.path.join(DISP_DIR, pid + ".jpg")
    if os.path.exists(disp):
        return pid, True
    img = Image.open(io.BytesIO(raw))
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, (0, 0, 0))
        img = img.convert("RGBA")
        bg.paste(img, mask=img.split()[-1])
        img = bg
    img = img.convert("RGB")
    full = img.copy()
    full.thumbnail((DISPLAY_MAX, DISPLAY_MAX), Image.LANCZOS)
    full.save(disp + ".tmp", "JPEG", quality=88, optimize=True)
    thumb = img.copy()
    thumb.thumbnail((THUMB_MAX, THUMB_MAX), Image.LANCZOS)
    thumb.save(os.path.join(THUMB_DIR, pid + ".jpg"), "JPEG", quality=80)
    with open(os.path.join(ORIG_DIR, f"{pid}.{ext}"), "wb") as f:
        f.write(raw)
    os.replace(disp + ".tmp", disp)
    return pid, False


def delete_photo(pid):
    if not re.fullmatch(r"[0-9a-f]{16}", pid):
        return False
    found = False
    for d in (DISP_DIR, THUMB_DIR):
        p = os.path.join(d, pid + ".jpg")
        if os.path.exists(p):
            os.remove(p)
            found = True
    for name in os.listdir(ORIG_DIR):
        if name.startswith(pid + "."):
            os.remove(os.path.join(ORIG_DIR, name))
    return found


def bump(key):
    with changed:
        state[key] += 1
        changed.notify_all()


# --------------------------------------------------------------------------- network
def wifi_device():
    rc, out, _ = sh(["nmcli", "-t", "-f", "DEVICE,TYPE", "dev"])
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) >= 2 and f[1] == "wifi":
            return f[0]
    return None


def devices():
    rc, out, _ = sh(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"])
    res = []
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) >= 4:
            res.append({"device": f[0], "type": f[1], "state": f[2], "connection": f[3]})
    return res


def hotspot_active():
    return any(d["connection"] == HOTSPOT_CON and d["state"].startswith("connected") for d in devices())


def uplink():
    """Return the device dict providing a real network connection, or None."""
    for d in devices():
        if d["type"] in ("wifi", "ethernet") and d["state"].startswith("connected") and d["connection"] != HOTSPOT_CON:
            return d
    return None


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        pass
    rc, out, _ = sh(["hostname", "-I"])
    parts = out.split()
    return parts[0] if parts else "127.0.0.1"


def current_ssid():
    rc, out, _ = sh(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"])
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) >= 2 and f[0] == "yes":
            return f[1]
    return ""


def scan_wifi(rescan=True):
    if rescan and not hotspot_active():
        sh(["nmcli", "dev", "wifi", "rescan"], timeout=15)
        time.sleep(2)
    rc, out, _ = sh(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list"], timeout=20)
    nets = {}
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) < 4 or not f[1]:
            continue
        ssid = f[1]
        sig = int(f[2] or 0)
        if ssid == settings["hotspot_ssid"]:
            continue
        cur = nets.get(ssid)
        if not cur or sig > cur["signal"]:
            nets[ssid] = {"ssid": ssid, "signal": sig, "secure": f[3] not in ("", "--"),
                          "active": f[0].strip() == "*"}
    res = sorted(nets.values(), key=lambda n: (-n["active"], -n["signal"]))
    if res:
        state["scan_cache"] = res
    return res if res else state["scan_cache"]


def saved_profiles():
    """Saved WiFi connections as [{name, uuid, ssid, active}] (not the setup hotspot).

    The connection name can differ from the network name, e.g. "preconfigured"
    when WiFi was set up in Raspberry Pi Imager, so the SSID is read separately."""
    rc, out, _ = sh(["nmcli", "-t", "-f", "NAME,UUID,TYPE,ACTIVE", "con", "show"])
    res = []
    for line in out.splitlines():
        f = split_terse(line)
        if len(f) >= 4 and f[2] in ("802-11-wireless", "wifi") and f[0] != HOTSPOT_CON:
            _, ssid, _ = sh(["nmcli", "-g", "802-11-wireless.ssid", "con", "show", "uuid", f[1]])
            ssid = ssid.strip().replace("\\:", ":") or f[0]
            res.append({"name": f[0], "uuid": f[1], "ssid": ssid, "active": f[3] == "yes"})
    return res


def saved_wifi():
    return [p["ssid"] for p in saved_profiles()]


def profile_for(ssid):
    return next((p for p in saved_profiles() if p["ssid"] == ssid), None)


def ensure_hotspot_profile():
    wdev = wifi_device()
    if not wdev:
        return False
    sh(["nmcli", "con", "delete", HOTSPOT_CON])
    ssid = settings["hotspot_ssid"] or "PhotoFrame-Setup"
    pw = settings["hotspot_password"] or ""
    args = ["nmcli", "con", "add", "type", "wifi", "ifname", wdev, "con-name", HOTSPOT_CON,
            "autoconnect", "no", "ssid", ssid,
            "802-11-wireless.mode", "ap", "802-11-wireless.band", "bg",
            "ipv4.method", "shared", "ipv4.addresses", HOTSPOT_IP + "/24", "ipv6.method", "disabled"]
    if len(pw) >= 8:
        args += ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", pw,
                 "wifi-sec.proto", "rsn", "wifi-sec.pairwise", "ccmp", "wifi-sec.group", "ccmp",
                 "wifi-sec.pmf", "disable"]
    rc, out, err = sh(args)
    return rc == 0


def start_hotspot():
    # take a scan first: most Pi WiFi chips can't scan while acting as an access point
    try:
        scan_wifi(rescan=True)
    except Exception:
        pass
    if not ensure_hotspot_profile():
        return False
    rc, out, err = sh(["nmcli", "--wait", "20", "con", "up", HOTSPOT_CON], timeout=30)
    with lock:
        state["net_mode"] = "hotspot" if rc == 0 else "offline"
        state["hotspot_since"] = time.time()
    return rc == 0


def stop_hotspot():
    sh(["nmcli", "con", "down", HOTSPOT_CON], timeout=20)


def hotspot_has_clients():
    wdev = wifi_device() or "wlan0"
    rc, out, _ = sh(["iw", "dev", wdev, "station", "dump"])
    if rc == 0:
        return "Station" in out
    return True  # can't tell: be conservative and keep the hotspot up


def wait_for_uplink(seconds):
    end = time.time() + seconds
    while time.time() < end:
        if uplink():
            return True
        time.sleep(2)
    return False


def try_known_networks():
    """Drop the hotspot and give saved networks a chance to reconnect."""
    if not saved_wifi():
        return False
    with lock:
        state["net_mode"] = "connecting"
    stop_hotspot()
    sh(["nmcli", "dev", "wifi", "rescan"], timeout=15)
    if wait_for_uplink(45):
        with lock:
            state["net_mode"] = "connected"
        return True
    start_hotspot()
    return False


def do_connect(ssid, password, hidden):
    with lock:
        state["net_mode"] = "connecting"
        state["connect_result"] = {"ssid": ssid, "ok": None, "message": "Connecting…", "time": time.time()}
    prof = profile_for(ssid)
    was_saved = prof is not None
    if hotspot_active():
        stop_hotspot()
        time.sleep(2)
    sh(["nmcli", "dev", "wifi", "rescan"], timeout=15)
    time.sleep(3)
    wdev = wifi_device() or "wlan0"
    if was_saved and not password:
        args = ["nmcli", "--wait", "40", "con", "up", "uuid", prof["uuid"]]
    else:
        if was_saved:
            sh(["nmcli", "con", "delete", "uuid", prof["uuid"]])
        args = ["nmcli", "--wait", "40", "dev", "wifi", "connect", ssid, "ifname", wdev]
        if password:
            args += ["password", password]
        if hidden:
            args += ["hidden", "yes"]
    rc, out, err = sh(args, timeout=60)
    ok = rc == 0 and wait_for_uplink(15)
    msg = "Connected" if ok else (err.strip() or out.strip() or "Could not connect").replace("Error: ", "")
    if not ok and not was_saved:
        sh(["nmcli", "con", "delete", "id", ssid])
    with lock:
        state["connect_result"] = {"ssid": ssid, "ok": ok, "message": msg, "time": time.time()}
        state["net_mode"] = "connected" if ok else "offline"
    if not ok and not uplink():
        start_hotspot()


def network_watchdog():
    """Start a setup hotspot when there's no network; retry saved networks now and then."""
    if not has_nmcli():
        state["net_mode"] = "connected"
        return
    boot = time.time()
    last_ok = time.time()
    while True:
        try:
            busy = state["net_mode"] == "connecting"
            if not busy:
                if hotspot_active():
                    with lock:
                        state["net_mode"] = "hotspot"
                        since = state.setdefault("hotspot_since", time.time())
                    # every 5 minutes with nobody connected, try saved networks again
                    # (handles a router that boots slower than the Pi after a power cut)
                    if time.time() - since > 300 and not hotspot_has_clients():
                        if not try_known_networks():
                            state["hotspot_since"] = time.time()
                elif uplink():
                    last_ok = time.time()
                    state["net_mode"] = "connected"
                else:
                    state["net_mode"] = "offline"
                    grace = 60 if time.time() - boot < 120 else 45
                    if time.time() - last_ok > grace and wifi_device():
                        start_hotspot()
        except Exception as e:  # keep the watchdog alive no matter what
            print("watchdog error:", e, flush=True)
        time.sleep(10)


def network_info():
    mode = state["net_mode"]
    hs = mode == "hotspot"
    ip = HOTSPOT_IP if hs else local_ip()
    host = ip if PORT == 80 else f"{ip}:{PORT}"
    info = {
        "mode": mode,
        "ip": ip,
        "url": f"http://{host}/",
        "hostname_url": f"http://{socket.gethostname()}.local/" if PORT == 80 else f"http://{socket.gethostname()}.local:{PORT}/",
        "ssid": "" if hs else (current_ssid() if has_nmcli() else ""),
        "hotspot_ssid": settings["hotspot_ssid"],
        "hotspot_password": settings["hotspot_password"] if len(settings["hotspot_password"] or "") >= 8 else "",
        "connect_result": state["connect_result"],
    }
    up = uplink() if has_nmcli() else None
    info["via"] = up["type"] if up else ""
    return info


# --------------------------------------------------------------------------- screen
def backlight_dir():
    base = "/sys/class/backlight"
    try:
        for name in sorted(os.listdir(base)):
            p = os.path.join(base, name)
            if os.path.exists(os.path.join(p, "brightness")):
                return p
    except OSError:
        pass
    return None


def write_sys(path, value):
    try:
        with open(path, "w") as f:
            f.write(str(value))
        return True
    except OSError:
        return False


def apply_backlight(on):
    bl = backlight_dir()
    if not bl:
        # No backlight control (typical for HDMI touchscreens): the slideshow page
        # shows a pure black screen while sleeping instead.
        return
    try:
        mx = int(open(os.path.join(bl, "max_brightness")).read().strip())
    except Exception:
        mx = 255
    if on:
        write_sys(os.path.join(bl, "bl_power"), 0)
        val = max(1, round(mx * int(settings["brightness"]) / 100))
        write_sys(os.path.join(bl, "brightness"), val)
    else:
        if not write_sys(os.path.join(bl, "bl_power"), 4):
            write_sys(os.path.join(bl, "brightness"), 0)


def in_sleep_window(now=None):
    if not settings["sleep_enabled"]:
        return False
    now = now or datetime.now()
    try:
        sh_, sm = map(int, settings["sleep_start"].split(":"))
        eh, em = map(int, settings["sleep_end"].split(":"))
    except Exception:
        return False
    cur = now.hour * 60 + now.minute
    start, end = sh_ * 60 + sm, eh * 60 + em
    if start == end:
        return False
    return start <= cur < end if start < end else (cur >= start or cur < end)


def screen_loop():
    last = None
    while True:
        try:
            sleeping = in_sleep_window() and time.time() > state["wake_until"]
            state["sleeping"] = sleeping
            if sleeping != last:
                apply_backlight(not sleeping)
                last = sleeping
        except Exception as e:
            print("screen error:", e, flush=True)
        time.sleep(5)


# --------------------------------------------------------------------------- routes: pages
@app.before_request
def captive_portal():
    """While in hotspot mode, send every foreign host / probe URL to the setup page."""
    if state["net_mode"] != "hotspot" or is_local():
        return None
    host = (request.host or "").split(":")[0]
    if request.path.startswith(("/static/", "/api/")) and host in (HOTSPOT_IP, socket.gethostname() + ".local"):
        return None
    if request.path == "/setup" and host == HOTSPOT_IP:
        return None
    # Any other page or connectivity check (Apple, Android, Windows...) gets a
    # redirect, which is what makes phones pop up "Sign in to network".
    return redirect(f"http://{HOTSPOT_IP}/setup", code=302)


@app.route("/")
def page_upload():
    return send_from_directory(STATIC_DIR, "upload.html")


@app.route("/setup")
def page_setup():
    return send_from_directory(STATIC_DIR, "setup.html")


@app.route("/frame")
def page_frame():
    return send_from_directory(STATIC_DIR, "frame.html")


@app.route("/settings")
def page_settings():
    return send_from_directory(STATIC_DIR, "settings.html")


@app.route("/static/<path:name>")
def static_files(name):
    resp = send_from_directory(STATIC_DIR, name)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/photo/<pid>.jpg")
def photo_file(pid):
    if not re.fullmatch(r"[0-9a-f]{16}", pid):
        abort(404)
    resp = send_from_directory(DISP_DIR, pid + ".jpg")
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


@app.route("/thumb/<pid>.jpg")
def thumb_file(pid):
    if not re.fullmatch(r"[0-9a-f]{16}", pid):
        abort(404)
    resp = send_from_directory(THUMB_DIR, pid + ".jpg")
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


# --------------------------------------------------------------------------- routes: API
@app.route("/api/state")
def api_state():
    s = dict(settings)
    s["upload_pin"] = bool(s["upload_pin"])  # never leak the PIN itself
    if not is_local():
        s["hotspot_password"] = ""
    return jsonify({
        "settings": s,
        "settings_version": state["settings_version"],
        "photos_version": state["photos_version"],
        "photo_count": len(os.listdir(DISP_DIR)),
        "sleeping": state["sleeping"],
        "network": network_info(),
        "local": is_local(),
        "pin_required": bool(settings["upload_pin"]) and not is_local(),
        "pin_ok": pin_ok(),
        "backlight": backlight_dir() is not None,
        "time": datetime.now().strftime("%H:%M"),
    })


@app.route("/api/changes")
def api_changes():
    """Long poll: answers as soon as photos or settings differ from the versions the
    page already has (or after `wait` seconds), so pages update live without
    hammering the Pi."""
    p = request.args.get("photos", type=int)
    s = request.args.get("settings", type=int)
    wait = min(max(request.args.get("wait", 25, type=float), 0), 30)
    with changed:
        changed.wait_for(lambda: state["photos_version"] != p or state["settings_version"] != s, timeout=wait)
        out = {"photos": state["photos_version"], "settings": state["settings_version"]}
    return jsonify(out)


@app.route("/api/photos")
def api_photos():
    return jsonify({"photos": list_photos(), "version": state["photos_version"]})


@app.route("/api/upload", methods=["POST"])
def api_upload():
    require_pin()
    files = request.files.getlist("files") or request.files.getlist("file")
    added, dupes, errors = [], 0, []
    for fs in files:
        try:
            pid, dupe = process_upload(fs)
            if dupe:
                dupes += 1
            else:
                added.append(pid)
        except Exception as e:
            errors.append(f"{fs.filename}: {e}")
    if added:
        bump("photos_version")
    return jsonify({"added": added, "duplicates": dupes, "errors": errors})


@app.route("/api/photos/delete", methods=["POST"])
def api_delete():
    require_pin()
    ids = (request.get_json(silent=True) or {}).get("ids", [])
    n = sum(1 for pid in ids if delete_photo(str(pid)))
    with lock:
        h = load_hidden()
        if h & set(map(str, ids)):
            save_hidden(h - set(map(str, ids)))
    if n:
        bump("photos_version")
    return jsonify({"deleted": n})


@app.route("/api/photos/visibility", methods=["POST"])
def api_visibility():
    """Show or hide photos in the slideshow without deleting them."""
    require_pin()
    data = request.get_json(silent=True) or {}
    ids = {str(i) for i in data.get("ids", []) if re.fullmatch(r"[0-9a-f]{16}", str(i))}
    with lock:
        h = load_hidden()
        h = (h | ids) if data.get("hidden") else (h - ids)
        save_hidden(h)
    bump("photos_version")
    return jsonify({"ok": True, "hidden": len(h)})


@app.route("/api/settings", methods=["POST"])
def api_settings():
    require_pin()
    data = request.get_json(silent=True) or {}
    global settings
    with lock:
        new = dict(settings)
        for k, v in data.items():
            if k not in DEFAULTS:
                continue
            d = DEFAULTS[k]
            if isinstance(d, bool):
                v = bool(v)
            elif isinstance(d, int):
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    continue
            else:
                v = str(v)[:140]
            new[k] = v
        new["interval"] = min(max(new["interval"], 3), 86400)
        new["brightness"] = min(max(new["brightness"], 5), 100)
        new["rotation"] = new["rotation"] if new["rotation"] in (0, 90, 180, 270) else 0
        hotspot_changed = (new["hotspot_ssid"] != settings["hotspot_ssid"] or
                           new["hotspot_password"] != settings["hotspot_password"])
        settings = new
        save_settings(settings)
        state["settings_version"] += 1
        changed.notify_all()
    if "brightness" in data and not state["sleeping"]:
        apply_backlight(True)
    if any(k.startswith("sleep") for k in data):
        state["wake_until"] = 0
    if hotspot_changed and hotspot_active():
        threading.Thread(target=start_hotspot, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/wake", methods=["POST"])
def api_wake():
    state["wake_until"] = time.time() + 60 * int(settings["wake_minutes"])
    state["sleeping"] = False
    apply_backlight(True)
    return jsonify({"ok": True})


@app.route("/api/sleep", methods=["POST"])
def api_sleep_now():
    """Turn the screen off now (until the next tap)."""
    state["sleeping"] = True
    apply_backlight(False)
    return jsonify({"ok": True})


@app.route("/api/wifi/scan")
def api_wifi_scan():
    if not has_nmcli():
        return jsonify({"networks": [], "saved": [], "error": "NetworkManager not available"})
    return jsonify({"networks": scan_wifi(rescan=request.args.get("rescan", "1") == "1"),
                    "saved": saved_wifi(), "profiles": saved_profiles(), "hotspot": hotspot_active()})


@app.route("/api/wifi/connect", methods=["POST"])
def api_wifi_connect():
    require_pin()
    data = request.get_json(silent=True) or {}
    ssid = (data.get("ssid") or "").strip()
    if not ssid:
        return jsonify({"ok": False, "message": "Pick a network"}), 400
    threading.Thread(target=do_connect, args=(ssid, data.get("password") or "", bool(data.get("hidden"))),
                     daemon=True).start()
    return jsonify({"ok": True, "message": "Connecting"})


@app.route("/api/wifi/forget", methods=["POST"])
def api_wifi_forget():
    """Forget a saved WiFi network. Accepts {uuid} (preferred) or {name}."""
    require_pin()
    data = request.get_json(silent=True) or {}
    uuid, name = str(data.get("uuid") or ""), str(data.get("name") or "")
    prof = next((p for p in saved_profiles() if (uuid and p["uuid"] == uuid) or (not uuid and name in (p["name"], p["ssid"]))), None)
    if not prof:
        return jsonify({"ok": False, "message": "That network isn't saved"}), 400
    rc, _, err = sh(["nmcli", "con", "delete", "uuid", prof["uuid"]])
    if rc == 0 and prof["active"]:
        # We just dropped the network we were on: try the other saved ones,
        # or bring up the setup hotspot so the frame can be set up again.
        def recover():
            time.sleep(2)
            if not uplink():
                if saved_profiles():
                    try_known_networks()
                else:
                    start_hotspot()
        threading.Thread(target=recover, daemon=True).start()
    return jsonify({"ok": rc == 0, "was_active": prof["active"], "message": err.strip().replace("Error: ", "")})


@app.route("/api/wifi/hotspot", methods=["POST"])
def api_wifi_hotspot():
    require_pin()
    on = (request.get_json(silent=True) or {}).get("on", True)
    if on:
        threading.Thread(target=start_hotspot, daemon=True).start()
    else:
        threading.Thread(target=try_known_networks, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/qr")
def api_qr():
    data = request.args.get("data", "")[:512]
    if not qrcode:
        abort(404)
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, border=2)
    buf = io.BytesIO()
    img.save(buf)
    resp = send_file(io.BytesIO(buf.getvalue()), mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@app.route("/api/system/<action>", methods=["POST"])
def api_system(action):
    require_pin()
    cmds = {"reboot": ["sudo", "-n", "/usr/bin/systemctl", "reboot"],
            "shutdown": ["sudo", "-n", "/usr/bin/systemctl", "poweroff"],
            "restart-display": ["sudo", "-n", "/usr/bin/systemctl", "restart", "photoframe-kiosk.service"],
            "exit-frame": ["sudo", "-n", "/opt/photoframe/scripts/frame-mode.sh", "stop"],
            "start-frame": ["sudo", "-n", "/opt/photoframe/scripts/frame-mode.sh", "start"]}
    if action not in cmds:
        abort(404)
    threading.Timer(1.0, lambda: sh(cmds[action])).start()
    return jsonify({"ok": True})


_cpu_prev = {"total": 0, "idle": 0}
_size_cache = {"t": 0.0, "bytes": 0}


def read_first(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return ""


def cpu_percent(retry=True):
    """CPU use since the last call, from /proc/stat (0-100), or None."""
    try:
        with open("/proc/stat") as f:
            vals = [int(v) for v in f.readline().split()[1:]]
    except Exception:
        return None
    idle, total = vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals[:8])
    with lock:
        dt, di = total - _cpu_prev["total"], idle - _cpu_prev["idle"]
        first = _cpu_prev["total"] == 0
        _cpu_prev.update(total=total, idle=idle)
    if first or dt <= 0:
        if not retry:
            return None
        time.sleep(0.25)  # first call: take a short second sample
        return cpu_percent(False)
    return round(100 * (dt - di) / dt, 1)


def mem_info():
    m = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                m[k] = int(v.split()[0]) * 1024
    except Exception:
        return None
    total = m.get("MemTotal", 0)
    avail = m.get("MemAvailable", m.get("MemFree", 0))
    return {"total": total, "used": max(total - avail, 0)} if total else None


def photos_bytes():
    """Space used by photos (cached for a minute, walking the folders is slow on SD cards)."""
    if time.time() - _size_cache["t"] < 60:
        return _size_cache["bytes"]
    n = 0
    for d in (ORIG_DIR, DISP_DIR, THUMB_DIR):
        try:
            with os.scandir(d) as it:
                n += sum(e.stat().st_size for e in it if e.is_file())
        except OSError:
            pass
    _size_cache.update(t=time.time(), bytes=n)
    return n


def power_status():
    """Raspberry Pi power/heat warnings from `vcgencmd get_throttled`, or None off a Pi."""
    if not shutil.which("vcgencmd"):
        return None
    rc, out, _ = sh(["vcgencmd", "get_throttled"], timeout=3)
    try:
        bits = int(out.strip().split("=")[1], 16)
    except Exception:
        return None
    return {"low_power_now": bool(bits & 0x1), "slowed_now": bool(bits & 0x6), "hot_now": bool(bits & 0x8),
            "low_power_before": bool(bits & 0x10000), "slowed_before": bool(bits & 0x60000),
            "input_volts": input_volts()}


def input_volts():
    """The 5V supply voltage the Pi is actually getting, in volts, or None.

    Only a Pi 5 can measure this (its power chip reads EXT5V_V). A Pi 4 and older
    have no way to measure the input, only the under-voltage alarm in get_throttled,
    so this returns None there. vcgencmd measure_volts is the CPU core voltage, not
    the supply, so it isn't used here.
    """
    if _volts_supported is False:
        return None
    rc, out, _ = sh(["vcgencmd", "pmic_read_adc", "EXT5V_V"], timeout=3)
    m = re.search(r"EXT5V_V\s*volt\(\d+\)\s*=\s*([0-9.]+)", out)
    try:
        v = float(m.group(1)) if m else None
    except ValueError:
        return None
    if rc == 124:  # timed out, try again next time
        return None
    _set_volts_supported(m is not None)
    return round(v, 2) if v and 3.0 < v < 6.5 else None


_volts_supported = None  # None = not tried yet; False = this Pi can't read it, stop asking


def _set_volts_supported(ok):
    global _volts_supported
    if _volts_supported is None or ok:
        _volts_supported = ok


def wifi_signal():
    """WiFi link quality in percent from /proc/net/wireless, or None."""
    try:
        with open("/proc/net/wireless") as f:
            for line in f.readlines()[2:]:
                parts = line.split()
                if len(parts) > 2:
                    return min(100, round(float(parts[2].rstrip(".")) * 100 / 70))
    except Exception:
        pass
    return None


@app.route("/api/frame-mode")
def api_frame_mode():
    """Is the slideshow running on the Pi's own screen?"""
    rc, out, _ = sh(["systemctl", "is-active", "photoframe-kiosk.service"], timeout=5)
    st = out.strip()
    return jsonify({"active": st in ("active", "activating"), "known": rc != 127 and st != ""})


@app.route("/api/system/info")
def api_system_info():
    du = shutil.disk_usage(DATA_DIR)
    temp_c = None
    t = read_first("/sys/class/thermal/thermal_zone0/temp")
    if t.lstrip("-").isdigit():
        temp_c = round(int(t) / 1000, 1)
    secs = None
    try:
        secs = int(float(read_first("/proc/uptime").split()[0]))
    except Exception:
        pass
    up = f"{secs // 86400}d {secs % 86400 // 3600}h {secs % 3600 // 60}m" if secs is not None else ""
    freq = read_first("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = None
    photo_ids = os.listdir(DISP_DIR)
    net = network_info()
    return jsonify({
        # older fields, kept for compatibility
        "disk_free_gb": round(du.free / 1e9, 1), "disk_total_gb": round(du.total / 1e9, 1),
        "temperature": f"{temp_c:.1f} °C" if temp_c is not None else "", "uptime": up,
        "hostname": socket.gethostname(), "photos": len(photo_ids),
        # live status
        "temp_c": temp_c,
        "cpu_percent": cpu_percent(),
        "cpu_count": os.cpu_count() or 1,
        "cpu_mhz": int(freq) // 1000 if freq.isdigit() else None,
        "load": load,
        "memory": mem_info(),
        "disk": {"total": du.total, "used": du.total - du.free, "free": du.free, "photos": photos_bytes()},
        "uptime_s": secs,
        "power": power_status(),
        "photos_hidden": len(load_hidden() & {p[:-4] for p in photo_ids}),
        "model": read_first("/proc/device-tree/model").rstrip("\x00") or "",
        "network": {"mode": net["mode"], "ip": net["ip"], "ssid": net["ssid"], "via": net["via"],
                    "signal": wifi_signal() if net["via"] == "wifi" else None},
    })


# --------------------------------------------------------------------------- updates
REPO_DIR = os.environ.get("PHOTOFRAME_REPO", "/opt/photoframe/src")
UPDATE_LOG = os.path.join(DATA_DIR, "update.log")
UPDATE_RESULT = os.path.join(DATA_DIR, "update-result.json")


def git(*args, timeout=20):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        p = subprocess.run(["git", "-c", "safe.directory=*", "-C", REPO_DIR, *args],
                           capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def branch_name():
    try:
        with open("/etc/photoframe.conf") as f:
            for line in f:
                if line.startswith("PF_BRANCH="):
                    return line.split("=", 1)[1].strip() or "main"
    except OSError:
        pass
    return "main"


def github_slug(url):
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url or "")
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def update_running():
    rc, out, _ = sh(["systemctl", "is-active", "photoframe-update.service"], timeout=5)
    return out.strip() in ("active", "activating")


@app.route("/api/update/check")
def api_update_check():
    rc, cur, _ = git("log", "-1", "--format=%H%x09%cI%x09%s")
    if rc != 0 or not cur:
        return jsonify({"ok": False, "reason": "no_git",
                        "message": "Updates aren't set up on this frame. Run the installer again once to turn them on."})
    sha, date, subject = (cur.split("\t") + ["", ""])[:3]
    _, url, _ = git("config", "--get", "remote.origin.url")
    branch = branch_name()
    info = {"ok": True, "current": {"sha": sha, "date": date, "subject": subject}, "branch": branch,
            "repo": github_slug(url), "running": update_running()}
    rc, out, err = git("ls-remote", "origin", "refs/heads/" + branch, timeout=25)
    if rc != 0 or not out:
        info.update(ok=False, reason="unreachable",
                    message="Couldn't reach GitHub. Check the frame is online. If the repository is private, "
                            "make it public so the frame can download updates.")
        return jsonify(info)
    latest = out.split()[0]
    info["latest"] = {"sha": latest}
    info["available"] = latest != sha
    if info["available"] and info["repo"]:
        # Nice to have: what the new version is, from GitHub (public repos only).
        try:
            import urllib.request
            req = urllib.request.Request(f"https://api.github.com/repos/{info['repo']}/compare/{sha}...{latest}",
                                         headers={"Accept": "application/vnd.github+json", "User-Agent": "photoframe"})
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.load(r)
            commits = d.get("commits") or []
            info["latest"].update(date=(commits[-1]["commit"]["committer"]["date"] if commits else ""),
                                  changes=[c["commit"]["message"].split("\n")[0] for c in commits][-8:][::-1])
        except Exception:
            pass
    return jsonify(info)


@app.route("/api/update/start", methods=["POST"])
def api_update_start():
    require_pin()
    if update_running():
        return jsonify({"ok": True, "message": "Already updating"})
    try:
        os.remove(UPDATE_RESULT)
    except OSError:
        pass
    rc, _, err = sh(["sudo", "-n", "/usr/bin/systemctl", "start", "--no-block", "photoframe-update.service"], timeout=15)
    if rc != 0:
        return jsonify({"ok": False, "message": "Couldn't start the update. Run the installer again once, then try again."}), 500
    return jsonify({"ok": True})


@app.route("/api/update/status")
def api_update_status():
    result = None
    try:
        with open(UPDATE_RESULT) as f:
            result = json.load(f)
    except Exception:
        pass
    last = ""
    try:
        with open(UPDATE_LOG, errors="replace") as f:
            lines = [l.strip() for l in f.readlines()[-40:] if l.strip()]
        steps = [l for l in lines if l.startswith("==>")]
        last = (steps[-1][4:] if steps else (lines[-1] if lines else ""))[:160]
    except OSError:
        pass
    return jsonify({"running": update_running(), "step": last, "result": result})


@app.errorhandler(401)
def unauthorized(_):
    return jsonify({"error": "PIN required"}), 401


@app.errorhandler(413)
def too_big(_):
    return jsonify({"error": "Upload too large"}), 413


@app.errorhandler(404)
def not_found(e):
    if state["net_mode"] == "hotspot" and not is_local() and not request.path.startswith("/api/"):
        return redirect(f"http://{HOTSPOT_IP}/setup", code=302)
    return jsonify({"error": "not found"}), 404


def main():
    threading.Thread(target=network_watchdog, daemon=True).start()
    threading.Thread(target=screen_loop, daemon=True).start()
    from werkzeug.serving import run_simple
    run_simple("0.0.0.0", PORT, app, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
