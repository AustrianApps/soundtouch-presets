# TrueNAS catalog submission (draft)

Files for a pull request to [truenas/apps](https://github.com/truenas/apps), to be copied to
`ix-dev/community/soundtouch-presets/` there. Third-party catalogs cannot be added to TrueNAS any more,
so this pull request is the only way into the app list.

Status: written after the catalog's `it-tools` app, not yet run through the catalog's own checks.
Before opening the pull request, in a checkout of truenas/apps:

1. Copy these files (without this README; the catalog wants its own short `README.md` describing the app).
2. Run `./.github/scripts/ci.py --app soundtouch-presets --train community --test-file basic-values.yaml`
   (needs Docker) and fix what it reports. It also fills in `lib_version` and `lib_version_hash` in `app.yaml`.
3. The default port in `questions.yaml` must not be used by another app in the catalog (`port_validation.py` checks this).
4. The catalog prefers an icon hosted by TrueNAS; the maintainers upload it during review.

Until then TrueNAS users install with **Apps → Discover Apps → ⋮ → Install via YAML** (see the main README).
