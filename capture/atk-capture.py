#!/usr/bin/env python3
"""Inspect the ATK N9 capture log written by native/native_host.py.

  atk-capture.py path                 print the active log path
  atk-capture.py mark "label"         append a marker line (user action)
  atk-capture.py show [--since S]     print raw lines, optionally only recent ones
  atk-capture.py frames [--since S]  session transcript: markers + TX/RX packets
  atk-capture.py decode [--since S]  transcript with packets split and decoded
  atk-capture.py bursts [--gap G] [--since S]
                                      group traffic into bursts (UI action vs. idle poll)

Frame layout (each buffer is 64 bytes, zero padded):
    [len] [class] [payload ...]      total size = len + 2
"""

import os
import sys
import time
from pathlib import Path


def log_path():
    override = os.environ.get("ATK_N9_LOG")
    if override:
        return Path(override)
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "atk-n9" / "capture.log"


def parse(line):
    parts = line.split()
    if not parts:
        return None
    try:
        stamp = float(parts[0])
    except ValueError:
        return None
    data = None
    if " data=" in line:  # data is always the trailing field, hex bytes are spaced
        hexbytes = line.split(" data=", 1)[1].split()
        data = bytes(int(byte, 16) for byte in hexbytes)
    return {
        "stamp": stamp,
        "line": line,
        "event": parts[2] if len(parts) > 2 else "?",
        "data": data,
    }


def read(since=None):
    path = log_path()
    if not path.exists():
        sys.exit(f"no capture log yet: {path}")
    records = [record for record in (parse(line) for line in path.read_text().splitlines()) if record]
    if since is not None:
        cutoff = time.time() - since
        records = [record for record in records if record["stamp"] >= cutoff]
    return path, records


def since_arg(argv):
    if "--since" in argv:
        return float(argv[argv.index("--since") + 1])
    return None


HEADER = 16  # bytes always shown, so the packet header stays readable


def split_packets(data):
    """Split one 64 byte buffer into [len][class][payload] packets."""
    packets = []
    index = 0
    while index < len(data):
        size = data[index]
        if size == 0:  # zero padding up to the end of the buffer
            break
        if index + size + 2 > len(data):
            packets.append((data[index + 1], data[index + 2 :], "TRUNCATED"))
            break
        packets.append((data[index + 1], data[index + 2 : index + size + 2], None))
        index += size + 2
    return packets


def hexdump(data):
    """Compact hex: the zero padding of fixed 64 byte packets is collapsed."""
    head, tail = data[:HEADER], data[HEADER:]
    end = len(tail)
    while end and tail[end - 1] == 0:
        end -= 1
    parts = [" ".join(f"{byte:02x}" for byte in head)]
    if end:
        parts.append(" ".join(f"{byte:02x}" for byte in tail[:end]))
    if zeros := len(tail) - end:
        parts.append(f"00x{zeros}" if not end else f"· 00x{zeros}")
    return "  ".join(parts)


def main(argv):
    command = argv[1] if len(argv) > 1 else "path"

    if command == "path":
        print(log_path())
        return 0

    if command == "mark":
        note = " ".join(argv[2:]) or "mark"
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.time()
        iso = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stamp))
        with path.open("a") as handle:
            handle.write(f"{stamp:.6f} {iso}.{int(stamp % 1 * 1e6):06d} mark note={note}\n")
        print(f"marked: {note}")
        return 0

    if command == "bursts":
        args = argv[2:]
        gap = float(args[args.index("--gap") + 1]) if "--gap" in args else 1.5
        path, records = read(since_arg(args))
        print(f"# {path} (burst gap {gap:g}s)")
        if not records:
            print("no traffic in range")
            return 0
        origin = records[0]["stamp"]

        def describe(record):
            event = record["event"]
            if event in ("tx", "rx"):
                arrow = "HOST->DEV" if event == "tx" else "DEV->HOST"
                for cls, payload, note in split_packets(record["data"]):
                    text = f"  {arrow}  class={cls} payload={payload.hex(' ') or '-'}"
                    return_lines.append(text + (f"  {note}" if note else ""))
                return
            if event in ("serial-open", "serial-close", "session-start", "session-end"):
                return_lines.append(f"  -- {event}")

        burst = []
        previous = None

        def flush():
            if not burst:
                return
            start = burst[0]["stamp"]
            span = burst[-1]["stamp"] - start
            print(f"\n--- burst +{start - origin:8.3f}  span={span:.2f}s  events={len(burst)} ---")
            print("\n".join(return_lines))

        return_lines = []
        for record in records:
            if record["event"] == "mark":
                flush()
                burst, return_lines = [], []
                print(f"\n==== {record['line'].split('note=', 1)[-1]} ====")
                previous = record
                continue
            if previous is not None and record["stamp"] - previous["stamp"] > gap:
                flush()
                burst, return_lines = [], []
            burst.append(record)
            describe(record)
            previous = record
        flush()
        return 0

    if command == "decode":
        path, records = read(since_arg(argv[2:]))
        print(f"# {path}")
        first = None
        for record in records:
            stamp = record["stamp"]
            if first is None:
                first = stamp
            offset = f"+{stamp - first:7.3f}"
            event = record["event"]
            if event in ("tx", "rx"):
                arrow = "HOST->DEV" if event == "tx" else "DEV->HOST"
                for cls, payload, note in split_packets(record["data"]):
                    detail = f"class={cls} len={len(payload)} payload={payload.hex(' ') or '-'}"
                    print(f"{offset}  {arrow}  {detail}{'  ' + note if note else ''}")
            elif event == "mark":
                print(f"{offset}  ---- MARK: {record['line'].split('note=', 1)[-1]} ----")
            elif event in ("serial-open", "serial-close", "session-start", "session-end"):
                print(f"{offset}  == {event}")
        return 0

    if command == "show":
        path, records = read(since_arg(argv[2:]))
        print(f"# {path}")
        for record in records:
            print(record["line"])
        return 0

    if command == "frames":
        path, records = read(since_arg(argv[2:]))
        print(f"# {path}")
        first = None
        for record in records:
            stamp = record["stamp"]
            if first is None:
                first = stamp
            offset = f"+{stamp - first:7.3f}"
            event = record["event"]
            if event in ("tx", "rx"):
                label = "HOST->DEV" if event == "tx" else "DEV->HOST"
                print(f"{offset}  {label}  {hexdump(record['data'])}")
            elif event == "mark":
                note = record["line"].split("note=", 1)[-1]
                print(f"{offset}  ---- MARK: {note} ----")
            elif event in ("session-start", "session-end"):
                print(f"{offset}  == {record['line']}")
            elif event == "serial-open":
                print(f"{offset}  == port opened")
            elif event == "serial-close":
                print(f"{offset}  == port closed")
            else:
                print(f"{offset}  == {event}  {record['line'].split(' ', 3)[-1]}")
        return 0

    sys.exit(f"unknown command: {command}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
