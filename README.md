# SoundTouch presets

**Make the six preset buttons on a Bose SoundTouch speaker play internet radio again, without the Bose cloud.**

Bose has shut down the cloud services behind its SoundTouch speakers. The speakers still work, but the preset buttons, the one thing most people actually used, stopped playing radio stations. This project brings exactly that back: a tiny service on your home network that the speaker asks for its stations, and a web page to choose which station sits on which button.

<p align="center">
  <img src="docs/presets.png" width="260" alt="The six presets as shown on the web page">
  <img src="docs/picker.png" width="260" alt="Choosing a radio station for a preset">
  <img src="docs/qr.png" width="260" alt="QR code that opens the page">
</p>

## Runs on

<p>
  <a href="#install"><img src="https://img.shields.io/badge/TrueNAS-0095D5?style=for-the-badge&amp;logo=truenas&amp;logoColor=white" alt="TrueNAS" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Synology-B5B5B6?style=for-the-badge&amp;logo=synology&amp;logoColor=white" alt="Synology" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Home%20Assistant-18BCF2?style=for-the-badge&amp;logo=homeassistant&amp;logoColor=white" alt="Home Assistant" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Unraid-F15A2C?style=for-the-badge&amp;logo=unraid&amp;logoColor=white" alt="Unraid" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Raspberry%20Pi-A22846?style=for-the-badge&amp;logo=raspberrypi&amp;logoColor=white" alt="Raspberry Pi" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Ubuntu-E95420?style=for-the-badge&amp;logo=ubuntu&amp;logoColor=white" alt="Ubuntu" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Debian-A81D33?style=for-the-badge&amp;logo=debian&amp;logoColor=white" alt="Debian" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&amp;logo=linux&amp;logoColor=black" alt="Linux" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Windows-0078D4?style=for-the-badge&amp;logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZD0iTTAgMGgxMS40djExLjRIMHpNMTIuNiAwSDI0djExLjRIMTIuNnpNMCAxMi42aDExLjRWMjRIMHpNMTIuNiAxMi42SDI0VjI0SDEyLjZ6Ii8%2BPC9zdmc%2B&amp;logoColor=white" alt="Windows" height="28"></a>
  <a href="#install"><img src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&amp;logo=docker&amp;logoColor=white" alt="Docker" height="28"></a>
</p>

## What makes this project different

It does one thing: **the physical preset buttons work again, as simply and as reliably as possible.**

