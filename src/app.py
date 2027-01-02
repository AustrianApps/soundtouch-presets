"""SoundTouch preset editor and local stand-in for Bose's station service (stdlib only).

Bose's cloud is gone, but the speaker still plays internet radio natively when it
finds a "BMX" service registry. This service is that registry: the speaker's
bmxRegistryUrl points here (set once through its service port, see /api/setup),
presets are stored as LOCAL_INTERNET_RADIO items whose location carries the
station, and when a preset button is pressed the speaker asks /station here for
the stream. The speaker cannot fetch https, so it is always handed /stream/...,
which relays the station. The speakers are the only storage.

Spotify presets are different: the speaker plays them with its built-in Spotify
player, which forgets its login on every reboot now that Bose no longer renews
it. Once someone logs in to Spotify on the page, this service keeps that login
(the only thing it stores, in DATA_DIR) and hands it to the speaker again.
With that login a Spotify preset is stored as a station of this service too: a
press then asks here, hears silence for a moment, and this service starts the
playlist on the speaker at the track and place the preset is to go on with.

Speakers are found by scanning the home network the page is opened from, and the
address the speaker should use for this service is taken from the address the
page is opened at. SPEAKER_HOST and PUBLIC_URL override both.
"""
import base64
import ipaddress
import json
import os
import random
import re
import signal
import socket
import struct
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape, quoteattr

import folgen
import librespot

# Optional: speaker address(es), comma separated. Without it the network is scanned.
SPEAKER_HOSTS = [h.strip() for h in os.environ.get("SPEAKER_HOST", "").split(",") if h.strip()]
PORT = int(os.environ.get("PORT", "8080"))
# Optional: base URL under which the *speaker* can reach this service (plain http).
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
# Told apart from other copies of this service when checking where a speaker points.
INSTANCE = os.urandom(8).hex()
# Country whose most popular stations the picker shows first (ISO code, e.g. AT).
COUNTRY = os.environ.get("COUNTRY", "").strip().upper()[:2]
HERE = os.path.dirname(os.path.abspath(__file__))
try:
    with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:  # written by the release workflow
        VERSION = f.read().strip()
except OSError:
    VERSION = ""

LANGUAGES = ("en", "de", "es", "fr")  # i18n/en.json is written by hand, the others are translated from it

REGISTRY = "/bmx/registry/v1/services"
# Path of Bose's adapter for custom stations; relative preset locations resolve against it.
ORION = "/core02/svc-bmx-adapter-orion/prod/orion"
STATION = "/station?data="
# Presets written by the "ST Remote" app or earlier versions of this service.
LEGACY = "stremote://radio?url="
SILENCE = "/stream/silence"
# one MP3 frame of silence (128 kbit/s, 44.1 kHz, 26 ms)
SILENT_FRAME = b"\xff\xfb\x90\x00" + bytes(413)
# Folder for the Spotify login; nothing is written unless someone logs in.
DATA = os.path.join(os.environ.get("DATA_DIR", "/data"), "spotify.json")
SPOTIFY_LINK = re.compile(r"(?:open\.spotify\.com/(?:intl-\w+/)?|spotify:)(playlist|album)[/:]([0-9A-Za-z]{22})")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Told(ValueError):
    """An error the page has a text for in every language (i18n key err.<code>)."""
    def __init__(self, code, text, detail=""):
        super().__init__(text)
        self.code, self.detail = code, detail


def page():
    """index.html with the texts of all languages built in; the browser picks one."""
    texts = {}
    for lang in LANGUAGES:
        try:
            with open(os.path.join(HERE, "i18n", lang + ".json"), encoding="utf-8") as f:
                texts[lang] = json.load(f)
        except (OSError, ValueError) as e:
            log("no texts for", lang, "-", e)
    with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
        html = f.read().replace("__VERSION__", escape(VERSION))
        return html.replace('"__I18N__"', json.dumps(texts, ensure_ascii=False).replace("</", "<\\/")).encode()


# ---------- finding speakers ----------

speakers = {}  # device id -> {"id", "host", "name", "type"}
scanned = {}   # "192.168.1" -> time of the last scan


