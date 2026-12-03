/* Smart-TV viewer: WebRTC first, HLS fallback, automatic reconnect. */
(() => {
  const $ = CC.$;
  const params = new URLSearchParams(location.search);
  const forceMode = params.get("mode"); // auto | webrtc | hls
  const viewerId = (crypto.randomUUID && crypto.randomUUID()) || ("tv-" + Math.random().toString(36).slice(2, 10));

  const video = $("#tv-video");
  const overlay = $("#tv-overlay");
  const title = $("#tv-title");
  const message = $("#tv-message");
  const hint = $("#tv-hint");
  const badge = $("#tv-badge");
  const startButton = $("#tv-start");
  const pinForm = $("#pin-form");

  let player = null;
  let config = null;
  let sessionLive = false;
  let connecting = false;
  let started = false;
  let heartbeat = null;
  let configPoll = null;
  let retryTimer = null;
  let retries = 0;
  let last = { bytes: 0, ts: 0, stalls: 0 };

  function showOverlay(text, detail = "", showButton = false, showPin = false) {
    overlay.classList.remove("hidden");
    title.textContent = config && config.hostname ? config.hostname : "ClassroomCast";
    message.textContent = text;
    hint.textContent = detail;
    startButton.classList.toggle("hidden", !showButton);
    pinForm.classList.toggle("hidden", !showPin);
  }

  function hideOverlay() {
    overlay.classList.add("hidden");
  }

  function setBadge(text, cls = "") {
    badge.textContent = text;
    badge.className = "badge tv-badge " + cls;
  }

  async function fetchConfig() {
    const res = await fetch("/api/viewer/config", { cache: "no-store" });
    if (!res.ok) throw new Error("viewer config unavailable");
    return res.json();
  }

  async function startPlayback() {
    if (connecting || !config) return;
    connecting = true;
    retries = 0;
    clearTimeout(retryTimer);
    await connect();
    connecting = false;
  }

  async function connect() {
    if (!config || !config.authorized) return;
    if (!config.state || config.state !== "live") {
      sessionLive = false;
      if (player) player.stop();
      setBadge("waiting");
      showOverlay("Waiting for the class to start", "Keep this page open. Playback begins automatically.");
      return;
    }
    sessionLive = true;
    if (!config.live_ready) {
      try { config = await fetchConfig(); } catch { /* keep retrying below */ }
    }
    if (!config.live_ready) {
      showOverlay("Starting the stream…", "The teacher is live; video is warming up.");
      setBadge("starting");
      scheduleRetry(1200);
      return;
    }
    showOverlay("Connecting…", "WebRTC first, HLS fallback");
    setBadge("connecting");
    if (!player) player = new CC.Player(video, { mode: forceMode || "auto" });
    window.__ccPlayer = player; // exposed for the diagnostics page and tests
    try {
      const mode = await player.start(config);
      started = true;
      retries = 0;
      hideOverlay();
      setBadge(mode === "hls" ? "HLS" : "WebRTC", "ok");
      startHeartbeat();
      video.play().catch(() => {
        showOverlay("Press Start watching", "The browser blocked autoplay.", true);
      });
    } catch (err) {
      console.warn("playback failed", err);
      setBadge("retrying", "bad");
      if (err.transient && retries < 20) {
        showOverlay("Starting the stream…", "Waiting for the first frames.");
        scheduleRetry(1200);
        return;
      }
      if (err.transient) {
        // WebRTC keeps saying "not ready"; use HLS for this TV.
        player.options.mode = "hls";
        showOverlay("Switching to HLS…", "WebRTC was unavailable.");
        scheduleRetry(1200);
        return;
      }
      showOverlay("Reconnecting…", String(err.message || err), true);
      scheduleRetry();
    }
  }

  function scheduleRetry(fixedDelay = null) {
    clearTimeout(retryTimer);
    retries += 1;
    const delay = fixedDelay ?? Math.min(15000, 1000 * Math.pow(1.7, Math.min(retries, 5)));
    retryTimer = setTimeout(() => {
      if (document.hidden) return scheduleRetry(fixedDelay);
      connect();
    }, delay);
  }

  function startHeartbeat() {
    if (heartbeat) return;
    const send = async () => {
      if (!player || !player.live || !config || !config.authorized) return;
      try {
        const stats = await player.stats();
        const now = performance.now();
        let bitrate = stats.bitrateKbps ?? null;
        if (last.ts && stats.bytes >= last.bytes) {
          bitrate = ((stats.bytes - last.bytes) * 8) / (now - last.ts);
        }
        last = { bytes: stats.bytes || 0, ts: now, stalls: stats.stalls || 0 };
        await fetch("/api/viewer/heartbeat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            id: viewerId,
            mode: player.mode === "hls" ? "hls" : "webrtc",
            rtt_ms: stats.rtt ?? null,
            bitrate_kbps: bitrate === null ? null : Math.round(bitrate),
            loss_pct: stats.loss ?? null,
            jitter_ms: stats.jitter != null ? stats.jitter * 1000 : null,
            stalls: stats.stalls ?? 0,
            width: stats.width ?? null,
            height: stats.height ?? null,
            fps: stats.fps ?? null,
            latency_ms: stats.latency ?? null,
            muted: video.muted,
            user_agent: navigator.userAgent,
          }),
        });
      } catch { /* TV stays silent; reconnect logic handles failures */ }
    };
    send();
    heartbeat = setInterval(send, 4000);
  }

  async function refreshConfig() {
    try {
      const next = await fetchConfig();
      config = next;
      if (!next.authorized) {
        if (player) player.stop();
        showOverlay("This TV needs the classroom PIN", "Ask the teacher for the six-digit PIN.", false, true);
        setBadge("locked");
        return;
      }
      if (next.state === "live") {
        if (!sessionLive || !player || !player.live) {
          sessionLive = true;
          await connect();
        } else {
          hideOverlay();
        }
      } else if (sessionLive) {
        sessionLive = false;
        if (player) player.stop();
        if (heartbeat) { clearInterval(heartbeat); heartbeat = null; }
        setBadge("waiting");
        showOverlay("Waiting for the class to start", "Keep this page open. Playback begins automatically.");
      } else if (!started) {
        showOverlay("Waiting for the class to start", "Keep this page open. Playback begins automatically.");
      }
    } catch (err) {
      setBadge("offline", "bad");
      if (!started) showOverlay("Cannot reach the classroom laptop", "Check that the TV is on the same Wi-Fi/hotspot.", true);
    }
  }

  pinForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const pin = $("#pin-input").value.trim();
    try {
      const res = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin, scope: "viewer" }),
      });
      if (!res.ok) throw new Error("wrong PIN");
      location.reload();
    } catch {
      hint.textContent = "That PIN was not accepted.";
    }
  });

  startButton.addEventListener("click", () => {
    started = true;
    video.muted = true;
    startPlayback();
  });

  $("#tv-sound").addEventListener("click", () => {
    video.muted = !video.muted;
    if (!video.muted) video.play().catch(() => {});
    $("#tv-sound").textContent = video.muted ? "Sound on" : "Mute";
  });

  $("#tv-reload").addEventListener("click", () => {
    if (player) player.stop();
    started = true;
    connect();
  });

  $("#tv-full").addEventListener("click", () => {
    const stage = $("#stage");
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else if (stage.requestFullscreen) stage.requestFullscreen().catch(() => {});
  });

  video.addEventListener("click", () => {
    if (video.muted) {
      video.muted = false;
      $("#tv-sound").textContent = "Mute";
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && started && sessionLive && (!player || !player.live)) connect();
  });

  (async () => {
    config = await fetchConfig().catch(() => null);
    if (!config) {
      showOverlay("Cannot reach the classroom laptop", "Check that the TV is on the same Wi-Fi/hotspot.", true);
      setBadge("offline", "bad");
    } else if (!config.authorized) {
      showOverlay("This TV needs the classroom PIN", "Ask the teacher for the six-digit PIN.", false, true);
      setBadge("locked");
    } else if (config.state === "live") {
      started = true;
      await startPlayback();
    } else {
      showOverlay("Waiting for the class to start", "Keep this page open. Playback begins automatically.");
      setBadge("waiting");
    }
    configPoll = setInterval(refreshConfig, 6000);
  })();
})();
