import { $, state } from "./state.js";
import { escapeHtml, showToast } from "./utils.js";
import { DEFAULT_LAYOUT, applyLayout, saveLayout } from "./window_chrome.js";

// ---- 对话视窗（左侧圆点导航 + 悬停/固定可拉伸跳转视窗） ----

export const WEEKDAYS_ZH = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

export function formatHHMM(iso) {
  if (!iso) return "--:--";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--:--";
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatTimelineHeaderRange(items) {
  if (!items.length) return "";
  const first = new Date(items[0].created_at);
  const last = new Date(items[items.length - 1].created_at);
  if (Number.isNaN(first.getTime())) return "";
  const datePart = `${first.getMonth() + 1}月${first.getDate()}日${WEEKDAYS_ZH[first.getDay()]}`;
  const startHM = formatHHMM(items[0].created_at);
  const endHM = formatHHMM(items[items.length - 1].created_at);
  return startHM === endHM ? `${datePart}, ${startHM}` : `${datePart}, ${startHM} – ${endHM}`;
}

export function buildTimelineItems() {
  const msgs = state.messagesCache || [];
  const userMsgs = msgs.filter((m) => m.sender_type === "user");
  const source = (state.selectedRun?.mode === "collaboration" && userMsgs.length <= 1)
    ? msgs.filter((m) => m.sender_type === "user" || m.sender_type === "model")
    : userMsgs;

  return source.map((m, idx) => {
    const raw = String(m.content || "").replace(/\s+/g, " ").trim();
    const atts = Array.isArray(m.meta?.attachments) ? m.meta.attachments : [];
    let suffix = "";
    if (atts.length) {
      const imgN = atts.filter((a) => a.kind === "image").length;
      const fileN = atts.length - imgN;
      const parts = [];
      if (imgN) parts.push(`${imgN} 张图片`);
      if (fileN) parts.push(`${fileN} 个文件`);
      suffix = ` (${parts.join("，")})`;
    }
    const prefix = m.sender_type === "model" && m.meta?.role ? `[${m.meta.role}] ` : "";

    // 找到该轮紧随其后的 AI 回复摘要（用于悬停单点时展示图二风格的预览卡）
    let replyPreview = "";
    if (m.sender_type === "user") {
      const msgPos = msgs.findIndex((x) => x.id === m.id);
      if (msgPos !== -1) {
        for (let j = msgPos + 1; j < msgs.length; j++) {
          if (msgs[j].sender_type === "user") break;
          if (msgs[j].sender_type === "model") {
            replyPreview = String(msgs[j].content || "").replace(/[#*`>]/g, "").replace(/\s+/g, " ").trim();
            break;
          }
        }
      }
    }

    return {
      id: m.id,
      index: idx + 1,
      total: source.length,
      created_at: m.created_at,
      time: formatHHMM(m.created_at),
      text: `${prefix}${raw || "附件消息"}${suffix}`,
      reply: replyPreview,
    };
  });
}

export function positionTimelinePopoverParallel(anchorEl) {
  const pop = $("#timeline-popover");
  const stage = $(".messages-stage");
  if (!pop || !stage || !anchorEl) return;
  if (pop.dataset.userDragged === "1") return;
  const stageRect = stage.getBoundingClientRect();
  const aRect = anchorEl.getBoundingClientRect();
  const popH = pop.offsetHeight || 140;
  const anchorCenterY = (aRect.top - stageRect.top) + aRect.height / 2;
  let top = Math.round(anchorCenterY - popH / 2);
  top = Math.max(10, Math.min(Math.max(10, stageRect.height - popH - 10), top));
  pop.style.top = `${top}px`;
}

export function showTimelineAll(anchorEl) {
  const pop = $("#timeline-popover");
  if (!pop || !state.timelineItems.length) return;
  clearTimeout(state.timelineHideTimer);
  state.timelineMode = "all";
  state.timelineHoveredId = "all";
  pop.classList.remove("is-single");
  $("#tl-all-view").hidden = false;
  $("#tl-single-view").hidden = true;
  pop.hidden = false;
  document.querySelectorAll("#timeline-rail .tl-dot").forEach((d) => {
    d.classList.toggle("is-hovered", d.dataset.role === "overview");
  });
  positionTimelinePopoverParallel(anchorEl || $("#timeline-rail .tl-dot.is-overview"));
}

export function showTimelineSingle(item, anchorEl) {
  const pop = $("#timeline-popover");
  if (!pop || !item) return;
  clearTimeout(state.timelineHideTimer);
  state.timelineMode = "single";
  state.timelineHoveredId = item.id;
  pop.classList.add("is-single");
  $("#tl-all-view").hidden = true;
  $("#tl-single-view").hidden = false;
  $("#tl-single-prompt").textContent = item.text;
  const replyEl = $("#tl-single-reply");
  replyEl.textContent = item.reply || "（等待或暂无助手回复）";
  $("#tl-single-idx").textContent = `${item.index} / ${item.total}`;
  $("#tl-single-time").textContent = item.time;
  pop.hidden = false;
  document.querySelectorAll("#timeline-rail .tl-dot").forEach((d) => {
    d.classList.toggle("is-hovered", Number(d.dataset.msgId) === Number(item.id));
  });
  positionTimelinePopoverParallel(anchorEl);
}

export function jumpToTimelineMessage(msgId) {
  const target = document.querySelector(`#messages [data-msg-id="${msgId}"]`);
  if (!target) return;
  target.scrollIntoView({ behavior: "smooth", block: "start" });
  target.classList.remove("msg-jump-flash");
  void target.offsetWidth;
  target.classList.add("msg-jump-flash");
  setTimelineActive(msgId);
}

export function setTimelineActive(msgId) {
  state.timelineActiveId = msgId;
  document.querySelectorAll("#timeline-rail .tl-dot[data-msg-id]").forEach((dot) => {
    dot.classList.toggle("is-active", Number(dot.dataset.msgId) === Number(msgId));
  });
  document.querySelectorAll("#tl-list .tl-row").forEach((row) => {
    row.classList.toggle("is-active", Number(row.dataset.msgId) === Number(msgId));
  });
}

export function syncTimelineActiveOnScroll() {
  const items = state.timelineItems;
  if (!items.length) return;
  const scroller = $("#messages-scroll");
  if (!scroller) return;
  const topEdge = scroller.getBoundingClientRect().top + 48;
  let activeId = items[0].id;
  for (const it of items) {
    const el = document.querySelector(`#messages [data-msg-id="${it.id}"]`);
    if (!el) continue;
    if (el.getBoundingClientRect().top <= topEdge) activeId = it.id;
    else break;
  }
  if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 24) {
    activeId = items[items.length - 1].id;
  }
  if (activeId !== state.timelineActiveId) setTimelineActive(activeId);
}

export function renderTimeline() {
  const rail = $("#timeline-rail");
  const pop = $("#timeline-popover");
  const listEl = $("#tl-list");
  if (!rail || !pop || !listEl) return;

  const items = buildTimelineItems();
  state.timelineItems = items;
  if (!items.length) {
    rail.hidden = true;
    pop.hidden = true;
    rail.innerHTML = "";
    listEl.innerHTML = "";
    return;
  }

  rail.hidden = false;
  $("#tl-date-range").textContent = formatTimelineHeaderRange(items);
  $("#tl-turn-count").textContent = `${items.length} 轮对话`;

  rail.innerHTML = "";
  listEl.innerHTML = "";
  const latestId = items[items.length - 1].id;

  // 1. 最顶部专用竖胶囊：悬停显示全部对话总览视窗
  const overviewDot = document.createElement("button");
  overviewDot.type = "button";
  overviewDot.className = "tl-dot is-overview";
  overviewDot.dataset.role = "overview";
  overviewDot.title = "悬停查看全部对话目录";
  overviewDot.addEventListener("mouseenter", () => showTimelineAll(overviewDot));
  overviewDot.addEventListener("click", (e) => {
    e.stopPropagation();
    showTimelineAll(overviewDot);
  });
  rail.appendChild(overviewDot);

  // 2. 下方每一轮独立圆点：悬停平行显示该轮问答预览卡，点击直接跳转
  items.forEach((it) => {
    const dot = document.createElement("button");
    dot.type = "button";
    dot.className = "tl-dot" + (it.id === latestId ? " is-latest" : "");
    dot.dataset.msgId = String(it.id);
    dot.addEventListener("mouseenter", () => {
      if (state.timelinePinned && state.timelineMode === "all") return;
      showTimelineSingle(it, dot);
    });
    dot.addEventListener("click", (e) => {
      e.stopPropagation();
      jumpToTimelineMessage(it.id);
    });
    rail.appendChild(dot);

    const row = document.createElement("button");
    row.type = "button";
    row.className = "tl-row";
    row.dataset.msgId = String(it.id);
    row.innerHTML = `<span class="tl-row-time">${escapeHtml(it.time)}</span><span class="tl-row-text">${escapeHtml(it.text)}</span>`;
    row.addEventListener("click", () => {
      jumpToTimelineMessage(it.id);
      if (!state.timelinePinned) pop.hidden = true;
    });
    listEl.appendChild(row);
  });

  syncTimelineActiveOnScroll();
}

export function initTimelineWindow() {
  const rail = $("#timeline-rail");
  const pop = $("#timeline-popover");
  const scroller = $("#messages-scroll");
  const pinBtn = $("#tl-pin-btn");
  const singleView = $("#tl-single-view");
  if (!rail || !pop) return;

  const scheduleClose = () => {
    if (state.timelinePinned || state.timelineResizing || state.timelineDragging) return;
    clearTimeout(state.timelineHideTimer);
    state.timelineHideTimer = setTimeout(() => {
      if (!state.timelinePinned && !state.timelineResizing && !state.timelineDragging) {
        pop.hidden = true;
        document.querySelectorAll("#timeline-rail .tl-dot.is-hovered").forEach((d) => d.classList.remove("is-hovered"));
      }
    }, 220);
  };

  rail.addEventListener("mouseleave", scheduleClose);
  pop.addEventListener("mouseenter", () => clearTimeout(state.timelineHideTimer));
  pop.addEventListener("mouseleave", scheduleClose);

  singleView?.addEventListener("click", () => {
    if (state.timelineHoveredId && state.timelineHoveredId !== "all") {
      jumpToTimelineMessage(state.timelineHoveredId);
      if (!state.timelinePinned) pop.hidden = true;
    }
  });

  pinBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    state.timelinePinned = !state.timelinePinned;
    pinBtn.classList.toggle("is-pinned", state.timelinePinned);
    pinBtn.title = state.timelinePinned ? "取消固定视窗" : "固定视窗（滚动对话时不自动收起）";
    showToast(state.timelinePinned ? "总览视窗已固定" : "已取消固定视窗", 1300);
  });

  scroller?.addEventListener("scroll", () => syncTimelineActiveOnScroll(), { passive: true });

  // 可拉伸视窗大小（右侧、底边、右下角）
  pop.querySelectorAll("[data-tl-resize]").forEach((handle) => {
    const dir = handle.dataset.tlResize;
    const bodyCls = dir === "e" ? "is-resizing-col" : dir === "s" ? "is-resizing-row" : "is-resizing-nwse";

    handle.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      clearTimeout(state.timelineHideTimer);
      state.timelineResizing = true;
      document.body.classList.add(bodyCls);

      const stage = $(".messages-stage");
      const stageRect = stage.getBoundingClientRect();
      const rect = pop.getBoundingClientRect();
      const startX = e.clientX;
      const startY = e.clientY;

      const onMove = (ev) => {
        if (dir === "e" || dir === "se") {
          const maxW = Math.max(260, stageRect.width - 48);
          const nextW = Math.round(Math.max(240, Math.min(maxW, rect.width + (ev.clientX - startX))));
          state.layout.timelineW = nextW;
        }
        if (dir === "s" || dir === "se") {
          const maxH = Math.max(180, stageRect.height - 28);
          const nextH = Math.round(Math.max(150, Math.min(maxH, rect.height + (ev.clientY - startY))));
          state.layout.timelineH = nextH;
        }
        applyLayout(state.layout);
      };

      const onUp = () => {
        state.timelineResizing = false;
        document.body.classList.remove(bodyCls);
        saveLayout(state.layout);
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };

      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });

    handle.addEventListener("dblclick", (e) => {
      e.stopPropagation();
      state.layout.timelineW = DEFAULT_LAYOUT.timelineW;
      state.layout.timelineH = DEFAULT_LAYOUT.timelineH;
      applyLayout(state.layout);
      saveLayout(state.layout);
      showToast("视窗已恢复默认大小", 1300);
    });
  });
}