def lan_prefix(host):
    """First three numbers of a home-network IPv4 address, else None."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if ip.version != 4 or not ip.is_private or ip.is_loopback or ip.is_link_local:
        return None
    return host.rsplit(".", 1)[0]


def probe(host, timeout=2):
    """The speaker at this address, or None."""
    try:
        with urllib.request.urlopen("http://%s:8090/info" % host, timeout=timeout) as r:
            info = ET.fromstring(r.read())
        if info.tag != "info" or not info.get("deviceID"):
            return None
    except Exception:
        return None
    sp = {"id": info.get("deviceID"), "host": host,
          "name": info.findtext("name") or host, "type": info.findtext("type") or ""}
    if speakers.get(sp["id"]) != sp:
        log("speaker", sp["name"], "(%s)" % sp["type"], "at", host)
    speakers[sp["id"]] = sp
    return sp


def scan(prefix):
    def knock(n):
        host = "%s.%d" % (prefix, n)
        try:
            socket.create_connection((host, 8090), timeout=0.7).close()
        except OSError:
            return
        probe(host)
    scanned[prefix] = time.time()
    with ThreadPoolExecutor(64) as pool:
        list(pool.map(knock, range(1, 255)))


def own_address():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # nothing is sent
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def discover(hints, force=False):
    """Look for speakers: the configured ones, else in the networks the given addresses belong to."""
    for host in SPEAKER_HOSTS:
        if force or not any(sp["host"] == host for sp in speakers.values()):
            probe(host)
    if SPEAKER_HOSTS:
        return
    prefixes = []
    for h in list(hints) + [urllib.parse.urlsplit(PUBLIC_URL).hostname or "", own_address()]:
        prefix = lan_prefix(h)
        if prefix and prefix not in prefixes:
            prefixes.append(prefix)
    for prefix in prefixes[:3]:
        age = time.time() - scanned.get(prefix, 0)
        if force or prefix not in scanned:
            scan(prefix)
        elif age > 600:  # new speakers show up on the next page load
            scanned[prefix] = time.time()
            threading.Thread(target=scan, args=(prefix,), daemon=True).start()


# ---------- speaker HTTP API (port 8090) ----------

def api(host, path, body=None):
    req = urllib.request.Request(
        "http://%s:8090%s" % (host, path),
        data=body.encode() if body is not None else None,
        headers={"Content-Type": "text/xml"} if body is not None else {},
    )
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read().decode("utf-8", "replace")


def press(host, key):
    for state in ("press", "release"):
        api(host, "/key", '<key state="%s" sender="Gabbo">%s</key>' % (state, key))


def playing_preset(host):
    """Number of the preset that plays right now, or None."""
    now = ET.fromstring(api(host, "/now_playing"))
    item = now.find("ContentItem")
    if item is None or now.findtext("playStatus") not in ("PLAY_STATE", "BUFFERING_STATE"):
        return None
    for p in ET.fromstring(api(host, "/presets")).findall("preset"):
        stored = p.find("ContentItem")
        if stored is None:
            continue
        if (stored.get("source"), stored.get("location")) == (item.get("source"), item.get("location")) \
                or spotify_of(item) and spotify_of(item) == spotify_of(stored):
            return int(p.get("id", "0")) or None
    return None


keying = threading.Lock()  # one play or stop command at a time
asked = {}  # speaker address -> [number of the last play or stop command, when a station was last started]


def play_preset(host, i):
    if i not in range(1, 7):
        raise ValueError("invalid preset number %r" % i)
    if not any(p.get("id") == str(i) and p.find("ContentItem") is not None
               for p in ET.fromstring(api(host, "/presets")).findall("preset")):
        raise ValueError("preset %d is empty" % i)
    with keying:
        asked[host] = [asked.get(host, [0])[0] + 1, time.time()]
        press(host, "PRESET_%d" % i)


def stop_playing(host):
    """Stops what plays, unless a newer command comes in.

    The speaker ignores the key while a station is still loading, and for a moment after a preset key it
    still reports what was before. So the key is pressed whenever it plays, until it has come to rest.
    """
    with keying:
        mine, started = asked.get(host, [0, 0])
        asked[host] = [mine + 1, started]
    mine += 1

    def done():
        with keying:
            if asked[host][0] != mine:
                return True
            status = ET.fromstring(api(host, "/now_playing")).findtext("playStatus")
            if status == "PLAY_STATE":
                press(host, "PAUSE")
            return status not in ("PLAY_STATE", "BUFFERING_STATE") and time.time() - started > 2

    def insist():
        try:
            for _ in range(60):
                time.sleep(0.25)
                if done():
                    return
        except Exception as e:
            log("could not stop the speaker:", e)

    if not done():
        threading.Thread(target=insist, daemon=True).start()


def get_volume(host):
    return int(ET.fromstring(api(host, "/volume")).findtext("targetvolume") or 0)


def set_volume(host, volume):
    if volume not in range(0, 101):
        raise ValueError("invalid volume %r" % volume)
    api(host, "/volume", "<volume>%d</volume>" % volume)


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


def get_presets(host):
    root = ET.fromstring(api(host, "/presets"))
    slots = {i: {"id": i, "name": "", "url": "", "image": "", "other": "", "spotify": "", "updated": 0} for i in range(1, 7)}
    for p in root.findall("preset"):
        i = int(p.get("id", "0"))
        if i not in slots:
            continue
        name, url, image, source = parse_item(p.find("ContentItem"))
        slots[i]["image"] = image
        slots[i]["updated"] = int(p.get("updatedOn") or 0)
        if url is not None:
            slots[i].update(name=name, url=url, legacy=source == "legacy")
        else:
            item = p.find("ContentItem")
            uri, st = spotify_of(item), spotify_station(item) or {}
            slots[i].update(name=name or "?", other=source, spotify=spotify_link(item), native=source == "SPOTIFY")
            if uri:
                mode = st.get("mode") or spotify.get("modes", {}).get(uri)
                slots[i].update(mode=mode if mode in folgen.MODES else "continue",
                                episodes=bool(st.get("episodes", spotify.get("episodes", {}).get(uri, True))),
                                account=str(st.get("account", "")))
    return [slots[i] for i in range(1, 7)]


def store_preset(host, i, name, url, image):
    data = base64.urlsafe_b64encode(json.dumps(
        {"name": name, "imageUrl": image, "streamUrl": url}).encode()).decode()
    api(host, "/storePreset",
        '<preset id="%d"><ContentItem source="LOCAL_INTERNET_RADIO" type="stationurl" location=%s '
        'sourceAccount="" isPresetable="true"><itemName>%s</itemName>'
        "<containerArt>%s</containerArt></ContentItem></preset>"
        % (i, quoteattr(STATION + data), escape(name), escape(image)))


def save_preset(host, i, wanted):
    if i not in range(1, 7):
        raise ValueError("invalid preset number %r" % i)
    name = str(wanted.get("name", "")).strip()[:60]
    url = str(wanted.get("url", "")).strip()
    image = str(wanted.get("image", "")).strip()
    if wanted.get("spotify"):
        return save_spotify_preset(host, i, str(wanted["spotify"]), str(wanted.get("mode", "")), wanted.get("episodes"),
                                   wanted.get("me"))
    if not url:
        api(host, "/removePreset", '<preset id="%d"></preset>' % i)
        log("cleared preset", i)
        # The speaker only notes the time of a preset it stores. Storing one that is still there again,
        # unchanged, makes the clearing count as this speaker's latest change (see catch_up).
        for p in get_presets(host):
            if p["url"]:
                store_preset(host, p["id"], p["name"], p["url"], p["image"])
                break
        return
    if not url.lower().startswith(("http://", "https://")):
        raise Told("streamUrl", "Stream URL must start with http:// or https://")
    if not image.lower().startswith(("http://", "https://")):
        image = ""
    store_preset(host, i, name or "Preset %d" % i, url, image)
    log("stored preset", i, name, url)
    count_click(str(wanted.get("uuid", "")))


def sync_preset(source, i, wanted):
    """Store one preset on every other known speaker too. Returns the names of speakers that failed."""
    failed = []
    for sp in list(speakers.values()):
        if sp["host"] == source:
            continue
        try:
            save_preset(sp["host"], i, {k: v for k, v in wanted.items() if k != "uuid"})
        except Exception as e:
            log("sync to", sp["name"], "failed:", e)
            failed.append(sp["name"])
    return failed


def sync_all(source):
    """Make all six presets of every other speaker the same as on this one."""
    presets = {p["id"]: p for p in get_presets(source)}
    failed = set()
    for i in range(1, 7):
        if not presets[i]["other"]:  # something that is not a radio station cannot be copied, so it is left alone
            failed.update(sync_preset(source, i, presets[i]))
    return sorted(failed)


def catch_up():
    """Bring speakers that missed changes (they were switched off) back in line.

    A speaker only reports when its most recently changed preset was stored, so the one with the
    newest such time is taken as the truth and its presets are copied to those that differ.
    Returns (name of that speaker or "", names of speakers that failed).
    """
    found = {}
    for sp in list(speakers.values()):
        try:
            found[sp["id"]] = get_presets(sp["host"])
        except Exception:
            pass  # switched off, it is caught up another time
    newest = lambda sid: max(p["updated"] for p in found[sid])
    same = lambda a, b: a["other"] or (a["name"], a["url"], a["image"]) == (b["name"], b["url"], b["image"])
    if len(found) < 2 or not any(newest(sid) for sid in found):
        return "", []
    source = max(found, key=newest)
    copied, failed = False, set()
    for sid, presets in found.items():
        for a, b in zip(found[source], presets):
            if sid == source or same(a, b):
                continue
            try:
                save_preset(speakers[sid]["host"], a["id"], a)
                copied = True
            except Exception as e:
                log("catching up", speakers[sid]["name"], "failed:", e)
                failed.add(speakers[sid]["name"])
    if copied:
        log("caught up from", speakers[source]["name"])
    return (speakers[source]["name"] if copied else ""), sorted(failed)


SYNC_EVERY = 24 * 3600
sync_on = None  # the page's "Sync presets" switch; None until a page has told (it is kept in the browser)
changing = threading.Lock()  # one change of presets at a time


def keep_in_sync():
    """With sync on, catch speakers up once a day without the page being opened."""
    while True:
        time.sleep(SYNC_EVERY)
        if not sync_on:
            continue
        try:
            discover(["%s.1" % prefix for prefix in list(scanned)], force=True)
            with changing:
                catch_up()
        except Exception as e:
            log("background sync failed:", e)


def migrate_presets(host):
    """Rewrite presets in the old placeholder format so the speaker can play them itself."""
    for p in get_presets(host):
        if p.get("legacy"):
            store_preset(host, p["id"], p["name"], p["url"], p["image"])
            log("converted preset", p["id"], p["name"])


# ---------- Spotify ----------

# The stored login: user, name, since, hosts, "linked" once go-librespot holds the credential;
# "accounts" are household members who connected their own account to see their own library:
# key -> {"user", "name", "since"}. Speakers play with the first login only.
# "expired" once Spotify refuses it. The credential itself lives in go-librespot, not here.
# "places" is where each playlist was left: playlist -> {"start", "track", "ms", "heard"}.
# "modes" is what a preset plays when pressed: playlist -> "continue", "next" or "random"; "episodes" is
# whether next and random go by episode. A preset this service starts carries both itself.
spotify = {}
access = {"token": "", "until": 0.0}
primed = {}   # host -> when the speaker was last logged in
refused = {}  # host -> why that did not work the last time
watched = {}  # host -> the playlists and albums on its presets (set by spotify_keeper)
native = {}   # host -> those of them the speaker starts by itself, at the first track
begun = {}    # host -> {"uri", "at", "lock"} of the start this service last made on it
devices = {}  # host -> the speaker's name among Spotify's devices
current = {}  # host -> the preset playlist it plays right now
settle = {}   # host -> until when what it reports still belongs to before a jump
wake = threading.Event()
lock = threading.Lock()

try:
    with open(DATA) as f:
        spotify = json.load(f)
except (OSError, ValueError):
    pass


def keep():
    try:
        os.makedirs(os.path.dirname(DATA), exist_ok=True)
        with open(os.open(DATA + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(spotify, f)
        os.replace(DATA + ".new", DATA)
    except OSError as e:
        raise Told("spotifyData", "The Spotify login cannot be saved. Give this service a folder it can write to at %s."
                   % os.path.dirname(DATA), os.path.dirname(DATA))


def spotify_uri(text):
    m = SPOTIFY_LINK.search(text)
    return "spotify:%s:%s" % m.groups() if m else ""


def spotify_station(item):
    """What a Spotify preset stored as a station of this service carries ("spotify", "mode", "episodes"), else None.

    This service starts such a preset's playlist itself, where the preset is to go on.
    """
    loc = (item.get("location") or "") if item is not None else ""
    if STATION not in loc:
        return None
    try:
        st = decode_station(loc.split(STATION, 1)[1])
    except ValueError:
        return None
    return st if isinstance(st, dict) and spotify_uri(str(st.get("spotify", ""))) else None


def spotify_of(item):
    """spotify:playlist:… or spotify:album:… that a ContentItem of the speaker stands for, else ''."""
    if item is None:
        return ""
    st = spotify_station(item)
    if st:
        return spotify_uri(str(st["spotify"]))
    loc = item.get("location") or ""
    if item.get("source") != "SPOTIFY":
        return ""
    if loc.startswith("/playback/container/"):  # how the speaker itself writes it
        try:
            data = loc.rsplit("/", 1)[1]
            loc = base64.b64decode(data + "=" * (-len(data) % 4)).decode()
        except ValueError:
            return ""
    return spotify_uri(loc)


def spotify_link(item):
    """Address of the playlist or album a Spotify preset plays, else ''."""
    uri = spotify_of(item)
    return "https://open.spotify.com/%s/%s" % tuple(uri.split(":")[1:]) if uri else ""


def spotify_account(host):
    """(account, shown name) of the Spotify account the speaker plays with, else None."""
    ready = [(s.get("sourceAccount") or "", s.text or "")
             for s in ET.fromstring(api(host, "/sources")).findall("sourceItem")
             if s.get("source") == "SPOTIFY" and s.get("status") == "READY"]
    # "SpotifyConnectUserName" and the like stand for whoever is playing to the speaker
    ready.sort(key=lambda a: a[0].startswith("Spotify") and a[0].endswith("UserName"))
    return ready[0] if ready else None


def spotify_lookup(link):
    """Name and cover of the playlist or album behind a link, as Spotify tells anyone."""
    uri = spotify_uri(link)
    if not uri:
        raise Told("spotifyLink", "That is not a link to a Spotify playlist or album.")
    kind, sid = uri.split(":")[1:]
    link = "https://open.spotify.com/%s/%s" % (kind, sid)
    try:
        with urllib.request.urlopen("https://open.spotify.com/oembed?" + urllib.parse.urlencode({"url": link}), timeout=10) as r:
            found = json.load(r)
    except urllib.error.HTTPError:
        raise Told("spotifyLink", "That is not a link to a Spotify playlist or album.")
    return {"uri": uri, "kind": kind, "link": link, "name": str(found.get("title") or "Spotify")[:60],
            "image": str(found.get("thumbnail_url") or "")}


# Spotify's own best-known playlists, shown before anything is searched for.
FAMOUS = ("37i9dQZF1DXcBWIGoYBM5M", "37i9dQZF1DX0XUsuxWHRQd", "37i9dQZF1DWXRqgorJj26U", "37i9dQZF1DX4UtSsGT1Sbe",
          "37i9dQZF1DX4sWSpwq3LiO", "37i9dQZF1DX10zKzsJ2jva", "37i9dQZF1DX4dyzvuaRJ0n", "37i9dQZF1DX4WYpdgoIcn6",
          "37i9dQZF1DX1lVhptIYRda", "37i9dQZF1DWZeKCadgRdKQ", "37i9dQZF1DX4o1oenSJRJd", "37i9dQZF1DWWMOmoXKqHTD")
famous = {"at": 0.0, "found": []}


def spotify_famous():
    if time.time() - famous["at"] > 86400 or not famous["found"]:
        def look(sid):
            try:
                return dict(spotify_lookup("spotify:playlist:" + sid), by="Spotify")
            except Exception:
                return None
        with ThreadPoolExecutor(6) as pool:
            famous.update(at=time.time(), found=[f for f in pool.map(look, FAMOUS) if f])
    return famous["found"]


def account(key=""):
    """(go-librespot, Spotify user) of a household member's own account, or of the first login when
    that account is gone or none is named. A preset plays with the account of whoever set it."""
    known = spotify.get("accounts", {}).get(key) if key else None
    return (librespot.member(key), known["user"]) if known else (librespot.main, spotify.get("user", ""))


def spotify_library(engine=librespot.main):
    """The playlists and albums in the library of whoever is logged in, playlists first, in their own order."""
    with ThreadPoolExecutor(2) as pool:
        playlists, albums = pool.map(engine.library, ("playlists", "albums"))
    out = []
    for kind, items in (("playlist", playlists), ("album", albums)):
        for item in items:
            uri = spotify_uri(item.get("uri") or "")
            if not uri:
                continue
            owner = item.get("owner_username") or ""
            by = "Spotify" if owner == "spotify" else ", ".join(item.get("artist_names") or [])
            out.append({"uri": uri, "kind": kind, "link": "https://open.spotify.com/%s/%s" % tuple(uri.split(":")[1:]),
                        "name": str(item.get("name") or "")[:60], "image": item.get("image_url") or "", "by": by})
    return out


def spotify_recents(host):
    """The playlists and albums the speaker played last, newest first. It keeps that list itself."""
    out = {}
    for item in ET.fromstring(api(host, "/recents")).iter("contentItem"):
        uri = spotify_of(item)
        if uri and uri not in out:
            kind, sid = uri.split(":")[1:]
            out[uri] = {"uri": uri, "kind": kind, "link": "https://open.spotify.com/%s/%s" % (kind, sid),
                        "name": (item.findtext("itemName") or "Spotify")[:60], "image": "", "by": "", "recent": True}
    return list(out.values())[:8]


def own_library(key):
    """The library of a household member who connected their own Spotify account, or None when that is gone."""
    if key not in spotify.get("accounts", {}):
        return None
    engine = librespot.member(key)
    try:
        if engine.start():
            for _ in range(25):  # it logs in a moment after it has started
                if engine.username():
                    return spotify_library(engine)
                time.sleep(0.2)
    except Exception as e:
        log("could not read the library of", spotify["accounts"][key]["name"], e)
    return None


def spotify_find(q, host=None, me=""):
    """What the Spotify tab lists: what the speaker played last, then the library of whoever is
    logged in (of the household member `me`, if they connected their own account), else the
    well-known playlists.

    q narrows the list down by name, or is the link of the one playlist or album wanted.
    """
    mine = None
    if spotify_uri(q):
        found = [spotify_lookup(q)]
    else:
        found = []
        if host:
            try:
                found = spotify_recents(host)
            except Exception as e:
                log("could not read what the speaker played last:", e)
        mine = own_library(me) if me and linked() else None
        library = mine if mine is not None else spotify_library() if linked() else spotify_famous()
        found += [f for f in library if f["uri"] not in {r["uri"] for r in found}]
        found = [dict(f) for f in found if q.lower() in f["name"].lower()]

    def fill(f):
        if not f["image"]:  # a playlist without a cover of its own
            try:
                f["image"] = spotify_lookup(f["uri"])["image"]
            except Exception:
                pass
        return len(spotify_folgen(f["uri"]))
    with ThreadPoolExecutor(6) as pool:
        for item, n in zip(found, pool.map(fill, found)):
            item["folgen"] = n
    return {"found": found, "me": me if me in spotify.get("accounts", {}) else ""}


listed = {}  # playlist or album -> (when read, its tracks, whether more than the first 100 were asked for)


def spotify_shown(uri):
    """The first 100 tracks, as Spotify shows them to anyone, without those it does not play in this country."""
    req = urllib.request.Request("https://open.spotify.com/embed/%s/%s" % tuple(uri.split(":")[1:]),
                                 headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.read().decode("utf-8", "replace"), re.S)
    entity = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    return [{"name": t.get("title") or "", "uri": t.get("uri") or "", "ms": t.get("duration") or 0}
            for t in entity.get("trackList") or [] if t.get("isPlayable", True)]


def spotify_tracks(uri, whole=False, engine=librespot.main):
    """The tracks of a playlist or album: all of them with whole, which takes the login, else the first 100."""
    had = listed.get(uri)
    if had and time.time() - had[0] < 6 * 3600 and (had[2] or not whole):
        return had[1]
    tracks = None
    if whole and linked():
        try:
            every = engine.tracks(uri)
            # That list has the tracks this country may not hear too, which the speaker skips: a preset
            # then starts further down. What Spotify shows to anyone leaves them out, for the first 100.
            try:
                shown = spotify_shown(uri)
            except OSError:
                shown = spotify_shown(uri)  # that page times out now and then
            last = listed_at(every, shown[-1]["uri"], shown[-1]["name"]) if shown else -1
            heard = {t["uri"] for t in shown} | {t["name"] for t in shown}
            tracks = [t for i, t in enumerate(every) if i > last or t["uri"] in heard or t["name"] in heard]
        except Told:
            raise
        except Exception as e:
            log("Spotify does not list", uri, "(%s), taking its first 100 tracks" % e)
    if tracks is None:
        tracks = spotify_shown(uri)
    listed[uri] = (time.time(), tracks, whole or len(tracks) < 100)
    return tracks


def spotify_folgen(uri, whole=False, engine=librespot.main):
    try:
        return folgen.detect(spotify_tracks(uri, whole, engine))
    except Exception:
        return []


def listed_at(tracks, track, name):
    """Where in tracks the speaker is, or -1. It may play a track under another address than the playlist has."""
    for same in (lambda t: t["uri"] == track, lambda t: name and t["name"] == name):
        at = next((i for i, t in enumerate(tracks) if same(t)), -1)
        if at >= 0:
            return at
    return -1


def start_at(uri, mode, place, episodes=True, engine=librespot.main):
    """(track, ms) a pressed preset starts with; the track is None for the playlist's first.

    Without episodes, or when the playlist is not made of them, it is taken track by track: the next
    one, or a random one.
    """
    tracks = spotify_tracks(uri, True, engine)
    uris = [t["uri"] for t in tracks]
    found = episodes and folgen.detect(tracks) or [{"start": i, "end": i + 1} for i in range(len(tracks))]
    left = listed_at(tracks, place.get("track"), place.get("name"))
    state = {"uri": uris[left] if left >= 0 else None, "ms": place.get("ms", 0), "heard": place.get("heard", [])}
    i, ms = folgen.start(found, uris, mode, state)
    place["heard"] = state["heard"]
    return (uris[i] if i else None), ms


def folge(uri, mode, track, name, place):
    """(track, ms) a preset the speaker has started by itself is moved to, or None when it is not at its first track."""
    if listed_at(spotify_tracks(uri, True), track, name) != 0:
        return None
    to, ms = start_at(uri, mode, place, spotify.get("episodes", {}).get(uri, True))
    return to or track, ms  # at its first track the speaker is there already


def save_spotify_preset(host, i, link, mode="", episodes=None, me=None):
    """me: the household member's account it is to play with, "" for the first login; None leaves it as it is."""
    uri = spotify_uri(link)
    if me is None:
        me = next((p.get("account", "") for p in get_presets(host) if p["id"] == i and spotify_uri(p["spotify"]) == uri), "")
    if me not in spotify.get("accounts", {}):
        me = ""
    try:
        found = spotify_lookup(link)
    except Told:
        # a private playlist: Spotify tells nobody about it but its owner
        found = next((f for f in spotify_library(account(me)[0]) if f["uri"] == uri), None) if me else None
        if not found:
            raise
    if mode not in folgen.MODES:
        mode = spotify.get("modes", {}).get(uri, "continue")
    if episodes is None:
        episodes = spotify.get("episodes", {}).get(uri, True)
    if linked():  # kept here too, for a preset the speaker starts by itself
        with lock:
            spotify.setdefault("modes", {})[uri] = mode
            spotify.setdefault("episodes", {})[uri] = bool(episodes)
            keep()
    store_spotify(host, i, found["name"], uri, found["image"], linked() and setup_state(host)["ok"], mode, bool(episodes), me)
    log("stored preset", i, found["name"], found["uri"])
    wake.set()


