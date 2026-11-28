import { closeStatsPopover, loadDetail } from "./chat.js";
import { applySidePanelState, refreshSidePanelTab } from "./sidepanel.js";
import { $, PERM_MODES, STAGE_ROLES, STORAGE_LAYOUT, STORAGE_PERM_MODE, STORAGE_SELECTED_MODEL, STORAGE_STAGE_MODELS, effortLabelFor, state } from "./state.js";
import { api, escapeHtml, formatTime, showToast } from "./utils.js";
import { DEFAULT_LAYOUT, applyLayout } from "./window_chrome.js";

// ---- 模型与订阅状态 ----

export function isCliKind(kind) {
  return kind === "codex_cli" || kind === "gemini_cli" || kind === "dsh_cli";
}

export function formatCapabilityTags(caps) {
  if (!caps || typeof caps !== "object") return [];
  const tags = [];
  if (caps.context_window) {
    const k = Math.round(caps.context_window / 1000);
    tags.push(k >= 1000 ? `${(k / 1000).toFixed(k % 1000 === 0 ? 0 : 1)}M 上下文` : `${k}K 上下文`);
  }
  if (caps.thinking) tags.push("思考链");
  if (caps.images) tags.push("识图");
  if (caps.tools) tags.push("工具");
  if (caps.session_reuse) tags.push("持久会话");
  return tags;
}

export function getDefaultProvider() {
  return state.providers.find((p) => p.is_default) || state.providers[0] || null;
}

export function buildEngineSelectOptions(selectEl, selectedValue) {
  const prev = selectedValue || selectEl.value;
  selectEl.innerHTML = "";
  for (const p of state.providers) {
    const opt = document.createElement("option");
    opt.value = `provider:${p.id}`;
    opt.textContent = `${p.name} · ${p.default_model}`;
    selectEl.appendChild(opt);
  }
  const mockOpt = document.createElement("option");
  mockOpt.value = "mock";
  mockOpt.textContent = "内置模拟模型（演示）";
  selectEl.appendChild(mockOpt);

  if (prev && Array.from(selectEl.options).some((o) => o.value === prev)) {
    selectEl.value = prev;
  } else if (state.providers.length > 0) {
    selectEl.value = `provider:${getDefaultProvider().id}`;
  } else {
    selectEl.value = "mock";
  }
}

export function formatSelectedModelLabel(sel) {
  if (!sel) return "选择模型";
  const eff = effortLabelFor(sel.service, sel.effort);
  return `${sel.label || sel.model}${eff ? " " + eff : ""}`;
}

export function persistUiPrefs(patch) {
  state.uiPrefs = { ...(state.uiPrefs || {}), ...patch };
  api("/api/config", {
    method: "POST",
    body: JSON.stringify({ ui_prefs: patch }),
  }).catch(() => {});
}

export function pickInitialSelectedModel() {
  let saved = state.uiPrefs?.selected_model || null;
  if (!saved) {
    try {
      saved = JSON.parse(localStorage.getItem(STORAGE_SELECTED_MODEL) || "null");
    } catch {
      saved = null;
    }
  }

  const allFlat = [];
  for (const sec of state.modelSections) {
    for (const item of sec.items || []) {
      if (item.efforts && item.efforts.length) {
        for (const e of item.efforts) {
          allFlat.push({
            provider_id: item.provider_id,
            provider_name: item.provider_name,
            service: item.service,
            model: e.model,
            effort: e.effort,
            label: item.label,
          });
        }
      } else {
        allFlat.push({
          provider_id: item.provider_id,
          provider_name: item.provider_name,
          service: item.service,
          model: item.model,
          effort: item.effort || "",
          label: item.label,
        });
      }
    }
  }

  if (saved) {
    const matched = allFlat.find(
      (x) =>
        x.service === saved.service &&
        x.model === saved.model &&
        (x.effort || "") === (saved.effort || "") &&
        String(x.provider_id ?? "") === String(saved.provider_id ?? "")
    );
    if (matched) return matched;
  }

  const def = getDefaultProvider();
  if (def) {
    const byDef = allFlat.find((x) => x.provider_id === def.id && (x.effort === "high" || !x.effort))
      || allFlat.find((x) => x.provider_id === def.id);
    if (byDef) return byDef;
  }
  return allFlat[0] || {
    provider_id: null,
    provider_name: "模拟模型",
    service: "mock",
    model: "simulated",
    effort: "",
    label: "内置模拟模型",
  };
}

