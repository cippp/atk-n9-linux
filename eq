#!/usr/bin/env python3
"""Change the ATK N9 equalizer from the shell, without ATK Hub.

    eq                                   show the battery state (and charging flag)
    eq battery                           the same, spelled out
    eq list                              built-in and saved curves
    eq Valorant                          apply a preset (case insensitive)
    eq --bands "2,1,1,0,-1,0,1,1,1,-1,0"   apply an explicit curve
    eq band 1k -2                        change one band on the last curve applied
    eq save mine --bands "..."           store a curve under a name
    eq --print Valorant                  show the frame without touching the device

A band value is a signed dB gain. A curve is the 10 bands ATK Hub shows, 32 Hz to
16 kHz in ascending order, followed by a trailing flag byte that has always been 0.
Ten values (bands only) or eleven (bands plus flag) are accepted. The device applies
the whole curve at once, so this tool sends all eleven bytes and never has to read
the device first.

Close ATK Hub first: it keeps its own copy of the settings, re-applies its curve on
any change, and its reader can take the reply.

Applying a curve also reports the battery level, and both actions raise a desktop
notification (notify-send) naming what was done and the battery. Silence it with
--no-notify or ATK_N9_NO_NOTIFY=1.

The built-in curves were swept from ATK Hub's own preset list over the DevTools
protocol (capture/sweep.py) with the byte capture on, so they match what the hub
itself writes.
"""

import argparse
import json
import os
import select
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "native"))
import atk_serial  # noqa: E402  device discovery, serial settings

BAND_COUNT = 10
FRAME_VALUES = BAND_COUNT + 1
EQ_CLASS = 3
EQ_SUB = 0x20
EQ_FIXED = 0x05  # fixed byte observed after EQ_SUB in ATK Hub EQ writes
BUFFER_SIZE = 64
ACK_TIMEOUT = 1.0
WAKE_RETRIES = 1      # the first frame after idle can wake the headset without a reply
WAKE_RETRY_DELAY = 0.5
DB_LIMIT = 30  # sanity guard, not a documented device limit

# class 0 reg 0x03 carries one packed byte: bit 7 = charging, low 7 bits = percent.
BATTERY_CLASS = 0
BATTERY_REG = 0x03
BATTERY_PUSH = 0x83  # same register, unsolicited flavour
BATTERY_TIMEOUT = 1.0

# Band names exactly as ATK Hub labels them, low to high.
BAND_LABELS = ["32", "64", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
BAND_INDEX = {label.lower(): index for index, label in enumerate(BAND_LABELS)}

PRESETS = {
    "apex": [-1, 0, 0, -1, 1, 3, 4, 2, 1, 0, 0],
    "crossfire": [-5, -4, -2, 0, 3, 3, 3, 1, 0, -1, 0],
    "cs2": [-4, -4, -1, 0, 2, 5, 4, 1, 0, -2, 0],
    "customization": [2, 1, 1, 0, -1, 0, 1, 1, 1, -1, 0],
    "delta force": [0, 0, 5, 3, 5, 2, 3, 2, 0, -5, 0],
    "delta force 2": [-3, -5, -2, 0, 1, 2, 3, 2, 0, -2, 0],
    "flat": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "naraka": [3, 2, 0, 0, 2, 3, 3, 2, 0, -1, 0],
    "naraka-2": [-2, -1, 0, 0, 2, 3, 3, 2, 0, -1, 0],
    "overwatch": [-2, -2, 0, 1, 2, 3, 4, 2, 0, -1, 0],
    "pop": [1, -1, 1, 0, -1, 0, 1, -2, -1, 0, 0],
    "pubg": [-2, -2, -1, -1, 1, 2, 3, 2, 0, -2, 0],
    "pubg2": [-4, -3, -1, 0, 1, 3, 3, 2, 0, -1, 0],
    "valorant": [-3, -3, -1, 0, 2, 2, 4, 3, 1, 1, 0],
    "valorant 2": [-2, -1, 0, 5, -2, 1, 3, 2, -3, -1, 0],
}

USAGE = __doc__.split("\n\n", 1)[1].strip()


def fail(message):
    print(f"eq: {message}", file=sys.stderr)
    return 1


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "atk-n9" / "eq.json"


def load_store():
    try:
        store = json.loads(config_path().read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise ValueError(f"cannot read {config_path()}: {error}")
    return store if isinstance(store, dict) else {}


def save_store(store):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, indent=2) + "\n")


