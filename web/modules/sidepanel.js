import { closeStatsPopover, compactCurrentRun, loadDetail, openImageLightbox, renderChips } from "./chat.js";
import { renderContent } from "./markdown.js";
import { openExtensionsDialog, openSettingsDialog } from "./modals.js";
import { closeCollabPopovers, closeModelPopover, closePermissionPopover, loadQuotas, persistUiPrefs, setPermissionMode } from "./providers_ui.js";
import { getActiveProject, selectRun, showHomeView } from "./sidebar.js";
import { $, state } from "./state.js";
import { initTerminalTab, syncTerminalCwd } from "./terminal_ui.js";
import { api, copyText, escapeHtml, formatFileSize, showToast, triggerDiscreteAnimation } from "./utils.js";
import { createCurrentRunWorktree, renderWorktreeBar } from "./worktree_ui.js";

// ---- 侧面板功能（开关 / 拖动与主面板交换位置 / 全屏 / 文件与报告与便签） ----

export const STORAGE_SP_NOTES = "ai_workbench_sp_notes_v1";

export function applySidePanelState(save = false) {
  const split = $("#workspace-split");
  const toggleBtn = $("#toggle-sidepanel-btn");
  const fsBtn = $("#sp-fullscreen-btn");
  if (!split) return;
  split.classList.toggle("sidepanel-open", Boolean(state.sidePanelOpen));
  split.classList.toggle("sidepanel-fullscreen", Boolean(state.sidePanelOpen && state.sidePanelFullscreen));
  split.classList.toggle("is-swapped", state.sidePanelSide === "left");
  toggleBtn?.classList.toggle("is-active", Boolean(state.sidePanelOpen));
  if (fsBtn) {
    fsBtn.classList.toggle("is-active", Boolean(state.sidePanelFullscreen));
    fsBtn.textContent = state.sidePanelFullscreen ? "⤡" : "⛶";
    fsBtn.title = state.sidePanelFullscreen ? "退出侧面板全屏 (Esc)" : "侧面板全屏";
  }
  if (save) {
    persistUiPrefs({
      side_panel: {
        open: state.sidePanelOpen,
        side: state.sidePanelSide,
        tab: state.sidePanelTab,
      },
    });
  }
}

export function setSidePanelOpen(open) {
  const next = Boolean(open);
  if (next !== state.sidePanelOpen) {
    triggerDiscreteAnimation($("#workspace-split"), 280);
  }
  state.sidePanelOpen = next;
  if (!state.sidePanelOpen) state.sidePanelFullscreen = false;
  applySidePanelState(true);
  if (state.sidePanelOpen) refreshSidePanelTab();
}

export function setSidePanelFullscreen(full) {
  if (full && !state.sidePanelOpen) state.sidePanelOpen = true;
  state.sidePanelFullscreen = Boolean(full);
  applySidePanelState(false);
  if (state.sidePanelOpen) refreshSidePanelTab();
}

export function swapSidePanelPosition() {
  state.sidePanelSide = state.sidePanelSide === "left" ? "right" : "left";
  applySidePanelState(true);
  showToast(state.sidePanelSide === "left" ? "侧面板已移至左侧" : "侧面板已移至右侧", 1500);
}

export function setSidePanelTab(tab) {
  state.sidePanelTab = tab || "files";
  document.querySelectorAll(".sp-tab[data-sp-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.spTab === state.sidePanelTab);
  });
  $("#sp-pane-files").hidden = state.sidePanelTab !== "files";
  $("#sp-pane-diff").hidden = state.sidePanelTab !== "diff";
  const termPane = $("#sp-pane-terminal");
  if (termPane) termPane.hidden = state.sidePanelTab !== "terminal";
  $("#sp-pane-memory").hidden = state.sidePanelTab !== "memory";
  $("#sp-pane-report").hidden = state.sidePanelTab !== "report";
  $("#sp-pane-notes").hidden = state.sidePanelTab !== "notes";
  applySidePanelState(true);
  refreshSidePanelTab();
}

export function getSidePanelWorkspace() {
  if (state.selectedRun) {
    return {
      projectId: state.selectedRun.project_id || null,
      dir: state.selectedRun.workspace_dir || state.defaultWorkspace,
    };
  }
  const p = getActiveProject();
  return { projectId: p?.id || null, dir: p?.path || state.defaultWorkspace };
}

export async function loadSidePanelFiles(subpath = "") {
  const ctx = getSidePanelWorkspace();
  const listEl = $("#sp-files-list");
  if (!listEl) return;
  state.sidePanelFiles.dir = ctx.dir;
  state.sidePanelFiles.projectId = ctx.projectId;
  listEl.innerHTML = '<div class="quota-empty" style="padding:8px">正在读取目录…</div>';
  try {
    const url = ctx.projectId
      ? `/api/projects/${ctx.projectId}/files?subpath=${encodeURIComponent(subpath)}`
      : `/api/workspace/files?dir=${encodeURIComponent(ctx.dir)}&subpath=${encodeURIComponent(subpath)}`;
    const data = await api(url);
    state.sidePanelFiles.subpath = data.subpath || "";
    $("#sp-files-crumb").textContent = data.subpath ? `/${data.subpath}` : (data.root || "/");
    $("#sp-files-up").disabled = !data.subpath;
    listEl.innerHTML = "";
    if (!data.entries.length) {
      listEl.innerHTML = '<div class="quota-empty" style="padding:8px">当前目录为空</div>';
      return;
    }
    for (const entry of data.entries) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "file-entry";
      const icon = entry.is_dir ? "📁" : "📄";
      const sz = entry.is_dir ? "" : formatFileSize(entry.size);
      btn.innerHTML = `<span class="file-entry-name">${icon} ${escapeHtml(entry.name)}</span><span class="file-entry-size">${escapeHtml(sz)}</span>`;
      btn.addEventListener("click", () => {
        if (entry.is_dir) loadSidePanelFiles(entry.path);
        else loadSidePanelPreview(entry.path, btn);
      });
      listEl.appendChild(btn);
    }
  } catch (err) {
    listEl.innerHTML = `<div class="quota-empty" style="padding:8px">${escapeHtml(err.message)}</div>`;
  }
}