export function loadSavedStageModels(fallback) {
  let raw = state.uiPrefs?.stage_models || null;
  if (!raw) {
    try {
      raw = JSON.parse(localStorage.getItem(STORAGE_STAGE_MODELS) || "{}") || {};
    } catch {
      raw = {};
    }
  }
  const result = {};
  for (const r of STAGE_ROLES) {
    result[r.role] = raw[r.role] || fallback;
  }
  return result;
}

export function saveStageModels() {
  localStorage.setItem(STORAGE_STAGE_MODELS, JSON.stringify(state.stageModels));
  persistUiPrefs({ stage_models: state.stageModels });
}

export const STORAGE_AUTO_ROUTE = "ai_workbench_auto_route_v1";

export function findCatalogChoice(matcher) {
  for (const sec of state.modelSections || []) {
    for (const item of sec.items || []) {
      if (item.efforts && item.efforts.length) {
        const pref = item.efforts.find((e) => e.effort === "high") || item.efforts[0];
        const cand = {
          provider_id: item.provider_id,
          provider_name: item.provider_name,
          service: item.service,
          model: pref.model,
          effort: pref.effort,
          label: item.label,
        };
        if (matcher(cand, item, sec)) return cand;
      } else {
        const cand = {
          provider_id: item.provider_id,
          provider_name: item.provider_name,
          service: item.service,
          model: item.model,
          effort: item.effort || "",
          label: item.label,
        };
        if (matcher(cand, item, sec)) return cand;
      }
    }
  }
  return null;
}

export function loadSavedAutoRoute(fallback) {
  let raw = state.uiPrefs?.auto_route || null;
  if (!raw) {
    try {
      raw = JSON.parse(localStorage.getItem(STORAGE_AUTO_ROUTE) || "null");
    } catch {
      raw = null;
    }
  }
  const defaultEasy =
    findCatalogChoice((c) => /deepseek/i.test(`${c.model} ${c.provider_name} ${c.label}`)) || fallback;
  const defaultHard =
    findCatalogChoice((c) => c.service === "codex_cli" && /gpt-6-astra/i.test(c.model)) ||
    findCatalogChoice((c) => c.service === "codex_cli" || /gpt/i.test(`${c.model} ${c.label}`)) ||
    fallback;
  return {
    enabled: raw && typeof raw.enabled === "boolean" ? raw.enabled : true,
    easy: raw?.easy || defaultEasy,
    hard: raw?.hard || defaultHard,
  };
}

export function saveAutoRoute() {
  localStorage.setItem(STORAGE_AUTO_ROUTE, JSON.stringify(state.autoRoute));
  persistUiPrefs({ auto_route: state.autoRoute });
}

