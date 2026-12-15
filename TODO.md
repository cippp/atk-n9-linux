# TODO — ATK N9 Linux bridge

Public roadmap and open issues. Completed work is recorded in [CHANGELOG.md](CHANGELOG.md).
Items below are ordered roughly by usefulness; hardware-dependent items are marked.

## Hardware verification

1. **Battery level across a full cycle.** The packed battery byte is decoded now:
   bit 7 (`0x80`) = charging, low 7 bits = percent. Controlled capture saw `0x3c` (60%,
   unplugged) and `0xe4` (bit 7 + 100, plugged). Confirm over a longer discharge/charge
   cycle whether the low 7 bits really jump to 100 while charging, and why old captures
   saw poll/push values differing by ~10% (70/60).
2. **First command wake-up.** First `eq` call after idle can still time out with
   "no reply from the headset" (device sleeps). Confirm with capture log, then add one
   retry with a short delay or a benign wake-up poll in `open_device`/`write_curve`.
3. **N9 Pro.** Test USB IDs `373b:11ca`, `373b:11cb` with a real headset and report
   whether serial EQ/battery and the extension behave identically.
4. **Battery read timeout.** `read_battery()` waits the full 1 s drain window even when
   the poll reply has already arrived; consider an early return after a short grace
   period or a configurable timeout.

## Extension / browser

5. **Windowed preset sweep on the new Hub.** Re-run `capture/sweep.py` in a visible
   browser against <https://v3-hub.atk.store/> and re-confirm all curves in
   `capture/presets.json`. Headless Web Serial is not usable; the previous sweep ran
   against the older `hub.atk.pro` page.
6. **Permission prompt on a fresh profile.** The connection was verified in Vivaldi
   Snapshot with a default profile that already had serial/HID grants; exercise the
   prompt bubble and `requestPort`/`requestDevice` flow on a fresh profile. The UA restore
   now happens when the serial port is opened, after ATK Hub resolves its filters.
7. **WebHID audit.** Verify with `usbmon`/`usbhid-dump` whether any ATK Hub feature ever
   uses WebHID for control traffic (none observed so far; hidraw devices exist).

## Packaging / documentation

8. Add a Nix flake / package and optionally a distro package or AUR recipe.
9. Consider shell completions or a man page for `eq`.
10. Add a short asciinema/GIF or screenshot of ATK Hub connected through the extension.

`TODO.md` stays public as the roadmap; personal scratch stays in gitignored `notes/`.
