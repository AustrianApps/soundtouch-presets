"""Bundled go-librespot: the Spotify engine this service talks to over a local HTTP API.

Why it is here: the speaker's Spotify login needs a real Spotify access token, and
Spotify only mints those for a registered app. go-librespot authenticates with
Spotify's own first-party client, so one login on the page yields a reusable
credential this service can turn into fresh tokens forever -- no per-user and no
per-project Spotify app registration. The same process also reads the library and
the track lists of playlists and albums, and tells the speaker what to play.

The login is Spotify's device flow, the one a TV uses: go-librespot asks Spotify
for a short code, the person confirms it at spotify.com/pair on any phone, and
go-librespot is logged in. Nothing is sent back to a browser, so it works from
wherever the page is opened.

One process runs per Spotify account, all the time: the first login, and one for everyone
in the household who connected their own account. A preset plays with the account of
whoever put it on the button, so a press needs that account's process at once.

The credential go-librespot stores (state.json) lives in DATA_DIR next to the
service's own data, so it survives restarts. Discovery (mDNS) is off: the process
is not advertised on the network, it only serves 127.0.0.1. Audio is parked on a
pipe with no reader, so the box stays silent even if someone transfers playback to
it by mistake.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.parse
import urllib.request

BIN = os.environ.get("GO_LIBRESPOT_BIN", "go-librespot")
ROOT = os.environ.get("DATA_DIR", "/data")
PORT = int(os.environ.get("GO_LIBRESPOT_PORT", "3678"))
NAME = os.environ.get("GO_LIBRESPOT_NAME", "SoundTouch Presets")
WANTED = lambda: ()  # app sets this: the keys of the household members' accounts

LOG = lambda *a: None  # app sets this to its own log()

_missing = False  # set once the binary is found absent, so nothing is retried
_members = {}     # key -> Engine
_lock = threading.Lock()
_CODE = re.compile(r"(code=|enter code )[\w-]+")


class Engine:
    """One go-librespot process, logged in to one Spotify account."""

    def __init__(self, key=""):
        self.key = key  # "" is the account the speakers play with
        self.dir = os.path.join(ROOT, "librespot") if not key else os.path.join(ROOT, "accounts", key)
        self.port = PORT if not key else 0  # a member's is chosen when it starts
        self.proc = None
        self.lock = threading.Lock()

    def _config(self):
        """Write go-librespot's config and the silent audio pipe."""
        os.makedirs(self.dir, exist_ok=True)
        fifo = os.path.join(self.dir, "silent.fifo")
        if not os.path.exists(fifo):
            os.mkfifo(fifo)
        # Audio goes to a pipe nobody reads, so playback transferred here makes no sound.
        config = (
            'device_name: "%s"\n'
            "device_type: speaker\n"
            "zeroconf_enabled: false\n"
            "credentials:\n"
            "  type: device_auth\n"  # a login stored earlier is used whatever way it was made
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
            '  address: "127.0.0.1"\n'
            "  port: %d\n"
        ) % (NAME.replace('"', ""), fifo, self.port)
        with open(os.path.join(self.dir, "config.yml"), "w", encoding="utf-8") as f:
            f.write(config)

    def _request(self, method, path, body=None, timeout=10):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), method=method, data=data,
                                     headers={"Content-Type": "application/json"} if data else {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
        return json.loads(raw) if raw.strip() else {}

    def alive(self):
        if not self.port:
            return False
        try:
            self._request("GET", "/status", timeout=3)
            return True
        except Exception:
            return False

    def start(self):
        """Launch go-librespot if it is not already answering, and wait until it is."""
        global _missing
        if _missing:
            return False
        with self.lock:
            if self.alive():
                if self.proc:
                    return True
                self._stray()  # left by an earlier run of this service
            if self.key:
                self.port = _free_port()
            self._config()
            try:
                self.proc = subprocess.Popen([BIN, "--config_dir", self.dir],
                                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            except FileNotFoundError:
                LOG("go-librespot not found at", BIN, "- Spotify is unavailable")
                _missing = True
                return False
            with open(os.path.join(self.dir, "pid"), "w") as f:
                f.write(str(self.proc.pid))
            threading.Thread(target=self._drain, args=(self.proc,), daemon=True).start()
        for _ in range(50):
            if self.alive():
                LOG("go-librespot up on 127.0.0.1:%d" % self.port)
                return True
            time.sleep(0.2)
        LOG("go-librespot did not come up")
        return False

    def _stray(self):
        """Stop the go-librespot an earlier run of this service started."""
        try:
            with open(os.path.join(self.dir, "pid")) as f:
                os.kill(int(f.read()), signal.SIGTERM)
        except (OSError, ValueError):
            pass
        for _ in range(25):
            if not self.alive():
                break
            time.sleep(0.2)

    def _drain(self, proc):
        """Forward go-librespot's output to the log, without the code someone is to confirm."""
        for line in proc.stdout:
            line = re.sub(r'^time="[^"]*"\s*', "", line.rstrip())
            if line:
                LOG("[librespot%s]" % (" " + self.key if self.key else ""), _CODE.sub(r"\1…", line))

    def stop(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    self.proc.kill()
            self.proc = None

    def status(self):
        try:
            return self._request("GET", "/status")
        except Exception:
            return {}

    def username(self):
        """The Spotify user go-librespot is logged in as, or '' when it is not."""
        return str(self.status().get("username") or "")

    def pairing(self):
        """{"url", "code"} while go-librespot waits for someone to confirm its login at Spotify, else None.

        The code runs out after a while; go-librespot then ends, and the next start() asks for a new one.
        """
        for _ in range(25):  # it is asked for a moment after the API comes up
            try:
                out = self._request("GET", "/auth/code", timeout=5)
                if out.get("url"):
                    return {"url": out["url"], "code": out.get("code") or ""}
            except Exception:
                pass
            if self.username():
                return None
            time.sleep(0.2)
        return None

    def token(self, scope="streaming"):
        """A fresh Spotify access token minted from the stored credential."""
        tok = self._request("POST", "/token", {"scope": scope}).get("token") or ""
        if not tok:
            raise RuntimeError("go-librespot returned no token")
        return tok

    def library(self, kind):
        """The playlists or albums (kind: "playlists", "albums") in the user's library, in the user's order."""
        return self._request("GET", "/library/%s?limit=500" % kind, timeout=15).get("items") or []

    def tracks(self, uri):
        """All tracks of a playlist or album in order, as {"name", "uri", "ms"}. go-librespot reads them in the background."""
        path = "/context/tracks?" + urllib.parse.urlencode({"uri": uri})
        for _ in range(60):
            out = self._request("GET", path, timeout=15)
            if out.get("ready") and out.get("cached", 0) >= out.get("length", 0):  # listed, and every name read
                return [{"name": (t.get("track") or {}).get("name") or "", "uri": t.get("uri") or "",
                         "ms": (t.get("track") or {}).get("duration") or 0} for t in out.get("tracks") or [] if t.get("uri")]
            time.sleep(0.5)
        raise RuntimeError("go-librespot did not list %s" % uri)

    def command(self, device, endpoint, **fields):
        """Tell another Spotify device of this account what to do: "play" (uri, skip_to_uri), "seek_to" (position), ..."""
        self._request("POST", "/connect/command", dict(fields, device_id=device, endpoint=endpoint), timeout=15)

    def logout(self):
        """Stop go-librespot and forget its login; the next start() asks for one again."""
        self.stop()
        for name in ("state.json", "credentials.json"):
            try:
                os.remove(os.path.join(self.dir, name))
            except OSError:
                pass

    def forget(self):
        """Remove a household member's process and everything it kept."""
        self.stop()
        with _lock:
            _members.pop(self.key, None)
        if self.key:
            shutil.rmtree(self.dir, ignore_errors=True)


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


main = Engine()


def member(key):
    """The process of a household member's own Spotify account."""
    if not re.fullmatch(r"[0-9a-f]{8,32}", key or ""):
        raise ValueError("no such Spotify account")
    with _lock:
        return _members.setdefault(key, Engine(key))


def supervise():
    """Keep the go-librespot of every account running."""
    while not _missing:
        for engine in [main] + [member(key) for key in WANTED()]:
            if not engine.alive():
                engine.start()
        time.sleep(15)


# the account the speakers play with
start, username, token, library, tracks, command, logout = (
    main.start, main.username, main.token, main.library, main.tracks, main.command, main.logout)
