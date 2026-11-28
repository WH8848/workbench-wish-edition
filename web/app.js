import { initDraggableFloatings, initDraggableModals, initInputContextMenu, initLazyTraceDisclosure, initResizers, initWindowChrome } from "./modules/window_chrome.js";
import { initTimelineWindow } from "./modules/timeline.js";
import { scrollFollow } from "./modules/scroll_follow.js";
import { closeStatsPopover, getRunQueue, loadDetail, openStatsPopover, renderChips, renderQueuedPanel, renderSendModeToggle, saveDraft, sendAction, sendMessagePayload, submitHomePrompt, submitUserMessage, toggleSendMode } from "./modules/chat.js";
import { connectEventStream } from "./modules/stream.js";
import { bindComposerPasteAndDrop, collectMemberRows, defaultRolesForMode, loadExtensions, loadProviderIntoForm, openCreateDialog, openExtensionsDialog, openMembersDialog, openReportDialog, openSettingsDialog, openSkillEditor, readFilesInto, renderExtensionsDialog, renderMemberRows, renderProviderList, startNewProviderForm, updateCliAuthCard } from "./modules/modals.js";
import { closeCollabPopovers, closeModelPopover, closePermissionPopover, loadProviders, loadQuotas, openModelPopover, renderPermissionTriggers, saveAutoRoute, setPermissionMode, toggleCollabPopover, togglePermissionPopover, updateModelTriggerLabels } from "./modules/providers_ui.js";
import { closeProjectMenu, getActiveProject, handleProjectMenuAction, initRunContextMenu, loadFilesList, loadProjects, loadRuns, openFilesDialog, openProjectDialog, openQuickInput, renderProjectTree, selectRun, showHomeView, syncHomeProjectLabel, updateHomeProjectSelect } from "./modules/sidebar.js";
import { initCmdPalette, initSidePanel, setSidePanelFullscreen } from "./modules/sidepanel.js";
import { $, STORAGE_DRAFT_PREFIX, STORAGE_LAST_RUN, state } from "./modules/state.js";
import { api, copyText, showToast } from "./modules/utils.js";

// ---- 事件绑定 ----