export async function loadSidePanelPreview(relPath, rowBtn) {
  document.querySelectorAll("#sp-files-list .file-entry.active").forEach((el) => el.classList.remove("active"));
  rowBtn?.classList.add("active");
  const box = $("#sp-file-preview");
  const codeEl = $("#sp-preview-code");
  const mdEl = $("#sp-preview-md");
  const imgWrap = $("#sp-preview-img-wrap");
  const imgEl = $("#sp-preview-img");
  const modeBtn = $("#sp-preview-mode");
  box.hidden = false;
  $("#sp-preview-name").textContent = relPath;
  if (imgWrap) imgWrap.hidden = true;
  if (mdEl) mdEl.hidden = true;
  if (modeBtn) modeBtn.hidden = true;
  codeEl.hidden = false;
  codeEl.textContent = "正在读取…";
  try {
    const ctx = state.sidePanelFiles;
    const url = ctx.projectId
      ? `/api/projects/${ctx.projectId}/file-content?path=${encodeURIComponent(relPath)}`
      : `/api/workspace/file-content?dir=${encodeURIComponent(ctx.dir)}&path=${encodeURIComponent(relPath)}`;
    const data = await api(url);
    state.sidePanelFiles.preview = data;
    $("#sp-preview-name").textContent = `${data.name}${data.truncated ? "（已截断）" : ""}`;
    if (data.is_image && data.raw_url && imgWrap && imgEl) {
      codeEl.hidden = true;
      imgEl.src = data.raw_url;
      imgEl.alt = data.name || "图片预览";
      imgEl.onclick = () => openImageLightbox(data.raw_url);
      imgWrap.hidden = false;
    } else if (data.is_markdown && mdEl && modeBtn) {
      mdEl.innerHTML = renderContent(data.content || "（空文档）");
      codeEl.textContent = data.content || "（空文件）";
      mdEl.hidden = false;
      codeEl.hidden = true;
      modeBtn.hidden = false;
      modeBtn.textContent = "源码";
      modeBtn.onclick = () => {
        const showingMd = !mdEl.hidden;
        mdEl.hidden = showingMd;
        codeEl.hidden = !showingMd;
        modeBtn.textContent = showingMd ? "渲染" : "源码";
      };
    } else {
      codeEl.textContent = data.content || "（空文件）";
    }
  } catch (err) {
    state.sidePanelFiles.preview = null;
    codeEl.hidden = false;
    codeEl.textContent = `无法预览：${err.message}`;
  }
}

export function renderSidePanelReport() {
  const body = $("#sp-report-body");
  const meta = $("#sp-report-meta");
  if (!body) return;
  if (!state.selectedRun) {
    meta.textContent = "未选择会话";
    body.innerHTML = '<div class="quota-empty">打开任意会话后，这里会自动汇总并实时展示最新成果与交付报告，支持一键全屏阅读。</div>';
    return;
  }
  const modelMsgs = state.messagesCache.filter((m) => m.sender_type === "model");
  const reportMsg = modelMsgs.filter((m) => m.meta?.phase === "reporter").pop() || modelMsgs[modelMsgs.length - 1];
  meta.textContent = state.selectedRun.title || "当前会话成果";
  if (!reportMsg) {
    state.latestReportMd = "";
    body.innerHTML = '<div class="quota-empty">当前会话尚无 AI 回复内容。</div>';
    return;
  }
  state.latestReportMd = reportMsg.content || "";
  body.innerHTML = renderContent(reportMsg.content || "");
}

// ---- 侧面板 Tab: Git 变更 Diff、隐藏检查点回滚与行内批注 ----

export function renderDiffCommentsBar() {
  const bar = $("#sp-diff-comments-bar");
  const listEl = $("#sp-diff-comments-list");
  const titleEl = $("#sp-diff-comments-title");
  if (!bar || !listEl) return;
  const notes = state.sidePanelDiff.comments || [];
  if (!notes.length) {
    bar.hidden = true;
    listEl.innerHTML = "";
    return;
  }
  bar.hidden = false;
  titleEl.textContent = `行内批注 (${notes.length})`;
  listEl.innerHTML = "";
  notes.forEach((n, idx) => {
    const row = document.createElement("div");
    row.className = "diff-note-pill";
    row.innerHTML = `
      <div style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
        <span class="diff-note-loc">${escapeHtml(n.path)}:${escapeHtml(n.line)}</span>
        <span>${escapeHtml(n.comment)}</span>
      </div>
      <button type="button" class="diff-note-del" title="移除这条批注">✕</button>
    `;
    row.querySelector(".diff-note-del")?.addEventListener("click", () => {
      notes.splice(idx, 1);
      renderDiffCommentsBar();
    });
    listEl.appendChild(row);
  });
}

