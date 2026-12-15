"""SoundTouch preset editor and local stand-in for Bose's station service (stdlib only).

Bose's cloud is gone, but the speaker still plays internet radio natively when it
finds a "BMX" service registry. This service is that registry: the speaker's
bmxRegistryUrl points here (set once through its service port, see /api/setup),
presets are stored as LOCAL_INTERNET_RADIO items whose location carries the
station, and when a preset button is pressed the speaker asks /station here for
the stream. The speaker cannot fetch https, so it is always handed /stream/<n>,
which relays the station. The speaker is the only storage.
"""
import base64
import json
import os
import random
import re
import signal
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
import zlib
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape, quoteattr

SPEAKER = os.environ.get("SPEAKER_HOST", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
# Base URL under which the *speaker* can reach this service (plain http).
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
# Country whose most popular stations the picker shows first (ISO code, e.g. AT).
COUNTRY = os.environ.get("COUNTRY", "").strip().upper()[:2]
HERE = os.path.dirname(os.path.abspath(__file__))

REGISTRY = "/bmx/registry/v1/services"
# Path of Bose's adapter for custom stations; relative preset locations resolve against it.
ORION = "/core02/svc-bmx-adapter-orion/prod/orion"
STATION = "/station?data="
# Presets written by the "ST Remote" app or earlier versions of this service.
LEGACY = "stremote://radio?url="


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def public_url():
    if PUBLIC_URL:
        return PUBLIC_URL
    # Works with host networking: the local address used to reach the speaker.
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((SPEAKER, 8090))
        return "http://%s:%d" % (s.getsockname()[0], PORT)
    finally:
        s.close()


# ---------- speaker HTTP API (port 8090) ----------

def api(path, body=None):
    req = urllib.request.Request(
        "http://%s:8090%s" % (SPEAKER, path),
        data=body.encode() if body is not None else None,
        headers={"Content-Type": "text/xml"} if body is not None else {},
    )
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read().decode("utf-8", "replace")


def decode_station(data):
    """base64 JSON from a preset location -> {name, streamUrl, imageUrl}."""
    data = urllib.parse.unquote(data)
    return json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))


def parse_item(item):
    """ContentItem element -> (name, url or None, image, source)."""
    if item is None:
        return "", None, "", ""
    name = item.findtext("itemName") or ""
    image = item.findtext("containerArt") or ""
    loc = item.get("location") or ""
    if STATION in loc:
        try:
            st = decode_station(loc.split(STATION, 1)[1])
            return name or st.get("name", ""), st["streamUrl"], image or st.get("imageUrl", ""), "radio"
        except (ValueError, KeyError):
            pass
    if loc.startswith(LEGACY):
        return name, loc[len(LEGACY):].rsplit("&name=", 1)[0], image, "legacy"
    return name, None, image, item.get("source") or ""


def get_presets():
    root = ET.fromstring(api("/presets"))
    slots = {i: {"id": i, "name": "", "url": "", "image": "", "other": ""} for i in range(1, 7)}
    for p in root.findall("preset"):
        i = int(p.get("id", "0"))
        if i not in slots:
            continue
        name, url, image, source = parse_item(p.find("ContentItem"))
        slots[i]["image"] = image
        if url is not None:
            slots[i].update(name=name, url=url, legacy=source == "legacy")
        else:
            slots[i].update(name=name or "?", other=source)
    return [slots[i] for i in range(1, 7)]


def store_preset(i, name, url, image):
    data = base64.urlsafe_b64encode(json.dumps(
        {"name": name, "imageUrl": image, "streamUrl": url}).encode()).decode()
    api("/storePreset",
        '<preset id="%d"><ContentItem source="LOCAL_INTERNET_RADIO" type="stationurl" location=%s '
        'sourceAccount="" isPresetable="true"><itemName>%s</itemName>'
        "<containerArt>%s</containerArt></ContentItem></preset>"
        % (i, quoteattr(STATION + data), escape(name), escape(image)))


def save_preset(i, wanted):
    if i not in range(1, 7):
        raise ValueError("invalid preset number %r" % i)
    name = str(wanted.get("name", "")).strip()[:60]
    url = str(wanted.get("url", "")).strip()
    image = str(wanted.get("image", "")).strip()
    if not url:
        api("/removePreset", '<preset id="%d"></preset>' % i)
        log("cleared preset", i)
        return
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Stream URL must start with http:// or https://")
    if not image.lower().startswith(("http://", "https://")):
        image = ""
    store_preset(i, name or "Preset %d" % i, url, image)
    log("stored preset", i, name, url)
    count_click(str(wanted.get("uuid", "")))


