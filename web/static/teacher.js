/* Teacher portal: WHIP publishing through the controller, one screen share. */
(() => {
  const $ = CC.$;
  /* The teacher laptop and classroom laptop are on the same LAN. Give the
     browser encoder enough headroom to preserve text detail before FFmpeg
     downscales once to the profile bitrate. Configurable as
     stream.source_max_kbps; 6 Mbps is safe on 2.4 GHz. */
  const SOURCE_MAX_BITRATE = 6_000_000;
  let snapshot = null;
  let localStream = null;
  let publisher = null;
  let whipSession = null;
  let sessionLive = false;
  let sharing = false;
  let pollTimer = null;
  let retryTimer = null;
  let retries = 0;

  const els = {
    statePill: $("#state-pill"),
    stateText: $("#state-text"),
    uptime: $("#uptime"),
    uptimePill: $("#uptime-pill"),
    live: $("#btn-live"),
    stop: $("#btn-stop"),
    restart: $("#btn-restart"),
    share: $("#btn-share"),
    unshare: $("#btn-unshare"),
    localVideo: $("#local-video"),
    localOverlay: $("#local-overlay"),
    shareBadge: $("#share-badge"),
    hint: $("#class-hint"),
  };

  function setButtonState() {
    els.live.disabled = sessionLive;
    els.stop.disabled = !sessionLive;
    els.restart.disabled = !sessionLive;
    els.share.disabled = sharing;
    els.unshare.disabled = !sharing;
    els.shareBadge.textContent = sharing ? "sharing" : "not sharing";
    els.shareBadge.className = "badge " + (sharing ? "ok" : "");
    els.localOverlay.classList.toggle("hidden", sharing);
  }

  function render(snap) {
    snapshot = snap;
    sessionLive = snap.state === "live";
    els.statePill.className = "pill " + (sessionLive ? "live" : "");
    els.stateText.textContent = sessionLive ? "class live" : "class idle";
    els.uptime.textContent = sessionLive ? CC.seconds(snap.session.uptime_seconds) : "idle";
    els.uptimePill.className = "pill " + (sessionLive ? "live" : "");

    const src = snap.sources;
    const name = (s) => (s.ready ? "ready" : "waiting");
    $("#src-screen").textContent = name(src.screen);
    $("#src-camera").textContent = name(src.camera);
    $("#src-live").textContent = name(src.live);
    $("#src-hls").textContent = name(src.hls);

    const prof = snap.settings.effective_profile;
    const pref = snap.settings.profile;
    $("#program-profile").textContent = prof === pref ? prof : `${prof} (auto, ceiling ${pref})`;
    $("#program-encoder").textContent = snap.compositor.encoder || snap.encoder_detected || "—";
    const c = snap.compositor;
    $("#program-fps").textContent = c.running ? `${c.fps.toFixed(1)} fps · ${c.frame} frames` : "not encoding";
    $("#program-bitrate").textContent = c.running ? CC.kbps(snap.sources.live.bitrate_kbps || c.bitrate_kbps) : "—";
    $("#viewer-count").textContent = String(snap.viewer_count);
    $("#program-error").textContent = c.last_error || (snap.last_error ? snap.last_error.message : "");

    const settings = snap.settings;
    if (document.activeElement !== $("#profile-select")) $("#profile-select").value = settings.profile;
    $("#auto-quality").checked = !!settings.auto_quality;
    if (document.activeElement !== $("#composition-select")) $("#composition-select").value = settings.composition;
    if (document.activeElement !== $("#audio-select")) $("#audio-select").value = settings.audio_source;

    $("#camera-url").value = snap.camera_ingest.rtsp_url;
    $("#camera-srt").value = snap.camera_ingest.srt_url || "";
    $("#camera-pass").value = snap.camera_ingest.password;
    $("#camera-mode").textContent = snap.camera_ingest.mode === "pull"
      ? "Pulling from: " + snap.camera_ingest.source
      : "Push mode: the phone publishes to this laptop.";
    $("#viewer-url").value = snap.urls.viewer;
    $("#viewer-open").href = "/tv";
    setButtonState();
  }

  async function refresh() {
    try {
      render(await CC.api("/api/status"));
    } catch (err) {
      if (!String(err.message).includes("login required")) {
        els.stateText.textContent = "controller unreachable";
        els.statePill.className = "pill bad";
      }
    }
  }

  function schedule() {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => { await refresh(); schedule(); }, 2000);
  }

  /* ------------------------------------------------------------ publishing */
  async function publish(stream) {
    const pc = new RTCPeerConnection({ iceServers: [] });
    publisher = pc;
    const [videoTrack] = stream.getVideoTracks();
    if (videoTrack) videoTrack.contentHint = "text";
    stream.getTracks().forEach((track) => pc.addTrack(track, stream));
    CC.preferCodecs(pc);
    /* Ask the browser encoder to keep resolution and spend more bits on the
       screen than a default camera-style WebRTC sender would. */
    for (const sender of pc.getSenders()) {
      if (!sender.track || sender.track.kind !== "video") continue;
      try {
        const params = sender.getParameters();
        if (!params.encodings || !params.encodings.length) params.encodings = [{}];
        const configured = snapshot && snapshot.settings && snapshot.settings.source_max_kbps;
        params.encodings[0].maxBitrate = (configured ? configured * 1000 : SOURCE_MAX_BITRATE);
        if ("degradationPreference" in params) {
          params.degradationPreference = "maintain-resolution";
        }
        await sender.setParameters(params);
      } catch { /* older browsers: keep defaults */ }
    }
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed" && sharing) {
        scheduleRetry();
      }
    };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await CC.waitForIce(pc);
    const res = await fetch("/whip", {
      method: "POST",
      headers: { "Content-Type": "application/sdp" },
      body: pc.localDescription.sdp,
    });
    if (!res.ok) throw new Error("Publishing failed: " + (await res.text()));
    whipSession = res.headers.get("Location");
    await pc.setRemoteDescription({ type: "answer", sdp: await res.text() });
    retries = 0;
  }

  function stopSharing(notify = true) {
    clearingRetry();
    if (publisher) {
      try { publisher.close(); } catch {}
      publisher = null;
    }
    if (whipSession) {
      fetch(whipSession, { method: "DELETE" }).catch(() => {});
      whipSession = null;
    }
    if (localStream) {
      localStream.getTracks().forEach((t) => t.stop());
      localStream = null;
    }
    els.localVideo.srcObject = null;
    if (sharing && notify) CC.toast("Screen sharing stopped");
    sharing = false;
    setButtonState();
  }

  function clearingRetry() {
    clearTimeout(retryTimer);
    retryTimer = null;
  }

  function scheduleRetry() {
    if (!sharing || retryTimer) return;
    if (retries >= 3) {
      CC.toast("Screen publish failed repeatedly. Press Stop sharing and share again.", "err");
      return;
    }
    retries += 1;
    retryTimer = setTimeout(async () => {
      retryTimer = null;
      if (!sharing || !localStream) return;
      try {
        await publish(localStream);
        CC.toast("Screen publish recovered");
      } catch (err) {
        CC.toast("Retrying screen publish: " + err.message, "err");
        scheduleRetry();
      }
    }, 2000);
  }

  async function captureScreen() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      throw new Error("This browser cannot capture a screen. Use Chrome, Edge or Firefox on the teacher laptop.");
    }
    return navigator.mediaDevices.getDisplayMedia({
      video: {
        frameRate: { ideal: 30, max: 30 },
        width: { ideal: 1920, max: 1920 },
        height: { ideal: 1080, max: 1080 },
      },
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      systemAudio: "include",
      surfaceSwitching: "include",
      selfBrowserSurface: "include",
    });
  }

  async function shareScreen() {
    const stream = await captureScreen();
    localStream = stream;
    sharing = true;
    const [video] = stream.getVideoTracks();
    if (video) {
      video.addEventListener("ended", () => stopSharing());
    }
    els.localVideo.srcObject = stream;
    els.localVideo.play().catch(() => {});
    setButtonState();
    try {
      await publish(stream);
    } catch (err) {
      stopSharing(false);
      throw err;
    }
    CC.toast("Screen shared. Students can watch now.");
  }

  async function goLive() {
    if (!sessionLive) {
      await CC.api("/api/session/start", { method: "POST" });
      sessionLive = true;
      CC.toast("Class started");
    }
    await refresh();
    try {
      await shareScreen();
    } catch (err) {
      if (err && err.name === "NotAllowedError") {
        els.hint.textContent = "Screen share was cancelled. The class is live; share your screen whenever you are ready.";
      } else {
        CC.toast(err.message || String(err), "err");
      }
    }
    await refresh();
  }

  async function stopClass() {
    stopSharing(false);
    await CC.api("/api/session/stop", { method: "POST" });
    sessionLive = false;
    CC.toast("Class stopped");
    await refresh();
  }

  /* ------------------------------------------------------------ controls */
  function bind() {
    els.live.addEventListener("click", () => goLive().catch((e) => CC.toast(e.message, "err")));
    els.share.addEventListener("click", async () => {
      try {
        if (!sessionLive) {
          await CC.api("/api/session/start", { method: "POST" });
          sessionLive = true;
        }
        await shareScreen();
        await refresh();
      } catch (err) {
        if (!(err && err.name === "NotAllowedError")) CC.toast(err.message, "err");
      }
    });
    els.unshare.addEventListener("click", () => stopSharing());
    els.stop.addEventListener("click", () => stopClass().catch((e) => CC.toast(e.message, "err")));
    els.restart.addEventListener("click", async () => {
      try {
        await CC.api("/api/session/restart", { method: "POST" });
        CC.toast("Stream restarted");
      } catch (e) { CC.toast(e.message, "err"); }
    });

    $("#profile-select").addEventListener("change", async (e) => {
      try { await CC.api("/api/profile", { method: "POST", body: { profile: e.target.value } }); }
      catch (err) { CC.toast(err.message, "err"); }
    });
    $("#auto-quality").addEventListener("change", async (e) => {
      try { await CC.api("/api/auto-quality", { method: "POST", body: { enabled: e.target.checked } }); }
      catch (err) { CC.toast(err.message, "err"); }
    });
    $("#composition-select").addEventListener("change", async (e) => {
      try { await CC.api("/api/composition", { method: "POST", body: { mode: e.target.value } }); }
      catch (err) { CC.toast(err.message, "err"); }
    });
    $("#audio-select").addEventListener("change", async (e) => {
      try { await CC.api("/api/audio", { method: "POST", body: { source: e.target.value } }); }
      catch (err) { CC.toast(err.message, "err"); }
    });

    $("#camera-copy").addEventListener("click", () => CC.copy($("#camera-url").value, "Camera URL copied"));
    $("#camera-copy-srt").addEventListener("click", () => CC.copy($("#camera-srt").value, "SRT URL copied"));
    $("#camera-copy-pass").addEventListener("click", () => CC.copy($("#camera-pass").value, "Password copied"));
    $("#camera-reveal").addEventListener("click", () => {
      const input = $("#camera-pass");
      input.type = input.type === "password" ? "text" : "password";
      $("#camera-reveal").textContent = input.type === "password" ? "Show" : "Hide";
    });
    $("#viewer-copy").addEventListener("click", () => CC.copy($("#viewer-url").value, "Viewer URL copied"));

    $("#btn-pull").addEventListener("click", async () => {
      try {
        await CC.api("/api/camera/source", { method: "POST", body: { source: $("#pull-source").value } });
        $("#pull-result").textContent = "Applied. MediaMTX reconnects the camera path.";
        await refresh();
      } catch (err) { $("#pull-result").textContent = err.message; }
    });
    $("#btn-test-pull").addEventListener("click", async () => {
      $("#pull-result").textContent = "Testing…";
      try {
        const result = await CC.api("/api/camera/test", { method: "POST", body: { source: $("#pull-source").value } });
        $("#pull-result").textContent = result.ok
          ? "Reachable: " + result.streams.map((s) => `${s.codec_name} ${s.width || ""}x${s.height || ""}`).join(", ")
          : "Failed: " + result.error;
      } catch (err) { $("#pull-result").textContent = err.message; }
    });

    $("#btn-diagnostics").addEventListener("click", async () => {
      const box = $("#diagnostics");
      box.innerHTML = '<p class="hint">Running…</p>';
      try {
        const d = await CC.api("/api/diagnostics");
        box.innerHTML = d.checks.map((c) =>
          `<div class="check ${c.ok ? "ok" : "bad"}"><span class="mark">${c.ok ? "✓" : "!"}</span><span><strong>${CC.escape(c.name)}</strong><br><span class="hint">${CC.escape(c.detail)}${c.hint ? " · " + CC.escape(c.hint) : ""}</span></span></div>`
        ).join("");
      } catch (err) { box.innerHTML = `<div class="alert bad">${CC.escape(err.message)}</div>`; }
    });
  }

  bind();
  setButtonState();
  refresh().then(schedule);
})();