export async function loadSidePanelDiff(explicitBase = null) {
  const ctx = getSidePanelWorkspace();
  const bodyEl = $("#sp-diff-body");
  const sumEl = $("#sp-diff-summary");
  const selEl = $("#sp-diff-select");
  const restoreBtn = $("#sp-diff-restore");
  if (!bodyEl || !selEl) return;

  const baseRef = explicitBase !== null ? explicitBase : (state.sidePanelDiff.baseRef || "");
  state.sidePanelDiff.baseRef = baseRef;
  bodyEl.innerHTML = '<div class="quota-empty" style="padding:12px">正在读取 Git 变更与隐藏检查点…</div>';

  try {
    const params = new URLSearchParams({ dir: ctx.dir });
    if (state.selectedId) params.set("run_id", String(state.selectedId));
    if (baseRef) params.set("base", baseRef);
    const data = await api(`/api/workspace/diff?${params.toString()}`);
    const diff = data.diff || {};
    const cps = Array.isArray(data.checkpoints) ? data.checkpoints : [];
    state.sidePanelDiff.data = diff;
    state.sidePanelDiff.checkpoints = cps;
    renderWorktreeBar(data.worktree);

    // 更新检查点下拉菜单
    selEl.innerHTML = "";
    const optWork = document.createElement("option");
    optWork.value = "";
    optWork.textContent = "当前工作区未提交变更 (vs HEAD)";
    selEl.appendChild(optWork);
    for (const cp of cps) {
      const opt = document.createElement("option");
      opt.value = cp.ref;
      const ts = cp.created_at ? cp.created_at.slice(11, 19) : "";
      opt.textContent = `[${cp.short_sha}] ${cp.label}${ts ? " · " + ts : ""}`;
      selEl.appendChild(opt);
    }
    if (baseRef && cps.some((c) => c.ref === baseRef)) {
      selEl.value = baseRef;
    } else {
      selEl.value = "";
      state.sidePanelDiff.baseRef = "";
    }
    if (restoreBtn) restoreBtn.hidden = !state.sidePanelDiff.baseRef;
    const commitBar = $("#sp-diff-commit-bar");
    if (commitBar) {
      commitBar.hidden = !diff.is_git || Boolean(state.sidePanelDiff.baseRef) || !(diff.total_files > 0);
    }

    if (!diff.is_git) {
      sumEl.innerHTML = `<span>当前目录不是 Git 仓库</span>`;
      bodyEl.innerHTML = '<div class="quota-empty" style="padding:16px">当前工作区未初始化 Git 仓库；切换到任意 Git 项目即可自动记录每轮隐藏检查点、查看变更 Diff 并支持一键回滚。</div>';
      return;
    }

    sumEl.innerHTML = `
      <span>分支 <strong>${escapeHtml(diff.branch || "HEAD")}</strong> · ${diff.total_files || 0} 个文件</span>
      <span><span class="diff-stat-add">+${diff.additions || 0}</span> / <span class="diff-stat-del">-${diff.deletions || 0}</span></span>
    `;

    const files = diff.files || [];
    if (!files.length) {
      bodyEl.innerHTML = `<div class="quota-empty" style="padding:18px">${state.sidePanelDiff.baseRef ? "当前工作区与该检查点完全一致，无差异。" : "工作区干净，暂无未提交改动。"}</div>`;
      return;
    }

    bodyEl.innerHTML = "";
    for (const f of files) {
      const det = document.createElement("details");
      det.className = "diff-file-card";
      det.open = files.length <= 6;
      const stCls = f.status === "?" ? "st-Q" : `st-${f.status || "M"}`;
      det.innerHTML = `
        <summary class="diff-file-head">
          <span class="diff-file-path" title="${escapeHtml(f.path)}">
            <span class="diff-status-badge ${stCls}">${escapeHtml(f.status || "M")}</span>
            <span>${escapeHtml(f.path)}</span>
          </span>
          <span><span class="diff-stat-add">+${f.additions || 0}</span> <span class="diff-stat-del">-${f.deletions || 0}</span></span>
        </summary>
      `;
      if (f.binary) {
        const b = document.createElement("div");
        b.className = "diff-hunk-head";
        b.textContent = "二进制文件变更（不支持文本 Diff 预览）";
        det.appendChild(b);
      } else {
        for (const h of f.hunks || []) {
          const hh = document.createElement("div");
          hh.className = "diff-hunk-head";
          hh.textContent = h.header || "@@";
          det.appendChild(hh);
          for (const ln of h.lines || []) {
            const row = document.createElement("div");
            row.className = `diff-line t-${ln.type || "ctx"}`;
            const lineRef = ln.new_no || ln.old_no || 1;
            const prefix = ln.type === "add" ? "+" : ln.type === "del" ? "-" : " ";
            row.innerHTML = `
              <span class="diff-ln">${ln.old_no ?? ""}</span>
              <span class="diff-ln">${ln.new_no ?? ""}</span>
              <button type="button" class="diff-comment-btn" title="给这一行添加批注以便汇总发给 AI 修改">＋</button>
              <span class="diff-code">${escapeHtml(prefix + (ln.text ?? ""))}</span>
            `;
            row.querySelector(".diff-comment-btn")?.addEventListener("click", (e) => {
              e.stopPropagation();
              const comment = prompt(`给 ${f.path}:${lineRef} 添加修改批注：`);
              if (comment && comment.trim()) {
                state.sidePanelDiff.comments.push({
                  path: f.path,
                  line: lineRef,
                  code: String(ln.text || "").trim().slice(0, 100),
                  comment: comment.trim(),
                });
                renderDiffCommentsBar();
              }
            });
            det.appendChild(row);
          }
        }
      }
      bodyEl.appendChild(det);
    }
    renderDiffCommentsBar();
  } catch (err) {
    sumEl.textContent = "";
    bodyEl.innerHTML = `<div class="quota-empty" style="padding:12px">读取变更失败：${escapeHtml(err.message)}</div>`;
  }
}