def migrate_presets():
    """Rewrite presets in the old placeholder format so the speaker can play them itself."""
    for p in get_presets():
        if p.get("legacy"):
            store_preset(p["id"], p["name"], p["url"], p["image"])
            log("converted preset", p["id"], p["name"])


# ---------- speaker service console (port 17000) ----------

def console(*commands):
    out = []
    with socket.create_connection((SPEAKER, 17000), timeout=8) as s:
        s.settimeout(3)

        def read():
            buf = b""
            try:
                while not buf.rstrip().endswith(b"->"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            except socket.timeout:
                pass
            return buf.decode("utf-8", "replace")

        read()
        for c in commands:
            s.sendall(c.encode() + b"\r\n")
            out.append(read())
    return out


def speaker_config():
    return dict(re.findall(r'(\w+) \{\s*text: "?([^"\n]*)"?', console("getpdo CurrentSystemConfiguration")[0]))


setup_cache = {"at": 0.0, "ok": False}


def is_set_up():
    """Does the speaker look up its stations here? (asked at most every 30 s)"""
    if time.time() - setup_cache["at"] > 30:
        try:
            ok = speaker_config().get("bmxRegistryUrl") == public_url() + REGISTRY
        except Exception as e:
            log("could not read the speaker's configuration:", e)
            return setup_cache["ok"]
        setup_cache.update(at=time.time(), ok=ok)
    return setup_cache["ok"]


def set_up():
    """Point the speaker's station registry at this service and reboot it."""
    cfg = speaker_config()
    target = public_url() + REGISTRY
    if cfg.get("bmxRegistryUrl") == target:
        return False
    for key in ("margeServerUrl", "swUpdateUrl"):
        if not cfg.get(key):
            raise ValueError("speaker did not report its %s" % key)
    # "envswitch boseurls set" is what makes the new value survive the reboot; it is
    # given the two addresses the speaker already has, so nothing else changes.
    console("sys configuration bmxRegistryUrl " + target,
            "envswitch boseurls set %s %s" % (cfg["margeServerUrl"], cfg["swUpdateUrl"]))
    if speaker_config().get("bmxRegistryUrl") != target:
        raise ValueError("speaker did not accept the new address")
    log("speaker now looks up stations at", target, "(was %s) - rebooting it" % cfg.get("bmxRegistryUrl"))
    try:
        console("sys reboot")
    except OSError:
        pass
    setup_cache.update(at=0.0)
    return True


# ---------- what the speaker asks for ----------

def registry():
    base = public_url()
    return {"_links": {"bmx_services_availability": {"href": "../servicesAvailability"}},
            "askAgainAfter": 3600000,
            "bmx_services": [{
                "_links": {"bmx_navigate": {"href": "/v1/navigate"}, "bmx_token": {"href": "/v1/token"},
                           "self": {"href": "/"}},
                "id": {"name": "LOCAL_INTERNET_RADIO", "value": 11},
                "baseUrl": base + ORION,
                "assets": {"name": "Internet radio", "description": "", "color": "#000000"},
                "streamTypes": ["liveRadio"], "askAdapter": False,
                "authenticationModel": {"anonymousAccount": {"autoCreate": True, "enabled": True}}}]}


def station(data):
    """Answer to the speaker's request for a preset's stream."""
    st = decode_station(data)
    slot = next((p["id"] for p in get_presets() if p["url"] == st["streamUrl"]), None)
    if slot is None:
        raise LookupError("station is not one of the presets")
    base = public_url()
    url = "%s/stream/%d" % (base, slot)
    stream = {"hasPlaylist": True, "isRealtime": True, "maxTimeout": 60, "bufferingTimeout": 20,
              "connectingTimeout": 10, "streamUrl": url, "_links": {}}
    log("preset", slot, "selected:", st.get("name", ""))
    return {"audio": {"hasPlaylist": True, "isRealtime": True, "maxTimeout": 60,
                      "streamUrl": url, "streams": [stream]},
            "imageUrl": st.get("imageUrl", ""), "name": st.get("name", ""),
            "streamType": "liveRadio", "isFavorite": False,
            "_links": {"bmx_nowplaying": {"href": base + "/bmx/orion/now-playing",
                                          "useInternalClient": "ALWAYS"},
                       "bmx_reporting": {"href": base + "/bmx/orion/reporting"}}}


# ---------- stream relay ----------

def open_stream(url, depth=0, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "soundtouch-presets/1.0"})
    up = urllib.request.urlopen(req, timeout=timeout)
    ctype = (up.headers.get("Content-Type") or "audio/mpeg").split(";")[0].strip().lower()
    path = url.split("?")[0].lower()
    is_playlist = ("mpegurl" in ctype or "scpls" in ctype or ctype.startswith("text/")
                   or path.endswith((".m3u", ".pls")))
    if is_playlist and depth < 3:
        text = up.read(65536).decode("utf-8", "replace")
        up.close()
        for line in text.splitlines():
            line = line.strip().split("=", 1)[-1] if line.lower().startswith("file") else line.strip()
            if line.lower().startswith(("http://", "https://")):
                return open_stream(line, depth + 1, timeout)
        raise ValueError("no stream URL found in playlist")
    return up, ctype


