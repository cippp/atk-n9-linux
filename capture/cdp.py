#!/usr/bin/env python3
"""Drive a running Chromium based browser over the DevTools protocol.

    cdp.py targets [match]                  list page targets
    cdp.py eval --target SUB --js 'expr'    evaluate JS in the page
    cdp.py click --target SUB --text 'X'    click the element with that text
    cdp.py click --target SUB --selector 'css'   click the first matching element
    cdp.py close --keep SUB                 close every page target not matching SUB

`--target` is a substring of the target URL, `--port` defaults to 9222.
Output of eval is printed as JSON, so it stays usable from shell scripts.
"""

import argparse
import asyncio
import json
import sys
import urllib.request

try:
    from websockets.asyncio.client import connect
except ImportError:  # older websockets
    from websockets import connect

DEFAULT_PORT = 9222


def http_json(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as response:
        return json.load(response)


def page_targets(port, match=None):
    targets = http_json(port, "/json")
    pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    if match:
        pages = [t for t in pages if match in t.get("url", "")]
    return pages


def pick_target(port, match):
    pages = page_targets(port, match)
    if not pages:
        sys.exit(f"cdp: no page target matching '{match}'")
    # the last one listed is the most recently created
    return pages[-1]


class Session:
    def __init__(self, websocket):
        self.websocket = websocket
        self.next_id = 1

    async def call(self, method, **params):
        message_id = self.next_id
        self.next_id += 1
        await self.websocket.send(json.dumps({"id": message_id, "method": method, "params": params}))
        while True:
            reply = json.loads(await self.websocket.recv())
            if reply.get("id") != message_id:
                continue
            if "error" in reply:
                raise RuntimeError(reply["error"].get("message", "protocol error"))
            return reply.get("result", {})

    async def evaluate(self, expression):
        result = await self.call(
            "Runtime.evaluate",
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
            userGesture=True,
        )
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"].get("text", "JS error"))
        return result.get("result", {}).get("value")


FIND_JS = """
(() => {
  const wanted = %s;
  const nodes = [...document.querySelectorAll('*')].filter((node) => {
    const text = (node.textContent || '').trim();
    return text === wanted && node.getClientRects().length > 0;
  });
  // prefer the deepest match, which is usually the clickable element itself
  const node = nodes.sort((a, b) => b.compareDocumentPosition(a) & 4 ? 1 : -1).pop() || nodes[0];
  if (!node) return null;
  const rect = node.getBoundingClientRect();
  return {tag: node.tagName, cls: node.className, x: rect.x + rect.width / 2,
          y: rect.y + rect.height / 2, w: rect.width, h: rect.height};
})()
"""


SELECTOR_JS = """
(() => {
  const node = document.querySelector(%s);
  if (!node || !node.getClientRects().length) return null;
  const rect = node.getBoundingClientRect();
  return {tag: node.tagName, cls: String(node.className).slice(0, 60),
          x: rect.x + rect.width / 2, y: rect.y + rect.height / 2,
          w: rect.width, h: rect.height};
})()
"""


async def run(args):
    if args.command == "targets":
        for target in page_targets(args.port, args.match):
            print(f"{target['id']}  {target['url'][:70]:70}  {target['title'][:40]}")
        return 0

    if args.command == "close":
        pages = page_targets(args.port)
        closed = 0
        for target in pages:
            if args.keep and args.keep in target["url"]:
                continue
            http_json(args.port, f"/json/close/{target['id']}")
            closed += 1
        print(f"closed {closed} page target(s), kept {len(pages) - closed}")
        return 0

    target = pick_target(args.port, args.target)
    async with connect(target["webSocketDebuggerUrl"], max_size=None) as websocket:
        session = Session(websocket)
        if args.command == "eval":
            print(json.dumps(await session.evaluate(args.js), indent=2))
            return 0

        if args.command == "click":
            if args.selector:
                rect = await session.evaluate(SELECTOR_JS % json.dumps(args.selector))
            else:
                rect = await session.evaluate(FIND_JS % json.dumps(args.text))
            if not rect:
                sys.exit(f"cdp: nothing clickable for {args.text or args.selector!r}")
            for kind in ("mousePressed", "mouseReleased"):
                await session.call(
                    "Input.dispatchMouseEvent",
                    type=kind,
                    x=rect["x"],
                    y=rect["y"],
                    button="left",
                    clickCount=1,
                )
            print(json.dumps(rect))
            return 0

    sys.exit(f"cdp: unknown command {args.command}")


def main(argv):
    parser = argparse.ArgumentParser(prog="cdp.py", description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=["targets", "eval", "click", "close"])
    parser.add_argument("match", nargs="?")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--target", help="substring of the target url")
    parser.add_argument("--js", help="expression to evaluate")
    parser.add_argument("--text", help="exact visible text of the element to click")
    parser.add_argument("--selector", help="css selector of the element to click")
    parser.add_argument("--keep", help="url substring of the target to keep open")
    args = parser.parse_args(argv)
    if args.command in ("eval", "click") and not args.target:
        parser.error("--target is required")
    if args.command == "eval" and not args.js:
        parser.error("--js is required")
    if args.command == "click" and not (args.text or args.selector):
        parser.error("--text or --selector is required")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