export function updateModelTriggerLabels() {
  const mainLabel = formatSelectedModelLabel(state.selectedModel);
  const isCollab = state.homeMode === "collaboration";
  $("#home-model-label").textContent = mainLabel;
  const homeModelBtn = $("#home-model-trigger");
  if (homeModelBtn) homeModelBtn.hidden = isCollab;
  const collabTriggers = $("#home-collab-triggers");
  if (collabTriggers) collabTriggers.hidden = !isCollab;

  for (const r of STAGE_ROLES) {
    const el = document.querySelector(`[data-stage-label="${r.role}"]`);
    if (el) {
      if (r.role === "执行" && state.autoRoute?.enabled) {
        el.textContent = "按难度分流";
      } else {
        el.textContent = formatSelectedModelLabel(state.stageModels[r.role] || state.selectedModel);
      }
    }
  }

  const toggleBtn = $("#home-auto-route-toggle");
  const stateTag = $("#home-auto-route-state");
  const targetsBox = $("#home-route-targets");
  const miniDot = $("#home-route-mini-state");
  const on = Boolean(state.autoRoute?.enabled);
  if (miniDot) miniDot.classList.toggle("is-on", on);
  if (toggleBtn && stateTag && targetsBox) {
    toggleBtn.classList.toggle("is-on", on);
    stateTag.textContent = on ? "🧭 分流:开" : "🧭 分流:关";
    targetsBox.hidden = !on;
    const easyLbl = $("#route-easy-label");
    const hardLbl = $("#route-hard-label");
    if (easyLbl) easyLbl.textContent = formatSelectedModelLabel(state.autoRoute.easy || state.selectedModel);
    if (hardLbl) hardLbl.textContent = formatSelectedModelLabel(state.autoRoute.hard || state.selectedModel);
  }

  if (state.selectedRun) {
    const members = state.selectedRun.members || [];
    const activeMember =
      state.selectedRun.mode === "direct"
        ? members[0]
        : members.find((m) => m.id === state.selectedRun.current_owner_id) || members[0];
    if (activeMember) {
      const matched = findCatalogLabelForMember(activeMember);
      $("#detail-model-label").textContent = matched;
    }
  }
}

export function findCatalogLabelForMember(member) {
  for (const sec of state.modelSections) {
    for (const item of sec.items || []) {
      if (item.efforts && item.efforts.length) {
        for (const e of item.efforts) {
          if (
            item.service === member.service &&
            e.model === member.model &&
            (!member.effort || e.effort === member.effort)
          ) {
            return `${item.label} ${e.label}`;
          }
        }
      } else if (item.service === member.service && item.model === member.model) {
        return item.label;
      }
    }
  }
  const eff = effortLabelFor(member.service, member.effort);
  return `${member.model || member.provider_name || "AI"}${eff ? " " + eff : ""}`;
}

export function updateSidebarProviderBadge() {
  const def = getDefaultProvider();
  const dot = $("#sidebar-status-dot");
  const nameEl = $("#sidebar-provider-name");
  const subEl = $("#sidebar-provider-sub");
  if (def) {
    dot.classList.add("is-ready");
    nameEl.textContent = def.name;
    subEl.textContent = `已配置 ${state.providers.length} 个服务 · 点此设置`;
  } else {
    dot.classList.remove("is-ready");
    nameEl.textContent = "未配置真实模型";
    subEl.textContent = "点此登录订阅或填 API Key";
  }
  state.selectedModel = pickInitialSelectedModel();
  state.stageModels = loadSavedStageModels(state.selectedModel);
  state.autoRoute = loadSavedAutoRoute(state.selectedModel);
  updateModelTriggerLabels();
}

export function quotaLevelClass(bar) {
  const pct = Number(bar.percent || 0);
  if (bar.mode === "used") {
    if (pct >= 80) return "lv-high";
    if (pct >= 60) return "lv-warn";
    return "lv-ok";
  }
  // remaining mode
  if (pct <= 15) return "lv-high";
  if (pct <= 35) return "lv-warn";
  return "lv-ok";
}

export function formatResetCountdown(iso) {
  if (!iso) return "";
  const target = new Date(iso).getTime();
  if (Number.isNaN(target)) return "";
  const diffMin = Math.round((target - Date.now()) / 60000);
  if (diffMin <= 0) return "即将重置";
  const days = Math.floor(diffMin / 1440);
  const hours = Math.floor((diffMin % 1440) / 60);
  const mins = diffMin % 60;
  if (days > 0) return hours > 0 ? `${days} 天 ${hours} 小时后重置` : `${days} 天后重置`;
  if (hours > 0) return mins > 0 ? `${hours} 小时 ${mins} 分钟后重置` : `${hours} 小时后重置`;
  return `${mins} 分钟后重置`;
}

