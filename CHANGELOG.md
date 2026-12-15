# CHANGELOG — ATK N9 Linux bridge

## Unreleased

### Extension

- Manifest V3 extension patches the page to expose the N9 controller in ATK Hub's
  Windows/Electron mode, proxies Web Serial to the native messaging host, and shows a
  small permission prompt when serial/HID access has not been granted yet.
- Content scripts match both `https://hub.atk.pro/*` and `https://*.atk.store/*`.
- Restore the real Linux user agent when the N9 serial port is opened instead of during
  the first HID scan. ATK Hub re-checks the user agent after device registration, so
  restoring too early left the page stuck at "Please connect device".

### Native host

- Native messaging host relays 64-byte serial buffers between the browser and
  `/dev/ttyACM*` (CDC ACM, 9600 8N1).
- Cold-plug retries: device discovery retries 10 × 0.5 s before failing.
- Optional byte capture with `ATK_N9_CAPTURE=1` and `ATK_N9_LOG=/path/to/log`.
- Shared `native/atk_serial.py` helper for device discovery and termios setup; used by
  both the native host and `eq`.

### CLI (`eq`)

- Standalone equalizer/battery CLI that talks to the headset without ATK Hub or the
  extension.
- Added `eq band <band> <db>` positional subcommand; `--band INDEX DB` also works.
- `eq <preset> --band ...` applies the band change on top of the named preset.
- `PacketReader` keeps incomplete bytes and unmatched complete packets across calls so
  split frames and unsolicited pushes are not lost.
- Conflicting flag combinations fail explicitly instead of being silently ignored.
- Invalid `--band` dB values fail cleanly instead of raising a traceback.
- Ten-value (bands only) and eleven-value (bands + trailing flag) curves are accepted;
  saved presets with 10 or 11 values are normalized.
- Duplicate aliases removed; canonical preset names are `flat` and `customization`.
- `eq battery --json` emits `{"battery": N, "charging": bool}`.
- Battery byte is decoded as packed data: bit 7 (`0x80`) = charging, low 7 bits =
  percent. `eq battery` prints `60%` or `100% (charging)`.
- Wake-up retry: the first curve write or battery poll after idle can be swallowed while
  the headset wakes; `write_curve()` and `read_battery()` resend once after 0.5 s
  before reporting no reply. Verified after a headset power-off/on cycle: the first
  `eq` succeeded in ~2.6 s (retry path) versus ~1.1 s for the next command.
- Added `tests/test_eq.py` with stdlib `unittest` coverage for frames, band parsing,
  packet extraction, presets, battery byte decoding, persistent packet reading, and
  wake-up retries (13 passing tests).

### Hardware verified (ATK N9 Ultra, dongle `373b:1204`)

- `eq battery` reads class 0 register `0x03` and reports the battery consistently.
- Controlled cable test: unplugged push/poll byte `0x3c` = 60%; plugged byte `0xe4`
  = bit 7 set + low 7 bits 100, matching the battery-with-lightning icon in the ATK Hub
  device popup.
- `eq list` shows all built-in presets; `eq battery --json` works.
- Windowed Vivaldi Snapshot with the extension loaded connected to ATK Hub at
  <https://v3-hub.atk.store/>: the page showed **ATK N9 Ultra**, the device popup showed
  the headset, and the capture log recorded `serial-open`, writes and replies.
- Headless Vivaldi is still unusable for Web Serial: ATK Hub stays at
  "Please connect device" and the capture log only records session start/end.
- USB dongle cold replug (headset on, Vivaldi closed): unplugging removed
  `/dev/ttyACM0`; after plugging back in, the first `./eq` succeeded immediately
  (battery 70%, ~1.1 s), with the second reporting the same value.

### Documentation and repository

- Flattened the nested `atk-n9-linux` repository into a single tree:
  `extension/`, `native/`, `udev/`, `install.sh`, `LICENSE`, `tests/` at the root.
- Added English `README.md` and `CHANGELOG.md`; rewrote `TODO.md` as a public roadmap;
  updated `AGENTS.md` paths and known issues.
- Personal scratch files moved to gitignored `notes/`.
- Updated `capture/sweep.py --target` default to `v3-hub.atk.store`; made
  `capture/cdp.py` executable; expanded protocol findings including the charging flag.
- `install.sh` installs the native host, `atk_serial.py`, and native-messaging
  manifests for Brave, Chromium, Chrome, Vivaldi, and Vivaldi Snapshot.

## Planned

See [TODO.md](TODO.md) for open hardware, extension, and packaging work.
