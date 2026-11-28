import { closeStatsPopover, lazyTraceMarkdownStore, loadDetail, restoreDraft, saveDraft } from "./chat.js";
import { closeModelPopover } from "./providers_ui.js";
import { scrollFollow } from "./scroll_follow.js";
import { refreshSidePanelTab } from "./sidepanel.js";
import { $, STORAGE_LAST_RUN, state } from "./state.js";
import { api, copyText, downloadTextFile, escapeHtml, formatFileSize, formatRelativeTime, isSubPathOf, normalizeFsPath, showToast } from "./utils.js";

// ---- 视图切换：主页 vs 会话详情 ----

export function showHomeView() {
  saveDraft();
  closeStatsPopover();
  scrollFollow.hideButton();
  const tlPop = $("#timeline-popover");
  if (tlPop) tlPop.hidden = true;
  state.selectedId = null;
  state.selectedRun = null;
  state.messagesCache = [];
  state.after = 0;
  state.detailToken++;
  localStorage.removeItem(STORAGE_LAST_RUN);
  $("#detail-view").hidden = true;
  $("#home-view").hidden = false;
  renderRunList();
  $("#home-input").focus();
}

export let _runListOrderSig = "";


export function resolveRunProject(run, projects = state.projects) {
  if (!run || !Array.isArray(projects) || !projects.length) return null;
  const rPath = normalizeFsPath(run.workspace_dir);
  if (rPath) {
    let best = null;
    let bestLen = -1;
    for (const p of projects) {
      const pNorm = normalizeFsPath(p.path);
      if (pNorm && isSubPathOf(rPath, pNorm) && pNorm.length > bestLen) {
        best = p;
        bestLen = pNorm.length;
      }
    }
    if (best) return best;
  }
  if (run.project_id != null) {
    const byId = projects.find((p) => p.id === run.project_id);
    if (byId) return byId;
  }
  return null;
}

export function renderRunList() {
  const list = $("#run-list");
  const recentSec = $("#recent-section");
  if (!list) return;
  // 已归属某个项目文件夹的窗口直接展示在项目树下，这里只显示未归属项目的独立会话避免重复
  const runs = state.projects.length
    ? state.runs.filter((r) => !resolveRunProject(r, state.projects))
    : state.runs;

  if (recentSec) {
    recentSec.hidden = state.projects.length > 0 && runs.length === 0;
  }

  if (!runs.length) {
    if (_runListOrderSig !== "__empty__") {
      _runListOrderSig = "__empty__";
      list.innerHTML = '<div class="run-empty">暂无历史会话</div>';
    }
    return;
  }

  const hasCustomSections = runs.some((r) => Boolean(r.section && r.section !== "默认"));
  const orderSig = (hasCustomSections ? "S:" : "F:") + runs
    .map((r) => `${r.id}|${r.pinned ? 1 : 0}|${r.unread ? 1 : 0}|${r.section || ""}`)
    .join(",");

  if (orderSig === _runListOrderSig && !hasCustomSections && list.children.length === runs.length) {
    // 顺序与元数据未变：原地局部更新状态点、标题、选中态与相对时间，零 DOM 重建与零闪烁
    for (let i = 0; i < runs.length; i++) {
      const run = runs[i];
      const item = list.children[i];
      if (!item) continue;
      item.classList.toggle("active", run.id === state.selectedId);
      item.classList.toggle("is-unread", Boolean(run.unread));
      const dot = item.querySelector(".run-state-dot");
      const nextDotCls = `run-state-dot s-${run.status}`;
      if (dot && dot.className !== nextDotCls) dot.className = nextDotCls;
      const titleEl = item.querySelector(".run-item-title");
      if (titleEl && titleEl.textContent !== run.title) titleEl.textContent = run.title;
      const timeEl = item.querySelector(".run-item-time");
      const rel = formatRelativeTime(run.updated_at);
      if (timeEl && timeEl.textContent !== rel) timeEl.textContent = rel;
    }
    return;
  }

  _runListOrderSig = orderSig;
  const frag = document.createDocumentFragment();
  const buildRunRow = (run) => {
    const item = document.createElement("div");
    item.className = "run-item"
      + (run.id === state.selectedId ? " active" : "")
      + (run.unread ? " is-unread" : "");
    item.dataset.runId = String(run.id);
    item.innerHTML = `
      <div class="run-item-left">
        <span class="run-state-dot s-${run.status}"></span>
        ${run.unread ? '<span class="run-unread-dot" title="未读"></span>' : ""}
        <span class="run-item-title">${escapeHtml(run.title)}</span>
        ${run.pinned ? '<span class="run-pin-ico" title="已置顶">📌</span>' : ""}
      </div>
      <span class="run-item-time">${formatRelativeTime(run.updated_at)}</span>
    `;
    item.addEventListener("click", () => selectRun(run.id));
    item.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      openRunMenu(run, e.clientX, e.clientY, item);
    });
    return item;
  };

  if (hasCustomSections) {
    const pinnedRuns = runs.filter((r) => r.pinned);
    const restRuns = runs.filter((r) => !r.pinned);
    if (pinnedRuns.length) {
      const lbl = document.createElement("div");
      lbl.className = "run-section-label";
      lbl.textContent = "置顶";
      frag.appendChild(lbl);
      for (const run of pinnedRuns) frag.appendChild(buildRunRow(run));
    }
    const groups = new Map();
    for (const run of restRuns) {
      const sec = run.section || "默认";
      if (!groups.has(sec)) groups.set(sec, []);
      groups.get(sec).push(run);
    }
    for (const [secName, items] of groups.entries()) {
      const lbl = document.createElement("div");
      lbl.className = "run-section-label";
      lbl.textContent = secName;
      frag.appendChild(lbl);
      for (const run of items) frag.appendChild(buildRunRow(run));
    }
  } else {
    for (const run of runs) {
      frag.appendChild(buildRunRow(run));
    }
  }
  list.innerHTML = "";
  list.appendChild(frag);
}

