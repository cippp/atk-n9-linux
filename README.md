# ATK N9 Linux bridge

Unofficial Linux compatibility layer for **ATK N9** headsets and [ATK Hub](https://v3-hub.atk.store/).

ATK Hub normally talks to the headset through Web Serial/WebHID on Windows. This project
provides:

- a small Chromium extension that runs ATK Hub in a Windows/Electron browser mode and
  bridges Web Serial to a native messaging host;
- a native messaging host that speaks the headset's serial protocol on Linux;
- **`eq`**, a standalone CLI for equalizer curves and battery status that works without
  ATK Hub and without the browser extension;
- protocol notes and capture/sweep tooling used to reverse-engineer the EQ curve format.

| Model | USB IDs | Status |
| --- | --- | --- |
| N9 Ultra | `373b:1203`, `373b:1204` | Tested on Linux (NixOS + Brave); EQ and battery verified |
| N9 Pro | `373b:11ca`, `373b:11cb` | Experimental — same controller/serial settings assumed, not tested on hardware |

Other ATK models are not supported.

## Platform

Linux only. The CLI opens `/dev/ttyACM*` directly, scans `/proc/*/fd` to check whether
ATK Hub already owns the device, and uses `notify-send` for desktop notifications. The
native host and capture tooling are also Linux-only. There is no Windows or macOS support.

## Repository layout

```
eq                  standalone equalizer/battery CLI
extension/          Manifest V3 Chromium extension (Web Serial bridge + UA patch)
native/             native messaging host, shared serial helper, manifest template
udev/               udev rules granting user access to the headset/dongle
install.sh          installs the native host and browser manifests
tests/              unit tests (python3 -m unittest discover -s tests)
capture/            DevTools/protocol capture tooling and research notes
  FINDINGS.md       protocol findings and decoded packets
  presets.json      EQ curves captured from ATK Hub
  sweep.py          click presets in ATK Hub and record the resulting curve
  atk-capture.py    decode/inspect the native host byte capture log
  cdp.py            minimal Chrome DevTools Protocol driver
  session.sh        launch a browser with `ATK_N9_CAPTURE=1`
TODO.md             known issues and roadmap
CHANGELOG.md        what has been done
```

## Installation

Requirements: Python 3, a Chromium-based browser with Web Serial/WebHID (Brave, Chromium,
Chrome or Vivaldi), and `notify-send` if you want desktop notifications.

1. Install the udev rules, reload them, then reconnect the headset or dongle:

   ```sh
   sudo install -Dm644 udev/70-atk-n9.rules /etc/udev/rules.d/70-atk-n9.rules
   sudo udevadm control --reload-rules
   ```

2. Install the native messaging host for Brave, Chromium, Chrome, Vivaldi and Vivaldi
   Snapshot:

   ```sh
   ./install.sh
   ```

3. Open the browser's extension page, enable developer mode and load the `extension`
   directory as an unpacked extension:

   - Brave: `brave://extensions`
   - Chromium/Google Chrome: `chrome://extensions`
   - Vivaldi: `vivaldi://extensions`

4. Open ATK Hub at <https://v3-hub.atk.store/> (the extension also matches the older
   <https://hub.atk.pro/> page). The extension shows a small permission prompt; grant
   serial and HID access to the N9 device once. The page reloads and ATK Hub should
   see the headset.

The CLI does **not** need the extension or the browser. It only needs the udev rules.

### NixOS

Add the device permissions to your system configuration:

```nix
services.udev.extraRules = ''
  SUBSYSTEM=="hidraw", KERNEL=="hidraw*", ATTRS{idVendor}=="373b", TAG+="uaccess"
  SUBSYSTEM=="tty", KERNEL=="ttyACM*", ATTRS{idVendor}=="373b", ATTRS{idProduct}=="11ca", TAG+="uaccess"
  SUBSYSTEM=="tty", KERNEL=="ttyACM*", ATTRS{idVendor}=="373b", ATTRS{idProduct}=="11cb", TAG+="uaccess"
  SUBSYSTEM=="tty", KERNEL=="ttyACM*", ATTRS{idVendor}=="373b", ATTRS{idProduct}=="1203", TAG+="uaccess"
  SUBSYSTEM=="tty", KERNEL=="ttyACM*", ATTRS{idVendor}=="373b", ATTRS{idProduct}=="1204", TAG+="uaccess"
'';
```

The extension and native host can be installed with Home Manager:

```nix
let
  atkN9Source = /absolute/path/to/this/repo;
  atkN9Host = pkgs.writeShellScript "atk-n9-native-host" ''
    exec ${pkgs.python3}/bin/python3 ${atkN9Source}/native/native_host.py
  '';
in {
  xdg.configFile."BraveSoftware/Brave-Browser/NativeMessagingHosts/pro.atk.n9_linux.json".text =
    builtins.toJSON {
      name = "pro.atk.n9_linux";
      description = "ATK N9 serial bridge";
      path = "${atkN9Host}";
      type = "stdio";
      allowed_origins = [ "chrome-extension://ioifjchkknncfenpclnlikgchkibcfim/" ];
    };

  programs.brave.commandLineArgs = [
    "--load-extension=${atkN9Source}/extension"
  ];
}
```

## Equalizer and battery from the shell

`eq` writes the equalizer curve straight to the headset over the same serial link, so
ATK Hub is not needed:

```sh
./eq                              # battery level
./eq battery                      # the same, spelled out
./eq battery --json               # {"battery": 60, "charging": false} for scripts/status bars
./eq list                         # built-in and saved curves
./eq Valorant                     # apply a preset (case insensitive)
./eq --bands "2,1,1,0,-1,0,1,1,1,-1,0"
./eq --bands "2,1,1,0,-1,0,1,1,1,-1,0" --print   # show frame, do not touch device
./eq band 1k -2                   # one band, on top of the last applied curve
./eq Valorant --band 1k -2        # one band on top of a named preset
./eq save mine --bands "..."      # keep a curve under a name
./eq --from Valorant --band 1k -2 # edit a base curve without applying it first
./eq --print Valorant             # show the frame without touching the device
```

A curve is the 10 bands ATK Hub shows, 32 Hz to 16 kHz low to high, plus a trailing flag
byte that has always been 0. Ten values (bands only) or eleven values (bands + flag) are
accepted. A band value is a signed dB gain. Each band can be addressed by frequency label
(`32`, `64`, `125`, `250`, `500`, `1k`, `2k`, `4k`, `8k`, `16k`) or by index
`0..9`. ATK Hub always sends the whole curve and so does `eq`, which means it never has
to read the device first.

Built-in presets: Close/Flat, Pop, Valorant, Valorant 2, Delta Force, Delta Force 2,
PUBG, PUBG2, CS2, APEX, Overwatch, CrossFire, Naraka, Naraka-2, Customization. They were
swept from ATK Hub's own preset list over the DevTools protocol with byte capture on, so
they match what the hub itself writes. Saved curves live in
`$XDG_CONFIG_HOME/atk-n9/eq.json` (`~/.config/atk-n9/eq.json` by default).

Close ATK Hub before using `eq`. ATK Hub keeps its own copy of the settings, re-applies
its curve on any change, and its reader can consume the device's reply. `eq` refuses to
write while another process has the device open, unless `--force` is given.

Every apply also reports the battery level (and `charging` when the cable is plugged in),
read from the same link. Both battery and EQ operations raise a desktop notification
unless `--no-notify` or `ATK_N9_NO_NOTIFY=1` is set.

### Periodic battery check (systemd user timer)

```ini
# ~/.config/systemd/user/atk-n9-battery.timer
[Unit]
Description=Periodic ATK N9 battery check

[Timer]
OnCalendar=*:0/15
Persistent=true

[Install]
WantedBy=timers.target
```

```ini
# ~/.config/systemd/user/atk-n9-battery.service
[Unit]
Description=ATK N9 battery check

[Service]
Type=oneshot
ExecStart=/absolute/path/to/this/repo/eq battery --no-notify
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now atk-n9-battery.timer
```

Use `eq battery --json` if you want to feed the value into your own status bar.

## Protocol summary

The full research notes live in [capture/FINDINGS.md](capture/FINDINGS.md). The most useful
facts for anyone writing another client:

- **Transport:** `/dev/ttyACM*` (CDC ACM, 9600 8N1). WebHID is not used for control
  traffic in anything observed so far.
- **Frames:** fixed 64-byte buffers, zero padded. Layout: `[len] [class] [payload ...]`;
  total packet size is `len + 2`. Multiple packets can share one read/write.
- **EQ write:** class `3`, sub-command `0x20`:

  ```
  20 05  B0 B1 ... B9 B10      acked by  03 03 20 00
  ```

  `B0..B9` are signed (two's complement) dB gains for the 10 bands (32 Hz to 16 kHz).
  `B10` is a trailing flag byte, always `0` in all 15 captured presets. The hub sends the
  whole curve on every change; only the changed byte differs when one band moves.
- **Battery:** poll `02 00 03 00` -> `04 00 03 00 XX 00`, plus unsolicited pushes
  `04 00 83 00 XX 00`. Both carry the same packed byte: bit 7 (`0x80`) is set while
  charging and the low 7 bits are the percentage. Observed on N9 Ultra: unplugged
  `0x3c` = 60%, plugged `0xe4` = 100% + charging (ATK Hub shows a battery-with-lightning
  icon). `eq` reports `battery: 60%` or `battery: 100% (charging)`.
- **Buttons:** the dongle exposes a consumer-control HID keyboard; volume/power buttons
  drive the kernel `/dev/input/event*` and produce no serial traffic.
- **Volume:** class `2` (`06 02 00 01 64 01 64 00` = 100/100).

## Capture and debugging tooling

Start a browser with byte capture enabled (the native host inherits the browser
environment):

```sh
capture/session.sh --remote-debugging-port=9222 --user-data-dir=/tmp/atk-test
```

`ATK_N9_CAPTURE=1` (set by `session.sh`) makes `native_host.py` append all TX/RX bytes to
`~/.local/state/atk-n9/capture.log`; override with `ATK_N9_LOG=/path/to/file`. Then:

```sh
capture/atk-capture.py decode --since 60     # transcript, newest 60 seconds
capture/atk-capture.py bursts --since 60     # group traffic into UI-action bursts
capture/atk-capture.py mark "clicked Pop"    # correlate a manual action with the log
capture/sweep.py Close Pop Valorant          # click presets in ATK Hub, save curves
```

`sweep.py` expects ATK Hub open on the equalizer page in a browser started with
`--remote-debugging-port`. Headless Chromium currently does not expose a working Web
Serial device for ATK Hub, so run the sweep in a visible browser window.

## Known limitations

- Linux only.
- N9 Pro is untested on real hardware; please report USB IDs and results in an issue.
- Battery: bit 7 is the charging flag and low 7 bits are the percentage; while charging
  the headset reported 100% even though it had just shown 60% unplugged. Earlier captures
  saw the poll and push disagree (~10% offset, alternating 70/60); the reason is not fully
  understood, so treat the reported level as approximate.
- The first command after a cold plug or idle can be swallowed while the headset wakes
  up; `eq` retries the battery poll or curve write once after a short pause. If it still
  times out, run the command again.
- ATK Hub must be closed while using `eq`.
- ATK Hub updates may change the protocol or page layout.

See [TODO.md](TODO.md) for open work and proposed improvements.

## Development / tests

The CLI logic is covered by stdlib `unittest` tests that do not touch the device:

```sh
python3 -m unittest discover -s tests
```

## Credits

Made with DeepSeek in OpenCode and Freebuff, after an idea discussed with
[Lumo](https://lumo.proton.me).

The original extension source is at
<https://github.com/nemallone/atk-n9-linux> (archived).

## Disclaimer

This is an unofficial community compatibility project and is **not affiliated with ATK**.
ATK Hub and headset firmware are proprietary; this project only speaks the serial protocol
observed on the wire. Headset audio playback itself remains managed by ALSA/PipeWire and
is not modified. Changes to ATK Hub may require updates here.

If it does not work on your distribution or Chromium-based browser, open an issue with
your distro, kernel, browser version, USB IDs, and `ATK_N9_CAPTURE=1` log excerpt.

## License

MIT — see [LICENSE](LICENSE).
