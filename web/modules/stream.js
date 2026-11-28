import { renderContent, splitStreamingMarkdownBlocks } from "./markdown.js";
import { scrollFollow } from "./scroll_follow.js";
import { loadRuns } from "./sidebar.js";
import { loadSidePanelDiff } from "./sidepanel.js";
import { $, ROLE_COLORS, state } from "./state.js";
import { escapeHtml, showToast } from "./utils.js";

export const MSG_ICONS = {
  copy: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="5.2" y="5.2" width="7.8" height="8.2" rx="1.6" stroke="currentColor" stroke-width="1.25"/><path d="M10.8 5.2V3.8A1.4 1.4 0 0 0 9.4 2.4H3.8A1.4 1.4 0 0 0 2.4 3.8v5.8A1.4 1.4 0 0 0 3.8 11h1.4" stroke="currentColor" stroke-width="1.25"/></svg>`,
  up: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M5.2 7.4V13H3.3a1 1 0 0 1-1-1V8.4a1 1 0 0 1 1-1h1.9Zm0 0 2.2-4.3a1.3 1.3 0 0 1 2.4.65V6.6h2.4a1.3 1.3 0 0 1 1.28 1.54l-.72 3.8A1.5 1.5 0 0 1 11.29 13H5.2" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>`,
  down: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M10.8 8.6V3h1.9a1 1 0 0 1 1 1v3.6a1 1 0 0 1-1 1h-1.9Zm0 0-2.2 4.3a1.3 1.3 0 0 1-2.4-.65V9.4H3.8a1.3 1.3 0 0 1-1.28-1.54l.72-3.8A1.5 1.5 0 0 1 4.71 3h6.09" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>`,
  share: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><circle cx="11.8" cy="3.6" r="1.6" stroke="currentColor" stroke-width="1.2"/><circle cx="4.2" cy="8" r="1.6" stroke="currentColor" stroke-width="1.2"/><circle cx="11.8" cy="12.4" r="1.6" stroke="currentColor" stroke-width="1.2"/><path d="M5.6 7.2 10.4 4.4M5.6 8.8l4.8 2.8" stroke="currentColor" stroke-width="1.2"/></svg>`,
  db: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><ellipse cx="8" cy="4" rx="4.6" ry="1.7" stroke="currentColor" stroke-width="1.2"/><path d="M3.4 4v4c0 .95 2.06 1.7 4.6 1.7s4.6-.75 4.6-1.7V4" stroke="currentColor" stroke-width="1.2"/><path d="M3.4 8v3.7c0 .95 2.06 1.7 4.6 1.7s4.6-.75 4.6-1.7V8" stroke="currentColor" stroke-width="1.2"/></svg>`,
  chev: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M4.2 6.2 8 10l3.8-3.8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  chevRight: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M6.2 4.2 10 8l-3.8 3.8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  think: `<svg class="trace-item-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M5.6 5.6a2.4 2.4 0 1 1 2.4 2.4 2.4 2.4 0 1 1 2.4 2.4M10.4 5.6a2.4 2.4 0 1 0-2.4 2.4 2.4 2.4 0 1 0-2.4 2.4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>`,
  cmd: `<svg class="trace-item-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M6 2.8 4.8 13.2M11.2 2.8 10 13.2M3 6h10.2M2.6 10h10.2" stroke="currentColor" stroke-width="1.25" stroke-linecap="round"/></svg>`,
  tool: `<svg class="trace-item-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="3" y="2.8" width="10" height="10.4" rx="1.6" stroke="currentColor" stroke-width="1.2"/><path d="M5.5 6h5M5.5 8.5h5M5.5 11h3" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>`,
};

