const DEFAULT_STATE = {
  captionPayload: JSON.stringify({
    words: [
      { text: "Build", startMs: 0, endMs: 380 },
      { text: "this", startMs: 380, endMs: 760 },
      { text: "faster", startMs: 760, endMs: 1350 },
    ],
    style: {
      preset: "hormozi_pop",
      uppercase: true,
      popScale: 1.12,
      popDurationMs: 90,
    },
  }),
  fontSize: 76,
  baseColor: "#ffffff",
  highlightColor: "#ffe600",
  strokeColor: "#000000",
  strokeWidth: 5,
  boxEnabled: false,
  boxColor: "#111827",
  yPercent: 76,
  popIntensity: 1.12,
  uppercase: true,
};

function clamp(v, min, max) {
  return Math.max(min, Math.min(v, max));
}

function popScale(progress, peakScale = 1.12) {
  const t = clamp(progress, 0, 1);
  if (t < 0.58) {
    const p = t / 0.58;
    const eased = 1 - Math.pow(1 - p, 2);
    return 0.78 + (peakScale - 0.78) * eased;
  }
  const p = (t - 0.58) / 0.42;
  return peakScale - (peakScale - 1.0) * p;
}

function hexToRgba(hex, alpha) {
  const clean = String(hex || "#111827").replace("#", "");
  if (clean.length !== 6) return `rgba(17, 24, 39, ${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

class SilenceCutPopUp extends HTMLElement {
  constructor() {
    super();
    this._state = { ...DEFAULT_STATE };
    this._initialData = {};
    this._schedule = [];
    this._currentStep = 1;
    this._lastMs = 0;
    this._parsedWords = [];
    this._payloadStyle = {};

    const root = this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = `
      :host {
        position: absolute;
        inset: 0;
        display: block;
        pointer-events: none;
        font-family: "Montserrat", "Arial Black", "Helvetica Neue", -apple-system, sans-serif;
      }
      .scene {
        position: absolute;
        left: 6%;
        right: 6%;
        transform: translateY(-50%);
        display: flex;
        justify-content: center;
      }
      .pill {
        display: inline-flex;
        flex-wrap: wrap;
        justify-content: center;
        align-items: baseline;
        gap: 0.28em;
        text-align: center;
        border-radius: 0.34em;
      }
      .word {
        display: inline-block;
        font-weight: 900;
        line-height: 1.14;
        letter-spacing: -0.01em;
        paint-order: stroke fill;
        transform-origin: center center;
        will-change: transform;
      }
    `;

    const scene = document.createElement("div");
    scene.className = "scene";
    const pill = document.createElement("div");
    pill.className = "pill";
    scene.appendChild(pill);
    root.append(style, scene);
    this._scene = scene;
    this._pill = pill;
  }

  async load(params) {
    this._initialData = params?.data || {};
    this._state = { ...DEFAULT_STATE, ...this._initialData };
    this._schedule = [];
    this._currentStep = 1;
    this._applyState();
    this._setFrame(0);
    return { statusCode: 200 };
  }

  async dispose() {
    this._scene.remove();
    return { statusCode: 200 };
  }

  async playAction() {
    this._currentStep = 1;
    this._setFrame(120);
    return { statusCode: 200, currentStep: 1 };
  }

  async stopAction() {
    this._currentStep = 0;
    this._setFrame(-1);
    return { statusCode: 200 };
  }

  async updateAction(params) {
    this._state = { ...this._state, ...(params?.data || {}) };
    const hasUpdateInSchedule = this._schedule.some(
      (e) => e.action?.type === "updateAction"
    );
    if (!hasUpdateInSchedule) {
      this._initialData = { ...this._initialData, ...(params?.data || {}) };
    }
    this._applyState();
    return { statusCode: 200 };
  }

  async customAction() {
    return { statusCode: 200 };
  }

  async setActionsSchedule(payload) {
    this._schedule = (payload?.schedule || payload?.actions || [])
      .slice()
      .sort((a, b) => a.timestamp - b.timestamp);
    return { statusCode: 200 };
  }

  async goToTime(payload) {
    const timestamp = payload?.timestamp ?? 0;
    this._state = { ...DEFAULT_STATE, ...this._initialData };
    this._currentStep = 1;
    this._applyState();

    let lastPlayTs = 0;
    let lastStopTs = null;

    for (const event of this._schedule) {
      if (event.timestamp > timestamp) break;
      const { type, params } = event.action || {};
      if (type === "updateAction") {
        this._state = { ...this._state, ...(params?.data || {}) };
        this._applyState();
      } else if (type === "playAction") {
        lastPlayTs = event.timestamp;
        lastStopTs = null;
        this._currentStep = 1;
      } else if (type === "stopAction") {
        lastStopTs = event.timestamp;
        this._currentStep = 0;
      }
    }

    if (lastStopTs !== null && timestamp >= lastStopTs) {
      this._setFrame(-Math.max(1, timestamp - lastStopTs));
    } else {
      this._setFrame(Math.max(0, timestamp - lastPlayTs));
    }
    return { statusCode: 200 };
  }

  _applyState() {
    const s = this._state;
    const fontSize = clamp(Number(s.fontSize) || 76, 24, 160);
    const strokeWidth = clamp(Number(s.strokeWidth ?? 5), 0, 16);
    const strokeColor = s.strokeColor || "#000000";

    this._scene.style.top = `${clamp(Number(s.yPercent) || 76, 10, 90)}%`;
    this._scene.style.fontSize = `${fontSize}px`;

    let words = [];
    let payloadStyle = {};
    try {
      const parsed = JSON.parse(s.captionPayload || "{}");
      if (Array.isArray(parsed.words)) words = parsed.words;
      if (parsed.style && typeof parsed.style === "object") {
        payloadStyle = parsed.style;
      }
    } catch (_) {
      words = [{ text: String(s.captionPayload || ""), startMs: 0, endMs: 2000 }];
    }
    this._parsedWords = words;
    this._payloadStyle = payloadStyle;

    const preset = payloadStyle.preset || "hormozi_pop";
    const useBox = Boolean(s.boxEnabled) || preset === "clean_box";
    if (useBox) {
      this._pill.style.background = hexToRgba(s.boxColor || "#111827", 0.86);
      this._pill.style.padding = "0.20em 0.48em";
      this._pill.style.boxShadow = "0 12px 32px rgba(0, 0, 0, 0.50)";
    } else {
      this._pill.style.background = "transparent";
      this._pill.style.padding = "0";
      this._pill.style.boxShadow = "none";
    }

    const useUpper = s.uppercase !== undefined ? Boolean(s.uppercase) : Boolean(payloadStyle.uppercase ?? true);
    const isMinimalGlow = preset === "minimal_glow";
    const isCenterPunch = preset === "center_punch";

    this._pill.textContent = "";
    this._wordEls = words.map((w) => {
      const span = document.createElement("span");
      span.className = "word";
      const label = String(w.text || "");
      span.textContent = useUpper ? label.toUpperCase() : label;
      span.style.color = s.baseColor || "#ffffff";
      span.style.letterSpacing = isCenterPunch ? "-0.025em" : "-0.01em";
      span.style.webkitTextStroke = strokeWidth > 0 ? `${strokeWidth}px ${strokeColor}` : "0px transparent";
      if (isMinimalGlow) {
        span.style.textShadow = `0 0 22px ${hexToRgba(s.highlightColor || "#ffe600", 0.55)}, 0 4px 12px rgba(0,0,0,0.8)`;
      } else if (isCenterPunch) {
        span.style.textShadow = `0 10px 28px rgba(0, 0, 0, 0.92), 0 0 26px ${hexToRgba(s.highlightColor || "#ffe600", 0.35)}`;
      } else {
        span.style.textShadow = "0 6px 14px rgba(0, 0, 0, 0.78)";
      }
      this._pill.appendChild(span);
      return span;
    });
  }

  _setFrame(ms) {
    if (this._currentStep === 0 || ms < 0) {
      this._scene.style.opacity = "0";
      return;
    }

    const s = this._state;
    const preset = this._payloadStyle.preset || "hormozi_pop";
    const isWordReveal = preset === "word_reveal";
    const isCenterPunch = preset === "center_punch";
    const basePopDur = isCenterPunch
      ? 125
      : Number(this._payloadStyle.popDurationMs) || 95;
    const peak = clamp(Number(s.popIntensity || this._payloadStyle.popScale || 1.12), 1.0, 1.35);

    this._scene.style.opacity = "1";
    if (isWordReveal) {
      // In Word Reveal mode, each word animates individually onto screen
      this._pill.style.transform = "translateY(0px) scale(1.000)";
    } else if (isCenterPunch) {
      const t = clamp(ms / basePopDur, 0, 1);
      const punchPeak = clamp(peak * 1.10, 1.12, 1.42);
      const punchScale = ms < basePopDur ? popScale(t, punchPeak) : 1.0;
      const punchY = ms < basePopDur ? (1 - t) * 18 : 0;
      this._pill.style.transform = `translateY(${punchY.toFixed(2)}px) scale(${punchScale.toFixed(3)})`;
    } else {
      const introScale = popScale(ms / basePopDur, peak);
      const introY = ms < basePopDur ? (1 - clamp(ms / basePopDur, 0, 1)) * 10 : 0;
      this._pill.style.transform = `translateY(${introY.toFixed(2)}px) scale(${(ms < basePopDur ? introScale : 1.0).toFixed(3)})`;
    }

    const baseColor = s.baseColor || "#ffffff";
    const hiColor = s.highlightColor || "#ffe600";
    const words = this._parsedWords || [];

    // Find active word index with zero-flicker handoff inside continuous speech
    let activeIdx = -1;
    for (let i = 0; i < words.length; i++) {
      const w = words[i];
      const nextStart = i + 1 < words.length ? words[i + 1].startMs : w.endMs;
      const effectiveEnd = nextStart > w.endMs && nextStart - w.endMs <= 160 ? nextStart : w.endMs;
      if (ms >= w.startMs && ms < effectiveEnd) {
        activeIdx = i;
        break;
      }
    }
    if (activeIdx === -1 && words.length > 0 && ms >= words[words.length - 1].startMs) {
      activeIdx = words.length - 1;
    }

    (this._wordEls || []).forEach((el, idx) => {
      const w = words[idx];
      if (!w) return;
      const wordDur = Math.max(80, (w.endMs || 0) - (w.startMs || 0));
      const adaptivePop = clamp(wordDur * 0.36, 65, 130);

      if (isWordReveal) {
        if (ms < w.startMs) {
          el.style.color = baseColor;
          el.style.opacity = "0";
          el.style.transform = "translateY(14px) scale(0.550)";
          return;
        }
        const elapsed = Math.max(0, ms - w.startMs);
        const revealDur = clamp(wordDur * 0.45, 80, 145);
        const prog = clamp(elapsed / revealDur, 0, 1);
        const wScale = popScale(prog, clamp(peak * 1.05, 1.05, 1.38));
        const slideY = (1 - prog) * 14 - (idx === activeIdx ? 2.5 : 0);
        el.style.color = idx === activeIdx ? hiColor : baseColor;
        el.style.opacity = `${clamp(prog * 2.2, 0, 1).toFixed(3)}`;
        el.style.transform = `translateY(${slideY.toFixed(2)}px) scale(${(idx === activeIdx ? wScale * 1.03 : 1.0).toFixed(3)})`;
        return;
      }

      if (idx === activeIdx) {
        const elapsed = Math.max(0, ms - w.startMs);
        const wScale = popScale(elapsed / adaptivePop, peak) * (isCenterPunch ? 1.06 : 1.04);
        const liftY = (isCenterPunch ? -4.5 : -3.5) * clamp(elapsed / (adaptivePop * 0.6), 0, 1);
        el.style.color = hiColor;
        el.style.opacity = "1";
        el.style.transform = `translateY(${liftY.toFixed(2)}px) scale(${wScale.toFixed(3)})`;
      } else if (activeIdx !== -1 && idx < activeIdx) {
        el.style.color = baseColor;
        el.style.opacity = "1";
        el.style.transform = "translateY(0px) scale(1.000)";
      } else {
        el.style.color = baseColor;
        el.style.opacity = isCenterPunch ? "0.92" : "0.86";
        el.style.transform = "translateY(0px) scale(1.000)";
      }
    });
  }
}

export default SilenceCutPopUp;