def known_presets(store):
    presets = {name: list(values) for name, values in PRESETS.items()}
    for name, values in (store.get("presets") or {}).items():
        if isinstance(values, list) and len(values) in (BAND_COUNT, FRAME_VALUES):
            if len(values) == BAND_COUNT:
                values = list(values) + [0]
            presets[name] = [int(value) for value in values]
    return presets


def lookup(store, name):
    presets = known_presets(store)
    wanted = "".join(character for character in name.lower() if character.isalnum())
    for preset_name, values in presets.items():
        if wanted == "".join(c for c in preset_name.lower() if c.isalnum()):
            return preset_name, values
    matches = [
        preset_name
        for preset_name in presets
        if "".join(c for c in preset_name.lower() if c.isalnum()).startswith(wanted)
    ]
    if len(matches) == 1:
        return matches[0], presets[matches[0]]
    if matches:
        raise ValueError(f"'{name}' is ambiguous: {', '.join(sorted(matches))}")
    raise ValueError(
        f"unknown preset '{name}'; known: {', '.join(sorted(presets))} "
        "(add one with 'eq save')"
    )


def parse_bands(text):
    tokens = text.replace(",", " ").split()
    if len(tokens) == BAND_COUNT:
        tokens.append("0")  # trailing flag byte
    if len(tokens) != FRAME_VALUES:
        raise ValueError(
            f"expected {BAND_COUNT} bands ({' '.join(BAND_LABELS)}) or {FRAME_VALUES} values, "
            f"got {len(tokens)}"
        )
    try:
        values = [int(token) for token in tokens]
    except ValueError:
        raise ValueError("band values must be whole dB numbers") from None
    for value in values:
        if not -DB_LIMIT <= value <= DB_LIMIT:
            raise ValueError(f"band value {value} is outside ±{DB_LIMIT} dB")
    return values


def frame(values):
    """Build the 64 byte buffer ATK Hub sends: [len][class][sub][size][bands...]."""
    payload = bytes([EQ_SUB, EQ_FIXED]) + bytes(value & 0xFF for value in values)
    packet = bytes([len(payload), EQ_CLASS]) + payload
    return packet + bytes(BUFFER_SIZE - len(packet))


def query_frame(register):
    """Build a class 0 read request, e.g. for the battery register."""
    packet = bytes([2, BATTERY_CLASS, register, 0x00])
    return packet + bytes(BUFFER_SIZE - len(packet))


def extract_packets(buf):
    """Extract complete [len][class][payload] packets from buf.

    Returns (packets, remaining_bytes). Leading padding zeros are skipped.
    Incomplete trailing packets stay in remaining_bytes for the next read.
    """
    found = []
    index = 0
    while index < len(buf) and buf[index] == 0:
        index += 1
    buf = buf[index:]
    index = 0
    while index < len(buf):
        size = buf[index]
        if size == 0:
            break
        if index + size + 2 > len(buf):
            break
        found.append((buf[index + 1], bytes(buf[index + 2 : index + size + 2])))
        index += size + 2
    return found, bytes(buf[index:])


def packets(buffer):
    """Split a 64 byte buffer into [class][payload] packets, ignoring padding."""
    found, _ = extract_packets(buffer)
    return found


def holders(path):
    """Other processes that currently have this tty open."""
    target = os.path.realpath(path)
    found = []
    for link in Path("/proc").glob("[0-9]*/fd/*"):
        try:
            if os.path.realpath(link) != target:
                continue
            pid = int(link.parts[-3])
            if pid == os.getpid():
                continue
            try:
                name = os.readlink(f"/proc/{pid}/exe").rsplit("/", 1)[-1]
            except OSError:
                name = "?"
            found.append(f"{pid} ({name})")
        except OSError:
            continue
    return found


