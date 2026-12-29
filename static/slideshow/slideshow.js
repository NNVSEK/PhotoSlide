/* PhotoSlide viewer. Plain ES5 so older TV browsers and old iPads (iOS 9 / Safari 9) cope. */
/* ---- compatibility for old browsers (e.g. iPad mini 1, iOS 9.3.5): only fills in what is missing ---- */
(function () {
  if (!Object.assign) {
    Object.assign = function (t) {
      for (var i = 1; i < arguments.length; i++) { var s = arguments[i]; if (s) for (var k in s) if (Object.prototype.hasOwnProperty.call(s, k)) t[k] = s[k]; }
      return t;
    };
  }
  var EP = window.Element && Element.prototype;
  if (EP && !EP.matches) EP.matches = EP.webkitMatchesSelector || EP.msMatchesSelector;
  if (EP && !EP.closest) {
    EP.closest = function (sel) { var el = this; while (el && el.nodeType === 1) { if (el.matches(sel)) return el; el = el.parentElement; } return null; };
  }
  if (!window.fetch) {  // Safari < 10.1: a small fetch() on top of XMLHttpRequest (enough for this page)
    window.fetch = function (url, o) {
      o = o || {};
      return new Promise(function (resolve, reject) {
        var x = new XMLHttpRequest();
        x.open(o.method || "GET", url, true);
        x.withCredentials = o.credentials === "include";
        var h = o.headers || {};
        for (var k in h) if (Object.prototype.hasOwnProperty.call(h, k)) x.setRequestHeader(k, h[k]);
        x.onload = function () {
          var body = x.responseText;
          resolve({ ok: x.status >= 200 && x.status < 300, status: x.status,
            text: function () { return Promise.resolve(body); },
            json: function () { try { return Promise.resolve(JSON.parse(body)); } catch (e) { return Promise.reject(e); } } });
        };
        x.onerror = function () { reject(new TypeError("Network request failed")); };
        x.send(o.body == null ? null : o.body);
      });
    };
  }
  // Old engines without CSS grid get the simple layouts (see .legacy in slideshow.css)
  var grid = window.CSS && CSS.supports && (CSS.supports("display", "grid") || CSS.supports("display", "-webkit-grid"));
  if (!grid) document.documentElement.className += " legacy";
})();

