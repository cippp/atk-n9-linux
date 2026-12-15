# ATK N9 protocol — findings (in progress)

Captured with the instrumented native host (`ATK_N9_CAPTURE=1`), log at
`~/.local/state/atk-n9/capture.log`, decoded with `capture/atk-capture.py decode`.

## Transport

Serial (`/dev/ttyACM0`, CDC ACM, 9600 8N1), bridged by the extension to ATK Hub running
in "Windows Electron" mode. WebHID is **not** used for control traffic (no `hidraw` fds).

## Frame layout

Both directions send fixed **64-byte buffers**, zero padded:

```
[len] [class] [payload ...] [00 ...]
      |        |
      |        +-- len bytes
      +-- total packet size = len + 2
```

`class` groups the commands. Contiguous frames are coalesced in one read/write, so a
buffer can hold several packets (the decoder splits on `len`).

## Observed during ATK Hub startup (device: N9 Ultra, dongle 373b:1204)

| Direction | Packet | Meaning (hypothesis) |
| --- | --- | --- |
| HOST->DEV | `02 00 04 00` | read class 0 reg `04` |
| DEV->HOST | `04 00 04 00 01 00` | reg `04` = `01` (ready/connected) |
| HOST->DEV | `02 00 03 00` | read class 0 reg `03` |
| DEV->HOST | `04 00 03 00 3c 00` | reg `03` = `0x3c` (60 in this session, 70 earlier) |
| DEV->HOST | `04 00 83 00 46 00` | async push of reg `03`: `0x80` = "unsolicited" bit |
| HOST->DEV | `02 03 01 00` | read class 3, sub `01` |
| DEV->HOST | `03 03 01 05 00` | class 3 sub `01` = `05` |
| HOST->DEV | `03 03 02 05 00` | write class 3 sub `02` = `05` |
| DEV->HOST | `0c 03 02 02 01 01 00 ff 00 01 01 01 ff 00` | 12-byte class 3 blob (settings/lighting?) |
| HOST->DEV | `02 05 00 00` | read class 5 |
| DEV->HOST | `05 05 00 00 00 00 00` | class 5, 5 payload bytes |
| HOST->DEV | `02 04 00 00` | read class 4 |
| DEV->HOST | `04 04 00 00 00 00` | class 4, 4 payload bytes |
| HOST->DEV | `04 02 00 01 00 00` | read class 2 (`00 01`) |
| DEV->HOST | `06 02 00 01 64 01 64 00` | **volume = 100 / 100** (`0x64`, twice) |
| DEV->HOST | `03 02 a3 01 00` | async class 2 notification |
| DEV->HOST | `03 02 a1 01 00` | async class 2 notification |
| HOST->DEV | `0d 03 20 05 00*9` | write class 3 sub `20`, 13-byte payload |
| DEV->HOST | `03 03 20 00 00` | ack for sub `20` |
| DEV->HOST | `04 00 82 00 00 00` | async class 0 reg `02` = `00` |
| DEV->HOST | `04 00 84 00 01 00` | async class 0 reg `04` = `01` |

Regular poll while idle: class 0 regs `04` and `03` every ~0.75 s during the handshake.
Afterwards the device pushes unsolicited `83 00` frames with the value of reg `03`
alternating `0x46` (70) and `0x3c` (60) roughly every 10 s — value still unidentified.

## Tooling

`capture/atk-capture.py` reads the log produced by the instrumented host:

- `decode` — every packet as `class=<n> payload=<hex>`
- `bursts [--gap G]` — groups traffic into bursts, so a UI action stands out from the
  background polling; this is the command used to attribute packets to a user action
- `mark "text"` — writes a marker line into the same log for correlation

## Round 1 — labelled results (user actions vs. packets)

Sequence: EQ `Flat` -> `Close` -> `Valorant` -> `Close`, then the 32 Hz band moved from
`+2` to `-2`, then the `Customization` tab was opened, then the volume was changed.

**EQ write: class 3, sub `0x20`**

```
20 05  B0 B1 B2 B3 B4 B5 B6 B7 B8 B9 B10      acked with  03 03 20 00
```