def write_all(fd, data):
    while data:
        written = os.write(fd, data)
        data = data[written:]


class DeviceError(Exception):
    """The headset is missing or already owned by another process."""


def open_device(device=None, force=False):
    try:
        path = device or atk_serial.find_device()
    except FileNotFoundError as error:
        raise DeviceError(str(error)) from None

    busy = holders(path)
    if busy and not force:
        raise DeviceError(
            f"{path} is already open by {', '.join(busy)}; close ATK Hub: it re-applies "
            "its own curve and its reader may take the reply (--force overrides)"
        )

    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        atk_serial.configure(fd)
    except Exception:
        os.close(fd)
        raise
    return fd, path, busy


class PacketReader:
    """Persistent packet reader for one serial fd.

    Keeps incomplete bytes and complete unmatched packets between calls, so a
    frame split across reads or an unsolicited packet arriving next to a reply
    is not lost.
    """

    def __init__(self, fd):
        self.fd = fd
        self.buf = bytearray()
        self.packets = deque()

    def _read(self, timeout):
        ready, _, _ = select.select([self.fd], [], [], timeout)
        if not ready:
            return
        try:
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            return
        if not data:
            return
        self.buf.extend(data)
        found, rest = extract_packets(self.buf)
        self.buf = bytearray(rest)
        self.packets.extend(found)

    def wait_for(self, pick, timeout):
        """Return the first value accepted by pick(cls, payload), or None.

        Matching packets are consumed; unmatched complete packets stay queued
        for a later call.
        """
        deadline = time.monotonic() + timeout
        while True:
            for index, (cls, payload) in enumerate(self.packets):
                value = pick(cls, payload)
                if value is not None:
                    del self.packets[index]
                    return value
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._read(remaining)

    def drain(self, timeout):
        """Collect all queued packets plus anything arriving before timeout."""
        packets = list(self.packets)
        self.packets.clear()
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._read(remaining)
            if self.packets:
                packets.extend(self.packets)
                self.packets.clear()
        return packets


def write_curve(reader, values):
    """Send the whole curve, return the ack payload or None if it never comes.

    The first write after idle can be swallowed while the headset wakes up, so
    resend it once after a short pause. The curve write is idempotent.
    """
    def pick(cls, payload):
        if cls == EQ_CLASS and payload[:1] == bytes([EQ_SUB]):
            return payload
        return None

    for attempt in range(WAKE_RETRIES + 1):
        write_all(reader.fd, frame(values))
        reply = reader.wait_for(pick, ACK_TIMEOUT)
        if reply is not None:
            return reply
        if attempt < WAKE_RETRIES:
            time.sleep(WAKE_RETRY_DELAY)
    return None


def decode_battery(value):
    """Decode class 0 reg 0x03 byte: bit 7 = charging, low 7 bits = percent."""
    return value & 0x7F, bool(value & 0x80)


def read_battery(reader):
    """Poll the battery register and return (percent, charging), or None.

    Both the poll reply (reg 0x03) and the unsolicited push (0x83) carry the
    same packed byte: bit 7 is set while charging and the low seven bits are
    the percentage. Keep the newest value seen in the reply window; a push
    arriving just after the poll is accepted too.
    """
    for attempt in range(WAKE_RETRIES + 1):
        write_all(reader.fd, query_frame(BATTERY_REG))
        value = None
        for cls, payload in reader.drain(BATTERY_TIMEOUT):
            if cls != BATTERY_CLASS or len(payload) < 3:
                continue
            if payload[0] in (BATTERY_REG, BATTERY_PUSH):
                value = payload[2]
        if value is not None:
            return decode_battery(value)
        if attempt < WAKE_RETRIES:
            time.sleep(WAKE_RETRY_DELAY)
    return None


