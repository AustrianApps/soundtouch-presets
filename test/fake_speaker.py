#!/usr/bin/env python3
"""A stand-in for a SoundTouch speaker, to try the service without touching a real one (stdlib only).

Answers on the speaker's own ports the way the service uses them: 8090 (presets, keys,
now playing, volume, sources), 8200 (the Spotify login) and 17000 (the service console).
It plays nothing: a pressed preset is only reported as playing, with a clock that runs.
For a station it asks the service it is connected to for the stream, as the speaker does,
and reads the start of it; it is no Spotify device, so the service cannot start a playlist on it.
Like the real speaker it forgets its Spotify login when it restarts, and refuses a Spotify
preset while it has none.

  python3 test/fake_speaker.py                 # then start the service with SPEAKER_HOST=127.0.0.1
  curl http://127.0.0.1:8090/fake/reboot       # restart it: the Spotify login is gone
  curl http://127.0.0.1:8090/fake/logout       # the login runs out, as it does after an hour

Presets are kept in FAKE_SPEAKER_STATE (default: fake_speaker.json next to this file).
"""
import base64
import json
import os
import re
import socketserver
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

BIND = os.environ.get("FAKE_SPEAKER_BIND", "127.0.0.1")
STATE = os.environ.get("FAKE_SPEAKER_STATE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_speaker.json"))
ID = "FAKE00000001"

try:
    with open(STATE, encoding="utf-8") as f:
        kept = json.load(f)
except (OSError, ValueError):
    kept = {}
presets = {int(k): v for k, v in kept.get("presets", {}).items()}  # number -> {"item": xml, "at": seconds}
config = kept.get("config") or {"bmxRegistryUrl": "https://content.api.bose.io/bmx/registry/v1/services",
                                "margeServerUrl": "https://streaming.bose.com", "swUpdateUrl": "https://worldwide.bose.com/updates/soundtouch"}
account = kept.get("account", "")  # the Spotify account it last played with; survives a restart, the login does not
volume = kept.get("volume", 20)
user = ""      # who is logged in to Spotify right now
playing = None  # {"item": xml, "since": seconds, "paused": seconds or None}
recents = kept.get("recents", [])  # what it played with Spotify, newest first, as the speaker writes it
lock = threading.Lock()


def log(*a):
    print(time.strftime("%H:%M:%S"), "[fake speaker]", *a, flush=True)


def keep():
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump({"presets": presets, "config": config, "account": account, "volume": volume, "recents": recents}, f, indent=1)


def attr(item, name):
    m = re.search(r'%s="([^"]*)"' % name, item)
    return m.group(1) if m else ""


def reboot():
    global user, playing
    with lock:
        user, playing = "", None
    log("restarted: standby, Spotify login gone")


def now_playing():
    if not playing:
        return '<nowPlaying deviceID="%s" source="STANDBY"><ContentItem source="STANDBY" isPresetable="false" /></nowPlaying>' % ID
    item, source = playing["item"], attr(playing["item"], "source")
    seconds = int((playing["paused"] or time.time()) - playing["since"])
    track = ""
    if source == "SPOTIFY":  # one made-up track per three minutes
        n = seconds // 180 + 1
        track = "<track>Track %d</track><artist>Fake Speaker</artist><trackID>spotify:track:%022d</trackID><time total=\"180\">%d</time>" % (n, n, seconds % 180)
    return '<nowPlaying deviceID="%s" source="%s" sourceAccount="%s">%s%s<playStatus>%s</playStatus></nowPlaying>' % (
        ID, source, attr(item, "sourceAccount"), item, track, "PAUSE_STATE" if playing["paused"] else "PLAY_STATE")


def ask_station(location):
    """Ask the service for a station's stream, the way the speaker does when its preset is pressed."""
    base = config["bmxRegistryUrl"].split("/bmx/registry/")[0]
    try:
        with urllib.request.urlopen(base + "/core02/svc-bmx-adapter-orion/prod/orion" + location, timeout=10) as r:
            st = json.load(r)
        with urllib.request.urlopen(st["audio"]["streamUrl"], timeout=10) as r:
            log("station", st.get("name", "")[:50], "sends", r.headers.get("Content-Type"), "-", len(r.read(4096)), "bytes read")
    except Exception as e:
        log("station not played:", e)


def play(item):
    global playing
    if attr(item, "source") == "LOCAL_INTERNET_RADIO" and config["bmxRegistryUrl"].startswith("http://"):
        threading.Thread(target=ask_station, args=(attr(item, "location"),), daemon=True).start()
    if attr(item, "source") == "SPOTIFY" and not user:
        log("cannot play", attr(item, "location"), "- not logged in to Spotify")
        playing = None
        return
    playing = {"item": item, "since": time.time(), "paused": None}
    if attr(item, "source") == "SPOTIFY":
        name = re.sub(r".*<itemName>(.*?)</itemName>.*", r"\1", item, flags=re.S)
        recents.insert(0, '<recent deviceID="%s" utcTime="%d"><contentItem source="SPOTIFY" type="tracklisturl" '
                       'location="/playback/container/%s" sourceAccount="%s" isPresetable="true"><itemName>%s</itemName>'
                       '</contentItem></recent>' % (ID, time.time(), base64.b64encode(attr(item, "location").encode()).decode(),
                                                    attr(item, "sourceAccount"), name))
        del recents[50:]
        keep()
    log("plays", attr(item, "source"), re.sub(r".*<itemName>(.*?)</itemName>.*", r"\1", item, flags=re.S)[:50])


