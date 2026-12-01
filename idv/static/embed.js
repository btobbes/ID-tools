/* IDV embed loader. Defines window.IDV = { open(options) }.
   Classic script, ES2020, no dependencies. Styles are applied through the
   CSSOM (element.style) so it works on pages with a strict style-src CSP. */
(function () {
  "use strict";
  if (window.IDV && typeof window.IDV.open === "function") return;

  var Z = 2147483000;

  function css(el, styles) {
    Object.keys(styles).forEach(function (k) { el.style[k] = styles[k]; });
    return el;
  }

  function resolveContainer(container) {
    if (!container) return null;
    if (typeof container === "string") {
      var el = document.querySelector(container);
      if (!el) throw new Error("IDV.open: container not found: " + container);
      return el;
    }
    if (container.nodeType === 1) return container;
    throw new Error("IDV.open: container must be a selector or an element");
  }

  function open(options) {
    options = options || {};
    if (!options.url) throw new Error("IDV.open: options.url is required");
    var url = new URL(options.url, window.location.href);
    var origin = url.origin;
    var onEvent = typeof options.onEvent === "function" ? options.onEvent : null;
    var onComplete = typeof options.onComplete === "function" ? options.onComplete : null;
    var container = resolveContainer(options.container);
    var closed = false;
    var ready = false;

    var iframe = document.createElement("iframe");
    iframe.src = url.href;
    iframe.title = "Identity verification";
    iframe.setAttribute("allow", "camera; microphone; fullscreen");
    iframe.setAttribute("allowfullscreen", "");
    css(iframe, { border: "0", display: "block", width: "100%", background: "transparent" });

    var overlay = null;
    var card = null;
    var closeBtn = null;
    var mql = null;
    var prevOverflow = "";
    var prevFocus = document.activeElement;

    function applyLayout() {
      if (!overlay) return;
      var mobile = mql.matches;
      css(overlay, { padding: mobile ? "0" : "48px 16px 16px" });
      css(card, {
        maxWidth: mobile ? "none" : "480px",
        maxHeight: mobile ? "none" : "760px",
        borderRadius: mobile ? "0" : "12px",
        boxShadow: mobile ? "none" : "0 12px 40px rgba(0,0,0,0.35)"
      });
      // On desktop the close button sits above the card. On a phone the app's
      // own close button is used once it has loaded, so ours only shows until then.
      css(closeBtn, mobile
        ? { top: "8px", right: "8px", color: "#111827", background: "rgba(255,255,255,0.9)" }
        : { top: "-46px", right: "0", color: "#ffffff", background: "rgba(0,0,0,0.35)" });
      closeBtn.style.display = mobile && ready ? "none" : "flex";
    }

    function emit(evt) {
      if (onEvent) {
        try { onEvent(evt); } catch (err) { setTimeout(function () { throw err; }); }
      }
    }

    function onMessage(event) {
      if (event.origin !== origin) return;
      if (event.source !== iframe.contentWindow) return;
      var data = event.data;
      if (!data || typeof data !== "object" || data.source !== "idv" || typeof data.type !== "string") return;
      if (data.type === "idv.ready") {
        ready = true;
        if (overlay) applyLayout();
      }
      emit(data);
      if (data.type === "idv.completed" && onComplete) {
        try { onComplete(data); } catch (err) { setTimeout(function () { throw err; }); }
      }
      if (data.type === "idv.closed" && overlay) close();
    }

    function onKey(event) {
      if (event.key === "Escape") userClose();
    }

    function userClose() {
      if (closed) return;
      close();
      emit({ source: "idv", type: "idv.closed", sessionId: null, initiator: "embed" });
    }

    function close() {
      if (closed) return;
      closed = true;
      window.removeEventListener("message", onMessage);
      if (overlay) {
        document.removeEventListener("keydown", onKey);
        if (mql) {
          if (mql.removeEventListener) mql.removeEventListener("change", applyLayout);
          else if (mql.removeListener) mql.removeListener(applyLayout);
        }
        document.documentElement.style.overflow = prevOverflow;
        if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
        if (prevFocus && typeof prevFocus.focus === "function") {
          try { prevFocus.focus(); } catch (e) { /* ignore */ }
        }
      } else if (iframe.parentNode) {
        iframe.parentNode.removeChild(iframe);
      }
    }

    window.addEventListener("message", onMessage);

    if (container) {
      var tall = container.clientHeight >= 400;
      css(iframe, { height: tall ? "100%" : "720px", minHeight: "560px" });
      container.appendChild(iframe);
    } else {
      overlay = css(document.createElement("div"), {
        position: "fixed", top: "0", right: "0", bottom: "0", left: "0",
        zIndex: String(Z), background: "rgba(15,23,42,0.6)",
        display: "flex", alignItems: "center", justifyContent: "center",
        boxSizing: "border-box"
      });
      overlay.setAttribute("role", "dialog");
      overlay.setAttribute("aria-modal", "true");
      overlay.setAttribute("aria-label", "Identity verification");

      card = css(document.createElement("div"), {
        position: "relative", width: "100%", height: "100%",
        background: "#ffffff", boxSizing: "border-box"
      });
      var frameWrap = css(document.createElement("div"), {
        width: "100%", height: "100%", overflow: "hidden", borderRadius: "inherit"
      });
      css(iframe, { height: "100%" });

      closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.setAttribute("aria-label", "Close verification");
      css(closeBtn, {
        position: "absolute", width: "40px", height: "40px", padding: "0",
        border: "0", borderRadius: "50%", cursor: "pointer",
        alignItems: "center", justifyContent: "center", zIndex: "1"
      });
      var ns = "http://www.w3.org/2000/svg";
      var svg = document.createElementNS(ns, "svg");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("width", "22");
      svg.setAttribute("height", "22");
      svg.setAttribute("aria-hidden", "true");
      var path = document.createElementNS(ns, "path");
      path.setAttribute("d", "M6 6l12 12M18 6L6 18");
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", "currentColor");
      path.setAttribute("stroke-width", "2");
      path.setAttribute("stroke-linecap", "round");
      svg.appendChild(path);
      closeBtn.appendChild(svg);
      closeBtn.addEventListener("click", userClose);

      frameWrap.appendChild(iframe);
      card.appendChild(frameWrap);
      card.appendChild(closeBtn);
      overlay.appendChild(card);
      // Backdrop clicks deliberately do nothing, so a stray tap cannot lose progress.

      mql = window.matchMedia("(max-width: 600px), (max-height: 600px)");
      if (mql.addEventListener) mql.addEventListener("change", applyLayout);
      else if (mql.addListener) mql.addListener(applyLayout);
      applyLayout();

      prevOverflow = document.documentElement.style.overflow;
      document.documentElement.style.overflow = "hidden";
      document.addEventListener("keydown", onKey);
      document.body.appendChild(overlay);
      try { iframe.focus(); } catch (e) { /* ignore */ }
    }

    return { close: close, iframe: iframe };
  }

  window.IDV = { open: open };
})();