// ---- 项目树、上下文菜单与工作区文件浏览器 ----

export function getActiveProject() {
  return state.projects.find((p) => p.id === state.activeProjectId) || state.projects[0] || null;
}

export function syncHomeProjectLabel() {
  const lbl = $("#home-project-label");
  if (!lbl) return;
  const p = getActiveProject();
  lbl.textContent = p ? p.name : "默认目录";
}

export function updateHomeProjectSelect() {
  const sel = $("#home-project-select");
  if (!sel) return;
  sel.innerHTML = "";
  for (const p of state.projects) {
    const opt = document.createElement("option");
    opt.value = String(p.id);
    opt.textContent = p.name;
    sel.appendChild(opt);
  }
  const noneOpt = document.createElement("option");
  noneOpt.value = "";
  noneOpt.textContent = "默认目录";
  sel.appendChild(noneOpt);

  if (state.activeProjectId && state.projects.some((p) => p.id === state.activeProjectId)) {
    sel.value = String(state.activeProjectId);
  } else if (state.projects.length > 0) {
    state.activeProjectId = state.projects[0].id;
    sel.value = String(state.activeProjectId);
  } else {
    sel.value = "";
  }
  syncHomeProjectLabel();
}

// ---- 会话右键菜单（重命名/置顶/未读/项目/分区/分支/分享/复制/新窗口/归档/删除） ----

export let _runMenuId = null;
export let _runSubKind = null;
export let _runSubHideTimer = null;
export let _quickInputResolve = null;

export function openQuickInput({ title, label, value = "", placeholder = "", hint = "", submitText = "确定", allowEmpty = false }) {
  return new Promise((resolve) => {
    const dlg = $("#quick-input-dialog");
    if (!dlg) { resolve(null); return; }
    _quickInputResolve = resolve;
    $("#qi-title").textContent = title || "输入";
    $("#qi-label").textContent = label || "";
    const inp = $("#qi-input");
    inp.value = value || "";
    inp.placeholder = placeholder || "";
    inp.required = !allowEmpty;
    $("#qi-hint").textContent = hint || "";
    $("#qi-submit").textContent = submitText || "确定";
    dlg.showModal();
    setTimeout(() => { inp.focus(); inp.select(); }, 20);
  });
}

export function closeRunSubmenu() {
  clearTimeout(_runSubHideTimer);
  const sub = $("#run-submenu");
  if (sub) sub.hidden = true;
  _runSubKind = null;
  document.querySelectorAll("#run-menu .cm-item.is-sub-open").forEach((el) => el.classList.remove("is-sub-open"));
}

export function closeRunMenu() {
  closeRunSubmenu();
  const menu = $("#run-menu");
  if (menu) menu.hidden = true;
  _runMenuId = null;
  document.querySelectorAll(".run-item.is-menu-open, .proj-run-item.is-menu-open").forEach((el) => el.classList.remove("is-menu-open"));
}

export function getMenuRun() {
  if (_runMenuId == null) return null;
  return state.runs.find((r) => r.id === _runMenuId) || null;
}