def check_stream(url):
    """Error text if the station cannot be played right now, else ''."""
    try:
        up, ctype = open_stream(url, timeout=8)
        try:
            if not (ctype.startswith(("audio/", "video/"))
                    or ctype in ("application/ogg", "application/octet-stream")):
                return "not an audio stream (%s)" % ctype
            if not up.read(2048):
                return "stream sends no data"
        finally:
            up.close()
    except Exception as e:
        return str(e) or type(e).__name__
    return ""


def check_presets():
    radio = [p for p in get_presets() if p["url"]]
    with ThreadPoolExecutor(6) as pool:
        errors = list(pool.map(check_stream, [p["url"] for p in radio]))
    return {str(p["id"]): {"url": p["url"], "error": e} for p, e in zip(radio, errors)}


# ---------- home screen icon ----------

def icon(size):
    """PNG of the 3x2 keypad."""
    pad, gap = round(size * 0.2), max(2, round(size * 0.03))
    key = (size - 2 * pad - 2 * gap) // 3
    top = (size - 2 * key - gap) // 2
    bg, fg, hot = b"\x14\x14\x16", b"\x4a\x4c\x52", b"\x25\x63\xeb"

    def row(y):
        r = (y - top) // (key + gap)
        if y < top or r > 1 or (y - top) % (key + gap) >= key:
            return bg * size
        cells = [(hot if (r, c) == (0, 0) else fg) * key for c in range(3)]
        line = bg * pad + (bg * gap).join(cells)
        return line + bg * (size - len(line) // 3)

    raw = b"".join(b"\0" + row(y) for y in range(size))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


ICONS = {"/icon-192.png": 192, "/icon-512.png": 512, "/apple-touch-icon.png": 180}
MANIFEST = {"name": "SoundTouch presets", "short_name": "SoundTouch", "start_url": "/",
            "display": "standalone", "background_color": "#141416", "theme_color": "#141416",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png",
                       "purpose": "any maskable"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png",
                       "purpose": "any maskable"}]}


# ---------- station search (radio-browser.info) ----------

RADIO_BROWSER = "all.api.radio-browser.info"
radio_servers = {"at": 0.0, "names": []}


