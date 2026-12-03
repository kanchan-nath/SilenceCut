const DEFAULT_STATE = {
  captionPayload: JSON.stringify({
    words: [
      { text: "Hello", startMs: 0, endMs: 500 },
      { text: "World", startMs: 500, endMs: 1200 },
      { text: "PopUp", startMs: 1200, endMs: 2000 },
    ],
  }),
  fontSize: 72,
  baseColor: "#ffffff",
  highlightColor: "#ffe600",
  yPercent: 76,
};

function clamp(v, min, max) {
  return Math.max(min, Math.min(v, max));
}

function popScale(progress) {
  // Smooth deterministic overshoot: 0.78 -> 1.12 -> 1.0
  const t = clamp(progress, 0, 1);
  if (t < 0.6) {
    const p = t / 0.6;
    return 0.78 + 0.34 * (1 - Math.pow(1 - p, 2));
  }
  const p = (t - 0.6) / 0.4;
  return 1.12 - 0.12 * p;
}

class SilenceCutSmokePopUp extends HTMLElement {
  constructor() {
    super();
    this._state = { ...DEFAULT_STATE };
    this._initialData = {};
    this._schedule = [];
    this._currentStep = 1;
    this._parsedWords = [];

    const root = this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = `
      :host {
        position: absolute;
        inset: 0;
        display: block;
        pointer-events: none;
        font-family: "Arial Black", "Helvetica Neue", sans-serif;
      }
      .scene {
        position: absolute;
        left: 6%;
        right: 6%;
        transform: translateY(-50%);
        display: flex;
        flex-wrap: wrap;
        justify-content: center;
        align-items: baseline;
        gap: 0.28em;
        text-align: center;
      }
      .word {
        display: inline-block;
        font-weight: 900;
        line-height: 1.15;
        -webkit-text-stroke: 4px #000000;
        paint-order: stroke fill;
        text-shadow: 0 6px 14px rgba(0, 0, 0, 0.75);
        transform-origin: center center;
      }
    `;

    const scene = document.createElement("div");
    scene.className = "scene";
    root.append(style, scene);
    this._scene = scene;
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
    this._setFrame(150);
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
    this._scene.style.top = `${clamp(Number(s.yPercent) || 76, 10, 90)}%`;
    this._scene.style.fontSize = `${clamp(Number(s.fontSize) || 72, 24, 160)}px`;

    let words = [];
    try {
      const parsed = JSON.parse(s.captionPayload || "{}");
      if (Array.isArray(parsed.words)) words = parsed.words;
    } catch (_) {
      words = [{ text: String(s.captionPayload || ""), startMs: 0, endMs: 2000 }];
    }
    this._parsedWords = words;

    this._scene.textContent = "";
    this._wordEls = words.map((w) => {
      const span = document.createElement("span");
      span.className = "word";
      span.textContent = String(w.text || "").toUpperCase();
      span.style.color = s.baseColor || "#ffffff";
      this._scene.appendChild(span);
      return span;
    });
  }

  _setFrame(ms) {
    if (this._currentStep === 0 || ms < 0) {
      this._scene.style.opacity = "0";
      return;
    }

    const introScale = popScale(ms / 90);
    this._scene.style.opacity = "1";

    const s = this._state;
    const baseColor = s.baseColor || "#ffffff";
    const hiColor = s.highlightColor || "#ffe600";

    (this._wordEls || []).forEach((el, idx) => {
      const w = this._parsedWords[idx];
      const active = ms >= w.startMs && ms <= w.endMs;
      if (active) {
        const wScale = popScale((ms - w.startMs) / 90) * 1.08;
        el.style.color = hiColor;
        el.style.transform = `scale(${wScale.toFixed(3)})`;
      } else {
        el.style.color = baseColor;
        el.style.transform = `scale(${(idx === 0 && ms < 90 ? introScale : 1).toFixed(3)})`;
      }
    });
  }
}

export default SilenceCutSmokePopUp;