def notify(summary, body, disabled=False):
    """Desktop notification, silently skipped when unavailable or disabled."""
    if disabled or os.environ.get("ATK_N9_NO_NOTIFY"):
        return
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.run(
            ["notify-send", "-a", "ATK N9", summary, body],
            check=False,
            timeout=5,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def command_list(store):
    presets = known_presets(store)
    last = store.get("last") or {}
    print(f"bands: {' '.join(BAND_LABELS)}  (Hz, low to high)")
    for name in sorted(presets):
        origin = "built-in" if name in PRESETS else "saved"
        print(f"{name:14} {origin:8} {', '.join(f'{value:+d}' for value in presets[name])}")
    if last.get("name"):
        print(f"\nlast applied: {last['name']} "
              f"({', '.join(f'{value:+d}' for value in last['bands'])})")
    return 0


def show_battery(device=None, force=False, no_notify=False, json_out=False):
    """Report the battery on its own, with no curve to apply."""
    try:
        fd, _path, _busy = open_device(device, force)
    except DeviceError as error:
        return fail(str(error))
    try:
        battery = read_battery(PacketReader(fd))
    finally:
        os.close(fd)

    if battery is None:
        return fail("the headset did not report a battery level")
    percent, charging = battery
    suffix = " (charging)" if charging else ""
    if json_out:
        print(json.dumps({"battery": percent, "charging": charging}))
    else:
        print(f"battery: {percent}%{suffix}")
    notify("ATK N9", f"Battery: {percent}%{suffix}", no_notify)
    return 0


def command_battery(argv):
    parser = argparse.ArgumentParser(prog="eq battery", description="show the battery state")
    parser.add_argument("--no-notify", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--device")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of human-readable text")
    options = parser.parse_args(argv)
    return show_battery(options.device, options.force, options.no_notify, options.json)


def main(argv):
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0

    if not argv or argv[0] == "battery":
        return command_battery(argv[1:])

    try:
        store = load_store()
    except ValueError as error:
        return fail(str(error))

    command = argv[0]
    if command == "list":
        return command_list(store)

    if command == "save":
        parser = argparse.ArgumentParser(prog="eq save", description="store a curve")
        parser.add_argument("name")
        parser.add_argument("--bands", help="11 comma separated dB values")
        options = parser.parse_args(argv[1:])
        if options.bands:
            try:
                values = parse_bands(options.bands)
            except ValueError as error:
                return fail(str(error))
        else:
            last = store.get("last") or {}
            if not last.get("bands"):
                return fail("no curve to save yet; pass --bands")
            values = [int(value) for value in last["bands"]]
        store.setdefault("presets", {})[options.name] = values
        save_store(store)
        print(f"saved '{options.name}': {', '.join(f'{value:+d}' for value in values)}")
        return 0

    if command == "band":
        args = list(argv[1:])
        positional = []
        device = None
        force = False
        no_notify = False
        index = 0
        while index < len(args):
            arg = args[index]
            if arg == "--force":
                force = True
            elif arg == "--no-notify":
                no_notify = True
            elif arg == "--device":
                index += 1
                if index >= len(args):
                    return fail("--device requires a path")
                device = args[index]
            elif arg.startswith("--device="):
                device = arg.split("=", 1)[1]
            elif arg.startswith("--"):
                return fail(f"unknown option: {arg}")
            else:
                positional.append(arg)
            index += 1
        if len(positional) != 2:
            return fail(
                "usage: eq band <band_name_or_index> <db> "
                "[--device PATH] [--force] [--no-notify]"
            )
        index_token, db_token = positional
        slot = BAND_INDEX.get(index_token.lower())
        if slot is None and index_token.isdigit():
            slot = int(index_token) if 0 <= int(index_token) < len(BAND_LABELS) else None
        if slot is None:
            return fail(
                f"band must be one of {', '.join(BAND_LABELS)} Hz "
                f"or an index 0..{len(BAND_LABELS) - 1}"
            )
        try:
            db = int(db_token)
        except ValueError:
            return fail("band value must be a whole dB number")
        if not -DB_LIMIT <= db <= DB_LIMIT:
            return fail(f"band value {db} is outside ±{DB_LIMIT} dB")
        last = store.get("last") or {}
        if not last.get("bands"):
            return fail("no curve to edit yet; apply a preset or --bands first")
        values = [int(value) for value in last["bands"]]
        values[slot] = db
        label = f"last with {BAND_LABELS[slot]} Hz at {db:+d} dB"
        options = argparse.Namespace(device=device, force=force, no_notify=no_notify)
        _apply(values, label, store, options)
        return 0

    parser = argparse.ArgumentParser(prog="eq", usage=USAGE, add_help=False)
    parser.add_argument("name", nargs="?")
    parser.add_argument("--bands")
    parser.add_argument("--band", nargs=2, action="append", metavar=("INDEX", "DB"))
    parser.add_argument("--from", dest="base")
    parser.add_argument("--print", dest="show_only", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-notify", action="store_true")
    parser.add_argument("--device")
    options, extra = parser.parse_known_args(argv)
    if extra:
        return fail(f"unexpected argument(s): {' '.join(extra)}")

    conflicts = []
    if options.bands and options.band:
        conflicts.append("--bands and --band together")
    if options.name and options.bands:
        conflicts.append("preset name and --bands together")
    if options.name and options.base:
        conflicts.append("preset name and --from together")
    if options.bands and options.base:
        conflicts.append("--bands and --from together")
    if conflicts:
        return fail("conflicting options: " + "; ".join(conflicts))

    if not (options.name or options.bands or options.band or options.base):
        # flags with nothing to apply: report the battery instead of re-applying "last"
        return show_battery(options.device, options.force, options.no_notify)

    label = None
    try:
        if options.bands:
            values, label = parse_bands(options.bands), "custom"
        elif options.name:
            label, values = lookup(store, options.name)
        elif options.base:
            label, values = lookup(store, options.base)
        else:
            last = store.get("last") or {}
            if last.get("bands"):
                values, label = [int(value) for value in last["bands"]], "last"
            else:
                values, label = [0] * FRAME_VALUES, "flat"
        if options.band:
            for index, value in options.band:
                slot = BAND_INDEX.get(index.lower())
                if slot is None and index.isdigit():
                    slot = int(index) if 0 <= int(index) < len(BAND_LABELS) else None
                if slot is None:
                    return fail(
                        f"band must be one of {', '.join(BAND_LABELS)} Hz "
                        f"or an index 0..{len(BAND_LABELS) - 1}"
                    )
                try:
                    db = int(value)
                except ValueError:
                    return fail("band value must be a whole dB number")
                if not -DB_LIMIT <= db <= DB_LIMIT:
                    return fail(f"band value {db} is outside ±{DB_LIMIT} dB")
                values[slot] = db
                label = f"{label} with {BAND_LABELS[slot]} Hz at {db:+d} dB"
    except ValueError as error:
        return fail(str(error))

    if options.show_only:
        print(f"{label}: {', '.join(f'{value:+d}' for value in values)}")
        print(f"tx  {frame(values).hex(' ')}")
        return 0

    _apply(values, label, store, options)
    return 0


def _apply(values, label, store, options):
    """Write a curve to the headset, report battery, notify, and save state."""
    try:
        fd, _path, busy = open_device(options.device, options.force)
    except DeviceError as error:
        return fail(str(error))

    reader = PacketReader(fd)
    try:
        reply = write_curve(reader, values)
        if reply is None:
            hint = (
                f"; {', '.join(busy)} is also on the port and may have read the reply"
                if busy
                else ""
            )
            return fail(f"no reply from the headset (write not acknowledged){hint}")
        if reply[1:2] != b"\x00":
            return fail(f"headset rejected the curve: {reply.hex(' ')}")
        battery = read_battery(reader)
    finally:
        os.close(fd)

    print(f"applied {label}: {', '.join(f'{value:+d}' for value in values)}")
    print(f"  tx  {frame(values)[:15].hex(' ')}")
    print(f"  ack {reply.hex(' ')}")
    if battery is not None:
        percent, charging = battery
        suffix = " (charging)" if charging else ""
        battery_text = f"{percent}%{suffix}"
        print(f"  battery {battery_text}")
        body = f"EQ: {label}\nBattery: {battery_text}"
    else:
        print("  battery unknown")
        body = f"EQ: {label}"
    notify("ATK N9", body, options.no_notify)

    store["last"] = {"name": label, "bands": values}
    try:
        save_store(store)
    except OSError as error:
        print(f"eq: applied, but could not save state: {error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