export function openRunMenu(run, clientX, clientY, rowEl) {
  closeRunMenu();
  closeProjectMenu();
  closeModelPopover();
  closeStatsPopover();
  _runMenuId = run.id;
  rowEl?.classList.add("is-menu-open");

  const pinText = $("#rm-pin-text");
  if (pinText) pinText.textContent = run.pinned ? "取消置顶" : "置顶";
  const unreadText = $("#rm-unread-text");
  if (unreadText) unreadText.textContent = run.unread ? "标记为已读" : "标记为未读";
  const archText = $("#rm-archive-text");
  if (archText) archText.textContent = run.archived ? "取消归档" : "归档";

  const menu = $("#run-menu");
  if (!menu) return;
  menu.hidden = false;
  const mw = menu.offsetWidth || 234;
  const mh = menu.offsetHeight || 410;
  let left = Math.round(clientX + 2);
  let top = Math.round(clientY + 2);
  if (left + mw > window.innerWidth - 10) left = Math.max(10, window.innerWidth - mw - 10);
  if (top + mh > window.innerHeight - 10) top = Math.max(10, window.innerHeight - mh - 10);
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

export async function buildRunMarkdownTranscript(run) {
  const data = await api(`/api/runs/${run.id}/messages?after=0`);
  const msgs = (data.messages || []).filter((m) => m.sender_type !== "system");
  const lines = [`# ${run.title}`, ""];
  if (run.workspace_dir) lines.push(`> 工作区：\`${run.workspace_dir}\``, "");
  for (const m of msgs) {
    const who = m.sender_type === "user" ? "用户" : (m.sender_name || "AI");
    lines.push(`## ${who}`, "", String(m.content || "").trim(), "");
  }
  return { markdown: lines.join("\n").trim(), messages: msgs };
}


export async function updateRunMeta(runId, patch, toastText = "") {
  await api(`/api/runs/${runId}/update`, {
    method: "POST",
    body: JSON.stringify(patch),
  });
  await loadRuns(runId === state.selectedId);
  if (toastText) showToast(toastText, 1600);
}

export function openRunSubmenu(kind, anchorBtn) {
  clearTimeout(_runSubHideTimer);
  const run = getMenuRun();
  const sub = $("#run-submenu");
  if (!run || !sub) return;
  _runSubKind = kind;
  document.querySelectorAll("#run-menu .cm-item.is-sub-open").forEach((el) => el.classList.remove("is-sub-open"));
  anchorBtn.classList.add("is-sub-open");

  sub.innerHTML = "";
  const addHead = (text) => {
    const h = document.createElement("div");
    h.className = "cm-sub-head";
    h.textContent = text;
    sub.appendChild(h);
  };
  const addSep = () => {
    const s = document.createElement("div");
    s.className = "cm-sep";
    sub.appendChild(s);
  };
  const addBtn = ({ label, desc = "", checked = false, onClick }) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "cm-item";
    b.innerHTML = desc
      ? `<span class="cm-sub-stack"><span>${escapeHtml(label)}</span><span class="cm-sub-desc">${escapeHtml(desc)}</span></span>${checked ? '<span class="cm-check">✓</span>' : ""}`
      : `<span class="cm-main"><span>${escapeHtml(label)}</span></span>${checked ? '<span class="cm-check">✓</span>' : ""}`;
    b.addEventListener("click", async (e) => {
      e.stopPropagation();
      closeRunMenu();
      try {
        await onClick();
      } catch (err) {
        showToast(err.message || "操作失败");
      }
    });
    sub.appendChild(b);
  };

  if (kind === "project") {
    addHead("移动到项目");
    addBtn({
      label: "独立会话（无项目）",
      checked: run.project_id == null,
      onClick: () => updateRunMeta(run.id, { project_id: null }, "已移出项目"),
    });
    if (state.projects.length) {
      addSep();
      for (const p of state.projects) {
        addBtn({
          label: `📁 ${p.name}`,
          checked: run.project_id === p.id,
          onClick: () => updateRunMeta(run.id, { project_id: p.id }, `已移至项目「${p.name}」`),
        });
      }
    }
    addSep();
    addBtn({
      label: "＋ 新建 / 添加项目…",
      onClick: () => openProjectDialog(null),
    });
  } else if (kind === "section") {
    addHead("归类到分区");
    const curSec = run.section || "默认";
    const presets = ["默认", "工作", "开发", "学习", "待办"];
    const existing = state.runs.map((r) => r.section).filter(Boolean);
    const allSecs = Array.from(new Set([...presets, ...existing]));
    for (const sec of allSecs) {
      addBtn({
        label: sec,
        checked: curSec === sec,
        onClick: () => updateRunMeta(run.id, { section: sec === "默认" ? "" : sec }, `已移至分区「${sec}」`),
      });
    }
    addSep();
    addBtn({
      label: "＋ 新建分区…",
      onClick: async () => {
        const name = await openQuickInput({
          title: "新建会话分区",
          label: "分区名称",
          value: run.section || "",
          placeholder: "例如：灵感、复盘、待跟进",
          hint: "设置后侧边栏会自动按分区归类显示",
        });
        if (name && name.trim()) {
          await updateRunMeta(run.id, { section: name.trim() }, `已移至分区「${name.trim()}」`);
        }
      },
    });
  } else if (kind === "branch") {
    addHead("创建聊天分支");
    addBtn({
      label: "完整复制为新分支",
      desc: "保留全部历史消息，独立继续对话",
      onClick: async () => {
        const res = await api(`/api/runs/${run.id}/branch`, {
          method: "POST",
          body: JSON.stringify({ mode: "full" }),
        });
        await loadRuns(false);
        if (res?.id) await selectRun(res.id);
        showToast("已创建聊天分支");
      },
    });
    addBtn({
      label: "精简上下文新建分支",
      desc: "仅带入目标与近期结论，节省上下文",
      onClick: async () => {
        const res = await api(`/api/runs/${run.id}/branch`, {
          method: "POST",
          body: JSON.stringify({ mode: "summary" }),
        });
        await loadRuns(false);
        if (res?.id) await selectRun(res.id);
        showToast("已创建精简分支");
      },
    });
  } else if (kind === "copy") {
    addHead("复制内容");
    addBtn({
      label: "复制完整对话 (Markdown)",
      onClick: async () => {
        const { markdown } = await buildRunMarkdownTranscript(run);
        copyText(markdown);
      },
    });
    addBtn({
      label: "复制最后一条 AI 回复",
      onClick: async () => {
        const { messages } = await buildRunMarkdownTranscript(run);
        const lastAi = [...messages].reverse().find((m) => m.sender_type !== "user");
        if (!lastAi) { showToast("该会话暂无 AI 回复"); return; }
        copyText(lastAi.content || "");
      },
    });
    addBtn({
      label: "复制会话标题",
      onClick: () => copyText(run.title || ""),
    });
    addBtn({
      label: "复制会话链接",
      onClick: () => copyText(`${window.location.origin}/?run=${run.id}`),
    });
  }

  sub.hidden = false;
  const rect = anchorBtn.getBoundingClientRect();
  const sw = sub.offsetWidth || 214;
  const sh = sub.offsetHeight || 180;
  let left = rect.right + 6;
  if (left + sw > window.innerWidth - 10) {
    left = Math.max(10, rect.left - sw - 6);
  }
  let top = rect.top - 6;
  if (top + sh > window.innerHeight - 10) {
    top = Math.max(10, window.innerHeight - sh - 10);
  }
  sub.style.left = `${Math.round(left)}px`;
  sub.style.top = `${Math.round(top)}px`;
}

