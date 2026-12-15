(() => {
  "use strict";

  if (!/linux/i.test(navigator.userAgent)) return;

  const VENDOR_ID = 0x373b;
  const PRODUCT_IDS = [0x11ca, 0x11cb, 0x1203, 0x1204];
  const REQUEST = "atk-n9-linux:request";
  const RESPONSE = "atk-n9-linux:response";
  const pending = new Map();
  const openPorts = new Set();
  const nativePorts = new Map();
  let nextRequestId = 1;

  const isN9 = (vendorId, productId) =>
    vendorId === VENDOR_ID && PRODUCT_IDS.includes(productId);

  const rejectPending = (message) => {
    for (const request of pending.values()) {
      clearTimeout(request.timer);
      request.reject(new Error(message));
    }
    pending.clear();
    for (const port of openPorts) port.fail(message);
  };

  window.addEventListener("message", (event) => {
    if (
      event.source !== window ||
      event.origin !== location.origin ||
      event.data?.source !== RESPONSE
    ) {
      return;
    }

    const message = event.data;
    if (message.event === "data") {
      for (const port of openPorts) port.push(message.data);
      return;
    }
    if (message.event === "error") {
      rejectPending(message.error ?? "Native serial bridge failed");
      return;
    }

    const request = pending.get(message.requestId);
    if (!request) return;

    clearTimeout(request.timer);
    pending.delete(message.requestId);
    if (message.ok) request.resolve(message.result);
    else request.reject(new Error(message.error ?? "Native serial request failed"));
  });

  const callNative = (action, payload = {}) =>
    new Promise((resolve, reject) => {
      const requestId = nextRequestId++;
      const timer = setTimeout(() => {
        pending.delete(requestId);
        reject(new Error(`Native serial ${action} timed out`));
      }, 8000);

      pending.set(requestId, { resolve, reject, timer });
      window.postMessage(
        { source: REQUEST, requestId, action, ...payload },
        location.origin,
      );
    });

  class N9SerialPort {
    constructor(productId) {
      this.productId = productId;
      this.opened = false;
      this.controller = undefined;
      this.readable = null;
      this.writable = null;
    }

    get connected() {
      return this.opened;
    }

    getInfo() {
      return { usbVendorId: VENDOR_ID, usbProductId: this.productId };
    }

    async open(options) {
      if (this.opened) {
        throw new DOMException("The port is already open", "InvalidStateError");
      }

      let lastError;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          await callNative("open", { options });
          lastError = undefined;
          break;
        } catch (error) {
          lastError = error;
          if (attempt < 2) {
            await new Promise((resolve) => setTimeout(resolve, 300));
          }
        }
      }
      if (lastError) throw lastError;

      this.readable = new ReadableStream({
        start: (controller) => {
          this.controller = controller;
        },
      });
      this.writable = new WritableStream({
        write: (chunk) => {
          const bytes = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk);
          return callNative("write", { data: Array.from(bytes) });
        },
      });
      this.opened = true;
      openPorts.add(this);
      // ATK Hub has resolved its device filters and opened the controller; the
      // page can see the real Linux user agent from here on.
      restoreUserAgent();
    }

    async close() {
      if (!this.opened) return;
      try {
        await callNative("close");
      } finally {
        this.finish();
      }
    }

    setSignals(signals) {
      return callNative("setSignals", { signals });
    }

    getSignals() {
      return callNative("getSignals");
    }

    push(data) {
      if (!this.opened || !this.controller || !Array.isArray(data)) return;
      this.controller.enqueue(Uint8Array.from(data));
    }

    fail(message) {
      if (!this.opened) return;
      try {
        this.controller?.error(new DOMException(message, "NetworkError"));
      } catch {}
      this.reset();
    }

    finish() {
      try {
        this.controller?.close();
      } catch {}
      this.reset();
    }

    reset() {
      this.controller = undefined;
      this.readable = null;
      this.writable = null;
      this.opened = false;
      openPorts.delete(this);
    }
  }

  const nativePortFor = (productId) => {
    if (!nativePorts.has(productId)) {
      nativePorts.set(productId, new N9SerialPort(productId));
    }
    return nativePorts.get(productId);
  };

  let restoreUserAgent = () => {};

  const addConnectedProperty = (port) => {
    if (!port || "connected" in port) return;

    const prototype = Object.getPrototypeOf(port);
    if (!prototype || Object.hasOwn(prototype, "connected")) return;

    Object.defineProperty(prototype, "connected", {
      configurable: true,
      enumerable: true,
      get() {
        return this.readable !== null && this.writable !== null;
      },
    });
  };

  if (navigator.serial?.getPorts) {
    const serial = navigator.serial;
    const getPorts = serial.getPorts;

    Object.defineProperty(serial, "getPorts", {
      configurable: true,
      writable: true,
      async value(...args) {
        const ports = await Reflect.apply(getPorts, serial, args);
        return ports.map((port) => {
          const { usbVendorId, usbProductId } = port.getInfo();
          if (isN9(usbVendorId, usbProductId)) return nativePortFor(usbProductId);
          addConnectedProperty(port);
          return port;
        });
      },
    });
  }

  const exposeN9Controller = () => {
    const originalUserAgent = navigator.userAgent;
    const ownDescriptor = Object.getOwnPropertyDescriptor(navigator, "userAgent");
    let restored = false;

    const restore = () => {
      if (restored) return;
      restored = true;
      if (ownDescriptor) Object.defineProperty(navigator, "userAgent", ownDescriptor);
      else delete navigator.userAgent;
    };
    restoreUserAgent = restore;

    try {
      const windowsElectron = originalUserAgent
        .replace(/\([^)]*\)/, "(Windows NT 10.0; Win64; x64)")
        .concat(" Electron/37.0.0");
      Object.defineProperty(navigator, "userAgent", {
        configurable: true,
        enumerable: true,
        get: () => windowsElectron,
      });
    } catch (error) {
      console.error("ATK N9 bridge could not expose the controller", error);
      return false;
    }

    return true;
  };

  const controllerExposed = exposeN9Controller();

  const permissionState = async () => {
    const serialPorts = navigator.serial ? await navigator.serial.getPorts() : [];
    const hidDevices = navigator.hid ? await navigator.hid.getDevices() : [];
    return {
      serialSupported: Boolean(navigator.serial),
      hidSupported: Boolean(navigator.hid),
      serialGranted: serialPorts.some((port) => {
        const { usbVendorId, usbProductId } = port.getInfo();
        return isN9(usbVendorId, usbProductId);
      }),
      hidGranted: hidDevices.some((device) => isN9(device.vendorId, device.productId)),
    };
  };

  const mountPermissionPrompt = async () => {
    if (document.getElementById("atk-n9-linux")) return;

    const host = document.createElement("div");
    host.id = "atk-n9-linux";
    const root = host.attachShadow({ mode: "closed" });
    root.innerHTML = `
      <style>
        .box { position: fixed; left: 16px; bottom: 16px; z-index: 2147483647;
          width: 270px; padding: 12px; border: 1px solid #444; border-radius: 10px;
          background: #171719; color: #eee; box-shadow: 0 8px 24px #0008;
          font: 13px/1.4 system-ui, sans-serif; }
        p { margin: 6px 0 10px; color: #bbb; }
        button { width: 100%; padding: 8px; border: 0; border-radius: 7px;
          background: #65b7e8; color: #111; font: inherit; font-weight: 600; cursor: pointer; }
        button:disabled { opacity: .6; cursor: progress; }
        .error { color: #ff9c9c; }
      </style>
      <div class="box"><strong>ATK N9 Linux bridge</strong><p></p><button type="button"></button></div>
    `;
    document.documentElement.appendChild(host);

    const status = root.querySelector("p");
    const button = root.querySelector("button");
    let action;

    const render = async (reloadWhenReady = false) => {
      status.classList.remove("error");
      button.hidden = true;
      const state = await permissionState();

      if (!controllerExposed) {
        status.textContent = "This ATK Hub version could not be patched.";
        status.classList.add("error");
      } else if (!state.serialSupported || !state.hidSupported) {
        status.textContent = "This browser does not provide Web Serial and WebHID.";
        status.classList.add("error");
      } else if (!state.serialGranted) {
        status.textContent = "Grant serial access to the N9 device.";
        button.textContent = "Grant serial access";
        action = "serial";
        button.hidden = false;
      } else if (!state.hidGranted) {
        status.textContent = "Grant HID access to the N9 device.";
        button.textContent = "Grant HID access";
        action = "hid";
        button.hidden = false;
      } else if (reloadWhenReady) {
        status.textContent = "Ready. Reloading ATK Hub...";
        setTimeout(() => location.reload(), 400);
      } else {
        host.remove();
      }
    };

    button.addEventListener("click", async () => {
      button.disabled = true;
      status.classList.remove("error");
      try {
        if (action === "serial") {
          await navigator.serial.requestPort({
            filters: PRODUCT_IDS.map((usbProductId) => ({
              usbVendorId: VENDOR_ID,
              usbProductId,
            })),
          });
        } else {
          await navigator.hid.requestDevice({
            filters: PRODUCT_IDS.map((productId) => ({
              vendorId: VENDOR_ID,
              productId,
              usagePage: 12,
              usage: 1,
            })),
          });
        }
        await render(true);
      } catch (error) {
        if (error?.name !== "NotFoundError" && error?.name !== "AbortError") {
          status.textContent = error.message;
          status.classList.add("error");
        }
      } finally {
        button.disabled = false;
      }
    });

    await render();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountPermissionPrompt, { once: true });
  } else {
    mountPermissionPrompt();
  }
})();
