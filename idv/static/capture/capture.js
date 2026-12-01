/* IDV capture app. Vanilla ES2020, classic script, no dependencies. */
(() => {
  "use strict";

  // ---- Constants and state ----
  const API = "/capture/v1";
  const STEPS = ["front", "back", "selfie", "selfie_turn"];
  const PROGRESS = { front: 1, back: 2, selfie: 3, selfie_turn: 3, review: 4 };
  const CARD_RATIO = 85.6 / 54;
  const OVAL_RATIO = 0.78; // width / height
  const CROP_MARGIN = 0.12;
  const MAX_EDGE = 3000;
  const JPEG_QUALITY = 0.92;
  const POLL_MS = 1500;
  const POLL_GIVE_UP_MS = 90000;
  const AUTO_CAPTURE_MS = 2500;
  const ANALYZE_MS = 300;

  const COPY = {
    front: { title: "Front of your ID", text: "Place the front of your ID inside the frame." },
    back: { title: "Back of your ID", text: "Fit the whole back in the frame. The barcode must be sharp." },
    selfie: { title: "Selfie", text: "Look straight at the camera and fit your face in the oval." },
    selfie_turn: { title: "Turn your head", text: "" }, // filled from liveness_challenge
  };
  const REVIEW_LABELS = { front: "Front of ID", back: "Back of ID", selfie: "Selfie" };

  const state = {
    token: new URLSearchParams(location.search).get("token") || "",
    session: null, screen: null, kind: null, busy: false, retry: null,
    // camera
    stream: null, facing: null, deviceId: null, devices: [], mirrored: false, camSeq: 0,
    mode: "camera", // "camera" | "upload"
    cameraBlocked: null, // error name that forced the upload fallback
    guide: { x: 0, y: 0, w: 0, h: 0 },
    pending: null, // { blob, url, source } awaiting "Use photo"
    shots: {}, // kind -> { url, mirrored } of accepted images, for the review screen
    timers: { analyze: 0, barcode: 0, countdown: 0, poll: 0, redirect: 0 },
    goodFrames: 0, barcodeSeenAt: 0,
    barcodeDetector: undefined, // undefined = not probed yet, null = unsupported
    terminal: false, readyPosted: false, completedPosted: false,
  };

  const $ = (sel) => document.querySelector(sel);
  const isTop = () => { try { return window.top === window.self; } catch { return false; } };
  const isSelfie = (kind) => kind === "selfie" || kind === "selfie_turn";
  const stepInfo = (kind) => (state.session && state.session.steps && state.session.steps[kind]) || {};

  // ---- Parent window events ----
  function post(type, extra) {
    if (window.parent === window) return;
    const msg = Object.assign(
      { source: "idv", type, sessionId: state.session ? state.session.id : null },
      extra || {}
    );
    // The parent origin is unknown to us; messages carry no personal data.
    try { window.parent.postMessage(msg, "*"); } catch { /* ignore */ }
  }

  // ---- API ----
  class ApiError extends Error {
    constructor(status, code, message) {
      super(message);
      Object.assign(this, { status, code, expired: false });
    }
  }

  async function api(method, path, body, opts = {}) {
    const headers = { Authorization: `Bearer ${state.token}` };
    let payload;
    if (body instanceof FormData) payload = body;
    else if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(API + path, { method, headers, body: payload, cache: "no-store", credentials: "omit" });
    } catch {
      throw new ApiError(0, "network_error", "We couldn't reach the server. Check your connection and try again.");
    }
    let data = null;
    try { data = await res.json(); } catch { /* empty or non-JSON body */ }
    if (res.ok) return data || {};
    const err = (data && data.error) || {};
    const e = new ApiError(res.status, err.code || `http_${res.status}`,
      err.message || (res.status >= 500 ? "Something went wrong on our side. Please try again." : "Something went wrong."));
    if (res.status === 401 || res.status === 410 || /expired/.test(e.code)) {
      e.expired = true;
      if (!opts.quiet) showExpired();
    }
    throw e;
  }

  const isTransient = (e) => e.status === 0 || e.status === 429 || e.status >= 500;

  // ---- Shared UI helpers ----
  function show(name) {
    if (name !== "capture") leaveCapture();
    hideAlert();
    document.querySelectorAll("[data-screen]").forEach((el) => { el.hidden = el.dataset.screen !== name; });
    state.screen = name;
    const heading = document.querySelector(`[data-screen="${name}"] [tabindex="-1"]`);
    if (heading) heading.focus({ preventScroll: true });
  }

  function setProgress(step) {
    const n = PROGRESS[step] || 0;
    $("#progress").hidden = n === 0;
    $("#progress-label").textContent = `Step ${n} of 4`;
    document.querySelectorAll(".progress-bars li").forEach((li, i) => li.classList.toggle("on", i < n));
  }

  function showAlert(message, retry) {
    state.retry = retry || null;
    $("#alert-text").textContent = message;
    $("#alert-retry").hidden = !retry;
    $("#alert").hidden = false;
  }

  function hideAlert() { $("#alert").hidden = true; state.retry = null; }

  function setBusy(btn, busy) {
    state.busy = busy;
    btn.disabled = busy;
    btn.classList.toggle("busy", busy);
    btn.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function showMessage(title, text, action) {
    setProgress(null);
    $("#message-title").textContent = title;
    $("#message-text").textContent = text;
    const btn = $("#message-action");
    btn.hidden = !action;
    if (action) {
      btn.textContent = action.label;
      btn.onclick = action.run;
    }
    show("message");
  }

  function showExpired() {
    if (state.terminal) return;
    state.terminal = true;
    clearTimer("poll");
    const message = "This verification link has expired";
    showMessage(message, "Ask for a new link to continue.", null);
    post("idv.error", { code: "expired", message });
  }

  function clearTimer(name) {
    clearTimeout(state.timers[name]); // clearTimeout and clearInterval share ids
    state.timers[name] = 0;
  }

  // ---- Boot and routing ----
  async function boot() {
    if (!state.token) {
      const message = "This verification link is incomplete";
      showMessage(message, "Open the full link you were given and try again.", null);
      post("idv.error", { code: "missing_token", message });
      return;
    }
    show("loading");
    try {
      state.session = await api("GET", "/session");
    } catch (e) {
      if (e.expired) return;
      showMessage("We couldn't load your verification", e.message, { label: "Try again", run: boot });
      post("idv.error", { code: e.code, message: e.message });
      return;
    }
    if (!state.readyPosted) {
      state.readyPosted = true;
      post("idv.ready");
    }
    route();
  }

  function route() {
    const s = state.session;
    if (s.status === "expired") return showExpired();
    if (s.status === "completed") return showDone(s.redirect_url, "completed");
    if (s.status === "processing") return startProcessing();
    showWelcome();
  }

  const nextStep = () => STEPS.find((k) => !stepInfo(k).captured) || "review";
  const goStep = (step) => (step === "review" ? showReview() : enterCapture(step));

  // ---- Screen: welcome and consent ----
  function consentNeeded() {
    const c = state.session.consent || {};
    return !!c.required && !c.accepted;
  }

  function showWelcome() {
    const c = state.session.consent || {};
    const needs = consentNeeded();
    $("#consent-block").hidden = !needs;
    $("#consent-text").textContent = c.text || "";
    $("#consent-check").checked = false;
    const btn = $("#welcome-continue");
    btn.disabled = needs;
    btn.textContent = STEPS.some((k) => stepInfo(k).captured) ? "Continue" : "Start";
    setProgress(null);
    show("welcome");
    post("idv.step", { step: "consent" });
  }

  async function onWelcomeContinue() {
    if (state.busy) return;
    const btn = $("#welcome-continue");
    if (consentNeeded()) {
      if (!$("#consent-check").checked) return;
      const c = state.session.consent;
      setBusy(btn, true);
      try {
        await api("POST", "/consent", { accepted: true, text_version: c.text_version });
        c.accepted = true;
      } catch (e) {
        setBusy(btn, false);
        btn.disabled = !$("#consent-check").checked;
        if (!e.expired) showAlert(e.message, isTransient(e) ? onWelcomeContinue : null);
        return;
      }
      setBusy(btn, false);
    }
    goStep(nextStep());
  }

  // ---- Screen: capture (front, back, selfie, selfie_turn) ----
  function enterCapture(kind) {
    stopLoops();
    clearPending();
    state.kind = kind;
    const copy = COPY[kind];
    let text = copy.text;
    if (kind === "selfie_turn") {
      const dir = state.session.liveness_challenge === "right" ? "RIGHT" : "LEFT";
      text = `Slowly turn your head to your ${dir}. Tap the button while turned, or wait for the countdown.`;
    }
    $("#cap-title").textContent = copy.title;
    $("#cap-instruction").textContent = text;
    $("#guide").className = isSelfie(kind) ? "guide oval" : "guide";
    $("#hint").textContent = "";
    ["#barcode-badge", "#turn-cue", "#countdown", "#notice"].forEach((sel) => { $(sel).hidden = true; });
    updateAttempts();
    setProgress(kind);
    show("capture");
    showLive();
    post("idv.step", { step: kind });
    layoutGuide();
    if (state.cameraBlocked) showFallback(state.cameraBlocked);
    else startCamera(facingFor(kind));
  }

  function leaveCapture() { stopLoops(); stopCamera(); }

  function updateAttempts() {
    const info = stepInfo(state.kind);
    const left = info.attempts_left;
    $("#attempts").textContent = info.attempts > 0 && typeof left === "number"
      ? `${left} ${left === 1 ? "attempt" : "attempts"} left` : "";
  }

  function showLive() {
    $("#still").hidden = true;
    $("#live-controls").hidden = state.mode !== "camera";
    $("#preview-controls").hidden = true;
    $("#fallback").hidden = state.mode === "camera";
    $("#shutter").disabled = false;
  }

  function showNotice(lines) {
    const box = $("#notice");
    box.textContent = "";
    lines.filter(Boolean).forEach((line) => {
      const p = document.createElement("p");
      p.textContent = line;
      box.appendChild(p);
    });
    box.hidden = false;
  }

  function hideNotice() { $("#notice").hidden = true; }

  // --- Camera ----------------------------------------------------------------
  const streamLive = () => !!state.stream && state.stream.getVideoTracks().some((t) => t.readyState === "live");
  const facingFor = (kind) => (isSelfie(kind) ? "user" : "environment");

  function stopCamera() {
    state.camSeq += 1; // invalidates any getUserMedia call still in flight
    if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
    state.stream = null;
    const video = $("#video");
    if (video) video.srcObject = null;
  }

  async function startCamera(facing, deviceId) {
    if (!deviceId && state.facing === facing && streamLive()) {
      state.mode = "camera";
      showLive();
      afterCameraReady();
      return;
    }
    stopCamera();
    const md = navigator.mediaDevices;
    if (!window.isSecureContext || !md || !md.getUserMedia) return showFallback("unsupported");
    const size = { width: { ideal: 1920 }, height: { ideal: 1080 } };
    const video = deviceId
      ? Object.assign({ deviceId: { exact: deviceId } }, size)
      : Object.assign({ facingMode: facing === "user" ? "user" : { ideal: "environment" } }, size);
    const seq = ++state.camSeq;
    let stream;
    try {
      stream = await md.getUserMedia({ video, audio: false });
    } catch (e) {
      if (seq !== state.camSeq) return;
      if (deviceId) return startCamera(facing); // chosen device vanished: use the default
      return showFallback(e && e.name ? e.name : "error");
    }
    if (seq !== state.camSeq || state.screen !== "capture" || document.hidden) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    state.stream = stream;
    state.facing = facing;
    const track = stream.getVideoTracks()[0];
    const settings = (track && track.getSettings) ? track.getSettings() : {};
    state.deviceId = settings.deviceId || deviceId || null;
    state.mirrored = settings.facingMode ? settings.facingMode === "user" : facing === "user";
    if (track) {
      track.addEventListener("ended", () => {
        if (state.stream === stream && state.screen === "capture" && !state.pending && !document.hidden) showFallback("ended");
      });
    }
    const el = $("#video");
    el.srcObject = stream;
    try { await el.play(); } catch { /* autoplay attr handles it; iOS may need muted, which we set */ }
    await waitForVideo(el);
    if (seq !== state.camSeq) return;
    state.mode = "camera";
    if (!state.pending) showLive();
    afterCameraReady();
    refreshDevices();
  }

  function waitForVideo(el) {
    if (el.videoWidth > 0) return Promise.resolve();
    return new Promise((resolve) => {
      const done = () => { el.removeEventListener("loadedmetadata", done); clearTimeout(t); resolve(); };
      const t = setTimeout(done, 4000);
      el.addEventListener("loadedmetadata", done);
    });
  }

  function afterCameraReady() {
    $("#viewport").classList.toggle("mirrored", state.mirrored);
    layoutGuide();
    if (!state.pending) startLoops();
  }

  async function refreshDevices() {
    const btn = $("#cam-switch");
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      state.devices = all.filter((d) => d.kind === "videoinput" && d.deviceId);
    } catch {
      state.devices = [];
    }
    btn.hidden = state.devices.length < 2;
  }

  function onSwitchCamera() {
    const list = state.devices || [];
    if (list.length < 2 || state.pending) return;
    const i = list.findIndex((d) => d.deviceId === state.deviceId);
    const next = list[(i + 1) % list.length];
    stopLoops();
    startCamera(state.facing || facingFor(state.kind), next.deviceId);
  }

  function showFallback(reason) {
    stopLoops();
    stopCamera();
    state.mode = "upload";
    state.cameraBlocked = reason;
    const msgs = {
      NotAllowedError: ["Camera access is blocked", "To use your camera, allow camera access for this site in your browser settings, then tap Try camera again. You can also take or choose a photo instead."],
      SecurityError: ["Camera access is blocked", "Your browser blocked the camera on this page. You can take or choose a photo instead."],
      NotFoundError: ["No camera found", "We couldn't find a camera on this device. You can choose a photo instead."],
      OverconstrainedError: ["No camera found", "We couldn't find a suitable camera. You can choose a photo instead."],
      NotReadableError: ["Camera is busy", "Another app may be using your camera. Close it and tap Try camera again, or take a photo instead."],
      ended: ["Camera stopped", "The camera was turned off. Tap Try camera again, or take a photo instead."],
      unsupported: ["Camera not available here", "This browser can't open the camera on this page. You can take or choose a photo instead."],
    };
    const [title, text] = msgs[reason] || ["Camera not available", "We couldn't start your camera. You can take or choose a photo instead."];
    $("#fallback-title").textContent = title;
    $("#fallback-text").textContent = text;
    $("#file-btn").textContent = isSelfie(state.kind) ? "Take a selfie" : "Take or choose a photo";
    $("#turn-cue").hidden = true;
    $("#countdown").hidden = true;
    $("#hint").textContent = "";
    $("#cam-switch").hidden = true;
    if (!state.pending) showLive();
  }

  function onCameraRetry() {
    state.cameraBlocked = null;
    state.mode = "camera";
    showLive();
    startCamera(facingFor(state.kind));
  }

  // --- Guide layout and geometry ----------------------------------------------
  function layoutGuide() {
    const vp = $("#viewport");
    const cw = vp.clientWidth, ch = vp.clientHeight;
    if (!cw || !ch) return;
    let w, h;
    if (isSelfie(state.kind)) {
      h = Math.min(ch * 0.74, (cw * 0.7) / OVAL_RATIO);
      w = h * OVAL_RATIO;
    } else {
      w = Math.min(cw * 0.9, ch * 0.72 * CARD_RATIO);
      h = w / CARD_RATIO;
    }
    const g = { x: (cw - w) / 2, y: (ch - h) / 2, w, h };
    state.guide = g;
    Object.assign($("#guide").style, { left: `${g.x}px`, top: `${g.y}px`, width: `${g.w}px`, height: `${g.h}px` });
  }

  // Maps the on-screen guide (plus a margin) into source video pixels,
  // accounting for object-fit: cover and the mirrored preview.
  function guideInVideo(margin) {
    const v = $("#video"), vp = $("#viewport"), g = state.guide;
    const vw = v.videoWidth, vh = v.videoHeight, cw = vp.clientWidth, ch = vp.clientHeight;
    if (!vw || !vh || !cw || !ch || !g.w) return { x: 0, y: 0, w: vw, h: vh };
    const s = Math.max(cw / vw, ch / vh); // object-fit: cover scale
    const ox = (cw - vw * s) / 2, oy = (ch - vh * s) / 2;
    const w = g.w / s, h = g.h / s, y = (g.y - oy) / s;
    let x = (g.x - ox) / s;
    if (state.mirrored) x = vw - x - w; // the preview is flipped, the frame is not
    const mx = w * margin, my = h * margin;
    const x0 = Math.max(0, x - mx), y0 = Math.max(0, y - my);
    const x1 = Math.min(vw, x + w + mx), y1 = Math.min(vh, y + h + my);
    return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
  }

  // --- Live loops: quality hints, barcode, countdown ----------------------------
  function startLoops() {
    stopLoops();
    if (state.mode !== "camera" || state.pending) return;
    state.goodFrames = 0;
    state.timers.analyze = setInterval(analyzeFrame, ANALYZE_MS);
    if (state.kind === "back") startBarcodeLoop();
    if (state.kind === "selfie_turn") startTurnCue();
  }

  function stopLoops() {
    ["analyze", "barcode", "countdown"].forEach(clearTimer);
    $("#countdown").hidden = true;
  }

  const analysis = { canvas: null, ctx: null };

  function analyzeFrame() {
    const v = $("#video");
    if (!v.videoWidth || state.pending || document.hidden) return;
    if (!analysis.canvas) {
      analysis.canvas = document.createElement("canvas");
      analysis.ctx = analysis.canvas.getContext("2d", { willReadFrequently: true });
    }
    const r = guideInVideo(0);
    if (r.w < 8 || r.h < 8) return;
    const W = 320;
    const H = Math.max(8, Math.round((W * r.h) / r.w));
    const c = analysis.canvas;
    if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
    let data;
    try {
      analysis.ctx.drawImage(v, r.x, r.y, r.w, r.h, 0, 0, W, H);
      data = analysis.ctx.getImageData(0, 0, W, H).data;
    } catch {
      return;
    }
    const n = W * H, gray = new Float32Array(n);
    let sum = 0, saturated = 0;
    for (let i = 0, p = 0; i < n; i += 1, p += 4) {
      const l = 0.299 * data[p] + 0.587 * data[p + 1] + 0.114 * data[p + 2];
      gray[i] = l;
      sum += l;
      if (l >= 250) saturated += 1;
    }
    const mean = sum / n;
    let lapSum = 0, lapSq = 0, count = 0; // variance of a 4-neighbour Laplacian
    for (let y = 1; y < H - 1; y += 1) {
      for (let x = 1; x < W - 1; x += 1) {
        const i = y * W + x;
        const lap = 4 * gray[i] - gray[i - 1] - gray[i + 1] - gray[i - W] - gray[i + W];
        lapSum += lap;
        lapSq += lap * lap;
        count += 1;
      }
    }
    const lapMean = lapSum / count;
    const sharpness = lapSq / count - lapMean * lapMean;
    const glare = saturated / n;
    setHint(qualityHint(mean, sharpness, glare));
  }

  function qualityHint(mean, sharpness, glare) {
    if (mean < 55) return { text: "Too dark. Find more light.", good: false };
    if (mean > 215) return { text: "Too bright", good: false };
    if (isSelfie(state.kind)) return { text: state.kind === "selfie" ? "Good light" : "", good: true };
    if (glare > 0.015) return { text: "Reduce glare", good: false };
    if (sharpness < 15) return { text: "Place your ID inside the frame", good: false };
    if (sharpness < 60) return { text: "Hold steady", good: false };
    return { text: "Looks good", good: true };
  }

  function setHint(h) {
    state.goodFrames = h.good ? state.goodFrames + 1 : 0;
    const good = state.goodFrames >= 2;
    $("#guide").classList.toggle("good", good);
    const text = h.good && !good ? "Hold steady" : h.text;
    const el = $("#hint");
    if (el.textContent !== text) el.textContent = text;
  }

  async function getBarcodeDetector() {
    if (state.barcodeDetector !== undefined) return state.barcodeDetector;
    state.barcodeDetector = null;
    try {
      if ("BarcodeDetector" in window) {
        const formats = await window.BarcodeDetector.getSupportedFormats();
        if (formats.includes("pdf417")) state.barcodeDetector = new window.BarcodeDetector({ formats: ["pdf417"] });
      }
    } catch { /* unsupported */ }
    return state.barcodeDetector;
  }

  async function startBarcodeLoop() {
    const detector = await getBarcodeDetector();
    if (!detector || state.kind !== "back" || state.screen !== "capture" || state.mode !== "camera" || state.pending || document.hidden) return;
    let running = false;
    clearTimer("barcode");
    state.timers.barcode = setInterval(async () => {
      const v = $("#video");
      if (running || !v.videoWidth || state.pending) return;
      running = true;
      try {
        const found = await detector.detect(v);
        if (found && found.length) state.barcodeSeenAt = Date.now();
      } catch { /* advisory only */ }
      running = false;
      $("#barcode-badge").hidden = Date.now() - state.barcodeSeenAt > 1500;
    }, 600);
  }

  function startTurnCue() {
    const dir = state.session.liveness_challenge === "right" ? "right" : "left";
    // "left" is the user's own left. In a mirrored preview that is screen left.
    const side = (dir === "left") === state.mirrored ? "left" : "right";
    const cue = $("#turn-cue");
    cue.classList.remove("left", "right");
    cue.classList.add(side);
    cue.hidden = false;
    const el = $("#countdown");
    // After a rejected attempt, allow a little extra time to read the message.
    const ends = Date.now() + AUTO_CAPTURE_MS + ($("#notice").hidden ? 0 : 2000);
    const tick = () => {
      const left = ends - Date.now();
      if (left <= 0) {
        clearTimer("countdown");
        el.hidden = true;
        onShutter();
        return;
      }
      el.textContent = String(Math.ceil(left / 1000));
    };
    el.hidden = false;
    tick();
    state.timers.countdown = setInterval(tick, 100);
  }

  // --- Taking and reviewing a photo ---------------------------------------------
  function canvasToBlob(canvas) {
    return new Promise((resolve, reject) => {
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("encode failed"))), "image/jpeg", JPEG_QUALITY);
    });
  }

  function drawScaled(src, sx, sy, sw, sh) {
    const scale = Math.min(1, MAX_EDGE / Math.max(sw, sh)); // never upscale
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(sw * scale));
    canvas.height = Math.max(1, Math.round(sh * scale));
    canvas.getContext("2d").drawImage(src, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
    return canvas;
  }

  async function onShutter() {
    const v = $("#video");
    if (state.busy || state.pending || state.mode !== "camera" || !v.videoWidth) return;
    clearTimer("countdown");
    $("#shutter").disabled = true;
    hideNotice();
    // The video element is mirrored with CSS only; drawImage reads the raw,
    // unmirrored frame, which is what we upload.
    const r = isSelfie(state.kind)
      ? { x: 0, y: 0, w: v.videoWidth, h: v.videoHeight }
      : guideInVideo(CROP_MARGIN);
    try {
      const blob = await canvasToBlob(drawScaled(v, r.x, r.y, r.w, r.h));
      setPending(blob, "camera");
    } catch {
      $("#shutter").disabled = false;
      showNotice(["We couldn't take that photo. Please try again."]);
    }
  }

  function onFileButton() {
    const input = $("#file-input");
    input.setAttribute("capture", isSelfie(state.kind) ? "user" : "environment");
    input.value = "";
    input.click();
  }

  async function onFileChosen() {
    const input = $("#file-input");
    const file = input.files && input.files[0];
    input.value = "";
    if (!file) return;
    hideNotice();
    try {
      const blob = await imageFileToJpeg(file);
      setPending(blob, "upload");
    } catch {
      showNotice(["We couldn't read that image. Try another photo."]);
    }
  }

  // Decodes with EXIF orientation applied, downscales, and re-encodes as JPEG.
  async function imageFileToJpeg(file) {
    let src = null, w = 0, h = 0, cleanup = () => {};
    if (window.createImageBitmap) {
      try {
        src = await createImageBitmap(file, { imageOrientation: "from-image" });
        w = src.width; h = src.height;
        cleanup = () => { if (src.close) src.close(); };
      } catch { src = null; }
    }
    if (!src) {
      const url = URL.createObjectURL(file);
      cleanup = () => URL.revokeObjectURL(url);
      src = await new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error("unreadable"));
        img.src = url; // modern browsers apply EXIF orientation to <img> by default
      }).catch((e) => { cleanup(); throw e; });
      w = src.naturalWidth; h = src.naturalHeight;
    }
    try {
      if (!w || !h) throw new Error("empty image");
      return await canvasToBlob(drawScaled(src, 0, 0, w, h));
    } finally {
      cleanup();
    }
  }

  function setPending(blob, source) {
    clearPending();
    stopLoops();
    state.pending = { blob, source, url: URL.createObjectURL(blob) };
    const still = $("#still");
    still.src = state.pending.url;
    still.alt = "Photo preview";
    still.classList.toggle("mirrored", source === "camera" && state.mirrored && isSelfie(state.kind));
    still.hidden = false;
    $("#fallback").hidden = true;
    $("#turn-cue").hidden = true;
    $("#hint").textContent = "";
    $("#barcode-badge").hidden = true;
    $("#live-controls").hidden = true;
    $("#preview-controls").hidden = false;
    $("#use-btn").textContent = "Use photo";
    $("#use-btn").focus({ preventScroll: true });
  }

  function clearPending() {
    if (state.pending) URL.revokeObjectURL(state.pending.url);
    state.pending = null;
    const still = $("#still");
    if (still) { still.hidden = true; still.removeAttribute("src"); }
  }

  function onRetake() {
    if (state.busy) return;
    clearPending();
    hideAlert();
    showLive();
    if (state.mode === "camera") {
      if (streamLive()) afterCameraReady();
      else startCamera(facingFor(state.kind));
    }
  }

  async function onUsePhoto() {
    const p = state.pending;
    const kind = state.kind;
    if (!p || state.busy) return;
    const btn = $("#use-btn");
    hideAlert();
    setBusy(btn, true);
    $("#retake-btn").disabled = true;
    const form = new FormData();
    form.append("file", p.blob, `${kind}.jpg`);
    form.append("source", p.source);
    let res;
    try {
      res = await api("POST", `/images/${kind}`, form);
    } catch (e) {
      setBusy(btn, false);
      $("#retake-btn").disabled = false;
      if (e.expired || state.kind !== kind) return;
      if (e.code === "consent_required") {
        if (!state.session.consent) state.session.consent = { required: true };
        state.session.consent.accepted = false;
        clearPending();
        return showWelcome();
      }
      if (isTransient(e)) {
        // Keep the photo; let the user resend it.
        btn.textContent = "Send again";
        return showAlert(e.message, onUsePhoto);
      }
      showNotice([e.message]);
      return onRetake();
    }
    setBusy(btn, false);
    $("#retake-btn").disabled = false;
    if (state.kind !== kind || state.pending !== p) return;
    const info = stepInfo(kind);
    if (typeof res.attempt === "number") info.attempts = res.attempt;
    if (typeof res.attempts_left === "number") info.attempts_left = res.attempts_left;
    const issues = Array.isArray(res.issues) ? res.issues : [];
    if (!res.accepted) {
      const left = info.attempts_left;
      const lines = issues.length ? issues.map((i) => i.message || i.code) : ["Please take the photo again."];
      if (typeof left === "number") lines.push(`${left} ${left === 1 ? "attempt" : "attempts"} left.`);
      updateAttempts();
      showNotice(lines); // before onRetake so the turn countdown allows reading time
      onRetake();
      return;
    }
    // Accepted (possibly with issues): keep the image for the review screen.
    info.captured = true;
    if (state.shots[kind]) URL.revokeObjectURL(state.shots[kind].url);
    state.shots[kind] = { url: p.url, mirrored: $("#still").classList.contains("mirrored") };
    state.pending = null; // URL now owned by state.shots
    $("#still").hidden = true;
    goStep(nextStep());
  }

  // ---- Screen: review and submit ----
  function showReview() {
    const list = $("#review-list");
    list.textContent = "";
    ["front", "back", "selfie"].forEach((kind) => {
      const li = document.createElement("li");
      const shot = state.shots[kind];
      let thumb;
      if (shot) {
        thumb = document.createElement("img");
        thumb.src = shot.url;
        thumb.alt = "";
        if (shot.mirrored) thumb.classList.add("mirrored");
      } else {
        thumb = document.createElement("span");
        thumb.appendChild(checkIcon());
      }
      thumb.className = `thumb ${thumb.className}`.trim();
      const label = document.createElement("span");
      label.className = "label";
      label.textContent = REVIEW_LABELS[kind];
      const sub = document.createElement("span");
      sub.className = "sub";
      sub.textContent = kind === "selfie" ? "Two photos uploaded" : "Uploaded";
      label.appendChild(sub);
      li.append(thumb, label);
      list.appendChild(li);
    });
    $("#submit-btn").disabled = false;
    setProgress("review");
    show("review");
    post("idv.step", { step: "review" });
  }

  function svgEl(tag, attrs) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs).forEach((k) => el.setAttribute(k, attrs[k]));
    return el;
  }

  function checkIcon() { // built with DOM calls, no innerHTML (Trusted Types safe)
    const svg = svgEl("svg", { viewBox: "0 0 24 24", width: "24", height: "24", "aria-hidden": "true", focusable: "false" });
    svg.appendChild(svgEl("path", { d: "M5 12.5l4.5 4.5L19 7.5", fill: "none", stroke: "currentColor", "stroke-width": "2.4", "stroke-linecap": "round", "stroke-linejoin": "round" }));
    return svg;
  }

  async function onSubmit() {
    if (state.busy) return;
    const btn = $("#submit-btn");
    hideAlert();
    setBusy(btn, true);
    try {
      await api("POST", "/submit", {});
    } catch (e) {
      setBusy(btn, false);
      if (e.expired) return;
      if (isTransient(e)) return showAlert(e.message, onSubmit);
      // Most likely a missing capture: refresh and resume where the server says.
      try {
        state.session = await api("GET", "/session");
      } catch (e2) {
        if (!e2.expired) showAlert(e.message, onSubmit);
        return;
      }
      if (state.session.status === "processing" || state.session.status === "completed") return route();
      const step = nextStep();
      if (step === "review") return showAlert(e.message, onSubmit);
      return goStep(step);
    }
    setBusy(btn, false);
    post("idv.submitted");
    startProcessing();
  }

  // ---- Screen: processing and done ----
  function startProcessing() {
    setProgress(null);
    show("processing");
    const started = Date.now();
    const tick = async () => {
      if (state.screen !== "processing") return;
      let st = null;
      try {
        st = await api("GET", "/status", undefined, { quiet: true });
      } catch (e) {
        if (e.expired) return showDone(null, "processing");
      }
      if (state.screen !== "processing") return;
      if (st && st.status === "completed") return showDone(st.redirect_url, "completed");
      if (Date.now() - started >= POLL_GIVE_UP_MS) {
        return showDone(state.session && state.session.redirect_url, "processing");
      }
      state.timers.poll = setTimeout(tick, POLL_MS);
    };
    clearTimer("poll");
    state.timers.poll = setTimeout(tick, POLL_MS);
  }

  function safeRedirect(url) {
    try {
      const u = new URL(url, location.href);
      return url && /^https?:$/.test(u.protocol) ? u.href : null;
    } catch { return null; }
  }

  function showDone(redirectUrl, status) {
    clearTimer("poll");
    setProgress(null);
    state.terminal = true;
    const target = isTop() ? safeRedirect(redirectUrl) : null;
    $("#done-text").textContent = target
      ? "Taking you back now."
      : isTop() ? "You can close this window now." : "There is nothing else you need to do here.";
    show("done");
    if (!state.completedPosted) {
      state.completedPosted = true;
      post("idv.completed", { status });
    }
    if (target) {
      clearTimer("redirect");
      state.timers.redirect = setTimeout(() => { location.assign(target); }, 2000);
    }
  }

  // ---- Close, lifecycle, wiring ----
  function onClose() {
    leaveCapture();
    clearTimer("poll");
    clearTimer("redirect");
    post("idv.closed");
    if (state.screen === "done" || state.screen === "message") return;
    // Resume re-reads the session so it continues from what the server has.
    showMessage("Verification paused", "You can come back to this link later to finish.", {
      label: "Resume",
      run: boot,
    });
  }

  function onVisibility() {
    if (document.hidden) return leaveCapture();
    if (state.screen === "capture" && state.mode === "camera" && !state.pending) {
      startCamera(facingFor(state.kind));
    }
  }

  function wire() {
    const clicks = {
      "#close-btn": onClose, "#welcome-continue": onWelcomeContinue, "#shutter": onShutter,
      "#retake-btn": onRetake, "#use-btn": onUsePhoto, "#cam-switch": onSwitchCamera,
      "#file-btn": onFileButton, "#camera-retry": onCameraRetry, "#submit-btn": onSubmit,
      "#alert-retry": () => { const fn = state.retry; hideAlert(); if (fn) fn(); },
    };
    Object.keys(clicks).forEach((sel) => $(sel).addEventListener("click", clicks[sel]));
    $("#file-input").addEventListener("change", onFileChosen);
    $("#consent-check").addEventListener("change", (e) => { $("#welcome-continue").disabled = !e.target.checked; });
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", leaveCapture);
    window.addEventListener("pageshow", (e) => { if (e.persisted) onVisibility(); });
    // Re-lay the guide whenever the viewport box changes (rotation, alert bar).
    const relayout = () => { if (state.screen === "capture") layoutGuide(); };
    if (window.ResizeObserver) new ResizeObserver(relayout).observe($("#viewport"));
    else window.addEventListener("resize", relayout);
  }

  const start = () => { wire(); boot(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