export async function handleRunMenuAction(act) {
  const run = getMenuRun();
  closeRunMenu();
  if (!run) return;
  try {
    if (act === "rename") {
      const nextTitle = await openQuickInput({
        title: "重命名会话",
        label: "会话名称",
        value: run.title || "",
        placeholder: "输入新的会话标题",
      });
      if (nextTitle && nextTitle.trim() && nextTitle.trim() !== run.title) {
        await updateRunMeta(run.id, { title: nextTitle.trim() }, "已重命名会话");
      }
    } else if (act === "pin") {
      await updateRunMeta(run.id, { pinned: !run.pinned }, run.pinned ? "已取消置顶" : "已置顶会话");
    } else if (act === "unread") {
      await updateRunMeta(run.id, { unread: !run.unread }, run.unread ? "已标记为已读" : "已标记为未读");
    } else if (act === "share") {
      const { markdown } = await buildRunMarkdownTranscript(run);
      copyText(markdown);
      downloadTextFile(run.title || `run-${run.id}`, markdown);
      showToast("已导出 Markdown 并复制到剪贴板", 2200);
    } else if (act === "newwin") {
      const apiObj = window.pywebview && window.pywebview.api;
      if (apiObj && typeof apiObj.open_run_window === "function") {
        const ok = await apiObj.open_run_window(run.id, run.title || "");
        if (ok) { showToast("已在新窗口中打开", 1400); return; }
      }
      window.open(`${window.location.origin}/?run=${run.id}`, "_blank", "noopener");
    } else if (act === "archive") {
      const nextArch = !run.archived;
      await updateRunMeta(run.id, { archived: nextArch }, nextArch ? "已归档该会话" : "已取消归档");
      if (nextArch && state.selectedId === run.id) showHomeView();
    } else if (act === "delete") {
      if (!confirm(`确定永久删除会话「${run.title}」吗？此操作不可恢复。`)) return;
      await api(`/api/runs/${run.id}`, { method: "DELETE" });
      if (state.selectedId === run.id) showHomeView();
      await loadRuns(false);
      showToast("已永久删除会话");
    }
  } catch (err) {
    showToast(err.message || "操作失败");
  }
}

