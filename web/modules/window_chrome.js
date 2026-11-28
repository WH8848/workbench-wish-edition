import { lazyTraceMarkdownStore } from "./chat.js";
import { renderContent } from "./markdown.js";
import { persistUiPrefs } from "./providers_ui.js";
import { $, STORAGE_LAYOUT, state } from "./state.js";
import { showToast, triggerDiscreteAnimation } from "./utils.js";

// ---- 自由拉伸各组件布局（带持久化与双击复位） ----

export const DEFAULT_LAYOUT = {
  sidebarW: 260,
  quotasH: 240,
  composerH: 64,
  homeW: 700,
  homeInputH: 76,
  settingsListW: 230,
  sidePanelW: 360,
  timelineW: 336,
  timelineH: 310,
};

export function loadLayout() {
  try {
    return { ...DEFAULT_LAYOUT, ...(JSON.parse(localStorage.getItem(STORAGE_LAYOUT) || "{}") || {}) };
  } catch {
    return { ...DEFAULT_LAYOUT };
  }
}

export function computeMaxSidePanelWidth(sidebarW) {
  const splitEl = $("#workspace-split");
  const collapsed = $("#app-shell")?.classList.contains("sidebar-collapsed");
  const splitW = (splitEl && splitEl.clientWidth > 0)
    ? splitEl.clientWidth
    : Math.max(480, window.innerWidth - (collapsed ? 0 : Number(sidebarW || DEFAULT_LAYOUT.sidebarW)));
  return Math.max(240, splitW - 360);
}

export function applyLayout(layout) {
  const root = document.documentElement.style;
  const maxSidebar = Math.max(180, Math.min(540, window.innerWidth - 420));
  const safeSidebarW = Math.round(Math.max(180, Math.min(maxSidebar, Number(layout.sidebarW || DEFAULT_LAYOUT.sidebarW))));
  const maxSidePanel = computeMaxSidePanelWidth(safeSidebarW);
  const safeSidePanelW = Math.round(Math.max(240, Math.min(maxSidePanel, Number(layout.sidePanelW || DEFAULT_LAYOUT.sidePanelW))));
  root.setProperty("--sidebar-w", `${safeSidebarW}px`);
  root.setProperty("--quotas-h", `${layout.quotasH}px`);
  root.setProperty("--composer-h", `${layout.composerH}px`);
  root.setProperty("--home-w", `${layout.homeW}px`);
  root.setProperty("--home-input-h", `${layout.homeInputH}px`);
  root.setProperty("--settings-list-w", `${layout.settingsListW}px`);
  root.setProperty("--sidepanel-w", `${safeSidePanelW}px`);
  root.setProperty("--timeline-w", `${layout.timelineW || DEFAULT_LAYOUT.timelineW}px`);
  root.setProperty("--timeline-h", `${layout.timelineH || DEFAULT_LAYOUT.timelineH}px`);
}

export function saveLayout(layout) {
  state.layout = { ...layout };
  localStorage.setItem(STORAGE_LAYOUT, JSON.stringify(state.layout));
  persistUiPrefs({ layout: state.layout });
}

