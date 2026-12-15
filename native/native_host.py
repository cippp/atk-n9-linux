#!/usr/bin/env python3

import json
import os
import select
import struct
import sys
import time
from pathlib import Path

from atk_serial import configure, find_device_with_retries


MAX_MESSAGE = 64 * 1024
MAX_WRITE = 4096
MAX_LOG = 32 * 1024 * 1024

# Byte-level capture for debugging and protocol work. Enable with ATK_N9_CAPTURE=1,
# override the destination with ATK_N9_LOG=/path/to/file.log
CAPTURE = os.environ.get("ATK_N9_CAPTURE", "") not in ("", "0")
_log_file = None


def log_path():
    override = os.environ.get("ATK_N9_LOG")
    if override:
        return Path(override)
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "atk-n9" / "capture.log"


def log(event, data=None, **fields):
    """Append one capture line. Diagnostics must never break the bridge."""
    global _log_file
    if not CAPTURE:
        return
    try:
        if _log_file is None:
            path = log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > MAX_LOG:
                path.replace(path.with_name(path.name + ".prev"))
            _log_file = path.open("a", buffering=1)
        stamp = time.time()
        line = [
            f"{stamp:.6f}",
            time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stamp))
            + f".{int(stamp % 1 * 1e6):06d}",
            event,
            *(f"{key}={value}" for key, value in fields.items()),
        ]
        if data is not None:
            line.append("data=" + " ".join(f"{byte:02x}" for byte in data))
        _log_file.write(" ".join(line) + "\n")
    except Exception:
        pass


def send(message):
    payload = json.dumps(message, separators=(",", ":")).encode()
    data = struct.pack("=I", len(payload)) + payload
    while data:
        written = os.write(sys.stdout.fileno(), data)
        data = data[written:]


class Host:
    def __init__(self):
        self.input = bytearray()
        self.serial_fd = None
        self.serial_path = None

    def open_serial(self):
        if self.serial_fd is not None:
            return self.serial_path

        path = find_device_with_retries()
        fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            configure(fd)
        except Exception:
            os.close(fd)
            raise
        self.serial_fd = fd
        self.serial_path = path
        log("serial-open", path=path)
        return path

    def close_serial(self):
        if self.serial_fd is not None:
            os.close(self.serial_fd)
            log("serial-close")
        self.serial_fd = None
        self.serial_path = None

    def write_serial(self, values):
        if self.serial_fd is None:
            raise ValueError("Serial interface is not open")
        if not isinstance(values, list) or not 0 < len(values) <= MAX_WRITE:
            raise ValueError("Invalid serial payload length")
        if any(type(value) is not int or not 0 <= value <= 255 for value in values):
            raise ValueError("Serial payload must contain bytes")

        data = bytes(values)
        log("tx", data=data)
        deadline = time.monotonic() + 2
        while data:
            try:
                written = os.write(self.serial_fd, data)
                data = data[written:]
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Serial write timed out")
                select.select([], [self.serial_fd], [], remaining)

    def reply(self, request_id, result=None, error=None):
        message = {"requestId": request_id, "ok": error is None}
        message["result" if error is None else "error"] = result if error is None else error
        if error is not None:
            log("error", request=request_id, error=error)
        send(message)

    def handle(self, message):
        request_id = message.get("requestId")
        action = message.get("action")
        if not isinstance(request_id, int) or not isinstance(action, str):
            return

        try:
            if action == "open":
                result = {"path": self.open_serial()}
            elif action == "write":
                values = message.get("data")
                self.write_serial(values)
                result = {"written": len(values)}
            elif action == "setSignals":
                log("setSignals", signals=json.dumps(message.get("signals")))
                result = True
            elif action == "getSignals":
                result = {
                    "clearToSend": True,
                    "dataCarrierDetect": False,
                    "dataSetReady": False,
                    "ringIndicator": False,
                }
                log("getSignals")
            elif action == "close":
                self.close_serial()
                result = True
            else:
                raise ValueError(f"Unsupported action: {action}")
            self.reply(request_id, result=result)
        except FileNotFoundError as error:
            self.reply(request_id, error=f"Device unavailable: {error}")
        except TimeoutError as error:
            self.reply(request_id, error=f"Serial timeout: {error}")
        except ValueError as error:
            self.reply(request_id, error=f"Invalid request: {error}")
        except OSError as error:
            self.reply(request_id, error=f"Serial I/O error: {error}")

    def read_browser(self):
        chunk = os.read(sys.stdin.fileno(), 65536)
        if not chunk:
            return False
        self.input.extend(chunk)

        while len(self.input) >= 4:
            size = struct.unpack("=I", self.input[:4])[0]
            if size > MAX_MESSAGE:
                raise ValueError("Native messaging frame is too large")
            if len(self.input) < size + 4:
                break

            payload = bytes(self.input[4 : size + 4])
            del self.input[: size + 4]
            self.handle(json.loads(payload))
        return True

    def read_serial(self):
        try:
            data = os.read(self.serial_fd, MAX_WRITE)
        except BlockingIOError:
            return
        except OSError as error:
            send({"event": "error", "error": f"OSError: {error}"})
            self.close_serial()
            return
        if data:
            log("rx", data=data)
            send({"event": "data", "data": list(data)})

    def run(self):
        log("session-start", pid=os.getpid(), log=log_path())
        try:
            while True:
                readers = [sys.stdin.fileno()]
                if self.serial_fd is not None:
                    readers.append(self.serial_fd)
                ready, _, _ = select.select(readers, [], [], 1)

                if sys.stdin.fileno() in ready and not self.read_browser():
                    return
                if self.serial_fd is not None and self.serial_fd in ready:
                    self.read_serial()
        finally:
            self.close_serial()
            log("session-end", pid=os.getpid())


if __name__ == "__main__":
    Host().run()