export function initRunContextMenu() {
  const menu = $("#run-menu");
  const sub = $("#run-submenu");
  if (!menu || menu._bound) return;
  menu._bound = true;

  menu.querySelectorAll("[data-rm]").forEach((btn) => {
    btn.addEventListener("mouseenter", () => closeRunSubmenu());
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      handleRunMenuAction(btn.dataset.rm);
    });
  });

  menu.querySelectorAll("[data-rm-sub]").forEach((btn) => {
    btn.addEventListener("mouseenter", () => openRunSubmenu(btn.dataset.rmSub, btn));
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openRunSubmenu(btn.dataset.rmSub, btn);
    });
  });

  menu.addEventListener("mouseleave", () => {
    if (_runSubKind) {
      clearTimeout(_runSubHideTimer);
      _runSubHideTimer = setTimeout(() => {
        if (!sub.matches(":hover") && !menu.matches(":hover")) {
          closeRunSubmenu();
        }
      }, 180);
    }
  });

  sub?.addEventListener("mouseenter", () => clearTimeout(_runSubHideTimer));
  sub?.addEventListener("mouseleave", () => {
    clearTimeout(_runSubHideTimer);
    _runSubHideTimer = setTimeout(() => {
      if (!sub.matches(":hover") && !menu.matches(":hover")) {
        closeRunSubmenu();
      }
    }, 180);
  });

  // 快捷单行输入弹窗提交与取消
  const qiDlg = $("#quick-input-dialog");
  const qiForm = $("#quick-input-form");
  qiForm?.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = $("#qi-input")?.value || "";
    const cb = _quickInputResolve;
    _quickInputResolve = null;
    qiDlg?.close();
    if (cb) cb(val);
  });
  qiDlg?.addEventListener("close", () => {
    if (_quickInputResolve) {
      const cb = _quickInputResolve;
      _quickInputResolve = null;
      cb(null);
    }
  });

  document.addEventListener("click", (e) => {
    if (!menu.hidden && !e.target.closest("#run-menu") && !e.target.closest("#run-submenu")) {
      closeRunMenu();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (menu.hidden) return;
    if (e.key === "Escape") {
      e.preventDefault();
      closeRunMenu();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key.toLowerCase();
    const keyMap = { r: "rename", p: "pin", u: "unread", w: "newwin", a: "archive" };
    if (keyMap[k]) {
      e.preventDefault();
      handleRunMenuAction(keyMap[k]);
    }
  });
}

export function closeProjectMenu() {
  $("#project-menu").hidden = true;
  state.menuProjectId = null;
  document.querySelectorAll(".proj-row.is-menu-open").forEach((el) => el.classList.remove("is-menu-open"));
}

export function openProjectMenu(project, anchorBtn, rowEl) {
  closeProjectMenu();
  closeModelPopover();
  state.menuProjectId = project.id;
  rowEl.classList.add("is-menu-open");
  $("#pm-pin-text").textContent = project.pinned ? "取消置顶" : "置顶";

  const menu = $("#project-menu");
  menu.hidden = false;
  const rect = anchorBtn.getBoundingClientRect();
  const mw = menu.offsetWidth || 214;
  const mh = menu.offsetHeight || 260;
  let left = rect.right + 6;
  if (left + mw > window.innerWidth - 10) left = Math.max(10, rect.left - mw - 6);
  let top = rect.top - 4;
  if (top + mh > window.innerHeight - 10) top = Math.max(10, window.innerHeight - mh - 10);
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

export let _projTreeStructSig = "";
export const _virtualFolderCollapsed = new Map();

export const FOLDER_ICON_SVG =
  '<svg class="proj-folder-svg" viewBox="0 0 16 16" fill="none" aria-hidden="true">' +
  '<path d="M1.8 4.2A1.4 1.4 0 0 1 3.2 2.8h3.1l1.4 1.5h5.1a1.4 1.4 0 0 1 1.4 1.4v6.1a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4V4.2Z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>' +
  "</svg>";

export function buildProjectHierarchy() {
  const nodes = state.projects.map((p) => ({
    key: `p:${p.id}`,
    project: p,
    isVirtual: false,
    name: p.name,
    path: p.path,
    normPath: normalizeFsPath(p.path),
    section: p.section || "默认",
    pinned: Boolean(p.pinned),
    collapsed: Boolean(p.collapsed),
    parent: null,
    children: [],
    runs: [],
  }));
  const byId = new Map(nodes.map((n) => [n.project.id, n]));

  // 按目录前缀自动嵌套父子项目（例如 D:\Projects\app -> D:\Projects\app\sub）
  for (const child of nodes) {
    if (!child.normPath) continue;
    let bestParent = null;
    let bestLen = -1;
    for (const cand of nodes) {
      if (cand === child || !cand.normPath) continue;
      if (cand.section !== child.section) continue;
      if (child.normPath.startsWith(cand.normPath + "/") && cand.normPath.length > bestLen) {
        bestParent = cand;
        bestLen = cand.normPath.length;
      }
    }
    if (bestParent) {
      child.parent = bestParent;
      bestParent.children.push(child);
    }
  }

  // 把每个会话归属到最深匹配的项目节点；若落在项目更深子目录中，自动建子文件夹节点
  const virtualMap = new Map();
  for (const r of state.runs) {
    const matchedProj = resolveRunProject(r, state.projects);
    if (!matchedProj) continue;
    const baseNode = byId.get(matchedProj.id);
    if (!baseNode) continue;

    const rNorm = normalizeFsPath(r.workspace_dir);
    if (rNorm && baseNode.normPath && rNorm.startsWith(baseNode.normPath + "/")) {
      const relRaw = String(r.workspace_dir || "").replace(/\\/g, "/").replace(/\/+$/, "");
      const relSegs = relRaw.slice(baseNode.normPath.length + 1).split("/").filter(Boolean);
      const subName = relSegs[relSegs.length - 1] || relSegs[0];
      const vKey = `v:${baseNode.project.id}:${rNorm}`;
      let vNode = virtualMap.get(vKey);
      if (!vNode) {
        vNode = {
          key: vKey,
          project: baseNode.project,
          isVirtual: true,
          name: subName,
          path: String(r.workspace_dir || ""),
          normPath: rNorm,
          section: baseNode.section,
          pinned: false,
          collapsed: Boolean(_virtualFolderCollapsed.get(vKey)),
          parent: baseNode,
          children: [],
          runs: [],
        };
        virtualMap.set(vKey, vNode);
        baseNode.children.push(vNode);
      }
      vNode.runs.push(r);
    } else {
      baseNode.runs.push(r);
    }
  }

  const computeMeta = (node) => {
    let total = node.runs.length;
    let hasActive = Boolean(state.selectedId && node.runs.some((r) => r.id === state.selectedId));
    for (const ch of node.children) {
      const sub = computeMeta(ch);
      total += sub.total;
      if (sub.hasActive) hasActive = true;
    }
    if (!state.selectedId && !node.isVirtual && node.project.id === state.activeProjectId) {
      hasActive = true;
    }
    node.totalRuns = total;
    node.hasActive = hasActive;
    return { total, hasActive };
  };

  const roots = nodes.filter((n) => !n.parent);
  for (const root of roots) computeMeta(root);
  return { roots, allNodes: [...nodes, ...virtualMap.values()] };
}

export function expandProjectAncestorsForRun(run) {
  if (!run) return;
  const matchedProj = resolveRunProject(run, state.projects);
  if (!matchedProj) return;
  const { allNodes } = buildProjectHierarchy();
  let cur = allNodes.find((n) => !n.isVirtual && n.project.id === matchedProj.id);
  const rNorm = normalizeFsPath(run.workspace_dir);
  if (cur && rNorm && cur.normPath && rNorm.startsWith(cur.normPath + "/")) {
    _virtualFolderCollapsed.set(`v:${cur.project.id}:${rNorm}`, false);
  }
  while (cur) {
    if (!cur.isVirtual && cur.project.collapsed) {
      cur.project.collapsed = false;
      api(`/api/projects/${cur.project.id}`, {
        method: "POST",
        body: JSON.stringify({ collapsed: false }),
      }).catch(() => {});
    }
    cur = cur.parent;
  }
}

export function renderProjectTree() {
  const tree = $("#project-tree");
  if (!tree) return;
  if (!state.projects.length) {
    if (_projTreeStructSig !== "__empty__") {
      _projTreeStructSig = "__empty__";
      tree.innerHTML = '<div class="run-empty" style="padding:10px 8px">点右上角 ＋ 添加项目文件夹</div>';
    }
    return;
  }

  const { roots, allNodes } = buildProjectHierarchy();
  const sigOf = (node) => {
    const chSig = node.collapsed ? "" : node.children.map(sigOf).join(",");
    const runSig = node.collapsed
      ? `C${node.totalRuns}`
      : node.runs.map((r) => `${r.id}:${r.pinned ? 1 : 0}:${r.unread ? 1 : 0}`).join(".");
    return `${node.key}|${node.section}|${node.name}|${node.pinned ? 1 : 0}|${node.collapsed ? 1 : 0}|${node.totalRuns}|[${chSig}]|(${runSig})`;
  };
  const structSig = roots.map(sigOf).join(";");

  if (structSig === _projTreeStructSig && tree.children.length > 0) {
    // 项目与会话结构未变：原地只刷新高亮、活跃文件夹颜色、状态点、标题与相对时间，零闪烁
    const nodeByKey = new Map(allNodes.map((n) => [n.key, n]));
    tree.querySelectorAll(".proj-row[data-node-key]").forEach((row) => {
      const node = nodeByKey.get(row.dataset.nodeKey);
      if (!node) return;
      row.classList.toggle("is-active", !node.isVirtual && node.project.id === state.activeProjectId && !state.selectedId);
      row.classList.toggle("has-active-run", Boolean(node.hasActive));
    });
    const runMap = new Map(state.runs.map((r) => [r.id, r]));
    tree.querySelectorAll(".proj-run-item[data-run-id]").forEach((item) => {
      const rid = Number(item.dataset.runId);
      const r = runMap.get(rid);
      if (!r) return;
      item.classList.toggle("active", rid === state.selectedId);
      item.classList.toggle("is-unread", Boolean(r.unread));
      const dot = item.querySelector(".run-state-dot");
      const nextCls = `run-state-dot s-${r.status}`;
      if (dot && dot.className !== nextCls) dot.className = nextCls;
      const t = item.querySelector(".proj-run-title");
      if (t && t.textContent !== r.title) t.textContent = r.title;
      const tm = item.querySelector(".proj-run-time");
      const rel = formatRelativeTime(r.updated_at);
      if (tm && tm.textContent !== rel) tm.textContent = rel;
    });
    return;
  }

  _projTreeStructSig = structSig;
  const sections = new Map();
  for (const root of roots) {
    const sec = root.section || "默认";
    if (!sections.has(sec)) sections.set(sec, []);
    sections.get(sec).push(root);
  }

  const buildRunEl = (r, depth) => {
    const item = document.createElement("div");
    item.className = "proj-run-item"
      + (r.id === state.selectedId ? " active" : "")
      + (r.unread ? " is-unread" : "");
    item.style.setProperty("--tree-depth", String(depth));
    item.dataset.runId = String(r.id);
    item.title = r.title;
    item.innerHTML = `
      <div class="proj-run-left">
        <span class="run-state-dot s-${r.status}"></span>
        ${r.unread ? '<span class="run-unread-dot" title="未读"></span>' : ""}
        <span class="proj-run-title">${escapeHtml(r.title)}</span>
        ${r.pinned ? '<span class="run-pin-ico" title="已置顶">📌</span>' : ""}
      </div>
      <span class="proj-run-time">${formatRelativeTime(r.updated_at)}</span>
    `;
    item.addEventListener("click", () => selectRun(r.id));
    item.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      openRunMenu(r, e.clientX, e.clientY, item);
    });
    return item;
  };

  const renderNode = (node, depth) => {
    const block = document.createElement("div");
    block.className = "proj-block";

    const row = document.createElement("div");
    row.className = "proj-row"
      + (!node.isVirtual && node.project.id === state.activeProjectId && !state.selectedId ? " is-active" : "")
      + (node.hasActive ? " has-active-run" : "");
    row.style.setProperty("--tree-depth", String(depth));
    row.dataset.nodeKey = node.key;
    if (!node.isVirtual) row.dataset.projId = String(node.project.id);
    row.title = node.path;

    const countHtml = node.collapsed && node.totalRuns > 0
      ? `<span class="proj-count-badge" title="共 ${node.totalRuns} 个窗口">${node.totalRuns}</span>`
      : "";
    const actionsHtml = node.isVirtual
      ? ""
      : `<div class="proj-row-actions">
          <button type="button" class="proj-act-btn act-more" title="项目管理菜单">···</button>
          <button type="button" class="proj-act-btn act-new" title="在此项目下新建会话">✎</button>
        </div>`;

    row.innerHTML = `
      <div class="proj-row-left">
        <span class="proj-icon">${FOLDER_ICON_SVG}</span>
        <span class="proj-name">${escapeHtml(node.name)}</span>
        ${node.pinned ? '<span class="proj-pin" title="已置顶">📌</span>' : ""}
      </div>
      <div class="proj-row-right">
        ${countHtml}
        ${actionsHtml}
      </div>
    `;

    row.addEventListener("click", (e) => {
      if (e.target.closest(".proj-act-btn")) return;
      if (node.isVirtual) {
        _virtualFolderCollapsed.set(node.key, !node.collapsed);
        renderProjectTree();
      } else {
        node.project.collapsed = !node.project.collapsed;
        renderProjectTree();
        api(`/api/projects/${node.project.id}`, {
          method: "POST",
          body: JSON.stringify({ collapsed: node.project.collapsed }),
        }).catch(() => {});
      }
    });

    if (!node.isVirtual) {
      row.querySelector(".act-more")?.addEventListener("click", (e) => {
        e.stopPropagation();
        openProjectMenu(node.project, e.currentTarget, row);
      });
      row.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        e.stopPropagation();
        openProjectMenu(
          node.project,
          { getBoundingClientRect: () => ({ left: e.clientX, right: e.clientX, top: e.clientY, bottom: e.clientY }) },
          row
        );
      });
      row.querySelector(".act-new")?.addEventListener("click", (e) => {
        e.stopPropagation();
        state.activeProjectId = node.project.id;
        if (node.project.collapsed) {
          node.project.collapsed = false;
          api(`/api/projects/${node.project.id}`, {
            method: "POST",
            body: JSON.stringify({ collapsed: false }),
          }).catch(() => {});
        }
        updateHomeProjectSelect();
        renderProjectTree();
        showHomeView();
      });
    }

    block.appendChild(row);

    if (!node.collapsed) {
      if (node.children.length > 0) {
        const chWrap = document.createElement("div");
        chWrap.className = "proj-children";
        for (const ch of node.children) {
          chWrap.appendChild(renderNode(ch, depth + 1));
        }
        block.appendChild(chWrap);
      }
      if (node.runs.length > 0) {
        const subList = document.createElement("div");
        subList.className = "proj-runs";
        for (const r of node.runs) {
          subList.appendChild(buildRunEl(r, depth));
        }
        block.appendChild(subList);
      } else if (node.children.length === 0) {
        const empty = document.createElement("div");
        empty.className = "proj-run-empty";
        empty.style.setProperty("--tree-depth", String(depth));
        empty.textContent = "暂无会话窗口";
        block.appendChild(empty);
      }
    }

    return block;
  };

  const frag = document.createDocumentFragment();
  const showSectionHeaders = sections.size > 1 || !sections.has("默认");
  for (const [secName, secRoots] of sections.entries()) {
    if (showSectionHeaders) {
      const lbl = document.createElement("div");
      lbl.className = "proj-section-label";
      lbl.textContent = secName;
      frag.appendChild(lbl);
    }
    for (const root of secRoots) {
      frag.appendChild(renderNode(root, 0));
    }
  }
  tree.innerHTML = "";
  tree.appendChild(frag);
}

