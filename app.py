"""SoundTouch preset editor + preset button listener (stdlib only).

The speaker's cloud-backed radio sources are gone, so radio presets are stored
as placeholder items whose location carries the stream URL. When a preset
button is pressed the speaker announces the selection on its websocket; this
service picks that up and starts the stream through the speaker's UPnP renderer.
The speaker cannot fetch https (and is picky about redirects), so it is pointed
at /stream/<n> here, which relays the station. The speaker is the only storage.
"""
import base64
import json
import os
import select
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
# Base URL under which the *speaker* can reach this service.
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
# Country whose most popular stations the picker shows first (ISO code, e.g. AT).
COUNTRY = os.environ.get("COUNTRY", "").strip().upper()[:2]
# Same format the "ST Remote" Android app uses, so existing presets keep working.
PREFIX = "stremote://radio?url="
HERE = os.path.dirname(os.path.abspath(__file__))

listener_state = {"connected": False, "last_played": None}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------- speaker HTTP API (port 8090) ----------

def api(path, body=None):
    req = urllib.request.Request(
        "http://%s:8090%s" % (SPEAKER, path),
        data=body.encode() if body is not None else None,
        headers={"Content-Type": "text/xml"} if body is not None else {},
    )
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read().decode("utf-8", "replace")


def parse_item(item):
    """ContentItem element -> (name, url or None, source)."""
    if item is None:
        return "", None, ""
    name = item.findtext("itemName") or ""
    loc = item.get("location") or ""
    if loc.startswith(PREFIX):
        url = loc[len(PREFIX):]
        if "&name=" in url:
            url = url.rsplit("&name=", 1)[0]
        return name, url, "radio"
    return name, None, item.get("source") or ""


def get_presets():
    root = ET.fromstring(api("/presets"))
    slots = {i: {"id": i, "name": "", "url": "", "image": "", "other": ""} for i in range(1, 7)}
    for p in root.findall("preset"):
        i = int(p.get("id", "0"))
        if i not in slots:
            continue
        item = p.find("ContentItem")
        name, url, source = parse_item(item)
        slots[i]["image"] = (item.findtext("containerArt") or "") if item is not None else ""
        if url is not None:
            slots[i].update(name=name, url=url)
        else:
            slots[i].update(name=name or "?", other=source)
    return [slots[i] for i in range(1, 7)]


def store_preset(i, name, url, image):
    loc = "%s%s&name=%s" % (PREFIX, url, name)
    api("/storePreset",
        '<preset id="%d"><ContentItem source="TUNEIN" type="stationurl" location=%s '
        'sourceAccount="" isPresetable="true"><itemName>%s</itemName>'
        "<containerArt>%s</containerArt></ContentItem></preset>"
        % (i, quoteattr(loc), escape(name), escape(image)))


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


# ---------- playback via UPnP AVTransport (port 8091) ----------

def soap(action, args=""):
    body = ('<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            '<u:%s xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            "<InstanceID>0</InstanceID>%s</u:%s></s:Body></s:Envelope>" % (action, args, action))
    req = urllib.request.Request(
        "http://%s:8091/AVTransport/Control" % SPEAKER, data=body.encode(),
        headers={"Content-Type": 'text/xml; charset="utf-8"',
                 "SOAPACTION": '"urn:schemas-upnp-org:service:AVTransport:1#%s"' % action})
    urllib.request.urlopen(req, timeout=8).read()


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


def play(slot, name):
    url = "%s/stream/%d" % (public_url(), slot)
    didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            '<item id="0" parentID="-1" restricted="1"><dc:title>%s</dc:title>'
            "<dc:creator>Preset %d</dc:creator><upnp:artist>Preset %d</upnp:artist>"
            "<upnp:album>Internet radio</upnp:album>"
            "<upnp:class>object.item.audioItem.audioBroadcast</upnp:class>"
            '<res protocolInfo="http-get:*:audio/mpeg:*">%s</res></item></DIDL-Lite>'
            % (escape(name), slot, slot, escape(url)))
    soap("SetAVTransportURI",
         "<CurrentURI>%s</CurrentURI><CurrentURIMetaData>%s</CurrentURIMetaData>"
         % (escape(url), escape(didl)))
    soap("Play", "<Speed>1</Speed>")
    listener_state["last_played"] = name
    log("playing", name, url)


