import { lazyTraceMarkdownStore, renderChips } from "./chat.js";
import { renderContent } from "./markdown.js";
import { attachLocalPaths } from "./modals.js";
import { persistUiPrefs } from "./providers_ui.js";
import { $, STORAGE_LAYOUT, state } from "./state.js";
import { api, copyText, showToast, triggerDiscreteAnimation } from "./utils.js";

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

// ---- 全站悬浮窗口 / 悬浮卡片 / 右键菜单 / 命令面板 / 灯箱图片自由拖动 ----

export function makeFloatingDraggable(el, options = {}) {
  if (!el || el._floatingDragBound) return;
  el._floatingDragBound = true;

  const {
    handleSelector = null,
    ignoreSelector = "input, textarea, select, option, [data-tl-resize], [data-win-resize]",
    allowOnButtons = false,
    threshold = 4,
    mode = "fixed", // "fixed" | "parent" | "translate"
    parentEl = null,
    resetOnDblClickSelector = null,
    onDragStart = null,
    onDragMove = null,
    onDragEnd = null,
    onReset = null,
  } = options;

  let tx = 0;
  let ty = 0;

  // 拖动结束后短暂在捕获阶段拦截紧随其后的那一次 click，防止误触菜单项或触发外部点击关闭
  const swallowNextClick = () => {
    const handler = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
    };
    window.addEventListener("click", handler, true);
    setTimeout(() => window.removeEventListener("click", handler, true), 120);
  };

  el.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    if (handleSelector && !e.target.closest(handleSelector)) return;
    const effIgnore = allowOnButtons
      ? ignoreSelector
      : `${ignoreSelector}, button, a, summary`;
    if (effIgnore && e.target.closest(effIgnore)) return;

    const startX = e.clientX;
    const startY = e.clientY;
    let dragging = false;
    let startLeft = 0;
    let startTop = 0;
    let elW = 0;
    let elH = 0;
    let parentRect = null;
    let origTx = tx;
    let origTy = ty;

    const startDragNow = () => {
      dragging = true;
      el.classList.add("is-dragging-floating");
      document.body.classList.add("is-dragging-modal");

      const rect = el.getBoundingClientRect();
      elW = rect.width || el.offsetWidth || 160;
      elH = rect.height || el.offsetHeight || 80;

      if (mode === "translate") {
        const curT = el.style.transform || "";
        const m = curT.match(/translate\(\s*([-\d.]+)px\s*,\s*([-\d.]+)px\s*\)/);
        tx = m ? parseFloat(m[1]) : 0;
        ty = m ? parseFloat(m[2]) : 0;
        origTx = tx;
        origTy = ty;
      } else if (mode === "parent") {
        const host = parentEl || el.offsetParent || el.parentElement;
        parentRect = host ? host.getBoundingClientRect() : { left: 0, top: 0, width: window.innerWidth, height: window.innerHeight };
        startLeft = rect.left - parentRect.left;
        startTop = rect.top - parentRect.top;
        el.style.left = `${Math.round(startLeft)}px`;
        el.style.top = `${Math.round(startTop)}px`;
        el.style.right = "auto";
        el.style.bottom = "auto";
      } else {
        startLeft = rect.left;
        startTop = rect.top;
        el.style.position = "fixed";
        el.style.margin = "0";
        el.style.left = `${Math.round(startLeft)}px`;
        el.style.top = `${Math.round(startTop)}px`;
        el.style.right = "auto";
        el.style.bottom = "auto";
      }
      if (typeof onDragStart === "function") onDragStart(el, rect);
    };

    const onMove = (ev) => {
      const dx = ev.clientX - startX;
      const dy = ev.clientY - startY;
      if (!dragging) {
        if (Math.hypot(dx, dy) < threshold) return;
        startDragNow();
      }
      ev.preventDefault();

      if (mode === "translate") {
        tx = Math.round(origTx + dx);
        ty = Math.round(origTy + dy);
        el.style.transform = `translate(${tx}px, ${ty}px)`;
        if (typeof onDragMove === "function") onDragMove(el, dx, dy);
        return;
      }

      if (mode === "parent" && parentRect) {
        const maxL = Math.max(8, parentRect.width - Math.min(elW, 80) - 8);
        const maxT = Math.max(8, parentRect.height - Math.min(elH, 60) - 8);
        const minL = Math.min(8, -(elW - 80));
        const nextL = Math.round(Math.max(minL, Math.min(maxL, startLeft + dx)));
        const nextT = Math.round(Math.max(8, Math.min(maxT, startTop + dy)));
        el.style.left = `${nextL}px`;
        el.style.top = `${nextT}px`;
        if (typeof onDragMove === "function") onDragMove(el, nextL - startLeft, nextT - startTop);
        return;
      }

      const maxL = Math.max(8, window.innerWidth - Math.min(elW, 80) - 8);
      const maxT = Math.max(8, window.innerHeight - Math.min(elH, 48) - 8);
      const minL = Math.min(8, -(elW - 80));
      const nextL = Math.round(Math.max(minL, Math.min(maxL, startLeft + dx)));
      const nextT = Math.round(Math.max(8, Math.min(maxT, startTop + dy)));
      el.style.left = `${nextL}px`;
      el.style.top = `${nextT}px`;
      if (typeof onDragMove === "function") onDragMove(el, nextL - startLeft, nextT - startTop);
    };

    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      if (dragging) {
        el.classList.remove("is-dragging-floating");
        document.body.classList.remove("is-dragging-modal");
        el.dataset.userDragged = "1";
        swallowNextClick();
        if (typeof onDragEnd === "function") onDragEnd(el);
      }
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });

  if (resetOnDblClickSelector) {
    el.addEventListener("dblclick", (e) => {
      if (!e.target.closest(resetOnDblClickSelector)) return;
      if (e.target.closest("input, textarea, select, button, a")) return;
      delete el.dataset.userDragged;
      if (mode === "translate") {
        tx = 0;
        ty = 0;
        el.style.transform = "";
      } else {
        el.style.position = "";
        el.style.margin = "";
        el.style.left = "";
        el.style.top = "";
        el.style.right = "";
        el.style.bottom = "";
      }
      if (typeof onReset === "function") onReset(el);
      showToast("悬浮窗已恢复默认位置", 1200);
    });
  }
}

