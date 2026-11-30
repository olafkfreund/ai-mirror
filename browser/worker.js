importScripts("viewport.js");

const nativeHost = "org.aimirror.browser";
let armed = null;
let revision = 0;

function disarm() {
  revision++;
  const previous = armed;
  armed = null;
  if (previous) {
    previous.port.disconnect();
    chrome.action.setBadgeText({tabId: previous.tab, text: ""}).catch(() => {});
  }
}

async function current(tab, expectedWindow) {
  const [windows, frame] = await Promise.all([
    chrome.windows.getAll({windowTypes: ["normal", "popup", "app", "devtools"]}),
    chrome.webNavigation.getFrame({tabId: tab, frameId: 0}),
  ]);
  if (windows.length !== 1 || !windows[0].focused || windows[0].type !== "normal" ||
      windows[0].id !== expectedWindow || !frame || frame.documentLifecycle !== "active" ||
      !/^https?:\/\//.test(frame.url)) throw new Error("scope");
  const [active] = await chrome.tabs.query({active: true, windowId: expectedWindow});
  if (!active || active.id !== tab || active.incognito) throw new Error("scope");
  return frame.documentId;
}

chrome.action.onClicked.addListener(async ({id: tab, windowId: window}) => {
  disarm();
  const version = revision;
  try {
    const document = await current(tab, window);
    const [witness] = await chrome.scripting.executeScript({
      target: {tabId: tab, documentIds: [document]},
      func: () => document.hasFocus() && document.visibilityState === "visible",
    });
    if (revision !== version || !witness?.result || witness.documentId !== document || witness.frameId !== 0 ||
        await current(tab, window) !== document || revision !== version) return;

    const port = chrome.runtime.connectNative(nativeHost);
    const session = {tab, window, document, port};
    armed = session;
    port.onDisconnect.addListener(() => {
      if (armed === session) {
        armed = null;
        revision++;
        chrome.action.setBadgeText({tabId: tab, text: ""}).catch(() => {});
      }
    });
    port.onMessage.addListener(async message => {
      if (armed !== session) return;
      if (message.op === "armed") {
        await chrome.action.setBadgeText({tabId: tab, text: "ON"}).catch(() => {});
        return;
      }
      if (message.op !== "read" || typeof message.nonce !== "string") {
        disarm();
        return;
      }
      try {
        if (await current(tab, window) !== document) throw new Error("scope");
        const [result] = await chrome.scripting.executeScript({
          target: {tabId: tab, documentIds: [document]},
          func: readViewport,
        });
        if (armed !== session || !result || result.documentId !== document || result.frameId !== 0 ||
            await current(tab, window) !== document || armed !== session) throw new Error("scope");
        port.postMessage({op: "result", nonce: message.nonce, tab, window, document, body: result.result});
      } catch (_) {
        if (armed === session) disarm();
      }
    });
    port.postMessage({op: "arm", tab, window, document});
  } catch (_) {
    if (revision === version) disarm();
  }
});

function navigating(details) {
  if (armed && details.tabId === armed.tab && details.frameId === 0) disarm();
}
chrome.webNavigation.onBeforeNavigate.addListener(navigating);
chrome.webNavigation.onCommitted.addListener(navigating);
chrome.webNavigation.onHistoryStateUpdated.addListener(navigating);
chrome.webNavigation.onReferenceFragmentUpdated.addListener(navigating);
chrome.tabs.onRemoved.addListener(tab => { if (armed?.tab === tab) disarm(); });
chrome.tabs.onActivated.addListener(({tabId}) => { if (armed && armed.tab !== tabId) disarm(); });
chrome.windows.onCreated.addListener(() => { if (armed) disarm(); });
chrome.windows.onFocusChanged.addListener(id => {
  // The consent overlay can temporarily take keyboard focus from Chromium.
  if (armed && id !== chrome.windows.WINDOW_ID_NONE && armed.window !== id) disarm();
});