export function traceFirstLinePreview(text) {
  const raw = String(text || "").replace(/\r\n/g, "\n");
  const lines = raw.split("\n");
  for (const line of lines) {
    const cleaned = line.trim().replace(/\*\*/g, "").replace(/^#+\s*/, "");
    if (cleaned) return cleaned;
  }
  return "";
}

export function formatStreamElapsed(startedAt) {
  const sec = Math.max(0.1, (Date.now() / 1000) - Number(startedAt || (Date.now() / 1000)));
  if (sec < 60) return `${sec.toFixed(1)}秒`;
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}分${s}秒`;
}

export function removeLiveStreamCard() {
  const el = $("#live-stream-card");
  if (el) el.remove();
}

export function ensureStreamTicker() {
  const hasAny = Object.keys(state.liveStreams).length > 0;
  if (hasAny && !state.streamTickTimer) {
    state.streamTickTimer = setInterval(() => {
      const s = state.selectedId ? state.liveStreams[state.selectedId] : null;
      if (!s) {
        if (!Object.keys(state.liveStreams).length) {
          clearInterval(state.streamTickTimer);
          state.streamTickTimer = null;
        }
        return;
      }
      const labelEl = document.querySelector("#live-stream-card .stream-status-text");
      if (labelEl) {
        labelEl.textContent = `${s.stage_status || "思考"}中 · ${formatStreamElapsed(s.started_at)}`;
      }
    }, 450);
  } else if (!hasAny && state.streamTickTimer) {
    clearInterval(state.streamTickTimer);
    state.streamTickTimer = null;
  }
}

export function ensureLiveStreamCardSkeleton(box) {
  let card = $("#live-stream-card");
  if (!card) {
    card = document.createElement("article");
    card.id = "live-stream-card";
    card.className = "msg-ai-block is-live-streaming";
    card.innerHTML = `
      <details class="msg-trace-details is-streaming">
        <summary class="msg-trace-summary">
          <span class="stream-spinner"></span>
          <span class="stream-role-slot"></span>
          <span class="stream-status-text stream-shimmer"></span>
          <span class="stream-model-slot"></span>
          <span class="stream-preview-sep" hidden></span>
          <span class="stream-preview-wrap" hidden><span class="stream-preview-text"></span></span>
          <span class="trace-chev">${MSG_ICONS.chev}</span>
        </summary>
        <div class="msg-trace-divider"></div>
        <div class="msg-trace-body">
          <div class="trace-steps-list stream-steps-wrap"></div>
          <div class="trace-meta-line stream-empty-hint">正在等待模型输出思考过程或正文…</div>
        </div>
      </details>
      <div class="msg-trace-divider"></div>
      <div class="msg-body-wrap">
        <div class="msg-body live-stream-body">
          <div class="stream-stable-blocks"></div>
          <div class="stream-tail-block"></div>
        </div>
      </div>
    `;
    card._refs = {
      roleSlot: card.querySelector(".stream-role-slot"),
      statusText: card.querySelector(".stream-status-text"),
      modelSlot: card.querySelector(".stream-model-slot"),
      previewSep: card.querySelector(".stream-preview-sep"),
      previewWrap: card.querySelector(".stream-preview-wrap"),
      previewText: card.querySelector(".stream-preview-text"),
      stepsWrap: card.querySelector(".stream-steps-wrap"),
      emptyHint: card.querySelector(".stream-empty-hint"),
      bodyEl: card.querySelector(".live-stream-body"),
      stableWrap: card.querySelector(".stream-stable-blocks"),
      tailWrap: card.querySelector(".stream-tail-block"),
    };
    card._streamState = {
      attemptId: null,
      roleKey: "",
      modelKey: "",
      stepSigs: [],
      committedTexts: [],
      lastTailText: null,
    };
    box.appendChild(card);
  }
  if (box.lastElementChild !== card) {
    box.appendChild(card);
  }
  return card;
}

export function createLiveTraceStepNode(step) {
  if (step.type === "reasoning") {
    const det = document.createElement("details");
    det.className = "trace-step-details";
    det.dataset.kind = "think";
    det.innerHTML = `
      <summary class="trace-step-summary">
        <span class="trace-leading" aria-hidden="true">
          <span class="trace-ico-idle">${MSG_ICONS.think}</span>
          <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
        </span>
        <span class="trace-step-label">思考</span>
        <span class="trace-step-dot" aria-hidden="true"></span>
        <span class="trace-step-preview"></span>
      </summary>
      <div class="trace-step-body is-think stream-thinking-live"></div>
    `;
    det._stepRefs = {
      kind: "reasoning",
      preview: det.querySelector(".trace-step-preview"),
      body: det.querySelector(".stream-thinking-live"),
    };
    return det;
  }
  const isCmd = step.type === "command";
  const icon = isCmd ? MSG_ICONS.cmd : MSG_ICONS.tool;
  const label = isCmd ? "代码" : (step.label || "工具");
  const det = document.createElement("details");
  det.className = "trace-step-details";
  det.dataset.kind = isCmd ? "code" : "tool";
  det.innerHTML = `
    <summary class="trace-step-summary">
      <span class="trace-leading" aria-hidden="true">
        <span class="trace-ico-idle">${icon}</span>
        <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
      </span>
      <span class="trace-step-label">${escapeHtml(label)}</span>
      <span class="trace-step-dot" aria-hidden="true"></span>
      <span class="trace-step-preview"></span>
    </summary>
    <div class="trace-step-body is-tool" hidden>
      <pre class="trace-step-code-out"></pre>
    </div>
  `;
  det._stepRefs = {
    kind: isCmd ? "command" : "tool",
    preview: det.querySelector(".trace-step-preview"),
    bodyWrap: det.querySelector(".trace-step-body"),
    codeOut: det.querySelector(".trace-step-code-out"),
  };
  return det;
}

export function updateLiveTraceStepNode(node, step) {
  const r = node._stepRefs;
  if (!r) return;
  if (step.type === "reasoning") {
    const txt = String(step.text || "");
    const preview = traceFirstLinePreview(txt);
    if (r.preview && r.preview.textContent !== preview) r.preview.textContent = preview;
    if (r.body && r.body.textContent !== txt) r.body.textContent = txt;
  } else {
    const prefix = step.status === "completed" ? "" : "… ";
    const title = `${prefix}${String(step.title || "工具调用").trim()}`;
    const detail = String(step.detail || "").trim();
    if (r.preview && r.preview.textContent !== title) r.preview.textContent = title;
    if (r.bodyWrap) r.bodyWrap.hidden = !detail;
    if (r.codeOut && r.codeOut.textContent !== detail) r.codeOut.textContent = detail;
  }
}

export function renderLiveStreamCard() {
  const box = $("#messages");
  const scroller = $("#messages-scroll");
  if (!box || !scroller) return;
  const runId = state.selectedId;
  const s = runId ? state.liveStreams[runId] : null;
  if (!s) {
    removeLiveStreamCard();
    ensureStreamTicker();
    return;
  }

  const emptyEl = box.querySelector(".msg-empty");
  if (emptyEl) emptyEl.remove();

  const card = ensureLiveStreamCardSkeleton(box);
  const refs = card._refs;
  const st = card._streamState;

  const nextAttempt = s.attempt_id ?? `${s.phase || ""}:${s.started_at || ""}`;
  if (st.attemptId !== nextAttempt) {
    st.attemptId = nextAttempt;
    st.stepSigs = [];
    st.committedTexts = [];
    st.lastTailText = null;
    refs.stepsWrap.innerHTML = "";
    refs.stableWrap.innerHTML = "";
    refs.tailWrap.innerHTML = "";
  }

  const isCollab = s.mode === "collaboration" || (s.phase && s.phase !== "direct");
  const roleColor = ROLE_COLORS[s.role] || "#60a5fa";
  const roleKey = isCollab ? `${s.role || ""}|${s.owner_name || ""}` : "";
  if (st.roleKey !== roleKey) {
    st.roleKey = roleKey;
    refs.roleSlot.innerHTML = isCollab
      ? `<span class="trace-role-dot" style="background:${roleColor}"></span><span>${escapeHtml(s.owner_name || s.role || "成员")} · </span>`
      : "";
  }

  const toolSteps = Array.isArray(s.trace) ? s.trace.filter((x) => x && x.type === "tool").length : 0;
  const baseStatus = `${s.stage_status || "思考"}中`;
  const stepSuffix = toolSteps > 0 ? ` · 第 ${toolSteps} 步工具` : "";
  const statusText = `${baseStatus}${stepSuffix} · ${formatStreamElapsed(s.started_at)}`;
  if (refs.statusText.textContent !== statusText) {
    refs.statusText.textContent = statusText;
  }

  const modelName = s.model && s.model !== "auto" && s.model !== "simulated" ? String(s.model) : "";
  if (st.modelKey !== modelName) {
    st.modelKey = modelName;
    refs.modelSlot.innerHTML = modelName ? `<span class="stream-stage-tag">${escapeHtml(modelName)}</span>` : "";
  }

  let timeline = Array.isArray(s.trace) ? s.trace.filter(Boolean) : [];
  const hasTraceReasoning = timeline.some((t) => t.type === "reasoning" && String(t.text || "").trim());
  if (!hasTraceReasoning && String(s.thinking || "").trim()) {
    timeline = [{ type: "reasoning", text: String(s.thinking) }, ...timeline];
  }

  while (refs.stepsWrap.children.length > timeline.length) {
    refs.stepsWrap.lastElementChild.remove();
    st.stepSigs.pop();
  }
  for (let i = 0; i < timeline.length; i++) {
    const step = timeline[i];
    const kindKey = step.type === "reasoning" ? "reasoning" : (step.type === "command" ? "command" : "tool");
    const sig = step.type === "reasoning"
      ? `r|${String(step.text || "").length}`
      : `${kindKey}|${step.status || ""}|${step.title || ""}|${String(step.detail || "").length}`;
    let node = refs.stepsWrap.children[i];
    if (!node || node._stepRefs?.kind !== kindKey) {
      const nextNode = createLiveTraceStepNode(step);
      if (node) refs.stepsWrap.replaceChild(nextNode, node);
      else refs.stepsWrap.appendChild(nextNode);
      node = nextNode;
      st.stepSigs[i] = "";
    }
    if (st.stepSigs[i] !== sig) {
      st.stepSigs[i] = sig;
      updateLiveTraceStepNode(node, step);
    }
  }

  refs.emptyHint.hidden = timeline.length > 0;

  let previewLine = "";
  if (timeline.length) {
    const lastStep = timeline[timeline.length - 1];
    if (lastStep.type === "reasoning") {
      const lines = String(lastStep.text || "").trim().split(/\n+/);
      previewLine = (lines[lines.length - 1] || "").trim().replace(/\*\*/g, "").slice(0, 120);
    } else if (lastStep.title) {
      previewLine = String(lastStep.title).trim().slice(0, 120);
    }
  }
  if (previewLine) {
    refs.previewSep.hidden = false;
    refs.previewWrap.hidden = false;
    if (refs.previewText.textContent !== previewLine) {
      refs.previewText.textContent = previewLine;
    }
  } else {
    refs.previewSep.hidden = true;
    refs.previewWrap.hidden = true;
  }

  const contentText = String(s.content || "");
  refs.bodyEl.classList.toggle("has-text", Boolean(contentText));
  if (!contentText) {
    if (st.committedTexts.length || st.lastTailText) {
      st.committedTexts = [];
      st.lastTailText = "";
      refs.stableWrap.innerHTML = "";
      refs.tailWrap.innerHTML = "";
    }
  } else {
    const { stable, tail } = splitStreamingMarkdownBlocks(contentText);
    let common = 0;
    const limit = Math.min(st.committedTexts.length, stable.length);
    while (common < limit && st.committedTexts[common] === stable[common]) {
      common++;
    }
    while (refs.stableWrap.children.length > common) {
      refs.stableWrap.lastElementChild.remove();
      st.committedTexts.pop();
    }
    for (let i = common; i < stable.length; i++) {
      const chunkEl = document.createElement("div");
      chunkEl.className = "stream-md-chunk";
      chunkEl.innerHTML = renderContent(stable[i]);
      refs.stableWrap.appendChild(chunkEl);
      st.committedTexts.push(stable[i]);
    }
    if (st.lastTailText !== tail) {
      st.lastTailText = tail;
      refs.tailWrap.innerHTML = tail ? renderContent(tail) : "";
    }
  }

  const thinkingLine = $("#thinking-line");
  if (thinkingLine) thinkingLine.hidden = true;

  scrollFollow.follow(false, false);
  ensureStreamTicker();
}

export function scheduleRenderLiveStream() {
  if (state.streamRaf) return;
  state.streamRaf = requestAnimationFrame(() => {
    state.streamRaf = 0;
    renderLiveStreamCard();
  });
}

export function scheduleSseRunsRefresh() {
  if (state.sseRefreshTimer) return;
  state.sseRefreshTimer = setTimeout(() => {
    state.sseRefreshTimer = null;
    loadRuns(true).catch(() => {});
  }, 60);
}

export function connectEventStream() {
  if (typeof EventSource === "undefined") return;
  if (state.eventSource) {
    try { state.eventSource.close(); } catch {}
    state.eventSource = null;
  }
  clearTimeout(state.sseRetryTimer);
  state.sseRetryTimer = null;

  const es = new EventSource("/api/events");
  state.eventSource = es;

  es.onopen = () => {
    state.sseConnected = true;
  };

  es.addEventListener("hello", (ev) => {
    state.sseConnected = true;
    try {
      const data = JSON.parse(ev.data || "{}");
      const active = data.active_streams || {};
      state.liveStreams = {};
      for (const [k, v] of Object.entries(active)) {
        if (v && v.run_id != null) state.liveStreams[Number(k)] = v;
      }
      if (state.selectedId && state.liveStreams[state.selectedId]) {
        scheduleRenderLiveStream();
      }
    } catch {}
  });

  es.addEventListener("stream_start", (ev) => {
    try {
      const d = JSON.parse(ev.data || "{}");
      const rid = Number(d.run_id);
      if (!rid) return;
      state.liveStreams[rid] = {
        run_id: rid,
        attempt_id: d.attempt_id,
        mode: d.mode || "direct",
        phase: d.phase || "direct",
        role: d.role || "",
        owner_name: d.owner_name || "AI",
        provider_name: d.provider_name || "",
        model: d.model || "",
        stage_status: d.stage_status || "连接模型",
        started_at: d.started_at || (Date.now() / 1000),
        thinking: "",
        content: "",
        trace: [],
      };
      if (rid === state.selectedId) {
        scheduleRenderLiveStream();
      }
    } catch {}
  });

  es.addEventListener("stream_phase", (ev) => {
    try {
      const d = JSON.parse(ev.data || "{}");
      const rid = Number(d.run_id);
      const s = state.liveStreams[rid];
      if (!s || (d.attempt_id && s.attempt_id !== d.attempt_id)) return;
      s.stage_status = d.stage_status || s.stage_status;
      if (rid === state.selectedId) {
        scheduleRenderLiveStream();
      }
    } catch {}
  });

  es.addEventListener("stream_delta", (ev) => {
    try {
      const d = JSON.parse(ev.data || "{}");
      const rid = Number(d.run_id);
      let s = state.liveStreams[rid];
      if (!s) {
        s = {
          run_id: rid,
          attempt_id: d.attempt_id,
          mode: "direct",
          phase: "direct",
          role: "",
          owner_name: state.selectedRun?.current_owner || "AI",
          model: state.selectedRun?.current_model || "",
          stage_status: d.stage_status || "生成回复",
          started_at: d.started_at || (Date.now() / 1000),
          thinking: "",
          content: "",
          trace: [],
        };
        state.liveStreams[rid] = s;
      }
      if (d.attempt_id && s.attempt_id && s.attempt_id !== d.attempt_id) return;
      if (d.stage_status) s.stage_status = d.stage_status;
      if (d.kind === "thinking" && d.delta) {
        s.thinking += d.delta;
        if (!Array.isArray(s.trace)) s.trace = [];
        const last = s.trace[s.trace.length - 1];
        if (last && last.type === "reasoning") {
          last.text = (last.text || "") + d.delta;
        } else {
          s.trace.push({ type: "reasoning", text: d.delta });
        }
      } else if (d.kind === "content" && d.delta) {
        s.content += d.delta;
      } else if (d.kind === "content_replace" && typeof d.content === "string") {
        s.content = d.content;
      } else if (d.kind === "tool" && d.tool) {
        if (!Array.isArray(s.trace)) s.trace = [];
        const last = s.trace[s.trace.length - 1];
        const sameLast = Boolean(
          last &&
          last.type !== "reasoning" &&
          ((d.tool.id && last.id === d.tool.id) || (!d.tool.id && last.title === d.tool.title))
        );
        if (sameLast) {
          s.trace[s.trace.length - 1] = d.tool;
        } else {
          s.trace.push(d.tool);
        }
      }
      if (rid === state.selectedId) {
        scheduleRenderLiveStream();
      }
    } catch {}
  });

  es.addEventListener("stream_end", (ev) => {
    try {
      const d = JSON.parse(ev.data || "{}");
      const rid = Number(d.run_id);
      const s = state.liveStreams[rid];
      if (s && (!d.attempt_id || s.attempt_id === d.attempt_id)) {
        s.finishing = true;
        setTimeout(() => {
          if (state.liveStreams[rid]?.finishing && state.liveStreams[rid]?.attempt_id === s.attempt_id) {
            delete state.liveStreams[rid];
            if (rid === state.selectedId) removeLiveStreamCard();
            ensureStreamTicker();
          }
        }, 1500);
      }
    } catch {}
  });

  es.addEventListener("run_updated", () => {
    scheduleSseRunsRefresh();
  });

  es.addEventListener("workspace_changed", () => {
    if (state.sidePanelOpen && state.sidePanelTab === "diff") {
      loadSidePanelDiff();
    }
  });

  es.addEventListener("notice", (ev) => {
    try {
      const n = JSON.parse(ev.data || "{}");
      const nid = Number(n.id || 0);
      if (nid > (state.seenNoticeId || 0)) {
        state.seenNoticeId = nid;
        showToast(`🔔 ${n.text}`, 4600);
      }
    } catch {}
  });

  es.onerror = () => {
    state.sseConnected = false;
    try { es.close(); } catch {}
    state.eventSource = null;
    if (!state.sseRetryTimer) {
      state.sseRetryTimer = setTimeout(() => {
        state.sseRetryTimer = null;
        connectEventStream();
      }, 2500);
    }
  };
}