export function initResizers() {
  state.layout = loadLayout();
  applyLayout(state.layout);

  function attachDrag(el, { axis, key, min, max, compute }) {
    if (!el) return;
    el.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      const startX = e.clientX;
      const startY = e.clientY;
      const startVal = state.layout[key];
      el.classList.add("is-dragging");
      document.body.classList.add(axis === "x" ? "is-resizing-col" : "is-resizing-row");

      function onMove(ev) {
        const raw = compute(startVal, ev.clientX - startX, ev.clientY - startY);
        const upper = typeof max === "function" ? max() : max;
        state.layout[key] = Math.round(Math.max(min, Math.min(upper, raw)));
        applyLayout(state.layout);
      }

      function onUp() {
        el.classList.remove("is-dragging");
        document.body.classList.remove("is-resizing-col", "is-resizing-row");
        saveLayout(state.layout);
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      }

      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });

    el.addEventListener("dblclick", () => {
      state.layout[key] = DEFAULT_LAYOUT[key];
      applyLayout(state.layout);
      saveLayout(state.layout);
      showToast("已恢复默认尺寸", 1400);
    });
  }

  // 1. 左侧边栏宽度
  attachDrag($("#resizer-sidebar"), {
    axis: "x",
    key: "sidebarW",
    min: 180,
    max: () => Math.min(540, window.innerWidth - 380),
    compute: (start, dx) => start + dx,
  });

  // 2. 左侧「用量与余额」高度（向上拖变高，向下拖变矮）
  attachDrag($("#resizer-quotas"), {
    axis: "y",
    key: "quotasH",
    min: 76,
    max: () => Math.max(160, window.innerHeight - 220),
    compute: (start, _dx, dy) => start - dy,
  });

  // 3. 对话页底部输入框高度（向上拖变高）
  attachDrag($("#resizer-composer"), {
    axis: "y",
    key: "composerH",
    min: 44,
    max: () => Math.min(380, window.innerHeight - 240),
    compute: (start, _dx, dy) => start - dy,
  });

  // 4. 主页输入盒高度（向下拖变高）
  attachDrag($("#resizer-home-height"), {
    axis: "y",
    key: "homeInputH",
    min: 54,
    max: () => Math.min(400, window.innerHeight - 260),
    compute: (start, _dx, dy) => start + dy,
  });

  // 5. 主页输入盒宽度（向右拖对称变宽）
  attachDrag($("#resizer-home-width"), {
    axis: "x",
    key: "homeW",
    min: 440,
    max: () => Math.max(520, window.innerWidth - state.layout.sidebarW - 64),
    compute: (start, dx) => start + dx * 2,
  });

  // 6. 设置弹窗左侧列表宽度
  attachDrag($("#resizer-settings"), {
    axis: "x",
    key: "settingsListW",
    min: 160,
    max: 380,
    compute: (start, dx) => start + dx,
  });

  // 7. 侧面板宽度（自动适配左右交换方向，且始终为主聊天区保留至少 360px）
  attachDrag($("#resizer-sidepanel"), {
    axis: "x",
    key: "sidePanelW",
    min: 240,
    max: () => computeMaxSidePanelWidth(state.layout.sidebarW),
    compute: (start, dx) => (state.sidePanelSide === "left" ? start + dx : start - dx),
  });

  window.addEventListener("resize", () => applyLayout(state.layout));
}


// ---- 无边框窗口控制（拖动 / 最大化 / 边缘缩放 / 侧边栏折叠） ----

export function initWindowChrome() {
  const shell = $("#app-shell");
  const expandBtn = $("#expand-sidebar-btn");
  const toggleSidebar = (collapsed) => {
    triggerDiscreteAnimation(shell, 280);
    shell.classList.toggle("sidebar-collapsed", collapsed);
    expandBtn.hidden = !collapsed;
  };

  $("#toggle-sidebar-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleSidebar(true);
  });
  expandBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleSidebar(false);
  });

  const getApi = () => window.pywebview && window.pywebview.api;

  document.querySelectorAll("[data-win-drag]").forEach((bar) => {
    bar.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest("button, input, select")) return;
      const apiObj = getApi();
      if (apiObj && apiObj.start_drag) {
        e.preventDefault();
        apiObj.start_drag();
      }
    });
    bar.addEventListener("dblclick", (e) => {
      if (e.target.closest("button, input, select")) return;
      const apiObj = getApi();
      if (apiObj && apiObj.toggle_maximize) {
        apiObj.toggle_maximize().then((isMax) => {
          $("#win-max").textContent = isMax ? "❐" : "□";
        });
      }
    });
  });

  document.querySelectorAll("[data-win-resize]").forEach((edgeEl) => {
    edgeEl.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      const apiObj = getApi();
      if (apiObj && apiObj.start_resize) {
        e.preventDefault();
        apiObj.start_resize(edgeEl.dataset.winResize);
      }
    });
  });

  $("#win-min")?.addEventListener("click", () => getApi()?.minimize?.());
  $("#win-max")?.addEventListener("click", () => {
    const apiObj = getApi();
    if (apiObj && apiObj.toggle_maximize) {
      apiObj.toggle_maximize().then((isMax) => {
        $("#win-max").textContent = isMax ? "❐" : "□";
      });
    }
  });
  $("#win-close")?.addEventListener("click", () => getApi()?.close?.());
}

// ---- 弹窗自由拖动位置 & 边缘拖拽缩放 ----

