/* Photo Slide shared uploader: files or whole folders (albums), duplicate check with preview,
   per-file progress queue, retry/cancel. Used by the slideshow gear pop-up and the admin console.
   Plain ES2017 (no optional chaining) so older TV browsers still load the page. */
(function () {
  "use strict";

  var H = { "X-PhotoSlide": "1" };
  var IOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  var JUNK = /^(\.|thumbs\.db$|desktop\.ini$|@eadir$)/i;

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function fmtBytes(b) { return b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB"; }
  function fmtTime(s) { s = Math.round(s); return s >= 3600 ? Math.floor(s / 3600) + " h " + Math.round((s % 3600) / 60) + " min" : s >= 60 ? Math.floor(s / 60) + " min " + (s % 60) + " s" : s + " s"; }
  function ext(name) { var i = name.lastIndexOf("."); return i < 0 ? "" : name.slice(i).toLowerCase(); }
  function json(url, body) {
    return fetch(url, { method: body ? "POST" : "GET", credentials: "same-origin",
      headers: Object.assign({ "Content-Type": "application/json" }, H), body: body ? JSON.stringify(body) : undefined })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) { var e = new Error(j.detail || "HTTP " + r.status); e.status = r.status; throw e; } return j; }); });
  }

  // ------------------------------------------------------------ folder walking (drag & drop)
  function readAllEntries(reader) {
    return new Promise(function (resolve) {
      var all = [];
      (function next() {
        reader.readEntries(function (batch) { if (!batch.length) return resolve(all); all = all.concat(Array.prototype.slice.call(batch)); next(); },
          function () { resolve(all); });
      })();
    });
  }
  function walk(entry, out) {
    if (entry.isFile) {
      return new Promise(function (res) {
        entry.file(function (f) { out.push({ file: f, path: entry.fullPath.replace(/^\//, "") }); res(); }, function () { res(); });
      });
    }
    if (entry.isDirectory) {
      return readAllEntries(entry.createReader()).then(function (list) {
        return list.reduce(function (p, e) { return p.then(function () { return walk(e, out); }); }, Promise.resolve());
      });
    }
    return Promise.resolve();
  }
  function filesFromDrop(dt) {
    var items = dt.items ? Array.prototype.slice.call(dt.items) : [];
    var entries = items.map(function (it) { return it.webkitGetAsEntry ? it.webkitGetAsEntry() : null; }).filter(Boolean);
    if (!entries.length) return Promise.resolve(Array.prototype.slice.call(dt.files || []).map(function (f) { return { file: f, path: f.name }; }));
    var out = [];
    return entries.reduce(function (p, e) { return p.then(function () { return walk(e, out); }); }, Promise.resolve()).then(function () { return out; });
  }

  // ------------------------------------------------------------ duplicate dialog
  var dlg = null;
  function dialog() {
    if (dlg) return dlg;
    dlg = el("div", "psu-modal hidden");
    dlg.innerHTML =
      '<div class="psu-box"><h3>A photo with this name already exists</h3><p class="psu-sub"></p>' +
      '<div class="psu-cmp"><figure><div class="psu-prev a"></div><figcaption class="psu-cap a"></figcaption></figure>' +
      '<figure><div class="psu-prev b"></div><figcaption class="psu-cap b"></figcaption></figure></div>' +
      '<label class="psu-rename">New name <input class="psu-name"></label>' +
      '<label class="psu-all"><input type="checkbox" class="psu-allbox"> Apply to all remaining duplicates (<span class="psu-left"></span>)</label>' +
      '<div class="psu-actions"><button type="button" class="psu-skip">Skip</button><button type="button" class="psu-ren primary">Rename &amp; upload</button></div></div>';
    document.body.appendChild(dlg);
    return dlg;
  }
  function setPreview(box, src, fallback) {
    box.innerHTML = "";
    if (!src) { box.appendChild(el("div", "psu-noprev", fallback)); return; }
    var img = el("img"); img.alt = ""; img.onerror = function () { box.innerHTML = ""; box.appendChild(el("div", "psu-noprev", fallback)); };
    img.src = src; box.appendChild(img);
  }
  function describe(o) {
    var bits = [];
    if (o.album) bits.push("Album: " + o.album);
    if (o.size) bits.push(fmtBytes(o.size));
    if (o.taken) bits.push("Taken " + new Date(o.taken * 1000).toLocaleDateString());
    else if (o.modified) bits.push("Modified " + new Date(o.modified).toLocaleDateString());
    return bits.join(" · ");
  }
  function askDuplicate(item, existing, other, left, thumbBase, audio) {
    return new Promise(function (resolve) {
      var d = dialog(), url = null;
      d.querySelector("h3").textContent = audio ? "A song with this name already exists" : "A photo with this name already exists";
      d.querySelector(".psu-sub").textContent = existing
        ? "“" + item.name + "” is already in the library. Is it a different " + (audio ? "song" : "photo") + "?"
        : "Two files in this upload are both called “" + item.name + "”.";
      if (audio) {
        setPreview(d.querySelector(".psu-prev.a"), null, "♪ " + (existing ? (existing.title || existing.name) + (existing.artist ? " - " + existing.artist : "") : other.name));
        d.querySelector(".psu-cap.a").textContent = existing ? "In the library: " + existing.name + " — " + describe(existing) : "Earlier in this upload: " + other.album + "/" + other.name;
      } else if (existing) {
        setPreview(d.querySelector(".psu-prev.a"), thumbBase + existing.id, "No preview");
        d.querySelector(".psu-cap.a").textContent = "In the library: " + existing.name + " — " + describe(existing);
      } else {
        var ou = null; try { ou = URL.createObjectURL(other.file); } catch (e) {}
        setPreview(d.querySelector(".psu-prev.a"), ou, "No preview in this browser (" + ext(other.name).slice(1).toUpperCase() + ")");
        d.querySelector(".psu-cap.a").textContent = "Earlier in this upload: " + other.album + "/" + other.name;
      }
      if (!audio) { try { url = URL.createObjectURL(item.file); } catch (e) {} }
      setPreview(d.querySelector(".psu-prev.b"), url, audio ? "♪ " + item.name : "No preview in this browser (" + ext(item.name).slice(1).toUpperCase() + ")");
      d.querySelector(".psu-cap.b").textContent = "New: " + item.name + " — " + describe({ album: item.album, size: item.size, modified: item.file.lastModified });
      var nameIn = d.querySelector(".psu-name"); nameIn.value = item.suggest || item.name;
      d.querySelector(".psu-left").textContent = left + " left";
      d.querySelector(".psu-allbox").checked = false;
      d.querySelector(".psu-all").style.display = left > 1 ? "" : "none";
      d.classList.remove("hidden");
      function done(action) {
        d.classList.add("hidden");
        if (url) URL.revokeObjectURL(url);
        resolve({ action: action, name: nameIn.value.trim(), all: d.querySelector(".psu-allbox").checked });
      }
      d.querySelector(".psu-skip").onclick = function () { done("skip"); };
      d.querySelector(".psu-ren").onclick = function () { done("rename"); };
    });
  }

  // ------------------------------------------------------------ uploader
  function create(opts) {
    var api = opts.api || "/api", thumbBase = opts.thumb || "/thumb/";
    var root = opts.root, exts = [], maxMb = 60, audio = !!opts.audio, noun = audio ? "songs" : "photos";
    var defAlbum = opts.defaultAlbum || (audio ? "Music" : "Uploads");
    var items = [], running = 0, CONC = 2, cancelled = false, startedAt = 0, bytesDone = 0, active = [], finishedOnce = false;

    root.innerHTML =
      '<div class="psu">' +
      '<div class="psu-pick">' +
      '<label class="psu-btn primary">Choose ' + noun + '<input type="file" multiple class="psu-files"></label>' +
      '<label class="psu-btn psu-folderbtn">Choose folder<input type="file" multiple webkitdirectory directory class="psu-folder"></label>' +
      '<input class="psu-album" placeholder="' + (audio ? "Folder for single songs (default: Music)" : "Album for single photos (default: Uploads)") + '">' +
      '</div>' +
      '<div class="psu-drop">Drop ' + noun + ' or whole folders here<br><small class="psu-hint"></small></div>' +
      '<div class="psu-summary hidden"><div class="psu-line"></div><div class="psu-bar"><div></div></div>' +
      '<div class="psu-ctl"><button type="button" class="psu-retry hidden">Retry failed</button>' +
      '<button type="button" class="psu-cancel hidden">Cancel remaining</button><button type="button" class="psu-clear hidden">Clear list</button></div></div>' +
      '<div class="psu-list"></div></div>';
    var $ = function (s) { return root.querySelector(s); };
    if (IOS) { $(".psu-folderbtn").classList.add("hidden"); }
    $(".psu-hint").textContent = IOS ? "On iPhone/iPad, pick several " + noun + " at once (folders aren't supported by Safari)." : (audio ? "Sub-folders are included and kept as folders." : "Sub-folders are included and kept as albums.");

    json(api + "/upload/info").then(function (i) {
      exts = i.exts; maxMb = i.max_upload_mb;
      $(".psu-files").setAttribute("accept", (audio ? "audio/*," : "image/*,") + exts.join(","));
    }).catch(function () {});

    $(".psu-files").addEventListener("change", function (e) {
      var album = $(".psu-album").value.trim();
      add(Array.prototype.slice.call(e.target.files).map(function (f) { return { file: f, path: (album ? album + "/" : "") + f.name }; }));
      e.target.value = "";
    });
    $(".psu-folder").addEventListener("change", function (e) {
      add(Array.prototype.slice.call(e.target.files).map(function (f) { return { file: f, path: f.webkitRelativePath || f.name }; }));
      e.target.value = "";
    });
    var drop = $(".psu-drop");
    ["dragenter", "dragover"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { filesFromDrop(e.dataTransfer).then(add); });
    $(".psu-retry").addEventListener("click", function () {
      items.forEach(function (it) { if (it.state === "failed") setState(it, "waiting", "Waiting"); });
      cancelled = false; pump(); render();
    });
    $(".psu-cancel").addEventListener("click", function () {
      cancelled = true;
      items.forEach(function (it) { if (it.state === "waiting") setState(it, "cancelled", "Cancelled"); });
      active.forEach(function (x) { try { x.abort(); } catch (e) {} });
      render();
    });
    $(".psu-clear").addEventListener("click", function () {
      if (running) return;
      items = []; $(".psu-list").innerHTML = ""; $(".psu-summary").classList.add("hidden"); render();
    });

    function setState(it, state, label, pct) {
      it.state = state; it.label = label; it.pct = pct;
      if (it.row) {
        it.row.className = "psu-row " + state;
        it.row.querySelector(".psu-st").textContent = label + (pct != null && state === "uploading" ? " " + pct + "%" : "");
      }
    }

    function add(list) {
      var skippedJunk = 0;
      var fresh = [];
      list.forEach(function (x) {
        var parts = x.path.split("/"), name = parts.pop();
        if (parts.some(function (p) { return JUNK.test(p); }) || JUNK.test(name)) { skippedJunk++; return; }
        if (exts.length && exts.indexOf(ext(name)) < 0) { skippedJunk++; return; }
        fresh.push({ file: x.file, name: name, album: parts.join("/") || ($(".psu-album").value.trim() || defAlbum),
          size: x.file.size, state: "checking", label: "Checking" });
      });
      if (!fresh.length) { flashSkip(skippedJunk); return; }
      cancelled = false;
      var list2 = $(".psu-list");
      fresh.forEach(function (it) {
        var r = el("div", "psu-row checking");
        r.appendChild(el("span", "psu-n", it.name));
        r.appendChild(el("span", "psu-a", it.album));
        r.appendChild(el("span", "psu-st", "Checking"));
        it.row = r; list2.appendChild(r);
      });
      items = items.concat(fresh);
      if (skippedJunk) items.push({ junk: skippedJunk, state: "junk" });
      $(".psu-summary").classList.remove("hidden");
      render();
      json(api + "/upload/check", { files: fresh.map(function (it) { return { name: it.name, size: it.size, album: it.album }; }) })
        .then(function (r) { return resolve(fresh, r.files); })
        .then(function () { if (!startedAt) startedAt = Date.now(); pump(); render(); })
        .catch(function (e) {
          fresh.forEach(function (it) { setState(it, "failed", "Failed: " + e.message); });
          if (e.status === 401 && opts.onLocked) opts.onLocked();
          render();
        });
    }
    function flashSkip(n) { if (n && opts.toast) opts.toast(n + " file(s) skipped (not supported)"); }

    function resolve(fresh, res) {
      var clashes = [];
      res.forEach(function (r) {
        var it = fresh[r.i]; it.name = r.name; it.album = r.album; it.suggest = r.suggest;
        if (it.row) { it.row.querySelector(".psu-a").textContent = r.album; }
        if (r.status === "new") setState(it, "waiting", "Waiting");
        else if (r.status === "same" || r.status === "same_batch") setState(it, "skipped", "Already there");
        else if (r.status === "unsupported") setState(it, "skipped", "Not supported");
        else if (r.status === "pair") setState(it, "skipped", r.reason || "RAW/JPEG twin - skipped");
        else if (r.status === "clash") clashes.push({ it: it, existing: r.existing, other: r.batch_with != null ? fresh[r.batch_with] : null });
      });
      var applyAll = null;
      return clashes.reduce(function (p, c, idx) {
        return p.then(function () {
          var decide = applyAll ? Promise.resolve(applyAll) : askDuplicate(c.it, c.existing, c.other, clashes.length - idx, thumbBase, audio);
          return decide.then(function (d) {
            if (d.all && !applyAll) applyAll = { action: d.action, name: "", all: true };
            if (d.action === "skip") setState(c.it, "skipped", "Skipped (duplicate name)");
            else {
              c.it.rename = (applyAll ? c.it.suggest : d.name) || c.it.suggest;
              if (c.it.row) c.it.row.querySelector(".psu-n").textContent = c.it.rename + "  (renamed)";
              setState(c.it, "waiting", "Waiting");
            }
          });
        });
      }, Promise.resolve());
    }

    function pump() {
      while (running < CONC && !cancelled) {
        var next = null;
        for (var i = 0; i < items.length; i++) if (items[i].state === "waiting") { next = items[i]; break; }
        if (!next) break;
        send(next);
      }
      if (!running) finish();
    }

    function send(it) {
      running++;
      setState(it, "uploading", "Uploading", 0);
      var fd = new FormData(); fd.append("files", it.file, it.file.name); fd.append("album", it.album);
      if (it.rename) fd.append("name", it.rename);
      var x = new XMLHttpRequest(); active.push(x);
      x.open("POST", api + "/upload"); x.setRequestHeader("X-PhotoSlide", "1");
      var sent = 0;
      x.upload.onprogress = function (e) {
        if (!e.lengthComputable) return;
        bytesDone += e.loaded - sent; sent = e.loaded;
        var pct = Math.round(e.loaded / e.total * 100);
        if (pct >= 100) setState(it, "processing", "Processing"); else setState(it, "uploading", "Uploading", pct);
        render();
      };
      x.onload = function () {
        var j = {}; try { j = JSON.parse(x.responseText); } catch (e) {}
        var res = j.results && j.results[0];
        if (x.status >= 200 && x.status < 300 && res && res.ok) setState(it, res.duplicate ? "skipped" : "done", res.duplicate ? "Already there" : "Done");
        else if (x.status === 401) { setState(it, "failed", "Failed: locked - enter the PIN again"); if (opts.onLocked) opts.onLocked(); }
        else setState(it, "failed", "Failed: " + ((res && res.error) || j.detail || "HTTP " + x.status));
        end();
      };
      x.onerror = function () { setState(it, "failed", "Failed: network error"); end(); };
      x.onabort = function () { setState(it, "cancelled", "Cancelled"); end(); };
      function end() { running--; active.splice(active.indexOf(x), 1); render(); pump(); }
      x.send(fd);
    }

    function counts() {
      var c = { total: 0, done: 0, skipped: 0, failed: 0, waiting: 0, active: 0, cancelled: 0, checking: 0, junk: 0, bytes: 0, bytesLeft: 0 };
      items.forEach(function (it) {
        if (it.state === "junk") { c.junk += it.junk; return; }
        c.total++;
        if (it.state === "done") c.done++;
        else if (it.state === "skipped") c.skipped++;
        else if (it.state === "failed") c.failed++;
        else if (it.state === "cancelled") c.cancelled++;
        else if (it.state === "checking") c.checking++;
        else if (it.state === "waiting") { c.waiting++; c.bytesLeft += it.size; }
        else { c.active++; }
        if (it.state === "waiting" || it.state === "uploading" || it.state === "processing" || it.state === "done") c.bytes += it.size;
      });
      return c;
    }

    function render() {
      var c = counts();
      var finished = c.done + c.skipped + c.failed + c.cancelled;
      var parts = [];
      if (c.checking) parts.push("Checking " + c.checking + " file(s)…");
      else if (c.active || c.waiting) parts.push("Uploading " + Math.min(finished + c.active, c.total) + " of " + c.total);
      else parts.push("Finished: " + c.done + " uploaded");
      if (c.waiting) parts.push(c.waiting + " pending");
      if (c.skipped) parts.push(c.skipped + " skipped");
      if (c.failed) parts.push(c.failed + " failed");
      if (c.cancelled) parts.push(c.cancelled + " cancelled");
      if (c.junk) parts.push(c.junk + " other files ignored");
      var eta = "";
      if ((c.active || c.waiting) && startedAt && bytesDone > 0) {
        var rate = bytesDone / ((Date.now() - startedAt) / 1000);
        var left = c.bytesLeft + items.reduce(function (s, it) { return s + (it.state === "uploading" ? it.size * (1 - (it.pct || 0) / 100) : 0); }, 0);
        if (rate > 0) eta = " · about " + fmtTime(left / rate) + " left";
      }
      $(".psu-line").textContent = parts.join(" · ") + eta;
      var pct = c.total ? Math.round(finished / c.total * 100) : 0;
      $(".psu-bar > div").style.width = pct + "%";
      $(".psu-retry").classList.toggle("hidden", !(c.failed && !c.active && !c.waiting));
      $(".psu-cancel").classList.toggle("hidden", !(c.active || c.waiting));
      $(".psu-clear").classList.toggle("hidden", !!(c.active || c.waiting || c.checking) || !c.total);
      if (opts.onSummary) opts.onSummary({ busy: !!(c.active || c.waiting || c.checking), done: finished, total: c.total, failed: c.failed });
    }

    function finish() {
      var c = counts();
      if (c.checking || c.active || c.waiting || !c.total) return;
      if (finishedOnce === c.total + ":" + c.done + ":" + c.failed) return;
      finishedOnce = c.total + ":" + c.done + ":" + c.failed;
      startedAt = 0; bytesDone = 0;
      json(api + "/upload/done", { ok: c.done, failed: c.failed, skipped: c.skipped }).catch(function () {});
      if (opts.onFinished) opts.onFinished(c);
    }

    return { busy: function () { var c = counts(); return !!(c.active || c.waiting || c.checking); } };
  }

  window.PSUploader = { create: create };
})();