export async function loadProjects() {
  const data = await api("/api/projects");
  state.projects = data.projects || [];
  updateHomeProjectSelect();
  renderProjectTree();
  renderRunList();
}

export function openProjectDialog(project = null) {
  $("#proj-id").value = project ? String(project.id) : "";
  $("#proj-path").value = project ? project.path : "";
  $("#proj-name").value = project ? project.name : "";
  $("#proj-section").value = project ? project.section || "默认" : "默认";
  $("#proj-create-dir").checked = false;
  $("#project-dialog-title").textContent = project ? `编辑项目：${project.name}` : "新建 / 添加项目";
  $("#project-dialog").showModal();
  $("#proj-path").focus();
}

export async function handleProjectMenuAction(act) {
  const pid = state.menuProjectId;
  const proj = state.projects.find((p) => p.id === pid);
  closeProjectMenu();
  if (!proj) return;

  try {
    if (act === "pin") {
      await api(`/api/projects/${pid}`, { method: "POST", body: JSON.stringify({ pinned: !proj.pinned }) });
      await loadProjects();
      showToast(proj.pinned ? "已取消置顶" : "已置顶项目");
    } else if (act === "edit") {
      openProjectDialog(proj);
    } else if (act === "section") {
      const nextSec = prompt("输入分区名称（例如：默认、工作、Mod开发）：", proj.section || "默认");
      if (nextSec !== null && nextSec.trim()) {
        await api(`/api/projects/${pid}`, { method: "POST", body: JSON.stringify({ section: nextSec.trim() }) });
        await loadProjects();
        showToast(`已移动到分区「${nextSec.trim()}」`);
      }
    } else if (act === "files") {
      openFilesDialog({ projectId: proj.id, dir: proj.path, title: proj.name });
    } else if (act === "open") {
      await api(`/api/projects/${pid}/open`, { method: "POST", body: "{}" });
    } else if (act === "archive") {
      const res = await api(`/api/projects/${pid}/archive-runs`, { method: "POST", body: "{}" });
      await loadRuns(true);
      showToast(`已归档该项目下的 ${res.archived_count || 0} 条聊天`);
    } else if (act === "remove") {
      if (!confirm(`确定从侧边栏移除项目「${proj.name}」吗？（不会删除硬盘上的实际文件）`)) return;
      await api(`/api/projects/${pid}`, { method: "DELETE" });
      if (state.activeProjectId === pid) state.activeProjectId = null;
      await Promise.all([loadProjects(), loadRuns(true)]);
      showToast("已移除项目");
    }
  } catch (err) {
    showToast(err.message);
  }
}

