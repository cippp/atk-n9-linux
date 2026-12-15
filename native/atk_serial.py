"""Shared ATK N9 serial device discovery and tty setup (Linux only)."""

import glob
import os
import termios
import time
from pathlib import Path

DEVICE_IDS = {
    (0x373B, 0x11CA),
    (0x373B, 0x11CB),
    (0x373B, 0x1203),
    (0x373B, 0x1204),
}


def tty_usb_ids(name):
    path = (Path("/sys/class/tty") / name / "device").resolve()
    for parent in (path, *path.parents):
        try:
            vendor = int((parent / "idVendor").read_text().strip(), 16)
            product = int((parent / "idProduct").read_text().strip(), 16)
            return vendor, product
        except (FileNotFoundError, ValueError):
            continue
    return None


def find_device():
    paths = sorted(glob.glob("/dev/serial/by-id/*"))
    paths.extend(sorted(glob.glob("/dev/ttyACM*")))
    for path in paths:
        if tty_usb_ids(Path(path).resolve().name) in DEVICE_IDS:
            return path
    raise FileNotFoundError("ATK N9 serial interface not found")


def find_device_with_retries(retries=10, delay=0.5):
    """Find the ATK N9 serial interface, retrying while the device is not ready.

    A cold plug can take a second or two for /dev/ttyACM* to appear; retry so
    the first initialization after plug-in does not fail immediately.
    """
    last_error = None
    for _attempt in range(retries):
        try:
            return find_device()
        except FileNotFoundError as error:
            last_error = error
            time.sleep(delay)
    raise last_error if last_error else FileNotFoundError("ATK N9 serial interface not found")


def configure(fd):
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB)
    attrs[2] |= termios.CS8 | termios.CREAD | termios.CLOCAL
    if hasattr(termios, "CRTSCTS"):
        attrs[2] &= ~termios.CRTSCTS
    attrs[3] = 0
    attrs[4] = termios.B9600
    attrs[5] = termios.B9600
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    termios.tcflush(fd, termios.TCIOFLUSH)