def radio_browser(path):
    """GET from radio-browser.info the way its docs ask: look up the server list, pick one at random, retry on the next."""
    if time.time() - radio_servers["at"] > 3600 or not radio_servers["names"]:
        names = set()
        try:
            for info in socket.getaddrinfo(RADIO_BROWSER, 443, proto=socket.IPPROTO_TCP):
                try:
                    names.add(socket.gethostbyaddr(info[4][0])[0])
                except OSError:
                    pass
        except OSError:
            pass
        radio_servers.update(at=time.time(), names=sorted(n for n in names if n.endswith(".radio-browser.info")))
    servers = random.sample(radio_servers["names"], len(radio_servers["names"])) or [RADIO_BROWSER]
    for n, server in enumerate(servers[:3]):
        try:
            req = urllib.request.Request("https://%s%s" % (server, path),
                                         headers={"User-Agent": "soundtouch-presets/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.load(r)
        except Exception as e:
            log("radio-browser server", server, "failed:", e)
            if n == len(servers[:3]) - 1:
                raise


def count_click(uuid):
    """Tell radio-browser.info that a station was chosen; it ranks stations by this."""
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", uuid):
        return
    def send():
        try:
            radio_browser("/json/url/" + uuid)
        except Exception as e:
            log("could not report station choice:", e)
    threading.Thread(target=send, daemon=True).start()


def search_stations(query, country):
    params = {"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": 60}
    if query:
        params["name"] = query
    elif country:
        params["countrycode"] = country
    found = radio_browser("/json/stations/search?" + urllib.parse.urlencode(params))
    return [{"name": s.get("name", "").strip(), "url": s.get("url_resolved") or s.get("url", ""),
             "image": s.get("favicon", ""), "codec": s.get("codec", ""),
             "bitrate": s.get("bitrate", 0), "country": s.get("countrycode", ""),
             "tags": [t.strip() for t in s.get("tags", "").split(",") if t.strip()][:4],
             "votes": s.get("votes", 0), "uuid": s.get("stationuuid", "")}
            for s in found if s.get("hls") != 1]


# ---------- web interface ----------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def state(self):
        info = ET.fromstring(api("/info"))
        return {"speaker": info.findtext("name") or SPEAKER,
                "type": info.findtext("type") or "",
                "host": SPEAKER,
                "setup": is_set_up(),
                "relay": public_url(),
                "country": COUNTRY,
                "presets": get_presets()}

    def relay(self, head_only=False):
        try:
            slot = int(self.path.split("/")[2].split(".")[0])
            url = next(p["url"] for p in get_presets() if p["id"] == slot)
            if not url:
                raise ValueError("preset %d has no stream" % slot)
            up, ctype = open_stream(url)
            log("relay", self.command, slot, "for", self.client_address[0], ctype)
        except Exception as e:
            log("relay failed:", self.path, e)
            return self.reply(502, {"error": str(e)})
        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Connection", "close")
            self.end_headers()
            while not head_only:
                chunk = up.read(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except OSError:
            pass  # speaker switched away
        finally:
            up.close()

    def do_HEAD(self):
        if self.path.startswith("/stream/"):
            self.relay(head_only=True)
        else:
            self.reply(404, b"")

    def bose(self):
        """Requests the speaker makes instead of calling Bose. True if handled."""
        path, _, query = self.path.partition("?")
        if path == REGISTRY:
            self.reply(200, registry())
        elif path == ORION + "/station":
            try:
                self.reply(200, station(urllib.parse.parse_qs(query, keep_blank_values=True)["data"][0]))
            except Exception as e:
                log("station request failed:", e)
                self.reply(404, {"error": str(e)})
        elif path.endswith("/token"):
            self.reply(200, {"_embedded": {"bmx_account": {"displayName": "", "username": ""}},
                             "access_token": "local", "refresh_token": "local"})
        elif path.startswith("/bmx/"):
            self.reply(200, {"status": "ok"})  # now-playing and playback reports
        else:
            return False
        return True

    def do_GET(self):
        if self.path.startswith("/stream/"):
            return self.relay()
        if self.bose():
            return
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                self.reply(200, f.read(), "text/html; charset=utf-8")
        elif self.path.startswith("/api/search?"):
            args = urllib.parse.parse_qs(self.path.split("?", 1)[1])
            q = args.get("q", [""])[0].strip()
            country = args.get("country", [""])[0].strip().upper()[:2]
            try:
                self.reply(200, search_stations(q, country))
            except Exception as e:
                self.reply(502, {"error": "Station search failed: %s" % e})
        elif self.path == "/manifest.webmanifest":
            self.reply(200, json.dumps(MANIFEST).encode(), "application/manifest+json")
        elif self.path in ICONS:
            self.reply(200, icon(ICONS[self.path]), "image/png")
        elif self.path == "/api/check":
            try:
                self.reply(200, check_presets())
            except Exception as e:
                self.reply(502, {"error": "Speaker %s not reachable: %s" % (SPEAKER, e)})
        elif self.path == "/api/state":
            try:
                self.reply(200, self.state())
            except Exception as e:
                self.reply(502, {"error": "Speaker %s not reachable: %s" % (SPEAKER, e)})
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.bose():
            return
        if self.path == "/api/setup":
            try:
                return self.reply(200, {"rebooting": set_up()})
            except Exception as e:
                return self.reply(502, {"error": "Could not set up the speaker: %s" % e})
        if not self.path.startswith("/api/preset/"):
            return self.reply(404, {"error": "not found"})
        try:
            wanted = json.loads(body)
            save_preset(int(self.path.rsplit("/", 1)[1]), wanted)
            self.reply(200, self.state())
        except ValueError as e:
            self.reply(400, {"error": str(e)})
        except Exception as e:
            self.reply(502, {"error": "Speaker %s not reachable: %s" % (SPEAKER, e)})


if __name__ == "__main__":
    if not SPEAKER:
        raise SystemExit("Set SPEAKER_HOST to the speaker's IP address or hostname.")
    # As PID 1 in a container SIGTERM is ignored by default; exit at once on "docker stop".
    signal.signal(signal.SIGTERM, lambda *a: os._exit(0))
    try:
        migrate_presets()
    except Exception as e:
        log("could not check the presets yet:", e)
    log("web interface on port", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
