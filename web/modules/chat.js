import { renderContent, splitStreamingMarkdownBlocks } from "./markdown.js";
import { closeModelPopover, findCatalogLabelForMember, formatCapabilityTags, formatSelectedModelLabel, openModelPopover, updateModelTriggerLabels } from "./providers_ui.js";
import { scrollFollow } from "./scroll_follow.js";
import { closeProjectMenu, getActiveProject, loadRuns, selectRun } from "./sidebar.js";
import { loadSidePanelDiff, renderSidePanelReport } from "./sidepanel.js";
import { renderWorktreeBadge } from "./worktree_ui.js";
import { $, PHASE_LABELS, ROLE_COLORS, STAGE_ROLES, STATUS_TEXT, STORAGE_DRAFT_PREFIX, STORAGE_SEND_MODE, state } from "./state.js";
import { renderTimeline } from "./timeline.js";
import { api, copyText, escapeHtml, formatCompactTok, formatDurationCompact, formatFileSize, formatNumTok, formatZhMonthTime, showToast } from "./utils.js";

// ---- 主页直接发送创建任务 ----

export function buildMembersForSelection(mode, sel) {
  const makeBase = (choice) => {
    const chosen = choice || state.selectedModel || {
      service: "mock",
      model: "simulated",
      effort: "",
      provider_name: "模拟模型",
      provider_id: null,
      label: "AI 助手",
    };
    const base = {
      service: chosen.service || "mock",
      model: chosen.model || "auto",
      effort: chosen.effort || "",
      provider_name: chosen.provider_name || "AI",
    };
    if (chosen.provider_id != null) base.provider_id = chosen.provider_id;
    return { chosen, base };
  };

  if (mode === "direct") {
    const { chosen, base } = makeBase(sel);
    return [{ id: "assistant", display_name: chosen.label || chosen.provider_name || "AI 助手", role: "执行", ...base }];
  }
  return STAGE_ROLES.map((r) => {
    const { base } = makeBase(state.stageModels[r.role] || sel);
    const item = { id: r.id, display_name: r.display_name, role: r.role, ...base };
    if (r.role === "执行" && state.autoRoute?.enabled) {
      const easyChoice = state.autoRoute.easy || sel;
      const hardChoice = state.autoRoute.hard || sel;
      const toTarget = (c) => {
        const { chosen, base: b } = makeBase(c);
        return { ...b, label: formatSelectedModelLabel(chosen) };
      };
      item.auto_route = {
        enabled: true,
        easy: toTarget(easyChoice),
        hard: toTarget(hardChoice),
      };
    }
    return item;
  });
}



export function openImageLightbox(src) {
  if (!src) return;
  const lb = $("#img-lightbox");
  const img = $("#img-lightbox-pic");
  img.src = src;
  lb.hidden = false;
}

export function renderChips(box, list) {
  box.innerHTML = "";
  if (!list.length) { box.hidden = true; return; }
  box.hidden = false;
  list.forEach((att, idx) => {
    if (att.kind === "image" && att.url) {
      const wrap = document.createElement("div");
      wrap.className = "attach-chip-img";
      wrap.title = att.name || "图片";
      wrap.innerHTML = `<img src="${escapeHtml(att.url)}" alt="${escapeHtml(att.name || "图片")}"><button type="button" title="移除">✕</button>`;
      wrap.querySelector("img").addEventListener("click", () => openImageLightbox(att.url));
      wrap.querySelector("button").addEventListener("click", (e) => {
        e.stopPropagation();
        list.splice(idx, 1);
        renderChips(box, list);
      });
      box.appendChild(wrap);
    } else {
      const chip = document.createElement("span");
      chip.className = "attach-chip";
      const sz = formatFileSize(att.size);
      chip.title = att.name || "文件";
      chip.innerHTML = `<span>📄</span><span class="attach-chip-name">${escapeHtml(att.name)}</span>${sz ? `<span class="attach-chip-size">${escapeHtml(sz)}</span>` : ""}<button type="button" title="移除">✕</button>`;
      chip.querySelector("button").addEventListener("click", () => {
        list.splice(idx, 1);
        renderChips(box, list);
      });
      box.appendChild(chip);
    }
  });
}

