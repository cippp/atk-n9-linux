#!/usr/bin/env python3
"""Click every EQ preset in ATK Hub and record the curve the hub writes to the headset.

Needs a browser started with --remote-debugging-port and ATK_N9_CAPTURE=1, with the
ATK Hub page open on the equalizer, e.g.:

    capture/sweep.py Close Pop Valorant "Valorant 2" ...

Prints a table and writes capture/presets.json. Uses a real trusted mouse click when the
preset is the topmost element at its own coordinates, and falls back to synthetic events
otherwise.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdp  # noqa: E402

STATE = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
LOG = Path(os.environ.get("ATK_N9_LOG") or Path(STATE) / "atk-n9" / "capture.log")

PROBE_JS = """
(() => {
  const wanted = %s;
  const nodes = [...document.querySelectorAll('*')].filter((node) =>
    node.getClientRects().length && node.children.length === 0 &&
    (node.textContent || '').trim() === wanted);
  if (!nodes.length) return null;
  const node = nodes[0];
  const target = node.closest('.action, button, [role=button], li, .customDrop') || node;
  const rect = target.getBoundingClientRect();
  const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
  const top = document.elementFromPoint(x, y);
  return {
    x, y,
    cls: String(target.className).slice(0, 48),
    onTop: Boolean(top && (top === target || target.contains(top) || top.contains(target))),
  };
})()
"""

SYNTHETIC_JS = """
(() => {
  const wanted = %s;
  const nodes = [...document.querySelectorAll('*')].filter((node) =>
    node.getClientRects().length && node.children.length === 0 &&
    (node.textContent || '').trim() === wanted);
  if (!nodes.length) return false;
  const target = nodes[0].closest('.action, button, [role=button], li, .customDrop') || nodes[0];
  for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
    target.dispatchEvent(new MouseEvent(type, {bubbles: true, cancelable: true, view: window}));
  }
  return true;
})()
"""


def last_curve_after(since):
    """Newest class 3 sub 0x20 write in the capture log after the given time."""
    try:
        lines = LOG.read_text().splitlines()
    except FileNotFoundError:
        return None
    for line in reversed(lines):
        if " tx " not in line or " data=" not in line:
            continue
        try:
            stamp = float(line.split()[0])
        except ValueError:
            continue
        if stamp < since:
            break
        tokens = line.split(" data=")[1].split()
        if len(tokens) < 15 or tokens[:4] != ["0d", "03", "20", "05"]:
            continue
        raw = [int(token, 16) for token in tokens[4:15]]
        bands = [value - 256 if value > 127 else value for value in raw[:10]]
        return {"bands": bands, "trailing": raw[10], "stamp": stamp, "raw": " ".join(tokens[:15])}
    return None


async def sweep(names, target, port, pause):
    page = cdp.pick_target(port, target)
    results = {}
    async with cdp.connect(page["webSocketDebuggerUrl"], max_size=None) as websocket:
        session = cdp.Session(websocket)
        for name in names:
            before = time.time()
            probe = await session.evaluate(PROBE_JS % json.dumps(name))
            if not probe:
                print(f"{name:16} NOT FOUND on the page", flush=True)
                results[name] = None
                continue
            if probe["onTop"]:
                for kind in ("mousePressed", "mouseReleased"):
                    await session.call(
                        "Input.dispatchMouseEvent",
                        type=kind, x=probe["x"], y=probe["y"], button="left", clickCount=1,
                    )
                how = "click"
            else:
                await session.evaluate(SYNTHETIC_JS % json.dumps(name))
                how = "synthetic"
            await asyncio.sleep(pause)
            curve = last_curve_after(before - 0.05)
            results[name] = curve
            if curve:
                bands = " ".join(f"{value:+d}" for value in curve["bands"])
                print(f"{name:16} {how:9} {bands}   trailing={curve['trailing']}", flush=True)
            else:
                print(f"{name:16} {how:9} NO EQ WRITE (closest click target: {probe['cls']})", flush=True)
    return results


def main(argv):
    if not argv:
        sys.exit(__doc__)
    parser = argparse.ArgumentParser(prog="sweep.py")
    parser.add_argument("names", nargs="+")
    parser.add_argument("--target", default="v3-hub.atk.store")
    parser.add_argument("--port", type=int, default=cdp.DEFAULT_PORT)
    parser.add_argument("--pause", type=float, default=0.7)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "presets.json"))
    args = parser.parse_args(argv)

    results = asyncio.run(sweep(args.names, args.target, args.port, args.pause))
    found = {name: curve["bands"] for name, curve in results.items() if curve}
    Path(args.out).write_text(json.dumps(found, indent=2) + "\n")
    print(f"\n{len(found)}/{len(args.names)} presets recorded in {args.out}")
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