# ---------- preset button listener (websocket, port 8080) ----------

def ws_send(sock, opcode, payload=b""):
    mask = os.urandom(4)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes([0x80 | opcode, 0x80 | len(payload)]) + mask + masked)


def ws_read(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("speaker closed the connection")
        buf += chunk
    return buf


def handle_event(text):
    if "nowSelectionUpdated" not in text:
        return
    preset = ET.fromstring(text).find("nowSelectionUpdated/preset")
    if preset is None or preset.get("id") not in ("1", "2", "3", "4", "5", "6"):
        return
    name, url, _ = parse_item(preset.find("ContentItem"))
    if url:
        log("preset button", preset.get("id"))
        play(int(preset.get("id")), name)


def listen_once():
    sock = socket.create_connection((SPEAKER, 8080), timeout=10)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall(("GET / HTTP/1.1\r\nHost: %s:8080\r\nUpgrade: websocket\r\n"
                      "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                      "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: gabbo\r\n\r\n"
                      % (SPEAKER, key)).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += ws_read(sock, 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("websocket handshake refused")
        listener_state["connected"] = True
        log("listening for preset buttons on", SPEAKER)
        last_rx = time.time()
        message = b""
        while True:
            if not select.select([sock], [], [], 30)[0]:
                if time.time() - last_rx > 100:
                    raise ConnectionError("speaker went silent")
                ws_send(sock, 0x9)  # ping; notices a speaker that vanished
                continue
            h = ws_read(sock, 2)
            last_rx = time.time()
            fin, opcode, length = h[0] & 0x80, h[0] & 0x0F, h[1] & 0x7F
            if length == 126:
                length = struct.unpack(">H", ws_read(sock, 2))[0]
            elif length == 127:
                length = struct.unpack(">Q", ws_read(sock, 8))[0]
            payload = ws_read(sock, length)
            if opcode == 0x8:
                raise ConnectionError("speaker closed the websocket")
            if opcode == 0x9:
                ws_send(sock, 0xA, payload[:125])
            elif opcode in (0x0, 0x1):
                message += payload
                if fin:
                    text, message = message.decode("utf-8", "replace"), b""
                    try:
                        handle_event(text)
                    except Exception as e:
                        log("could not handle event:", e)
    finally:
        listener_state["connected"] = False
        sock.close()


def listen_forever():
    while True:
        try:
            listen_once()
        except Exception as e:
            log("listener:", e, "- retrying in 5s")
        time.sleep(5)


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

def search_stations(query, country):
    params = {"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": 60}
    if query:
        params["name"] = query
    elif country:
        params["countrycode"] = country
    url = ("https://all.api.radio-browser.info/json/stations/search?"
           + urllib.parse.urlencode(params))
    req = urllib.request.Request(url, headers={"User-Agent": "soundtouch-presets/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        found = json.load(r)
    return [{"name": s.get("name", "").strip(), "url": s.get("url_resolved") or s.get("url", ""),
             "image": s.get("favicon", ""), "codec": s.get("codec", ""),
             "bitrate": s.get("bitrate", 0), "country": s.get("countrycode", ""),
             "tags": [t.strip() for t in s.get("tags", "").split(",") if t.strip()][:4],
             "votes": s.get("votes", 0)}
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
                "listening": listener_state["connected"],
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

    def do_GET(self):
        if self.path.startswith("/stream/"):
            return self.relay()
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
        if not self.path.startswith("/api/preset/"):
            return self.reply(404, {"error": "not found"})
        try:
            wanted = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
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
    threading.Thread(target=listen_forever, daemon=True).start()
    log("web interface on port", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