export async function submitHomePrompt() {
  const input = $("#home-input");
  const rawText = input.value.trim();
  const atts = state.homeAttachments.slice();
  if (!rawText && !atts.length) return;

  const text = rawText || (atts.some((a) => a.kind === "image") ? "请查看并分析这些图片" : "请查看并分析这些文件");
  const firstLine = (rawText || atts[0]?.name || "新会话").split(/\r?\n/)[0].replace(/^#+\s*/, "").trim();
  const title = firstLine.length > 26 ? firstLine.slice(0, 26) + "…" : firstLine || "新会话";
  const mode = state.homeMode;
  const members = buildMembersForSelection(mode, state.selectedModel);
  const activeProj = getActiveProject();
  const wsDir = activeProj ? activeProj.path : state.defaultWorkspace;

  $("#home-send-btn").disabled = true;
  try {
    const created = await api("/api/runs", {
      method: "POST",
      body: JSON.stringify({
        title,
        goal: text,
        acceptance: "",
        mode,
        members,
        workspace_dir: wsDir,
        project_id: activeProj ? activeProj.id : null,
      }),
    });
    if (mode === "direct" || atts.length > 0) {
      await api(`/api/runs/${created.id}/messages`, {
        method: "POST",
        body: JSON.stringify({ content: text, continue_run: false, attachments: atts }),
      });
    }
    input.value = "";
    state.homeAttachments = [];
    renderChips($("#home-attach-chips"), state.homeAttachments);
    await selectRun(created.id);
    await sendAction("start");
  } catch (err) {
    showToast(err.message);
  } finally {
    $("#home-send-btn").disabled = false;
  }
}

// ---- 任务详情渲染 ----

export function renderRunDetail(run) {
  state.selectedRun = run;
  updateModelTriggerLabels();
  $("#run-title").textContent = run.title;

  const statusEl = $("#status");
  statusEl.textContent = STATUS_TEXT[run.status] || run.status;
  statusEl.className = `status-pill s-${run.status}`;

  const modeStr = run.mode === "direct" ? "直接对话" : "四角色协作";
  $("#header-stats").textContent = modeStr;
  renderWorktreeBadge(run);
  renderSessionStatsBar(run);
  if (state.sidePanelOpen && state.sidePanelTab === "report") renderSidePanelReport();

  const phaseLabel = PHASE_LABELS[run.phase] || run.phase;
  const runMetaEl = $("#run-meta");
  runMetaEl.textContent =
    run.mode === "collaboration"
      ? `当前阶段：${phaseLabel} · 负责人：${run.current_owner || "AI"}`
      : `${run.current_owner || "AI"} · ${run.current_model || "auto"}`;
  const capTags = formatCapabilityTags(run.current_capabilities);
  runMetaEl.title = capTags.length ? `模型能力：${capTags.join(" / ")}` : "";

  const primaryBtn = $("#btn-primary-action");
  if (run.status === "running" || run.status === "queued") {
    primaryBtn.textContent = "停止";
    primaryBtn.className = "btn btn-outline btn-sm";
    primaryBtn.dataset.action = "stop";
    primaryBtn.disabled = false;
  } else if (run.status === "stopped" || run.status === "failed") {
    primaryBtn.textContent = "继续";
    primaryBtn.className = "btn btn-primary btn-sm";
    primaryBtn.dataset.action = "retry";
    primaryBtn.disabled = false;
  } else if (run.status === "waiting_user") {
    primaryBtn.textContent = "继续";
    primaryBtn.className = "btn btn-primary btn-sm";
    primaryBtn.dataset.action = "start";
    primaryBtn.disabled = false;
  } else {
    primaryBtn.textContent = "已完成";
    primaryBtn.className = "btn btn-ghost btn-sm";
    primaryBtn.dataset.action = "";
    primaryBtn.disabled = true;
  }
  const restartBtn = $("#btn-restart");
  if (restartBtn) restartBtn.hidden = run.mode !== "collaboration";

  // 协作模式显示成员标签条，直接对话隐藏保持极简
  const pillsBox = $("#member-pills");
  if (run.mode === "collaboration") {
    pillsBox.hidden = false;
    pillsBox.innerHTML = "";
    for (const m of run.members || []) {
      const pill = document.createElement("button");
      pill.type = "button";
      const isWorking = (run.status === "running" || run.status === "queued") && m.id === run.current_owner_id;
      pill.className = "member-pill is-clickable" + (isWorking ? " is-active" : "");
      pill.title = `点击切换「${m.display_name}」使用的模型`;
      const color = ROLE_COLORS[m.role] || "#60a5fa";
      const label = findCatalogLabelForMember(m);
      pill.innerHTML = `<span class="member-dot" style="background:${color}"></span><strong>${escapeHtml(m.display_name)}</strong><span>${escapeHtml(label)} ⌄</span>`;
      pill.addEventListener("click", (e) => {
        e.stopPropagation();
        openModelPopover(pill, "detail-member", { memberId: m.id });
      });
      pillsBox.appendChild(pill);
    }
  } else {
    pillsBox.hidden = true;
  }

  const errBanner = $("#error-banner");
  if (run.last_error && run.status === "failed") {
    errBanner.hidden = false;
    $("#error-text").textContent = run.last_error;
  } else {
    errBanner.hidden = true;
  }

  const qBanner = $("#question");
  if (run.pending_question && run.status === "waiting_user") {
    qBanner.hidden = false;
    $("#question-text").textContent = run.pending_question;
  } else {
    qBanner.hidden = true;
  }

  const thinking = $("#thinking-line");
  const isBusy = run.status === "running" || run.status === "queued";
  const activeStream = state.liveStreams[run.id];
  if (run.live_stream && (!activeStream || activeStream.attempt_id !== run.live_stream.attempt_id)) {
    state.liveStreams[run.id] = { ...run.live_stream };
  } else if (!isBusy && state.liveStreams[run.id]) {
    delete state.liveStreams[run.id];
    removeLiveStreamCard();
  }
  const curStream = state.liveStreams[run.id];
  if (isBusy && !curStream) {
    thinking.hidden = false;
    $("#thinking-text").textContent =
      run.status === "running"
        ? `${run.current_owner || "AI"} 正在连接模型…`
        : "正在排队启动处理…";
  } else if (isBusy && curStream) {
    thinking.hidden = true;
    renderLiveStreamCard();
  } else {
    thinking.hidden = true;
  }

  const msgInput = $("#message");
  if (msgInput) {
    msgInput.placeholder = isBusy
      ? (state.sendMode === "now"
          ? "AI 正在回复中（当前：直接发送 · 发送将插队立即执行，Shift+Enter 换行）"
          : "AI 正在回复中（当前：排队等待 · 发送将排队等本轮完成后自动发出）")
      : "继续追问，支持 Ctrl+V 粘贴或拖入图片/文件…（Enter 发送，Shift+Enter 换行）";
  }
  renderSendModeToggle();
  renderQueuedPanel();
  maybeDispatchNextQueued(run);
}

// ---- 底部极简状态条 & 点击详情卡（会话统计 / Token 用量 / 上下文） ----

export function getRunStats(run) {
  if (run && run.stats) return run.stats;
  return {
    turns: 0,
    steps: 0,
    total_attempts: 0,
    model_duration_ms: 0,
    avg_step_ms: 0,
    tps: 0,
    tokens: { total: Number(run?.total_tokens || 0), input: 0, uncached_input: 0, cached: 0, output: 0, reasoning: 0, cache_hit_pct: null },
    context: { used: 0, limit: 128000, percent: 0, system: 0, tools: 0, messages: 0, model: run?.current_model || "auto" },
  };
}

export function renderSessionStatsBar(run) {
  const s = getRunStats(run);
  const t = s.tokens || {};
  const c = s.context || {};

  // 1. 会话统计摘要
  const tpsPart = s.tps > 0 ? ` · ${s.tps} tok/s` : "";
  $("#stat-session-text").textContent = `${s.turns} 轮 ${s.steps} 步${tpsPart}`;

  // 2. Token 用量摘要
  const totalTok = Number(t.total || 0);
  const cachePart = t.cache_hit_pct != null && Number(t.cached || 0) > 0 ? ` · 缓存命中 ${t.cache_hit_pct}%` : "";
  $("#stat-tokens-text").textContent = `${formatCompactTok(totalTok)} tok${cachePart}`;

  // 3. 上下文圆环与百分比
  const pct = Math.max(0, Math.min(100, Number(c.percent || 0)));
  const pctLabel = pct > 0 && pct < 1 ? "<1%" : `${Math.round(pct)}%`;
  $("#stat-context-text").textContent = pctLabel;
  const ring = $("#stat-ctx-ring");
  if (ring) {
    const circ = 34.56;
    const offset = circ * (1 - pct / 100);
    ring.setAttribute("stroke-dashoffset", offset.toFixed(2));
    ring.classList.remove("lv-ok", "lv-warn", "lv-high");
    if (pct >= 85) ring.classList.add("lv-high");
    else if (pct >= 60) ring.classList.add("lv-warn");
    else if (pct > 0) ring.classList.add("lv-ok");
  }

  // 如果当前悬浮卡正开着，顺带实时刷新里面的数字
  if (state.activeStatTab && !$("#stats-popover").hidden) {
    renderStatsPopoverContent(state.activeStatTab, run);
  }
}

export function renderStatsPopoverContent(tab, run) {
  const pop = $("#stats-popover");
  const s = getRunStats(run);
  const t = s.tokens || {};
  const c = s.context || {};

  if (tab === "session") {
    const totalAtt = Number(s.total_attempts || s.steps || 0);
    pop.innerHTML = `
      <div class="sp-head">
        <span class="sp-head-left">
          <svg class="stat-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path d="M2.5 11.5a6 6 0 1 1 11 0" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/>
            <path d="M8 9.2 10.6 6" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/>
            <circle cx="8" cy="9.5" r="1.1" fill="currentColor"/>
          </svg>
          <span>会话统计</span>
        </span>
        <span class="sp-head-val">${s.turns} 轮 ${s.steps} 步</span>
      </div>
      <div class="sp-divider"></div>
      <div class="sp-rows">
        <div class="sp-row"><span class="sp-label">模型用时</span><span class="sp-val">${escapeHtml(formatDurationCompact(s.model_duration_ms))}</span></div>
        <div class="sp-row"><span class="sp-label">单步平均用时</span><span class="sp-val">${escapeHtml(formatDurationCompact(s.avg_step_ms))}</span></div>
        <div class="sp-row"><span class="sp-label">成功 / 总调用</span><span class="sp-val">${s.steps} / ${totalAtt} 步</span></div>
        <div class="sp-row"><span class="sp-label">输出速度 (TPS)</span><span class="sp-val">${s.tps > 0 ? `${s.tps} tok/s` : "—"}</span></div>
      </div>
    `;
  } else if (tab === "tokens") {
    const cacheText = t.cache_hit_pct != null ? `${t.cache_hit_pct}%` : "—";
    const hasDetail = Number(t.input || 0) > 0 || Number(t.output || 0) > 0;
    const reasonRow = Number(t.reasoning || 0) > 0
      ? `<div class="sp-row"><span class="sp-label">思考推理</span><span class="sp-val">${escapeHtml(formatNumTok(t.reasoning))}</span></div>`
      : "";
    pop.innerHTML = `
      <div class="sp-head">
        <span class="sp-head-left">
          <svg class="stat-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <ellipse cx="8" cy="4" rx="4.8" ry="1.8" stroke="currentColor" stroke-width="1.25"/>
            <path d="M3.2 4v4c0 1 2.15 1.8 4.8 1.8s4.8-.8 4.8-1.8V4" stroke="currentColor" stroke-width="1.25"/>
            <path d="M3.2 8v3.8c0 1 2.15 1.8 4.8 1.8s4.8-.8 4.8-1.8V8" stroke="currentColor" stroke-width="1.25"/>
          </svg>
          <span>Token 用量</span>
        </span>
        <span class="sp-head-val">${escapeHtml(formatNumTok(t.total))}</span>
      </div>
      <div class="sp-divider"></div>
      <div class="sp-rows">
        <div class="sp-row"><span class="sp-label">缓存命中</span><span class="sp-val">${escapeHtml(cacheText)}</span></div>
        <div class="sp-row"><span class="sp-label">未缓存输入</span><span class="sp-val">${hasDetail ? escapeHtml(formatNumTok(t.uncached_input)) : "—"}</span></div>
        <div class="sp-row"><span class="sp-label">缓存读取</span><span class="sp-val">${hasDetail ? escapeHtml(formatNumTok(t.cached)) : "—"}</span></div>
        <div class="sp-row"><span class="sp-label">输出</span><span class="sp-val">${hasDetail ? escapeHtml(formatNumTok(t.output)) : "—"}</span></div>
        ${reasonRow}
      </div>
    `;
  } else if (tab === "context") {
    const limit = Math.max(1, Number(c.limit || 128000));
    const used = Number(c.used || 0);
    const triggerTok = Number(c.trigger_tokens || Math.min(Math.round(limit * 0.7), 120000));
    const compactedCnt = Number(c.compacted_count || 0);
    const activeCnt = Number(c.active_messages || 0);
    const pct = Math.max(0, Math.min(100, Number(c.percent || 0)));
    const pctLabel = pct > 0 && pct < 1 ? "<1%" : `${Math.round(pct)}%`;
    const sysW = c.system > 0 ? Math.max(1.2, (c.system / limit) * 100) : 0;
    const toolsW = c.tools > 0 ? Math.max(1.0, (c.tools / limit) * 100) : 0;
    const msgsW = c.messages > 0 ? Math.max(1.2, (c.messages / limit) * 100) : 0;
    pop.innerHTML = `
      <div class="sp-head">
        <span class="sp-head-left is-muted">上下文已用 <strong>${escapeHtml(pctLabel)}</strong></span>
        <span class="sp-head-val">~${escapeHtml(formatCompactTok(used))} / ${escapeHtml(formatCompactTok(limit))}</span>
      </div>
      <div class="sp-ctx-bar">
        ${sysW > 0 ? `<div class="sp-ctx-seg seg-sys" style="width:${Math.min(100, sysW).toFixed(2)}%"></div>` : ""}
        ${toolsW > 0 ? `<div class="sp-ctx-seg seg-tools" style="width:${Math.min(100, toolsW).toFixed(2)}%"></div>` : ""}
        ${msgsW > 0 ? `<div class="sp-ctx-seg seg-msgs" style="width:${Math.min(100, msgsW).toFixed(2)}%"></div>` : ""}
      </div>
      <div class="sp-rows">
        <div class="sp-row"><span class="sp-label"><span class="sp-legend-dot dot-sys"></span>系统提示词</span><span class="sp-val">~${escapeHtml(formatCompactTok(c.system))}</span></div>
        <div class="sp-row"><span class="sp-label"><span class="sp-legend-dot dot-tools"></span>工作区与规则${c.memory > 0 ? `（含记忆 ~${escapeHtml(formatCompactTok(c.memory))}）` : ""}</span><span class="sp-val">~${escapeHtml(formatCompactTok(c.tools))}</span></div>
        <div class="sp-row"><span class="sp-label"><span class="sp-legend-dot dot-msgs"></span>有效对话消息</span><span class="sp-val">~${escapeHtml(formatCompactTok(c.messages))}</span></div>
        <div class="sp-row"><span class="sp-label">自动压缩阈值（${escapeHtml(c.model || "auto")}）</span><span class="sp-val">~${escapeHtml(formatCompactTok(triggerTok))}</span></div>
      </div>
      <div class="sp-divider"></div>
      <div class="sp-footer">
        <span class="sp-foot-hint">${compactedCnt > 0 ? `已折叠 ${compactedCnt} 条 · 保留 ${activeCnt} 条` : `当前有效 ${activeCnt} 条消息`}</span>
        <button type="button" id="sp-compact-btn" class="sp-compact-btn">一键压缩</button>
      </div>
    `;
    pop.querySelector("#sp-compact-btn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      compactCurrentRun();
    });
  }
}