export function initDraggableFloatings() {
  // 1. Ctrl+K 全局快捷命令面板（按住头部非输入区或底部提示栏拖动，双击恢复居中）
  const cmdPalette = $("#cmd-palette");
  if (cmdPalette) {
    makeFloatingDraggable(cmdPalette, {
      handleSelector: ".cmd-palette-head, .cmd-palette-foot",
      resetOnDblClickSelector: ".cmd-palette-head, .cmd-palette-foot",
      threshold: 3,
    });
  }

  // 2. 模型选择悬浮菜单 & 思考强度二级菜单（拖动主菜单时联动二级菜单）
  const modelPop = $("#model-popover");
  const effortPop = $("#effort-submenu");
  if (modelPop) {
    let effortStart = null;
    makeFloatingDraggable(modelPop, {
      allowOnButtons: true,
      threshold: 5,
      onDragStart: () => {
        if (effortPop && !effortPop.hidden) {
          const r = effortPop.getBoundingClientRect();
          effortStart = { left: r.left, top: r.top };
        } else {
          effortStart = null;
        }
      },
      onDragMove: (_el, dx, dy) => {
        if (effortPop && !effortPop.hidden && effortStart) {
          const ew = effortPop.offsetWidth || 176;
          const eh = effortPop.offsetHeight || 120;
          const nl = Math.round(Math.max(8, Math.min(window.innerWidth - ew - 8, effortStart.left + dx)));
          const nt = Math.round(Math.max(8, Math.min(window.innerHeight - eh - 8, effortStart.top + dy)));
          effortPop.style.left = `${nl}px`;
          effortPop.style.top = `${nt}px`;
        }
      },
      onDragEnd: () => { effortStart = null; },
    });
  }
  if (effortPop) {
    makeFloatingDraggable(effortPop, { allowOnButtons: true, threshold: 5 });
  }

  // 3. 四阶段分工悬浮配置面板
  const collabPop = $("#collab-stages-popover");
  if (collabPop) {
    makeFloatingDraggable(collabPop, { allowOnButtons: true, threshold: 5 });
  }

  // 4. 底部会话统计 / Token 用量 / 上下文悬浮详情卡
  const statsPop = $("#stats-popover");
  if (statsPop) {
    makeFloatingDraggable(statsPop, { allowOnButtons: true, threshold: 4 });
  }

  // 5. 权限模式悬浮选择菜单
  const permPop = $("#permission-popover");
  if (permPop) {
    makeFloatingDraggable(permPop, { allowOnButtons: true, threshold: 5 });
  }

  // 6. 右键上下文菜单（项目菜单、会话菜单及二级菜单）
  ["#project-menu", "#run-menu", "#run-submenu"].forEach((sel) => {
    const el = $(sel);
    if (el) makeFloatingDraggable(el, { allowOnButtons: true, threshold: 5 });
  });

  // 7. 对话总览 / 单轮预览悬浮视窗（拖动时防止自动收起，双击标题栏恢复贴边）
  const tlPop = $("#timeline-popover");
  if (tlPop) {
    makeFloatingDraggable(tlPop, {
      mode: "parent",
      parentEl: $(".messages-stage"),
      handleSelector: ".tl-head, .tl-single-view",
      resetOnDblClickSelector: ".tl-head",
      threshold: 4,
      onDragStart: () => {
        state.timelineDragging = true;
        clearTimeout(state.timelineHideTimer);
      },
      onDragEnd: () => {
        state.timelineDragging = false;
      },
    });
  }

  // 8. 大图灯箱图片自由拖拽平移（双击还原居中）
  const lbPic = $("#img-lightbox-pic");
  if (lbPic) {
    makeFloatingDraggable(lbPic, {
      mode: "translate",
      allowOnButtons: true,
      threshold: 4,
      resetOnDblClickSelector: "#img-lightbox-pic",
    });
  }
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

// ---- 全局输入栏右键上下文菜单（剪切 / 复制 / 粘贴 / 另存为 / 全部选择） ----

export function initInputContextMenu() {
  if (document._inputCtxMenuBound) return;
  document._inputCtxMenuBound = true;

  const menu = document.createElement("div");
  menu.id = "input-ctx-menu";
  menu.className = "input-ctx-menu";
  menu.setAttribute("role", "menu");
  menu.hidden = true;
  menu.innerHTML = `
    <button type="button" class="input-ctx-item" data-act="cut" role="menuitem">
      <svg class="input-ctx-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <circle cx="4.5" cy="11.8" r="1.8" stroke="currentColor" stroke-width="1.25"/>
        <circle cx="11.5" cy="11.8" r="1.8" stroke="currentColor" stroke-width="1.25"/>
        <path d="M5.6 10.3 11.4 2.6M10.4 10.3 4.6 2.6" stroke="currentColor" stroke-width="1.25" stroke-linecap="round"/>
      </svg>
      <span>剪切</span>
    </button>
    <button type="button" class="input-ctx-item" data-act="copy" role="menuitem">
      <svg class="input-ctx-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <rect x="5.2" y="5.2" width="7.6" height="7.6" rx="1.6" stroke="currentColor" stroke-width="1.25"/>
        <path d="M10.8 5.2V3.8A1.6 1.6 0 0 0 9.2 2.2H3.8A1.6 1.6 0 0 0 2.2 3.8v5.4a1.6 1.6 0 0 0 1.6 1.6h1.4" stroke="currentColor" stroke-width="1.25"/>
      </svg>
      <span>复制</span>
    </button>
    <button type="button" class="input-ctx-item" data-act="paste" role="menuitem">
      <svg class="input-ctx-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <rect x="3.2" y="3.2" width="9.6" height="10.6" rx="1.6" stroke="currentColor" stroke-width="1.25"/>
        <path d="M5.8 3.2V2.6A.9.9 0 0 1 6.7 1.7h2.6a.9.9 0 0 1 .9.9v.6M5.6 7h4.8M5.6 9.8h3.4" stroke="currentColor" stroke-width="1.25" stroke-linecap="round"/>
      </svg>
      <span>粘贴</span>
    </button>
    <button type="button" class="input-ctx-item" data-act="save_as" role="menuitem">
      <svg class="input-ctx-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path d="M8 2.4v7.4m0 0-2.6-2.6M8 9.8l2.6-2.6M3 11.8v1.2a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1v-1.2" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <span>另存为</span>
    </button>
    <button type="button" class="input-ctx-item" data-act="select_all" role="menuitem">
      <svg class="input-ctx-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <circle cx="8" cy="8" r="5.6" stroke="currentColor" stroke-width="1.25"/>
        <path d="m5.6 8.1 1.6 1.6 3.3-3.4" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <span>全部选择</span>
    </button>
  `;
  document.body.appendChild(menu);
  makeFloatingDraggable(menu, { allowOnButtons: true, threshold: 5 });

  let activeTarget = null;
  let savedSel = { start: 0, end: 0 };
  let lastClipInfo = null;
  let menuOpenSeq = 0;

  const isEditableField = (el) => {
    if (!el) return false;
    if (el.tagName === "TEXTAREA") return !el.disabled;
    if (el.tagName === "INPUT") {
      const t = String(el.type || "text").toLowerCase();
      return !el.disabled && ["text", "search", "url", "email", "password", "tel", "number"].includes(t);
    }
    return false;
  };

  const getComposerAttachmentTarget = (el) => {
    if (!el) return null;
    if (el.id === "home-input") return { arr: state.homeAttachments, box: $("#home-attach-chips") };
    if (el.id === "message") return { arr: state.attachments, box: $("#attach-chips") };
    return null;
  };

  const closeMenu = () => {
    menu.hidden = true;
    activeTarget = null;
    lastClipInfo = null;
  };

  const replaceRange = (el, start, end, text) => {
    const val = String(el.value || "");
    const next = val.slice(0, start) + text + val.slice(end);
    el.value = next;
    const caret = start + text.length;
    try {
      el.setSelectionRange(caret, caret);
    } catch (_) {}
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  };

  const inspectClipboard = async () => {
    try {
      const info = await api("/api/system/clipboard-info");
      if (info && typeof info === "object") return info;
    } catch (_) {}
    // 非 Windows 或接口不可用时的浏览器 API 回退
    const out = { has_text: false, has_files: false, has_image: false, text: "", files: [] };
    try {
      if (navigator.clipboard && typeof navigator.clipboard.readText === "function") {
        const txt = await navigator.clipboard.readText();
        if (txt) {
          out.has_text = true;
          out.text = txt;
        }
      }
    } catch (_) {}
    return out;
  };

  // 阻止 mousedown 抢走输入框焦点与当前选区
  menu.addEventListener("mousedown", (e) => e.preventDefault());

  menu.addEventListener("click", async (e) => {
    const btn = e.target.closest(".input-ctx-item[data-act]");
    if (!btn || btn.disabled || !activeTarget) return;
    const target = activeTarget;
    const act = btn.dataset.act;
    const start = savedSel.start;
    const end = savedSel.end;
    const val = String(target.value || "");
    const selected = val.slice(start, end);
    const clipSnap = lastClipInfo;
    closeMenu();
    target.focus();

    if (act === "copy") {
      if (selected) copyText(selected);
    } else if (act === "cut") {
      if (selected && !target.readOnly) {
        copyText(selected);
        replaceRange(target, start, end, "");
      }
    } else if (act === "paste") {
      if (target.readOnly) return;
      const clip = clipSnap || (await inspectClipboard());
      const attTarget = getComposerAttachmentTarget(target);
      if (attTarget && clip.has_files && Array.isArray(clip.files) && clip.files.length) {
        await attachLocalPaths(clip.files, attTarget.arr, attTarget.box);
      } else if (attTarget && clip.has_image) {
        try {
          const res = await api("/api/system/clipboard-save-image", { method: "POST", body: "{}" });
          if (res.attachment) {
            attTarget.arr.push(res.attachment);
            renderChips(attTarget.box, attTarget.arr);
            showToast("已粘贴剪贴板图片", 1500);
          }
        } catch (err) {
          showToast(`粘贴图片失败：${err.message}`, 2600);
        }
      } else if (clip.has_text && clip.text) {
        replaceRange(target, start, end, clip.text);
      } else {
        showToast("剪贴板暂无可粘贴内容", 1600);
      }
    } else if (act === "save_as") {
      const out = selected || val;
      if (!out.trim()) return;
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
      const initDir = state.selectedRun?.workspace_dir || state.defaultWorkspace || "";
      try {
        const res = await api("/api/system/save-text-as", {
          method: "POST",
          body: JSON.stringify({ content: out, default_name: `note-${stamp}.txt`, initial_dir: initDir }),
        });
        if (res.saved && res.path) {
          showToast(`已保存至：${res.path}`, 3200);
        }
      } catch (err) {
        showToast(`另存为失败：${err.message}`, 3000);
      }
    } else if (act === "select_all") {
      if (typeof target.select === "function") target.select();
    }
  });

  document.addEventListener("contextmenu", (e) => {
    const target = e.target?.closest?.("textarea, input");
    if (!isEditableField(target)) {
      closeMenu();
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    activeTarget = target;
    lastClipInfo = null;
    const seq = ++menuOpenSeq;
    target.focus();
    const start = typeof target.selectionStart === "number" ? target.selectionStart : 0;
    const end = typeof target.selectionEnd === "number" ? target.selectionEnd : 0;
    savedSel = { start, end };

    const val = String(target.value || "");
    const hasSel = end > start;
    const hasVal = val.length > 0;
    const isReadOnly = Boolean(target.readOnly);
    const supportsAttachments = Boolean(getComposerAttachmentTarget(target));

    const setDisabled = (act, flag) => {
      const btn = menu.querySelector(`.input-ctx-item[data-act="${act}"]`);
      if (btn) btn.disabled = Boolean(flag);
    };
    setDisabled("cut", !hasSel || isReadOnly);
    setDisabled("copy", !hasSel);
    // 先置灰，实时检测剪贴板确有内容再点亮（空剪贴板不常亮）
    const pasteBtn = menu.querySelector('.input-ctx-item[data-act="paste"]');
    const pasteLabel = pasteBtn?.querySelector("span");
    if (pasteBtn) pasteBtn.disabled = true;
    if (pasteLabel) pasteLabel.textContent = "粘贴";
    setDisabled("save_as", !hasVal);
    setDisabled("select_all", !hasVal);

    if (!isReadOnly) {
      inspectClipboard().then((info) => {
        if (seq !== menuOpenSeq || menu.hidden) return;
        lastClipInfo = info;
        const canPaste = supportsAttachments
          ? Boolean(info.has_files || info.has_image || info.has_text)
          : Boolean(info.has_text);
        if (pasteBtn) pasteBtn.disabled = !canPaste;
        if (pasteLabel) {
          if (supportsAttachments && info.has_files) pasteLabel.textContent = `粘贴文件 (${info.files.length})`;
          else if (supportsAttachments && info.has_image) pasteLabel.textContent = "粘贴图片";
          else pasteLabel.textContent = "粘贴";
        }
      }).catch(() => {});
    }

    // 若输入框位于原生 <dialog open> 内，挂载到 dialog 内部以确保浮于 top-layer 之上
    const host = target.closest("dialog[open]") || document.body;
    if (menu.parentElement !== host) host.appendChild(menu);

    menu.hidden = false;
    const rect = menu.getBoundingClientRect();
    const w = rect.width || 168;
    const h = rect.height || 184;
    const left = Math.max(8, Math.min(e.clientX, window.innerWidth - w - 8));
    const top = Math.max(8, Math.min(e.clientY, window.innerHeight - h - 8));
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
  });

  document.addEventListener("mousedown", (e) => {
    if (!menu.hidden && !menu.contains(e.target)) closeMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !menu.hidden) closeMenu();
  });
  window.addEventListener("blur", closeMenu);
  window.addEventListener("resize", closeMenu);
}