// ---- 侧面板 Tab: 项目级 Markdown 记忆 (MEMORY.md) ----

export async function loadSidePanelMemory() {
  const ctx = getSidePanelWorkspace();
  const area = $("#sp-mem-area");
  const pathEl = $("#sp-mem-path");
  const tokEl = $("#sp-mem-tokens");
  const sw = $("#sp-mem-toggle");
  if (!area) return;
  try {
    const data = await api(`/api/workspace/memory?dir=${encodeURIComponent(ctx.dir)}`);
    state.sidePanelMemory.dir = data.workspace_dir || ctx.dir;
    state.sidePanelMemory.data = data;
    state.sidePanelMemory.dirty = false;
    area.value = data.content || "";
    if (pathEl) {
      pathEl.textContent = data.exists ? "MEMORY.md" : "MEMORY.md（尚未创建）";
      pathEl.title = data.path || ctx.dir;
    }
    if (tokEl) tokEl.textContent = `~${Number(data.tokens || 0)} tok`;
    if (sw) {
      sw.classList.toggle("is-on", Boolean(data.enabled));
      sw.setAttribute("aria-checked", data.enabled ? "true" : "false");
    }
  } catch (err) {
    showToast(`读取项目记忆失败：${err.message}`);
  }
}

export async function saveSidePanelMemory(extraPatch = {}) {
  const ctx = getSidePanelWorkspace();
  const area = $("#sp-mem-area");
  const payload = { dir: ctx.dir, ...extraPatch };
  if (!("content" in payload) && area) payload.content = area.value;
  try {
    const data = await api("/api/workspace/memory", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.sidePanelMemory.data = data;
    state.sidePanelMemory.dirty = false;
    $("#sp-mem-path").textContent = data.exists ? "MEMORY.md" : "MEMORY.md（尚未创建）";
    $("#sp-mem-tokens").textContent = `~${Number(data.tokens || 0)} tok`;
    const sw = $("#sp-mem-toggle");
    if (sw) {
      sw.classList.toggle("is-on", Boolean(data.enabled));
      sw.setAttribute("aria-checked", data.enabled ? "true" : "false");
    }
    if (state.selectedId) loadDetail().catch(() => {});
    return data;
  } catch (err) {
    showToast(`保存项目记忆失败：${err.message}`);
    return null;
  }
}

// ---- Ctrl+K 全局快捷命令面板与跨会话全文搜索 ----

export function buildStaticCommands() {
  return [
    { group: "快捷命令", title: "新建会话", sub: "返回主界面开始新任务", tag: "命令", run: () => showHomeView() },
    { group: "快捷命令", title: "压缩当前会话早期上下文", sub: "无损折叠早期对话为精简摘要，释放上下文窗口", tag: "上下文", run: () => compactCurrentRun(6) },
    { group: "快捷命令", title: "打开侧面板：变更 Diff 与检查点回滚", sub: "查看当前 Git 变更、一键提交或回滚到历史隐藏快照", tag: "侧面板", run: () => { setSidePanelOpen(true); setSidePanelTab("diff"); } },
    { group: "快捷命令", title: "打开侧面板：轻量终端", sub: "在当前工作区或隔离分支直接运行构建/测试命令并一键把报错发给 AI", tag: "终端", run: () => { setSidePanelOpen(true); setSidePanelTab("terminal"); } },
    { group: "快捷命令", title: "开启 Git Worktree 隔离分支", sub: "为当前会话创建独立分支与工作目录，多任务并行互不干扰", tag: "Worktree", run: () => createCurrentRunWorktree() },
    { group: "快捷命令", title: "打开侧面板：项目记忆 (MEMORY.md)", sub: "编辑当前项目的持久规则与上下文记忆", tag: "侧面板", run: () => { setSidePanelOpen(true); setSidePanelTab("memory"); } },
    { group: "快捷命令", title: "打开侧面板：工作区文件", sub: "浏览并预览项目文件", tag: "侧面板", run: () => { setSidePanelOpen(true); setSidePanelTab("files"); } },
    { group: "快捷命令", title: "打开插件、MCP 与共享技能", sub: "管理 Codex / Antigravity / DSH 扩展与跨模型共享技能", tag: "插件", run: () => openExtensionsDialog() },
    { group: "快捷命令", title: "打开模型与订阅设置", sub: "管理账号登录与 API 配置", tag: "设置", run: () => openSettingsDialog() },
    { group: "快捷命令", title: "打开本地运行日志目录", sub: "查看 logs/workbench.log 排查异常与超时原因", tag: "诊断", run: () => api("/api/system/open-logs", { method: "POST", body: "{}" }).catch((e) => showToast(e.message)) },
    {
      group: "快捷命令",
      title: "维护并压缩本地数据库 (SQLite)",
      sub: "执行 WAL 刷盘、索引优化、空间回收与完整性自检",
      tag: "数据库",
      run: async () => {
        const res = await api("/api/system/db/maintain", { method: "POST", body: JSON.stringify({ vacuum: true }) });
        const kb = Math.round(Number(res.reclaimed_bytes || 0) / 1024);
        showToast(`数据库维护完成（自检：${res.integrity || "ok"}，释放 ${kb} KB）`, 3200);
      },
    },
    {
      group: "快捷命令",
      title: "导出本地数据库热备份 (.db)",
      sub: "通过 SQLite 在线热备安全导出完整会话与配置副本",
      tag: "备份",
      run: async () => {
        const res = await api("/api/system/db/backup", { method: "POST", body: JSON.stringify({ choose_dialog: true, redact_secrets: false }) });
        if (res.cancelled) return;
        const kb = Math.round(Number(res.size_bytes || 0) / 1024);
        showToast(`已导出热备份（${kb} KB）：${res.path}`, 3600);
      },
    },
    { group: "快捷命令", title: "切换权限：仅可查看", sub: "最安全只读模式，禁止修改文件", tag: "权限", run: () => setPermissionMode("read_only") },
    { group: "快捷命令", title: "切换权限：工作区内修改", sub: "允许在当前项目目录内读写与运行测试", tag: "权限", run: () => setPermissionMode("workspace_write") },
    { group: "快捷命令", title: "切换权限：完全权限", sub: "开放完整文件与命令执行权限", tag: "权限", run: () => setPermissionMode("full_access") },
    { group: "快捷命令", title: "刷新用量与余额", sub: "立即重新查询 Codex / Antigravity / DeepSeek 额度", tag: "额度", run: () => loadQuotas(true) },
  ];
}

export function renderCmdPaletteList() {
  const listEl = $("#cmd-palette-list");
  if (!listEl) return;
  const items = state.cmdPalette.items || [];
  listEl.innerHTML = "";
  if (!items.length) {
    listEl.innerHTML = '<div class="ext-empty">没有找到匹配的会话、消息、文件或命令</div>';
    return;
  }
  let lastGroup = "";
  items.forEach((item, idx) => {
    if (item.group !== lastGroup) {
      lastGroup = item.group;
      const g = document.createElement("div");
      g.className = "cmd-group-label";
      g.textContent = lastGroup;
      listEl.appendChild(g);
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cmd-item" + (idx === state.cmdPalette.selectedIdx ? " is-selected" : "");
    btn.innerHTML = `
      <div class="cmd-item-main">
        <div class="cmd-item-title">${escapeHtml(item.title)}</div>
        ${item.sub ? `<div class="cmd-item-sub">${escapeHtml(item.sub)}</div>` : ""}
      </div>
      ${item.tag ? `<span class="cmd-item-tag">${escapeHtml(item.tag)}</span>` : ""}
    `;
    btn.addEventListener("mouseenter", () => {
      state.cmdPalette.selectedIdx = idx;
      listEl.querySelectorAll(".cmd-item").forEach((el, i) => el.classList.toggle("is-selected", i === idx));
    });
    btn.addEventListener("click", () => executeCmdPaletteItem(item));
    listEl.appendChild(btn);
  });
  const activeEl = listEl.querySelector(".cmd-item.is-selected");
  activeEl?.scrollIntoView({ block: "nearest" });
}

export async function jumpToRunAndMessage(runId, messageId = null) {
  await selectRun(runId);
  if (messageId) {
    const card = document.querySelector(`[data-msg-id="${messageId}"]`);
    if (card) {
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      card.classList.remove("msg-flash");
      void card.offsetWidth;
      card.classList.add("msg-flash");
    }
  }
}

export function executeCmdPaletteItem(item) {
  closeCmdPalette();
  if (item && typeof item.run === "function") {
    Promise.resolve(item.run()).catch((err) => showToast(err.message));
  }
}

export async function queryCmdPalette(rawQuery) {
  const q = String(rawQuery || "").trim();
  const qLow = q.toLowerCase();
  const cmds = buildStaticCommands().filter((c) => !qLow || `${c.title} ${c.sub} ${c.tag}`.toLowerCase().includes(qLow));
  const items = [];

  if (!q) {
    // 空查询时展示最近会话 + 全部快捷命令
    for (const r of (state.runs || []).slice(0, 6)) {
      items.push({
        group: "最近会话",
        title: r.title,
        sub: r.workspace_dir || "",
        tag: r.mode === "collaboration" ? "协作" : "对话",
        run: () => jumpToRunAndMessage(r.id),
      });
    }
    items.push(...cmds);
    state.cmdPalette.items = items;
    state.cmdPalette.selectedIdx = 0;
    renderCmdPaletteList();
    return;
  }

  try {
    const ctx = getSidePanelWorkspace();
    const data = await api(`/api/search?q=${encodeURIComponent(q)}&dir=${encodeURIComponent(ctx.dir)}`);
    if (state.cmdPalette.query.trim() !== q) return;
    for (const r of data.runs || []) {
      items.push({
        group: "匹配会话",
        title: r.title,
        sub: r.snippet || "",
        tag: r.archived ? "已归档" : (r.mode === "collaboration" ? "协作" : "对话"),
        run: () => jumpToRunAndMessage(r.id),
      });
    }
    for (const m of data.messages || []) {
      items.push({
        group: "匹配消息内容",
        title: `${m.run_title} · ${m.sender_name}`,
        sub: m.snippet || "",
        tag: "直达消息",
        run: () => jumpToRunAndMessage(m.run_id, m.message_id),
      });
    }
    for (const f of data.files || []) {
      items.push({
        group: "工作区文件",
        title: f.name,
        sub: f.path,
        tag: "预览文件",
        run: async () => {
          setSidePanelOpen(true);
          setSidePanelTab("files");
          state.sidePanelFiles.dir = ctx.dir;
          state.sidePanelFiles.projectId = ctx.projectId;
          await loadSidePanelPreview(f.path, null);
        },
      });
    }
  } catch {}

  items.push(...cmds);
  state.cmdPalette.items = items;
  state.cmdPalette.selectedIdx = 0;
  renderCmdPaletteList();
}

export function openCmdPalette() {
  const ov = $("#cmd-palette-overlay");
  const inp = $("#cmd-palette-input");
  const box = $("#cmd-palette");
  if (!ov || !inp) return;
  if (box) {
    delete box.dataset.userDragged;
    box.style.position = "";
    box.style.margin = "";
    box.style.left = "";
    box.style.top = "";
    box.style.right = "";
    box.style.bottom = "";
  }
  closeModelPopover();
  closeCollabPopovers();
  closePermissionPopover();
  closeStatsPopover();
  state.cmdPalette.open = true;
  state.cmdPalette.query = "";
  inp.value = "";
  ov.hidden = false;
  inp.focus();
  queryCmdPalette("");
}

export function closeCmdPalette() {
  const ov = $("#cmd-palette-overlay");
  if (ov) ov.hidden = true;
  state.cmdPalette.open = false;
}

export function initCmdPalette() {
  $("#open-cmd-palette")?.addEventListener("click", openCmdPalette);
  $("#cmd-palette-overlay")?.addEventListener("click", (e) => {
    if (e.target.id === "cmd-palette-overlay") closeCmdPalette();
  });
  const inp = $("#cmd-palette-input");
  inp?.addEventListener("input", () => {
    state.cmdPalette.query = inp.value;
    clearTimeout(state.cmdPalette.timer);
    state.cmdPalette.timer = setTimeout(() => queryCmdPalette(inp.value), 120);
  });
  inp?.addEventListener("keydown", (e) => {
    const len = state.cmdPalette.items.length;
    if (e.key === "Escape") {
      e.preventDefault();
      closeCmdPalette();
    } else if (e.key === "ArrowDown" && len) {
      e.preventDefault();
      state.cmdPalette.selectedIdx = (state.cmdPalette.selectedIdx + 1) % len;
      renderCmdPaletteList();
    } else if (e.key === "ArrowUp" && len) {
      e.preventDefault();
      state.cmdPalette.selectedIdx = (state.cmdPalette.selectedIdx - 1 + len) % len;
      renderCmdPaletteList();
    } else if (e.key === "Enter" && len) {
      e.preventDefault();
      executeCmdPaletteItem(state.cmdPalette.items[state.cmdPalette.selectedIdx]);
    }
  });
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if (state.cmdPalette.open) closeCmdPalette();
      else openCmdPalette();
    }
  });
}