def store_spotify(host, i, name, uri, image, ours, mode="continue", episodes=True, me=""):
    """Store a playlist or album on a preset: as a station of this service (ours), which then starts it
    where the preset is to go on, or as the speaker's own Spotify item, which it starts at the first track."""
    if ours:
        data = base64.urlsafe_b64encode(json.dumps(
            dict({"name": name, "imageUrl": image, "spotify": uri, "mode": mode, "episodes": episodes},
                 **({"account": me} if me else {}))).encode()).decode()
        return api(host, "/storePreset",
                   '<preset id="%d"><ContentItem source="LOCAL_INTERNET_RADIO" type="stationurl" location=%s '
                   'sourceAccount="" isPresetable="true"><itemName>%s</itemName>'
                   "<containerArt>%s</containerArt></ContentItem></preset>"
                   % (i, quoteattr(STATION + data), escape(name), escape(image)))
    has = spotify_account(host)
    if not has and linked():
        speaker_login(host)
        has = spotify_account(host)
    if not has:
        raise Told("spotifyAccount", "This speaker has no Spotify account. Play something to it from the Spotify app, then try again.")
    api(host, "/storePreset",
        '<preset id="%d"><ContentItem source="SPOTIFY" type="uri" location=%s sourceAccount=%s '
        'isPresetable="true"><itemName>%s</itemName><containerArt>%s</containerArt></ContentItem></preset>'
        % (i, quoteattr(uri), quoteattr(has[0]), escape(name), escape(image)))


