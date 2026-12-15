# AGENTS.md — ATK N9 Linux bridge

## Project

Unofficial Linux compatibility bridge for ATK N9 headsets with ATK Hub. It lets ATK Hub (running in "Windows Electron" user-agent mode) talk to the headset's serial interface through a Chromium extension + native messaging host, plus a standalone `eq` CLI for equalizer/battery control from the shell.

## Components

| Path | Role |
|------|------|
| `README.md` | Public English documentation: install, usage, protocol summary, limitations. |
| `extension/` | Manifest V3 Chromium extension. Patches `navigator.userAgent` to Windows+Electron, proxies Web Serial to the native host, shows a permission prompt bubble. |
| `native/native_host.py` | Native messaging host. Opens `/dev/ttyACM*` (CDC ACM, 9600 8N1), relays frames between browser and headset, optional byte capture (`ATK_N9_CAPTURE=1`). |
| `native/atk_serial.py` | Shared Linux serial helper (device discovery, cold-plug retries, termios setup) imported by both `eq` and the native host. |
| `tests/` | Stdlib `unittest` suite: `python3 -m unittest discover -s tests`. |
| `udev/70-atk-n9.rules` | udev rules granting `uaccess` to ATK N9 hidraw/ttyACM devices. |
| `install.sh` | Installs native host + native-messaging manifests for Brave, Chromium, Chrome, Vivaldi, Vivaldi Snapshot. |
| `eq` | Standalone CLI: `eq battery`, `eq list`, `eq <preset>`, `eq --bands "..."`, `eq --print`. Reads/writes the whole 11-value curve over serial, reports battery. Imports `native/native_host.py` from the same repo; no extension dependency. |
| `capture/` | Protocol tooling + research: `cdp.py` (DevTools remote control), `sweep.py` (click presets in ATK Hub, record curves), `atk-capture.py` (decode capture log), `session.sh` (launch browser with capture enabled), `FINDINGS.md` (protocol notes), `presets.json`. |
| `TODO.md` | Public roadmap and open issues. |
| `CHANGELOG.md` | Completed changes and hardware-verified notes. |
| `notes/` | Gitignored local scratch (old TODO, bug notes, old examples). |

## Known issues

See `TODO.md` for the current list. Summary:

1. **Battery source/offset.** Charging flag decoded: bit 7 (`0x80`) = charging, low 7 bits = percent (unplugged `0x3c` = 60%, plugged `0xe4` = 100% + charging). Earlier poll/push ~10% difference not reproduced in controlled capture; confirm over a full cycle.
2. **First command after idle.** Can time out with "no reply from the headset"; wake-up retry proposed but not implemented.
3. **Extension/browser tests.** Windowed Vivaldi + ATK Hub `https://v3-hub.atk.store/` verified with N9 Ultra (serial bridge, device card, battery popup). Fresh-profile permission prompt and headless Web Serial sweep still need testing.
4. N9 Pro hardware untested.
5. Code quality items in `TODO.md` (shared serial module, buffer lifetime, naming, tests).

## Test plan

- Start a visible browser with `--remote-debugging-port=9222` and `ATK_N9_CAPTURE=1` (see `capture/session.sh`), open ATK Hub equalizer.
- Run `capture/sweep.py` against presets to confirm curves match `capture/presets.json`.
- Run `./eq battery` and `./eq <preset>` with the headset connected; compare shown battery against real battery.
- Reproduce the first-init error by plugging the dongle after the extension loads.

### Vivaldi headless

Vivaldi Snapshot can be launched headless from `~/browsers/vivaldi/vivaldi-snapshot/vivaldi-snapshot`:

```
~/browsers/vivaldi/vivaldi-snapshot/vivaldi-snapshot \
  --headless --new-window --remote-debugging-port=9222 \
  --user-data-dir=/tmp/vivaldi-test
```

`capture/cdp.py` drives the browser over the DevTools remote-debugging protocol, so `sweep.py` can click presets and record serial frames without user interaction. Note: Web Serial was not functional headless in the last test (ATK Hub showed "Please connect device"), so use a visible window for sweep unless that is fixed. Pair with `ATK_N9_CAPTURE=1` so the instrumented native host logs every byte for `capture/atk-capture.py`.

## Notes

- The dongle's HID interface registers a consumer-control keyboard; buttons drive OS volume via `/dev/input/event*`, not serial. Serial is only for EQ/settings.
- ATK Hub must be closed when using `eq`; it re-applies its own curve and can consume the device reply.
- Not affiliated with ATK.