// ---- 工作区文件浏览器 ----


export async function loadFilesList(subpath = "") {
  const ctx = state.filesContext;
  const url = ctx.projectId
    ? `/api/projects/${ctx.projectId}/files?subpath=${encodeURIComponent(subpath)}`
    : `/api/workspace/files?dir=${encodeURIComponent(ctx.dir)}&subpath=${encodeURIComponent(subpath)}`;
  const data = await api(url);
  ctx.subpath = data.subpath || "";
  $("#files-path").textContent = data.root || ctx.dir;
  $("#files-breadcrumb").textContent = "/" + (ctx.subpath || "");
  $("#files-up-btn").disabled = !ctx.subpath;

  const list = $("#files-list");
  list.innerHTML = "";
  if (!data.entries.length) {
    list.innerHTML = '<div class="run-empty">此目录为空</div>';
    return;
  }
  for (const entry of data.entries) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "file-entry";
    btn.innerHTML = `
      <span class="file-entry-name">${entry.is_dir ? "📁" : "📄"} ${escapeHtml(entry.name)}</span>
      <span class="file-entry-size">${entry.is_dir ? "" : formatFileSize(entry.size)}</span>
    `;
    btn.addEventListener("click", async () => {
      if (entry.is_dir) {
        await loadFilesList(entry.path);
        return;
      }
      list.querySelectorAll(".file-entry.active").forEach((el) => el.classList.remove("active"));
      btn.classList.add("active");
      try {
        const readUrl = ctx.projectId
          ? `/api/projects/${ctx.projectId}/file-content?path=${encodeURIComponent(entry.path)}`
          : `/api/workspace/file-content?dir=${encodeURIComponent(ctx.dir)}&path=${encodeURIComponent(entry.path)}`;
        const fdata = await api(readUrl);
        ctx.preview = fdata;
        $("#preview-filename").textContent = `${fdata.path}${fdata.truncated ? "（仅预览前 300KB）" : ""}`;
        $("#preview-code").textContent = fdata.content;
        $("#preview-attach-btn").hidden = false;
      } catch (err) {
        ctx.preview = null;
        $("#preview-filename").textContent = entry.path;
        $("#preview-code").textContent = err.message;
        $("#preview-attach-btn").hidden = true;
      }
    });
    list.appendChild(btn);
  }
}

