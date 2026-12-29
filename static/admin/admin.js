/* PhotoSlide admin console */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtTime = (t) => (t ? new Date(t * 1000).toLocaleString() : "—");
  const SCOPES = { slideshow: "Slideshow", admin: "Admin", both: "Both consoles" };

  async function api(path, opts = {}) {
    opts.credentials = "same-origin";
    opts.headers = Object.assign({ "X-PhotoSlide": "1" }, opts.headers || {});
    if (opts.json !== undefined) { opts.body = JSON.stringify(opts.json); opts.headers["Content-Type"] = "application/json"; delete opts.json; }
    const r = await fetch(path, opts);
    let j = {}; try { j = await r.json(); } catch (e) { /* empty */ }
    if (r.status === 401 && !/^\/api\/(login|2fa|setup|account\/recovery)/.test(path)) { boot(); throw new Error("Signed out"); }
    if (!r.ok) { const e = new Error(j.detail || "HTTP " + r.status); e.status = r.status; throw e; }
    return j;
  }
  let toastT;
  function toast(m) { const t = $("#toast"); t.textContent = m; t.classList.remove("hidden"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.add("hidden"), 3200); }

  // ================================================================ centered confirm / prompt
  function modal({ title, text, yes = "Yes", no = "No", danger = false, input = null }) {
    return new Promise((resolve) => {
      const m = $("#modal"), inp = $("#modalInput");
      $("#modalTitle").textContent = title; $("#modalText").textContent = text || "";
      $("#modalYes").textContent = yes; $("#modalNo").textContent = no;
      $(".modal-box", m).classList.toggle("danger", danger);
      inp.classList.toggle("hidden", !input);
      if (input) { inp.value = input.value || ""; inp.placeholder = input.placeholder || ""; }
      m.classList.remove("hidden");
      setTimeout(() => (input ? inp : $("#modalNo")).focus(), 30);
      const done = (val) => { m.classList.add("hidden"); $("#modalYes").onclick = $("#modalNo").onclick = m.onclick = null; document.removeEventListener("keydown", key); resolve(val); };
      const key = (e) => { if (e.key === "Escape") done(input ? null : false); if (e.key === "Enter" && input) done(inp.value); };
      document.addEventListener("keydown", key);
      $("#modalYes").onclick = () => done(input ? inp.value : true);
      $("#modalNo").onclick = () => done(input ? null : false);
      m.onclick = (e) => { if (e.target === m) done(input ? null : false); };
    });
  }
  const confirmBox = (title, text, opts = {}) => modal(Object.assign({ title, text }, opts));

  // ================================================================ clock drift (2FA needs the server clock right)
  async function checkDrift(target) {
    try {
      const t0 = Date.now(); const r = await fetch("/api/time").then((x) => x.json()); const t1 = Date.now();
      const drift = Math.round(r.epoch - (t0 + t1) / 2000);
      const el = target || $("#driftWarn");
      if (Math.abs(drift) >= 25) {
        el.className = "banner bad";
        el.innerHTML = `⚠ The server clock is <b>${Math.abs(drift) >= 120 ? Math.round(Math.abs(drift) / 60) + " min" : Math.abs(drift) + " s"} ${drift > 0 ? "ahead of" : "behind"}</b> this device.
          2FA codes will be rejected until it's fixed. (Time zones don't matter - only the real time.) Fix the clock on the server, or use a recovery code.`;
      } else el.className = "banner hidden";
      return drift;
    } catch (e) { return 0; }
  }

  // ================================================================ auth / setup flow
  let wizard = false;
  const AUTH_VIEWS = ["#setupForm", "#loginForm", "#totpForm", "#enrollForm", "#recoveryStep", "#pinStep", "#accessStep"];
  function showAuth(which) {
    $("#app").classList.add("hidden"); $("#auth").classList.remove("hidden");
    $("#wmText").textContent = "Photo Slide"; $("#wmText").title = ""; $("#wmUpdate").className = "wm-badge hidden";
    AUTH_VIEWS.forEach((s) => $(s).classList.add("hidden"));
    $(which).classList.remove("hidden");
    document.body.classList.toggle("no-wiz", !wizard);
    $$("[data-err]").forEach((e) => (e.textContent = ""));
    const first = $(which + " input:not([type=checkbox])"); if (first) setTimeout(() => first.focus(), 50);
    checkDrift();
  }
  function applyBranding(b) {
    if (!b) return;
    const bg = $("#authBg");
    if (b.wallpaper) { bg.style.backgroundImage = `url('/login-bg?t=${Date.now()}')`; bg.classList.add("img"); $("#authDim").style.opacity = (b.dim || 0) / 100; }
    else { bg.style.backgroundImage = ""; bg.classList.remove("img"); $("#authDim").style.opacity = 0; }
  }
  async function boot() {
    let me;
    try { me = await fetch("/api/me", { credentials: "same-origin" }).then((r) => r.json()); } catch (e) { return; }
    applyBranding(me.branding);
    if (me.stage === "setup") { wizard = true; return showAuth("#setupForm"); }
    if (me.stage === "full") {
      $("#who").textContent = me.username;
      if (wizard) return; // wizard continues with its own steps
      return startApp();
    }
    if (me.stage === "password") return showAuth("#totpForm");
    if (me.stage === "enroll") return startEnroll();
    showAuth("#loginForm");
  }

  $("#setupForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    if (f.password.value !== f.password2.value) { $("[data-err]", f).textContent = "Passwords don't match"; return; }
    try {
      await api("/api/setup", { method: "POST", json: { code: f.code.value, username: f.username.value, password: f.password.value } });
      f.reset(); wizard = true; startEnroll();
    } catch (err) { $("[data-err]", f).textContent = err.message; }
  });
  $("#loginForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try {
      const r = await api("/api/login", { method: "POST", json: { username: f.username.value, password: f.password.value } });
      f.password.value = "";
      r.next === "enroll" ? startEnroll() : showAuth("#totpForm");
    } catch (err) { $("[data-err]", f).textContent = err.message; }
  });
  async function startEnroll() {
    showAuth("#enrollForm");
    try { const r = await api("/api/2fa/enroll"); $("#qr").innerHTML = r.qr_svg; $("#secret").textContent = r.secret; }
    catch (err) { $("[data-err]", $("#enrollForm")).textContent = err.message; }
  }
  $("#enrollForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try {
      const r = await api("/api/2fa/enroll", { method: "POST", json: { code: f.code.value } });
      f.code.value = ""; showRecovery(r.recovery_codes);
    } catch (err) { $("[data-err]", f).textContent = err.message; }
  });
  $("#useRecovery").addEventListener("click", () => {
    const f = $("#totpForm"); f.code.placeholder = "XXXX-XXXX"; $("#totpLabel").textContent = "Recovery code"; f.code.focus();
  });
  $("#totpForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try { await api("/api/2fa/verify", { method: "POST", json: { code: f.code.value } }); f.code.value = ""; boot(); }
    catch (err) { f.code.value = ""; $("[data-err]", f).textContent = err.message; }
  });
  $$("[data-cancel]").forEach((b) => b.addEventListener("click", async () => { await api("/api/logout", { method: "POST" }).catch(() => {}); wizard = false; boot(); }));
  $("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }).catch(() => {}); boot(); });

  // recovery codes step (after enrolment)
  let lastCodes = [];
  function showRecovery(codes) {
    lastCodes = codes || [];
    showAuth("#recoveryStep");
    $("#recoveryCodes").innerHTML = lastCodes.map((c) => `<span>${esc(c)}</span>`).join("");
    $("#savedCodes").checked = false; $("#recoveryNext").disabled = true;
  }
  function codesText() { return "Photo Slide recovery codes (" + location.host + ")\nEach code works once.\n\n" + lastCodes.join("\n") + "\n"; }
  $("#savedCodes").addEventListener("change", (e) => ($("#recoveryNext").disabled = !e.target.checked));
  $("#copyCodes").addEventListener("click", () => {
    (navigator.clipboard ? navigator.clipboard.writeText(codesText()) : Promise.reject()).then(() => toast("Copied"), () => toast("Copy not allowed here - use Download"));
  });
  $("#dlCodes").addEventListener("click", () => {
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([codesText()], { type: "text/plain" }));
    a.download = "photoslide-recovery-codes.txt"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  });
  $("#recoveryNext").addEventListener("click", () => { if (wizard) showAuth("#pinStep"); else { boot(); } });

  // PIN + access steps (wizard only)
  $("#pinStep").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    if (!f.pin.value) return toAccessStep();
    try { await api("/api/pin", { method: "POST", json: { pin: f.pin.value } }); f.reset(); toAccessStep(); }
    catch (err) { $("[data-err]", f).textContent = err.message; }
  });
  $("#pinSkip").addEventListener("click", toAccessStep);
  async function toAccessStep() {
    showAuth("#accessStep");
    try {
      const s = await api("/api/status"); const ip = s.your_ip || "";
      const m = ip.match(/^(\d+\.\d+\.\d+)\.\d+$/);
      $("#accessStep").cidr.value = m && !ip.startsWith("127.") ? m[1] + ".0/24" : "";
    } catch (e) { /* ignore */ }
  }
  $("#accessStep").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try {
      if (f.cidr.value.trim()) await api("/api/rules", { method: "POST", json: { cidr: f.cidr.value, action: "allow", scope: "slideshow", label: "Home network (setup)" } });
      finishWizard();
    } catch (err) { $("[data-err]", f).textContent = err.message; }
  });
  $("#accessSkip").addEventListener("click", finishWizard);
  function finishWizard() { wizard = false; toast("Setup complete"); startApp(); }

  // ================================================================ app shell
  const loaders = { dash: loadDash, firewall: loadFirewall, sources: loadSources, photos: loadPhotos, show: loadShow, music: loadMusic,
    appearance: loadAppearance, system: loadSystem, log: loadLog, account: loadAccount };
  let current = "dash", pollT = null;
  // ================================================================ watermark (version + update badge)
  async function refreshWatermark() {
    try {
      const s = await api("/api/status"); const u = s.update || {};
      const t = $("#wmText"); t.textContent = `Photo Slide v${s.version}`;
      t.title = (u.commit ? `Build ${u.commit}` : "") + (u.last_check ? ` · Last checked ${fmtTime(u.last_check)}` : " · Not checked yet");
      const b = $("#wmUpdate");
      if (u.available) { b.className = "wm-badge"; b.textContent = `⬆ v${u.remote_version} available`; b.title = "Open System → Updates"; }
      else if (u.error) { b.className = "wm-badge err"; b.textContent = "update check failed"; b.title = u.error.message || ""; }
      else b.className = "wm-badge hidden";
    } catch (e) { /* signed out */ }
  }
  $("#wmText").addEventListener("click", () => { if (!$("#app").classList.contains("hidden")) go("system"); });
  $("#wmUpdate").addEventListener("click", () => go("system"));
  setInterval(() => { if (!$("#app").classList.contains("hidden")) refreshWatermark(); }, 300000);

  function startApp() {
    $("#auth").classList.add("hidden"); $("#app").classList.remove("hidden"); refreshWatermark();
    go(location.hash.slice(1) || "dash");
  }
  function go(view) {
    if (!loaders[view]) view = "dash";
    current = view; location.hash = view;
    $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
    $$("main > section").forEach((s) => s.classList.toggle("hidden", s.dataset.view !== view));
    clearInterval(pollT);
    loaders[view]();
    if (view === "dash" || view === "sources") pollT = setInterval(() => loaders[current](), 5000);
  }
  $$("#nav a").forEach((a) => a.addEventListener("click", () => go(a.dataset.view)));

  // ================================================================ dashboard
  async function loadDash() {
    const s = await api("/api/status");
    const drift = Math.round(s.server_epoch - Date.now() / 1000);
    $("#dashWarn").innerHTML = (Math.abs(drift) >= 25 ? `<div class="banner bad">⚠ Server clock is ${Math.abs(drift)} s ${drift > 0 ? "ahead" : "behind"} - 2FA codes will fail. See <a data-goto="system">System</a>.</div>` : "") +
      (s.update && s.update.available ? `<div class="banner info">⬆ Photo Slide v${esc(s.update.remote_version)} is available. <a data-goto="system">Review and install</a></div>` : "");
    $$("[data-goto]").forEach((a) => a.addEventListener("click", () => go(a.dataset.goto)));
    const stat = (v, l, cls) => `<div class="stat"><b class="${cls || ""}">${esc(v)}</b><span>${esc(l)}</span></div>`;
    $("#stats").innerHTML =
      stat(s.photos, "photos in slideshow") + stat(s.sources, "share folders") +
      stat(s.allowlist_enforced ? "On" : "Off", "slideshow allowlist", s.allowlist_enforced ? "ok" : "bad") +
      stat(s.admin_allowlist_enforced ? "On" : "Off", "admin allowlist", s.admin_allowlist_enforced ? "ok" : "") +
      stat(s.blocked_24h, "blocked requests (24h)", s.blocked_24h ? "warn" : "") +
      stat(s.pin_set ? "Set" : "Not set", "gear-menu PIN", s.pin_set ? "ok" : "warn") +
      stat(s.library_mb + " MB", "library size") + stat(s.disk_free_gb + " GB", "disk free");
    $("#urls").innerHTML = s.slideshow_urls.map((u) => `<li><a href="${esc(u)}" target="_blank" rel="noopener">${esc(u)}</a></li>`).join("") +
      `<li class="muted small">You are connecting from ${esc(s.your_ip)} · version ${esc(s.version)}${s.heic ? "" : " · HEIC support missing"}</li>`;
    const b = await api("/api/blocked");
    $("#blockedRows").innerHTML = b.length ? b.map((r) => `<tr><td><code>${esc(r.ip)}</code></td><td>${esc(SCOPES[r.portal] || r.portal)}</td><td>${r.hits}</td><td>${fmtTime(r.last)}</td>
      <td><button class="small primary" data-allow="${esc(r.ip)}" data-portal="${esc(r.portal)}">Allow</button></td></tr>`).join("")
      : `<tr><td colspan="5" class="muted">Nothing blocked in the last 7 days.</td></tr>`;
    $$("[data-allow]").forEach((btn) => btn.addEventListener("click", async () => {
      const label = await modal({ title: "Allow " + btn.dataset.allow, text: "Give this device a name (optional).", yes: "Allow", no: "Cancel", input: { placeholder: "e.g. Living room TV" } });
      if (label === null) return;
      await api("/api/rules", { method: "POST", json: { cidr: btn.dataset.allow, action: "allow", scope: btn.dataset.portal, label } })
        .then(() => toast("Allowed " + btn.dataset.allow)).catch((e) => toast(e.message));
      loadDash();
    }));
  }

  // ================================================================ firewall
  async function loadFirewall() {
    const [rules, st] = await Promise.all([api("/api/rules"), api("/api/status")]);
    $("#fwSlide").checked = st.allowlist_enforced; $("#fwAdmin").checked = st.admin_allowlist_enforced;
    $("#yourIp").innerHTML = `You are connecting from <code>${esc(st.your_ip)}</code>.`;
    const host = await api("/api/rules/host").catch(() => []);
    const hostRows = host.map((ip) => `<tr class="locked"><td><span class="pill allow">allow</span></td><td>Both consoles</td>
      <td><code>${esc(ip)}</code></td><td>Host (this server) - built in</td><td>🔒</td><td class="small muted">always on</td></tr>`).join("");
    $("#ruleRows").innerHTML = hostRows + (rules.length ? rules.map((r) => `<tr>
      <td><span class="pill ${r.action}">${r.action}</span></td>
      <td><select data-scope="${r.id}">${Object.keys(SCOPES).map((k) => `<option value="${k}" ${k === r.scope ? "selected" : ""}>${SCOPES[k]}</option>`).join("")}</select></td>
      <td><code>${esc(r.cidr)}</code></td><td>${esc(r.label)}</td>
      <td><input type="checkbox" data-toggle="${r.id}" ${r.enabled ? "checked" : ""}></td>
      <td><button class="small danger" data-del="${r.id}" data-cidr="${esc(r.cidr)}">Delete</button></td></tr>`).join("")
      : `<tr><td colspan="6" class="muted">No rules yet.</td></tr>`);
    $$("[data-toggle]").forEach((c) => c.addEventListener("change", () => api("/api/rules/" + c.dataset.toggle, { method: "PATCH", json: { enabled: c.checked } })
      .catch((e) => { toast(e.message); loadFirewall(); })));
    $$("[data-scope]").forEach((c) => c.addEventListener("change", () => api("/api/rules/" + c.dataset.scope, { method: "PATCH", json: { scope: c.value } })
      .then(() => toast("Saved")).catch((e) => { toast(e.message); loadFirewall(); })));
    $$("[data-del]").forEach((b) => b.addEventListener("click", async () => {
      if (!(await confirmBox("Delete rule?", `Remove the rule for ${b.dataset.cidr}?`, { yes: "Delete", no: "Cancel", danger: true }))) return;
      await api("/api/rules/" + b.dataset.del, { method: "DELETE" }).catch((e) => toast(e.message)); loadFirewall();
    }));
  }
  async function setFw(portal, el) {
    const on = el.checked;
    if (!on && portal === "slideshow" && !(await confirmBox("Turn the slideshow allowlist off?", "Any device that can reach the slideshow port could then watch it.", { yes: "Turn off", no: "Cancel", danger: true }))) { el.checked = true; return; }
    if (on && portal === "admin" && !(await confirmBox("Restrict the admin console?", "Only IPs with an Admin or Both rule will reach the sign-in page. Your current IP must be allowed first.", { yes: "Restrict", no: "Cancel" }))) { el.checked = false; return; }
    try { await api("/api/firewall", { method: "POST", json: { portal, enforced: on } }); toast((portal === "admin" ? "Admin" : "Slideshow") + " allowlist " + (on ? "on" : "off")); }
    catch (e) { el.checked = !on; await confirmBox("Can't do that", e.message, { yes: "OK", no: "Close" }); }
  }
  $("#fwSlide").addEventListener("change", (e) => setFw("slideshow", e.target));
  $("#fwAdmin").addEventListener("change", (e) => setFw("admin", e.target));
  $("#ruleForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target; $("#ruleErr").textContent = "";
    try { await api("/api/rules", { method: "POST", json: { cidr: f.cidr.value, action: f.action.value, scope: f.scope.value, label: f.label.value } }); f.cidr.value = ""; f.label.value = ""; loadFirewall(); }
    catch (err) { $("#ruleErr").textContent = err.message; }
  });

  // ================================================================ sources
  const srcForm = $("#srcForm");
  function syncKind() {
    const smb = srcForm.kind.value === "smb";
    $$("[data-smb]").forEach((el) => el.classList.toggle("hidden", !smb));
    srcForm.path.placeholder = smb ? "\\\\nas\\photos\\family" : "/mnt/photos   or   D:\\Pictures   or   \\\\nas\\photos (Windows)";
  }
  srcForm.kind.addEventListener("change", syncKind); syncKind();
  function srcBody() {
    const f = srcForm;
    return { id: f.id.value || undefined, name: f.name.value, kind: f.kind.value, path: f.path.value, username: f.username.value,
      password: f.password.value, mode: f.mode.value, media: f.media.value, scan_minutes: parseInt(f.scan_minutes.value || "0", 10),
      recursive: f.recursive.checked, enabled: f.enabled.checked };
  }
  function resetSrcForm() {
    srcForm.reset(); srcForm.id.value = ""; srcForm.mode.disabled = false; srcForm.media.disabled = false; srcForm.password.placeholder = "(stored encrypted)"; syncKind();
    $("#srcFormTitle").textContent = "Add a share folder"; $("#srcCancel").classList.add("hidden"); $("#srcMsg").textContent = "";
  }
  $("#srcCancel").addEventListener("click", resetSrcForm);
  $("#srcTest").addEventListener("click", async () => {
    const m = $("#srcMsg"); m.className = "wide small muted"; m.textContent = "Testing…";
    try {
      const r = await api("/api/sources/test", { method: "POST", json: srcBody() });
      if (r.ok) { m.className = "wide small ok"; m.textContent = `Connected. Found ${r.images_seen}${r.capped ? "+" : ""} images` + (r.sample.length ? ` (e.g. ${r.sample.slice(0, 3).join(", ")})` : ""); }
      else { m.className = "wide small bad"; m.textContent = r.error; }
    } catch (e) { m.className = "wide small bad"; m.textContent = e.message; }
  });
  srcForm.addEventListener("submit", async (e) => {
    e.preventDefault(); const b = srcBody(); const m = $("#srcMsg");
    try {
      if (b.id) await api("/api/sources/" + b.id, { method: "PUT", json: b });
      else await api("/api/sources", { method: "POST", json: b });
      resetSrcForm(); toast(b.id ? "Saved" : "Added - first scan started"); loadSources();
    } catch (err) { m.className = "wide small bad"; m.textContent = err.message; }
  });
  let srcCache = [];
  async function loadSources() {
    srcCache = await api("/api/sources");
    $("#srcRows").innerHTML = srcCache.length ? srcCache.map((s) => {
      const p = s.progress && s.progress.running ? `<span class="warn">scanning… ${s.progress.seen} seen, ${s.progress.added} new</span>` : esc(s.last_result || "never");
      return `<tr><td>${esc(s.name)}${s.enabled ? "" : ' <span class="pill">hidden</span>'}</td><td><code>${esc(s.path)}</code>${s.kind === "smb" ? `<br><span class="small muted">SMB as ${esc(s.username || "guest")}</span>` : ""}</td>
        <td><span class="pill">${s.media === "music" ? "music · " : ""}${s.mode}</span></td><td>${s.photos}${s.media === "music" ? " songs" : ""}</td><td class="small">${p}</td>
        <td><button class="small" data-scan="${s.id}">Scan now</button> <button class="small" data-edit="${s.id}">Edit</button> <button class="small danger" data-rm="${s.id}">Delete</button></td></tr>`;
    }).join("") : `<tr><td colspan="6" class="muted">No share folders yet.</td></tr>`;
    $$("[data-scan]").forEach((b) => b.addEventListener("click", async () => { await api(`/api/sources/${b.dataset.scan}/scan`, { method: "POST" }); toast("Scan started"); setTimeout(loadSources, 800); }));
    $$("[data-rm]").forEach((b) => b.addEventListener("click", async () => {
      const s = srcCache.find((x) => String(x.id) === b.dataset.rm);
      if (!(await confirmBox(`Delete “${s.name}”?`, "Its photos are removed from PhotoSlide. Files on the share are NOT touched.", { yes: "Delete", no: "Cancel", danger: true }))) return;
      await api("/api/sources/" + b.dataset.rm, { method: "DELETE" }); loadSources();
    }));
    $$("[data-edit]").forEach((b) => b.addEventListener("click", () => {
      const s = srcCache.find((x) => String(x.id) === b.dataset.edit); const f = srcForm;
      f.id.value = s.id; f.name.value = s.name; f.kind.value = s.kind; f.path.value = s.path; f.username.value = s.username || "";
      f.password.value = ""; f.password.placeholder = s.has_password ? "(unchanged)" : "(none)";
      f.mode.value = s.mode; f.mode.disabled = true; f.media.value = s.media || "photos"; f.media.disabled = true; f.scan_minutes.value = s.scan_minutes; f.recursive.checked = !!s.recursive; f.enabled.checked = !!s.enabled;
      syncKind(); $("#srcFormTitle").textContent = "Edit " + s.name; $("#srcCancel").classList.remove("hidden"); window.scrollTo(0, 0);
    }));
  }

  // ================================================================ photos
  let page = 1;
  async function loadPhotos() {
    const sel = $("#photoFilter"), cur = sel.value || "all";
    const srcs = await api("/api/sources");
    sel.innerHTML = `<option value="all">All photos</option><option value="uploads">Uploaded</option>` + srcs.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
    sel.value = cur;
    const asel = $("#albumFilter"), acur = asel.value;
    const albums = await api("/api/albums").catch(() => []);
    asel.innerHTML = `<option value="">All albums</option>` + albums.map((a) => `<option value="${esc(a.album)}">${esc(a.album)} (${a.n})</option>`).join("");
    asel.value = albums.some((a) => a.album === acur) ? acur : "";
    asel.classList.toggle("hidden", !albums.length || (sel.value !== "all" && sel.value !== "uploads"));
    const r = await api(`/api/photos?page=${page}&per_page=60&source=${encodeURIComponent(sel.value)}&album=${encodeURIComponent(asel.value)}`);
    const pages = Math.max(1, Math.ceil(r.total / r.per_page));
    if (page > pages) { page = pages; return loadPhotos(); }
    $("#photoCount").textContent = r.total + " photos";
    $("#pgInfo").textContent = `Page ${page} of ${pages}`;
    $("#pgPrev").disabled = page <= 1; $("#pgNext").disabled = page >= pages;
    $("#photoGrid").innerHTML = r.items.map((p) => `<div class="ph ${p.enabled ? "" : "off"}" title="${esc(p.orig_name)}">
      <a href="/img/${p.id}" target="_blank" rel="noopener"><img loading="lazy" src="/thumb/${p.id}" alt=""></a>
      ${p.source_id == null && p.album ? `<span class="alb">${esc(p.album)}</span>` : ""}
      <div class="bar"><span>${esc(p.source_name || "Upload")}</span>
      <button data-hide="${p.id}" data-on="${p.enabled}">${p.enabled ? "Hide" : "Show"}</button>
      ${p.source_id == null ? `<button class="danger" data-delp="${p.id}" data-name="${esc(p.orig_name)}">✕</button>` : ""}</div></div>`).join("") || `<p class="muted">No photos.</p>`;
    $$("[data-hide]").forEach((b) => b.addEventListener("click", async () => { await api("/api/photos/" + b.dataset.hide, { method: "PATCH", json: { enabled: b.dataset.on !== "1" } }); loadPhotos(); }));
    $$("[data-delp]").forEach((b) => b.addEventListener("click", async () => {
      if (!(await confirmBox("Delete this photo?", `“${b.dataset.name}” will be removed from Photo Slide permanently.`, { yes: "Delete", no: "Cancel", danger: true }))) return;
      await api("/api/photos/" + b.dataset.delp, { method: "DELETE" }); loadPhotos();
    }));
  }
  $("#photoFilter").addEventListener("change", () => { page = 1; loadPhotos(); });
  $("#albumFilter").addEventListener("change", () => { page = 1; loadPhotos(); });
  $("#pgPrev").addEventListener("click", () => { page--; loadPhotos(); });
  $("#pgNext").addEventListener("click", () => { page++; loadPhotos(); });
  // shared uploader (files, folders -> albums, duplicates, progress)
  let adminUploader = null;
  $("#uploadToggle").addEventListener("click", () => {
    const p = $("#uploadPanel"); p.classList.toggle("hidden");
    if (!adminUploader && window.PSUploader) {
      adminUploader = window.PSUploader.create({
        root: $("#adminUploader"), api: "/api", thumb: "/thumb/", toast,
        onLocked: () => boot(),
        onFinished: (c) => { toast(`${c.done} uploaded` + (c.skipped ? ` · ${c.skipped} skipped` : "") + (c.failed ? ` · ${c.failed} failed` : "")); page = 1; loadPhotos(); }
      });
    }
  });

  // ================================================================ music
  let musicUploader = null, trkRows = [];
  const fmtDur = (d) => (d ? `${Math.floor(d / 60)}:${String(Math.round(d % 60)).padStart(2, "0")}` : "");
  async function loadMusic() {
    const [st, pls] = await Promise.all([api("/api/music/settings"), api("/api/music/playlists")]);
    const f = $("#musicForm");
    f.playlist.innerHTML = `<option value="all">All music</option>` + pls.map((p) => `<option value="${p.id}">${esc(p.name)} (${p.n})</option>`).join("");
    f.on.checked = st.on; f.shuffle.checked = st.shuffle; f.playlist.value = st.playlist; f.volume.value = st.volume; f.fade.value = st.fade;
    $("#mvolVal").textContent = st.volume + "%";
    const tf = $("#trackFilter"), cur = tf.value;
    tf.innerHTML = `<option value="">All songs</option>` + pls.map((p) => `<option value="${p.id}">Playlist: ${esc(p.name)}</option>`).join("");
    tf.value = pls.some((p) => String(p.id) === cur) ? cur : "";
    $("#plTarget").innerHTML = pls.length ? pls.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("") : `<option value="">(create a playlist first)</option>`;
    loadTracks();
  }
  async function loadTracks() {
    const q = $("#trackSearch").value.trim(), pl = $("#trackFilter").value;
    trkRows = await api(`/api/music/tracks?q=${encodeURIComponent(q)}&playlist=${encodeURIComponent(pl)}`);
    $("#trackCount").textContent = trkRows.length + " songs";
    $("#plRemove").classList.toggle("hidden", !pl); $("#plDelete").classList.toggle("hidden", !pl);
    $("#trkAll").checked = false;
    $("#trackRows").innerHTML = trkRows.length ? trkRows.map((t) => `<tr>
      <td><input type="checkbox" data-trk="${t.id}"></td><td>${esc(t.title || t.orig_name)}</td><td>${esc(t.artist)}</td>
      <td class="small">${esc(t.album || "")}${t.album ? "<br>" : ""}<span class="muted">${esc(t.source_name ? t.source_name + " / " + t.folder : t.folder)}</span></td>
      <td>${fmtDur(t.duration)}</td>
      <td><button class="small" data-play="${t.id}">▶</button> ${t.source_id == null ? `<button class="small danger" data-trkdel="${t.id}" data-name="${esc(t.title || t.orig_name)}">✕</button>` : ""}</td></tr>`).join("")
      : `<tr><td colspan="6" class="muted">No songs yet.</td></tr>`;
    $$("[data-play]").forEach((b) => b.addEventListener("click", () => { const a = $("#trkPreview"); a.classList.remove("hidden"); a.src = "/music/" + b.dataset.play; a.play().catch(() => {}); }));
    $$("[data-trkdel]").forEach((b) => b.addEventListener("click", async () => {
      if (!(await confirmBox("Delete this song?", `“${b.dataset.name}” will be removed from Photo Slide.`, { yes: "Delete", no: "Cancel", danger: true }))) return;
      await api("/api/music/tracks/" + b.dataset.trkdel, { method: "DELETE" }); loadMusic();
    }));
  }
  const selectedTracks = () => $$("[data-trk]").filter((c) => c.checked).map((c) => +c.dataset.trk);
  $("#trkAll").addEventListener("change", (e) => $$("[data-trk]").forEach((c) => (c.checked = e.target.checked)));
  let tsT; $("#trackSearch").addEventListener("input", () => { clearTimeout(tsT); tsT = setTimeout(loadTracks, 300); });
  $("#trackFilter").addEventListener("change", loadTracks);
  $("#plNew").addEventListener("click", async () => {
    const name = $("#plNewName").value.trim(); if (!name) return toast("Type a playlist name");
    const r = await api("/api/music/playlists", { method: "POST", json: { name } }); $("#plNewName").value = "";
    const sel = selectedTracks(); if (sel.length) await api(`/api/music/playlists/${r.id}/tracks`, { method: "POST", json: { add: sel } });
    toast("Playlist created" + (sel.length ? ` with ${sel.length} songs` : "")); loadMusic();
  });
  $("#plAdd").addEventListener("click", async () => {
    const pl = $("#plTarget").value, sel = selectedTracks();
    if (!pl) return toast("Create a playlist first"); if (!sel.length) return toast("Tick some songs first");
    await api(`/api/music/playlists/${pl}/tracks`, { method: "POST", json: { add: sel } }); toast(`Added ${sel.length} songs`); loadMusic();
  });
  $("#plRemove").addEventListener("click", async () => {
    const pl = $("#trackFilter").value, sel = selectedTracks(); if (!sel.length) return toast("Tick some songs first");
    await api(`/api/music/playlists/${pl}/tracks`, { method: "POST", json: { remove: sel } }); loadMusic();
  });
  $("#plDelete").addEventListener("click", async () => {
    const pl = $("#trackFilter").value;
    if (!(await confirmBox("Delete this playlist?", "The songs stay in the library.", { yes: "Delete", no: "Cancel", danger: true }))) return;
    await api("/api/music/playlists/" + pl, { method: "DELETE" }); $("#trackFilter").value = ""; loadMusic();
  });
  $("#musicForm").volume.addEventListener("input", (e) => ($("#mvolVal").textContent = e.target.value + "%"));
  $("#musicForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try { await api("/api/music/settings", { method: "POST", json: { on: f.on.checked, shuffle: f.shuffle.checked, playlist: f.playlist.value, volume: +f.volume.value, fade: +f.fade.value } });
      $("#musicMsg").textContent = "Saved ✓ - screens pick it up within a minute."; }
    catch (err) { $("#musicMsg").textContent = err.message; }
  });
  $("#musicUploadToggle").addEventListener("click", () => {
    $("#musicUploadPanel").classList.toggle("hidden");
    if (!musicUploader && window.PSUploader) {
      musicUploader = window.PSUploader.create({ root: $("#musicUploader"), api: "/api/music", audio: true, toast,
        onLocked: () => boot(), onFinished: (c) => { toast(`${c.done} songs uploaded` + (c.skipped ? ` · ${c.skipped} skipped` : "")); loadMusic(); } });
    }
  });

  // ================================================================ slideshow settings
  async function loadShow() {
    const r = await api("/api/settings"); const f = $("#showForm"); const s = r.settings;
    $$(".zone-sel", f).forEach((sel) => {
      const cur = s[sel.name], zones = (r.zones || []).slice();
      if (cur && !zones.some((z) => z[0] === cur)) zones.unshift([cur, cur]);
      sel.innerHTML = zones.map((z) => `<option value="${esc(z[0])}">${esc(z[1])} (${esc(z[0])})</option>`).join("");
    });
    for (const k in s) { const el = f.elements[k]; if (!el) continue; if (el.type === "checkbox") el.checked = !!s[k]; else el.value = s[k]; }
    const syncDual = () => $$(".dual-f", f).forEach((x) => x.classList.toggle("hidden", !f.dual_clock.checked));
    f.dual_clock.onchange = syncDual; syncDual();
    $("#pinState").textContent = r.pin_set ? "A PIN is set." : "No PIN set - the gear menu stays locked.";
    $("#rawForm").raw_quality.value = r.raw_quality || "fast"; $("#rawForm").raw_pairs.value = r.raw_pairs || "jpeg";
  }
  $("#showForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target; const body = {};
    Array.from(f.elements).forEach((el) => { if (!el.name) return; body[el.name] = el.type === "checkbox" ? el.checked : el.value; });
    try { await api("/api/settings", { method: "POST", json: body }); $("#showMsg").textContent = "Saved ✓ - screens pick it up within a minute."; }
    catch (err) { $("#showMsg").textContent = err.message; }
  });
  $("#rawForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try { await api("/api/settings", { method: "POST", json: { raw_quality: f.raw_quality.value, raw_pairs: f.raw_pairs.value } }); $("#rawMsg").textContent = "Saved ✓"; }
    catch (err) { $("#rawMsg").textContent = err.message; }
  });
  $("#pinForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try { await api("/api/pin", { method: "POST", json: { pin: f.pin.value } }); f.reset(); $("#pinMsg").className = "small ok"; $("#pinMsg").textContent = "PIN saved."; loadShow(); }
    catch (err) { $("#pinMsg").className = "small bad"; $("#pinMsg").textContent = err.message; }
  });
  $("#pinClear").addEventListener("click", async () => {
    if (!(await confirmBox("Remove the PIN?", "The gear menu on the slideshow stays locked until a new PIN is set.", { yes: "Remove", no: "Cancel", danger: true }))) return;
    await api("/api/pin", { method: "POST", json: { pin: "" } }); loadShow();
  });

  // ================================================================ appearance
  async function loadAppearance() {
    const r = await api("/api/settings");
    $("#wallPreview").style.backgroundImage = r.login_wallpaper ? `url('/login-bg?t=${Date.now()}')` : "";
    $("#wallDimRange").value = r.login_dim; $("#dimVal").textContent = r.login_dim + "%";
    $("#wallDim").style.opacity = r.login_wallpaper ? r.login_dim / 100 : 0;
  }
  $("#wallFile").addEventListener("change", async (e) => {
    const file = e.target.files[0]; e.target.value = ""; if (!file) return;
    const fd = new FormData(); fd.append("file", file, file.name);
    try { await api("/api/branding/wallpaper", { method: "POST", body: fd }); toast("Wallpaper saved"); loadAppearance(); }
    catch (err) { toast(err.message); }
  });
  $("#wallClear").addEventListener("click", async () => {
    if (!(await confirmBox("Remove the wallpaper?", "The sign-in page goes back to the default background.", { yes: "Remove", no: "Cancel" }))) return;
    await api("/api/branding/wallpaper", { method: "DELETE" }); loadAppearance();
  });
  let dimT;
  $("#wallDimRange").addEventListener("input", (e) => {
    $("#dimVal").textContent = e.target.value + "%"; $("#wallDim").style.opacity = e.target.value / 100;
    clearTimeout(dimT); dimT = setTimeout(() => api("/api/settings", { method: "POST", json: { login_dim: e.target.value } }).catch((err) => toast(err.message)), 400);
  });

  // ================================================================ system
  async function loadLog2() {
    const r = await api("/api/system/log?lines=300").catch((e) => ({ text: e.message }));
    const pre = $("#sysLog"); pre.textContent = r.text || "(empty)"; pre.scrollTop = pre.scrollHeight;
    if (r.file) $("#logFile").textContent = r.file;
  }
  let tzListLoaded = false;
  async function loadTz() {
    const r = await api("/api/system/timezone").catch(() => null); if (!r) return;
    const cur = r.current, sg = r.suggestion;
    const sel = $("#tzSelect");
    if (!tzListLoaded) {
      const list = await api("/api/system/timezones").catch(() => []);
      sel.innerHTML = list.map((z) => `<option value="${esc(z.id)}">${esc(z.label)}</option>`).join("");
      tzListLoaded = list.length > 0;
    }
    sel.value = cur.id;
    let html = "";
    if (cur.is_default && sg && sg.id) {
      html = `<div class="banner info">This server is still on <b>${esc(cur.id)}</b>. Its internet connection looks like it's in <b>${esc(sg.where || "?")}</b>,
        so the suggested time zone is <b>${esc(sg.id)}</b>. <button class="small primary" id="tzUseSg">Use ${esc(sg.id)}</button></div>`;
    } else if (cur.is_default && sg && (sg.error || sg.note)) {
      html = `<div class="banner warn">This server is on <b>${esc(cur.id)}</b>. ${esc(sg.note || sg.error)} - choose its time zone below.</div>`;
    }
    $("#tzBanner").innerHTML = html;
    const b = $("#tzUseSg"); if (b) b.addEventListener("click", () => setTz(sg.id));
  }
  async function setTz(id) {
    if (!(await confirmBox("Change the server time zone?", `Set this server to ${id}. 2FA isn't affected (it uses UTC). Times in logs and backups will use the new zone.`, { yes: "Change", no: "Cancel" }))) return;
    $("#tzMsg").textContent = "Changing…";
    try { const r = await api("/api/system/timezone", { method: "POST", json: { id } }); $("#tzMsg").textContent = "Now " + r.current.id; loadSystem(); }
    catch (e) { $("#tzMsg").textContent = e.message; }
  }
  $("#tzApply").addEventListener("click", () => setTz($("#tzSelect").value));

  async function loadSystem() {
    loadUpdates(); loadBackups(); loadLog2(); loadTz();
    $("#clockInfo").innerHTML = `<p class="muted">Loading…</p>`;
    const r = await api("/api/system"); const c = r.clock, fw = r.firewall;
    const drift = Math.round(c.server_epoch - Date.now() / 1000);
    const driftCls = Math.abs(drift) >= 25 ? "bad" : "ok";
    $("#clockInfo").innerHTML = `<div class="kv">
      <b>Server time (UTC)</b><span>${esc(c.server_utc)}</span>
      <b>Server local time</b><span>${esc(c.server_local)} · ${esc(c.timezone)}</span>
      <b>Difference to this device</b><span class="${driftCls}">${drift === 0 ? "in sync" : Math.abs(drift) + " s " + (drift > 0 ? "ahead" : "behind")}</span>
      <b>Internet time sync</b><span class="${c.ntp_synced === false ? "bad" : c.ntp_synced ? "ok" : ""}">${c.ntp_synced == null ? "unknown" : c.ntp_synced ? "yes" : "NO"}</span></div>
      <p class="small muted">2FA codes are based on UTC, so a server in Pacific time and a phone in Eastern time work fine together -
      what breaks codes is a clock that is actually wrong. Keep the difference under ~25 s. On Proxmox Windows VMs set
      <i>Options → Use local time for RTC = Yes</i> and keep Windows Time sync on.</p>`;
    let fwHtml = "";
    if (fw.os === "windows") {
      fwHtml += `<table class="tbl"><thead><tr><th>Rule</th><th>Port</th><th>Exists</th><th>Profiles</th><th>OK</th></tr></thead><tbody>` +
        fw.rules.map((x) => `<tr><td>${esc(x.name)}</td><td>${x.port}</td><td>${x.exists ? "yes" : "<span class='bad'>no</span>"}</td><td>${esc(x.profiles || "—")}</td>
          <td>${x.healthy ? "<span class='ok'>✓</span>" : "<span class='bad'>✗</span>"}</td></tr>`).join("") + `</tbody></table>`;
      if (fw.network_profiles && fw.network_profiles.length) {
        fwHtml += `<p class="small">Network profiles: ` + fw.network_profiles.map((p) => `${esc(p.InterfaceAlias)} = <b>${esc(p.Category)}</b>`).join(", ") + `</p>`;
      }
      fwHtml += `<p class="small muted">${esc(fw.hint)}</p>`;
      $("#repairFw").classList.toggle("hidden", fw.rules.every((x) => x.healthy));
    } else {
      fwHtml = `<p class="small">${fw.ufw ? "ufw: <code>" + esc(fw.ufw) + "</code>" : "ufw not installed (no host firewall to open)."}</p><p class="small muted">${esc(fw.hint)}</p>`;
      $("#repairFw").classList.add("hidden");
    }
    $("#fwInfo").innerHTML = fwHtml;
    $("#resyncBtn").classList.toggle("hidden", fw.os !== "windows");
    $("#sysInfo").innerHTML = `<div class="kv"><b>Host</b><span>${esc(r.summary.hostname)}</span><b>OS</b><span>${esc(r.summary.platform)}</span>
      <b>Python</b><span>${esc(r.summary.python)}</span><b>Photo Slide</b><span>${esc(r.version)}</span>
      <b>Ports</b><span>slideshow ${fw.ports.slideshow_port} · admin ${fw.ports.admin_port}</span></div>`;
  }
  $("#logRefresh").addEventListener("click", loadLog2);
  $("#repairFw").addEventListener("click", async () => {
    if (!(await confirmBox("Repair Windows Firewall rules?", "Recreates the two PhotoSlide inbound rules for all network profiles. Photo Slide's allowlist still decides who gets in.", { yes: "Repair", no: "Cancel" }))) return;
    const r = await api("/api/system/repair-firewall", { method: "POST" }).catch((e) => ({ ok: false, error: e.message }));
    $("#repairMsg").className = "small " + (r.ok ? "ok" : "bad"); $("#repairMsg").textContent = r.ok ? "Repaired." : r.error; loadSystem();
  });
  $("#resyncBtn").addEventListener("click", async () => {
    $("#resyncMsg").textContent = "Syncing…";
    const r = await api("/api/system/resync-clock", { method: "POST" }).catch((e) => ({ ok: false, detail: e.message }));
    $("#resyncMsg").textContent = (r.ok ? "Done. " : "Failed: ") + (r.detail || ""); loadSystem();
  });

  // ================================================================ updates
  let updPoll = null, updVersionBefore = null;
  async function loadUpdates() {
    let u;
    try { u = await api("/api/update"); } catch (e) { return; }
    const ago = u.last_check ? fmtTime(u.last_check) : "never";
    $("#updInfo").innerHTML = `${u.hostname ? `<b>Host</b><span><strong style="color:var(--accent)">${esc(u.hostname)}</strong> <span class="muted small">(${esc(u.platform || "")})</span></span>` : ""}
      <b>Channel</b><span>${u.channel === "testing" ? "Testing (every push)" : "Stable"}</span>
      <b>Installed</b><span>v${esc(u.version)}${u.commit ? " · " + esc(u.commit) : ""}${u.branch ? " (" + esc(u.branch) + ")" : ""}</span>
      <b>Last checked</b><span>${esc(ago)} <span class="muted small">(checks daily)</span></span>
      <b>Status</b><span>${!u.git ? '<span class="bad">Not a git clone - update with the scripts or a fresh clone</span>' :
        u.available ? `<span class="warn">v${esc(u.remote_version)} available - ${u.behind} new change(s)</span>`
        : u.no_stable ? '<span class="muted">No stable version published yet - this server stays on its current version</span>'
        : u.diverged ? '<span class="muted">Running a testing build; it will update when a newer version is marked stable</span>'
        : u.can_go_back ? `<span class="warn">Running a testing build (v${esc(u.version)}); stable is v${esc(u.stable_version)}</span>`
        : '<span class="ok">Up to date</span>'}</span>
      ${u.remote ? `<b>Source</b><span class="small">${esc(u.remote)}</span>` : ""}
      ${u.last_result ? `<b>Last update</b><span class="${u.last_result.ok ? "ok" : "bad"}">${esc(u.last_result.message)} <span class="muted small">${fmtTime(u.last_result.time)}</span></span>` : ""}
      ${u.dirty && u.dirty.length ? `<b>Warning</b><span class="bad">Code files changed on this server: ${esc(u.dirty.join(", "))} - updates will refuse to run.</span>` : ""}`;
    $("#updNotes").innerHTML = u.available ? `<div class="notes">${u.notes ? esc(u.notes) : (u.commits || []).map(esc).join("\n")}</div>` : "";
    $("#updInstall").classList.toggle("hidden", !u.available || (u.job && u.job.running));
    $("#updBack").classList.toggle("hidden", !u.can_go_back || u.available || (u.job && u.job.running));
    if (u.can_go_back) $("#updBack").textContent = `Go back to stable v${u.stable_version}`;
    const hs = $("#updHour");
    if (!hs.options.length) for (let h = 0; h < 24; h++) hs.add(new Option(String(h).padStart(2, "0") + ":00", h));
    hs.value = u.check_hour != null ? u.check_hour : 3;
    $("#updChannel").value = u.channel || "stable";
    $("#tokState").textContent = u.token_set ? "· token saved" : (u.https_remote ? "· no token yet (needed)" : "· not needed (SSH)");
    const j = u.job || {};
    if (j.running || (j.log && j.log.length)) {
      $("#updLog").classList.remove("hidden"); $("#updLog").textContent = (j.log || []).join("\n");
    }
    if (j.running && !updPoll) startUpdPoll();
  }
  $("#updCheck").addEventListener("click", async () => {
    $("#updMsg").textContent = "Checking GitHub…";
    const r = await api("/api/update/check", { method: "POST" }).catch((e) => ({ ok: false, error: e.message }));
    $("#updMsg").textContent = r.ok ? (r.available ? "Update found." : "You're up to date.") : r.error;
    loadUpdates(); refreshWatermark();
  });
  async function goBackToStable(ver) {
    const code = await modal({ title: `Go back to stable v${ver}?`, text: "Photo Slide backs up its settings, switches the code back to the stable version and restarts (about a minute). Your photos, music, TVs and settings stay. Features added after that version disappear until the next stable release. If anything fails it rolls back automatically. Enter a 6-digit code from your authenticator to confirm.", yes: "Go back", no: "Cancel", input: { placeholder: "123456" } });
    if (code === null) return;
    try {
      const cur = await api("/api/update"); updVersionBefore = cur.version;
      await api("/api/update/install", { method: "POST", json: { code, go_back: true } });
      $("#updBack").classList.add("hidden"); $("#updLog").classList.remove("hidden"); $("#updLog").textContent = "Starting…";
      startUpdPoll();
    } catch (e) { await confirmBox("Not started", e.message, { yes: "OK", no: "Close" }); }
  }
  $("#updBack").addEventListener("click", async () => { const u = await api("/api/update"); goBackToStable(u.stable_version); });
  $("#updInstall").addEventListener("click", async () => {
    const code = await modal({ title: "Install update?", text: "Photo Slide backs up its settings, installs the update and restarts (about a minute). If the new version fails, it rolls back automatically. Enter a 6-digit code from your authenticator to confirm.", yes: "Install", no: "Cancel", input: { placeholder: "123456" } });
    if (code === null) return;
    try {
      const cur = await api("/api/update"); updVersionBefore = cur.version; // the *running* version, not the commit on disk
      await api("/api/update/install", { method: "POST", json: { code } });
      $("#updInstall").classList.add("hidden"); $("#updLog").classList.remove("hidden"); $("#updLog").textContent = "Starting…";
      startUpdPoll();
    } catch (e) { await confirmBox("Update not started", e.message, { yes: "OK", no: "Close" }); }
  });
  function startUpdPoll() {
    clearInterval(updPoll);
    let downSince = null;
    updPoll = setInterval(async () => {
      try {
        const u = await api("/api/update");
        $("#updLog").textContent = ((u.job && u.job.log) || []).join("\n") || $("#updLog").textContent;
        // done only when a different version is actually running (the commit on disk changes mid-install)
        if (updVersionBefore && u.version !== updVersionBefore && !u.pending && !(u.job && u.job.running)) {
          clearInterval(updPoll); updPoll = null;
          await confirmBox("Update installed", `Photo Slide is now v${u.version}. The page will reload.`, { yes: "Reload", no: "Later" }) && location.reload();
          return;
        }
        if (u.job && !u.job.running && u.job.ok === false) { clearInterval(updPoll); updPoll = null; loadUpdates(); }
        if (downSince && u.version === updVersionBefore && !u.pending) { clearInterval(updPoll); updPoll = null; loadUpdates(); }
      } catch (e) {
        if (!downSince) downSince = Date.now();
        $("#updLog").textContent += "\n…restarting, waiting for Photo Slide to come back";
        if (Date.now() - downSince > 240000) { clearInterval(updPoll); updPoll = null; toast("Still restarting - refresh the page in a minute"); }
      }
    }, 3000);
  }
  $("#updChannel").addEventListener("change", async (e) => {
    const ch = e.target.value;
    if (!(await confirmBox(`Switch to the ${ch} channel?`, ch === "testing"
        ? "This server will be offered every new push, including unfinished test builds."
        : "This server will only be offered versions marked as tested. It never goes back to an older version.",
        { yes: "Switch", no: "Cancel" }))) { loadUpdates(); return; }
    $("#updMsg").textContent = "Checking GitHub…";
    const r = await api("/api/update/channel", { method: "POST", json: { channel: ch } }).catch((err) => ({ error: err.message }));
    $("#updMsg").textContent = r.error ? r.error : (r.available ? "Update found." : r.can_go_back ? "" : "You're up to date.");
    await loadUpdates(); refreshWatermark();
    if (ch === "stable" && r.can_go_back) goBackToStable(r.stable_version);
  });
  $("#updHour").addEventListener("change", (e) => api("/api/update/check-hour", { method: "POST", json: { hour: +e.target.value } })
    .then(() => toast("Daily check at " + e.target.selectedOptions[0].text)).catch((err) => toast(err.message)));
  $("#tokForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try { await api("/api/update/token", { method: "POST", json: { token: f.token.value } }); f.reset(); toast("Token saved"); loadUpdates(); }
    catch (err) { toast(err.message); }
  });
  $("#tokClear").addEventListener("click", async () => {
    if (!(await confirmBox("Remove the GitHub token?", "Update checks over HTTPS will stop working until a new token is saved.", { yes: "Remove", no: "Cancel", danger: true }))) return;
    await api("/api/update/token", { method: "DELETE" }); loadUpdates();
  });

  // ================================================================ backups
  async function loadBackups() {
    const rows = await api("/api/backups").catch(() => []);
    $("#bkRows").innerHTML = rows.length ? rows.map((b) => `<tr><td class="small"><code>${esc(b.name)}</code></td><td>v${esc(b.version || "?")}</td>
      <td>${b.size_kb} KB</td><td class="small">${fmtTime(b.created)}</td>
      <td><a class="btn small" href="/api/backups/${encodeURIComponent(b.name)}">Download</a> <button class="small danger" data-bkdel="${esc(b.name)}">Delete</button></td></tr>`).join("")
      : `<tr><td colspan="5" class="muted">No backups yet.</td></tr>`;
    $$("[data-bkdel]").forEach((btn) => btn.addEventListener("click", async () => {
      if (!(await confirmBox("Delete backup?", btn.dataset.bkdel, { yes: "Delete", no: "Cancel", danger: true }))) return;
      await api("/api/backups/" + encodeURIComponent(btn.dataset.bkdel), { method: "DELETE" }); loadBackups();
    }));
  }
  $("#bkNow").addEventListener("click", async () => {
    $("#bkMsg").textContent = "Backing up…";
    try { const r = await api("/api/backups", { method: "POST" }); $("#bkMsg").textContent = "Saved " + r.name; loadBackups(); }
    catch (e) { $("#bkMsg").textContent = e.message; }
  });

  // ================================================================ log
  async function loadLog() {
    const rows = await api("/api/log?limit=300");
    $("#logRows").innerHTML = rows.map((r) => `<tr><td class="small">${fmtTime(r.ts)}</td><td><code>${esc(r.ip)}</code></td><td>${esc(r.portal)}</td>
      <td><span class="pill ${/fail|blocked/.test(r.event) ? "deny" : ""}">${esc(r.event)}</span></td><td class="small">${esc(r.detail)}</td></tr>`).join("")
      || `<tr><td colspan="5" class="muted">Empty.</td></tr>`;
  }

  // ================================================================ account
  async function loadAccount() {
    const a = await api("/api/account"); $("#recLeft").textContent = a.recovery_left; $("#newCodes").innerHTML = "";
  }
  $("#pwForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    try { await api("/api/account/password", { method: "POST", json: { current: f.current.value, new: f.new.value } }); toast("Password changed - sign in again"); boot(); }
    catch (err) { $("#pwMsg").className = "small bad"; $("#pwMsg").textContent = err.message; }
  });
  $("#recForm").addEventListener("submit", async (e) => {
    e.preventDefault(); const f = e.target;
    if (!(await confirmBox("Make new recovery codes?", "Your old codes stop working immediately.", { yes: "Make new codes", no: "Cancel" }))) return;
    try {
      const r = await api("/api/account/recovery-codes", { method: "POST", json: { code: f.code.value } }); f.reset(); lastCodes = r.recovery_codes;
      $("#newCodes").innerHTML = `<div class="codes">${lastCodes.map((c) => `<span>${esc(c)}</span>`).join("")}</div>
        <div class="actions"><button type="button" id="dl2">Download .txt</button><span class="small muted">Shown once - save them now.</span></div>`;
      $("#dl2").addEventListener("click", () => $("#dlCodes").click());
      $("#recLeft").textContent = lastCodes.length;
    } catch (err) { toast(err.message); }
  });

  // logo intro: shown once per browser session, ~1.5 s, then fades into the console
  (function splash() {
    const sp = $("#splash"); if (!sp) return;
    let seen = false;
    try { seen = sessionStorage.getItem("ps_splash") === "1"; sessionStorage.setItem("ps_splash", "1"); } catch (e) { /* storage blocked */ }
    if (seen) { sp.remove(); return; }
    setTimeout(() => { sp.classList.add("out"); setTimeout(() => sp.remove(), 900); }, 1500);
  })();

  boot();
})();
