/* EDMORE gateway shim (edmore_nomad.gateway): injected at the top of every page the gateway serves.
 *
 * The twins' pages and workbenches assume they own a host: they fetch root-absolute paths ("/api", "/images") and
 * open sockets on other ports of the same host ("ws://<host>:8777"). Behind NOMAD (JupyterHub, jupyter-server-proxy)
 * everything lives under one origin and a path prefix, and the gateway serves each twin server at <gateway>/p/<port>/.
 * This script rewrites the URLs the page builds at run time:
 *   - same host, another (known) port        -> <gateway>/p/<port>/...
 *   - same origin, a path outside the gateway -> <gateway>/p/<this page's port>/...
 * for fetch, XMLHttpRequest, WebSocket, EventSource, window.open and the src / href of elements.
 */
(function () {
  "use strict";
  var RECV = __EDMORE_RECV__;     // path the gateway received for this page, e.g. "/p/8780/twin"
  var PORT = __EDMORE_PORT__;     // the twin server that answered, e.g. "8780"
  var PORTS = __EDMORE_PORTS__;   // twin servers the gateway forwards to
  var path = location.pathname;
  var GW = path.length >= RECV.length && path.slice(path.length - RECV.length) === RECV
    ? path.slice(0, path.length - RECV.length)
    : path.split("/p/" + PORT)[0];
  GW = GW.replace(/\/+$/, "");
  var APP = GW + "/p/" + PORT;
  window.__EDMORE_GATEWAY__ = GW;
  var LOCAL = {"127.0.0.1": 1, "localhost": 1, "0.0.0.0": 1};

  function fix(url) {
    if (url === undefined || url === null) return url;
    var s = String(url);
    if (!s || /^(data|blob|javascript|about|mailto):/i.test(s) || s.charAt(0) === "#") return url;
    var u;
    try { u = new URL(s, location.href); } catch (e) { return url; }
    var ws = u.protocol === "ws:" || u.protocol === "wss:";
    if (!ws && u.protocol !== "http:" && u.protocol !== "https:") return url;
    var sameHost = u.hostname === location.hostname || LOCAL[u.hostname];
    var otherPort = u.port && u.port !== location.port;
    var target = null;
    if (sameHost && otherPort && PORTS.indexOf(u.port) >= 0) {
      target = GW + "/p/" + u.port + u.pathname;
    } else if (u.host === location.host && u.pathname.indexOf(GW + "/p/") !== 0) {
      target = APP + u.pathname;
    }
    if (target === null) return url;
    var https = location.protocol === "https:";
    var proto = ws ? (https ? "wss:" : "ws:") : location.protocol;
    return proto + "//" + location.host + target + u.search + u.hash;
  }
  window.__edmoreFix = fix;

  var _fetch = window.fetch;
  if (_fetch) {
    window.fetch = function (input, init) {
      if (typeof Request !== "undefined" && input instanceof Request) {
        var f = fix(input.url);
        if (f !== input.url) input = new Request(f, input);
        return _fetch.call(this, input, init);
      }
      return _fetch.call(this, fix(input), init);
    };
  }
  var _open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url) {
    var a = Array.prototype.slice.call(arguments);
    a[1] = fix(url);
    return _open.apply(this, a);
  };
  function wrapCtor(name) {
    var C = window[name];
    if (!C) return;
    var W = function (url, opt) { return opt === undefined ? new C(fix(url)) : new C(fix(url), opt); };
    W.prototype = C.prototype;
    ["CONNECTING", "OPEN", "CLOSING", "CLOSED"].forEach(function (k) { if (k in C) W[k] = C[k]; });
    window[name] = W;
  }
  wrapCtor("WebSocket");
  wrapCtor("EventSource");
  var _wopen = window.open;
  window.open = function (url) {
    var a = Array.prototype.slice.call(arguments);
    a[0] = fix(url);
    return _wopen.apply(window, a);
  };

  // src / href set from scripts (img.src = "/live.jpg", a.href = "/twin")
  [["HTMLImageElement", "src"], ["HTMLScriptElement", "src"], ["HTMLIFrameElement", "src"],
   ["HTMLSourceElement", "src"], ["HTMLAnchorElement", "href"], ["HTMLLinkElement", "href"],
   ["HTMLFormElement", "action"]].forEach(function (pair) {
    var C = window[pair[0]];
    if (!C) return;
    var d = Object.getOwnPropertyDescriptor(C.prototype, pair[1]);
    if (!d || !d.set) return;
    Object.defineProperty(C.prototype, pair[1], {
      configurable: true, enumerable: d.enumerable,
      get: d.get, set: function (v) { d.set.call(this, fix(v)); }
    });
  });
  var _setAttr = Element.prototype.setAttribute;
  Element.prototype.setAttribute = function (name, value) {
    var n = String(name).toLowerCase();
    if (n === "src" || n === "href" || n === "action") value = fix(value);
    return _setAttr.call(this, name, value);
  };
  // markup added later (innerHTML): rewrite src / href of new elements
  function sweep(root) {
    if (!root || !root.querySelectorAll) return;
    var els = root.querySelectorAll("[src],[href],[action]");
    for (var i = 0; i < els.length; i++) {
      ["src", "href", "action"].forEach(function (n) {
        var v = els[i].getAttribute(n);
        if (v) { var f = fix(v); if (f !== v) _setAttr.call(els[i], n, f); }
      });
    }
  }
  if (window.MutationObserver) {
    new MutationObserver(function (muts) {
      muts.forEach(function (m) {
        for (var i = 0; i < m.addedNodes.length; i++) {
          var n = m.addedNodes[i];
          if (n.nodeType === 1) { sweep(n.parentNode || n); }
        }
      });
    }).observe(document.documentElement, {childList: true, subtree: true});
  }
})();
