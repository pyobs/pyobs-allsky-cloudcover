# SAAO (ROTSE mast): migration to ImageWatcherCamera

Moves the cloudcover installation on the ROTSE mast Pi from its built-in `watch:` section (removed in cloudcover
#21) to three pyobs modules:

| File | Module | Venv | XMPP user |
|---|---|---|---|
| `filecache.yaml` | `HttpFileCache` on port 37075, keeps the last 10 frames in memory | `~/pyobs-camera` | none |
| `allskycam.yaml` | `ImageWatcherCamera` on indi-allsky's export folder: uploads each JPEG to the cache, deletes it, sends a `NewBitmapEvent` | `~/pyobs-camera` | `allskycam` |
| `config.yaml` | cloudcover, `image_sender: allskycam`, reads the frame from the cache | `~/pyobs-allsky-cloudcover/.venv` | `cloudcover` |

Plan: `pyobs-core/specs/plans/2026-12-01-newbitmapevent.md`, step 6.

`config.yaml` is the current `examples/rpi-cm3-wide-indi-allsky.yaml` (world model, thresholds and location as
committed on 2026-11-14 and tuned since), not the live file on the Pi. Diff both before replacing anything.

## Fill in first

- `CHANGE_ME_DOMAIN`: the XMPP domain (`allskycam.yaml`, `config.yaml`). Add `server: host:port` to `comm` if the
  server isn't found from the domain.
- `CHANGE_ME`: the passwords of the XMPP accounts `allskycam` and `cloudcover`. Both accounts must exist on the
  server.
- `CHANGE_ME_TOKEN`: one shared secret, the same in all three files (e.g. `openssl rand -hex 16`). The cache
  listens on all interfaces.

All three modules run on the Pi, so the cache URLs are `localhost`. If cloudcover runs elsewhere, change the
`download` URL in `config.yaml` and open port 37075 to that host only.

## Install

As user `pi`, with indi-allsky running.

1. Back up:
   ```bash
   cd ~/pyobs-allsky-cloudcover && git rev-parse HEAD > ~/cloudcover/pre-migration.commit
   cp ~/cloudcover/config.yaml ~/cloudcover/config.yaml.watch-bak
   cp ~/cloudcover/cloudcover.log ~/cloudcover/cloudcover.log.watch-bak
   ```
   Keep the last nights' results for comparison.
2. Update cloudcover (pulls pyobs-core 2.35.0):
   ```bash
   cd ~/pyobs-allsky-cloudcover && git switch develop && git pull && uv sync --no-dev
   ```
3. Separate venv for the two core modules. Cloudcover's venv has core without pandas and asyncinotify, and
   `uv sync` would remove them again; `pyobs-core[full]` pulls in far more than needed (opencv, sunpy, ...):
   ```bash
   uv venv ~/pyobs-camera
   uv pip install --python ~/pyobs-camera/bin/python 'pyobs-core==2.35.0' pandas asyncinotify
   ```
4. Configs: copy `filecache.yaml` and `allskycam.yaml` to `~/cloudcover/`. Merge `config.yaml` with the live
   `config.yaml.watch-bak`: keep local changes to world model, thresholds or mask, drop `watch:`, take
   `image_sender`, `vfs` and `comm` from here.
5. Units: copy `pyobs-filecache.service` and `pyobs-allskycam.service` to `~/.config/systemd/user/` (the
   cloudcover unit, `deploy/pyobs-cloudcover-user.service`, stays as it is), then:
   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now pyobs-filecache pyobs-allskycam
   systemctl --user restart pyobs-cloudcover
   ```

## Check during the first night

- `allskycam.log`: one upload per frame, no errors. Nothing piles up in `export/`, and indi-allsky logs no write
  errors there (the hour directories are kept, `remove_empty_dirs: false`).
- `cloudcover.log`: the frame's `obs_time` is the time in the JPEG name minus 2 h (UTC) plus 22.5 s.
- Results comparable to the nights before.
- Memory of the cache and disk use flat.

## Rollback

`git checkout $(cat ~/cloudcover/pre-migration.commit) && uv sync --no-dev`, restore `config.yaml.watch-bak`, stop
and disable `pyobs-allskycam` and `pyobs-filecache`.

## Unknown

- Whether indi-allsky writes temp files into `export/`. The pattern `*/raw_ccd1_*.jpg` excludes dotfile temp
  names only.
- Whether indi-allsky expires `export/` itself. With the delete after upload it doesn't matter, except for
  empty hour directories, which stay.
- The day pipeline is configured, but the example says day results were unreliable there; it only runs if
  indi-allsky exports day frames (`DAYTIME_CAPTURE_SAVE`).