function bindEvents() {
  $("#new-run").addEventListener("click", showHomeView);
  $("#open-create-adv").addEventListener("click", openCreateDialog);
  $("#home-advanced-btn").addEventListener("click", openCreateDialog);
  $("#refresh").addEventListener("click", () => loadRuns(true).catch(() => {}));
  $("#refresh-quotas").addEventListener("click", () => loadQuotas(true));
  $("#home-perm-trigger")?.addEventListener("click", (e) => {
    e.stopPropagation();
    togglePermissionPopover(e.currentTarget);
  });
  $("#detail-perm-trigger")?.addEventListener("click", (e) => {
    e.stopPropagation();
    togglePermissionPopover(e.currentTarget);
  });
  document.querySelectorAll(".perm-opt").forEach((opt) => {
    opt.addEventListener("click", (e) => {
      e.stopPropagation();
      setPermissionMode(opt.dataset.permOpt);
    });
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#permission-popover") && !e.target.closest(".perm-trigger")) {
      closePermissionPopover();
    }
  });
  renderPermissionTriggers();

  $("#open-extensions")?.addEventListener("click", openExtensionsDialog);
  $("#ext-refresh-btn")?.addEventListener("click", async () => {
    await loadExtensions(false);
    showToast("已刷新插件、MCP 与技能列表", 1400);
  });
  $("#ext-new-skill-btn")?.addEventListener("click", () => {
    state.extTab = "skills";
    renderExtensionsDialog();
    openSkillEditor(null);
  });
  $("#ext-skill-cancel")?.addEventListener("click", () => {
    $("#ext-skill-form").hidden = true;
    state.editingSkillId = null;
  });
  $("#ext-skill-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/extensions/skills", {
        method: "POST",
        body: JSON.stringify({
          id: state.editingSkillId || undefined,
          name: $("#ext-skill-name").value.trim(),
          description: $("#ext-skill-desc").value.trim(),
          content: $("#ext-skill-content").value.trim(),
          enabled: true,
        }),
      });
      $("#ext-skill-form").hidden = true;
      state.editingSkillId = null;
      state.extTab = "skills";
      await loadExtensions(true);
      showToast("已保存工作台共享技能", 1800);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("#ext-enable-dsh-btn")?.addEventListener("click", async () => {
    try {
      await api("/api/providers/enable-dsh", { method: "POST", body: "{}" });
      await loadProviders();
      await loadExtensions(true);
      showToast("已接入 DeepSeek Harness (dsh) 引擎，可在模型下拉菜单中直接选用", 2800);
    } catch (err) {
      showToast(err.message);
    }
  });
  document.querySelectorAll(".ext-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.extTab = btn.dataset.extTab || "apps";
      renderExtensionsDialog();
    });
  });
  document.querySelectorAll(".ext-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.extSource = btn.dataset.extSrc || "all";
      renderExtensionsDialog();
    });
  });
  $("#ext-search-input")?.addEventListener("input", (e) => {
    state.extQuery = e.target.value || "";
    renderExtensionsDialog();
  });

  $("#open-settings").addEventListener("click", openSettingsDialog);
  $("#error-settings").addEventListener("click", openSettingsDialog);
  $("#error-retry").addEventListener("click", () => sendAction("retry"));
  $("#create-go-settings").addEventListener("click", () => { $("#create-dialog").close(); openSettingsDialog(); });

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => document.getElementById(btn.dataset.close)?.close());
  });

  // 项目管理与工作区文件事件
  $("#add-project-btn").addEventListener("click", () => openProjectDialog(null));
  $("#toggle-archived").addEventListener("click", async () => {
    state.showArchived = !state.showArchived;
    $("#toggle-archived").style.color = state.showArchived ? "var(--accent-hover)" : "";
    await loadRuns(true);
    showToast(state.showArchived ? "已显示归档会话" : "已隐藏归档会话");
  });
  $("#home-project-select").addEventListener("change", (e) => {
    state.activeProjectId = e.target.value ? Number(e.target.value) : null;
    syncHomeProjectLabel();
    renderProjectTree();
  });
  $("#home-files-btn").addEventListener("click", () => {
    const p = getActiveProject();
    openFilesDialog({ projectId: p?.id || null, dir: p?.path || state.defaultWorkspace, title: p?.name || "工作区" });
  });
  $("#btn-files").addEventListener("click", () => {
    if (!state.selectedRun) return;
    openFilesDialog({
      projectId: state.selectedRun.project_id || null,
      dir: state.selectedRun.workspace_dir || state.defaultWorkspace,
      title: state.selectedRun.title,
    });
  });

  $("#project-menu").querySelectorAll("[data-pm]").forEach((btn) => {
    btn.addEventListener("click", () => handleProjectMenuAction(btn.dataset.pm));
  });

  $("#proj-pick-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/system/pick-folder", {
        method: "POST",
        body: JSON.stringify({ initial_dir: $("#proj-path").value.trim() || state.defaultWorkspace }),
      });
      if (res.path) {
        $("#proj-path").value = res.path;
        if (!$("#proj-name").value.trim()) {
          const parts = res.path.replace(/[\\/]+$/, "").split(/[\\/]/);
          $("#proj-name").value = parts[parts.length - 1] || res.path;
        }
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("#project-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pid = $("#proj-id").value;
    const payload = {
      path: $("#proj-path").value.trim(),
      name: $("#proj-name").value.trim(),
      section: $("#proj-section").value.trim() || "默认",
      create_dir: $("#proj-create-dir").checked,
    };
    try {
      const res = await api(pid ? `/api/projects/${pid}` : "/api/projects", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      $("#project-dialog").close();
      await loadProjects();
      if (!pid && res.project) {
        state.activeProjectId = res.project.id;
        updateHomeProjectSelect();
        renderProjectTree();
      }
      showToast(pid ? "已更新项目设置" : "已添加项目");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("#files-up-btn").addEventListener("click", () => {
    const parts = (state.filesContext.subpath || "").split("/").filter(Boolean);
    parts.pop();
    loadFilesList(parts.join("/")).catch((err) => showToast(err.message));
  });
  $("#files-open-explorer").addEventListener("click", async () => {
    const ctx = state.filesContext;
    try {
      if (ctx.projectId) {
        await api(`/api/projects/${ctx.projectId}/open`, { method: "POST", body: "{}" });
      } else if (state.selectedId) {
        await api(`/api/runs/${state.selectedId}/open-workspace`, { method: "POST", body: "{}" });
      }
    } catch (err) { showToast(err.message); }
  });
  $("#preview-attach-btn").addEventListener("click", () => {
    const f = state.filesContext.preview;
    if (!f) return;
    if (state.selectedId) {
      state.attachments.push({ name: f.path, content: f.content });
      renderChips($("#attach-chips"), state.attachments);
    } else {
      state.homeAttachments.push({ name: f.path, content: f.content });
      renderChips($("#home-attach-chips"), state.homeAttachments);
    }
    $("#files-dialog").close();
    showToast(`已引用文件：${f.path}`);
  });

  // 快捷模型选择器绑定（含四阶段独立选择）
  $("#home-model-trigger").addEventListener("click", (e) => {
    e.stopPropagation();
    openModelPopover($("#home-model-trigger"), "home");
  });
  $("#detail-model-trigger").addEventListener("click", (e) => {
    e.stopPropagation();
    openModelPopover($("#detail-model-trigger"), "detail");
  });
  document.querySelectorAll(".stage-pill[data-stage-role]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openModelPopover(btn, "stage", { role: btn.dataset.stageRole });
    });
  });
  $("#mp-open-settings").addEventListener("click", () => {
    closeModelPopover();
    openSettingsDialog();
  });
  $("#effort-submenu").addEventListener("mouseenter", () => clearTimeout(state.submenuCloseTimer));
  document.querySelectorAll(".stat-pill[data-stat-tab]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openStatsPopover(btn.dataset.statTab, btn);
    });
  });
  document.addEventListener("click", (e) => {
    if (
      !e.target.closest("#project-menu") &&
      !e.target.closest(".act-more")
    ) {
      closeProjectMenu();
    }
    if (
      !e.target.closest("#model-popover") &&
      !e.target.closest("#effort-submenu") &&
      !e.target.closest(".model-trigger") &&
      !e.target.closest(".stage-pill") &&
      !e.target.closest(".member-pill")
    ) {
      closeModelPopover();
    }
    if (
      !e.target.closest("#stats-popover") &&
      !e.target.closest(".stat-pill")
    ) {
      closeStatsPopover();
    }
    if (
      !e.target.closest("#collab-stages-popover") &&
      !e.target.closest("#home-stages-trigger") &&
      !e.target.closest("#model-popover") &&
      !e.target.closest("#effort-submenu")
    ) {
      closeCollabPopovers();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeModelPopover();
      closeCollabPopovers();
      closeProjectMenu();
      closeStatsPopover();
      const lb = $("#img-lightbox");
      if (lb && !lb.hidden) { lb.hidden = true; return; }
      if (state.sidePanelFullscreen) setSidePanelFullscreen(false);
    }
    if (!$("#project-menu").hidden) {
      const k = e.key.toLowerCase();
      if (k === "p") { e.preventDefault(); handleProjectMenuAction("pin"); }
      else if (k === "e") { e.preventDefault(); handleProjectMenuAction("edit"); }
      else if (k === "f") { e.preventDefault(); handleProjectMenuAction("files"); }
      else if (k === "o") { e.preventDefault(); handleProjectMenuAction("open"); }
      else if (k === "a") { e.preventDefault(); handleProjectMenuAction("archive"); }
    }
  });

  // 主页模式切换
  document.querySelectorAll("[data-home-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.homeMode = btn.dataset.homeMode;
      document.querySelectorAll("[data-home-mode]").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.homeMode !== "collaboration") closeCollabPopovers();
      updateModelTriggerLabels();
    });
  });

  $("#home-stages-trigger")?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleCollabPopover("#collab-stages-popover", $("#home-stages-trigger"));
  });
  $("#home-auto-route-toggle")?.addEventListener("click", (e) => {
    e.stopPropagation();
    state.autoRoute.enabled = !state.autoRoute.enabled;
    saveAutoRoute();
    updateModelTriggerLabels();
    const pop = $("#collab-stages-popover");
    const anchor = $("#home-stages-trigger");
    if (pop && !pop.hidden && anchor) {
      const rect = anchor.getBoundingClientRect();
      const top = rect.top - (pop.offsetHeight || 220) - 8;
      pop.style.top = `${Math.round(top < 12 ? rect.bottom + 8 : top)}px`;
    }
    showToast(state.autoRoute.enabled ? "已开启执行按难度分流" : "已关闭自动分流（按固定执行模型）", 1800);
  });
  document.querySelectorAll(".route-target-pill[data-route-tier]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      openModelPopover(btn, "route", { tier: btn.dataset.routeTier });
    });
  });

  // 主页输入发送
  $("#home-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submitHomePrompt();
    }
  });
  $("#home-composer").addEventListener("submit", (e) => { e.preventDefault(); submitHomePrompt(); });
  $("#home-attach-btn").addEventListener("click", () => $("#home-attach-input").click());
  $("#home-attach-input").addEventListener("change", async (e) => {
    await readFilesInto(e.target.files, state.homeAttachments, $("#home-attach-chips"));
    e.target.value = "";
  });
  bindComposerPasteAndDrop($("#home-composer"), $("#home-input"), () => state.homeAttachments, $("#home-attach-chips"));
  bindComposerPasteAndDrop($("#message-form"), $("#message"), () => state.attachments, $("#attach-chips"));
  $("#img-lightbox")?.addEventListener("click", () => { $("#img-lightbox").hidden = true; });

  // 详情头按钮
  $("#btn-primary-action").addEventListener("click", () => sendAction($("#btn-primary-action").dataset.action));
  $("#btn-restart")?.addEventListener("click", async () => {
    const runId = state.selectedId;
    if (!runId) return;
    const reason = await openQuickInput({
      title: "从头重做",
      label: "调整或重做说明（可选）",
      placeholder: "例如：保留主体方案，只修复边界报错 / 或换一种更简洁的写法",
      hint: "从协调阶段重新开始四阶段流程；填写的说明会发给协调员参考，留空也可直接重新规划。",
      submitText: "从头重做",
      allowEmpty: true,
    });
    if (reason === null) return;
    try {
      await api(`/api/runs/${runId}/actions`, {
        method: "POST",
        body: JSON.stringify({ action: "restart", reason: reason.trim() }),
      });
      await loadRuns(true);
      showToast("已从协调阶段重新开始", 1800);
    } catch (err) {
      showToast(err.message);
    }
  });
  $("#btn-members").addEventListener("click", openMembersDialog);
  $("#btn-report").addEventListener("click", openReportDialog);
  $("#btn-workspace").addEventListener("click", async () => {
    if (!state.selectedId) return;
    try {
      const res = await api(`/api/runs/${state.selectedId}/open-workspace`, { method: "POST", body: "{}" });
      showToast(`已打开目录：${res.path}`);
    } catch (err) { showToast(err.message); }
  });
  $("#btn-delete").addEventListener("click", async () => {
    if (!state.selectedRun) return;
    if (!confirm(`确定删除会话「${state.selectedRun.title}」吗？`)) return;
    const id = state.selectedRun.id;
    try {
      await api(`/api/runs/${id}`, { method: "DELETE" });
      localStorage.removeItem(STORAGE_DRAFT_PREFIX + id);
      showHomeView();
      await loadRuns(false);
      showToast("已删除会话");
    } catch (err) { showToast(err.message); }
  });

  // 详情输入发送：发送按钮与 Enter 均严格按左侧模式按钮（排队等待 / 直接发送）执行
  const msgInput = $("#message");
  msgInput.addEventListener("input", saveDraft);
  msgInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submitUserMessage(null, { allowStop: false });
    }
  });
  $("#message-form").addEventListener("submit", (e) => { e.preventDefault(); submitUserMessage(null, { allowStop: true }); });
  $("#send-mode-btn")?.addEventListener("click", toggleSendMode);
  renderSendModeToggle();
  $("#queued-flush-btn")?.addEventListener("click", async () => {
    const q = getRunQueue();
    if (!q.length) return;
    const nextItem = q.shift();
    if (state.editingQueueItem?.item === nextItem) state.editingQueueItem = null;
    renderQueuedPanel(true);
    if (nextItem) await sendMessagePayload(nextItem.content, nextItem.attachments, true);
  });
  $("#queued-clear-btn")?.addEventListener("click", () => {
    const q = getRunQueue();
    q.length = 0;
    if (state.editingQueueItem?.runId === state.selectedId) state.editingQueueItem = null;
    renderQueuedPanel(true);
    showToast("已清空排队消息", 1400);
  });
  $("#attach-btn").addEventListener("click", () => $("#attach-input").click());
  $("#attach-input").addEventListener("change", async (e) => {
    await readFilesInto(e.target.files, state.attachments, $("#attach-chips"));
    e.target.value = "";
  });

  $("#messages").addEventListener("click", (e) => {
    const btn = e.target.closest(".copy");
    if (!btn) return;
    const pre = btn.closest(".code-wrap")?.querySelector("pre");
    if (pre) copyText(pre.textContent);
  });

  // 高级新建弹窗
  $("#create-form").querySelectorAll('input[name="mode"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      $("#acceptance-field").hidden = radio.value === "direct";
      renderMemberRows($("#member-editor"), defaultRolesForMode(radio.value), $("#create-engine").value);
    });
  });
  $("#create-engine").addEventListener("change", () => {
    const mode = $("#create-form").querySelector('input[name="mode"]:checked').value;
    renderMemberRows($("#member-editor"), defaultRolesForMode(mode), $("#create-engine").value);
  });
  $("#create-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const mode = e.target.querySelector('input[name="mode"]:checked').value;
    const title = $("#create-title").value.trim();
    const goal = $("#create-goal").value.trim();
    const acceptance = mode === "collaboration" ? $("#create-acceptance").value.trim() : "";
    const workspace_dir = $("#create-workspace").value.trim();
    const members = collectMemberRows($("#member-editor"));
    const autoStart = $("#create-autostart").checked;
    const activeProj = getActiveProject();
    try {
      const created = await api("/api/runs", {
        method: "POST",
        body: JSON.stringify({
          title,
          goal,
          acceptance,
          mode,
          members,
          workspace_dir,
          project_id: activeProj && activeProj.path === workspace_dir ? activeProj.id : null,
        }),
      });
      $("#create-dialog").close();
      $("#home-input").value = "";
      await selectRun(created.id);
      if (autoStart) await sendAction("start");
      else await loadRuns(true);
    } catch (err) { showToast(err.message); }
  });

  // 调整成员弹窗
  $("#members-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.selectedId) return;
    try {
      await api(`/api/runs/${state.selectedId}/members`, {
        method: "POST",
        body: JSON.stringify({
          members: collectMemberRows($("#edit-member-editor")),
          workspace_dir: $("#edit-workspace").value.trim(),
        }),
      });
      $("#members-dialog").close();
      await loadDetail();
      showToast("已更新成员配置");
    } catch (err) { showToast(err.message); }
  });

  // 报告导出
  $("#report-copy").addEventListener("click", () => copyText(state.latestReportMd));
  $("#report-download").addEventListener("click", () => {
    const blob = new Blob([state.latestReportMd], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(state.selectedRun?.title || "报告").replace(/[\\/:*?"<>|]/g, "_")}.md`;
    a.click();
    URL.revokeObjectURL(url);
  });

  // 设置弹窗
  $("#add-provider-btn").addEventListener("click", startNewProviderForm);
  $("#cli-login-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/cli/login", { method: "POST", body: JSON.stringify({ kind: $("#pf-kind").value }) });
      showToast(res.message || "已打开官方登录窗口", 4000);
    } catch (err) { showToast(err.message, 4000); }
  });
  $("#cli-refresh-btn").addEventListener("click", async () => {
    await loadProviders();
    updateCliAuthCard($("#pf-kind").value);
    renderProviderList();
    showToast("已刷新订阅登录状态");
  });
  $("#toggle-key-vis").addEventListener("click", () => {
    const input = $("#pf-key");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    $("#toggle-key-vis").textContent = show ? "隐藏密钥" : "显示密钥";
  });
  $("#test-provider-btn").addEventListener("click", async () => {
    const btn = $("#test-provider-btn");
    const box = $("#test-result");
    btn.disabled = true;
    btn.textContent = "测试中…";
    box.hidden = false;
    box.className = "test-result";
    box.textContent = "正在连接测试，请稍候…";
    try {
      const res = await api("/api/providers/test", {
        method: "POST",
        body: JSON.stringify({
          id: $("#pf-id").value ? Number($("#pf-id").value) : null,
          kind: $("#pf-kind").value || "http",
          preset: $("#pf-preset").value || "custom",
          base_url: $("#pf-url").value.trim(),
          default_model: $("#pf-model").value.trim(),
          api_key: $("#pf-key").value.trim(),
        }),
      });
      box.className = "test-result ok";
      box.textContent = `✅ 连接成功（耗时 ${res.latency_ms}ms，回复：${res.reply}）`;
    } catch (err) {
      box.className = "test-result fail";
      box.textContent = `❌ 连接失败：${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = "测试连接";
    }
  });
  $("#provider-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const preset = state.presets.find((x) => x.id === $("#pf-preset").value);
    try {
      const res = await api("/api/providers", {
        method: "POST",
        body: JSON.stringify({
          id: $("#pf-id").value ? Number($("#pf-id").value) : null,
          kind: $("#pf-kind").value || "http",
          preset: $("#pf-preset").value || "custom",
          name: $("#pf-name").value.trim(),
          base_url: $("#pf-url").value.trim(),
          default_model: $("#pf-model").value.trim(),
          api_key: $("#pf-key").value.trim(),
          models: preset ? preset.models : [],
          is_default: $("#pf-default").checked,
        }),
      });
      await loadProviders();
      loadProviderIntoForm(res.provider);
      showToast("✅ 配置已保存");
    } catch (err) { showToast(err.message); }
  });
}


async function init() {
  initWindowChrome();
  initInputContextMenu();
  initDraggableModals();
  initDraggableFloatings();
  initResizers();
  initSidePanel();
  initCmdPalette();
  initTimelineWindow();
  initLazyTraceDisclosure();
  initRunContextMenu();
  scrollFollow.init();
  bindEvents();
  try {
    await Promise.all([loadProviders(), loadProjects()]);
    await loadRuns(false);
    const urlRunId = Number(new URLSearchParams(window.location.search).get("run") || 0);
    const lastId = urlRunId || Number(localStorage.getItem(STORAGE_LAST_RUN));
    if (lastId && state.runs.some((r) => r.id === lastId)) {
      await selectRun(lastId);
    } else {
      showHomeView();
    }
    loadQuotas(false);
    loadExtensions(true);
  } catch (err) {
    showToast(`初始化失败：${err.message}`);
  }
  connectEventStream();
  let pollTick = 0;
  state.pollTimer = setInterval(() => {
    pollTick += 1;
    // SSE 正常连接时降频为每 15 秒一次轻量兜底同步；断线时自动回退为 2.5 秒轮询
    if (state.sseConnected && pollTick % 6 !== 0) return;
    if (document.visibilityState === "hidden") return;
    loadRuns(true).catch(() => {});
  }, 2500);
}

init();
