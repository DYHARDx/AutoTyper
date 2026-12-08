(() => {
  const statusDot = document.getElementById("statusDot");
  const statusText = document.getElementById("statusText");
  const pingBadge = document.getElementById("pingBadge");
  const speedRange = document.getElementById("speedRange");
  const speedVal = document.getElementById("speedVal");
  const scrollRange = document.getElementById("scrollRange");
  const scrollVal = document.getElementById("scrollVal");
  const humanSpeedRange = document.getElementById("humanSpeedRange");
  const humanSpeedVal = document.getElementById("humanSpeedVal");
  const naturalScroll = document.getElementById("naturalScroll");
  const hapticToggle = document.getElementById("hapticToggle");
  const tokenInput = document.getElementById("tokenInput");
  const saveTokenBtn = document.getElementById("saveTokenBtn");
  const dragLockBtn = document.getElementById("dragLockBtn");
  const kbInput = document.getElementById("kbInput");
  const backspaceBtn = document.getElementById("backspaceBtn");
  const enterBtn = document.getElementById("enterBtn");
  const touchpad = document.getElementById("touchpad");
  const touchRipple = document.getElementById("touchRipple");
  const scrollStrip = document.getElementById("scrollStrip");
  const leftBtn = document.getElementById("leftBtn");
  const middleBtn = document.getElementById("middleBtn");
  const rightBtn = document.getElementById("rightBtn");

  // Token management
  const params = new URLSearchParams(window.location.search);
  let token = params.get("token") || localStorage.getItem("pc_remote_token") || "";
  if (params.get("token")) {
    localStorage.setItem("pc_remote_token", token);
  }
  tokenInput.value = token;

  // Settings persistence
  const savedSpeed = localStorage.getItem("pc_remote_speed");
  if (savedSpeed) speedRange.value = savedSpeed;
  speedVal.textContent = `${parseFloat(speedRange.value).toFixed(1)}x`;
  speedRange.addEventListener("input", () => {
    speedVal.textContent = `${parseFloat(speedRange.value).toFixed(1)}x`;
    localStorage.setItem("pc_remote_speed", speedRange.value);
  });

  const savedScroll = localStorage.getItem("pc_remote_scroll");
  if (savedScroll) scrollRange.value = savedScroll;
  scrollVal.textContent = `${parseFloat(scrollRange.value).toFixed(1)}x`;
  scrollRange.addEventListener("input", () => {
    scrollVal.textContent = `${parseFloat(scrollRange.value).toFixed(1)}x`;
    localStorage.setItem("pc_remote_scroll", scrollRange.value);
  });

  const savedHumanSpeed = localStorage.getItem("pc_remote_human_ms");
  if (savedHumanSpeed) humanSpeedRange.value = savedHumanSpeed;
  humanSpeedVal.textContent = `${humanSpeedRange.value} ms`;
  humanSpeedRange.addEventListener("input", () => {
    humanSpeedVal.textContent = `${humanSpeedRange.value} ms`;
    localStorage.setItem("pc_remote_human_ms", humanSpeedRange.value);
  });

  naturalScroll.checked = localStorage.getItem("pc_remote_natural") === "1";
  naturalScroll.addEventListener("change", () => {
    localStorage.setItem("pc_remote_natural", naturalScroll.checked ? "1" : "0");
  });

  hapticToggle.checked = localStorage.getItem("pc_remote_haptic") !== "0";
  hapticToggle.addEventListener("change", () => {
    localStorage.setItem("pc_remote_haptic", hapticToggle.checked ? "1" : "0");
  });

  function haptic(ms = 10) {
    if (hapticToggle.checked && navigator.vibrate) {
      navigator.vibrate(ms);
    }
  }

  // Register Service Worker
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // Mode Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      document.querySelectorAll(".tab-panel").forEach((panel) => {
        const active = panel.id === `panel-${target}`;
        panel.classList.toggle("active", active);
        panel.hidden = !active;
      });
      haptic(8);
    });
  });

  // WebSocket Connection + Latency Ping
  let ws = null;
  let reconnectTimer = null;
  let pingTimer = null;
  let dragLocked = false;
  const activeModifiers = new Set();

  function setStatus(state, text) {
    statusDot.className = "dot" + (state === "ok" ? " ok" : state === "err" ? " err" : "");
    statusText.textContent = text;
    if (state !== "ok") pingBadge.textContent = "";
  }

  function connect() {
    clearTimeout(reconnectTimer);
    clearInterval(pingTimer);
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      ws.close();
    }
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${location.host}/ws?token=${encodeURIComponent(token)}`;
    setStatus("wait", "Connecting...");

    ws = new WebSocket(wsUrl);
    ws.onopen = () => {
      setStatus("ok", "Connected");
      pingTimer = setInterval(() => {
        send({ type: "ping", ts: performance.now() });
      }, 4000);
      send({ type: "ping", ts: performance.now() });
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "pong" && typeof msg.ts === "number") {
          const rtt = Math.max(1, Math.round(performance.now() - msg.ts));
          pingBadge.textContent = `${rtt}ms`;
        }
      } catch {
        // Ignore malformed messages
      }
    };
    ws.onclose = (ev) => {
      clearInterval(pingTimer);
      if (ev.code === 1008) {
        setStatus("err", "Invalid token");
        return;
      }
      setStatus("err", "Reconnecting...");
      reconnectTimer = setTimeout(connect, 1800);
    };
    ws.onerror = () => setStatus("err", "Connection error");
  }

  function send(payload) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
    }
  }

  saveTokenBtn.addEventListener("click", () => {
    token = tokenInput.value.trim();
    localStorage.setItem("pc_remote_token", token);
    connect();
    haptic(12);
  });

  // 60fps batched move & scroll sender to eliminate WebSocket queue lag
  let pendingDx = 0;
  let pendingDy = 0;
  let pendingScrollX = 0;
  let pendingScrollY = 0;
  let rafScheduled = false;

  function flushMotion() {
    rafScheduled = false;
    if (pendingDx !== 0 || pendingDy !== 0) {
      send({ type: "move", dx: pendingDx, dy: pendingDy });
      pendingDx = 0;
      pendingDy = 0;
    }
    if (pendingScrollX !== 0 || pendingScrollY !== 0) {
      send({ type: "scroll", dx: pendingScrollX, dy: pendingScrollY });
      pendingScrollX = 0;
      pendingScrollY = 0;
    }
  }

  function queueMove(dx, dy) {
    pendingDx += dx;
    pendingDy += dy;
    if (!rafScheduled) {
      rafScheduled = true;
      requestAnimationFrame(flushMotion);
    }
  }

  function queueScroll(dx, dy) {
    const dir = naturalScroll.checked ? -1 : 1;
    const mult = parseFloat(scrollRange.value) || 1.0;
    pendingScrollX += dx * mult * dir;
    pendingScrollY += dy * mult * dir;
    if (!rafScheduled) {
      rafScheduled = true;
      requestAnimationFrame(flushMotion);
    }
  }

  // Drag lock & mouse buttons
  dragLockBtn.addEventListener("click", () => {
    dragLocked = !dragLocked;
    dragLockBtn.setAttribute("aria-pressed", String(dragLocked));
    send({ type: dragLocked ? "mouse_down" : "mouse_up", button: "left" });
    haptic(15);
  });

  leftBtn.addEventListener("click", () => {
    send({ type: "click", button: "left", count: 1 });
    haptic(10);
  });
  middleBtn.addEventListener("click", () => {
    send({ type: "click", button: "middle", count: 1 });
    haptic(10);
  });
  rightBtn.addEventListener("click", () => {
    send({ type: "click", button: "right", count: 1 });
    haptic(12);
  });

  // Modifiers & special keys
  document.querySelectorAll(".key-btn.mod").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mod = btn.dataset.mod;
      if (activeModifiers.has(mod)) {
        activeModifiers.delete(mod);
        btn.setAttribute("aria-pressed", "false");
      } else {
        activeModifiers.add(mod);
        btn.setAttribute("aria-pressed", "true");
      }
      haptic(8);
    });
  });

  function clearModifiers() {
    activeModifiers.clear();
    document.querySelectorAll(".key-btn.mod").forEach((b) => b.setAttribute("aria-pressed", "false"));
  }

  function sendKey(keyName, extraMods = []) {
    const mods = Array.from(new Set([...activeModifiers, ...extraMods]));
    send({ type: "key", key: keyName, modifiers: mods });
    if (activeModifiers.size > 0) clearModifiers();
    haptic(8);
  }

  document.querySelectorAll(".key-btn[data-key]").forEach((btn) => {
    btn.addEventListener("click", () => sendKey(btn.dataset.key));
  });

  document.querySelectorAll(".key-btn[data-combo]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const parts = btn.dataset.combo.split("+");
      const key = parts.pop();
      sendKey(key, parts);
    });
  });

  backspaceBtn.addEventListener("click", () => {
    if (stagedPaste) {
      kbInput.value = kbInput.value.slice(0, -1);
      lastValue = kbInput.value;
      if (!kbInput.value) clearStagedPaste();
      haptic(8);
      return;
    }
    sendKey("backspace");
  });

  enterBtn.addEventListener("click", () => {
    if (stagedPaste && kbInput.value) {
      sendStagedHumanText();
      return;
    }
    sendKey("enter");
  });

  // Mobile keyboard typing + Paste-then-Enter Human Typing
  let lastValue = "";
  let isComposing = false;
  let stagedPaste = false;

  function setStagedPaste() {
    stagedPaste = true;
    kbInput.classList.add("staged");
  }

  function clearStagedPaste() {
    stagedPaste = false;
    kbInput.classList.remove("staged");
  }

  function sendStagedHumanText() {
    const text = kbInput.value;
    if (!text) {
      clearStagedPaste();
      return;
    }
    const delayMs = parseInt(humanSpeedRange.value, 10) || 85;
    send({ type: "human_text", text, delay_ms: delayMs });
    kbInput.value = "";
    lastValue = "";
    clearStagedPaste();
    haptic(14);
  }

  function flushInputDelta(inputType) {
    const cur = kbInput.value;
    if (stagedPaste) {
      lastValue = cur;
      if (!cur) clearStagedPaste();
      return;
    }

    const added = cur.length > lastValue.length && cur.startsWith(lastValue)
      ? cur.slice(lastValue.length)
      : "";

    // If pasted (or multi-char burst > 3 chars), stage it so Enter types it like a human
    if (inputType === "insertFromPaste" || added.length > 3) {
      setStagedPaste();
      lastValue = cur;
      return;
    }

    if (added) {
      if (activeModifiers.size > 0 && added.length === 1) {
        sendKey(added);
      } else {
        send({ type: "text", text: added });
      }
    } else if (cur.length < lastValue.length && lastValue.startsWith(cur)) {
      const removed = lastValue.length - cur.length;
      for (let i = 0; i < removed; i++) sendKey("backspace");
    } else if (cur !== lastValue) {
      for (let i = 0; i < lastValue.length; i++) sendKey("backspace");
      if (cur) send({ type: "text", text: cur });
    }
    lastValue = cur;
    if (!stagedPaste && kbInput.value.length > 40) {
      kbInput.value = "";
      lastValue = "";
    }
  }

  kbInput.addEventListener("paste", () => {
    setStagedPaste();
  });
  kbInput.addEventListener("compositionstart", () => { isComposing = true; });
  kbInput.addEventListener("compositionend", (e) => {
    isComposing = false;
    flushInputDelta(e.inputType);
  });
  kbInput.addEventListener("input", (e) => {
    if (!isComposing) flushInputDelta(e.inputType);
  });

  kbInput.addEventListener("keydown", (e) => {
    if (e.key === "Backspace" && kbInput.value === "") {
      e.preventDefault();
      clearStagedPaste();
      sendKey("backspace");
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (stagedPaste) {
        sendStagedHumanText();
        return;
      }
      if (!isComposing) flushInputDelta();
      sendKey("enter");
      kbInput.value = "";
      lastValue = "";
    } else if (e.key === "Tab") {
      e.preventDefault();
      sendKey("tab");
    } else if (e.key === "Escape") {
      e.preventDefault();
      send({ type: "cancel_typing" });
      sendKey("esc");
    }
  });

  // Touchpad Ripple & Gesture Tracking
  function showRipple(clientX, clientY) {
    const rect = touchpad.getBoundingClientRect();
    touchRipple.style.left = `${clientX - rect.left}px`;
    touchRipple.style.top = `${clientY - rect.top}px`;
    touchRipple.classList.add("visible");
  }

  function hideRipple() {
    touchRipple.classList.remove("visible");
  }

  let touchStartTime = 0;
  let maxTouchCount = 0;
  let totalMoveDist = 0;
  let lastTouchX = 0;
  let lastTouchY = 0;
  let lastMidX = 0;
  let lastMidY = 0;
  let lastTapTime = 0;

  function midpoint(touches) {
    return {
      x: (touches[0].clientX + touches[1].clientX) / 2,
      y: (touches[0].clientY + touches[1].clientY) / 2,
    };
  }

  touchpad.addEventListener("touchstart", (e) => {
    e.preventDefault();
    touchpad.classList.add("active");
    const count = e.touches.length;
    if (count > maxTouchCount) maxTouchCount = count;

    if (count === 1 && maxTouchCount === 1) {
      touchStartTime = performance.now();
      totalMoveDist = 0;
      lastTouchX = e.touches[0].clientX;
      lastTouchY = e.touches[0].clientY;
      showRipple(lastTouchX, lastTouchY);
    } else if (count === 2) {
      const m = midpoint(e.touches);
      lastMidX = m.x;
      lastMidY = m.y;
      showRipple(m.x, m.y);
    }
  }, { passive: false });

  touchpad.addEventListener("touchmove", (e) => {
    e.preventDefault();
    const speed = parseFloat(speedRange.value) || 1.6;

    if (e.touches.length === 1 && maxTouchCount === 1) {
      const t = e.touches[0];
      const rawDx = t.clientX - lastTouchX;
      const rawDy = t.clientY - lastTouchY;
      lastTouchX = t.clientX;
      lastTouchY = t.clientY;
      showRipple(t.clientX, t.clientY);

      const dist = Math.hypot(rawDx, rawDy);
      totalMoveDist += dist;
      const accel = 1 + Math.min(dist * 0.04, 1.5);
      queueMove(rawDx * speed * accel, rawDy * speed * accel);
    } else if (e.touches.length === 2) {
      const m = midpoint(e.touches);
      const dx = m.x - lastMidX;
      const dy = m.y - lastMidY;
      lastMidX = m.x;
      lastMidY = m.y;
      showRipple(m.x, m.y);
      totalMoveDist += Math.hypot(dx, dy);
      queueScroll(dx * 0.08, dy * 0.12);
    }
  }, { passive: false });

  touchpad.addEventListener("touchend", (e) => {
    e.preventDefault();
    if (e.touches.length > 0) return;

    touchpad.classList.remove("active");
    hideRipple();
    const elapsed = performance.now() - touchStartTime;

    if (elapsed < 260 && totalMoveDist < 12) {
      if (maxTouchCount === 1) {
        const now = performance.now();
        if (now - lastTapTime < 280) {
          send({ type: "click", button: "left", count: 2 });
          haptic(14);
          lastTapTime = 0;
        } else {
          send({ type: "click", button: "left", count: 1 });
          haptic(10);
          lastTapTime = now;
        }
      } else if (maxTouchCount === 2) {
        send({ type: "click", button: "right", count: 1 });
        haptic(14);
      }
    }
    maxTouchCount = 0;
  }, { passive: false });

  touchpad.addEventListener("touchcancel", () => {
    touchpad.classList.remove("active");
    hideRipple();
    maxTouchCount = 0;
  });

  // Dedicated Right-Edge Scroll Strip
  let lastStripY = 0;
  scrollStrip.addEventListener("touchstart", (e) => {
    e.preventDefault();
    lastStripY = e.touches[0].clientY;
  }, { passive: false });

  scrollStrip.addEventListener("touchmove", (e) => {
    e.preventDefault();
    const y = e.touches[0].clientY;
    const dy = y - lastStripY;
    lastStripY = y;
    queueScroll(0, dy * 0.14);
  }, { passive: false });

  // Desktop mouse fallback for quick browser testing
  let mouseDown = false;
  let mouseMoved = 0;
  touchpad.addEventListener("mousedown", (e) => {
    if (e.target.closest(".pad-toolbar")) return;
    mouseDown = true;
    mouseMoved = 0;
    lastTouchX = e.clientX;
    lastTouchY = e.clientY;
    touchpad.classList.add("active");
    showRipple(e.clientX, e.clientY);
  });
  window.addEventListener("mousemove", (e) => {
    if (!mouseDown) return;
    const speed = parseFloat(speedRange.value) || 1.6;
    const dx = e.clientX - lastTouchX;
    const dy = e.clientY - lastTouchY;
    lastTouchX = e.clientX;
    lastTouchY = e.clientY;
    mouseMoved += Math.hypot(dx, dy);
    showRipple(e.clientX, e.clientY);
    queueMove(dx * speed, dy * speed);
  });
  window.addEventListener("mouseup", () => {
    if (!mouseDown) return;
    mouseDown = false;
    touchpad.classList.remove("active");
    hideRipple();
    if (mouseMoved < 5) {
      send({ type: "click", button: "left", count: 1 });
    }
  });

  connect();
})();
