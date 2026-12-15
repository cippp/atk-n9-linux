"use strict";

const HOST = "pro.atk.n9_linux";
const ACTIONS = new Set(["open", "write", "setSignals", "getSignals", "close"]);
const clients = new Set();

// One native host is shared; replies follow the most recently connected Hub tab.
let activeClient;
let nativePort;
let closeTimer;
let reconnectTimer;

const post = (port, message) => {
  if (!clients.has(port)) return;
  try {
    port.postMessage(message);
  } catch {}
};

const connectNative = () => {
  if (nativePort) return nativePort;

  const port = chrome.runtime.connectNative(HOST);
  nativePort = port;
  port.onMessage.addListener((message) => {
    if (activeClient) post(activeClient, message);
  });
  port.onDisconnect.addListener(() => {
    if (nativePort !== port) return;

    const error = chrome.runtime.lastError?.message ?? "Native host disconnected";
    nativePort = undefined;
    if (activeClient) post(activeClient, { event: "error", error });

    if (clients.size && !reconnectTimer) {
      reconnectTimer = setTimeout(() => {
        reconnectTimer = undefined;
        connectNative();
      }, 250);
    }
  });
  return port;
};

const cancelClose = () => {
  if (!closeTimer) return;
  clearTimeout(closeTimer);
  closeTimer = undefined;
};

const closeWhenIdle = () => {
  cancelClose();
  closeTimer = setTimeout(() => {
    closeTimer = undefined;
    if (clients.size || !nativePort) return;

    const port = nativePort;
    nativePort = undefined;
    try {
      port.disconnect();
    } catch {}
  }, 3000);
};

chrome.runtime.onConnect.addListener((client) => {
  if (client.name !== "atk-n9-native") {
    client.disconnect();
    return;
  }

  cancelClose();
  clients.add(client);
  activeClient = client;
  connectNative();

  client.onMessage.addListener((message) => {
    if (
      client !== activeClient ||
      !Number.isInteger(message?.requestId) ||
      !ACTIONS.has(message.action)
    ) {
      return;
    }

    if (
      message.action === "write" &&
      (!Array.isArray(message.data) || message.data.length > 4096)
    ) {
      post(client, {
        requestId: message.requestId,
        ok: false,
        error: "Invalid serial payload",
      });
      return;
    }

    try {
      connectNative().postMessage(message);
    } catch (error) {
      post(client, {
        requestId: message.requestId,
        ok: false,
        error: error.message,
      });
    }
  });

  client.onDisconnect.addListener(() => {
    clients.delete(client);
    if (activeClient === client) activeClient = [...clients].at(-1);
    if (!clients.size) closeWhenIdle();
  });
});
