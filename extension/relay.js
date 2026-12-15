(() => {
  "use strict";

  const REQUEST = "atk-n9-linux:request";
  const RESPONSE = "atk-n9-linux:response";
  let port;
  let reconnectTimer;

  const sendToPage = (message) => {
    window.postMessage({ source: RESPONSE, ...message }, location.origin);
  };

  const connect = () => {
    if (port) return port;

    port = chrome.runtime.connect({ name: "atk-n9-native" });
    port.onMessage.addListener(sendToPage);
    port.onDisconnect.addListener(() => {
      const error = chrome.runtime.lastError?.message ?? "Extension bridge disconnected";
      port = undefined;
      sendToPage({ event: "error", error });

      if (!reconnectTimer) {
        reconnectTimer = setTimeout(() => {
          reconnectTimer = undefined;
          try {
            connect();
          } catch {}
        }, 250);
      }
    });
    return port;
  };

  window.addEventListener("message", (event) => {
    if (
      event.source !== window ||
      event.origin !== location.origin ||
      event.data?.source !== REQUEST
    ) {
      return;
    }

    const { source: _source, ...message } = event.data;
    try {
      connect().postMessage(message);
    } catch (error) {
      sendToPage({
        requestId: message.requestId,
        ok: false,
        error: error.message,
      });
    }
  });

  connect();
})();