(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var H = { "X-PhotoSlide": "1" };
  var stage = $("stage");

  var S = {
    items: [], order: [], pos: -1, version: null,
    settings: { layout: "single", tile_grid: "3x2", interval_seconds: 12, transition: "fade", shuffle: true, fit: "contain",
      show_clock: true, show_splash: true, clock_24h: false, show_date: true, show_caption: false, clock_color: "auto", clock_backdrop: false, panel_opacity: 0.85 },
    renderer: null, timer: null, paused: false, unlocked: false, pin: "", imgs: {}
  };

  // ------------------------------------------------------------------ helpers
  function api(path, opts) {
    opts = opts || {};
    opts.credentials = "same-origin";
    opts.headers = Object.assign({}, H, opts.headers || {});
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) { var e = new Error(j.detail || ("HTTP " + r.status)); e.status = r.status; throw e; }
        return j;
      });
    });
  }
  function postJSON(path, body) {
    return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  }
  var toastTimer;
  function toast(msg) {
    var t = $("toast"); t.textContent = msg; t.classList.remove("hidden");
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.classList.add("hidden"); }, 3000);
  }
  function shuffle(a) {
    for (var i = a.length - 1; i > 0; i--) { var j = Math.floor(Math.random() * (i + 1)); var t = a[i]; a[i] = a[j]; a[j] = t; }
    return a;
  }
  function el(tag, cls) { var e = document.createElement(tag); if (cls) e.className = cls; return e; }
  // ---- memory: low-memory screens (e.g. iPad mini 1, 512 MB) keep 5 photos instead of 60, get screen-sized
  // photos and a tiny pre-blurred background. Otherwise iOS closes Safari after a few dozen photos.
  var LOWMEM = /\blegacy\b/.test(document.documentElement.className) ||
    (navigator.deviceMemory && navigator.deviceMemory <= 1);
  var CACHE_MAX = LOWMEM ? 5 : 60;
  var SCREEN_PX = Math.round(Math.max(screen.width || 0, screen.height || 0) * (window.devicePixelRatio || 1));
  if (LOWMEM) document.documentElement.className += " lowmem";
  function sizeItems(items) {
    items.forEach(function (it) {
      if (it._sized) return;
      it._sized = true;
      if (!it.gif && SCREEN_PX && SCREEN_PX < 2560) it.src += "&w=" + SCREEN_PX;  // the server picks the nearest size
      if (LOWMEM) it.bg = "/img/" + it.id + "?blur=1&v=" + (it.src.split("v=")[1] || "").split("&")[0];
    });
    return items;
  }
  var cacheOrder = [];
  function preload(item) {
    return new Promise(function (res, rej) {
      var cached = S.imgs[item.src];
      if (cached && cached.complete && cached.naturalWidth) { touchCache(item.src); return res(cached); }
      var i = new Image(); i.onload = function () { S.imgs[item.src] = i; touchCache(item.src); trimCache(); res(i); }; i.onerror = rej; i.src = item.src;
    });
  }
  window.PhotoSlideDebug = function () { return { lowmem: !!LOWMEM, cached: cacheOrder.length, max: CACHE_MAX, screen: SCREEN_PX }; };
  function touchCache(k) { var n = cacheOrder.indexOf(k); if (n >= 0) cacheOrder.splice(n, 1); cacheOrder.push(k); }
  function trimCache() {
    while (cacheOrder.length > CACHE_MAX) {
      var k = cacheOrder.shift(), im = S.imgs[k];
      delete S.imgs[k];
      if (im && LOWMEM) { im.onload = null; im.src = "data:image/gif;base64,R0lGODlhAQABAAAAACw="; }  // let iOS free the pixels now
    }
  }
  function isPortrait(it) { return it.h > it.w * 1.1; }
  function paint(layer, item) {
    var bg = layer.querySelector(".ph-bg"), fg = layer.querySelector(".ph-fg");
    if (!bg) { bg = el("div", "ph-bg"); layer.appendChild(bg); }
    if (!fg) { fg = el("div", "ph-fg"); layer.appendChild(fg); }
    var u = "url('" + item.src + "')";
    bg.style.backgroundImage = item.bg ? "url('" + item.bg + "')" : u; fg.style.backgroundImage = u; fg.setAttribute("data-src", item.src);
  }

  // ------------------------------------------------------------------ clock
  function zoneParts(d, tz, h24) {
    if (!HAS_INTL) {  // old browsers: the server sends each zone's current UTC offset
      var off = (S.zoneOffsets || {})[tz];
      if (off == null) return { t: "--:--", ap: "", date: "" };
      var z = new Date(d.getTime() + off * 60000), h = z.getUTCHours(), m = ("0" + z.getUTCMinutes()).slice(-2), ap = "";
      if (!h24) { ap = h >= 12 ? "PM" : "AM"; h = h % 12 || 12; } else h = ("0" + h).slice(-2);
      return { t: h + ":" + m, ap: ap, date: DAYS[z.getUTCDay()].slice(0, 3) + ", " + MONTHS[z.getUTCMonth()].slice(0, 3) + " " + z.getUTCDate() };
    }
    try {
      var f = new Intl.DateTimeFormat(undefined, { timeZone: tz, hour: "numeric", minute: "2-digit", hour12: !h24 });
      var parts = f.formatToParts(d), t = "", ap = "";
      parts.forEach(function (p) { if (p.type === "dayPeriod") ap = p.value.toUpperCase(); else if (p.type === "hour" || p.type === "minute" || p.type === "literal") t += p.value; });
      if (h24) t = t.replace(/^(\d):/, "0$1:");
      var date = new Intl.DateTimeFormat(undefined, { timeZone: tz, weekday: "short", month: "short", day: "numeric" }).format(d);
      return { t: t.trim(), ap: ap, date: date };
    } catch (e) { return { t: "--:--", ap: "", date: tz }; }
  }
  function tickDual(d, s) {
    var html = "";
    [[s.clock1_label, s.clock1_tz], [s.clock2_label, s.clock2_tz]].forEach(function (z) {
      var p = zoneParts(d, z[1], s.clock_24h);
      html += '<div class="zc"><div class="zl"></div><div class="zt"></div>' + (s.show_date ? '<div class="zd"></div>' : "") + "</div>";
      z.push(p);
    });
    var box = $("zones");
    if (box.childElementCount !== 2 || box.dataset.date !== String(!!s.show_date)) { box.innerHTML = html; box.dataset.date = String(!!s.show_date); }
    [[s.clock1_label, s.clock1_tz], [s.clock2_label, s.clock2_tz]].forEach(function (z, i) {
      var p = zoneParts(d, z[1], s.clock_24h), c = box.children[i];
      c.querySelector(".zl").textContent = z[0] || "";
      c.querySelector(".zt").innerHTML = "";
      c.querySelector(".zt").appendChild(document.createTextNode(p.t));
      if (p.ap) { var sm = document.createElement("small"); sm.textContent = p.ap; c.querySelector(".zt").appendChild(sm); }
      if (s.show_date) c.querySelector(".zd").textContent = p.date;
    });
  }
  var HAS_INTL = !!(window.Intl && Intl.DateTimeFormat && Intl.DateTimeFormat.prototype.formatToParts);
  var DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  function longDate(d) {
    if (window.Intl && Intl.DateTimeFormat) return d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
    return DAYS[d.getDay()] + ", " + MONTHS[d.getMonth()] + " " + d.getDate();
  }
  function tick() {
    var d = new Date(), s = S.settings;
    $("clock").classList.toggle("dual", !!s.dual_clock);
    if (s.dual_clock) { tickDual(d, s); return; }
    var h = d.getHours(), m = ("0" + d.getMinutes()).slice(-2);
    if (s.clock_24h) $("time").textContent = ("0" + h).slice(-2) + ":" + m;
    else { var ap = h >= 12 ? "PM" : "AM"; h = h % 12 || 12; $("time").innerHTML = h + ":" + m + "<small>" + ap + "</small>"; }
    $("date").textContent = s.show_date ? longDate(d) : "";
  }
  setInterval(tick, 1000); tick();

  // Auto clock colour: measure how bright the photo is behind the clock.
  var canvas = document.createElement("canvas"); canvas.width = 32; canvas.height = 16;
  function clockContrast() {
    var c = $("clock"), mode = S.settings.clock_color;
    c.classList.toggle("backdrop", !!S.settings.clock_backdrop);
    if (mode !== "auto") { c.classList.toggle("dark", mode === "black"); return; }
    try {
      var r = c.getBoundingClientRect();
      var cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      var stack = document.elementsFromPoint ? document.elementsFromPoint(cx, cy) : [];
      var fg = null;
      for (var i = 0; i < stack.length; i++) {
        var e = stack[i];
        if (e.classList && e.classList.contains("ph-fg")) {
          var lay = e.closest(".layer"), mix = e.closest(".mix-layer");
          if ((lay && lay.classList.contains("show")) && (!mix || mix.classList.contains("show"))) { fg = e; break; }
        }
      }
      if (!fg) { c.classList.remove("dark"); return; }
      var img = S.imgs[fg.getAttribute("data-src")];
      if (!img || !img.naturalWidth) { c.classList.remove("dark"); return; }
      var b = fg.getBoundingClientRect(), iw = img.naturalWidth, ih = img.naturalHeight;
      var sx, sy, dx, dy;
      if (S.settings.fit === "stretch") { sx = b.width / iw; sy = b.height / ih; }
      else { var sc = S.settings.fit === "cover" ? Math.max(b.width / iw, b.height / ih) : Math.min(b.width / iw, b.height / ih); sx = sy = sc; }
      dx = b.left + (b.width - iw * sx) / 2; dy = b.top + (b.height - ih * sy) / 2;
      // intersect clock box with the drawn photo and its cell
      var x1 = Math.max(r.left, dx, b.left), y1 = Math.max(r.top, dy, b.top);
      var x2 = Math.min(r.right, dx + iw * sx, b.right), y2 = Math.min(r.bottom, dy + ih * sy, b.bottom);
      if (x2 - x1 < 4 || y2 - y1 < 4) { c.classList.remove("dark"); return; } // clock sits over the dark blurred border
      var ctx = canvas.getContext("2d");
      ctx.drawImage(img, (x1 - dx) / sx, (y1 - dy) / sy, (x2 - x1) / sx, (y2 - y1) / sy, 0, 0, 32, 16);
      var px = ctx.getImageData(0, 0, 32, 16).data, sum = 0;
      for (var k = 0; k < px.length; k += 4) sum += 0.2126 * px[k] + 0.7152 * px[k + 1] + 0.0722 * px[k + 2];
      var lum = sum / (px.length / 4) / 255;
      c.classList.toggle("dark", lum > 0.6);
    } catch (err) { c.classList.remove("dark"); }
  }

  // ------------------------------------------------------------------ playlist
  function buildOrder() {
    var ids = S.items.map(function (_, i) { return i; });
    S.order = S.settings.shuffle ? shuffle(ids) : ids;
    S.pos = -1;
  }
  function nextItem(dir) {
    if (!S.order.length) return null;
    dir = dir || 1;
    S.pos = (S.pos + dir + S.order.length) % S.order.length;
    if (S.pos === 0 && dir > 0 && S.settings.shuffle && S.order.length > 2) {
      var last = S.order[S.order.length - 1]; shuffle(S.order);
      if (S.order[0] === last) S.order.push(S.order.shift());
    }
    return S.items[S.order[S.pos]];
  }
  function layoutKey(s) { return [s.layout, s.tile_grid, s.fit, s.transition].join("|"); }
  function loadPlaylist(first) {
    return api("/api/playlist").then(function (p) {
      var rebuild = first || layoutKey(p.settings) !== layoutKey(S.settings) || p.version !== S.version;
      var orderChange = p.settings.shuffle !== S.settings.shuffle;
      S.zoneOffsets = p.zone_offsets || {};
      applySettings(p.settings);
      $("albumBtn").classList.toggle("on", !!p.play_only);
      if (p.version !== S.version || orderChange) { S.version = p.version; S.items = sizeItems(p.items); buildOrder(); }
      $("empty").classList.toggle("hidden", S.items.length > 0);
      if (rebuild) startRenderer();
    }).catch(function (e) { if (first) toast("Could not load photos: " + e.message); });
  }
  function applySettings(s) {
    S.settings = Object.assign(S.settings, s);
    document.body.className = document.body.className.replace(/\b(t|fit)-\w+/g, "").trim() +
      " t-" + (LOWMEM && S.settings.transition === "kenburns" ? "fade" : S.settings.transition) + " fit-" + S.settings.fit;
    document.documentElement.style.setProperty("--kb", (S.settings.interval_seconds + 2) + "s");
    document.documentElement.style.setProperty("--op", S.settings.panel_opacity);
    if (!S.settings.show_caption) $("caption").classList.add("hidden");
    $("clock").classList.toggle("off", !S.settings.show_clock);
    tick(); clockContrast();
  }
  setInterval(function () { loadPlaylist(false); }, 60000);

  // ------------------------------------------------------------------ renderers
  function schedule() {
    clearTimeout(S.timer); S.timer = null;
    if (S.paused || !S.items.length || !S.renderer) return;
    S.timer = setTimeout(function () { S.renderer.step(1); }, Math.max(3, S.settings.interval_seconds) * 1000);
  }
  function startRenderer() {
    clearTimeout(S.timer); stage.innerHTML = "";
    if (!S.items.length) { S.renderer = null; return; }
    var legacy = /\blegacy\b/.test(document.documentElement.className);  // no CSS grid: one photo at a time
    var mk = legacy ? SingleRenderer : ({ single: SingleRenderer, tile: TileRenderer, mix: MixRenderer }[S.settings.layout] || SingleRenderer);
    S.renderer = mk(); S.renderer.step(1);
  }
  function caption(item) {
    if (!S.settings.show_caption || S.settings.layout !== "single") { $("caption").classList.add("hidden"); return; }
    var txt = [];
    if (item.taken) txt.push(new Date(item.taken * 1000).toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" }));
    if (item.name) txt.push(item.name);
    $("caption").textContent = txt.join("  ·  "); $("caption").classList.toggle("hidden", !txt.length);
  }

  // one photo at a time, cross-fading between two layers
  function SingleRenderer() {
    var a = el("div", "layer"), b = el("div", "layer"); stage.appendChild(a); stage.appendChild(b);
    var front = a, back = b;
    return {
      step: function (dir) {
        var item = nextItem(dir); if (!item) return;
        preload(item).then(function () {
          paint(back, item); back.className = "layer"; void back.offsetWidth;
          back.classList.add("show"); front.classList.remove("show"); front.classList.add("leaving");
          var t = front; front = back; back = t;
          caption(item); clockContrast(); setTimeout(clockContrast, 1300);
        }).catch(function () {}).then(schedule);
      }
    };
  }

  // grid of tiles, one tile swaps per step
  function TileRenderer() {
    var g = (S.settings.tile_grid || "3x2").split("x"), cols = +g[0], rows = +g[1];
    var grid = el("div", "grid");
    grid.style.gridTemplateColumns = "repeat(" + cols + ", 1fr)"; grid.style.gridTemplateRows = "repeat(" + rows + ", 1fr)";
    stage.appendChild(grid);
    var cells = [], lastCell = -1, shown = {};
    for (var i = 0; i < cols * rows; i++) {
      var c = el("div", "cell"), l1 = el("div", "layer"), l2 = el("div", "layer");
      c.appendChild(l1); c.appendChild(l2); grid.appendChild(c);
      cells.push({ front: l1, back: l2, src: null });
    }
    function put(idx, item) {
      var cell = cells[idx];
      return preload(item).then(function () {
        paint(cell.back, item); cell.back.classList.add("show"); cell.front.classList.remove("show");
        var t = cell.front; cell.front = cell.back; cell.back = t;
        if (cell.src) delete shown[cell.src]; cell.src = item.src; shown[item.src] = 1;
      });
    }
    function pickFresh() { // avoid showing the same photo twice on screen when possible
      for (var tries = 0; tries < Math.min(8, S.items.length); tries++) { var it = nextItem(1); if (!shown[it.src]) return it; }
      return nextItem(1);
    }
    var started = false;
    return {
      step: function () {
        if (!started) {
          started = true;
          var jobs = cells.map(function (_, idx) { return put(idx, pickFresh()).catch(function () {}); });
          Promise.all(jobs).then(function () { clockContrast(); schedule(); });
          return;
        }
        var idx; do { idx = Math.floor(Math.random() * cells.length); } while (cells.length > 1 && idx === lastCell);
        lastCell = idx;
        put(idx, pickFresh()).catch(function () {}).then(function () { setTimeout(clockContrast, 1500); schedule(); });
      }
    };
  }

  // collage of 2-4 photos, whole collage cross-fades; template chosen from photo shapes
  var TEMPLATES = {
    duo:     { cols: "1fr 1fr", rows: "1fr", areas: ['"a b"'], need: ["P", "P"] },
    trio:    { cols: "1fr 1fr 1fr", rows: "1fr", areas: ['"a b c"'], need: ["P", "P", "P"] },
    bigleft: { cols: "2fr 1fr", rows: "1fr 1fr", areas: ['"a b"', '"a c"'], need: ["L", "A", "A"] },
    quad:    { cols: "1fr 1fr", rows: "1fr 1fr", areas: ['"a b"', '"c d"'], need: ["L", "L", "L", "L"] },
    mixed:   { cols: "1fr 1fr 1fr", rows: "1fr 1fr", areas: ['"a a b"', '"c d b"'], need: ["L", "P", "A", "A"] }
  };
  function MixRenderer() {
    var layers = [el("div", "mix-layer"), el("div", "mix-layer")], front = 0;
    layers.forEach(function (l) { stage.appendChild(l); });
    var lastTpl = "";
    function choose() {
      var peek = [], save = S.pos;
      for (var i = 0; i < 4; i++) peek.push(nextItem(1));
      S.pos = save;
      var pc = peek.filter(isPortrait).length, opts;
      if (S.items.length < 2) opts = ["duo"];
      else if (pc >= 3) opts = ["trio"];
      else if (pc === 2) opts = ["duo", "mixed"];
      else if (pc === 1) opts = ["mixed", "bigleft"];
      else opts = S.items.length >= 4 ? ["quad", "bigleft"] : ["bigleft"];
      var pool = opts.filter(function (o) { return o !== lastTpl; }); if (!pool.length) pool = opts;
      lastTpl = pool[Math.floor(Math.random() * pool.length)];
      return TEMPLATES[lastTpl];
    }
    return {
      step: function () {
        var tpl = choose(), n = tpl.need.length, got = [];
        for (var i = 0; i < n; i++) got.push(nextItem(1));
        // give tall cells portraits and wide cells landscapes where we can
        var assigned = [], left = got.slice();
        tpl.need.forEach(function (want) {
          var k = -1;
          for (var j = 0; j < left.length; j++) {
            if (want === "P" && isPortrait(left[j])) { k = j; break; }
            if (want === "L" && !isPortrait(left[j])) { k = j; break; }
          }
          if (k < 0) k = 0;
          assigned.push(left.splice(k, 1)[0]);
        });
        var back = layers[1 - front];
        back.innerHTML = "";
        var grid = el("div", "grid");
        grid.style.gridTemplateColumns = tpl.cols; grid.style.gridTemplateRows = tpl.rows;
        grid.style.gridTemplateAreas = tpl.areas.join(" ");
        var names = "abcd";
        assigned.forEach(function (item, idx) {
          var c = el("div", "cell"); c.style.gridArea = names[idx];
          var l = el("div", "layer show"); paint(l, item); c.appendChild(l); grid.appendChild(c);
        });
        back.appendChild(grid);
        Promise.all(assigned.map(function (it) { return preload(it).catch(function () {}); })).then(function () {
          void back.offsetWidth;
          back.classList.add("show"); layers[front].classList.remove("show"); front = 1 - front;
          setTimeout(clockContrast, 100); setTimeout(clockContrast, 1500);
        }).then(schedule);
      }
    };
  }

  // ------------------------------------------------------------------ idle UI + controls
  var idleTimer;
  function anyModal() { return !$("pinModal").classList.contains("hidden") || !$("settingsModal").classList.contains("hidden") || !$("albumModal").classList.contains("hidden") || !$("musicModal").classList.contains("hidden") || !$("confirm").classList.contains("hidden"); }
  function wake() {
    document.body.classList.remove("idle");
    clearTimeout(idleTimer);
    idleTimer = setTimeout(function () { if (!anyModal()) document.body.classList.add("idle"); }, 4000);
  }
  ["mousemove", "touchstart", "keydown"].forEach(function (e) { document.addEventListener(e, wake, { passive: true }); });
  wake();

  document.addEventListener("keydown", function (e) {
    if (anyModal()) { if (e.key === "Escape") closeAll(); return; }
    if (!S.renderer) return;
    if (e.key === "ArrowRight") S.renderer.step(1);
    else if (e.key === "ArrowLeft" && S.settings.layout === "single") S.renderer.step(-1);
    else if (e.key === "ArrowUp" || e.key === "AudioVolumeUp") { if (typeof nudgeVolume === "function") nudgeVolume(0.05); }
    else if (e.key === "ArrowDown" || e.key === "AudioVolumeDown") { if (typeof nudgeVolume === "function") nudgeVolume(-0.05); }
    else if (e.key === " " || e.key === "Enter") {
      if (document.activeElement === $("gear")) return;
      S.paused = !S.paused; toast(S.paused ? "Paused" : "Playing"); schedule();
    }
  });
  var tx0 = null;
  var ty0 = null;
  stage.addEventListener("touchstart", function (e) { tx0 = e.touches[0].clientX; ty0 = e.touches[0].clientY; }, { passive: true });
  stage.addEventListener("touchend", function (e) {
    if (tx0 == null || !S.renderer) return;
    if (S.volGesture) { tx0 = null; return; }
    var dx = e.changedTouches[0].clientX - tx0, dy = e.changedTouches[0].clientY - ty0; tx0 = null;
    if (Math.abs(dy) > Math.abs(dx)) return;  // mostly vertical: not a photo swipe
    // swipe right = next photo, swipe left = previous (tile layouts: any swipe shows new photos)
    if (Math.abs(dx) > 60) S.renderer.step(dx > 0 || S.settings.layout !== "single" ? 1 : -1);
  });
  window.addEventListener("resize", function () { clearTimeout(window._rz); window._rz = setTimeout(clockContrast, 300); });

  var wakeLock = null;
  function keepAwake() {
    if (navigator.wakeLock && document.visibilityState === "visible") {
      navigator.wakeLock.request("screen").then(function (l) { wakeLock = l; }).catch(function () {});
    }
  }
  document.addEventListener("visibilitychange", keepAwake); keepAwake();

  // ------------------------------------------------------------------ centered confirm
  function confirmBox(title, text, yes) {
    return new Promise(function (resolve) {
      $("cTitle").textContent = title; $("cText").textContent = text || ""; $("cYes").textContent = yes || "Yes";
      $("confirm").classList.remove("hidden");
      function done(v) { $("confirm").classList.add("hidden"); $("cYes").onclick = $("cNo").onclick = null; resolve(v); }
      $("cYes").onclick = function () { done(true); }; $("cNo").onclick = function () { done(false); };
    });
  }

  // ------------------------------------------------------------------ PIN + settings pop-ups
  function closeAll() {
    $("pinModal").classList.add("hidden"); $("settingsModal").classList.add("hidden");
    $("albumModal").classList.add("hidden"); $("musicModal").classList.add("hidden");
    S.pin = ""; drawDots(); $("pinErr").textContent = ""; wake();
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-close]"), function (b) { b.addEventListener("click", closeAll); });
  function withUnlock(then) {
    api("/api/status").then(function (s) {
      S.maxMb = s.max_upload_mb;
      S.afterUnlock = then;
      if (s.unlocked) then();
      else {
        $("lockMsg").textContent = s.pin_set ? "Unlocks upload and settings" : "No PIN set yet - set it in the admin console";
        $("pinModal").classList.remove("hidden");
      }
    }).catch(function (e) { toast(e.message); });
  }
  $("gear").addEventListener("click", function () { withUnlock(openSettings); });
  $("albumBtn").addEventListener("click", function () { withUnlock(openAlbums); });
  $("musicBtn").addEventListener("click", function () { withUnlock(openMusicPick); });

  // ------------------------------------------------------------------ album picker
  function pickItem(label, count, selected, onPick) {
    var b = el("button", "pick-item" + (selected ? " sel" : "")), n = el("span", "nm"), c = el("span", "ct");
    n.textContent = label; c.textContent = count == null ? "" : count + (count === 1 ? " item" : " items");
    b.appendChild(n); b.appendChild(c); b.addEventListener("click", onPick); return b;
  }
  function openAlbums() {
    $("albumModal").classList.remove("hidden"); wake();
    api("/api/albums-menu").then(function (r) {
      var box = $("albumList"), group = null; box.innerHTML = "";
      $("albumBtn").classList.toggle("on", !!r.current);
      r.choices.forEach(function (c) {
        if (c.group && c.group !== group) { group = c.group; var g = el("div", "pick-group"); g.textContent = group; box.appendChild(g); }
        box.appendChild(pickItem(c.label, c.n, c.key === r.current, function () {
          postJSON("/api/play-only", { key: c.key }).then(function () {
            $("albumBtn").classList.toggle("on", !!c.key); closeAll(); toast("Showing: " + c.label); loadPlaylist(true);
          }).catch(function (e) { toast(e.message); });
        }));
      });
      var sel = box.querySelector(".sel"); if (sel) sel.focus();
    }).catch(function (e) { if (/locked/i.test(e.message)) { closeAll(); withUnlock(openAlbums); } else toast(e.message); });
  }

  // ------------------------------------------------------------------ music picker
  function openMusicPick() {
    $("musicModal").classList.remove("hidden"); wake();
    api("/api/music/options").then(function (r) {
      var st = r.settings, box = $("musicPickList"); box.innerHTML = "";
      $("mp_on").checked = st.on; $("mp_shuffle").checked = st.shuffle;
      function choose(id, label) {
        postJSON("/api/music/settings", { playlist: id, on: true, shuffle: $("mp_shuffle").checked }).then(function () {
          M.sig = ""; closeAll(); toast("♪ " + label); return loadMusic();
        }).then(function () { if (M.cur) resumeMusic(); }).catch(function (e) { toast(e.message); });
      }
      if (!r.tracks) { box.innerHTML = "<p>No music yet. Add songs in the admin console → Music.</p>"; return; }
      var g = el("div", "pick-group"); g.textContent = "Playlists"; box.appendChild(g);
      r.playlists.forEach(function (p) { box.appendChild(pickItem(p.name, p.id === "all" ? r.tracks : null, st.playlist === p.id, function () { choose(p.id, p.name); })); });
      if (r.folders && r.folders.length) {
        g = el("div", "pick-group"); g.textContent = "Folders"; box.appendChild(g);
        r.folders.forEach(function (f) { box.appendChild(pickItem(f.name, f.n, st.playlist === f.id, function () { choose(f.id, f.name); })); });
      }
      var sel = box.querySelector(".sel"); if (sel) sel.focus();
    }).catch(function (e) { if (/locked/i.test(e.message)) { closeAll(); withUnlock(openMusicPick); } else toast(e.message); });
  }
  function saveMusicToggles() {
    postJSON("/api/music/settings", { on: $("mp_on").checked, shuffle: $("mp_shuffle").checked })
      .then(function () { M.sig = ""; return loadMusic(); }).then(function () { if (M.on && M.cur) resumeMusic(); })
      .catch(function (e) { toast(e.message); });
  }
  $("mp_on").addEventListener("change", saveMusicToggles);
  $("mp_shuffle").addEventListener("change", saveMusicToggles);


  var keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "OK"];
  keys.forEach(function (k) {
    var b = el("button"); b.textContent = k; b.type = "button";
    b.addEventListener("click", function () { pinKey(k); });
    $("pinPad").appendChild(b);
  });
  function drawDots() { var d = $("pinDots"); d.innerHTML = ""; for (var i = 0; i < S.pin.length; i++) d.appendChild(el("span")); }
  function pinKey(k) {
    $("pinErr").textContent = "";
    if (k === "⌫") S.pin = S.pin.slice(0, -1);
    else if (k === "OK") return submitPin();
    else if (S.pin.length < 12) S.pin += k;
    drawDots();
  }
  document.addEventListener("keydown", function (e) {
    if ($("pinModal").classList.contains("hidden")) return;
    if (/^[0-9]$/.test(e.key)) pinKey(e.key); else if (e.key === "Backspace") pinKey("⌫"); else if (e.key === "Enter") pinKey("OK");
  });
  function submitPin() {
    if (!S.pin) return;
    postJSON("/api/unlock", { pin: S.pin }).then(function () {
      S.pin = ""; drawDots(); $("pinModal").classList.add("hidden"); (S.afterUnlock || openSettings)();
    }).catch(function (e) { S.pin = ""; drawDots(); $("pinErr").textContent = e.message; });
  }

  function fillZones(sel, zones, cur) {
    sel.innerHTML = "";
    var list = (zones || []).slice();
    if (cur && !list.some(function (z) { return z[0] === cur; })) list.unshift([cur, cur]);
    list.forEach(function (z) { var o = el("option"); o.value = z[0]; o.textContent = z[1]; sel.appendChild(o); });
    sel.value = cur;
  }
  $("s_dual").addEventListener("change", function (e) { $("dualRow").classList.toggle("hidden", !e.target.checked); });

  function openSettings() {
    $("settingsModal").classList.remove("hidden"); wake(); initUploader(); loadMusicTab();
    api("/api/settings").then(function (r) {
      var s = r.settings;
      $("s_layout").value = s.layout; $("s_grid").value = s.tile_grid; $("s_transition").value = s.transition; $("s_fit").value = s.fit;
      $("s_interval").value = s.interval_seconds; $("s_clockcolor").value = s.clock_color;
      $("s_shuffle").checked = s.shuffle; $("s_backdrop").checked = s.clock_backdrop; $("s_clock24").checked = s.clock_24h;
      $("s_date").checked = s.show_date; $("s_caption").checked = s.show_caption;
      $("s_showclock").checked = s.show_clock; $("s_splash").checked = s.show_splash;
      fillZones($("s_c1z"), r.zones, s.clock1_tz); fillZones($("s_c2z"), r.zones, s.clock2_tz);
      $("s_c1l").value = s.clock1_label; $("s_c2l").value = s.clock2_label; $("s_dual").checked = s.dual_clock;
      $("dualRow").classList.toggle("hidden", !s.dual_clock);
      $("s_opacity").value = s.panel_opacity; $("opVal").textContent = Math.round(s.panel_opacity * 100) + "%";
      syncLayoutFields();
      var list = $("sourceList"); list.innerHTML = "";
      list.appendChild(srcRow("uploads", "Uploaded photos", r.uploads, s.include_uploads));
      r.sources.forEach(function (src) { list.appendChild(srcRow(src.id, src.name + (src.mode === "live" ? " (live share)" : " (imported)"), src.photos, !!src.enabled)); });
      var al = $("albumList"); al.innerHTML = "";
      (r.albums || []).forEach(function (a) {
        var l = el("label", "row"); var cb = el("input"); cb.type = "checkbox"; cb.checked = a.enabled; cb.setAttribute("data-album", a.album);
        l.appendChild(cb); l.appendChild(document.createTextNode(" " + a.album + " — " + a.photos + " photos")); al.appendChild(l);
      });
      $("albumsHead").classList.toggle("hidden", !(r.albums && r.albums.length));
    }).catch(function (e) { if (e.status === 401) { closeAll(); toast("Locked - enter the PIN again"); } else toast(e.message); });
  }
  function syncLayoutFields() {
    var l = $("s_layout").value;
    $("s_grid").parentNode.style.opacity = l === "tile" ? 1 : .4;
    $("s_transition").parentNode.style.opacity = l === "single" ? 1 : .4;
  }
  $("s_layout").addEventListener("change", syncLayoutFields);
  $("s_opacity").addEventListener("input", function (e) {
    document.documentElement.style.setProperty("--op", e.target.value);
    $("opVal").textContent = Math.round(e.target.value * 100) + "%";
  });
  function srcRow(id, label, n, on) {
    var l = el("label", "row"); var cb = el("input"); cb.type = "checkbox"; cb.checked = on; cb.setAttribute("data-src", id);
    l.appendChild(cb); l.appendChild(document.createTextNode(" " + label + " — " + n + " photos"));
    return l;
  }
  function flash(id, text) { var m = $(id); m.textContent = text; clearTimeout(m._t); m._t = setTimeout(function () { m.textContent = ""; }, 2500); }

  // tabs
  Array.prototype.forEach.call(document.querySelectorAll(".tabs button"), function (b) {
    b.addEventListener("click", function () {
      Array.prototype.forEach.call(document.querySelectorAll(".tabs button"), function (x) { x.classList.toggle("active", x === b); });
      Array.prototype.forEach.call(document.querySelectorAll("[data-pane]"), function (p) {
        p.classList.toggle("hidden", p.getAttribute("data-pane") !== b.getAttribute("data-tab"));
      });
    });
  });

  $("saveShow").addEventListener("click", function () {
    postJSON("/api/settings", {
      layout: $("s_layout").value, tile_grid: $("s_grid").value, transition: $("s_transition").value, fit: $("s_fit").value,
      interval_seconds: parseInt($("s_interval").value, 10) || 12, clock_color: $("s_clockcolor").value,
      shuffle: $("s_shuffle").checked, clock_backdrop: $("s_backdrop").checked, clock_24h: $("s_clock24").checked,
      show_date: $("s_date").checked, show_caption: $("s_caption").checked, panel_opacity: parseFloat($("s_opacity").value),
      show_clock: $("s_showclock").checked, show_splash: $("s_splash").checked,
      dual_clock: $("s_dual").checked, clock1_label: $("s_c1l").value, clock1_tz: $("s_c1z").value,
      clock2_label: $("s_c2l").value, clock2_tz: $("s_c2z").value
    }).then(function (r) {
      var rebuild = layoutKey(r.settings) !== layoutKey(S.settings), reorder = r.settings.shuffle !== S.settings.shuffle;
      applySettings(r.settings);
      if (reorder) buildOrder();
      if (rebuild || reorder) startRenderer(); else schedule();
      flash("saveMsg", "Saved ✓");   // the pop-up stays open
    }).catch(function (e) { if (e.status === 401) { closeAll(); toast("Locked - enter the PIN again"); } else flash("saveMsg", e.message); });
  });
  $("saveSources").addEventListener("click", function () {
    var body = { sources: {} };
    Array.prototype.forEach.call(document.querySelectorAll("[data-src]"), function (cb) {
      var id = cb.getAttribute("data-src");
      if (id === "uploads") body.include_uploads = cb.checked; else body.sources[id] = cb.checked;
    });
    body.albums = {};
    Array.prototype.forEach.call(document.querySelectorAll("[data-album]"), function (cb) { body.albums[cb.getAttribute("data-album")] = cb.checked; });
    postJSON("/api/settings", body).then(function () { S.version = null; return loadPlaylist(false); })
      .then(function () { flash("srcMsg", "Saved ✓"); }).catch(function (e) { flash("srcMsg", e.message); });
  });
  $("lockBtn").addEventListener("click", function () { postJSON("/api/lock").then(closeAll); });
  $("fsBtn").addEventListener("click", function () {
    var d = document.documentElement, req = d.requestFullscreen || d.webkitRequestFullscreen;
    var exit = document.exitFullscreen || document.webkitExitFullscreen;
    var on = document.fullscreenElement || document.webkitFullscreenElement;
    if (on && exit) exit.call(document); else if (req) req.call(d); else toast("On iPad: Share → Add to Home Screen for fullscreen");
  });

  // ------------------------------------------------------------------ upload (shared uploader)
  var uploader = null;
  function initUploader() {
    if (uploader || !window.PSUploader) return;
    uploader = window.PSUploader.create({
      root: $("uploader"), api: "/api", thumb: "/thumb/", toast: toast,
      onLocked: function () { closeAll(); toast("Locked - enter the PIN again"); },
      onSummary: function (s) {
        var b = $("gearBadge"), g = $("gear");
        b.textContent = s.busy ? s.done + "/" + s.total : "";
        b.classList.toggle("hidden", !s.busy);
        g.classList.toggle("busy", s.busy);
      },
      onFinished: function (c) {
        toast(c.done + " uploaded" + (c.skipped ? " · " + c.skipped + " skipped" : "") + (c.failed ? " · " + c.failed + " failed" : ""));
        S.version = null; loadPlaylist(false);
      }
    });
  }

  // ------------------------------------------------------------------ background music
  var M = { on: false, queue: [], order: [], pos: -1, sig: "", a: new Audio(), b: new Audio(), cur: null, fade: 3,
    volume: 0.6, blocked: false, paused: false, shuffle: true };
  [M.a, M.b].forEach(function (au) { au.preload = "auto"; au.setAttribute("playsinline", ""); au.onended = function () { if (au === M.cur) musicNext(); };
    au.onerror = function () { if (au === M.cur) setTimeout(musicNext, 1000); }; });
  // Volume goes through Web Audio gain nodes once the screen has been touched: iPad/iPhone Safari ignore
  // audio.volume set by a page, but honour a gain node (crossfades included).
  var ACtx = window.AudioContext || window.webkitAudioContext, actx = null;
  function audioGraph() {
    if (actx || !ACtx) return;
    try {
      actx = new ACtx();
      [M.a, M.b].forEach(function (au) {
        var g = actx.createGain(); g.gain.value = au.volume; au.volume = 1;
        actx.createMediaElementSource(au).connect(g); g.connect(actx.destination); au._g = g;
      });
    } catch (e) { actx = null; }
  }
  function gv(au) { return au._g ? au._g.gain.value : au.volume; }
  function sv(au, v) { v = Math.max(0, Math.min(1, v)); if (au._g) au._g.gain.value = v; else au.volume = v; }
  var localVol = null;
  try { var lv = localStorage.getItem("ps_music_vol"); if (lv !== null) localVol = Math.max(0, Math.min(1, parseFloat(lv))); } catch (e) {}
  function setVolume(v, save) {
    M.volume = Math.max(0, Math.min(1, v));
    if (M.cur && !M.fading) sv(M.cur, M.volume);
    $("mbVol").value = Math.round(M.volume * 100);
    if (save) { localVol = M.volume; try { localStorage.setItem("ps_music_vol", String(M.volume)); } catch (e) {} }
  }
  ["pointerdown", "touchstart", "keydown"].forEach(function (ev) {
    document.addEventListener(ev, function () { audioGraph(); if (actx && actx.state === "suspended") actx.resume(); }, { passive: true });
  });
  function musicSig(st, q) { return JSON.stringify([st.on, st.playlist, st.shuffle, q.map(function (t) { return t.id; })]); }
  function loadMusic() {
    return api("/api/music").then(function (r) {
      var st = r.settings; M.fade = st.fade; M.shuffle = st.shuffle;
      setVolume(localVol !== null ? localVol : st.volume / 100, false);
      var sig = musicSig(st, r.queue);
      if (sig === M.sig) return;
      M.sig = sig; M.queue = r.queue; M.on = st.on && r.queue.length > 0;
      $("musicBtn").classList.toggle("on", M.on);
      if (!M.on) { stopMusic(); return; }
      var ids = M.queue.map(function (_, i) { return i; });
      M.order = st.shuffle ? shuffle(ids) : ids; M.pos = -1;
      if (!M.cur || M.cur.paused) musicNext();
    }).catch(function () {});
  }
  function stopMusic() {
    [M.a, M.b].forEach(function (au) { au.pause(); au.removeAttribute("src"); });
    M.cur = null; $("musicBar").classList.add("hidden"); $("musicHint").classList.add("hidden");
  }
  function ramp(au, from, to, ms, done) {
    var t0 = Date.now(); sv(au, from);
    (function step() {
      var k = Math.min(1, (Date.now() - t0) / Math.max(1, ms)); sv(au, from + (to - from) * k);
      if (k < 1) requestAnimationFrame(step); else if (done) done();
    })();
  }
  function musicPrev() {
    if (!M.on || !M.queue.length) return;
    // like a music player: past the first 3 seconds, "previous" restarts the current song
    if (M.cur && M.cur.currentTime > 3) { M.cur.currentTime = 0; return M.queue[M.order[M.pos]]; }
    M.pos = (M.pos - 2 + M.order.length) % M.order.length;  // musicNext() adds one
    M.noReshuffle = true;
    return musicNext();
  }
  function musicNext() {
    if (!M.on || !M.queue.length) return;
    M.pos = (M.pos + 1) % M.order.length;
    if (M.pos === 0 && M.shuffle && M.order.length > 2 && !M.noReshuffle) shuffle(M.order);
    M.noReshuffle = false;
    var t = M.queue[M.order[M.pos]], old = M.cur, nu = (old === M.a) ? M.b : M.a;
    nu.src = t.src; M.cur = nu;
    var p = nu.play();
    if (p && p.catch) p.catch(function () { M.blocked = true; $("musicHint").classList.remove("hidden"); });
    M.blocked = false; $("musicHint").classList.add("hidden");
    ramp(nu, 0, M.volume, M.fade * 1000);
    if (old) { M.fading = true; ramp(old, gv(old), 0, M.fade * 1000, function () { old.pause(); M.fading = false; if (M.cur) sv(M.cur, M.volume); }); }
    M.paused = false; $("mbPlay").textContent = "⏸";
    $("mbTitle").textContent = t.title || "Untitled"; $("mbArtist").textContent = [t.artist, t.album].filter(Boolean).join(" · ");
    if (t.cover) { $("mbCover").src = t.cover; $("mbCover").classList.remove("hidden"); } else $("mbCover").classList.add("hidden");
    $("musicBar").classList.remove("hidden");
    // crossfade into the next song a little before this one ends
    nu.ontimeupdate = function () {
      if (nu === M.cur && nu.duration && M.fade > 0 && nu.duration - nu.currentTime < M.fade && !nu._handed) { nu._handed = true; musicNext(); }
    };
    nu._handed = false;
    return t;
  }
  function resumeMusic() {
    if (!M.on || !M.cur) return;
    var p = M.cur.play(); if (p && p.catch) p.catch(function () {});
    M.blocked = false; $("musicHint").classList.add("hidden");
  }
  ["pointerdown", "keydown", "touchstart"].forEach(function (ev) {
    document.addEventListener(ev, function () { if (M.blocked) resumeMusic(); }, { passive: true });
  });
  $("musicHint").addEventListener("click", resumeMusic);
  $("mbPlay").addEventListener("click", function () {
    if (!M.cur) return;
    if (M.cur.paused) { resumeMusic(); M.paused = false; $("mbPlay").textContent = "⏸"; }
    else { M.cur.pause(); M.paused = true; $("mbPlay").textContent = "▶"; }
  });
  $("mbNext").addEventListener("click", function () { musicNext(); });
  $("mbVol").addEventListener("input", function (e) { setVolume(e.target.value / 100, true); });

  // ------------------------------------------------------------------ volume: swipe on the right edge, wheel, ↑/↓
  var hudT = null;
  function showHud() {
    var pct = Math.round(M.volume * 100);
    $("vhFill").style.height = pct + "%"; $("vhPct").textContent = M.on ? pct + "%" : "Music off";
    document.querySelector(".vh-ico").textContent = !M.on || pct === 0 ? "🔇" : pct < 40 ? "🔈" : pct < 75 ? "🔉" : "🔊";
    $("volHud").classList.remove("hidden"); clearTimeout(hudT); hudT = setTimeout(function () { $("volHud").classList.add("hidden"); }, 1200);
  }
  function nudgeVolume(d) { setVolume(M.volume + d, true); showHud(); }
  // edge gesture: vertical slide on the right quarter = volume
  var vg = null; // {zone, x0, y0, v0, active}
  document.addEventListener("touchstart", function (e) {
    var t = e.touches[0], W = window.innerWidth;
    if (e.touches.length !== 1 || anyModal() || e.target.closest("button,input,select,#musicBar")) { vg = null; return; }
    var zone = t.clientX > W * 0.75 ? "vol" : t.clientX < W * 0.25 ? "song" : null;
    vg = zone ? { zone: zone, x0: t.clientX, y0: t.clientY, v0: M.volume, active: false, dy: 0 } : null;
  }, { passive: true });
  document.addEventListener("touchmove", function (e) {
    if (!vg) return;
    var t = e.touches[0], dy = t.clientY - vg.y0, dx = t.clientX - vg.x0;
    if (!vg.active && Math.abs(dy) > 14 && Math.abs(dy) > Math.abs(dx) * 1.5) { vg.active = true; S.volGesture = true; }
    if (!vg.active) return;
    vg.dy = dy;
    if (vg.zone === "vol") { setVolume(vg.v0 - dy / (window.innerHeight * 0.5), true); showHud(); }
  }, { passive: true });
  document.addEventListener("touchend", function () {
    if (vg && vg.active) {
      if (vg.zone === "song" && Math.abs(vg.dy) > 50) songSwipe(vg.dy < 0 ? 1 : -1);  // up = next, down = previous
      setTimeout(function () { S.volGesture = false; }, 50);
    }
    vg = null;
  }, { passive: true });

  // left edge: next / previous song
  var songT = null;
  function songSwipe(dir) {
    var t = null;
    if (M.on && M.queue.length) t = dir > 0 ? musicNext() : musicPrev();
    $("shIco").textContent = dir > 0 ? "⏭" : "⏮";
    $("shTitle").textContent = !M.on ? "Music is off" : t ? (t.title || "Untitled") + (t.artist ? " · " + t.artist : "") : "";
    $("songHud").classList.remove("hidden"); clearTimeout(songT); songT = setTimeout(function () { $("songHud").classList.add("hidden"); }, 1600);
  }
  document.addEventListener("wheel", function (e) {
    if (anyModal() || e.clientX < window.innerWidth / 2) return;
    nudgeVolume(e.deltaY > 0 ? -0.05 : 0.05);
  }, { passive: true });
  setInterval(loadMusic, 60000);

  // Music tab in the settings pop-up
  function loadMusicTab() {
    api("/api/music/options").then(function (r) {
      var sel = $("m_playlist"); sel.innerHTML = "";
      r.playlists.forEach(function (p) { var o = el("option"); o.value = p.id; o.textContent = p.name; sel.appendChild(o); });
      sel.value = r.settings.playlist; $("m_on").checked = r.settings.on; $("m_shuffle").checked = r.settings.shuffle;
      $("m_volume").value = r.settings.volume;
      $("m_info").textContent = r.tracks ? r.tracks + " songs in the library. Add more in the admin console → Music." : "No music yet - add songs in the admin console → Music.";
    }).catch(function () {});
  }
  $("saveMusic").addEventListener("click", function () {
    postJSON("/api/music/settings", { on: $("m_on").checked, shuffle: $("m_shuffle").checked, playlist: $("m_playlist").value,
      volume: parseInt($("m_volume").value, 10) }).then(function () { M.sig = ""; return loadMusic(); })
      .then(function () { flash("musicMsg", "Saved ✓"); if (M.on && M.cur) resumeMusic(); })
      .catch(function (e) { flash("musicMsg", e.message); });
  });

  window.PhotoSlideConfirm = confirmBox; // reserved for destructive actions on this screen

  // logo intro: hold ~1.8 s (or until photos are ready), then fade out
  var t0 = Date.now();
  function hideSplash() {
    var sp = $("splash"); if (!sp || sp.classList.contains("out")) return;
    setTimeout(function () { sp.classList.add("out"); setTimeout(function () { if (sp.parentNode) sp.parentNode.removeChild(sp); }, 1000); },
      Math.max(0, 1800 - (Date.now() - t0)));
  }
  setTimeout(hideSplash, 6000); // never block the screen for long
  loadMusic();
  loadPlaylist(true).then(function () {
    if (!S.settings.show_splash) { var sp = $("splash"); if (sp) sp.parentNode.removeChild(sp); return; }
    hideSplash();
  });
})();
