# SoundTouch presets

**Make the six preset buttons on a Bose SoundTouch speaker play internet radio again, without the Bose cloud.**

Bose has shut down the cloud services behind its SoundTouch speakers. The speakers still work, but the preset buttons, the one thing most people actually used, stopped playing radio stations. This project brings exactly that back: a tiny service on your home network that the speaker asks for its stations, and a web page to choose which station sits on which button.

<p align="center">
  <img src="docs/presets.png" width="260" alt="The six presets as shown on the web page">
  <img src="docs/picker.png" width="260" alt="Choosing a radio station for a preset">
  <img src="docs/qr.png" width="260" alt="QR code that opens the page">
</p>

## What makes this project different

It does one thing: **the physical preset buttons work again, as simply and as reliably as possible.**

- The speaker plays the stations itself, the same way it did with Bose's servers. Nothing is pushed to the speaker from outside, so there is nothing that can get out of step or lock up the player.
- Presets live on the speaker. The service stores nothing, has no database and no accounts.
- Only one setting on the speaker is changed (where it looks up radio stations). Everything else stays as it was, including AirPlay, Spotify, Bluetooth and AUX.
- One small container, no dependencies beyond Python's standard library.

**Intentionally left out:** remote control, volume, play/pause, multi-room, a now-playing view, user accounts. The speaker has buttons for that, and every extra feature is one more thing that can break. If you want a full replacement for the SoundTouch app, see [related projects](#related-projects).

## Features

- Web page showing the six presets, laid out like the buttons on the speaker
- Station search with logos (via [radio-browser.info](https://www.radio-browser.info)), starting with the most popular stations of your country
- Any stream URL can be entered by hand
- https-only stations work too: the service relays them, because the speaker itself can only fetch plain http
- Presets that have gone offline are marked on the page
- Can be added to a phone's home screen
- Menu (top right) → **QR Code**: shows a code that opens the page, with a **Print** button for a cut-out sticker to put on the speaker, so everyone at home can change the presets

## What you need

- A SoundTouch speaker on your home network with a fixed IP address (set a DHCP reservation in your router)
- A machine that is always on and runs Docker: a NAS, a Raspberry Pi, a home server

Tested with a SoundTouch Portable on firmware 27.0.6. Other SoundTouch models use the same firmware family and should work the same way, but have not been tested yet. Reports are welcome.

## Install

1. Take [`docker-compose.yml`](docker-compose.yml) and replace the two placeholders:

   ```yaml
   services:
     soundtouch-presets:
       image: registry.gitlab.com/didldum/soundtouch-presets:latest
       container_name: soundtouch-presets
       restart: unless-stopped
       environment:
         SPEAKER_HOST: 192.168.1.50             # your speaker's IP
         PUBLIC_URL: http://192.168.1.10:8081   # the Docker machine's IP + host port, plain http
         COUNTRY: AT                            # optional, two-letter country code
       ports:
         - "8081:8080"                          # host:container, change only the first number if 8081 is taken
   ```

2. Start it (see the short guides below).
3. Open `http://<docker machine's IP>:8081` in a browser and press **Connect speaker**. The speaker restarts once, which takes about a minute.
4. Tap a preset, pick a station, and press the matching button on the speaker.

Use a version tag such as `:1.0.0` (or `:1` for the newest 1.x) instead of `:latest` if you prefer to decide yourself when to update. Versions and their changes are listed under [Releases](https://gitlab.com/didldum/soundtouch-presets/-/releases).

### TrueNAS (24.10 or newer)

**Apps → Discover Apps → ⋮ → Install via YAML**, give it a name, paste the compose text from above with your addresses, **Save**.

### Synology (DSM 7.2 or newer)

Install **Container Manager** from the Package Center. Then **Container Manager → Project → Create**, pick a name and an existing folder (create one in File Station first), choose **Create docker-compose.yml**, paste the compose text with your addresses, and finish the wizard.

### Raspberry Pi (or any Linux machine)

```bash
curl -fsSL https://get.docker.com | sudo sh
```

Save the compose text with your addresses as `docker-compose.yml`, then in the same folder:

```bash
sudo docker compose up -d
```

## Settings

| Variable | Required | Meaning |
| --- | --- | --- |
| `SPEAKER_HOST` | yes | IP address or hostname of the speaker |
| `PUBLIC_URL` | yes | Address under which the **speaker** reaches this service. Must be plain `http://` with an IP address and the host port. The speaker cannot use https, so do not put a reverse-proxy address here. |
| `COUNTRY` | no | Two-letter country code for the station picker's start page. Without it the browser's language decides. |

The web page itself may be put behind an https reverse proxy if you like. It has no login, so keep it inside your home network.

## How it works

SoundTouch speakers look up internet radio through a service registry that used to be hosted by Bose. **Connect speaker** points that one address at this service (through the speaker's own service port) and restarts the speaker. From then on:

1. A preset is stored on the speaker as a normal internet radio station whose address refers to this service.
2. When a button is pressed, the speaker asks this service for the station and gets back a stream address.
3. The speaker plays the stream, relayed through this service so that https stations work too.

If the service is not running, the buttons show an error on the speaker and work again as soon as it is back. After a power cut the speaker may need about a minute once the service is up.

## Undo

To point the speaker back at Bose's original address, send these lines to port 17000 of the speaker, one at a time (`nc <speaker-ip> 17000`):

```
sys configuration bmxRegistryUrl https://content.api.bose.io/bmx/registry/v1/services
envswitch boseurls set https://streaming.bose.com https://worldwide.bose.com/updates/soundtouch
sys reboot
```

Presets saved through this project stay on the speaker but will not play without the service.

## Related projects

Thanks to the people who worked out how SoundTouch speakers talk to their servers. These projects go further than this one and are worth a look if you want more than the preset buttons:

- [soundcork](https://github.com/timvw/soundcork)
- [opencloudtouch](https://github.com/opencloudtouch/opencloudtouch)
- [Bose-SoundTouch](https://github.com/gesellix/Bose-SoundTouch)

## Disclaimer

This is an independent hobby project. It is not affiliated with or endorsed by Bose. Bose and SoundTouch are trademarks of Bose Corporation. Use at your own risk.