def restore_spotify(host, ours):
    """Store the speaker's Spotify presets the other way: as stations of this service, or as its own items."""
    for p in get_presets(host):
        if p["spotify"] and p["native"] == ours:
            store_spotify(host, p["id"], p["name"], spotify_uri(p["spotify"]), p["image"], ours, p["mode"], p["episodes"],
                          p.get("account", ""))
            log("preset", p["id"], "on", host, "is now", "started by this service" if ours else "the speaker's own Spotify item")


def linked():
    """Whether someone has logged in to Spotify. The credential itself lives in go-librespot."""
    return bool(spotify.get("linked"))


joining = {}  # key -> name of a household member whose login is under way


def spotify_pair(name, member):
    """Start a Spotify login and return {"id", "url", "code"}: the address at Spotify where it is confirmed.

    It goes through the bundled go-librespot and Spotify's own client, so there is no app to register.
    The first login is the account the speakers play with (id ""). With member, someone else in the
    household connects their own account, to see their own library on the page.
    """
    key = os.urandom(6).hex() if member and linked() else ""
    engine = librespot.member(key) if key else librespot.main
    pair = engine.pairing() if engine.start() else None
    if not pair and not key and engine.start():  # it still holds a login: one that ran out, or one this service lost track of
        engine.logout()
        with lock:
            spotify.pop("linked", None)
            keep()
        pair = engine.pairing() if engine.start() else None
    if not pair:
        if key:
            engine.forget()
        raise Told("spotifyHelper", "The Spotify login is not available: go-librespot is not running.")
    with lock:
        if key:
            joining[key] = name
        else:
            spotify["pairing"] = name or True
    return dict(pair, id=key)


def spotify_paired(key):
    """How a login started with spotify_pair stands: {"done", "id", "name"}, and until it is done "url" and "code"."""
    if not key:
        if not linked():
            spotify_finish()
        if linked():
            return {"done": True, "id": "", "name": spotify.get("name", "")}
        engine = librespot.main
    else:
        known = spotify.get("accounts", {}).get(key)
        if known:
            return {"done": True, "id": key, "name": known["name"]}
        if key not in joining:
            raise Told("spotifyGone", "That Spotify login was not started here. Start it again.")
        engine = librespot.member(key)
        user = engine.username()
        if user:
            with lock:
                name = joining.pop(key, "") or user
                accounts = spotify.setdefault("accounts", {})
                # the same account again, from another phone: no second process for it
                same = "" if user == spotify.get("user") else next((k for k, a in accounts.items() if a["user"] == user), None)
                if same is None:
                    accounts[key] = {"user": user, "name": name, "since": time.time()}
                    same = key
                keep()
            if same != key:
                engine.forget()
            log("Spotify library of", name, "connected")
            return {"done": True, "id": same, "name": accounts[same]["name"] if same else spotify.get("name", "")}
    if not engine.alive():  # the code ran out, and go-librespot ended with it
        engine.start()
    return dict(engine.pairing() or {}, done=False, id=key)


def spotify_forget(key):
    """Remove a household member's own Spotify account from this service."""
    with lock:
        gone = spotify.get("accounts", {}).pop(key, None)
        joining.pop(key, None)
        keep()
    try:
        librespot.member(key).forget()
    except ValueError:
        pass
    if gone:
        log("Spotify library of", gone["name"], "removed")


def spotify_free():
    """Whether the account just logged in is a free one, which a speaker cannot play with. Unknown counts as not."""
    try:
        req = urllib.request.Request("https://spclient.wg.spotify.com/melody/v1/product_state?market=from_token",
                                     headers={"Authorization": "Bearer " + librespot.token()})
        with urllib.request.urlopen(req, timeout=10) as r:
            return str(json.loads(r.read()).get("product", "")).lower() in ("free", "open")
    except Exception as e:
        log("could not ask Spotify for the kind of account:", e)
        return False