def key(name):
    global playing
    m = re.fullmatch(r"PRESET_([1-6])", name)
    if m:
        if int(m.group(1)) in presets:
            play(presets[int(m.group(1))]["item"])
    elif name == "PAUSE" and playing and not playing["paused"]:
        playing["paused"] = time.time()
        log("paused")
    elif name in ("PLAY", "PLAY_PAUSE") and playing and playing["paused"]:
        playing["since"] += time.time() - playing["paused"]
        playing["paused"] = None
    elif name == "POWER":
        playing = None
        log("standby")


class Speaker(BaseHTTPRequestHandler):  # port 8090
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def xml(self, text, status=200):
        body = ('<?xml version="1.0" encoding="UTF-8" ?>' + text).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        with lock:
            if path == "/info":
                return self.xml('<info deviceID="%s"><name>Fake speaker</name><type>SoundTouch 10</type></info>' % ID)
            if path == "/presets":
                return self.xml("<presets>%s</presets>" % "".join(
                    '<preset id="%d" createdOn="%d" updatedOn="%d">%s</preset>' % (i, p["at"], p["at"], p["item"])
                    for i, p in sorted(presets.items())))
            if path == "/now_playing":
                return self.xml(now_playing())
            if path == "/volume":
                return self.xml("<volume deviceID=\"%s\"><targetvolume>%d</targetvolume><actualvolume>%d</actualvolume></volume>" % (ID, volume, volume))
            if path == "/sources":
                spotify = ('<sourceItem source="SPOTIFY" sourceAccount="%s" status="READY" isLocal="false">%s</sourceItem>'
                           % (escape(account), escape(account))) if account else ""
                return self.xml('<sources deviceID="%s"><sourceItem source="AUX" sourceAccount="AUX" status="READY" isLocal="true">AUX IN</sourceItem>'
                                '<sourceItem source="LOCAL_INTERNET_RADIO" status="READY" isLocal="false" />%s</sources>' % (ID, spotify))
            if path == "/recents":
                return self.xml("<recents>%s</recents>" % "".join(recents))
        if path == "/fake/reboot":
            reboot()
            return self.xml("<status>rebooted</status>")
        if path == "/fake/logout":
            global user
            user = ""
            log("Spotify login ran out")
            return self.xml("<status>logged out</status>")
        self.xml("<errors><error>unknown</error></errors>", 404)

    def do_POST(self):
        global volume
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", "replace")
        path = self.path.split("?")[0]
        with lock:
            if path == "/key":
                if 'state="release"' in body:
                    key(re.sub(r"<[^>]+>", "", body).strip())
            elif path == "/storePreset":
                i = int(attr(body, "id") or 0)
                item = re.search(r"<ContentItem.*</ContentItem>", body, re.S)
                if i not in range(1, 7) or not item:
                    return self.xml("<errors><error>bad preset</error></errors>", 400)
                presets[i] = {"item": item.group(0), "at": int(time.time())}
                log("preset", i, "stored:", attr(item.group(0), "source"), attr(item.group(0), "location")[:60])
                keep()
            elif path == "/removePreset":
                presets.pop(int(attr(body, "id") or 0), None)
                keep()
            elif path == "/volume":
                volume = max(0, min(100, int(re.sub(r"<[^>]+>", "", body).strip() or 0)))
                keep()
            elif path == "/select":
                play(body)
            else:
                return self.xml("<errors><error>unknown</error></errors>", 404)
        self.xml("<status>%s</status>" % path)


class Zeroconf(BaseHTTPRequestHandler):  # port 8200: the Spotify login
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def json(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.json({"status": 101, "statusString": "OK", "spotifyError": 0, "version": "2.7.1", "deviceID": "fake" + ID.lower(),
                   "remoteName": "Fake speaker", "activeUser": user, "accountReq": "PREMIUM", "deviceType": "SPEAKER",
                   "clientID": "79ebcb219e8e4e9a892e796607931810", "tokenType": "accesstoken"})

    def do_POST(self):
        global user, account
        fields = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode())
        if fields.get("action") != ["addUser"] or not fields.get("blob", [""])[0] or not fields.get("userName", [""])[0]:
            return self.json({"status": 202, "statusString": "ERROR-INVALID-ACTION", "spotifyError": 0})
        with lock:
            user = account = fields["userName"][0]
            keep()
        log("logged in to Spotify as", user, "(token of %d characters)" % len(fields["blob"][0]))
        self.json({"status": 101, "statusString": "OK", "spotifyError": 0})


class Console(socketserver.StreamRequestHandler):  # port 17000
    def handle(self):
        self.wfile.write(b"->")
        for line in self.rfile:
            words = line.decode("utf-8", "replace").split()
            out = ""
            if words[:2] == ["getpdo", "CurrentSystemConfiguration"]:
                out = "".join('%s {\n  text: "%s"\n}\n' % kv for kv in config.items())
            elif words[:2] == ["sys", "configuration"] and len(words) == 4:
                config[words[2]] = words[3]
                keep()
                log(words[2], "=", words[3])
            elif words[:2] == ["sys", "reboot"]:
                reboot()
            self.wfile.write(out.encode() + b"OK\r\n->")


class Threaded(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = daemon_threads = True


if __name__ == "__main__":
    threading.Thread(target=ThreadingHTTPServer((BIND, 8200), Zeroconf).serve_forever, daemon=True).start()
    threading.Thread(target=Threaded((BIND, 17000), Console).serve_forever, daemon=True).start()
    log("on %s, ports 8090, 8200 and 17000; presets in %s" % (BIND, STATE))
    ThreadingHTTPServer((BIND, 8090), Speaker).serve_forever()