export async function compactCurrentRun(keepRecent = 6) {
  const runId = state.selectedId;
  if (!runId) {
    showToast("请先打开一个会话", 1600);
    return;
  }
  const btn = $("#sp-compact-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "压缩中…";
  }
  try {
    const res = await api(`/api/runs/${runId}/compact`, {
      method: "POST",
      body: JSON.stringify({ keep_recent: keepRecent }),
    });
    await loadDetail();
    if (state.activeStatTab === "context" && state.selectedRun) {
      renderStatsPopoverContent("context", state.selectedRun);
    }
    showToast(res.message || (res.compacted ? "已压缩早期上下文" : "当前对话较短，暂无需压缩"), 2200);
  } catch (err) {
    showToast(`压缩失败：${err.message}`);
  } finally {
    const curBtn = $("#sp-compact-btn");
    if (curBtn) {
      curBtn.disabled = false;
      curBtn.textContent = "一键压缩";
    }
  }
}

export function closeStatsPopover() {
  const pop = $("#stats-popover");
  if (pop) pop.hidden = true;
  document.querySelectorAll(".stat-pill.is-open").forEach((b) => b.classList.remove("is-open"));
  state.activeStatTab = null;
  state.activeStatAnchor = null;
}

export function openStatsPopover(tab, anchorEl) {
  if (!state.selectedRun) return;
  if (state.activeStatTab === tab && !$("#stats-popover").hidden) {
    closeStatsPopover();
    return;
  }
  closeModelPopover();
  closeProjectMenu();
  document.querySelectorAll(".stat-pill.is-open").forEach((b) => b.classList.remove("is-open"));
  anchorEl.classList.add("is-open");
  state.activeStatTab = tab;
  state.activeStatAnchor = anchorEl;

  const pop = $("#stats-popover");
  renderStatsPopoverContent(tab, state.selectedRun);
  pop.hidden = false;

  const rect = anchorEl.getBoundingClientRect();
  const popW = pop.offsetWidth || 296;
  const popH = pop.offsetHeight || 180;
  let left = rect.left + rect.width / 2 - popW / 2;
  left = Math.max(12, Math.min(window.innerWidth - popW - 12, left));
  let top = rect.top - popH - 10;
  if (top < 12) top = rect.bottom + 8;
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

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

export const lazyTraceMarkdownStore = new Map();
export let lazyTraceMarkdownSeq = 0;

export function renderTraceStepRowHtml(step) {
  if (!step || typeof step !== "object") return "";
  if (step.type === "reasoning") {
    const fullText = String(step.text || "").trim();
    if (!fullText) return "";
    const preview = traceFirstLinePreview(fullText);
    const tid = String(++lazyTraceMarkdownSeq);
    lazyTraceMarkdownStore.set(tid, fullText);
    return `
      <details class="trace-step-details" data-kind="think" data-lazy-md="${tid}">
        <summary class="trace-step-summary">
          <span class="trace-leading" aria-hidden="true">
            <span class="trace-ico-idle">${MSG_ICONS.think}</span>
            <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
          </span>
          <span class="trace-step-label">思考</span>
          ${preview ? `<span class="trace-step-dot" aria-hidden="true"></span><span class="trace-step-preview">${escapeHtml(preview)}</span>` : ""}
        </summary>
        <div class="trace-step-body is-think"></div>
      </details>
    `;
  }
  const isCmd = step.type === "command";
  const icon = isCmd ? MSG_ICONS.cmd : MSG_ICONS.tool;
  const label = isCmd ? "代码" : (step.label || "工具");
  const title = String(step.title || (isCmd ? "运行命令" : "工具调用")).trim();
  const detail = String(step.detail || "").trim();
  if (detail) {
    return `
      <details class="trace-step-details" data-kind="${isCmd ? "code" : "tool"}">
        <summary class="trace-step-summary">
          <span class="trace-leading" aria-hidden="true">
            <span class="trace-ico-idle">${icon}</span>
            <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
          </span>
          <span class="trace-step-label">${escapeHtml(label)}</span>
          <span class="trace-step-dot" aria-hidden="true"></span>
          <span class="trace-step-preview">${escapeHtml(title)}</span>
        </summary>
        <div class="trace-step-body is-tool">
          <pre class="trace-step-code-out">${escapeHtml(detail)}</pre>
        </div>
      </details>
    `;
  }
  return `
    <div class="trace-step-flat" data-kind="${isCmd ? "code" : "tool"}">
      <span class="trace-leading" aria-hidden="true">${icon}</span>
      <span class="trace-step-label">${escapeHtml(label)}</span>
      <span class="trace-step-dot" aria-hidden="true"></span>
      <span class="trace-step-preview">${escapeHtml(title)}</span>
    </div>
  `;
}

export function inferTraceGroupTitle(steps) {
  let hasCmd = false;
  let hasTool = false;
  let hasThink = false;
  for (const s of steps) {
    if (!s) continue;
    if (s.type === "command") hasCmd = true;
    else if (s.type === "reasoning") hasThink = true;
    else hasTool = true;
  }
  if (hasCmd && hasTool) return "运行了代码与工具";
  if (hasCmd) return "运行了代码";
  if (hasTool) return "调用了工具";
  if (hasThink) return "深度思考";
  return "执行过程";
}

export function buildTraceHtml(m) {
  const meta = m.meta || {};
  const durText = meta.duration_ms ? `已完成，用时 ${formatDurationCompact(meta.duration_ms)}` : "已完成";
  const isCollab = meta.phase && meta.phase !== "direct";
  const roleColor = ROLE_COLORS[meta.role] || "#60a5fa";
  const rolePrefix = isCollab
    ? `<span class="trace-role-dot" style="background:${roleColor}"></span><span>${escapeHtml(m.sender_name || meta.role || "成员")} · </span>`
    : "";

  const routing = meta.routing && typeof meta.routing === "object" ? meta.routing : null;
  const routeBadge = routing
    ? `<span class="route-badge-inline ${routing.difficulty === "hard" ? "is-hard" : "is-easy"}">🧭 ${escapeHtml(routing.label || "")} → ${escapeHtml(routing.target_label || routing.target_model || "")}</span>`
    : "";

  const steps = [];
  if (routing) {
    const reasonTxt = routing.reason ? `（${routing.reason}）` : "";
    steps.push({
      type: "tool",
      label: "分流",
      title: `判定为「${routing.label || ""}」，已交由 ${routing.target_label || routing.target_model || ""} 执行`,
      detail: reasonTxt ? reasonTxt.slice(1, -1) : "",
    });
  }

  const traceArr = Array.isArray(meta.trace) ? meta.trace : [];
  const hasInterleavedReasoning = traceArr.some((s) => s && s.type === "reasoning" && String(s.text || "").trim());
  const reasoning = String(meta.reasoning || "").trim();

  if (reasoning && !hasInterleavedReasoning) {
    steps.push({ type: "reasoning", text: reasoning });
  }
  for (const step of traceArr) {
    if (!step || typeof step !== "object") continue;
    if (step.type === "reasoning" && !String(step.text || "").trim()) continue;
    steps.push(step);
  }

  const stepRowsHtml = steps.map(renderTraceStepRowHtml).filter(Boolean).join("");
  const groupTitle = inferTraceGroupTitle(steps);

  // 底部补充一行克制的模型 / token 摘要
  const infoParts = [];
  if (meta.provider_name) infoParts.push(meta.provider_name);
  if (meta.model) infoParts.push(meta.model);
  if (isCollab) infoParts.push(`阶段：${PHASE_LABELS[meta.phase] || meta.phase}`);
  if (meta.outcome) infoParts.push(`结论：${meta.outcome}`);
  const u = meta.usage || {};
  if (u.input_tokens || u.output_tokens) {
    const segs = [];
    if (u.uncached_input_tokens) segs.push(`输入 ${formatCompactTok(u.uncached_input_tokens)}`);
    if (u.cached_tokens) segs.push(`缓存 ${formatCompactTok(u.cached_tokens)}`);
    if (u.output_tokens) segs.push(`输出 ${formatCompactTok(u.output_tokens)}`);
    if (u.reasoning_tokens) segs.push(`思考 ${formatCompactTok(u.reasoning_tokens)}`);
    if (segs.length) infoParts.push(segs.join(" / "));
  }
  const groupBlock = stepRowsHtml
    ? `
      <details class="trace-group-details" open>
        <summary class="trace-group-summary">
          <span class="trace-group-chev" aria-hidden="true">${MSG_ICONS.chev}</span>
          <span>${escapeHtml(groupTitle)}</span>
        </summary>
        <div class="trace-steps-list">
          ${stepRowsHtml}
        </div>
      </details>
    `
    : "";
  const metaLine = infoParts.length
    ? `<div class="trace-meta-line">${escapeHtml(infoParts.join(" · "))}</div>`
    : "";

  return `
    <details class="msg-trace-details">
      <summary class="msg-trace-summary">${rolePrefix}<span>${escapeHtml(durText)}</span>${routeBadge}<span class="trace-chev">${MSG_ICONS.chev}</span></summary>
      <div class="msg-trace-divider"></div>
      <div class="msg-trace-body">
        ${groupBlock}
        ${metaLine}
      </div>
    </details>
    <div class="msg-trace-divider"></div>
  `;
}

export function createMessageCard(m) {
  const timeStr = formatZhMonthTime(m.created_at);

  // 1. 用户消息：右置极简深灰圆角气泡（支持图片缩略图与文件胶囊）+ 下方时间与复制图标
  if (m.sender_type === "user") {
    const row = document.createElement("article");
    row.className = "msg-user-row";
    row.dataset.msgId = String(m.id);
    const atts = Array.isArray(m.meta?.attachments) ? m.meta.attachments : [];
    let attHtml = "";
    if (atts.length) {
      const itemsHtml = atts.map((a) => {
        if (a.kind === "image" && a.url) {
          return `<img class="msg-img-thumb" src="${escapeHtml(a.url)}" alt="${escapeHtml(a.name || "图片")}" title="点击查看大图">`;
        }
        const sz = formatFileSize(a.size);
        return `<span class="msg-file-pill" title="${escapeHtml(a.name || "文件")}"><span>📄 ${escapeHtml(a.name || "文件")}</span>${sz ? `<span class="attach-chip-size">${escapeHtml(sz)}</span>` : ""}</span>`;
      }).join("");
      attHtml = `<div class="msg-attachments">${itemsHtml}</div>`;
    }
    row.innerHTML = `
      <div class="msg-user-bubble">
        ${attHtml}
        <div class="msg-body">${renderContent(m.content)}</div>
      </div>
      <div class="msg-user-meta">
        <span>${escapeHtml(timeStr)}</span>
        <button type="button" class="msg-act-btn act-copy-msg" title="复制消息">${MSG_ICONS.copy}</button>
      </div>
    `;
    row.querySelectorAll(".msg-img-thumb").forEach((img) => {
      img.addEventListener("click", () => openImageLightbox(img.src));
    });
    row.querySelector(".act-copy-msg")?.addEventListener("click", () => copyText(m.content));
    return row;
  }

  // 2. 系统消息
  if (m.sender_type === "system") {
    const row = document.createElement("article");
    row.className = "msg-system-row";
    row.textContent = `${m.content} · ${timeStr}`;
    return row;
  }

  // 3. AI 回复：无框直出 + 顶部「已完成，用时 XX秒 ⌄」折叠区 + 底部极简操作/用量/时间栏
  const block = document.createElement("article");
  block.className = "msg-ai-block";
  block.dataset.msgId = String(m.id);

  const meta = m.meta || {};
  const tokTotal = Number(meta.tokens || meta.usage?.total_tokens || 0);
  const usageBtnHtml = tokTotal > 0
    ? `<button type="button" class="msg-usage-pill act-msg-usage" title="点击查看本条消息 Token 明细">${MSG_ICONS.db}<span>用量 ${escapeHtml(formatCompactTok(tokTotal))} tok</span></button>`
    : "";

  block.innerHTML = `
    ${buildTraceHtml(m)}
    <div class="msg-body-wrap"><div class="msg-body">${renderContent(m.content)}</div></div>
    <div class="msg-actions-bar">
      <button type="button" class="msg-act-btn act-copy-msg" title="复制 Markdown 回复">${MSG_ICONS.copy}</button>
      <button type="button" class="msg-act-btn act-thumb-up" title="赞">${MSG_ICONS.up}</button>
      <button type="button" class="msg-act-btn act-thumb-down" title="踩">${MSG_ICONS.down}</button>
      <button type="button" class="msg-act-btn act-share-msg" title="复制带标题摘要">${MSG_ICONS.share}</button>
      <span class="msg-act-sep"></span>
      ${usageBtnHtml}
      <span class="msg-time-label">${escapeHtml(timeStr)}</span>
    </div>
  `;

  block.querySelector(".act-copy-msg")?.addEventListener("click", () => copyText(m.content));
  block.querySelector(".act-share-msg")?.addEventListener("click", () => {
    const title = state.selectedRun?.title ? `【${state.selectedRun.title}】\n\n` : "";
    copyText(title + m.content);
  });
  const upBtn = block.querySelector(".act-thumb-up");
  const downBtn = block.querySelector(".act-thumb-down");
  upBtn?.addEventListener("click", () => {
    const on = upBtn.classList.toggle("is-active");
    if (on) downBtn?.classList.remove("is-active");
  });
  downBtn?.addEventListener("click", () => {
    const on = downBtn.classList.toggle("is-active");
    if (on) upBtn?.classList.remove("is-active");
  });
  block.querySelector(".act-msg-usage")?.addEventListener("click", () => {
    const u = meta.usage || {};
    const parts = [`总计 ${tokTotal.toLocaleString()} tok`];
    if (u.uncached_input_tokens) parts.push(`未缓存输入 ${u.uncached_input_tokens.toLocaleString()}`);
    if (u.cached_tokens) parts.push(`缓存读取 ${u.cached_tokens.toLocaleString()}`);
    if (u.output_tokens) parts.push(`输出 ${u.output_tokens.toLocaleString()}`);
    if (u.reasoning_tokens) parts.push(`思考 ${u.reasoning_tokens.toLocaleString()}`);
    if (meta.model) parts.push(`模型 ${meta.model}`);
    showToast(parts.join(" · "), 3800);
  });
  return block;
}

export function applyFoldingIfLong(card) {
  const wrap = card.querySelector(".msg-body-wrap");
  const body = card.querySelector(".msg-body");
  if (!wrap || !body) return;
  if (body.scrollHeight > 1400) {
    wrap.classList.add("is-collapsed");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fold-btn";
    btn.textContent = "展开全文";
    btn.addEventListener("click", () => {
      const collapsed = wrap.classList.toggle("is-collapsed");
      btn.textContent = collapsed ? "展开全文" : "收起";
    });
    wrap.after(btn);
  }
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

  // 同一卡片切换新阶段/新 attempt 时轻量重置局部区域，无需整卡销毁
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

  // 按真实时间顺序增量同步每一条「思考 / 代码 / 工具」步骤（原地更新，不丢展开态）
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

  // 折叠态单行流式摘要预览：始终取时间线最后一条的实时摘要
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

  // 增量分块 Markdown 正文渲染：已闭合段落锁死不重建，仅实时渲染末尾块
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
    // 检查已闭合前缀是否一致（若发生 content_replace 则只重绘变化的后缀）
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
        // 等待 run_updated 拉回最终持久化消息后再无缝移除；兜底 1.5s 清理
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

export async function loadDetail() {
  if (!state.selectedId) return;
  const runId = state.selectedId;
  const token = state.detailToken;

  const [run, msgData] = await Promise.all([
    api(`/api/runs/${runId}`),
    api(`/api/runs/${runId}/messages?after=${state.after}`),
  ]);
  if (token !== state.detailToken || runId !== state.selectedId) return;

  const box = $("#messages");
  const scroller = $("#messages-scroll");
  const existingIds = new Set(state.messagesCache.map((x) => Number(x.id)));
  const newMsgs = (msgData.messages || []).filter(
    (m) => !existingIds.has(Number(m.id)) && !box.querySelector(`[data-msg-id="${m.id}"]`)
  );

  if (newMsgs.length > 0) {
    const emptyEl = box.querySelector(".msg-empty");
    if (emptyEl) emptyEl.remove();
    const isInitialLoad = state.after === 0 && state.messagesCache.length === 0;
    const liveCard = $("#live-stream-card");
    const replacingLive = Boolean(liveCard && (state.liveStreams[runId]?.finishing || (run.status !== "running" && run.status !== "queued")));
    if (replacingLive) {
      delete state.liveStreams[runId];
      if (liveCard) liveCard.remove();
    }
    const frag = document.createDocumentFragment();
    const appendedCards = [];
    for (const m of newMsgs) {
      existingIds.add(Number(m.id));
      state.messagesCache.push(m);
      const card = createMessageCard(m);
      if (!isInitialLoad && !replacingLive) {
        card.classList.add("msg-enter");
      }
      frag.appendChild(card);
      appendedCards.push(card);
    }
    const currentLive = $("#live-stream-card");
    if (currentLive) box.insertBefore(frag, currentLive);
    else box.appendChild(frag);
    for (const card of appendedCards) {
      applyFoldingIfLong(card);
    }
    state.after = Math.max(state.after, Number(msgData.next_after || 0));
    const hasNewUserMsg = !isInitialLoad && newMsgs.some((m) => m.sender_type === "user");
    scrollFollow.follow(isInitialLoad || hasNewUserMsg, false);
    renderTimeline();
    if (state.sidePanelOpen && state.sidePanelTab === "report") renderSidePanelReport();
  } else if (Number(msgData.next_after || 0) > state.after) {
    state.after = Number(msgData.next_after);
  } else if (state.after === 0 && !box.children.length && !state.liveStreams[runId] && !run.live_stream) {
    renderTimeline();
    box.innerHTML =
      run.status === "queued"
        ? '<div class="msg-empty">点击右上角「继续」或在下方发消息开始。</div>'
        : '<div class="msg-empty">正在等待 AI 返回第一条回复…</div>';
  }

  renderRunDetail(run);
  if (state.liveStreams[runId]) {
    renderLiveStreamCard();
  } else {
    removeLiveStreamCard();
  }
}

export async function sendAction(name) {
  if (!state.selectedId || !name) return;
  try {
    await api(`/api/runs/${state.selectedId}/actions`, {
      method: "POST",
      body: JSON.stringify({ action: name }),
    });
    await loadRuns(true);
  } catch (err) {
    showToast(err.message);
  }
}

export function getRunQueue(runId = state.selectedId) {
  if (!runId) return [];
  if (!state.messageQueues[runId]) state.messageQueues[runId] = [];
  return state.messageQueues[runId];
}

export function renderQueuedPanel() {
  const panel = $("#queued-panel");
  const listEl = $("#queued-list");
  if (!panel || !listEl) return;
  const runId = state.selectedId;
  const q = getRunQueue(runId);
  if (!q.length) {
    panel.hidden = true;
    listEl.innerHTML = "";
    return;
  }
  const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
  panel.hidden = false;
  $("#queued-title").textContent = isBusy
    ? `排队等待（${q.length} 条 · 当前回复完成后自动发出）`
    : `待发送队列（${q.length} 条）`;
  const flushBtn = $("#queued-flush-btn");
  if (flushBtn) flushBtn.hidden = Boolean(isBusy);

  listEl.innerHTML = "";
  q.forEach((item, idx) => {
    const row = document.createElement("div");
    row.className = "queued-item";
    const attBadge = item.attachments?.length ? ` [📎${item.attachments.length}]` : "";
    row.innerHTML = `
      <div class="queued-item-main">
        <span class="queued-idx">#${idx + 1}</span>
        <span class="queued-text">${escapeHtml((item.content || "") + attBadge)}</span>
      </div>
      <div class="queued-item-acts">
        <button type="button" class="queued-mini-btn act-q-now" title="插队立即发送这条消息">立即发送</button>
        <button type="button" class="queued-mini-btn act-q-del" title="从队列移除">✕</button>
      </div>
    `;
    row.querySelector(".act-q-now").addEventListener("click", async () => {
      const [picked] = q.splice(idx, 1);
      renderQueuedPanel();
      if (picked) await sendMessagePayload(picked.content, picked.attachments, true);
    });
    row.querySelector(".act-q-del").addEventListener("click", () => {
      q.splice(idx, 1);
      renderQueuedPanel();
    });
    listEl.appendChild(row);
  });
}

export async function maybeDispatchNextQueued(run) {
  if (!run || state.dispatchingQueue) return;
  if (run.status === "running" || run.status === "queued") return;
  if (run.status !== "completed" && run.status !== "waiting_user") return;
  const q = getRunQueue(run.id);
  if (!q.length || !q[0].autoDispatch) return;
  state.dispatchingQueue = true;
  const nextItem = q.shift();
  renderQueuedPanel();
  try {
    await sendMessagePayload(nextItem.content, nextItem.attachments, false);
  } finally {
    state.dispatchingQueue = false;
  }
}

export function renderSendModeToggle() {
  const btn = $("#send-mode-btn");
  const lbl = $("#send-mode-label");
  if (!btn || !lbl) return;
  const isNow = state.sendMode === "now";
  lbl.textContent = isNow ? "直接发送" : "排队等待";
  btn.classList.toggle("is-direct", isNow);
  btn.title = isNow
    ? "当前：直接发送（AI 回复中也会立即插队发送）· 点击切换为「排队等待」"
    : "当前：排队等待（AI 回复中自动排队，完成后发出；空闲时直接发出）· 点击切换为「直接发送」";
}

export function toggleSendMode() {
  state.sendMode = state.sendMode === "now" ? "queue" : "now";
  localStorage.setItem(STORAGE_SEND_MODE, state.sendMode);
  renderSendModeToggle();
  if (state.selectedRun) renderRunDetail(state.selectedRun);
  showToast(state.sendMode === "now" ? "已切换为：直接发送" : "已切换为：排队等待", 1400);
}

export function enqueueComposerMessage() {
  if (!state.selectedId) return;
  const input = $("#message");
  const rawContent = input.value.trim();
  const atts = state.attachments.slice();
  if (!rawContent && !atts.length) return;
  const content = rawContent || (atts.some((a) => a.kind === "image") ? "请查看并分析这些图片" : "请查看并分析这些文件");
  const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
  const q = getRunQueue(state.selectedId);
  q.push({ content, attachments: atts, autoDispatch: Boolean(isBusy) });
  input.value = "";
  state.attachments = [];
  renderChips($("#attach-chips"), state.attachments);
  localStorage.removeItem(STORAGE_DRAFT_PREFIX + state.selectedId);
  renderQueuedPanel();
  input.focus();
  showToast(isBusy ? `已加入排队等待（第 ${q.length} 条），当前回复完自动发出` : `已加入待发送队列（共 ${q.length} 条）`, 2000);
}

export async function sendMessagePayload(content, attachments, interrupt) {
  if (!state.selectedId) return;
  const nowBtn = $("#send-now-btn");
  if (nowBtn) nowBtn.disabled = true;
  try {
    const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
    const run = await api(`/api/runs/${state.selectedId}/messages`, {
      method: "POST",
      body: JSON.stringify({
        content,
        continue_run: true,
        interrupt: Boolean(interrupt && isBusy),
        attachments: attachments || [],
      }),
    });
    if (run.status === "queued" && !isBusy) {
      await api(`/api/runs/${state.selectedId}/actions`, {
        method: "POST",
        body: JSON.stringify({ action: "start" }),
      });
    }
    if (interrupt && isBusy) showToast("已插队直接发送", 1600);
    await loadRuns(true);
  } catch (err) {
    showToast(err.message);
  } finally {
    if (nowBtn) nowBtn.disabled = false;
    $("#message")?.focus();
  }
}

export async function submitUserMessage(explicitMode = null) {
  if (!state.selectedId) return;
  const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
  const mode = explicitMode || state.sendMode;
  // 排队等待模式下：仅在 AI 正在回复时入队；空闲时直接发送
  if (mode === "queue" && isBusy) {
    enqueueComposerMessage();
    return;
  }
  const input = $("#message");
  const rawContent = input.value.trim();
  const atts = state.attachments.slice();
  if (!rawContent && !atts.length) return;
  const content = rawContent || (atts.some((a) => a.kind === "image") ? "请查看并分析这些图片" : "请查看并分析这些文件");

  input.value = "";
  state.attachments = [];
  renderChips($("#attach-chips"), state.attachments);
  localStorage.removeItem(STORAGE_DRAFT_PREFIX + state.selectedId);
  await sendMessagePayload(content, atts, true);
}

export function saveDraft() {
  if (!state.selectedId) return;
  const val = $("#message").value;
  if (val) localStorage.setItem(STORAGE_DRAFT_PREFIX + state.selectedId, val);
  else localStorage.removeItem(STORAGE_DRAFT_PREFIX + state.selectedId);
}

export function restoreDraft(runId) {
  $("#message").value = localStorage.getItem(STORAGE_DRAFT_PREFIX + runId) || "";
}