def spotify_finish():
    """Take over the login once go-librespot has it: the account the speakers play with."""
    me = librespot.username()
    if not me:
        return
    if spotify_free():
        librespot.logout()
        with lock:
            spotify.pop("pairing", None)
        log("Spotify login refused: a free account")
        raise Told("spotifyPremium", "This Spotify account has no Premium. The speaker can only play with a Premium account.")
    with lock:
        kept = {k: spotify.get(k, {}) for k in ("places", "modes", "episodes", "accounts")}
        hosts, name = spotify.get("hosts", []), spotify.get("pairing")
        spotify.clear()
        spotify.update(kept, user=me, name=name if isinstance(name, str) and name else me, since=time.time(),
                       hosts=hosts, linked=True)
        access.update(token="", until=0.0)
        keep()
    log("Spotify login stored for", spotify["name"])
    primed.clear()
    wake.set()


member_access = {}  # household member's key -> (token, until)


def spotify_access(key=""):
    """A fresh Spotify access token, minted by go-librespot from the stored credential."""
    if key:
        had = member_access.get(key)
        if not had or time.time() > had[1]:
            had = member_access[key] = (account(key)[0].token(), time.time() + 3000)
        return had[0]
    with lock:
        if access["token"] and time.time() < access["until"]:
            return access["token"]
        try:
            tok = librespot.token()
        except Exception as e:
            log("Spotify no longer accepts the stored login:", e)
            spotify["expired"] = True
            spotify.pop("linked", None)
            keep()
            raise Told("spotifyDenied", "Spotify did not allow the login: %s" % e, str(e))
        access.update(token=tok, until=time.time() + 3000)  # tokens last ~1h; refresh well ahead
        return tok


def zc(host, fields=None):
    """The speaker's Spotify Connect port: its state, or with fields a command."""
    req = urllib.request.Request("http://%s:8200/zc%s" % (host, "" if fields else "?action=getInfo"),
                                 data=urllib.parse.urlencode(fields).encode() if fields else None)
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.load(r)


logging_in = threading.Lock()
logged = {}  # host -> the Spotify user it was last handed


def speaker_login(host, key=""):
    """Hand the speaker a stored Spotify login, as the Spotify app does when the speaker is picked there:
    that of the first login, or of the household member whose preset was pressed."""
    user = account(key)[1]
    with logging_in:
        if time.time() - primed.get(host, 0) < 10 and logged.get(host) == user:
            return  # the keeper and a pressed preset want it at the same moment
        primed[host], logged[host] = time.time(), user
    done = zc(host, {"action": "addUser", "userName": user, "blob": spotify_access(key if user != spotify.get("user") else ""),
                     "clientKey": "", "tokenType": "accesstoken"})
    if done.get("status") != 101:
        raise ValueError("the speaker refused the Spotify login (%s %s)" % (done.get("status"), done.get("statusString")))
    time.sleep(2)
    if not zc(host).get("activeUser"):
        raise ValueError("the speaker did not take over the Spotify login")
    primed[host] = time.time()
    refused.pop(host, None)
    log("logged speaker", host, "in to Spotify as", user)


def spotify_keeper():
    """Keep speakers that have a Spotify preset logged in; they forget the login when they restart."""
    while True:
        wake.wait(30)
        wake.clear()
        if not linked():
            continue
        hosts = sorted({sp["host"] for sp in speakers.values()} | set(spotify.get("hosts", [])))
        mine = []
        for host in hosts:
            try:
                presets = [p for p in get_presets(host) if p["spotify"]]
                if any(p["native"] for p in presets) and setup_state(host)["ok"]:
                    restore_spotify(host, True)
                    presets = [p for p in get_presets(host) if p["spotify"]]
                uris = {spotify_uri(p["spotify"]) for p in presets}
                if not uris:
                    watched.pop(host, None)
                    continue
                watched[host] = uris
                native[host] = {spotify_uri(p["spotify"]) for p in presets if p["native"]}
                mine.append(host)
                for p in presets:  # read ahead: a pressed preset must not wait for it
                    spotify_folgen(spotify_uri(p["spotify"]), True, account(p.get("account", ""))[0])
                user = zc(host).get("activeUser")
                playing = ET.fromstring(api(host, "/now_playing")).get("source") == "SPOTIFY"
                # the login handed over lasts an hour; renew it while nothing is playing
                ours = {spotify["user"]: ""}
                ours.update({a["user"]: key for key, a in spotify.get("accounts", {}).items()})
                if not user or (user in ours and not playing and time.time() - primed.get(host, 0) > 2700):
                    try:
                        speaker_login(host, ours.get(user, ""))
                    except (urllib.error.HTTPError, ConnectionError):
                        if not user:
                            raise
                        primed[host] = time.time()  # it turns down a login it still has
            except Told:
                break
            except Exception as e:
                if refused.get(host) != str(e):
                    log("Spotify login on", host, "failed:", e)
                refused[host] = str(e)
                primed.pop(host, None)
        if mine != spotify.get("hosts", []) and all(h in mine for h in spotify.get("hosts", [])):
            spotify["hosts"] = mine
            try:
                keep()
            except ValueError:
                pass


def jump(host, uri, track, ms):
    """Move the speaker to a track of the playlist it plays, and to a place in it.

    Spotify's web API refuses this login, so the speaker is told the way the Spotify app tells it.
    """
    device = zc(host)["deviceID"]
    librespot.command(device, "play", uri=uri, skip_to_uri=track)
    for _ in range(40):  # a place can only be set once the speaker is at the track
        time.sleep(0.2)
        if ET.fromstring(api(host, "/now_playing")).findtext("trackID") == track:
            break
    # also at its beginning: the speaker starts a track where it was last moved to in another
    librespot.command(device, "seek_to", position=ms)


def pressed(client, uri):
    """The speaker a pressed preset's request came from."""
    hosts = [sp["host"] for sp in speakers.values()]
    if client in hosts or not hosts:
        return client
    # behind address translation (Docker Desktop) every speaker has the same, unknown address
    having = [h for h in hosts if uri in watched.get(h, ())]
    return hosts[0] if len(hosts) == 1 else having[0] if having else client