- The speaker plays the stations itself, the same way it did with Bose's servers. Nothing is pushed to the speaker from outside, so there is nothing that can get out of step or lock up the player.
- Presets live on the speaker. The service stores nothing, has no database and no accounts. The one exception is optional: a Spotify login, if you want [Spotify presets](#spotify-presets).
- Only one setting on the speaker is changed (where it looks up radio stations). Everything else stays as it was, including AirPlay, Spotify, Bluetooth and AUX.
- One small container, no dependencies beyond Python's standard library.

## Features

### Main features

- **A keypad like the speaker's:** a web page shows the six presets, laid out like the buttons on the speaker. **Tap** a key to play its station on the speaker, or to stop it; **hold** it to change its station. After a tap, an **Edit preset** button below the keypad opens the same station list
- **Station search** with logos (via [radio-browser.info](https://www.radio-browser.info)), starting with the most popular stations of your country, with a row of genres to narrow it down
- **Spotify playlists and albums** on a preset button, picked from your library. Each press goes on where the playlist was left, or plays the next or a random track ([experimental](#spotify-presets))
- **Radio plays by episode:** a Spotify playlist made of episodes, such as all the stories of a children's series, is marked in the list, and its button can play the next or a random episode at every press ([experimental](#spotify-presets))
- **Several speakers:** one page manages them all. Switch between them in the menu (top right); each speaker keeps its own six presets, or switch on **Sync presets** in the menu to keep them the same on all speakers. A speaker that was switched off during a change is brought back in line the next time the page is opened, or within a day without it

### More features

- Volume: tap or drag along the grille below the keys. The orange dot shows the current level, from silent on the left to full on the right
- Listen to a station in the browser before choosing it; nothing is stored until you confirm
- Any stream URL can be entered by hand (⋮ in the station list → **Custom stream URL**)
- https-only stations work too: the service relays them, because the speaker itself can only fetch plain http
- Presets that have gone offline are marked on the page
- Speakers on your network are found automatically
- Can be added to a phone's home screen
- In English, German, Spanish and French: the page uses the first of your browser's or phone's languages it has, otherwise English
- Menu (top right) → **QR Code**: shows a code that opens the page, with a **Print** button for a cut-out sticker to put on the speaker, so everyone at home can change the presets

## What you need

- A SoundTouch speaker on your home network
- A machine in the same network that is always on: a NAS, a Raspberry Pi, a home server, a PC. It needs Docker, except on Raspberry Pi OS, Debian and Ubuntu, where a package does the job

Tested with a SoundTouch Portable on firmware 27.0.6. See [Help wanted](#help-wanted-other-speakers) for other models.

## Install

| Platform | From the app store | Description |
| --- | --- | --- |
| **TrueNAS** (24.10+) | <a href="https://apps.truenas.com/catalog/soundtouch-presets/"><img src="https://img.shields.io/badge/TrueNAS-Apps-0095D5?style=for-the-badge&logo=truenas&logoColor=white" alt="Open in the TrueNAS app catalog" height="32"></a> | <ul><li>Apps → **Discover Apps**, search for **SoundTouch Presets**</li><li>Or: Apps → Discover Apps → ⋮ → **Install via YAML**, paste the [compose text](#docker-manually)</li></ul> |
| **Synology** (DSM 7.2+) | – | <ul><li>Container Manager → Project → **Create**, paste the [compose text](#docker-manually)</li><li>Or: install the `soundtouch-presets-synology-….spk` from [Releases](https://github.com/AustrianApps/soundtouch-presets/releases) via Package Center → **Manual Install**</li></ul> |
| **Home Assistant** | <a href="https://my.home-assistant.io/redirect/supervisor_addon/?addon=a33a141b_soundtouch_presets&repository_url=https%3A%2F%2Fgithub.com%2FAustrianApps%2Fsoundtouch-presets"><img src="https://my.home-assistant.io/badges/supervisor_addon.svg" alt="Open SoundTouch presets in my Home Assistant" height="32"></a> | <ul><li>[Show app](https://my.home-assistant.io/redirect/supervisor_addon/?addon=a33a141b_soundtouch_presets&repository_url=https%3A%2F%2Fgithub.com%2FAustrianApps%2Fsoundtouch-presets) and click **Install**</li><li>Or: Settings → Apps → Install app → ⋮ → **Repositories**, add `https://github.com/AustrianApps/soundtouch-presets`, install **SoundTouch presets**</li></ul> |
| **Unraid** | <a href="https://ca.unraid.net/apps/soundtouch-presets-1w8tuln14gywrz"><img src="https://img.shields.io/badge/Unraid-Community%20Apps-F15A2C?style=for-the-badge&logo=unraid&logoColor=white" alt="Open in the Unraid Community App Store" height="32"></a> | <ul><li>[Community App Store](https://ca.unraid.net/apps/soundtouch-presets-1w8tuln14gywrz): **Apps** tab, search for **soundtouch-presets**, click **Install**</li><li>Or: Docker → **Add Container**, repository `ghcr.io/austrianapps/soundtouch-presets:latest`, host port 8423 → container port 8080 ([template](packaging/unraid/soundtouch-presets.xml))</li></ul> |
| **Ubuntu** | <a href="https://snapcraft.io/soundtouch-presets"><img src="https://snapcraft.io/static/images/badges/en/snap-store-black.svg" alt="Get it from the Snap Store" height="40"></a> | `sudo snap install soundtouch-presets` |
| **Linux** (Debian, Raspberry Pi) | – | `curl -fsSL https://austrianapps.github.io/soundtouch-presets/install.sh \| sudo sh`, which adds the [apt source](#apt-source) and installs the package |
| **Docker** | – | Save the [compose text](#docker-manually) as `docker-compose.yml` and run `docker compose up -d` in that folder |
| **Windows** | – | Install [Docker Desktop](https://www.docker.com/products/docker-desktop/), then [Docker manually](#docker-manually). Allow Docker through the firewall when asked |

Then, on any platform:

1. Open the page **by the IP address** of that machine, e.g. `http://192.168.1.10:8423` (not `localhost` or a host name). Your speakers are found automatically.
2. Press **Connect speaker**. The speaker restarts once, which takes about a minute.
3. Hold a preset on the page (an empty one only needs a tap), pick a station and confirm. Then tap it on the page or press the matching button on the speaker.

With several speakers, switch between them in the menu (top right) and connect each one once. This has so far been tried with a single speaker only, so [reports](#help-wanted-other-speakers) from homes with two or more are welcome.

### apt source

For Raspberry Pi OS, Debian, Ubuntu and other systems with apt. No Docker is needed, and updates come with the system's updates. Add the signing key and the source, then install:

```bash
sudo curl -fsSL https://austrianapps.github.io/soundtouch-presets/apt/soundtouch-presets.gpg -o /usr/share/keyrings/soundtouch-presets.gpg
echo "deb [signed-by=/usr/share/keyrings/soundtouch-presets.gpg] https://austrianapps.github.io/soundtouch-presets/apt ./" | sudo tee /etc/apt/sources.list.d/soundtouch-presets.list
sudo apt update
sudo apt install soundtouch-presets
```

Without the source, download the `soundtouch-presets_…_all.deb` from [Releases](https://github.com/AustrianApps/soundtouch-presets/releases) and run `sudo apt install ./soundtouch-presets_…_all.deb`; updates are then up to you.

### Docker manually

Save this as `docker-compose.yml`. No settings are needed in most home networks:

```yaml
services:
  soundtouch-presets:
    image: ghcr.io/austrianapps/soundtouch-presets:latest
    container_name: soundtouch-presets
    restart: unless-stopped
    ports:
      - "8423:8080"   # host:container, change only the first number if 8423 is taken
    volumes:
      # Only used for Spotify presets. Docker creates this volume by itself on the
      # first start (see "docker volume ls", usually under /var/lib/docker/volumes/).
      - soundtouch-presets:/data

volumes:
  soundtouch-presets:
```

Start it in the same folder:

```bash
docker compose up -d
```

To decide yourself when to update, use a version tag such as `:1.5.0` (or `:1` for the newest 1.x) instead of `:latest`. Versions are listed under [Releases](https://github.com/AustrianApps/soundtouch-presets/releases).

## Settings

All optional.

| Variable | Meaning |
| --- | --- |
| `SPEAKER_HOST` | IP address of the speaker, several separated by commas. Set it if the speaker is not found automatically, for example because it is in a different network than the machine running Docker. |
| `PUBLIC_URL` | Address under which the **speaker** reaches this service: plain `http://`, an IP address and the host port, e.g. `http://192.168.1.10:8423`. Set it if you only open the page through an https reverse proxy; the speaker cannot use https. |
| `COUNTRY` | Two-letter country code for the station picker's start page. Without it the browser's language decides. |

Where they are set:

- **Docker:** [`docker-compose.yml`](docker-compose.yml) contains all three as comments.
- **Debian package:** in `/etc/default/soundtouch-presets`, together with `PORT`, then `sudo systemctl restart soundtouch-presets`.
- **Snap:** `sudo snap set soundtouch-presets speaker-host=192.168.1.50` and likewise `public-url`, `country` and `port`.

The web page itself may be put behind an https reverse proxy if you like. It has no login, so keep it inside your home network.

## Spotify presets

Experimental: tried on one SoundTouch Portable so far, [reports](#help-wanted-other-speakers) are welcome. It needs Spotify Premium.

Hold a key, switch to **Spotify** at the top and pick a playlist or album: what the speaker played last comes first, then the playlists and albums of your Spotify library. Typing narrows the list down, and a pasted Spotify link shows that one playlist or album.

<p align="center">
  <img src="docs/episodes.png" width="260" alt="Spotify search with playlists marked as made of episodes">
</p>

The speaker plays Spotify itself, but it forgets its Spotify login whenever it restarts, and also when it stops playing Spotify. Bose's servers used to renew it; now the speaker only gets it back when someone picks it in the Spotify app. So that the buttons work without a phone, this service hands the login to the speaker instead. **Connect with Spotify**, below the speaker and in the Spotify tab, does that once:

1. Press **Connect with Spotify** (your account needs Premium). Spotify opens in a new tab.
2. Confirm there. Spotify calls what it connects "Spotify for Desktop"; that is this service. Back on the page, the buttons are ready.

What to know:

- **No Spotify app to register:** the login runs through [go-librespot](https://github.com/devgianlu/go-librespot), which is built into the Docker image and logs in the way Spotify's own apps do. Spotify does not offer this to other software, so a change on Spotify's side can stop it until this service is updated. The other install packages do not contain go-librespot yet; there the page says that the login is not available.
- **Everyone their own account:** the first login is the household's shared one. Someone else presses **Not you?** below the search field and confirms with their own Spotify account; from then on their phone lists their own playlists, and a preset they put on a button plays with their account, private playlists included. Spotify plays one thing at a time per account, so a button only stops what the person who set it is listening to elsewhere, not anyone else. **Disconnect Spotify** in the menu, on their phone, removes their account again, and their presets then play with the shared one; on any other device it disconnects the shared account and all others with it.
- **Without this login** the well-known playlists can still be put on a button, but they only play while the speaker is logged in from the Spotify app, and your library is not listed.
- **What a press plays:** above the list, the Spotify tab has two settings for the preset: whether each press goes on **where it stopped**, plays **the next** or **a random one**, and whether that goes by **whole episodes**. They are kept in the preset on the speaker and can be changed at any time. Random plays everything once before something comes again.
- **How a press starts:** left to itself, the speaker starts a Spotify preset at its first track. So with the login, the button is stored as a station of this service: a press asks here, and the service starts the playlist on the speaker at the right track and place. That takes two to four seconds of silence, and nothing of another track is heard. The service has to be running for the button to work, and the SoundTouch app shows the button as a station.
- **Episodes:** radio plays are cut into many short tracks, so a playlist such as "all stories of a series" is a long row of parts. The list marks such playlists with **Episodes**. With **whole episodes** on, the next or a random one starts at the beginning of an episode; on a playlist without episodes it goes track by track. Episodes are told from the track names, in the ways German publishers write them ("Die Ritterburg - Teil 1", "Kapitel 01: Der gestohlene Honig (Folge 152)", "001 - und der Super-Papagei - Teil 01").
- **Tracks your country may not hear:** the speaker skips them. The service knows which they are for the first 100 tracks of a playlist only; further down, the next or the random episode can be one the speaker skips.
- **Storage:** the login is kept in the service's data folder (`/data` in the container). Without a volume there, as in the [compose text](#docker-manually), you log in again after every update.
- **Speakers with a Spotify preset** are asked every few seconds what they play, and logged in again when needed. Speakers without one are left alone.
- **One device at a time:** pressing the button stops Spotify elsewhere on the same account.
- **Sync presets** leaves Spotify presets alone, since they belong to one speaker's Spotify account.
- **Disconnect Spotify** in the menu removes the stored login and turns the buttons back into the speaker's own Spotify presets.

## How it works

SoundTouch speakers look up internet radio through a service registry that used to be hosted by Bose. **Connect speaker** points that one address at this service (through the speaker's own service port) and restarts the speaker. From then on:

1. A preset is stored on the speaker as a normal internet radio station whose address refers to this service.
2. When a button is pressed, the speaker asks this service for the station and gets back a stream address.
3. The speaker plays the stream, relayed through this service so that https stations work too.

Speakers are found by looking through the home network the page is opened from. The address given to the speaker is the one you opened the page at, which is why it has to be the IP address.

If the service is not running, the buttons show an error on the speaker and work again as soon as it is back. After a power cut the speaker may need about a minute once the service is up. If the machine running the service gets a new IP address, open the page at the new address and press **Connect speaker** again; a fixed address in your router avoids that.

## Under the hood

**Network.** The service reaches out to the internet for two things, and with [Spotify presets](#spotify-presets) for Spotify, and nothing else:

- **Station lists:** when you pick a station, it searches the free directory [radio-browser.info](https://www.radio-browser.info) and tells it which station was chosen, as that directory asks of its users.
- **Radio streams:** it fetches a station's stream when a preset button is pressed, to pass it on to the speaker, and briefly when the page checks whether a preset is still on air.

Everything else stays inside your home network: the page talks to the service, and the service talks to the speakers. There are no Bose servers involved, no accounts, no statistics and no update checks. Station logos on the page are loaded by your browser from the station's own address.

**No stored data.** Unless you log in for [Spotify presets](#spotify-presets), the service is stateless: it writes no files, has no database and needs no storage volume. Presets live on the speakers, and the page remembers the selected speaker and the sync switch in your browser. You can delete the container and start a fresh one without losing anything.

## Undo

To point the speaker back at Bose's original address, send these lines to port 17000 of the speaker, one at a time (`nc <speaker-ip> 17000`):

```
sys configuration bmxRegistryUrl https://content.api.bose.io/bmx/registry/v1/services
envswitch boseurls set https://streaming.bose.com https://worldwide.bose.com/updates/soundtouch
sys reboot
```

Presets saved through this project stay on the speaker but will not play without the service.

## Help wanted: other speakers

So far this is confirmed on one model only, the SoundTouch Portable. If you own a SoundTouch 10, 20, 30, a Wave SoundTouch, a SoundTouch soundbar or an SA-5 amplifier, please try it and [file a short report on GitHub](https://github.com/AustrianApps/soundtouch-presets/issues/new?template=speaker-report.md), also when everything simply works. Model, firmware version and whether the buttons play are enough. Reports about the install guides (TrueNAS, Synology, Home Assistant, Unraid, Windows) are just as welcome.

## Related projects

Thanks to the people who worked out how SoundTouch speakers talk to their servers. These projects go further than this one and are worth a look if you want more than the preset buttons:

- [soundcork](https://github.com/timvw/soundcork)
- [opencloudtouch](https://github.com/opencloudtouch/opencloudtouch)
- [Bose-SoundTouch](https://github.com/gesellix/Bose-SoundTouch)

## License

[MIT](LICENSE)

## Disclaimer

This is an independent hobby project. It is not affiliated with or endorsed by Bose. Bose and SoundTouch are trademarks of Bose Corporation. Use at your own risk.
