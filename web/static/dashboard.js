/* Control dashboard: live state, preview, quality, camera, diagnostics. */
(() => {
  const $ = CC.$;
  let snapshot = null;
  let player = null;
  let previewState = "idle";
  let pollTimer = null;
  let logTimer = null;
  let lastPreviewTry = 0;

  function pill(el, text, cls) {
    el.className = "pill " + (cls || "");
    el.innerHTML = '<span class="dot"></span> ';
    el.appendChild(document.createTextNode(text));
  }

  function renderSources(sources) {
    const rows = [
      ["Teacher screen", sources.screen],
      ["Phone camera", sources.camera],
      ["WebRTC program", sources.live],
      ["TV / HLS", sources.hls],
    ];
    $("#sources-body").innerHTML = rows.map(([name, s]) =>
      `<tr><td>${CC.escape(name)}</td><td>${s.ready ? '<span class="badge ok">ready</span>' : '<span class="badge">waiting</span>'}</td><td>${s.audio ? "yes" : "—"}</td><td class="num">${s.readers ?? 0}</td></tr>`
    ).join("");
  }

  function renderViewers(viewers) {
    const body = $("#viewers-body");
    if (!viewers.length) {
      body.innerHTML = '<tr><td colspan="6" class="muted">No viewers yet</td></tr>';
      return;
    }
    body.innerHTML = viewers.map((v) => `<tr>
      <td><span class="mono">${CC.escape(v.ip)}</span><br><span class="hint">${CC.escape(v.id.slice(0, 10))} · ${CC.seconds(v.connected_seconds)}</span></td>
      <td>${CC.modeName(v.mode)}<br><span class="hint">${v.width && v.height ? v.width + "×" + v.height : "—"}</span></td>
      <td class="num">${v.rtt_ms != null ? Math.round(v.rtt_ms) + " ms" : "—"}</td>
      <td class="num">${v.loss_pct != null ? v.loss_pct.toFixed(2) + "%" : "—"}</td>
      <td class="num">${CC.kbps(v.bitrate_kbps)}</td>
      <td class="num">${v.fps != null ? v.fps.toFixed(1) : "—"}</td>
    </tr>`).join("");
  }

  function renderEvents(events) {
    const body = $("#events-body");
    if (!events || !events.length) {
      body.innerHTML = '<tr><td colspan="3" class="muted">No events</td></tr>';
      return;
    }
    body.innerHTML = events.slice(-30).reverse().map((e) => {
      const time = e.ts ? new Date(e.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
      const color = e.level === "error" ? "var(--bad)" : e.level === "warning" ? "var(--warn)" : "var(--muted)";
      return `<tr><td class="mono">${CC.escape(time)}</td><td style="color:${color}">${CC.escape(e.level)}</td><td>${CC.escape(e.message)}</td></tr>`;
    }).join("");
  }

  function renderProcesses(procs) {
    const box = $("#processes");
    if (!procs || !procs.length) {
      box.innerHTML = "<dt>No child processes</dt><dd>—</dd>";
      return;
    }
    box.innerHTML = procs.map((p) =>
      `<dt>${CC.escape(p.name)} <span class="hint">pid ${p.pid}</span></dt><dd>${p.cpu_percent}% CPU · ${p.rss_mb} MB</dd>`
    ).join("");
  }

  function render(snap) {
    snapshot = snap;
    const live = snap.state === "live";
    pill($("#state-pill"), live ? "class live" : "class idle", live ? "live" : "");

    $("#stat-state").textContent = live ? "LIVE" : "IDLE";
    $("#stat-uptime").textContent = live ? CC.seconds(snap.session.uptime_seconds) : "not broadcasting";
    $("#stat-viewers").textContent = String(snap.viewer_count);
    const modes = {};
    snap.viewers.forEach((v) => { modes[v.mode] = (modes[v.mode] || 0) + 1; });
    $("#stat-modes").textContent = Object.keys(modes).length
      ? Object.entries(modes).map(([m, n]) => `${n}× ${CC.modeName(m)}`).join(" · ")
      : "none connected";
    const eff = snap.settings.effective_profile;
    const pref = snap.settings.profile;
    $("#stat-profile").textContent = eff;
    $("#stat-encoder").textContent = (snap.compositor.encoder || snap.encoder_detected || "—") + (eff !== pref ? ` · ceiling ${pref}` : "");
    $("#stat-cpu").textContent = snap.system.cpu_percent + "%";
    $("#stat-mem").textContent = `RAM ${snap.system.memory_percent}%` + (snap.system.memory_available_gb != null ? ` · ${snap.system.memory_available_gb} GB free` : "") + (snap.system.disk_free_gb ? ` · disk ${snap.system.disk_free_gb} GB` : "");

    $("#btn-start").disabled = live;
    $("#btn-stop").disabled = !live;
    $("#preview-hint").textContent = snap.compositor.last_error || (snap.last_error ? snap.last_error.message : "");

    const s = snap.settings;
    if (document.activeElement !== $("#profile-select")) $("#profile-select").value = s.profile;
    $("#auto-quality").checked = !!s.auto_quality;
    if (document.activeElement !== $("#composition-select")) $("#composition-select").value = s.composition;
    if (document.activeElement !== $("#audio-select")) $("#audio-select").value = s.audio_source;
    $("#viewer-pin").checked = !!s.viewer_requires_pin;
    if (document.activeElement !== $("#pull-source")) $("#pull-source").value = s.camera_source || "";

    $("#camera-url").value = snap.camera_ingest.rtsp_url;
    $("#camera-srt").value = snap.camera_ingest.srt_url || "";
    $("#camera-pass").value = snap.camera_ingest.password;
    $("#camera-mode").textContent = snap.camera_ingest.mode === "pull"
      ? "Pull mode · " + snap.camera_ingest.source
      : "Push mode · waiting for the phone to publish";

    $("#ca-fingerprint").textContent = snap.certificate.ca_fingerprint || "—";
    $("#ca-expiry").textContent = snap.certificate.not_after || "—";

    renderSources(snap.sources);
    renderViewers(snap.viewers);
    renderEvents(snap.events);
    renderProcesses(snap.system.processes);
    syncPreview(snap);
  }

  async function refresh() {
    try {
      render(await CC.api("/api/status"));
    } catch (err) {
      if (!String(err.message).includes("login required")) {
        pill($("#state-pill"), "controller offline", "bad");
      }
    }
  }

  /* ------------------------------------------------------------ preview */
  async function startPreview() {
    if (!snapshot || snapshot.state !== "live" || document.hidden) return;
    if (player) { player.stop(); player = null; }
    player = new CC.Player($("#preview-video"), { mode: "auto" });
    try {
      const mode = await player.start({ whep: "/whep", hls: snapshot.urls.hls });
      previewState = mode;
      $("#preview-badge").textContent = mode === "hls" ? "HLS preview" : "WebRTC preview";
      $("#preview-badge").className = "badge ok";
      $("#preview-overlay").classList.add("hidden");
    } catch (err) {
      $("#preview-badge").textContent = "preview retrying";
      $("#preview-badge").className = "badge bad";
      previewState = "error";
    }
  }

  function syncPreview(snap) {
    if (snap.state !== "live") {
      if (player) { player.stop(); player = null; }
      previewState = "idle";
      $("#preview-badge").textContent = "idle";
      $("#preview-badge").className = "badge";
      $("#preview-overlay").classList.remove("hidden");
      return;
    }
    const stale = player && player.pc && ["failed", "disconnected", "closed"].includes(player.pc.connectionState);
    const missing = player && !player.pc && !player.hls;
    if (!player || stale || missing) {
      const now = Date.now();
      if (now - lastPreviewTry > 5000) {
        lastPreviewTry = now;
        startPreview();
      }
    }
  }

  /* ------------------------------------------------------------ controls */
  function bind() {
    $("#btn-start").addEventListener("click", async () => {
      try { await CC.api("/api/session/start", { method: "POST" }); CC.toast("Class started"); await refresh(); }
      catch (e) { CC.toast(e.message, "err"); }
    });
    $("#btn-stop").addEventListener("click", async () => {
      try { await CC.api("/api/session/stop", { method: "POST" }); CC.toast("Class stopped"); await refresh(); }
      catch (e) { CC.toast(e.message, "err"); }
    });
    $("#btn-restart").addEventListener("click", async () => {
      try { await CC.api("/api/session/restart", { method: "POST" }); CC.toast("Pipeline restarted"); await refresh(); }
      catch (e) { CC.toast(e.message, "err"); }
    });
    $("#profile-select").addEventListener("change", async (e) => {
      try { await CC.api("/api/profile", { method: "POST", body: { profile: e.target.value } }); await refresh(); }
      catch (err) { CC.toast(err.message, "err"); }
    });
    $("#auto-quality").addEventListener("change", async (e) => {
      try { await CC.api("/api/auto-quality", { method: "POST", body: { enabled: e.target.checked } }); await refresh(); }
      catch (err) { CC.toast(err.message, "err"); }
    });
    $("#composition-select").addEventListener("change", async (e) => {
      try { await CC.api("/api/composition", { method: "POST", body: { mode: e.target.value } }); await refresh(); }
      catch (err) { CC.toast(err.message, "err"); }
    });
    $("#audio-select").addEventListener("change", async (e) => {
      try { await CC.api("/api/audio", { method: "POST", body: { source: e.target.value } }); await refresh(); }
      catch (err) { CC.toast(err.message, "err"); }
    });
    $("#viewer-pin").addEventListener("change", async (e) => {
      try { await CC.api("/api/viewer-pin", { method: "POST", body: { enabled: e.target.checked } }); await refresh(); }
      catch (err) { CC.toast(err.message, "err"); }
    });

    $("#btn-pull").addEventListener("click", async () => {
      try {
        await CC.api("/api/camera/source", { method: "POST", body: { source: $("#pull-source").value } });
        $("#pull-result").textContent = "Applied.";
        await refresh();
      } catch (err) { $("#pull-result").textContent = err.message; }
    });
    $("#btn-test").addEventListener("click", async () => {
      $("#pull-result").textContent = "Testing…";
      try {
        const result = await CC.api("/api/camera/test", { method: "POST", body: { source: $("#pull-source").value } });
        $("#pull-result").textContent = result.ok
          ? "Reachable: " + result.streams.map((s) => `${s.codec_name} ${s.width || ""}x${s.height || ""}`).join(", ")
          : "Failed: " + result.error;
      } catch (err) { $("#pull-result").textContent = err.message; }
    });

    $("#camera-reveal").addEventListener("click", () => {
      const input = $("#camera-pass");
      input.type = input.type === "password" ? "text" : "password";
      $("#camera-reveal").textContent = input.type === "password" ? "Show" : "Hide";
    });
    CC.$$("[data-copy]").forEach((button) => {
      button.addEventListener("click", () => CC.copy($("#" + button.dataset.copy).value, "Copied"));
    });

    $("#btn-rotate").addEventListener("click", async () => {
      try {
        const result = await CC.api("/api/pin/rotate", { method: "POST" });
        $("#pin-display").value = result.pin;
        CC.toast("New PIN: " + result.pin);
      } catch (e) { CC.toast(e.message, "err"); }
    });
    $("#btn-rotate-viewer").addEventListener("click", async () => {
      try {
        const result = await CC.api("/api/viewer-pin/rotate", { method: "POST" });
        $("#viewer-pin-display").value = result.pin;
        CC.toast("New viewer PIN: " + result.pin);
      } catch (e) { CC.toast(e.message, "err"); }
    });
    $("#btn-certs").addEventListener("click", async () => {
      if (!confirm("Regenerate the local CA and server certificate? Teacher devices must re-trust the new CA.")) return;
      try { await CC.api("/api/certs/regenerate", { method: "POST", body: { force: true } }); CC.toast("Certificates regenerated; restart the controller"); }
      catch (e) { CC.toast(e.message, "err"); }
    });
    $("#logout").addEventListener("click", async () => {
      try { await fetch("/api/logout", { method: "POST" }); } catch {}
      location.href = "/login";
    });

    $("#btn-diagnostics").addEventListener("click", runDiagnostics);
    $("#log-select").addEventListener("change", loadLog);
  }

  async function loadPin() {
    try {
      const result = await CC.api("/api/pin");
      $("#pin-display").value = result.pin;
      const viewer = await CC.api("/api/viewer-pin");
      $("#viewer-pin-display").value = viewer.pin;
    } catch { /* not fatal */ }
  }

  async function runDiagnostics() {
    $("#checks").innerHTML = '<p class="hint">Running…</p>';
    try {
      const d = await CC.api("/api/diagnostics");
      $("#checks").innerHTML = d.checks.map((c) =>
        `<div class="check ${c.ok ? "ok" : "bad"}"><span class="mark">${c.ok ? "✓" : "!"}</span><span><strong>${CC.escape(c.name)}</strong><br><span class="hint">${CC.escape(c.detail)}${c.hint ? " · " + CC.escape(c.hint) : ""}</span></span></div>`
      ).join("");
      $("#ports").innerHTML = Object.entries(d.ports).map(([name, p]) =>
        `<div class="badge ${p.listening ? "ok" : "bad"}">${CC.escape(name)} :${p.port} ${p.listening ? "open" : "closed"}</div>`
      ).join("");
      $("#diag-lan").textContent = `${d.ip} · ${d.cidr}`;
      $("#diag-wifi").textContent = d.wifi.signal_dbm != null
        ? `${d.wifi.signal_dbm} dBm · ${d.wifi.bitrate_mbps != null ? d.wifi.bitrate_mbps + " Mb/s" : d.wifi.link_quality}`
        : "not on Wi-Fi or unavailable";
      $("#diag-firewall").textContent = d.firewall;
      $("#diag-avahi").textContent = d.avahi ? "active" : "not running";
    } catch (err) {
      $("#checks").innerHTML = `<div class="alert bad">${CC.escape(err.message)}</div>`;
    }
  }

  async function loadLog() {
    try {
      const name = $("#log-select").value;
      const result = await CC.api("/api/logs/" + encodeURIComponent(name) + "?lines=160");
      $("#log-output").textContent = result.ok ? result.lines.join("\n") : result.error;
      const pre = $("#log-output");
      pre.scrollTop = pre.scrollHeight;
    } catch { /* ignore */ }
  }

  function schedule() {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      if (!document.hidden) { await refresh(); await loadLog(); }
      schedule();
    }, 2500);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && snapshot && snapshot.state === "live") {
      lastPreviewTry = 0;
      startPreview();
    }
  });

  bind();
  refresh().then(async () => {
    await Promise.all([loadPin(), runDiagnostics(), loadLog()]);
    schedule();
  });
})();