export function showQuotaHoverPill(rowEl, text) {
  const pill = $("#quota-hover-pill");
  if (!pill || !text) return;
  pill.textContent = text;
  pill.hidden = false;
  const rowRect = rowEl.getBoundingClientRect();
  const sidebarRect = $("#sidebar")?.getBoundingClientRect();
  const pillH = pill.offsetHeight || 32;
  const pillW = pill.offsetWidth || 140;
  const baseLeft = (sidebarRect ? sidebarRect.right : rowRect.right) + 10;
  const left = Math.min(window.innerWidth - pillW - 12, baseLeft);
  let top = Math.round(rowRect.top + rowRect.height / 2 - pillH / 2);
  top = Math.max(10, Math.min(window.innerHeight - pillH - 10, top));
  pill.style.left = `${Math.round(left)}px`;
  pill.style.top = `${top}px`;
}

export function hideQuotaHoverPill() {
  const pill = $("#quota-hover-pill");
  if (pill) pill.hidden = true;
}

export function renderQuotas(quotas) {
  const box = $("#quota-list");
  if (!box) return;
  hideQuotaHoverPill();
  box.innerHTML = "";
  if (!quotas || !quotas.length) {
    box.innerHTML = '<div class="quota-empty">暂无可读取的订阅额度</div>';
    return;
  }
  if (!box.dataset.scrollBound) {
    box.dataset.scrollBound = "1";
    box.addEventListener("scroll", hideQuotaHoverPill, { passive: true });
  }
  for (const q of quotas) {
    const grp = document.createElement("div");
    grp.className = "quota-group";
    const timeTxt = q.updated_at ? `(${formatTime(q.updated_at)})` : "";
    const head = document.createElement("div");
    head.className = "quota-group-head";
    head.innerHTML = `
      <span class="quota-group-title c-${escapeHtml(q.color || "blue")}">${escapeHtml(q.title)}</span>
      <span class="quota-group-time">${escapeHtml(timeTxt)}</span>
    `;
    grp.appendChild(head);

    for (const b of q.bars || []) {
      const lv = quotaLevelClass(b);
      const w = Math.max(2, Math.min(100, Number(b.percent || 0)));
      const row = document.createElement("div");
      row.className = "quota-bar-item";
      row.innerHTML = `
        <div class="quota-bar-meta">
          <span class="quota-bar-label">${escapeHtml(b.label)}</span>
          <span class="quota-bar-val">${escapeHtml(b.value_text)}</span>
        </div>
        <div class="quota-track"><div class="quota-fill ${lv}" style="width:${w}%"></div></div>
      `;
      const isMoney = /^[¥$]/.test(String(b.value_text || "").trim());
      const tipText = b.reset_at
        ? formatResetCountdown(b.reset_at)
        : isMoney
          ? `可用余额 · ${formatTime(q.updated_at)} 更新`
          : `当前满额 · ${formatTime(q.updated_at)} 更新`;
      row.addEventListener("mouseenter", () => showQuotaHoverPill(row, tipText));
      row.addEventListener("mouseleave", hideQuotaHoverPill);
      grp.appendChild(row);
    }
    box.appendChild(grp);
  }
}

export async function loadQuotas(forceRefresh = false) {
  const btn = $("#refresh-quotas");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "刷新中";
  }
  try {
    const data = await api(`/api/quotas${forceRefresh ? "?refresh=1" : ""}`);
    renderQuotas(data.quotas || []);
    if (forceRefresh) showToast("用量与余额已刷新");
  } catch {
    const box = $("#quota-list");
    if (box && !box.children.length) {
      box.innerHTML = '<div class="quota-empty">额度读取失败，点「刷新」重试</div>';
    }
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "刷新";
    }
  }
}

