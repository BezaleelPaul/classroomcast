/* Shared helpers. No external dependencies, no analytics. */
const CC = (() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function toast(message, kind = "") {
    let box = document.querySelector(".toast");
    if (!box) {
      box = document.createElement("div");
      box.className = "toast";
      document.body.appendChild(box);
    }
    const el = document.createElement("div");
    if (kind) el.className = kind;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => el.remove(), kind === "err" ? 7000 : 3500);
  }

  async function api(path, options = {}) {
    const opts = Object.assign({ headers: {} }, options);
    if (opts.body !== undefined && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, opts);
    let data = null;
    const text = await res.text();
    try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
    if (res.status === 401) {
      const here = location.pathname + location.search;
      if (!location.pathname.startsWith("/login")) {
        location.href = "/login?next=" + encodeURIComponent(here);
      }
      throw new Error("login required");
    }
    if (!res.ok) {
      const msg = (data && (data.error || data.detail)) || res.statusText;
      throw new Error(msg);
    }
    return data;
  }

  function seconds(value) {
    if (value === null || value === undefined || Number.isNaN(value)) return "—";
    const s = Math.max(0, Math.round(value));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    if (h) return `${h}h ${m}m`;
    if (m) return `${m}m ${sec}s`;
    return `${sec}s`;
  }

  function bytes(value) {
    if (!value && value !== 0) return "—";
    let n = Number(value);
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (Math.abs(n) >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(1)} ${units[i]}`;
  }

  function kbps(value) {
    if (!value && value !== 0) return "—";
    return value >= 1000 ? `${(value / 1000).toFixed(2)} Mbps` : `${Math.round(value)} kbps`;
  }

  function modeName(mode) {
    return mode === "hls" ? "HLS" : mode === "native" ? "native HLS" : "WebRTC";
  }

  function escape(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  async function copy(value, label = "Copied") {
    try {
      await navigator.clipboard.writeText(value);
      toast(label);
    } catch {
      const input = document.createElement("textarea");
      input.value = value;
      document.body.appendChild(input);
      input.select();
      document.execCommand("copy");
      input.remove();
      toast(label);
    }
  }

  function waitForIce(pc, timeout = 2500) {
    return new Promise((resolve) => {
      if (pc.iceGatheringState === "complete") return resolve();
      const timer = setTimeout(resolve, timeout);
      pc.addEventListener("icegatheringstatechange", () => {
        if (pc.iceGatheringState === "complete") {
          clearTimeout(timer);
          resolve();
        }
      });
    });
  }

  function preferCodecs(pc) {
    const preference = [["video", "video/h264"], ["audio", "audio/opus"]];
    for (const [kind, mime] of preference) {
      try {
        const caps = RTCRtpSender.getCapabilities(kind);
        if (!caps) continue;
        const chosen = caps.codecs.filter((c) => c.mimeType.toLowerCase() === mime);
        const rest = caps.codecs.filter((c) => c.mimeType.toLowerCase() !== mime);
        if (!chosen.length) continue;
        for (const t of pc.getTransceivers()) {
          const isVideo = t.sender && t.sender.track && t.sender.track.kind === "video";
          const isAudio = t.sender && t.sender.track && t.sender.track.kind === "audio";
          if ((kind === "video" && isVideo) || (kind === "audio" && isAudio)) {
            t.setCodecPreferences([...chosen, ...rest]);
          }
        }
      } catch { /* older browsers: keep defaults */ }
    }
  }

  /* Playback helper used by the TV viewer and the dashboard preview. */
  class Player {
    constructor(video, options = {}) {
      this.video = video;
      this.options = options;
      this.pc = null;
      this.hls = null;
      this.mode = null;
      this.live = false;
      this._sessionUrl = null;
      this._stopped = false;
    }

    async start(config) {
      this.stop();
      this._stopped = false;
      this.live = false;
      const mode = this.options.mode || "auto";
      if (mode !== "hls") {
        try {
          await this._startWebRTC(config.whep || "/whep");
          await this._waitForFrame(4500);
          this.mode = "webrtc";
          this.live = true;
          return "webrtc";
        } catch (err) {
          if (this.pc) { try { this.pc.close(); } catch {} this.pc = null; }
          if (mode === "webrtc") throw err;
          if (err.transient && !this.options.forceHls) throw err;
          console.warn("WebRTC failed, falling back to HLS:", err);
        }
      }
      await this._startHls(config.hls);
      this.mode = "hls";
      this.live = true;
      return "hls";
    }

    async _startWebRTC(endpoint) {
      const pc = new RTCPeerConnection({ iceServers: [] });
      this.pc = pc;
      pc.addTransceiver("video", { direction: "recvonly" });
      pc.addTransceiver("audio", { direction: "recvonly" });
      pc.ontrack = (event) => {
        const stream = event.streams[0] || new MediaStream([event.track]);
        this.video.srcObject = stream;
        this.video.play().catch(() => {});
      };
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      await CC.waitForIce(pc);
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/sdp" },
        body: pc.localDescription.sdp,
      });
      if (!res.ok) {
        const err = new Error(`WHEP ${res.status}: ${await res.text()}`);
        /* 404/503 means the program path is not online yet, not that this
           browser cannot do WebRTC. Callers retry instead of falling back. */
        err.transient = res.status === 404 || res.status === 503;
        throw err;
      }
      const location = res.headers.get("Location");
      if (location) this._sessionUrl = location;
      const answer = await res.text();
      await pc.setRemoteDescription({ type: "answer", sdp: answer });
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("WebRTC timeout")), 8000);
        const check = () => {
          if (pc.connectionState === "connected") {
            clearTimeout(timer);
            resolve();
          } else if (["failed", "closed", "disconnected"].includes(pc.connectionState)) {
            clearTimeout(timer);
            reject(new Error("WebRTC " + pc.connectionState));
          }
        };
        pc.addEventListener("connectionstatechange", check);
        check();
      });
    }

    /* A connected peer that never delivers video is useless on a TV. Wait for
       the first decoded frame so we can fall back to HLS instead of showing a
       black screen forever. */
    _waitForFrame(timeout) {
      return new Promise((resolve, reject) => {
        if (this.video.videoWidth > 0) return resolve();
        const started = performance.now();
        const timer = setInterval(() => {
          if (this.video.videoWidth > 0) {
            clearInterval(timer);
            resolve();
          } else if (performance.now() - started > timeout) {
            clearInterval(timer);
            reject(new Error("WebRTC connected but no video arrived"));
          }
        }, 250);
      });
    }

    async _startHls(url) {
      if (!url) throw new Error("no HLS URL");
      this.video.srcObject = null;
      /* Chrome/Firefox report a non-empty canPlayType for HLS but cannot demux
         MPEG-TS natively, so prefer hls.js whenever Media Source is available. */
      const useMse = window.Hls && window.Hls.isSupported();
      if (!useMse && this.video.canPlayType("application/vnd.apple.mpegurl")) {
        this.video.src = url;
        await this.video.play();
        return;
      }
      if (!useMse) {
        throw new Error("this browser supports neither WebRTC nor HLS playback");
      }
      const hls = new window.Hls({
        lowLatencyMode: false,
        liveSyncDurationCount: 2,
        maxBufferLength: 20,
        manifestLoadingTimeOut: 8000,
        manifestLoadingMaxRetry: 12,
        manifestLoadingRetryDelay: 600,
        levelLoadingMaxRetry: 12,
        fragLoadingMaxRetry: 8,
      });
      this.hls = hls;
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("HLS timeout")), 25000);
        hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
          clearTimeout(timer);
          this.video.play().then(resolve).catch(resolve);
        });
        hls.on(window.Hls.Events.ERROR, (_event, data) => {
          /* Keep retrying manifests while the bridge is starting. Only a
             decode error (not a 404 while the stream warms up) is fatal. */
          if (data && data.fatal && data.type !== window.Hls.ErrorTypes.NETWORK_ERROR) {
            clearTimeout(timer);
            reject(new Error("HLS error: " + (data.details || data.type)));
          }
        });
        hls.loadSource(url);
        hls.attachMedia(this.video);
      });
    }

    stop() {
      this._stopped = true;
      if (this.hls) { try { this.hls.destroy(); } catch {} this.hls = null; }
      if (this.pc) {
        try { this.pc.close(); } catch {}
        this.pc = null;
      }
      if (this._sessionUrl) {
        fetch(this._sessionUrl, { method: "DELETE" }).catch(() => {});
        this._sessionUrl = null;
      }
      this.video.srcObject = null;
      this.video.removeAttribute("src");
      this.live = false;
    }

    async stats() {
      const out = {};
      if (this.pc) {
        const stats = await this.pc.getStats();
        stats.forEach((r) => {
          if (r.type === "inbound-rtp" && r.kind === "video") {
            out.frames = r.framesDecoded;
            out.width = r.frameWidth;
            out.height = r.frameHeight;
            out.bytes = r.bytesReceived;
            out.lost = r.packetsLost;
            out.received = r.packetsReceived;
            out.jitter = r.jitter;
            out.fps = r.framesPerSecond;
          }
          if (r.type === "candidate-pair" && (r.selected || r.nominated || r.state === "succeeded")) {
            if (r.currentRoundTripTime != null) out.rtt = r.currentRoundTripTime * 1000;
          }
        });
      }
      out.mode = this.mode;
      out.currentTime = this.video.currentTime;
      if (this.hls) {
        out.latency = (this.hls.latency || 0) * 1000;
        if (this.hls.bandwidthEstimate) out.bitrateKbps = this.hls.bandwidthEstimate / 1000;
      }
      /* framesPerSecond is missing in some Chrome versions and in HLS mode,
         so also measure decoded frames over wall-clock time. */
      try {
        const quality = this.video.getVideoPlaybackQuality ? this.video.getVideoPlaybackQuality() : null;
        const frames = quality ? quality.totalVideoFrames : out.frames;
        const now = performance.now();
        if (frames !== undefined && this._lastFramesAt) {
          const delta = frames - (this._lastFrames || 0);
          const seconds = (now - this._lastFramesAt) / 1000;
          if (seconds > 0.2 && delta >= 0) out.fps = delta / seconds;
        }
        this._lastFrames = frames || 0;
        this._lastFramesAt = now;
      } catch { /* not fatal */ }
      if (out.lost !== undefined && out.received !== undefined) {
        out.loss = (out.lost / Math.max(1, out.lost + out.received)) * 100;
      }
      return out;
    }
  }

  return { $, $$, toast, api, seconds, bytes, kbps, modeName, escape, copy, waitForIce, preferCodecs, Player };
})();