export async function openFilesDialog({ projectId = null, dir = "", title = "工作区文件" }) {
  state.filesContext = { projectId, dir: dir || state.defaultWorkspace, subpath: "", preview: null };
  $("#files-title").textContent = `${title} · 工作区文件`;
  $("#preview-filename").textContent = "点击左侧文件即可预览内容";
  $("#preview-code").textContent = "选择任意文本或代码文件后，可以在这里直接查看，或点击右上角「引用到对话」发给 AI 分析。";
  $("#preview-attach-btn").hidden = true;
  $("#files-dialog").showModal();
  try {
    await loadFilesList("");
  } catch (err) {
    $("#files-list").innerHTML = `<div class="run-empty">${escapeHtml(err.message)}</div>`;
  }
}

export async function loadRuns(refreshDetail = true) {
  const data = await api(`/api/runs${state.showArchived ? "?include_archived=1" : ""}`);
  state.runs = data.runs || [];
  const notices = Array.isArray(data.notices) ? data.notices : [];
  if (notices.length) {
    if (state.seenNoticeId === null) {
      state.seenNoticeId = Math.max(...notices.map((n) => Number(n.id || 0)));
    } else {
      for (const n of notices) {
        const nid = Number(n.id || 0);
        if (nid > state.seenNoticeId) {
          state.seenNoticeId = nid;
          showToast(`🔔 ${n.text}`, 4600);
        }
      }
    }
  } else if (state.seenNoticeId === null) {
    state.seenNoticeId = 0;
  }
  renderProjectTree();
  renderRunList();
  if (refreshDetail && state.selectedId) {
    const exists = state.runs.some((r) => r.id === state.selectedId);
    if (exists) await loadDetail();
    else showHomeView();
  }
}

export async function selectRun(id) {
  const targetRun = state.runs.find((r) => r.id === id);
  if (targetRun) {
    expandProjectAncestorsForRun(targetRun);
  }
  if (targetRun && targetRun.unread) {
    targetRun.unread = false;
    api(`/api/runs/${id}/update`, {
      method: "POST",
      body: JSON.stringify({ unread: false }),
    }).catch(() => {});
  }
  if (state.selectedId !== id) {
    saveDraft();
    state.selectedId = id;
    state.selectedRun = null;
    state.messagesCache = [];
    state.after = 0;
    state.detailToken++;
    $("#messages").innerHTML = "";
    lazyTraceMarkdownStore.clear();
    scrollFollow.reset();
    localStorage.setItem(STORAGE_LAST_RUN, String(id));
    restoreDraft(id);
  }
  $("#home-view").hidden = true;
  $("#detail-view").hidden = false;
  renderProjectTree();
  renderRunList();
  await loadDetail();
  if (state.sidePanelOpen) refreshSidePanelTab();
}