export async function loadProviders() {
  const [pData, cData, cliData, mData] = await Promise.all([
    api("/api/providers"),
    api("/api/config"),
    api("/api/cli/status").catch(() => ({ cli: {} })),
    api("/api/models").catch(() => ({ sections: [] })),
  ]);
  state.providers = pData.providers || [];
  state.presets = pData.presets || [];
  state.defaultWorkspace = cData.default_workspace || "";
  state.uiPrefs = cData.ui_prefs || {};
  if (["read_only", "workspace_write", "full_access"].includes(state.uiPrefs.permission_mode)) {
    state.permissionMode = state.uiPrefs.permission_mode;
    localStorage.setItem(STORAGE_PERM_MODE, state.permissionMode);
  }
  renderPermissionTriggers();
  if (state.uiPrefs.layout && typeof state.uiPrefs.layout === "object") {
    state.layout = { ...DEFAULT_LAYOUT, ...state.uiPrefs.layout };
    applyLayout(state.layout);
    localStorage.setItem(STORAGE_LAYOUT, JSON.stringify(state.layout));
  }
  if (state.uiPrefs.side_panel && typeof state.uiPrefs.side_panel === "object") {
    const sp = state.uiPrefs.side_panel;
    if (sp.side === "left" || sp.side === "right") state.sidePanelSide = sp.side;
    if (["files", "diff", "memory", "report", "notes"].includes(sp.tab)) state.sidePanelTab = sp.tab;
    state.sidePanelOpen = Boolean(sp.open);
    document.querySelectorAll(".sp-tab[data-sp-tab]").forEach((b) => {
      b.classList.toggle("active", b.dataset.spTab === state.sidePanelTab);
    });
    $("#sp-pane-files").hidden = state.sidePanelTab !== "files";
    $("#sp-pane-diff").hidden = state.sidePanelTab !== "diff";
    $("#sp-pane-memory").hidden = state.sidePanelTab !== "memory";
    $("#sp-pane-report").hidden = state.sidePanelTab !== "report";
    $("#sp-pane-notes").hidden = state.sidePanelTab !== "notes";
    applySidePanelState(false);
    if (state.sidePanelOpen) refreshSidePanelTab();
  }
  state.cliStatus = cliData.cli || {};
  state.modelSections = mData.sections || [];
  updateSidebarProviderBadge();
}

// ---- 悬浮模型选择器（支持右侧悬浮思考强度二级菜单） ----

export function renderPermissionTriggers() {
  const meta = PERM_MODES[state.permissionMode] || PERM_MODES.read_only;
  document.querySelectorAll(".perm-trigger").forEach((btn) => {
    btn.classList.remove("is-write", "is-full");
    if (meta.cls) btn.classList.add(meta.cls);
    const ico = btn.querySelector("[data-perm-ico]");
    const lbl = btn.querySelector("[data-perm-label]");
    if (ico) ico.innerHTML = meta.icon;
    if (lbl) lbl.textContent = meta.label;
  });
  document.querySelectorAll(".perm-opt").forEach((opt) => {
    const k = opt.dataset.permOpt;
    opt.classList.toggle("active", k === state.permissionMode);
    const ico = opt.querySelector("[data-perm-opt-ico]");
    if (ico && PERM_MODES[k]) ico.innerHTML = PERM_MODES[k].icon;
  });
}

export function closePermissionPopover() {
  const pop = $("#permission-popover");
  if (pop) pop.hidden = true;
  document.querySelectorAll(".perm-trigger.is-open").forEach((b) => b.classList.remove("is-open"));
}