export function initDraggableModals() {
  const resetModalPosition = (dlg) => {
    dlg.style.margin = "";
    dlg.style.left = "";
    dlg.style.top = "";
    dlg.style.right = "";
    dlg.style.bottom = "";
  };

  const resetModalSize = (dlg) => {
    dlg.style.width = "";
    dlg.style.height = "";
  };

  const anchorModalAtCurrentRect = (dlg) => {
    const rect = dlg.getBoundingClientRect();
    dlg.style.margin = "0";
    dlg.style.left = `${rect.left}px`;
    dlg.style.top = `${rect.top}px`;
    dlg.style.right = "auto";
    dlg.style.bottom = "auto";
    return rect;
  };

  document.querySelectorAll("dialog.modal").forEach((dlg) => {
    const header = dlg.querySelector(".modal-header");
    if (header) {
      header.title = "按住拖动弹窗位置，双击恢复居中";
      header.addEventListener("mousedown", (e) => {
        if (e.button !== 0 || e.target.closest("button, input, select, textarea, a")) return;
        e.preventDefault();
        const rect = anchorModalAtCurrentRect(dlg);
        const startX = e.clientX;
        const startY = e.clientY;
        const startLeft = rect.left;
        const startTop = rect.top;
        document.body.classList.add("is-dragging-modal");

        const onMove = (ev) => {
          const maxLeft = Math.max(8, window.innerWidth - rect.width - 8);
          const maxTop = Math.max(8, window.innerHeight - 56);
          const nextLeft = Math.max(8, Math.min(maxLeft, startLeft + (ev.clientX - startX)));
          const nextTop = Math.max(8, Math.min(maxTop, startTop + (ev.clientY - startY)));
          dlg.style.left = `${Math.round(nextLeft)}px`;
          dlg.style.top = `${Math.round(nextTop)}px`;
        };

        const onUp = () => {
          document.body.classList.remove("is-dragging-modal");
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
        };

        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      header.addEventListener("dblclick", (e) => {
        if (e.target.closest("button, input, select, textarea, a")) return;
        resetModalPosition(dlg);
        showToast("弹窗已恢复居中", 1200);
      });
    }

    // 边缘与右下角拖拽调整弹窗大小
    const edges = [
      { cls: "modal-resize-e", dir: "e", bodyCls: "is-resizing-col", title: "拖动调整弹窗宽度" },
      { cls: "modal-resize-s", dir: "s", bodyCls: "is-resizing-row", title: "拖动调整弹窗高度" },
      { cls: "modal-resize-se", dir: "se", bodyCls: "is-resizing-nwse", title: "拖动调整弹窗大小，双击恢复默认" },
    ];
    edges.forEach(({ cls, dir, bodyCls, title }) => {
      const handle = document.createElement("div");
      handle.className = cls;
      handle.title = title;
      dlg.appendChild(handle);

      handle.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        const rect = anchorModalAtCurrentRect(dlg);
        const startX = e.clientX;
        const startY = e.clientY;
        const minW = dlg.classList.contains("modal-lg") ? 560 : 380;
        const minH = 260;
        document.body.classList.add(bodyCls);

        const onMove = (ev) => {
          if (dir === "e" || dir === "se") {
            const maxW = Math.max(minW, window.innerWidth - rect.left - 8);
            const nextW = Math.max(minW, Math.min(maxW, rect.width + (ev.clientX - startX)));
            dlg.style.width = `${Math.round(nextW)}px`;
          }
          if (dir === "s" || dir === "se") {
            const maxH = Math.max(minH, window.innerHeight - rect.top - 8);
            const nextH = Math.max(minH, Math.min(maxH, rect.height + (ev.clientY - startY)));
            dlg.style.height = `${Math.round(nextH)}px`;
          }
        };

        const onUp = () => {
          document.body.classList.remove(bodyCls);
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
        };

        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      handle.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        resetModalSize(dlg);
        resetModalPosition(dlg);
        showToast("弹窗已恢复默认大小与位置", 1400);
      });
    });

    dlg.addEventListener("close", () => {
      resetModalPosition(dlg);
    });
  });
}

export function initLazyTraceDisclosure() {
  const box = $("#messages");
  if (!box || box._lazyTraceBound) return;
  box._lazyTraceBound = true;
  // details 的 toggle 事件不冒泡，使用捕获阶段按需渲染被展开的那一条思考正文
  box.addEventListener("toggle", (e) => {
    const det = e.target;
    if (!(det instanceof HTMLDetailsElement) || !det.open) return;
    const tid = det.dataset.lazyMd;
    if (!tid) return;
    const body = det.querySelector(".trace-step-body");
    const raw = lazyTraceMarkdownStore.get(tid);
    if (body && typeof raw === "string") {
      body.innerHTML = renderContent(raw);
    }
    delete det.dataset.lazyMd;
    lazyTraceMarkdownStore.delete(tid);
  }, true);
}
