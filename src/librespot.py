"""Bundled go-librespot: the Spotify engine this service talks to over a local HTTP API.

Why it is here: the speaker's Spotify login needs a real Spotify access token, and
Spotify only mints those for a registered app. go-librespot authenticates with
Spotify's own first-party client, so one login link on the page yields a reusable
credential this service can turn into fresh tokens forever -- no per-user and no
per-project Spotify app registration. The same process also reads playlist/album
track lists and searches the catalogue, all with that one credential.

The credential go-librespot stores (state.json) lives in DATA_DIR next to the
service's own data, so it survives restarts. Discovery (mDNS) is off: the process
is not advertised on the network, it only serves 127.0.0.1. Audio is parked on a
pipe with no reader, so the box stays silent even if someone transfers playback to
it by mistake.
"""
import json
import os
import re
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BIN = os.environ.get("GO_LIBRESPOT_BIN", "go-librespot")
DIR = os.path.join(os.environ.get("DATA_DIR", "/data"), "librespot")
API = ("127.0.0.1", int(os.environ.get("GO_LIBRESPOT_PORT", "3678")))
NAME = os.environ.get("GO_LIBRESPOT_NAME", "SoundTouch Presets")

LOG = lambda *a: None  # app sets this to its own log()

_proc = None
_lock = threading.Lock()
_missing = False  # set once the binary is found absent, so supervise() stops retrying
_auth_link = ""  # the interactive login URL, captured from go-librespot's log while it waits

_LINK = re.compile(r'visit the following link:\s*(https://accounts\.spotify\.com/[^\s"]+)')


def _config():
    """Write go-librespot's config and the silent audio pipe; return the config dir."""
    os.makedirs(DIR, exist_ok=True)
    fifo = os.path.join(DIR, "silent.fifo")
    if not os.path.exists(fifo):
        os.mkfifo(fifo)
    # No zeroconf (not advertised); interactive OAuth once, then it runs off state.json.
    # Audio goes to a pipe nobody reads, so playback transferred here makes no sound.
    config = (
        'device_name: "%s"\n'
        "device_type: speaker\n"
        "zeroconf_enabled: false\n"
        "credentials:\n"
        "  type: interactive\n"
        "audio_backend: pipe\n"
        'audio_output_pipe: "%s"\n'
        "audio_output_pipe_wait_for_reader: true\n"
        # Spotify's public web API refuses this kind of login (429), so the library and the tracks
        # of a playlist are read through go-librespot, which asks the services the player itself uses.
        "metadata:\n"
        "  enabled: true\n"
        "  max_tracks: 10000\n"  # "all episodes" playlists run to thousands of parts; the default stops at 800
        "server:\n"
        "  enabled: true\n"
        '  address: "%s"\n'
        "  port: %d\n"
    ) % (NAME.replace('"', ""), fifo, API[0], API[1])
    with open(os.path.join(DIR, "config.yml"), "w", encoding="utf-8") as f:
        f.write(config)
    return DIR


