/* Loaded on the owner's dedicated <browser> only. No web-facing privileged functions. */
if (!this.altNetContactFrameLoaded) {
  this.altNetContactFrameLoaded = true;
  function currentPanel() {
    const win = content, doc = win?.document;
    return win && win === win.top && doc && !doc.nodePrincipal.isSystemPrincipal &&
      doc.nodePrincipal.originNoSuffix === "resource://altnet-workspace" &&
      /^resource:\/\/altnet-workspace\/index\.html(?:#section\/[a-z0-9/-]{1,64})?$/.test(doc.documentURI);
  }
  addEventListener("altnet:contact-ready", event => {
    if (currentPanel() && event.target === content) {
      sendAsyncMessage("AltNet:ContactReady", {inner:content.windowGlobalChild.innerWindowId});
    }
  }, true, true);
  addMessageListener("AltNet:ContactPreview", message => {
    const {inner,uri} = message.data;
    if (!currentPanel() || content.windowGlobalChild.innerWindowId !== inner || typeof uri !== "string" ||
        uri.length > 6*1024*1024 || !/^alt:\/\/(?:contact\/v1\/[A-Za-z0-9_-]+|join\/(?:v1\/[A-Za-z0-9_-]{160}|v[23]\/[A-Za-z0-9_-]{260,1400}))$/.test(uri)) return;
    const detail = Cu.cloneInto({uri},content);
    content.dispatchEvent(new content.CustomEvent("altnet:contact-invite", {detail}));
  });
}