export function togglePermissionPopover(anchorEl) {
  const pop = $("#permission-popover");
  if (!pop || !anchorEl) return;
  const isAlreadyOpen = !pop.hidden && anchorEl.classList.contains("is-open");
  closePermissionPopover();
  closeModelPopover();
  closeCollabPopovers();
  closeStatsPopover();
  if (isAlreadyOpen) return;

  renderPermissionTriggers();
  pop.hidden = false;
  anchorEl.classList.add("is-open");
  const rect = anchorEl.getBoundingClientRect();
  const popW = pop.offsetWidth || 186;
  const popH = pop.offsetHeight || 128;
  let left = Math.max(10, Math.min(window.innerWidth - popW - 10, rect.left));
  let top = rect.top - popH - 8;
  if (top < 10) top = rect.bottom + 8;
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

export function setPermissionMode(mode) {
  if (!PERM_MODES[mode]) return;
  state.permissionMode = mode;
  localStorage.setItem(STORAGE_PERM_MODE, mode);
  renderPermissionTriggers();
  closePermissionPopover();
  persistUiPrefs({ permission_mode: mode });
  showToast(`已切换权限模式：${PERM_MODES[mode].label}`, 1600);
}

export function closeCollabPopovers() {
  const el = $("#collab-stages-popover");
  if (el) el.hidden = true;
  $("#home-stages-trigger")?.classList.remove("is-open");
}

export function toggleCollabPopover(popSel, anchorEl) {
  const pop = $(popSel);
  if (!pop || !anchorEl) return;
  const willOpen = pop.hidden;
  closeCollabPopovers();
  closeModelPopover();
  if (!willOpen) return;

  pop.hidden = false;
  anchorEl.classList.add("is-open");
  const rect = anchorEl.getBoundingClientRect();
  const popW = pop.offsetWidth || 316;
  const popH = pop.offsetHeight || 200;
  let left = rect.left + rect.width / 2 - popW / 2;
  left = Math.max(12, Math.min(window.innerWidth - popW - 12, left));
  let top = rect.top - popH - 8;
  if (top < 12) top = rect.bottom + 8;
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

export function closeModelPopover() {
  $("#model-popover").hidden = true;
  $("#effort-submenu").hidden = true;
  document.querySelectorAll(".model-trigger.is-open, .stage-pill.is-open, .member-pill.is-open").forEach((el) =>
    el.classList.remove("is-open")
  );
  state.popoverContext = null;
  state.popoverMeta = null;
}

export function getActiveModelRef(context) {
  if (context === "stage" && state.popoverMeta?.role) {
    return state.stageModels[state.popoverMeta.role] || state.selectedModel || {};
  }
  if (context === "route" && state.popoverMeta?.tier) {
    return state.autoRoute[state.popoverMeta.tier] || state.selectedModel || {};
  }
  if (context === "detail-member" && state.selectedRun && state.popoverMeta?.memberId) {
    const m = (state.selectedRun.members || []).find((x) => x.id === state.popoverMeta.memberId);
    if (m) {
      return {
        provider_id: m.provider_id ?? null,
        service: m.service,
        model: m.model,
        effort: m.effort || "",
      };
    }
  }
  if (context === "detail" && state.selectedRun) {
    const members = state.selectedRun.members || [];
    const m =
      state.selectedRun.mode === "direct"
        ? members[0]
        : members.find((x) => x.id === state.selectedRun.current_owner_id) || members[0];
    if (m) {
      return {
        provider_id: m.provider_id ?? null,
        service: m.service,
        model: m.model,
        effort: m.effort || "",
      };
    }
  }
  return state.selectedModel || {};
}

export async function applyModelSelection(choice, context) {
  const meta = state.popoverMeta;
  closeModelPopover();

  if (context === "stage" && meta?.role) {
    state.stageModels[meta.role] = choice;
    if (meta.role === "执行" && state.autoRoute.enabled) {
      state.autoRoute.enabled = false;
      saveAutoRoute();
    }
    saveStageModels();
    updateModelTriggerLabels();
    showToast(`「${meta.role}」阶段已设为 ${formatSelectedModelLabel(choice)}`);
    return;
  }

  if (context === "route" && meta?.tier) {
    state.autoRoute[meta.tier] = choice;
    state.autoRoute.enabled = true;
    saveAutoRoute();
    updateModelTriggerLabels();
    const tierName = meta.tier === "hard" ? "困难任务" : "简单任务";
    showToast(`${tierName}执行模型已设为 ${formatSelectedModelLabel(choice)}`);
    return;
  }

  if (context === "home") {
    state.selectedModel = choice;
    localStorage.setItem(STORAGE_SELECTED_MODEL, JSON.stringify(choice));
    persistUiPrefs({ selected_model: choice });
    if (state.homeMode === "collaboration") {
      for (const r of STAGE_ROLES) state.stageModels[r.role] = choice;
      saveStageModels();
      showToast(`已将 4 个阶段统一设为 ${formatSelectedModelLabel(choice)}`);
    }
    updateModelTriggerLabels();
    return;
  }

  state.selectedModel = choice;
  localStorage.setItem(STORAGE_SELECTED_MODEL, JSON.stringify(choice));
  persistUiPrefs({ selected_model: choice });
  updateModelTriggerLabels();

  if ((context === "detail" || context === "detail-member") && state.selectedRun) {
    const run = state.selectedRun;
    const members = (run.members || []).map((m) => ({ ...m }));
    let targetIdx = 0;
    if (context === "detail-member" && meta?.memberId) {
      targetIdx = Math.max(0, members.findIndex((m) => m.id === meta.memberId));
    } else if (run.mode === "collaboration") {
      targetIdx = Math.max(0, members.findIndex((m) => m.id === run.current_owner_id));
    }
    if (members[targetIdx]) {
      members[targetIdx] = {
        ...members[targetIdx],
        service: choice.service,
        model: choice.model,
        effort: choice.effort || "",
        provider_name: choice.provider_name || "AI",
        provider_id: choice.provider_id,
      };
      if (run.mode === "direct") {
        members[targetIdx].display_name = choice.label || choice.provider_name || "AI 助手";
      }
      try {
        await api(`/api/runs/${run.id}/members`, {
          method: "POST",
          body: JSON.stringify({ members, workspace_dir: run.workspace_dir || "" }),
        });
        await loadDetail();
        const roleNote = run.mode === "collaboration" ? `（${members[targetIdx].display_name}）` : "";
        showToast(`已切换为 ${formatSelectedModelLabel(choice)}${roleNote}`);
      } catch (err) {
        showToast(err.message);
      }
    }
  }
}

export function showEffortSubmenu(item, anchorRow, context) {
  const sub = $("#effort-submenu");
  const list = $("#effort-list");
  const active = getActiveModelRef(context);
  list.innerHTML = "";

  for (const opt of item.efforts) {
    const isSelected =
      active.service === item.service &&
      active.model === opt.model &&
      (!active.effort || active.effort === opt.effort) &&
      String(active.provider_id ?? "") === String(item.provider_id ?? "");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "effort-item";
    btn.innerHTML = `<span>${escapeHtml(opt.label)}</span>${isSelected ? '<span class="mp-check">✓</span>' : ""}`;
    btn.addEventListener("click", () => {
      applyModelSelection(
        {
          provider_id: item.provider_id,
          provider_name: item.provider_name,
          service: item.service,
          model: opt.model,
          effort: opt.effort,
          label: item.label,
        },
        context
      );
    });
    list.appendChild(btn);
  }

  sub.hidden = false;
  const popRect = $("#model-popover").getBoundingClientRect();
  const rowRect = anchorRow.getBoundingClientRect();
  const subW = sub.offsetWidth || 176;
  const subH = sub.offsetHeight || 190;

  let left = popRect.right + 6;
  if (left + subW > window.innerWidth - 10) {
    left = Math.max(10, popRect.left - subW - 6);
  }
  let top = rowRect.top - 36;
  if (top + subH > window.innerHeight - 12) {
    top = window.innerHeight - subH - 12;
  }
  if (top < 12) top = 12;

  sub.style.left = `${left}px`;
  sub.style.top = `${top}px`;
}

export function openModelPopover(triggerEl, context, meta = null) {
  const pop = $("#model-popover");
  const sameMeta = JSON.stringify(state.popoverMeta || null) === JSON.stringify(meta || null);
  if (!pop.hidden && state.popoverContext === context && sameMeta) {
    closeModelPopover();
    return;
  }
  closeModelPopover();
  state.popoverContext = context;
  state.popoverMeta = meta;
  triggerEl.classList.add("is-open");

  const list = $("#mp-list");
  list.innerHTML = "";
  const active = getActiveModelRef(context);

  for (const sec of state.modelSections) {
    if (!sec.items || !sec.items.length) continue;
    const head = document.createElement("div");
    head.className = "mp-section-title";
    head.textContent = sec.title;
    list.appendChild(head);

    for (const item of sec.items) {
      const hasEfforts = Array.isArray(item.efforts) && item.efforts.length > 0;
      let matchedEffort = null;
      if (hasEfforts) {
        matchedEffort = item.efforts.find(
          (e) =>
            active.service === item.service &&
            active.model === e.model &&
            (!active.effort || active.effort === e.effort) &&
            String(active.provider_id ?? "") === String(item.provider_id ?? "")
        );
      }
      const isSelected = hasEfforts
        ? Boolean(matchedEffort)
        : active.service === item.service &&
          active.model === item.model &&
          String(active.provider_id ?? "") === String(item.provider_id ?? "");

      const row = document.createElement("button");
      row.type = "button";
      row.className = "mp-item" + (isSelected ? " is-selected" : "");

      const effortPill = matchedEffort
        ? `<span class="mp-effort-pill">${escapeHtml(matchedEffort.label)}</span>`
        : hasEfforts
        ? `<span class="mp-effort-pill">${escapeHtml(effortLabelFor(item.service, item.effort))}</span>`
        : "";

      const rightPart = hasEfforts
        ? '<span class="mp-arrow">›</span>'
        : isSelected
        ? '<span class="mp-check">✓</span>'
        : "";

      row.innerHTML = `
        <span class="mp-item-main">
          <span class="mp-item-name">${escapeHtml(item.label)}</span>
          ${effortPill}
        </span>
        ${rightPart}
      `;

      row.addEventListener("mouseenter", () => {
        clearTimeout(state.submenuCloseTimer);
        list.querySelectorAll(".mp-item.is-hovered").forEach((el) => el.classList.remove("is-hovered"));
        row.classList.add("is-hovered");
        if (hasEfforts) {
          showEffortSubmenu(item, row, context);
        } else {
          $("#effort-submenu").hidden = true;
        }
      });

      row.addEventListener("click", (e) => {
        e.stopPropagation();
        if (hasEfforts) {
          const chosenOpt = matchedEffort || item.efforts.find((x) => x.key === "high") || item.efforts[0];
          applyModelSelection(
            {
              provider_id: item.provider_id,
              provider_name: item.provider_name,
              service: item.service,
              model: chosenOpt.model,
              effort: chosenOpt.effort,
              label: item.label,
            },
            context
          );
        } else {
          applyModelSelection(
            {
              provider_id: item.provider_id,
              provider_name: item.provider_name,
              service: item.service,
              model: item.model,
              effort: item.effort || "",
              label: item.label,
            },
            context
          );
        }
      });

      list.appendChild(row);
    }
  }

  pop.hidden = false;
  const trigRect = triggerEl.getBoundingClientRect();
  const popW = pop.offsetWidth || 296;
  const popH = pop.offsetHeight || 360;

  let left = trigRect.left;
  if (left + popW > window.innerWidth - 14) {
    left = Math.max(12, trigRect.right - popW);
  }
  let top = trigRect.top - popH - 8;
  if (top < 12) {
    top = Math.min(window.innerHeight - popH - 12, trigRect.bottom + 8);
  }
  pop.style.left = `${left}px`;
  pop.style.top = `${Math.max(12, top)}px`;
}