def begin(host, uri, mode, episodes, key=""):
    """Start a preset's playlist on the speaker, where the preset is to go on: at the track, and moved
    to the place while it still loads.

    One start at a time per speaker, and only the latest press counts: the speaker's Spotify player
    stops answering when two starts reach it at once.
    """
    was = begun.get(host)
    if was and was["uri"] == uri and time.time() - was["at"] < 5:
        return  # the speaker asks twice now and then
    mine = begun[host] = {"uri": uri, "at": time.time(), "lock": was["lock"] if was else threading.Lock()}
    settle[host] = time.time() + 30
    current[host] = uri
    engine, user = account(key)
    place = spotify.setdefault("places", {}).setdefault(uri, {})
    found, chosen = [], dict(place)  # what was heard is only noted once the choice is played

    def choose():
        try:
            found.append(start_at(uri, mode, chosen, episodes, engine))
        except Exception as e:
            log("could not read the tracks of", uri, e)
    # a long playlist that is not read yet takes half a minute; the press does not wait for that
    worker = threading.Thread(target=choose, daemon=True)
    worker.start()
    worker.join(4)
    track, ms = found[0] if found else (place.get("track"), place.get("ms", 0))
    with mine["lock"]:
        if begun[host] is not mine:
            return  # pressed again meanwhile
        try:
            try:
                info = zc(host)
                devices[host] = info["deviceID"]
                if info.get("activeUser") != user:  # nobody, another preset's account, or someone's phone
                    speaker_login(host, key)
            except OSError:
                if host not in devices:
                    raise
            fields = dict({"uri": uri}, **({"skip_to_uri": track} if track else {}))
            for left in range(7, -1, -1):
                try:
                    engine.command(devices[host], "play", **fields)
                    break
                except OSError:  # Spotify takes a moment to list a speaker that was just logged in
                    if not left:
                        raise
                    time.sleep(1)
            # The place is set at a track's beginning too: the speaker starts a track where it was last
            # moved to in another. It can only be set once the speaker has the track, and is set while
            # that is still loading, so that nothing of another place is heard. (Loading it paused first
            # does not help: while a station plays, the speaker mostly stays there until told to play.)
            for _ in range(80):
                now = ET.fromstring(api(host, "/now_playing"))
                if now.get("source") == "SPOTIFY" and now.findtext("trackID"):
                    break
                time.sleep(0.1)
            engine.command(devices[host], "seek_to", position=ms)
            if found:
                place.update(heard=chosen.get("heard", []), **({"track": track, "name": "", "ms": ms} if track else {}))
            log("preset on", host, "starts", uri, "at", track or "its first track", "%d s in (%s)" % (ms // 1000, mode))
        except Exception as e:
            log("could not start", uri, "on", host, e)
        time.sleep(1.5)  # the speaker is left alone for a moment before the next start
        settle[host] = time.time() + 3


def resume(host):
    """Note where a preset's playlist is, and when the preset is started again, go on from there.

    The speaker always starts a preset at its first track, and that is how a start by preset is told
    from one in the Spotify app, where any track may have been picked and must be left alone.
    """
    now = ET.fromstring(api(host, "/now_playing"))
    uri = spotify_of(now.find("ContentItem")) if now.get("source") == "SPOTIFY" else ""
    track, name = now.findtext("trackID") or "", now.findtext("track") or ""
    places = spotify.setdefault("places", {})
    started = begun.get(host, {}).get("uri") == uri  # by this service, whatever the keeper has read so far
    if uri not in watched.get(host, ()) and not started or not track:
        if current.pop(host, None):
            wake.set()  # the speaker drops its login when it stops playing Spotify
            with lock:
                keep()
        return
    if now.findtext("playStatus") != "PLAY_STATE" or time.time() < settle.get(host, 0):
        return
    seconds = int(now.findtext("time") or 0)
    if started or uri not in native.get(host, ()):  # started by this service (begin): nothing to move
        current[host] = uri
        places.setdefault(uri, {}).update(track=track, name=name, ms=max(0, seconds - 3) * 1000)
        return
    place = places.get(uri)
    mode = spotify.get("modes", {}).get(uri, "continue")
    # pressed again while it plays: back at its first track, and another episode is wanted
    again = False
    if mode != "continue" and seconds <= 15 and current.get(host) == uri:
        if place:
            again = track == place.get("start") and (place["track"] != track or place["ms"] > 20000)
        else:  # nothing noted yet, as after this service was restarted
            try:
                again = listed_at(spotify_tracks(uri, True), track, name) == 0
            except Exception:
                pass
    if current.get(host) != uri or again:  # just started
        current[host] = uri
        if seconds > 15:
            return
        to, fresh = None, dict(place or {})
        if mode != "continue":
            try:
                to = folge(uri, mode, track, name, fresh)
            except Exception as e:
                log("could not read the episodes of", uri, e)
        if to:
            places[uri] = dict(fresh, start=track, track=to[0], name="", ms=to[1])
        elif place and place.get("start") == track and (place["track"] != track or place["ms"] > 20000):
            to = place["track"], place["ms"]
        else:
            places[uri] = {"start": track, "track": track, "ms": 0}
        if to and to != (track, 0):
            settle[host] = time.time() + 16
            try:
                jump(host, uri, to[0], to[1])
                settle[host] = time.time() + 8
                log("preset on", host, "goes on with", to[0], "(%s)" % mode)
            except Exception as e:
                log("could not go on in", uri, "at", to[0], e)
                places.pop(uri, None)
        return
    if place:
        place.update(track=track, name=name, ms=max(0, seconds - 3) * 1000)


def spotify_resumer():
    while True:
        time.sleep(1)  # until a press is seen, the speaker plays the preset's first track
        if not linked():
            continue
        for host in list(watched):
            try:
                resume(host)
            except Exception:
                pass  # switched off, or busy starting


# ---------- speaker service console (port 17000) ----------

def console(host, *commands):
    out = []
    with socket.create_connection((host, 17000), timeout=8) as s:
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


def speaker_config(host):
    return dict(re.findall(r'(\w+) \{\s*text: "?([^"\n]*)"?', console(host, "getpdo CurrentSystemConfiguration")[0]))


def is_ours(base):
    """Does this address lead back to this very service? None if that cannot be told from here."""
    try:
        with urllib.request.urlopen(base + "/api/ping", timeout=3) as r:
            return json.load(r).get("instance") == INSTANCE
    except (urllib.error.HTTPError, ValueError):
        return False  # something else answers there
    except Exception:
        return None


setup_cache = {}  # host -> {"at", "ok", "base", "ours"}
STARTED = time.time()
heard = {}     # address -> when a request of a speaker last arrived from it
rebooted = {}  # speaker address -> when "Connect speaker" last restarted it


def setup_state(host):
    """Where the speaker looks up its stations and whether that is here (asked at most every 30 s)."""
    cached = setup_cache.get(host)
    if cached and time.time() - cached["at"] < 30:
        return cached
    try:
        url = speaker_config(host).get("bmxRegistryUrl", "")
    except Exception as e:
        log("could not read the speaker's configuration:", e)
        return cached or {"at": 0.0, "ok": False, "base": "", "ours": None}
    base = url[:-len(REGISTRY)] if url.startswith("http://") and url.endswith(REGISTRY) else ""
    ours = is_ours(base) if base else False
    ok = base == PUBLIC_URL if PUBLIC_URL else ours is not False
    setup_cache[host] = {"at": time.time(), "ok": ok, "base": base if ok else "", "ours": ours}
    return setup_cache[host]


def reaches(host, ours):
    """Do the speaker's requests arrive here? None while that cannot be told.

    ours: whether the address the speaker uses answers from here (is_ours).
    """
    # behind address translation (Docker Desktop) every speaker has the same, unknown address
    known = {sp["host"] for sp in speakers.values()}
    last = max([at for addr, at in heard.items() if addr == host or addr not in known], default=0)
    now, since = time.time(), rebooted.get(host, 0)
    if last < since:  # it asks for the registry when it starts
        return False if now - since > 180 else None
    if ours is None and now - max(last, STARTED) > 3900:  # and again every hour (askAgainAfter)
        return False
    return True if last else None


def set_up(host, base):
    """Point the speaker's station registry at this service and reboot it."""
    cfg = speaker_config(host)
    target = base + REGISTRY
    if cfg.get("bmxRegistryUrl") == target:
        return False
    for key in ("margeServerUrl", "swUpdateUrl"):
        if not cfg.get(key):
            raise ValueError("speaker did not report its %s" % key)
    # "envswitch boseurls set" is what makes the new value survive the reboot; it is
    # given the two addresses the speaker already has, so nothing else changes.
    console(host, "sys configuration bmxRegistryUrl " + target,
            "envswitch boseurls set %s %s" % (cfg["margeServerUrl"], cfg["swUpdateUrl"]))
    if speaker_config(host).get("bmxRegistryUrl") != target:
        raise ValueError("speaker did not accept the new address")
    log("speaker", host, "now looks up stations at", target, "(was %s) - rebooting it" % cfg.get("bmxRegistryUrl"))
    try:
        migrate_presets(host)
    except Exception as e:
        log("could not convert old presets:", e)
    try:
        console(host, "sys reboot")
    except OSError:
        pass
    rebooted[host] = time.time()
    setup_cache.pop(host, None)
    return True


# ---------- what the speaker asks for ----------

def registry(base):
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


def allowed(url, client):
    """Only stations stored on a speaker (and, in relay(), recent search results) are served, so this is no open relay."""
    if lan_prefix(client) and not any(sp["host"] == client for sp in speakers.values()):
        probe(client)
    if not speakers:
        return True  # no speaker is known yet (e.g. right after a restart): nothing to check against
    for sp in sorted(speakers.values(), key=lambda sp: sp["host"] != client):
        try:
            if any(p["url"] == url for p in get_presets(sp["host"])):
                return True
        except Exception:
            pass
    return False


def station(data, base, client):
    """Answer to the speaker's request for a preset's stream."""
    st = decode_station(data)
    uri = spotify_uri(str(st.get("spotify", "")))
    if uri:
        if not linked():
            raise LookupError("nobody is logged in to Spotify")
        mode = st.get("mode") if st.get("mode") in folgen.MODES else "continue"
        threading.Thread(target=begin, args=(pressed(client, uri), uri, mode, bool(st.get("episodes", True)),
                                             str(st.get("account", ""))),
                         daemon=True).start()
        url = base + SILENCE  # until the speaker has switched to Spotify
    else:
        if not allowed(st["streamUrl"], client):
            raise LookupError("station is not one of the presets")
        url = "%s/stream/%s" % (base, base64.urlsafe_b64encode(st["streamUrl"].encode()).decode().rstrip("="))
    stream = {"hasPlaylist": True, "isRealtime": True, "maxTimeout": 60, "bufferingTimeout": 20,
              "connectingTimeout": 10, "streamUrl": url, "_links": {}}
    log("preset selected on", client + ":", st.get("name", ""))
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


def check_presets(host):
    radio = [p for p in get_presets(host) if p["url"]]
    with ThreadPoolExecutor(6) as pool:
        errors = list(pool.map(check_stream, [p["url"] for p in radio]))
    return {str(p["id"]): {"url": p["url"], "error": e} for p, e in zip(radio, errors)}


# ---------- home screen icon ----------

def icon(size):
    """PNG of the page's speaker: six keys, one of them lit, above a dotted grille with the volume dot."""
    if size in drawn:
        return drawn[size]
    body, strip, key, hole, lit = (bytes.fromhex(c) for c in ("24566F", "2F6683", "8FB4CC", "12303F", "F28C28"))
    # the body fills the whole icon, and everything else stays inside the circle launchers crop to
    shapes = [(.19, .21, .81, .60, .06, strip)]  # left, top, right, bottom, radius, colour
    for n in range(6):
        x, y = .22 + n % 3 * .195, .24 + n // 3 * .175
        shapes.append((x, y, x + .17, y + .15, .03, lit if n == 0 else key))
    for row in range(3):
        for col in range(9):
            x, y, on = .228 + col * .068, .67 + row * .055, (row, col) == (1, 3)
            r = .019 if on else .013
            shapes.append((x - r, y - r, x + r, y + r, r, lit if on else hole))
    rows = [[body] * size for _ in range(size)]
    for left, top, right, bottom, radius, colour in shapes:
        left, top, right, bottom, radius = (v * size for v in (left, top, right, bottom, radius))
        cx, cy, hx, hy = (left + right) / 2, (top + bottom) / 2, (right - left) / 2 - radius, (bottom - top) / 2 - radius
        for y in range(max(0, int(top) - 1), min(size, int(bottom) + 2)):
            for x in range(max(0, int(left) - 1), min(size, int(right) + 2)):
                # distance to the rounded rectangle's edge gives a soft, one pixel wide border
                dx, dy = max(abs(x + .5 - cx) - hx, 0), max(abs(y + .5 - cy) - hy, 0)
                cover = min(1, max(0, radius - (dx * dx + dy * dy) ** .5 + .5))
                if cover:
                    rows[y][x] = bytes(round(o + (c - o) * cover) for o, c in zip(rows[y][x], colour))
    raw = b"".join(b"\0" + b"".join(row) for row in rows)

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    drawn[size] = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
                   + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    return drawn[size]


drawn = {}
ICONS = {"/icon-192.png": 192, "/icon-512.png": 512, "/apple-touch-icon.png": 180}
MANIFEST = {"name": "SoundTouch presets", "short_name": "SoundTouch", "start_url": "/",
            "display": "standalone", "background_color": "#163B50", "theme_color": "#163B50",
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


def fold(text):
    """Lower case without accents, and ae/oe/ue like a/o/u, so that "oe3" finds "Ö3"."""
    text = unicodedata.normalize("NFKD", text.lower().replace("ß", "ss"))
    return re.sub(r"([aou])e", r"\1", "".join(c for c in text if not unicodedata.combining(c)))


GENERIC = {"radio", "fm", "the"}  # too common to fetch candidates by
QUALITY = re.compile(r"\(.*?\)|\b(hq|hd|hls|aac\+?|mp3|ogg|flac|\d+\s*k(bps|bit/s|b)?)\b")
found_before = {}
previews = {}  # stream URLs the search handed out, by time: the page may listen to these through the relay for an hour


def stations(**params):
    """One station query, most clicked first; answers are kept for ten minutes because every typed letter asks again."""
    path = "/json/stations/search?" + urllib.parse.urlencode(
        dict(params, hidebroken="true", order="clickcount", reverse="true", limit=100))
    kept = found_before.get(path)
    if kept and time.time() - kept[0] < 600:
        return kept[1]
    if len(found_before) > 300:
        found_before.clear()
    found = radio_browser(path)
    found_before[path] = (time.time(), found)
    return found


def search_stations(query, country):
    words = re.findall(r"\w+", query.lower())
    if not words:
        found = stations(countrycode=country) if country else stations()
        ranked = [(0, s) for s in found]
    else:
        # the service only finds a phrase as typed, in the name; so candidates are fetched by one word,
        # in names and tags, and the other words are matched here in any order
        word = max([w for w in words if w not in GENERIC] or words, key=len)
        asks = [{"name": word}, {"tag": word}]
        if fold(word) != word:
            asks.append({"name": fold(word)})
        if country:
            asks += [dict(a, countrycode=country) for a in asks]
        with ThreadPoolExecutor(len(asks)) as pool:
            found = [s for part in pool.map(lambda a: stations(**a), asks) for s in part]
        wanted = [fold(w) for w in words]
        ranked = []
        for s in found:
            name = QUALITY.sub("", fold(s.get("name", "")))  # the 3 of "swr 3" is not the one in "mp3"
            name += " " + re.sub(r"\W+", "", name)  # "krone hit" finds "Kronehit" and the other way round
            if all(w in name + " " + fold(s.get("tags", "")) for w in wanted):
                ranked.append((not all(w in name for w in wanted), s))
    ranked.sort(key=lambda r: (bool(query and country) and r[1].get("countrycode") != country, r[0],
                               -r[1].get("clickcount", 0)))
    # a station is listed once per stream it offers: the most clicked one stands for all of them
    out = {}
    for _, s in ranked:
        if s.get("hls") == 1:
            continue
        key = (re.sub(r"\W+", "", QUALITY.sub("", fold(s.get("name", "")))), s.get("countrycode", ""))
        if key in out:
            out[key]["image"] = out[key]["image"] or s.get("favicon", "")
            continue
        out[key] = {"name": s.get("name", "").strip(), "url": s.get("url_resolved") or s.get("url", ""),
                    "image": s.get("favicon", ""), "codec": s.get("codec", ""),
                    "bitrate": s.get("bitrate", 0), "country": s.get("countrycode", ""),
                    "tags": [t.strip() for t in s.get("tags", "").split(",") if t.strip()][:8],
                    "votes": s.get("votes", 0), "uuid": s.get("stationuuid", "")}
    result = list(out.values())[:60]
    if len(previews) > 5000:
        for url in [u for u, at in previews.items() if time.time() - at > 3600]:
            del previews[url]
    previews.update((s["url"], time.time()) for s in result)
    return result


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

    def unreachable(self, e):
        self.reply(502, {"error": "Speaker not reachable: %s" % e, "code": "unreachable", "detail": str(e)})

    def query(self):
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

    def client(self):
        return self.client_address[0]

    def base(self):
        """Address of this service as the caller reached it, if a speaker could use it too."""
        if PUBLIC_URL:
            return PUBLIC_URL
        if any(self.headers.get(h) for h in ("X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto",
                                             "X-Real-IP", "Forwarded", "Via")):
            return ""  # behind a reverse proxy
        host = self.headers.get("Host", "")
        return "http://" + host if lan_prefix(host.split(":")[0]) else ""

    def speaker(self):
        """The speaker this request is about; looks for speakers when none is known."""
        q = self.query()
        hints = [self.headers.get("Host", "").split(":")[0], self.client(),
                 (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()]
        discover(hints, force="scan" in q or not speakers)
        wanted = q.get("speaker", [""])[0]
        if wanted in speakers:
            return speakers[wanted]
        return min(speakers.values(), key=lambda sp: (sp["name"].lower(), sp["id"])) if speakers else None

    def state(self):
        sp = self.speaker()
        out = {"speakers": sorted(({"id": s["id"], "name": s["name"], "type": s["type"]} for s in speakers.values()),
                                  key=lambda s: (s["name"].lower(), s["id"])),
               "country": COUNTRY, "sync": sync_on, "presets": []}
        if not sp:
            return out
        try:
            presets = get_presets(sp["host"])
        except OSError:
            # moved to another address? look again, once
            speakers.pop(sp["id"], None)
            discover([sp["host"]], force=True)
            sp = speakers.get(sp["id"])
            if not sp:
                raise
            presets = get_presets(sp["host"])
        setup = setup_state(sp["host"])
        try:
            out["volume"] = get_volume(sp["host"])
        except (OSError, ValueError, ET.ParseError):
            out["volume"] = None
        try:
            out["playing"] = playing_preset(sp["host"])
        except (OSError, ValueError, ET.ParseError):
            out["playing"] = None
        out.update(id=sp["id"], speaker=sp["name"], type=sp["type"], host=sp["host"],
                   setup=setup["ok"], relay=setup["base"], presets=presets,
                   reached=reaches(sp["host"], setup["ours"]) if setup["ok"] else None)
        try:
            account = spotify_account(sp["host"])
        except Exception:
            account = None
        out["spotify"] = {"account": bool(account), "login": spotify.get("name", "") if linked() else "",
                          # the name someone typed at the login; Spotify's own id for an account says nothing
                          "name": spotify.get("name", "") if linked() and spotify.get("name") != spotify.get("user") else "",
                          "expired": bool(spotify.get("expired")),
                          "problem": refused.get(sp["host"], "")}
        return out

    def silence(self, head_only=False):
        """What a Spotify preset plays until this service has started its playlist: half a minute of nothing."""
        try:
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Connection", "close")
            self.end_headers()
            sent, started = 0, time.time()
            while not head_only and time.time() - started < 30:
                self.wfile.write(SILENT_FRAME * 10)
                sent += 10
                time.sleep(max(0, sent * 0.0261 - 2 - (time.time() - started)))  # two seconds ahead, to fill its buffer
        except OSError:
            pass  # the speaker has switched to Spotify

    def relay(self, head_only=False):
        if urllib.parse.urlsplit(self.path).path == SILENCE:
            return self.silence(head_only)
        try:
            data = urllib.parse.urlsplit(self.path).path.split("/")[2]
            url = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode()
            if time.time() - previews.get(url, 0) > 3600 and not allowed(url, self.client()):
                raise LookupError("stream is not one of the presets")
            up, ctype = open_stream(url)
            log("relay", self.command, url, "for", self.client(), ctype)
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
        # the speaker reached us at this address, so that is the one to hand back to it
        base = "http://" + self.headers["Host"] if self.headers.get("Host") else PUBLIC_URL
        if path == REGISTRY:
            self.reply(200, registry(base))
            # asked when the speaker starts, which is when it has lost its Spotify login
            if linked() and not any(sp["host"] == self.client() for sp in speakers.values()):
                probe(self.client())
            wake.set()
        elif path == ORION + "/station":
            try:
                self.reply(200, station(urllib.parse.parse_qs(query, keep_blank_values=True)["data"][0],
                                        base, self.client()))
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
        heard[self.client()] = time.time()
        return True

    def do_GET(self):
        if self.path.startswith("/stream/"):
            return self.relay()
        if self.bose():
            return
        if self.path in ("/", "/index.html"):
            self.reply(200, page(), "text/html; charset=utf-8")
        elif self.path.startswith("/api/search?"):
            args = urllib.parse.parse_qs(self.path.split("?", 1)[1])
            q = args.get("q", [""])[0].strip()
            country = args.get("country", [""])[0].strip().upper()[:2]
            try:
                self.reply(200, search_stations(q, country))
            except Exception as e:
                self.reply(502, {"error": "Station search failed: %s" % e, "code": "search", "detail": str(e)})
        elif self.path.startswith("/api/spotify?"):
            try:
                sp = self.speaker()
                self.reply(200, spotify_find(self.query().get("q", [""])[0].strip(), sp and sp["host"],
                                             self.query().get("me", [""])[0]))
            except ValueError as e:
                self.reply(400, {"error": str(e), "code": getattr(e, "code", "")})
            except Exception as e:
                self.reply(502, {"error": "Spotify not reachable: %s" % e, "code": "spotifyDown", "detail": str(e)})
        elif self.path == "/manifest.webmanifest":
            self.reply(200, json.dumps(MANIFEST).encode(), "application/manifest+json")
        elif self.path in ICONS:
            self.reply(200, icon(ICONS[self.path]), "image/png")
        elif self.path == "/api/ping":
            self.reply(200, {"instance": INSTANCE})
        elif self.path.split("?")[0] == "/api/check":
            try:
                sp = self.speaker()
                self.reply(200, check_presets(sp["host"]) if sp else {})
            except Exception as e:
                self.unreachable(e)
        elif self.path.split("?")[0] == "/api/playing":
            try:
                sp = self.speaker()
                self.reply(200, {"playing": playing_preset(sp["host"]), "volume": get_volume(sp["host"])} if sp
                           else {"playing": None})
            except Exception as e:
                self.unreachable(e)
        elif self.path.split("?")[0] == "/api/state":
            try:
                self.reply(200, self.state())
            except Exception as e:
                self.unreachable(e)
        else:
            self.reply(404, {"error": "not found"})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.bose():
            return
        path = self.path.split("?")[0]
        if path.startswith("/api/spotify/"):
            try:
                told = json.loads(body or b"{}")
                if path == "/api/spotify/login":
                    return self.reply(200, spotify_pair(str(told.get("name", "")).strip()[:40], bool(told.get("member"))))
                if path == "/api/spotify/paired":
                    return self.reply(200, spotify_paired(str(told.get("id", ""))))
                if path == "/api/spotify/forget":
                    spotify_forget(str(told.get("id", "")))
                elif path == "/api/spotify/logout":
                    for sp in list(speakers.values()):  # without the login this service cannot start them
                        try:
                            restore_spotify(sp["host"], False)
                        except Exception as e:
                            log("could not hand the Spotify presets back to", sp["name"], e)
                    for key in list(spotify.get("accounts", {})):
                        spotify_forget(key)
                    librespot.logout()
                    with lock:
                        hosts = spotify.get("hosts", [])
                        spotify.clear()
                        spotify.update(hosts=hosts)
                        access.update(token="", until=0.0)
                        keep()
                else:
                    return self.reply(404, {"error": "not found"})
                return self.reply(200, self.state())
            except ValueError as e:
                return self.reply(400, {"error": str(e), "code": getattr(e, "code", ""), "detail": getattr(e, "detail", "")})
            except Exception as e:
                return self.reply(502, {"error": "Spotify not reachable: %s" % e, "code": "spotifyDown", "detail": str(e)})
        if path not in ("/api/setup", "/api/sync", "/api/catchup", "/api/volume", "/api/stop") and not path.startswith(("/api/preset/", "/api/play/")):
            return self.reply(404, {"error": "not found"})
        try:
            sp = self.speaker()
            if not sp:
                raise OSError("no speaker found")
            if path == "/api/setup":
                base = self.base()
                if not base:
                    raise Told("address", "Open this page at its address in your home network, like "
                               "http://192.168.1.10:8423 (this machine's IP address and port), "
                               "and press the button again.")
                return self.reply(200, {"rebooting": set_up(sp["host"], base)})
            if path.startswith("/api/play/"):
                i = int(path.rsplit("/", 1)[1])
                play_preset(sp["host"], i)
                return self.reply(200, {"playing": i})
            if path == "/api/stop":
                stop_playing(sp["host"])
                return self.reply(200, {"playing": None})
            if path == "/api/volume":
                volume = json.loads(body).get("volume")
                set_volume(sp["host"], volume)
                return self.reply(200, {"volume": volume})
            global sync_on
            if path == "/api/sync" and "off" in self.query():
                sync_on = False
                return self.reply(200, self.state())
            with changing:
                if path == "/api/catchup":
                    sync_on = True
                    source, failed = catch_up()
                    return self.reply(200, dict(self.state(), syncedFrom=source, syncFailed=failed))
                if path == "/api/sync":
                    sync_on = True
                    return self.reply(200, dict(self.state(), syncFailed=sync_all(sp["host"])))
                i, wanted = int(path.rsplit("/", 1)[1]), json.loads(body)
                save_preset(sp["host"], i, wanted)
                failed = []
                if "sync" in self.query() and not wanted.get("spotify"):
                    sync_on = True
                    failed = sync_preset(sp["host"], i, wanted)
                self.reply(200, dict(self.state(), syncFailed=failed))
        except ValueError as e:
            self.reply(400, {"error": str(e), "code": getattr(e, "code", ""), "detail": getattr(e, "detail", "")})
        except Exception as e:
            self.unreachable(e)


if __name__ == "__main__":
    # As PID 1 in a container SIGTERM is ignored by default; exit at once on "docker stop".
    signal.signal(signal.SIGTERM, lambda *a: os._exit(0))
    threading.Thread(target=discover, args=([],), daemon=True).start()
    threading.Thread(target=keep_in_sync, daemon=True).start()
    librespot.LOG = log
    librespot.WANTED = lambda: list(spotify.get("accounts", {}))
    # what is left of household members' logins that were never finished, or were removed while this was down
    for key in os.listdir(os.path.join(librespot.ROOT, "accounts")) if os.path.isdir(os.path.join(librespot.ROOT, "accounts")) else ():
        if key not in spotify.get("accounts", {}):
            try:
                librespot.member(key).forget()
            except ValueError:
                pass
    threading.Thread(target=librespot.supervise, daemon=True).start()
    threading.Thread(target=spotify_keeper, daemon=True).start()
    threading.Thread(target=spotify_resumer, daemon=True).start()
    log("web interface on port", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
