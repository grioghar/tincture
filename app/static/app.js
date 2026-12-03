"use strict";
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  const state = {
    cfg: null,          // /api/config
    me: null,
    sso: false,
    users: [],
    items: [],
    serverSkew: 0,
    filter: "all",
    search: "",
    historyUser: "all",
    historySearch: "",
    historyExpanded: new Set(),
    submitOptions: null, // options used by the submit box
    queue: [],           // output ids in the play queue
    nowPlaying: null,    // output id
    pollTimer: null,
    optionsTarget: null, // {mode: "submit"} | {mode: "item", itemId}
  };

  // ------------------------------------------------------------ helpers
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const nowServer = () => Date.now() / 1000 + state.serverSkew;
  const fmtDuration = (s) => {
    if (!s && s !== 0) return "";
    s = Math.round(s);
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    return (h ? `${h}:${String(m).padStart(2, "0")}` : m) + ":" + String(sec).padStart(2, "0");
  };
  const fmtSize = (b) => {
    if (!b) return "";
    const u = ["B", "KB", "MB", "GB"];
    let i = 0;
    while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
    return `${b.toFixed(i > 1 ? 1 : 0)} ${u[i]}`;
  };
  const fmtIn = (secs) => {
    if (secs <= 0) return "soon";
    if (secs < 3600) return `${Math.ceil(secs / 60)} min`;
    if (secs < 86400 * 2) return `${Math.round(secs / 3600)} h`;
    return `${Math.round(secs / 86400)} days`;
  };
  const fmtAgo = (t) => {
    if (!t) return "";
    const s = nowServer() - t;
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    if (s < 86400 * 7) return `${Math.floor(s / 86400)} d ago`;
    return new Date(t * 1000).toLocaleDateString();
  };
  const hostOf = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
  const userById = (id) => state.users.find((u) => u.id === id);
  const initials = (name) => (name || "?").trim().split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  const avatar = (u, cls = "") => `<span class="avatar ${cls}" style="background:${esc(u?.color || "#a8a29e")}">${esc(initials(u?.name))}</span>`;
  const findOutput = (oid) => {
    for (const it of state.items) for (const o of it.outputs) if (o.id === oid) return [it, o];
    return [null, null];
  };

  function flash(el, text, kind = "ok", ms = 5000) {
    el.textContent = text;
    el.className = `msg ${kind}`;
    el.hidden = false;
    clearTimeout(el._t);
    if (ms) el._t = setTimeout(() => (el.hidden = true), ms);
  }

  // ------------------------------------------------------------ api
  async function api(path, opts = {}) {
    const init = { credentials: "same-origin", ...opts };
    if (opts.json !== undefined) {
      init.method = init.method || "POST";
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(opts.json);
    }
    const res = await fetch(path, init);
    if (res.status === 401 && path !== "/api/login") { showLogin(); throw new Error("Login required"); }
    const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
    if (res.status === 409 && data?.detail?.startsWith("Pick or create a profile")) openProfiles();
    if (!res.ok) throw new Error(data?.detail?.[0]?.msg || data?.detail || res.statusText);
    return data;
  }

  // ------------------------------------------------------------ boot / login
  async function boot() {
    const cfg = await api("/api/config");
    if (cfg.auth_required && !cfg.authenticated) return showLogin();
    state.cfg = cfg;
    state.me = cfg.me;
    state.sso = cfg.sso;
    state.submitOptions = { ...cfg.my_defaults };
    $("#login").hidden = true;
    $("#app").hidden = false;
    $("#logout").hidden = !cfg.auth_required;
    $("#version").textContent = `v${cfg.version}`;
    renderMe();
    syncSubmitPickers();
    await refresh();
    if (!state.me) openProfiles();
  }

  function showLogin() {
    $("#app").hidden = true;
    $("#login").hidden = false;
    $("#login-password").focus();
  }

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/login", { json: { password: $("#login-password").value } });
      $("#login-error").hidden = true;
      $("#login-password").value = "";
      boot();
    } catch (err) {
      $("#login-error").textContent = err.message;
      $("#login-error").hidden = false;
    }
  });
  $("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); location.reload(); });

  // ------------------------------------------------------------ profiles
  function renderMe() {
    const me = state.me;
    $("#me-avatar").outerHTML = me ? avatar(me).replace('class="avatar ', 'id="me-avatar" class="avatar ') : `<span class="avatar" id="me-avatar">?</span>`;
    $("#me-name").textContent = me ? me.name : "Choose profile";
  }

  async function setMe(me) {
    state.me = me;
    const cfg = await api("/api/config");
    state.cfg = cfg;
    state.submitOptions = { ...cfg.my_defaults };
    renderMe();
    syncSubmitPickers();
    refresh();
  }

  function openProfiles() {
    const dlg = $("#profiles");
    $("#profiles-msg").hidden = true;
    const sso = state.sso;
    $("#sso-note").hidden = !sso;
    if (sso && state.me) $("#sso-note").innerHTML = `${avatar(state.me)} Signed in as <b>${esc(state.me.name)}</b> through your sign-in page, so this profile is picked for you.`;
    $("#profiles-title").textContent = state.me ? "Profiles" : "Who's using Tincture?";
    $("#profile-grid").hidden = sso;
    $("#new-profile").hidden = sso;
    $("#rename-row").hidden = !state.me || sso;
    $("#rename-name").value = state.me?.name || "";
    $("#profile-grid").innerHTML = state.users.map((u) => `
      <button type="button" class="profile-tile ${u.id === state.me?.id ? "current" : ""}" data-user="${esc(u.id)}">
        ${avatar(u, "big")}
        <span class="pname">${esc(u.name)}</span>
        <span class="hint">${u.item_count || 0} video${u.item_count === 1 ? "" : "s"} · ${u.file_count || 0} file${u.file_count === 1 ? "" : "s"}</span>
      </button>`).join("") || `<p class="hint">No profiles yet. Add the first one below.</p>`;
    if (!dlg.open) dlg.showModal();
    if (!sso && !state.users.length) $("#new-profile-name").focus();
  }

  $("#me-btn").addEventListener("click", openProfiles);
  $("#profile-grid").addEventListener("click", async (e) => {
    const tile = e.target.closest("[data-user]");
    if (!tile) return;
    try {
      const res = await api(`/api/users/${tile.dataset.user}/select`, { method: "POST" });
      $("#profiles").close();
      await setMe(res.me);
    } catch (err) { flash($("#profiles-msg"), err.message, "bad"); }
  });
  async function addProfile() {
    const name = $("#new-profile-name").value.trim();
    if (!name) return $("#new-profile-name").focus();
    try {
      const res = await api("/api/users", { json: { name } });
      $("#new-profile-name").value = "";
      $("#profiles").close();
      await setMe(res.me);
    } catch (err) { flash($("#profiles-msg"), err.message, "bad"); }
  }
  $("#new-profile-btn").addEventListener("click", addProfile);
  $("#new-profile-name").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addProfile(); } });
  $("#rename-btn").addEventListener("click", async () => {
    try {
      const res = await api(`/api/users/${state.me.id}`, { method: "PATCH", json: { name: $("#rename-name").value } });
      state.me = res.me;
      renderMe();
      await refresh();
      openProfiles();
      flash($("#profiles-msg"), "Renamed.");
    } catch (err) { flash($("#profiles-msg"), err.message, "bad"); }
  });

  // ------------------------------------------------------------ options model
  const fmtSpec = (id) => state.cfg.options.formats.find((f) => f.id === id);

  function optionsSummary(o) {
    // Only what differs from "keep original"; the format/bitrate are shown by the pickers.
    const parts = [];
    if (o.sample_rate) parts.push(`${Number(o.sample_rate) / 1000} kHz`);
    if (o.channels === "1") parts.push("mono");
    if (o.channels === "2") parts.push("stereo");
    if (o.bit_depth) parts.push((fmtSpec(o.format).bit_depths.find((b) => b.id === o.bit_depth) || {}).label);
    if (o.normalize) parts.push("normalized");
    if (o.trim_start != null || o.trim_end != null) parts.push(`trim ${fmtDuration(o.trim_start || 0)}–${o.trim_end != null ? fmtDuration(o.trim_end) : "end"}`);
    return parts.join(" · ");
  }

  function fillSelect(sel, list, value, keepLabel) {
    sel.innerHTML = (keepLabel ? `<option value="">${esc(keepLabel)}</option>` : "") +
      list.map((x) => `<option value="${esc(x.id)}">${esc(x.label)}</option>`).join("");
    sel.value = list.some((x) => x.id === value) || (keepLabel && !value) ? (value || "") : (list[0]?.id ?? "");
  }

  function syncSubmitPickers() {
    if (!state.cfg) return;
    const o = state.submitOptions;
    const fmtSel = $("#format"), qSel = $("#quality");
    fmtSel.innerHTML = state.cfg.options.formats.map((f) => `<option value="${f.id}">${esc(f.label)}</option>`).join("");
    fmtSel.value = o.format;
    const spec = fmtSpec(o.format);
    fillSelect(qSel, spec.qualities, o.quality);
    qSel.hidden = !spec.qualities.length;
    $("#options-summary").textContent = optionsSummary(o);
    $("#submit-options").title = spec.hint;
  }
  $("#format").addEventListener("change", () => {
    const spec = fmtSpec($("#format").value);
    state.submitOptions = clampOptions({ ...state.submitOptions, format: spec.id, quality: spec.default });
    syncSubmitPickers();
  });
  $("#quality").addEventListener("change", () => { state.submitOptions.quality = $("#quality").value; });

  // Drop settings that the chosen format doesn't support.
  function clampOptions(o) {
    const spec = fmtSpec(o.format);
    const out = { ...o };
    if (!spec.qualities.some((q) => q.id === out.quality)) out.quality = spec.default;
    if (!spec.sample_rates.some((r) => r.id === String(out.sample_rate))) out.sample_rate = "";
    if (!spec.bit_depths.some((b) => b.id === out.bit_depth)) out.bit_depth = spec.bit_depths[0]?.id || "";
    if (o.format === "original") { out.channels = ""; out.normalize = false; }
    return out;
  }

  // ------------------------------------------------------------ wrench dialog
  function openOptions(target, opts, title, sub) {
    state.optionsTarget = target;
    $("#options-title").textContent = title;
    $("#options-sub").textContent = sub || "";
    $("#options-ok").textContent = target.mode === "submit" ? "Use these settings" : "Create file";
    $("#options-msg").hidden = true;
    const f = $("#o-format");
    f.innerHTML = state.cfg.options.formats.map((x) => `<option value="${x.id}">${esc(x.label)}</option>`).join("");
    f.value = opts.format;
    renderOptionFields(clampOptions(opts));
    $("#options-dlg").showModal();
  }

  function renderOptionFields(o) {
    const spec = fmtSpec(o.format);
    fillSelect($("#o-quality"), spec.qualities, o.quality);
    $("#o-quality-wrap").hidden = !spec.qualities.length;
    fillSelect($("#o-rate"), spec.sample_rates, String(o.sample_rate || ""), "Keep original");
    $("#o-rate-wrap").hidden = !spec.sample_rates.length;
    fillSelect($("#o-channels"), state.cfg.options.channels.filter((c) => c.id), o.channels, "Keep original");
    $("#o-channels-wrap").hidden = o.format === "original";
    fillSelect($("#o-depth"), spec.bit_depths, o.bit_depth);
    $("#o-depth-wrap").hidden = !spec.bit_depths.length;
    $("#o-normalize").checked = !!o.normalize;
    $("#o-normalize-wrap").hidden = o.format === "original";
    $("#o-trim-start").value = o.trim_start != null ? fmtDuration(o.trim_start) : "";
    $("#o-trim-end").value = o.trim_end != null ? fmtDuration(o.trim_end) : "";
    $("#o-hint").textContent = spec.hint;
  }

  function readOptionFields() {
    return {
      format: $("#o-format").value,
      quality: $("#o-quality").value,
      sample_rate: $("#o-rate").value,
      channels: $("#o-channels").value,
      bit_depth: $("#o-depth").value,
      normalize: $("#o-normalize").checked,
      trim_start: $("#o-trim-start").value.trim() || null,
      trim_end: $("#o-trim-end").value.trim() || null,
    };
  }

  $("#o-format").addEventListener("change", () => {
    const cur = readOptionFields();
    const spec = fmtSpec(cur.format);
    renderOptionFields(clampOptions({ ...cur, quality: spec.default, trim_start: parseTime(cur.trim_start), trim_end: parseTime(cur.trim_end) }));
  });

  function parseTime(v) {
    if (v == null || v === "") return null;
    const parts = String(v).split(":").map(Number);
    if (parts.some(isNaN)) return v; // let the server explain
    return parts.reduce((acc, p) => acc * 60 + p, 0);
  }

  $("#options-ok").addEventListener("click", async (e) => {
    e.preventDefault();
    const o = readOptionFields();
    const target = state.optionsTarget;
    try {
      if (target.mode === "submit") {
        const res = state.me ? await api("/api/me/prefs", { method: "PUT", json: { options: o } }) : { options: o };
        // keep any trim for this submission only
        state.submitOptions = { ...res.options, trim_start: parseTime(o.trim_start), trim_end: parseTime(o.trim_end) };
        syncSubmitPickers();
      } else {
        await api(`/api/items/${target.itemId}/outputs`, { json: { options: o } });
        refresh();
      }
      $("#options-dlg").close();
    } catch (err) {
      flash($("#options-msg"), err.message, "bad", 8000);
    }
  });

  $("#submit-options").addEventListener("click", () => {
    openOptions({ mode: "submit" }, { ...state.submitOptions }, "Extraction options",
      "Used for the links you add. Trim applies to this submission only; everything else is remembered for your profile.");
  });

  // ------------------------------------------------------------ submit
  async function submitText(text) {
    if (!state.me) return openProfiles();
    const btn = $("#submit-btn");
    btn.disabled = true;
    try {
      const res = await api("/api/items", { json: { text, options: state.submitOptions } });
      flash($("#submit-msg"), `Added ${res.added} link${res.added === 1 ? "" : "s"} to the queue.`);
      $("#links").value = "";
      clearSubmitTrim();
      setFilter("all");
      await refresh();
    } catch (err) {
      flash($("#submit-msg"), err.message, "bad", 8000);
    } finally {
      btn.disabled = false;
    }
  }

  async function submitFile(file) {
    if (!file) return;
    if (!state.me) return openProfiles();
    const fd = new FormData();
    fd.append("file", file);
    fd.append("options", JSON.stringify(state.submitOptions));
    try {
      const res = await api("/api/items/upload", { method: "POST", body: fd });
      flash($("#submit-msg"), `Added ${res.added} link${res.added === 1 ? "" : "s"} from ${file.name}.`);
      clearSubmitTrim();
      setFilter("all");
      await refresh();
    } catch (err) {
      flash($("#submit-msg"), `${file.name}: ${err.message}`, "bad", 8000);
    }
  }

  function clearSubmitTrim() {
    state.submitOptions.trim_start = state.submitOptions.trim_end = null;
    syncSubmitPickers();
  }

  $("#submit-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("#links").value.trim();
    if (text) submitText(text); else $("#links").focus();
  });
  $("#links").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#submit-form").requestSubmit(); });
  $("#file").addEventListener("change", (e) => { submitFile(e.target.files[0]); e.target.value = ""; });

  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => {
    if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
    dragDepth++;
    $("#drop-overlay").hidden = false;
  });
  window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#drop-overlay").hidden = true; } });
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    $("#drop-overlay").hidden = true;
    const file = e.dataTransfer?.files?.[0];
    if (file) return submitFile(file);
    const text = e.dataTransfer?.getData("text/plain");
    if (text) submitText(text);
  });

  // ------------------------------------------------------------ data refresh
  async function refresh() {
    try {
      const data = await api("/api/library");
      state.serverSkew = data.now - Date.now() / 1000;
      state.items = data.items;
      state.users = data.users;
      if (data.me && (!state.me || data.me.name !== state.me.name)) { state.me = data.me; renderMe(); }
      render();
    } catch (err) {
      console.warn(err);
    }
    schedulePoll();
  }

  const busy = (it) => it.status === "queued" || it.status === "processing" || it.outputs.some((o) => o.status === "queued" || o.status === "processing");

  function schedulePoll() {
    clearTimeout(state.pollTimer);
    const active = state.items.some(busy);
    state.pollTimer = setTimeout(refresh, document.hidden ? 30000 : active ? 1500 : 15000);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

  // ------------------------------------------------------------ rendering
  const STATUS_LABEL = { queued: "Queued", processing: "Fetching", done: "Ready", error: "Failed", expired: "Expired" };

  function itemStatus(it) {
    if (it.status === "queued" || it.status === "processing") return { cls: "processing", label: it.stage || STATUS_LABEL[it.status] };
    if (it.status === "error") return { cls: "error", label: "Failed" };
    if (it.status === "expired") return { cls: "expired", label: "Expired" };
    const outs = it.outputs;
    if (outs.some((o) => o.status === "processing" || o.status === "queued")) return { cls: "processing", label: "Converting" };
    if (outs.some((o) => o.status === "done")) return { cls: "done", label: "Ready" };
    if (outs.some((o) => o.status === "error")) return { cls: "error", label: "Failed" };
    return { cls: "done", label: "Fetched" };
  }

  function fileRow(it, o, { onlyUser } = {}) {
    const by = userById(o.user_id);
    const playing = state.nowPlaying === o.id;
    const done = o.status === "done";
    const active = o.status === "queued" || o.status === "processing";
    const mine = state.me && (o.user_id === state.me.id || it.user_id === state.me.id);
    const pct = Math.round((o.progress || 0) * 100);
    return `
      <li class="file ${playing ? "playing" : ""} ${o.status}" data-output="${esc(o.id)}">
        ${done ? `<button class="icon small" data-action="play" title="Play">${playing ? "❚❚" : "▶"}</button>` : `<span class="file-state">${active ? "⟳" : o.status === "error" ? "!" : "–"}</span>`}
        <span class="file-label">${esc(o.label)}</span>
        <span class="file-meta">
          ${done ? esc(fmtSize(o.filesize)) : active ? (o.status === "queued" ? "queued" : `${pct}%`) : o.status === "expired" ? "expired" : ""}
          ${!onlyUser && by && by.id !== state.me?.id ? ` · by ${esc(by.name)}` : ""}
        </span>
        ${o.status === "error" ? `<span class="file-err" title="${esc(o.error)}">${esc(o.error)}</span>` : ""}
        <span class="file-actions">
          ${done ? `<a class="icon small" data-action="download" href="/api/outputs/${esc(o.id)}/audio?download=1" download="${esc(o.filename)}" title="Download ${esc(o.filename)}">⬇</a>` : ""}
          ${o.status === "error" || o.status === "expired" ? `<button class="icon small" data-action="retry-output" title="Make this file again">↻</button>` : ""}
          ${mine ? `<button class="icon small" data-action="delete-output" title="${active ? "Cancel" : "Delete this file"}">✕</button>` : ""}
        </span>
        ${active && o.status === "processing" ? `<div class="bar thin"><div style="width:${pct}%"></div></div>` : ""}
      </li>`;
  }

  function itemCard(it, { compact = false, outputs = it.outputs, onlyUser = false, groupUser = null } = {}) {
    const st = itemStatus(it);
    const owner = userById(it.user_id);
    const isMine = state.me && (it.user_id === state.me.id || !it.user_id);
    const fetching = it.status === "queued" || it.status === "processing";
    const meta = [it.platform || hostOf(it.url)];
    if (it.uploader) meta.push(it.uploader);
    if (it.duration) meta.push(fmtDuration(it.duration));
    if (owner && owner.id !== groupUser && (compact || !isMine)) meta.push(`added by ${owner.name}`);
    if (it.status === "done") {
      if (it.pinned) meta.push("kept forever");
      else if (it.expires_at) meta.push(`expires in ${fmtIn(it.expires_at - nowServer())}`);
    } else {
      meta.push(fmtAgo(it.created_at));
    }
    const pct = Math.round((it.progress || 0) * 100);
    const files = outputs.map((o) => fileRow(it, o, { onlyUser })).join("");
    return `
      <li class="item ${compact ? "compact" : ""}" data-item="${esc(it.id)}">
        <div class="thumb">${it.thumbnail ? `<img loading="lazy" alt="" referrerpolicy="no-referrer" src="${esc(it.thumbnail)}" onerror="this.remove()">` : ""}</div>
        <div class="body">
          <div class="title-row">
            <a class="title" href="${esc(it.url)}" target="_blank" rel="noopener noreferrer" title="${esc(it.url)}">${esc(it.title || it.url)}</a>
            <span class="badge ${st.cls}">${esc(st.label)}</span>
          </div>
          <div class="meta">${esc(meta.filter(Boolean).join(" · "))}</div>
          ${fetching ? `<div class="bar ${it.status === "queued" || !pct ? "indeterminate" : ""}"><div style="width:${pct}%"></div></div>` : ""}
          ${it.status === "error" ? `<div class="err">${esc(it.error)}</div>` : ""}
          ${files ? `<ul class="files">${files}</ul>` : ""}
        </div>
        <div class="actions">
          <button class="icon" data-action="reprocess" title="Reprocess: fetch the post again and rebuild its files" ${fetching ? "disabled" : ""}>↻</button>
          <button class="icon wrench" data-action="wrench" title="New file with different settings (format, bitrate, sample rate, channels, trim…)">🔧</button>
          ${it.status === "done" && !compact ? `<button class="icon pin ${it.pinned ? "on" : ""}" data-action="pin" title="${it.pinned ? "Pinned: never expires (click to unpin)" : "Keep forever"}">📌</button>` : ""}
          ${isMine && !compact ? `<button class="icon" data-action="delete-item" title="${fetching ? "Cancel" : "Remove video and its files"}">✕</button>` : ""}
        </div>
      </li>`;
  }

  // Replace only the cards whose HTML changed, so clicks and hovers aren't disturbed.
  function syncList(container, entries) {
    const existing = new Map($$(":scope > [data-key]", container).map((el) => [el.dataset.key, el]));
    let prev = null;
    for (const { key, html } of entries) {
      let el = existing.get(key);
      existing.delete(key);
      if (!el || el._html !== html) {
        const tpl = document.createElement("template");
        tpl.innerHTML = html.trim();
        const fresh = tpl.content.firstElementChild;
        fresh.dataset.key = key;
        fresh._html = html;
        if (el) el.replaceWith(fresh);
        el = fresh;
      }
      const anchor = prev ? prev.nextElementSibling : container.firstElementChild;
      if (el !== anchor) container.insertBefore(el, anchor);
      prev = el;
    }
    existing.forEach((el) => el.remove());
  }

  // "Your videos": ones you added, plus ones you've made files from.
  const isMineOrConverted = (i) => !!state.me && (i.user_id === state.me.id || i.outputs.some((o) => o.user_id === state.me.id));
  const matchesSearch = (it, q) => !q || `${it.title || ""} ${it.uploader || ""} ${it.platform || ""} ${it.url}`.toLowerCase().includes(q);

  function myMatches(it) {
    const st = itemStatus(it).cls;
    const f = state.filter;
    if (f === "ready" && st !== "done") return false;
    if (f === "active" && st !== "processing") return false;
    if (f === "failed" && st !== "error") return false;
    if (f === "expired" && st !== "expired") return false;
    return matchesSearch(it, state.search);
  }

  function setFilter(f) {
    state.filter = f;
    $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.filter === f));
    render();
  }
  $$(".tab").forEach((t) => t.addEventListener("click", () => setFilter(t.dataset.filter)));
  $("#search").addEventListener("input", (e) => { state.search = e.target.value.trim().toLowerCase(); render(); });
  $("#history-search").addEventListener("input", (e) => { state.historySearch = e.target.value.trim().toLowerCase(); render(); });

  function render() {
    renderMine();
    renderHistory();
  }

  function renderMine() {
    const mine = state.me ? state.items.filter((i) => isMineOrConverted(i)) : [];
    const count = (cls) => mine.filter((i) => itemStatus(i).cls === cls).length || "";
    $("#count-all").textContent = mine.length || "";
    $("#count-ready").textContent = count("done");
    $("#count-active").textContent = count("processing");
    $("#count-failed").textContent = count("error");
    $("#count-expired").textContent = count("expired");

    const visible = mine.filter(myMatches);
    syncList($("#items"), visible.map((it) => ({ key: it.id, html: itemCard(it) })));
    $("#empty").hidden = visible.length > 0;
    $("#empty-title").textContent = !state.me ? "Pick a profile to get started." : mine.length ? "Nothing matches this view." : "Nothing here yet.";

    const ready = playableOutputs(visible);
    $("#play-all").disabled = !ready.length;
    const zip = $("#zip-all");
    const allDone = visible.flatMap((i) => i.outputs.filter((o) => o.status === "done").map((o) => o.id));
    zip.href = allDone.length ? `/api/zip?ids=${allDone.join(",")}` : "#";
    zip.classList.toggle("disabled", !allDone.length);
  }

  // One file per video for "Play all": the newest finished one.
  function playableOutputs(items) {
    return items.map((it) => [...it.outputs].reverse().find((o) => o.status === "done")).filter(Boolean).map((o) => o.id);
  }

  function renderHistory() {
    // Group by person: the videos they added or made files from, with the files they made.
    const groups = new Map(state.users.map((u) => [u.id, { user: u, items: [] }]));
    for (const it of state.items) {
      if (!matchesSearch(it, state.historySearch)) continue;
      const people = new Set(it.outputs.map((o) => o.user_id));
      if (it.user_id) people.add(it.user_id);
      for (const uid of people) {
        const g = groups.get(uid);
        if (!g) continue;
        const theirs = it.outputs.filter((o) => o.user_id === uid);
        g.items.push({ it, outputs: theirs });
      }
    }
    const chips = [`<button class="chip ${state.historyUser === "all" ? "on" : ""}" data-huser="all">Everyone <span>${state.items.length}</span></button>`]
      .concat(state.users.map((u) => `<button class="chip ${state.historyUser === u.id ? "on" : ""}" data-huser="${esc(u.id)}">${avatar(u, "tiny")} ${esc(u.name)} <span>${u.file_count || 0}</span></button>`));
    const chipsHtml = chips.join("");
    if ($("#user-chips")._html !== chipsHtml) { $("#user-chips").innerHTML = chipsHtml; $("#user-chips")._html = chipsHtml; }

    const list = [...groups.values()].filter((g) => g.items.length && (state.historyUser === "all" || g.user.id === state.historyUser));
    const entries = list.map((g) => {
      const u = g.user;
      const limit = state.historyExpanded.has(u.id) ? Infinity : 3;
      const shown = g.items.slice(0, limit);
      const files = g.items.reduce((n, x) => n + x.outputs.filter((o) => o.status === "done").length, 0);
      const html = `
        <section class="hgroup" data-group="${esc(u.id)}">
          <header class="hgroup-head">
            ${avatar(u, "big")}
            <div>
              <div class="hname">${esc(u.name)} ${state.me?.id === u.id ? `<span class="you">you</span>` : ""}</div>
              <div class="hint">${g.items.length} video${g.items.length === 1 ? "" : "s"} · ${files} downloadable file${files === 1 ? "" : "s"} · active ${esc(fmtAgo(u.last_active || u.last_seen || u.created_at))}</div>
            </div>
          </header>
          <ul class="items">${shown.map(({ it, outputs }) => itemCard(it, { compact: true, outputs, onlyUser: true, groupUser: u.id })).join("")}</ul>
          ${g.items.length > shown.length ? `<button class="btn ghost more" data-action="expand" data-user="${esc(u.id)}">Show all ${g.items.length}</button>` : ""}
        </section>`;
      return { key: u.id, html };
    });
    syncList($("#history-groups"), entries);
    $("#history-empty").hidden = entries.length > 0;
  }

  $("#user-chips").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-huser]");
    if (!chip) return;
    state.historyUser = chip.dataset.huser;
    render();
  });

  // ------------------------------------------------------------ actions (both lists)
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    if (action === "download") return; // plain link
    e.preventDefault();
    const card = btn.closest("[data-item]");
    const itemId = card?.dataset.item;
    const it = state.items.find((x) => x.id === itemId);
    const oid = btn.closest("[data-output]")?.dataset.output;
    try {
      switch (action) {
        case "play": {
          if (state.nowPlaying === oid && !$("#audio").paused) { $("#audio").pause(); return; }
          if (state.nowPlaying === oid) { $("#audio").play(); return; }
          // queue = the playable files in the list this button lives in
          const scope = btn.closest("#items, #history-groups");
          const ids = $$("[data-output]", scope).filter((el) => el.querySelector('[data-action="play"]')).map((el) => el.dataset.output);
          startQueue(ids, oid);
          return;
        }
        case "wrench": {
          if (!state.me) return openProfiles();
          // Start from your own latest file of this video, else your own defaults (never someone else's trim).
          const base = [...it.outputs].reverse().find((o) => o.user_id === state.me.id);
          const opts = base ? { ...base.options } : { ...state.submitOptions, trim_start: null, trim_end: null };
          openOptions({ mode: "item", itemId }, opts, "Make a new file", `From “${it.title || it.url}”. Uses the saved source audio, so nothing is downloaded again${it.has_source ? "" : " (the source has expired, so it will be fetched first)"}.`);
          return;
        }
        case "reprocess":
          if (it.outputs.length && !confirm(`Fetch “${it.title || it.url}” again and rebuild its ${it.outputs.length} file${it.outputs.length === 1 ? "" : "s"} with the same settings?`)) return;
          await api(`/api/items/${itemId}/reprocess`, { method: "POST" });
          break;
        case "pin":
          await api(`/api/items/${itemId}/pin`, { json: { pinned: !it.pinned } });
          break;
        case "delete-item":
          if (it.outputs.some((o) => state.nowPlaying === o.id)) closePlayer();
          await api(`/api/items/${itemId}`, { method: "DELETE" });
          break;
        case "retry-output":
          await api(`/api/outputs/${oid}/retry`, { method: "POST" });
          break;
        case "delete-output":
          if (state.nowPlaying === oid) closePlayer();
          await api(`/api/outputs/${oid}`, { method: "DELETE" });
          break;
        case "expand":
          state.historyExpanded.add(btn.dataset.user);
          render();
          return;
        default:
          return;
      }
      refresh();
    } catch (err) {
      alert(err.message);
    }
  });

  // ------------------------------------------------------------ player
  const audio = $("#audio");

  function startQueue(ids, startId) {
    if (!ids.length) return;
    state.queue = ids;
    play(startId || ids[0]);
  }

  function play(oid) {
    const [it, o] = findOutput(oid);
    if (!o || o.status !== "done") return;
    state.nowPlaying = oid;
    $("#player").hidden = false;
    audio.src = `/api/outputs/${oid}/audio`;
    audio.play().catch(() => {});
    $("#np-title").textContent = it.title || it.url;
    $("#np-sub").textContent = [it.uploader || it.platform, o.label].filter(Boolean).join(" · ");
    const thumb = $("#np-thumb");
    if (it.thumbnail) { thumb.src = it.thumbnail; thumb.referrerPolicy = "no-referrer"; thumb.hidden = false; } else thumb.hidden = true;
    const idx = state.queue.indexOf(oid);
    $("#np-prev").disabled = idx <= 0;
    $("#np-next").disabled = idx < 0 || idx >= state.queue.length - 1;
    if ("mediaSession" in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: it.title || "", artist: it.uploader || "", artwork: it.thumbnail ? [{ src: it.thumbnail }] : [],
      });
    }
    render();
  }

  function step(delta) {
    const idx = state.queue.indexOf(state.nowPlaying);
    for (let i = idx + delta; i >= 0 && i < state.queue.length; i += delta) {
      const [, o] = findOutput(state.queue[i]);
      if (o && o.status === "done") return play(o.id);
    }
  }

  function closePlayer() {
    audio.pause();
    audio.removeAttribute("src");
    state.nowPlaying = null;
    $("#player").hidden = true;
    render();
  }

  audio.addEventListener("ended", () => step(1));
  audio.addEventListener("play", render);
  audio.addEventListener("pause", render);
  $("#np-next").addEventListener("click", () => step(1));
  $("#np-prev").addEventListener("click", () => step(-1));
  $("#np-close").addEventListener("click", closePlayer);
  if ("mediaSession" in navigator) {
    navigator.mediaSession.setActionHandler("nexttrack", () => step(1));
    navigator.mediaSession.setActionHandler("previoustrack", () => step(-1));
  }
  $("#play-all").addEventListener("click", () => {
    const mine = state.items.filter(isMineOrConverted).filter(myMatches);
    startQueue(playableOutputs(mine).reverse()); // oldest first
  });
  $("#zip-all").addEventListener("click", (e) => { if ($("#zip-all").classList.contains("disabled")) e.preventDefault(); });

  // ------------------------------------------------------------ clear menu
  $("#clear-menu-btn").addEventListener("click", () => { if (!state.me) return openProfiles(); $("#clear-menu").showModal(); });
  $("#clear-menu").addEventListener("close", async () => {
    const action = $("#clear-menu").returnValue;
    if (!action) return;
    if (action === "clear_finished" && !confirm("Remove all of your finished videos and their files? Pinned videos are kept.")) return;
    await api("/api/items/bulk", { json: { action } });
    refresh();
  });

  // ------------------------------------------------------------ settings
  function syncChips() {
    const v = Number($("#retention").value);
    $$(".chips button").forEach((b) => b.classList.toggle("on", Number(b.dataset.hours) === v));
  }
  function renderCookieStatus() {
    const has = state.cfg.settings.has_cookies;
    $("#cookie-status").textContent = has ? "✓ cookies.txt installed" : "No cookies installed";
    $("#cookie-remove").hidden = !has;
  }
  $("#open-settings").addEventListener("click", () => {
    const s = state.cfg.settings;
    $("#retention").value = s.retention_hours;
    $("#history-days").textContent = s.history_days;
    syncChips();
    renderCookieStatus();
    $("#settings-msg").hidden = true;
    $("#settings").showModal();
  });
  $("#retention").addEventListener("input", syncChips);
  $$(".chips button").forEach((b) => b.addEventListener("click", () => { $("#retention").value = b.dataset.hours; syncChips(); }));
  $("#settings-save").addEventListener("click", async (e) => {
    e.preventDefault();
    try {
      state.cfg.settings = await api("/api/settings", { method: "PUT", json: { retention_hours: Number($("#retention").value || 0) } });
      $("#settings").close();
      refresh();
    } catch (err) { flash($("#settings-msg"), err.message, "bad"); }
  });
  $("#cookie-file").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      state.cfg.settings = await api("/api/cookies", { method: "POST", body: fd });
      renderCookieStatus();
      flash($("#settings-msg"), "Cookies saved. They'll be used for new downloads.");
    } catch (err) { flash($("#settings-msg"), err.message, "bad"); }
  });
  $("#cookie-remove").addEventListener("click", async () => {
    state.cfg.settings = await api("/api/cookies", { method: "DELETE" });
    renderCookieStatus();
  });

  setInterval(render, 60000); // keep "expires in" / "ago" fresh
  boot().catch((err) => console.error(err));
})();