def _request(method, path, body=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request("http://%s:%d%s" % (API[0], API[1], path), method=method, data=data,
                                 headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def alive():
    try:
        _request("GET", "/status", timeout=3)
        return True
    except Exception:
        return False


def start():
    """Launch go-librespot if it is not already answering, and wait until it is."""
    global _proc, _auth_link, _missing
    with _lock:
        if alive():
            if _proc:
                return True
            _stray()  # left by an earlier run of this service: its login link went to a log nobody reads
        _auth_link = ""
        _config()
        try:
            _proc = subprocess.Popen([BIN, "--config_dir", DIR],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except FileNotFoundError:
            if not _missing:
                LOG("go-librespot not found at", BIN, "- Spotify is unavailable")
            _missing = True
            return False
        with open(os.path.join(DIR, "pid"), "w") as f:
            f.write(str(_proc.pid))
        threading.Thread(target=_drain, args=(_proc,), daemon=True).start()
    for _ in range(50):
        if alive():
            LOG("go-librespot up on", "%s:%d" % API)
            return True
        time.sleep(0.2)
    LOG("go-librespot did not come up")
    return False


def _stray():
    """Stop the go-librespot an earlier run of this service started."""
    try:
        with open(os.path.join(DIR, "pid")) as f:
            os.kill(int(f.read()), signal.SIGTERM)
    except (OSError, ValueError):
        pass
    for _ in range(25):
        if not alive():
            break
        time.sleep(0.2)


def _drain(proc):
    """Forward go-librespot's output to the log, and catch the interactive login link.

    go-librespot 0.10.x only prints the login URL (it does not serve it at an API
    endpoint), so the one place to get it is this log stream.
    """
    global _auth_link
    for line in proc.stdout:
        line = re.sub(r'^time="[^"]*"\s*', "", line.rstrip())
        if not line:
            continue
        m = _LINK.search(line)
        if m:
            _auth_link = m.group(1)
        LOG("[librespot]", _LINK.sub("visit the following link: <login link>", line))


def supervise():
    """Keep go-librespot running; restart it if it dies. Runs as a daemon thread."""
    while not _missing:
        if not alive():
            start()
        time.sleep(15)


def status():
    try:
        return _request("GET", "/status")
    except Exception:
        return {}


def username():
    """The Spotify user go-librespot is authenticated as, or '' when not logged in."""
    return str(status().get("username") or "")


def authenticated():
    return bool(username())


def token(scope="streaming"):
    """A fresh Spotify access token minted from the stored credential."""
    out = _request("POST", "/token", {"scope": scope})
    tok = out.get("token") or ""
    if not tok:
        raise RuntimeError("go-librespot returned no token")
    return tok


def library(kind):
    """The playlists or albums (kind: "playlists", "albums") in the user's library, in the user's order."""
    return _request("GET", "/library/%s?limit=500" % kind, timeout=15).get("items") or []


def tracks(uri):
    """All tracks of a playlist or album in order, as {"name", "uri", "ms"}. go-librespot reads them in the background."""
    path = "/context/tracks?" + urllib.parse.urlencode({"uri": uri})
    for _ in range(60):
        out = _request("GET", path, timeout=15)
        if out.get("ready") and out.get("cached", 0) >= out.get("length", 0):  # listed, and every name read
            return [{"name": (t.get("track") or {}).get("name") or "", "uri": t.get("uri") or "",
                     "ms": (t.get("track") or {}).get("duration") or 0} for t in out.get("tracks") or [] if t.get("uri")]
        time.sleep(0.5)
    raise RuntimeError("go-librespot did not list %s" % uri)


def command(device, endpoint, **fields):
    """Tell another Spotify device of this account what to do: "play" (uri, skip_to_uri), "seek_to" (position), ..."""
    _request("POST", "/connect/command", dict(fields, device_id=device, endpoint=endpoint), timeout=15)


def auth_url():
    """(login link, redirect prefix) while go-librespot waits for an interactive login, else (None, '').

    The redirect prefix is where the browser lands after authorising (a 127.0.0.1
    page on this box). On a remote browser it will not load; the user pastes that
    whole address back and finish() delivers it to go-librespot locally.
    """
    for _ in range(25):  # the link is printed a moment after the API comes up
        if _auth_link or authenticated():
            break
        time.sleep(0.2)
    if not _auth_link:
        return None, ""
    redirect = urllib.parse.parse_qs(urllib.parse.urlsplit(_auth_link).query).get("redirect_uri", [""])[0]
    return _auth_link, redirect


def finish(pasted):
    """Complete an interactive login from the address the browser was sent to.

    Delivers the code to go-librespot's own callback locally (so it works even when
    the browser that did the login runs on another machine), then waits until the
    credential is stored.
    """
    if authenticated():
        return username()
    parts = urllib.parse.urlsplit(pasted.strip())
    if "code=" not in parts.query:
        raise ValueError("no login answer in that address")
    # go-librespot's callback runs on this box; hit it locally with the pasted code.
    _, redirect = auth_url()
    host = urllib.parse.urlsplit(redirect).netloc or parts.netloc or ("%s:%d" % API)
    try:
        urllib.request.urlopen("http://%s%s?%s" % (host, parts.path or "/login", parts.query), timeout=10).read()
    except OSError:
        pass  # whether it worked shows below
    for _ in range(50):
        if authenticated():
            return username()
        time.sleep(0.2)
    raise ValueError("Spotify did not complete the login")


def logout():
    """Stop go-librespot and forget its credential; the next start() asks for a login again."""
    global _proc
    with _lock:
        if _proc and _proc.poll() is None:
            _proc.terminate()
            try:
                _proc.wait(timeout=5)
            except Exception:
                _proc.kill()
        _proc = None
        for name in ("state.json", "credentials.json"):
            try:
                os.remove(os.path.join(DIR, name))
            except OSError:
                pass