export function refreshSidePanelTab() {
  if (!state.sidePanelOpen) return;
  if (state.sidePanelTab === "files") loadSidePanelFiles(state.sidePanelFiles.subpath || "");
  else if (state.sidePanelTab === "diff") loadSidePanelDiff();
  else if (state.sidePanelTab === "terminal") syncTerminalCwd();
  else if (state.sidePanelTab === "memory") loadSidePanelMemory();
  else if (state.sidePanelTab === "report") renderSidePanelReport();
}

export function initSidePanel() {
  // 恢复上次侧面板状态与便签内容
  const savedNotes = localStorage.getItem(STORAGE_SP_NOTES) || "";
  const notesEl = $("#sp-notes-area");
  if (notesEl) {
    notesEl.value = savedNotes;
    notesEl.addEventListener("input", () => {
      localStorage.setItem(STORAGE_SP_NOTES, notesEl.value);
    });
  }

  $("#toggle-sidepanel-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    setSidePanelOpen(!state.sidePanelOpen);
  });
  $("#sp-close-btn")?.addEventListener("click", () => setSidePanelOpen(false));
  $("#sp-swap-btn")?.addEventListener("click", () => swapSidePanelPosition());
  $("#sp-fullscreen-btn")?.addEventListener("click", () => setSidePanelFullscreen(!state.sidePanelFullscreen));

  document.querySelectorAll(".sp-tab[data-sp-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setSidePanelTab(btn.dataset.spTab));
  });

  // Diff & 隐藏检查点事件
  $("#sp-diff-select")?.addEventListener("change", (e) => {
    loadSidePanelDiff(e.target.value || "");
  });
  $("#sp-diff-refresh")?.addEventListener("click", () => loadSidePanelDiff());
  $("#sp-diff-capture")?.addEventListener("click", async () => {
    const ctx = getSidePanelWorkspace();
    try {
      await api("/api/workspace/checkpoints/capture", {
        method: "POST",
        body: JSON.stringify({ dir: ctx.dir, run_id: state.selectedId || 0, label: "手动快照" }),
      });
      await loadSidePanelDiff();
      showToast("已保存隐藏检查点快照（不污染 Git 提交历史）", 2000);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("#sp-diff-restore")?.addEventListener("click", async () => {
    const ref = state.sidePanelDiff.baseRef;
    if (!ref) return;
    if (!confirm("确定将当前工作区回滚到所选隐藏检查点吗？\n（回滚前会自动保存一份「回滚前自动备份」检查点，可随时撤销。）")) return;
    const ctx = getSidePanelWorkspace();
    try {
      const res = await api("/api/workspace/checkpoints/restore", {
        method: "POST",
        body: JSON.stringify({ dir: ctx.dir, run_id: state.selectedId || 0, ref }),
      });
      await loadSidePanelDiff("");
      showToast(`已回滚工作区（恢复 ${res.restored_files} 个文件，清理 ${res.removed_files} 个新增文件）`, 3000);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("#sp-diff-comments-clear")?.addEventListener("click", () => {
    state.sidePanelDiff.comments = [];
    renderDiffCommentsBar();
  });
  $("#sp-commit-draft")?.addEventListener("click", async () => {
    const ctx = getSidePanelWorkspace();
    const inputEl = $("#sp-commit-msg");
    try {
      const res = await api("/api/workspace/git/draft-commit", {
        method: "POST",
        body: JSON.stringify({ dir: ctx.dir }),
      });
      if (!res.has_changes) {
        showToast(res.summary || "工作区暂无待提交改动");
        return;
      }
      if (inputEl) {
        inputEl.value = res.message || "";
        inputEl.focus();
      }
      showToast("已起草提交说明，确认后点击「提交」", 1800);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("#sp-commit-submit")?.addEventListener("click", async () => {
    const ctx = getSidePanelWorkspace();
    const inputEl = $("#sp-commit-msg");
    const msg = (inputEl?.value || "").trim();
    if (!msg) {
      showToast("请先输入提交说明，或点击「起草」自动生成");
      inputEl?.focus();
      return;
    }
    try {
      const res = await api("/api/workspace/git/commit", {
        method: "POST",
        body: JSON.stringify({ dir: ctx.dir, message: msg, stage_all: true }),
      });
      if (inputEl) inputEl.value = "";
      await loadSidePanelDiff("");
      showToast(`已提交至 ${res.branch || "当前分支"}（${res.commit || ""}）`, 2600);
    } catch (err) {
      showToast(err.message, 3600);
    }
  });
  initTerminalTab();
  $("#sp-diff-comments-send")?.addEventListener("click", () => {
    const notes = state.sidePanelDiff.comments || [];
    if (!notes.length) return;
    const lines = ["请根据以下 Diff 行内审阅批注修改代码：", ""];
    notes.forEach((n, idx) => {
      lines.push(`${idx + 1}. \`${n.path}:${n.line}\`${n.code ? `（\`${n.code}\`）` : ""}：${n.comment}`);
    });
    const text = lines.join("\n");
    const targetInput = state.selectedId ? $("#message") : $("#home-input");
    if (targetInput) {
      targetInput.value = targetInput.value.trim() ? `${targetInput.value.trim()}\n\n${text}` : text;
      targetInput.focus();
      state.sidePanelDiff.comments = [];
      renderDiffCommentsBar();
      showToast("已将审阅批注汇总填入输入框", 1800);
    }
  });

  // 项目记忆 MEMORY.md 事件
  $("#sp-mem-save")?.addEventListener("click", async () => {
    const saved = await saveSidePanelMemory();
    if (saved) showToast(`已保存至 ${saved.path}`, 2000);
  });
  $("#sp-mem-toggle")?.addEventListener("click", async () => {
    const cur = Boolean(state.sidePanelMemory.data?.enabled ?? true);
    const saved = await saveSidePanelMemory({ enabled: !cur });
    if (saved) showToast(saved.enabled ? "已开启 MEMORY.md 自动注入" : "已暂停 MEMORY.md 自动注入", 1600);
  });
  $("#sp-mem-tpl")?.addEventListener("click", () => {
    const area = $("#sp-mem-area");
    const tpl = state.sidePanelMemory.data?.template || "";
    if (!area || !tpl) return;
    if (area.value.trim() && !confirm("当前已有记忆内容，确定在末尾追加模板吗？")) return;
    area.value = area.value.trim() ? `${area.value.trim()}\n\n${tpl}` : tpl;
    area.focus();
  });
  $("#sp-mem-area")?.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      saveSidePanelMemory().then((saved) => {
        if (saved) showToast("已保存 MEMORY.md", 1500);
      });
    }
  });

  $("#sp-files-up")?.addEventListener("click", () => {
    const parts = (state.sidePanelFiles.subpath || "").split("/").filter(Boolean);
    parts.pop();
    loadSidePanelFiles(parts.join("/"));
  });
  $("#sp-files-refresh")?.addEventListener("click", () => loadSidePanelFiles(state.sidePanelFiles.subpath || ""));
  $("#sp-files-open")?.addEventListener("click", async () => {
    const ctx = getSidePanelWorkspace();
    try {
      if (ctx.projectId) await api(`/api/projects/${ctx.projectId}/open`, { method: "POST", body: "{}" });
      else if (state.selectedId) await api(`/api/runs/${state.selectedId}/open-workspace`, { method: "POST", body: "{}" });
      else showToast(`当前目录：${ctx.dir}`);
    } catch (err) { showToast(err.message); }
  });
  $("#sp-preview-close")?.addEventListener("click", () => {
    $("#sp-file-preview").hidden = true;
    state.sidePanelFiles.preview = null;
  });
  $("#sp-preview-attach")?.addEventListener("click", () => {
    const f = state.sidePanelFiles.preview;
    if (!f) return;
    const item = { name: f.path || f.name, kind: "file", size: f.size || 0, content: f.content || "" };
    if ($("#detail-view").hidden) {
      state.homeAttachments.push(item);
      renderChips($("#home-attach-chips"), state.homeAttachments);
    } else {
      state.attachments.push(item);
      renderChips($("#attach-chips"), state.attachments);
    }
    showToast(`已引用文件：${item.name}`);
  });
  $("#sp-report-copy")?.addEventListener("click", () => {
    if (!state.latestReportMd) return showToast("暂无可复制的报告");
    copyText(state.latestReportMd);
  });
  $("#sp-report-export")?.addEventListener("click", () => {
    if (!state.latestReportMd) return showToast("暂无可导出的报告");
    const blob = new Blob([state.latestReportMd], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(state.selectedRun?.title || "报告").replace(/[\\/:*?"<>|]/g, "_")}.md`;
    a.click();
    URL.revokeObjectURL(url);
  });
  $("#sp-notes-send")?.addEventListener("click", () => {
    const txt = ($("#sp-notes-area")?.value || "").trim();
    if (!txt) return showToast("便签内容为空");
    const target = $("#detail-view").hidden ? $("#home-input") : $("#message");
    target.value = target.value ? `${target.value}\n${txt}` : txt;
    target.focus();
    showToast("已填入输入框");
  });

  // 拖动侧面板标题栏（或详情页主面板标题栏）即可与另一侧交换位置
  function bindSwapDrag(handleEl, sourceIsSidePanel) {
    if (!handleEl) return;
    handleEl.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest("button, input, select, textarea, a")) return;
      if (!state.sidePanelOpen || state.sidePanelFullscreen) return;
      const split = $("#workspace-split");
      const overlay = $("#swap-drop-overlay");
      const splitRect = split.getBoundingClientRect();
      const startX = e.clientX;
      let dragging = false;
      let willSwap = false;

      // 判断目标“对面”是在左半边还是右半边
      const currentlyOnLeft = sourceIsSidePanel
        ? state.sidePanelSide === "left"
        : state.sidePanelSide !== "left";
      const targetSide = currentlyOnLeft ? "right" : "left";

      const onMove = (ev) => {
        if (!dragging) {
          if (Math.abs(ev.clientX - startX) < 10) return;
          dragging = true;
          document.body.classList.add("is-dragging-modal");
        }
        const relX = (ev.clientX - splitRect.left) / Math.max(1, splitRect.width);
        willSwap = targetSide === "left" ? relX < 0.48 : relX > 0.52;
        if (willSwap) {
          overlay.hidden = false;
          overlay.classList.toggle("drop-left", targetSide === "left");
          overlay.classList.toggle("drop-right", targetSide === "right");
        } else {
          overlay.hidden = true;
        }
      };

      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        document.body.classList.remove("is-dragging-modal");
        overlay.hidden = true;
        if (dragging && willSwap) {
          swapSidePanelPosition();
        }
      };

      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }

  bindSwapDrag($("#sp-drag-head"), true);
  bindSwapDrag($(".detail-header"), false);
  applySidePanelState(false);

  if (!document._msgFileLinkBound) {
    document._msgFileLinkBound = true;
    document.addEventListener("click", (e) => {
      const a = e.target?.closest?.("a.msg-file-link[data-file-uri]");
      if (!a) return;
      e.preventDefault();
      openLocalFileLink(a.dataset.fileUri || "");
    });
  }
}

export async function openLocalFileLink(rawUri) {
  if (!rawUri) return;
  let cleaned = String(rawUri).trim().replace(/#.*$/, "");
  try { cleaned = decodeURIComponent(cleaned); } catch (_) {}
  if (/^file:\/\//i.test(cleaned)) {
    cleaned = cleaned.replace(/^file:\/+/i, "");
    // Windows 盘符路径（E:/...），POSIX 路径补回前导斜杠
    if (!/^[a-zA-Z]:[\\/]/.test(cleaned)) cleaned = "/" + cleaned;
  }
  const norm = cleaned.replace(/\\/g, "/");
  const ctx = getSidePanelWorkspace();
  const wsNorm = String(ctx.dir || "").replace(/\\/g, "/").replace(/\/+$/, "");

  // 若目标位于当前工作区内，直接打开侧栏「文件」预览
  if (wsNorm && norm.toLowerCase().startsWith((wsNorm + "/").toLowerCase())) {
    const rel = norm.slice(wsNorm.length + 1);
    if (rel) {
      setSidePanelOpen(true);
      setSidePanelTab("files");
      state.sidePanelFiles.dir = ctx.dir;
      state.sidePanelFiles.projectId = ctx.projectId;
      try {
        await loadSidePanelPreview(rel, null);
        return;
      } catch (_) {}
    }
  }

  // 否则交由本机系统安全打开/在资源管理器中定位
  try {
    await api("/api/system/open-path", {
      method: "POST",
      body: JSON.stringify({ path: cleaned }),
    });
  } catch (err) {
    showToast(`无法打开路径：${err.message}`, 2400);
  }
}