`B*` are signed (two's complement) band gains in dB, ascending frequency; `B0` = 32 Hz
(confirmed, see below). Every preset write ends with `B10 = 0`, so `B10` is either the
16 kHz band or a trailing flag — not yet distinguished.

| Action | Packet |
| --- | --- |
| `Close` / `Flat` preset | `20 05 00*11` (all bands 0) |
| `Valorant` preset | `20 05 fd fd ff 00 02 02 04 03 01 01 00` = -3 -3 -1 0 +2 +2 +4 +3 +1 +1 0 |
| `Customization` tab | `20 05 02 01 01 00 ff 00 01 01 01 ff 00` = +2 +1 +1 0 -1 0 +1 +1 +1 -1 0 |
| 32 Hz band `+2` -> `-2` | same packet, `B0` `02` -> `fe`; **only that byte changed** |

So ATK Hub sends the **whole 11 value curve** on every single change, not a delta.
Reproducing an EQ needs no read first: `20 05` + 11 signed bytes and the device acks.

One extra all-zero write appears ~2 s before the first preset click (probably the Flat
state re-applied when the EQ tab loaded, or a duplicate write).

**Volume is not an ATK Hub feature at all.**

The user never touched the Hub volume slider — Linux volume was used, so the missing
packet was expected. The headset buttons (power, vol up, vol down) also produced **zero**
serial traffic, verified against the log timestamps. They go the other way:

```
I: Bus=0003 Vendor=373b Product=1204
N: Name="Beibinghe Technology ATK N9 Ultra dongle"
S: Sysfs=.../0003:373B:1204.0003/input/input7
H: Handlers=kbd event5
```

So the dongle's HID interface registers a consumer-control keyboard with the kernel and
the buttons drive the OS volume (`/dev/input/event5`, no root needed, user is in the
`input` group). Only configuration (EQ, settings) uses the serial protocol.

Confirmed by reading `/dev/input/event5` during 2x volume up + 2x volume down:

```
10:11:40.842  KEY_VOLUMEUP    value=1    10:11:46.432  KEY_VOLUMEDOWN  value=1
10:11:40.852  KEY_VOLUMEUP    value=0    10:11:46.443  KEY_VOLUMEDOWN  value=0
10:11:42.181  KEY_VOLUMEUP    value=1    10:11:47.811  KEY_VOLUMEDOWN  value=1
10:11:42.192  KEY_VOLUMEUP    value=0    10:11:47.823  KEY_VOLUMEDOWN  value=0
```

Each press is a `1` (press) / `0` (release) pair ~10 ms apart, no auto-repeat, and the
serial log shows **nothing** at those timestamps. The power button behaved the same.

`hidraw1`/`hidraw2` for `0003:0000373B:00001204` exist but no browser process ever held
them, so WebHID is not involved in anything observed so far.

## Round 2 — automated preset sweep (no human clicking)

The headless browser was driven over the DevTools protocol (`capture/cdp.py`) against an
isolated copy of the profile (`/tmp/vivaldi-test`), with `capture/sweep.py` clicking every
preset in ATK Hub's own dropdown and reading the resulting write from the capture log.

This settled the frame layout: the hub's UI shows exactly **10 bands**, `32 64 125 250 500
1k 2k 4k 8k 16k`, so the 11th byte is a **trailing flag**, always `0` in all 15 presets.

| Preset | Bands (32 Hz -> 16 kHz), dB |
| --- | --- |
| Close / Flat | 0 0 0 0 0 0 0 0 0 0 |
| Pop | +1 -1 +1 0 -1 0 +1 -2 -1 0 |
| Valorant | -3 -3 -1 0 +2 +2 +4 +3 +1 +1 |
| Valorant 2 | -2 -1 0 +5 -2 +1 +3 +2 -3 -1 |
| Delta Force | 0 0 +5 +3 +5 +2 +3 +2 0 -5 |
| Delta Force 2 | -3 -5 -2 0 +1 +2 +3 +2 0 -2 |
| PUBG | -2 -2 -1 -1 +1 +2 +3 +2 0 -2 |
| PUBG2 | -4 -3 -1 0 +1 +3 +3 +2 0 -1 |
| CS2 | -4 -4 -1 0 +2 +5 +4 +1 0 -2 |
| APEX | -1 0 0 -1 +1 +3 +4 +2 +1 0 |
| Overwatch | -2 -2 0 +1 +2 +3 +4 +2 0 -1 |
| CrossFire | -5 -4 -2 0 +3 +3 +3 +1 0 -1 |
| Naraka | +3 +2 0 0 +2 +3 +3 +2 0 -1 |
| Naraka-2 | -2 -1 0 0 +2 +3 +3 +2 0 -1 |
| Customization | +2 +1 +1 0 -1 0 +1 +1 +1 -1 |

Three presets were captured again in a second run and came back identical, and the three
presets captured by hand in round 1 match the swept values, so name -> curve attribution
is reliable.

Also settled: the device card shows **60%** while the unsolicited push carries `0x3c` =
60, so `class 0 reg 03` is the battery level.

## Round 3 — charging flag and current ATK Hub URL

The web ATK Hub moved to <https://v3-hub.atk.store/> (still matched by the extension
through `https://*.atk.store/*`). In a windowed Vivaldi Snapshot test the extension
initially failed to connect because it restored the Linux user agent during the first
HID scan; ATK Hub later checks the user agent again. Restoring the Linux user agent only
when the serial port is opened fixed it: the Hub page showed **ATK N9 Ultra** and the
serial capture recorded `serial-open`, writes and replies.

Battery byte while toggling the charging cable, with the Hub open and capture on:

| Time | Direction / packet | Byte | Meaning |
| --- | --- | --- | --- |
| 20:09:33–20:12:06 | poll `04 00 03 00 3c 00` | `0x3c` | 60%, not charging |
| 20:15:47 | push `04 00 83 00 3c 00` | `0x3c` | cable unplugged: 60%, bit 7 clear |
| 20:16:03 | push `04 00 83 00 e4 00` | `0xe4` | cable plugged: bit 7 set, low 7 bits = 100 |
| 20:12:37 | poll `04 00 03 00 e4 00` + push `04 00 83 00 e4 00` | `0xe4` | same value in poll and push |

So the battery byte is packed: **bit 7 (`0x80`) = charging**, **low 7 bits = percent**.
The ATK Hub "Select Device" popup showed the battery icon with a lightning bolt while
`0xe4` was reported. Plugging the cable jumped the low-7-bits value from 60 to 100
immediately (still to confirm whether that is firmware behavior or a charging sentinel).

## Round 4 — headset buttons and mode transitions

Controlled one-action-at-a-time capture on an ATK N9 Ultra while ATK Hub was open:

| Action | Serial frames observed |
| --- | --- |
| Microphone button press | `class 2 a1 XX 00` ×2 ~0.25 s apart; first press `01`→`00`, second `00`→`01` |
| 7.1 Surround double-press (on / off) | none — handled inside the headset/DSP |
| BT mode | `82 00 00 00`, `84 00 00 00` (link down), battery push |
| RF / 2.4G mode | brief `84` 01/00 flapping while switching, settles at `84 00 01 00` (link up), then ~2 s later `a1 01` ×2, `a3 00`, battery pushes |
| Power off | `82 00 00 00`, `84 00 00 00` (link down) |
| Power on (RF) | `82 00 00 00`, `84 00 01 00`, then ~1.5 s later `a1 01` ×2, `a3 00 00`, battery pushes |
| USB mode (off + cable) | `84 00` (dongle stays disconnected); unplugging while off emits nothing |

So `82` (reg `0x02`) was always `00`, `84` (reg `0x04`) is the dongle link state
(`00` disconnected, `01` connected), `a1` carries the microphone mute/state bit, and
`a3 00` is emitted shortly after every reconnect. Battery pushes (`83 00 3c 00` = 60,
`83 00 46 00` = 70) arrive every 10–20 s while connected, independent of buttons.

## Open questions

- class → feature mapping (2 = volume, 3 = EQ/lighting/settings, 4/5 = ?)
- why earlier captures saw poll/push values differing by ~10% and alternating 70/60;
  recent controlled captures show poll and push carrying the identical packed byte.
- while charging, the low 7 bits read 100 even right after 60% unplugged; verify after a
  longer discharge/charge cycle whether this is just a charging-full report.
- class 2 sub `a1` is likely microphone mute/state (toggles 00/01); `a3` still
  unknown (seen as `a3 00 00` after mode reconnects)
- what the dongle's reg `0x02` (always `00` in these captures) represents
- is `B10` a band (16 kHz) or a trailing flag; are there 10 or 11 bands
- class 2 line stays at `00 01`, so the `02` prefix in class 2 payloads is unrelated to EQ
- class 3 sub `02` reply (`02 02 01 01 00 ff 00 01 01 01 ff 00`) — second EQ bank? mic EQ?
- whether any ATK Hub control uses WebHID (nothing observed so far)
- `83 00` is the unsolicited flavour of register `03` (battery); pushes arrive every
  roughly 10–30 s while the Hub is open.
