"use strict";
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  const state = {
    formats: [],
    settings: {},
    items: [],
    serverSkew: 0, // server time - local time, seconds
    filter: "all",
    search: "",
    queue: [], // ids in the current play queue
    nowPlaying: null,
    pollTimer: null,
  };

  // ------------------------------------------------------------ api
  async function api(path, opts = {}) {
    const init = { credentials: "same-origin", ...opts };
    if (opts.json !== undefined) {
      init.method = init.method || "POST";
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(opts.json);
    }
    const res = await fetch(path, init);
    if (res.status === 401 && path !== "/api/login") {
      showLogin();
      throw new Error("Login required");
    }
    const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
    if (!res.ok) throw new Error(data?.detail?.[0]?.msg || data?.detail || res.statusText);
    return data;
  }

  // ------------------------------------------------------------ helpers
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
    const s = Date.now() / 1000 + state.serverSkew - t;
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    return new Date(t * 1000).toLocaleDateString();
  };
  const hostOf = (url) => { try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; } };
  const nowServer = () => Date.now() / 1000 + state.serverSkew;

  function flash(el, text, kind = "ok", ms = 5000) {
    el.textContent = text;
    el.className = `msg ${kind}`;
    el.hidden = false;
    clearTimeout(el._t);
    if (ms) el._t = setTimeout(() => (el.hidden = true), ms);
  }

  // ------------------------------------------------------------ boot
  async function boot() {
    const cfg = await api("/api/config");
    if (cfg.auth_required && !cfg.authenticated) return showLogin();
    $("#login").hidden = true;
    $("#app").hidden = false;
    $("#logout").hidden = !cfg.auth_required;
    $("#version").textContent = `v${cfg.version}`;
    state.formats = cfg.formats;
    state.settings = cfg.settings;
    fillFormatPickers($("#format"), $("#quality"), cfg.settings.default_format, cfg.settings.default_quality, $("#format-hint"));
    await refresh();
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
  $("#logout").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    location.reload();
  });

  // ------------------------------------------------------------ format pickers
  function fillFormatPickers(fmtSel, qSel, fmt, quality, hintEl) {
    fmtSel.innerHTML = state.formats.map((f) => `<option value="${f.id}">${f.label}</option>`).join("");
    fmtSel.value = fmt;
    const syncQuality = (keep) => {
      const f = state.formats.find((x) => x.id === fmtSel.value);
      qSel.innerHTML = f.qualities.map((q) => `<option value="${q.id}">${q.label}</option>`).join("");
      qSel.hidden = !f.qualities.length;
      qSel.value = keep && f.qualities.some((q) => q.id === keep) ? keep : f.default;
      if (hintEl) hintEl.textContent = f.hint;
    };
    fmtSel.onchange = () => syncQuality();
    syncQuality(quality);
  }

  // ------------------------------------------------------------ submit
  async function submitText(text) {
    const btn = $("#submit-btn");
    btn.disabled = true;
    try {
      const res = await api("/api/items", {
        json: { text, format: $("#format").value, quality: $("#quality").value },
      });
      flash($("#submit-msg"), `Added ${res.added} link${res.added === 1 ? "" : "s"} to the queue.`);
      $("#links").value = "";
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
    const fd = new FormData();
    fd.append("file", file);
    fd.append("format", $("#format").value);
    fd.append("quality", $("#quality").value);
    try {
      const res = await api("/api/items/upload", { method: "POST", body: fd });
      flash($("#submit-msg"), `Added ${res.added} link${res.added === 1 ? "" : "s"} from ${file.name}.`);
      setFilter("all");
      await refresh();
    } catch (err) {
      flash($("#submit-msg"), `${file.name}: ${err.message}`, "bad", 8000);
    }
  }

  $("#submit-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("#links").value.trim();
    if (text) submitText(text);
    else $("#links").focus();
  });
  $("#links").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#submit-form").requestSubmit();
  });
  $("#file").addEventListener("change", (e) => {
    submitFile(e.target.files[0]);
    e.target.value = "";
  });

  // drag & drop a file anywhere
  let dragDepth = 0;
  window.addEventListener("dragenter", (e) => {
    if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
    dragDepth++;
    $("#drop-overlay").hidden = false;
  });
  window.addEventListener("dragleave", () => {
    if (--dragDepth <= 0) { dragDepth = 0; $("#drop-overlay").hidden = true; }
  });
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

  // ------------------------------------------------------------ list
  async function refresh() {
    try {
      const data = await api("/api/items");
      state.serverSkew = data.now - Date.now() / 1000;
      state.items = data.items;
      render();
    } catch (err) {
      console.warn(err);
    }
    schedulePoll();
  }

  function schedulePoll() {
    clearTimeout(state.pollTimer);
    const busy = state.items.some((i) => i.status === "queued" || i.status === "processing");
    state.pollTimer = setTimeout(refresh, document.hidden ? 30000 : busy ? 1500 : 15000);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

  const matches = (i) => {
    const f = state.filter;
    if (f === "ready" && i.status !== "done") return false;
    if (f === "active" && !["queued", "processing"].includes(i.status)) return false;
    if (f === "failed" && i.status !== "error") return false;
    if (f === "expired" && i.status !== "expired") return false;
    if (state.search) {
      const hay = `${i.title || ""} ${i.uploader || ""} ${i.platform || ""} ${i.url}`.toLowerCase();
      if (!hay.includes(state.search)) return false;
    }
    return true;
  };

  function setFilter(f) {
    state.filter = f;
    $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.filter === f));
    render();
  }
  $$(".tab").forEach((t) => t.addEventListener("click", () => setFilter(t.dataset.filter)));
  $("#search").addEventListener("input", (e) => { state.search = e.target.value.trim().toLowerCase(); render(); });

  function render() {
    const items = state.items;
    const count = (pred) => items.filter(pred).length || "";
    $("#count-all").textContent = items.length || "";
    $("#count-ready").textContent = count((i) => i.status === "done");
    $("#count-active").textContent = count((i) => i.status === "queued" || i.status === "processing");
    $("#count-failed").textContent = count((i) => i.status === "error");
    $("#count-expired").textContent = count((i) => i.status === "expired");

    const visible = items.filter(matches);
    const list = $("#items");
    const existing = new Map($$(".item", list).map((li) => [li.dataset.id, li]));
    const tpl = $("#item-tpl");
    let prev = null;
    for (const item of visible) {
      let li = existing.get(item.id);
      if (!li) li = tpl.content.firstElementChild.cloneNode(true);
      existing.delete(item.id);
      updateRow(li, item);
      const anchor = prev ? prev.nextSibling : list.firstChild;
      if (li !== anchor) list.insertBefore(li, anchor);
      prev = li;
    }
    existing.forEach((li) => li.remove());
    $("#empty").hidden = visible.length > 0;
    if (!visible.length && items.length) $("#empty").firstElementChild.textContent = "Nothing matches this view.";
    else $("#empty").firstElementChild.textContent = "Nothing here yet.";

    const ready = visible.filter((i) => i.status === "done");
    $("#play-all").disabled = !ready.length;
    $("#zip-all").href = `/api/zip?ids=${ready.map((i) => i.id).join(",")}`;
    $("#zip-all").classList.toggle("disabled", !ready.length);
    $("#zip-all").style.pointerEvents = ready.length ? "" : "none";
    $("#zip-all").style.opacity = ready.length ? "" : ".5";
  }

  const STATUS_LABEL = { queued: "Queued", processing: "Working", done: "Ready", error: "Failed", expired: "Expired" };

  function updateRow(li, item) {
    li.dataset.id = item.id;
    li.className = `item ${item.status === "done" ? "ready" : ""} ${state.nowPlaying === item.id ? "playing" : ""}`;
    const img = $(".thumb img", li);
    if (item.thumbnail && img.getAttribute("src") !== item.thumbnail) {
      img.src = item.thumbnail;
      img.referrerPolicy = "no-referrer";
      img.onerror = () => { img.removeAttribute("src"); img.hidden = true; };
    }
    img.hidden = !item.thumbnail;

    const title = $(".title", li);
    title.textContent = item.title || item.url;
    title.href = item.url;
    title.title = item.url;

    const badge = $(".badge", li);
    badge.className = `badge ${item.status}`;
    badge.textContent = item.status === "processing" && item.stage ? item.stage : STATUS_LABEL[item.status];

    const meta = [];
    if (item.platform) meta.push(item.platform);
    else meta.push(hostOf(item.url));
    if (item.uploader) meta.push(item.uploader);
    if (item.duration) meta.push(fmtDuration(item.duration));
    meta.push(item.format_label);
    if (item.filesize) meta.push(fmtSize(item.filesize));
    if (item.status === "done") {
      if (item.pinned) meta.push("kept forever");
      else if (item.expires_at) meta.push(`expires in ${fmtIn(item.expires_at - nowServer())}`);
    } else {
      meta.push(fmtAgo(item.created_at));
    }
    $(".meta", li).textContent = meta.join(" · ");

    const bar = $(".bar", li);
    const active = item.status === "queued" || item.status === "processing";
    bar.hidden = !active;
    bar.classList.toggle("indeterminate", item.status === "queued" || (item.progress || 0) === 0);
    $(".bar > div", li).style.width = `${Math.round((item.progress || 0) * 100)}%`;

    const err = $(".err", li);
    err.hidden = item.status !== "error";
    err.textContent = item.error || "";

    const dl = $(".dl", li);
    dl.hidden = item.status !== "done";
    dl.href = `/api/items/${item.id}/audio?download=1`;
    dl.setAttribute("download", item.filename || "");

    const pin = $(".pin", li);
    pin.hidden = item.status !== "done";
    pin.classList.toggle("on", item.pinned);
    pin.title = item.pinned ? "Pinned: never expires (click to unpin)" : "Keep forever";

    $(".retry", li).hidden = !["error", "expired"].includes(item.status);
    $(".del", li).title = active ? "Cancel" : "Remove";
  }

  $("#items").addEventListener("click", async (e) => {
    const btn = e.target.closest("button");
    const li = e.target.closest(".item");
    if (!btn || !li) return;
    const id = li.dataset.id;
    const item = state.items.find((i) => i.id === id);
    try {
      if (btn.classList.contains("play")) {
        const ready = state.items.filter(matches).filter((i) => i.status === "done").map((i) => i.id);
        startQueue(ready, id);
      } else if (btn.classList.contains("pin")) {
        await api(`/api/items/${id}/pin`, { json: { pinned: !item.pinned } });
      } else if (btn.classList.contains("retry")) {
        await api(`/api/items/${id}/retry`, { method: "POST" });
      } else if (btn.classList.contains("del")) {
        if (state.nowPlaying === id) closePlayer();
        await api(`/api/items/${id}`, { method: "DELETE" });
        li.remove();
      } else return;
      refresh();
    } catch (err) {
      alert(err.message);
    }
  });

  // ------------------------------------------------------------ player / playlist
  const audio = $("#audio");

  function startQueue(ids, startId) {
    if (!ids.length) return;
    state.queue = ids;
    play(startId || ids[0]);
  }

  function play(id) {
    const item = state.items.find((i) => i.id === id);
    if (!item || item.status !== "done") return;
    state.nowPlaying = id;
    $("#player").hidden = false;
    audio.src = `/api/items/${id}/audio`;
    audio.play().catch(() => {});
    $("#np-title").textContent = item.title || item.url;
    $("#np-sub").textContent = [item.uploader || item.platform, item.format_label].filter(Boolean).join(" · ");
    const thumb = $("#np-thumb");
    if (item.thumbnail) { thumb.src = item.thumbnail; thumb.referrerPolicy = "no-referrer"; thumb.hidden = false; }
    else thumb.hidden = true;
    const idx = state.queue.indexOf(id);
    $("#np-prev").disabled = idx <= 0;
    $("#np-next").disabled = idx < 0 || idx >= state.queue.length - 1;
    if ("mediaSession" in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: item.title || "", artist: item.uploader || "",
        artwork: item.thumbnail ? [{ src: item.thumbnail }] : [],
      });
    }
    render();
  }

  function step(delta) {
    const idx = state.queue.indexOf(state.nowPlaying);
    for (let i = idx + delta; i >= 0 && i < state.queue.length; i += delta) {
      const next = state.items.find((x) => x.id === state.queue[i]);
      if (next && next.status === "done") return play(next.id);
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
  $("#np-next").addEventListener("click", () => step(1));
  $("#np-prev").addEventListener("click", () => step(-1));
  $("#np-close").addEventListener("click", closePlayer);
  if ("mediaSession" in navigator) {
    navigator.mediaSession.setActionHandler("nexttrack", () => step(1));
    navigator.mediaSession.setActionHandler("previoustrack", () => step(-1));
  }
  $("#play-all").addEventListener("click", () => {
    // oldest first, so a batch plays in the order it was added
    const ids = state.items.filter(matches).filter((i) => i.status === "done").map((i) => i.id).reverse();
    startQueue(ids);
  });

  // ------------------------------------------------------------ clear menu
  $("#clear-menu-btn").addEventListener("click", () => $("#clear-menu").showModal());
  $("#clear-menu").addEventListener("close", async () => {
    const action = $("#clear-menu").returnValue;
    if (!action) return;
    if (action === "clear_finished" && !confirm("Remove every finished item and its audio file? Pinned items are kept.")) return;
    await api("/api/items/bulk", { json: { action } });
    refresh();
  });

  // ------------------------------------------------------------ settings
  function syncChips() {
    const v = Number($("#retention").value);
    $$(".chips button").forEach((b) => b.classList.toggle("on", Number(b.dataset.hours) === v));
  }

  async function renderCookieStatus() {
    $("#cookie-status").textContent = state.settings.has_cookies ? "✓ cookies.txt installed" : "No cookies installed";
    $("#cookie-remove").hidden = !state.settings.has_cookies;
  }

  $("#open-settings").addEventListener("click", async () => {
    const s = state.settings;
    $("#retention").value = s.retention_hours;
    $("#history-days").textContent = s.history_days;
    fillFormatPickers($("#s-format"), $("#s-quality"), s.default_format, s.default_quality);
    syncChips();
    renderCookieStatus();
    $("#settings-msg").hidden = true;
    $("#settings").showModal();
  });
  $("#retention").addEventListener("input", syncChips);
  $$(".chips button").forEach((b) => b.addEventListener("click", () => {
    $("#retention").value = b.dataset.hours;
    syncChips();
  }));

  $("#settings-save").addEventListener("click", async (e) => {
    e.preventDefault();
    try {
      state.settings = await api("/api/settings", {
        method: "PUT",
        json: {
          retention_hours: Number($("#retention").value || 0),
          default_format: $("#s-format").value,
          default_quality: $("#s-quality").value,
        },
      });
      fillFormatPickers($("#format"), $("#quality"), state.settings.default_format, state.settings.default_quality, $("#format-hint"));
      $("#settings").close();
      refresh();
    } catch (err) {
      flash($("#settings-msg"), err.message, "bad");
    }
  });

  $("#cookie-file").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      state.settings = await api("/api/cookies", { method: "POST", body: fd });
      renderCookieStatus();
      flash($("#settings-msg"), "Cookies saved. They'll be used for new extractions.");
    } catch (err) {
      flash($("#settings-msg"), err.message, "bad");
    }
  });
  $("#cookie-remove").addEventListener("click", async () => {
    state.settings = await api("/api/cookies", { method: "DELETE" });
    renderCookieStatus();
  });

  // tick "expires in" labels without hammering the server
  setInterval(render, 60000);

  boot().catch((err) => console.error(err));
})();
