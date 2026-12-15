# TrueNAS catalog submission

Copy of the app files submitted to [truenas/apps](https://github.com/truenas/apps) as
`ix-dev/community/soundtouch-presets/` in [pull request 6943](https://github.com/truenas/apps/pull/6943).
Third-party catalogs cannot be added to TrueNAS any more, so that pull request is the only way into the app list.

The catalog's `ci.py` does not run on Apple-silicon Macs (its validation image is amd64 only), so the files
were checked by rendering the template with the catalog's library and by running the image with the rendered settings.

Until the app is in the catalog, TrueNAS users install with **Apps → Discover Apps → ⋮ → Install via YAML** (see the main README).
