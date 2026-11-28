import { renderChips } from "./chat.js";
import { renderContent } from "./markdown.js";
import { buildEngineSelectOptions, formatCapabilityTags, getDefaultProvider, isCliKind, loadProviders } from "./providers_ui.js";
import { getActiveProject } from "./sidebar.js";
import { getSidePanelWorkspace } from "./sidepanel.js";
import { $, state } from "./state.js";
import { api, escapeHtml, showToast } from "./utils.js";

// ---- 高级新建 & 成员编辑弹窗 ----

export function renderMemberRows(container, members, defaultEngineValue = null) {
  container.innerHTML = "";
  for (const m of members) {
    const row = document.createElement("div");
    row.className = "member-row";
    row.dataset.id = m.id;
    row.dataset.role = m.role;

    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.className = "m-name";
    nameInput.value = m.display_name || m.role;

    const roleInput = document.createElement("input");
    roleInput.type = "text";
    roleInput.value = m.role;
    roleInput.readOnly = true;
    roleInput.tabIndex = -1;

    const svcSelect = document.createElement("select");
    svcSelect.className = "m-service";
    const initVal = defaultEngineValue || (
      m.service === "mock" || m.service === "模拟模型"
        ? "mock"
        : m.provider_id
        ? `provider:${m.provider_id}`
        : state.providers.length
        ? `provider:${getDefaultProvider().id}`
        : "mock"
    );
    buildEngineSelectOptions(svcSelect, initVal);

    const modelInput = document.createElement("input");
    modelInput.type = "text";
    modelInput.className = "m-model";
    if (defaultEngineValue) {
      const p = defaultEngineValue.startsWith("provider:")
        ? state.providers.find((x) => String(x.id) === defaultEngineValue.split(":")[1])
        : null;
      modelInput.value = p ? p.default_model : "simulated";
    } else {
      modelInput.value = m.model || "auto";
    }

    svcSelect.addEventListener("change", () => {
      if (svcSelect.value.startsWith("provider:")) {
        const p = state.providers.find((x) => String(x.id) === svcSelect.value.split(":")[1]);
        if (p) modelInput.value = p.default_model;
      } else {
        modelInput.value = "simulated";
      }
    });

    row.append(nameInput, roleInput, svcSelect, modelInput);
    container.appendChild(row);
  }
}

export function collectMemberRows(container) {
  return Array.from(container.querySelectorAll(".member-row")).map((row) => {
    const svcVal = row.querySelector(".m-service").value;
    const isReal = svcVal.startsWith("provider:");
    const p = isReal ? state.providers.find((x) => String(x.id) === svcVal.split(":")[1]) : null;
    const entry = {
      id: row.dataset.id,
      display_name: row.querySelector(".m-name").value.trim() || row.dataset.role,
      role: row.dataset.role,
      service: isReal ? (p?.kind || "http") : "mock",
      model: row.querySelector(".m-model").value.trim() || (p ? p.default_model : "simulated"),
      provider_name: p ? p.name : "模拟模型",
    };
    if (isReal) entry.provider_id = Number(svcVal.split(":")[1]);
    return entry;
  });
}

export function defaultRolesForMode(mode) {
  return mode === "direct"
    ? [{ id: "assistant", display_name: "AI 助手", role: "执行" }]
    : [
        { id: "coord", display_name: "协调员", role: "协调" },
        { id: "exec", display_name: "执行者", role: "执行" },
        { id: "review", display_name: "复核员", role: "复核" },
        { id: "report", display_name: "汇报员", role: "汇报" },
      ];
}

export function openCreateDialog() {
  const form = $("#create-form");
  form.reset();
  const initEngine = state.selectedModel?.provider_id ? `provider:${state.selectedModel.provider_id}` : "mock";
  buildEngineSelectOptions($("#create-engine"), initEngine);
  const activeProj = getActiveProject();
  $("#create-workspace").value = (activeProj && activeProj.path) || state.defaultWorkspace || "";
  const mode = state.homeMode || "collaboration";
  form.querySelector(`input[name="mode"][value="${mode}"]`).checked = true;
  $("#acceptance-field").hidden = mode === "direct";
  const draftGoal = $("#home-input").value.trim();
  if (draftGoal) {
    $("#create-goal").value = draftGoal;
    $("#create-title").value = draftGoal.split(/\r?\n/)[0].slice(0, 26);
  }
  renderMemberRows($("#member-editor"), defaultRolesForMode(mode), $("#create-engine").value);
  $("#create-dialog").showModal();
  $("#create-title").focus();
}

export function openMembersDialog() {
  if (!state.selectedRun) return;
  $("#edit-workspace").value = state.selectedRun.workspace_dir || "";
  renderMemberRows($("#edit-member-editor"), state.selectedRun.members || []);
  $("#members-dialog").showModal();
}

export function openReportDialog() {
  if (!state.selectedRun) return;
  const modelMsgs = state.messagesCache.filter((m) => m.sender_type === "model");
  if (!modelMsgs.length) { showToast("当前会话还没有 AI 产出内容"); return; }
  const reporterMsg = [...modelMsgs].reverse().find((m) => m.meta?.phase === "reporter");
  const target = reporterMsg || modelMsgs[modelMsgs.length - 1];
  state.latestReportMd = `# ${state.selectedRun.title}\n\n${target.content}`;
  $("#report-title").textContent = `${state.selectedRun.title} · 成果报告`;
  $("#report-body").innerHTML = `<div class="msg-body">${renderContent(target.content)}</div>`;
  $("#report-dialog").showModal();
}

// ---- 设置弹窗 ----

export function updateCliAuthCard(kind) {
  const card = $("#cli-auth-card");
  const httpFields = $("#http-only-fields");
  const urlInput = $("#pf-url");
  if (!isCliKind(kind)) {
    card.hidden = true;
    httpFields.hidden = false;
    urlInput.required = true;
    urlInput.placeholder = kind === "acp_cli" ? "填写 ACP 启动命令，例如：opencode acp 或 kimi acp" : "https://api.deepseek.com/v1";
    return;
  }
  card.hidden = false;
  httpFields.hidden = true;
  urlInput.required = false;

  const info = state.cliStatus[kind] || {};
  card.classList.remove("is-ok", "is-warn");
  const titleEl = $("#cli-auth-title");
  const detailEl = $("#cli-auth-detail");
  const loginBtn = $("#cli-login-btn");

  if (!info.installed) {
    card.classList.add("is-warn");
    titleEl.textContent = "⚠ 尚未安装官方 CLI";
    detailEl.textContent = info.detail || "请先安装官方命令行工具";
    loginBtn.disabled = true;
  } else if (info.logged_in) {
    card.classList.add("is-ok");
    titleEl.textContent = "✅ 已登录订阅账号（可直接测试并保存）";
    detailEl.textContent = info.detail || "已检测到有效登录状态";
    loginBtn.disabled = false;
    loginBtn.textContent = "切换 / 重新登录";
  } else {
    card.classList.add("is-warn");
    titleEl.textContent = "🔑 请先登录你的订阅账号";
    detailEl.textContent = info.detail || "点击右侧按钮完成浏览器登录";
    loginBtn.disabled = false;
    loginBtn.textContent = "🔑 一键登录账号";
  }
}

export function renderPresetChips(activePresetId) {
  const box = $("#preset-chips");
  box.innerHTML = "";
  for (const preset of state.presets) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "preset-chip" + (isCliKind(preset.kind) ? " is-sub" : "") + (preset.id === activePresetId ? " active" : "");
    btn.textContent = preset.name;
    btn.addEventListener("click", () => applyPreset(preset));
    box.appendChild(btn);
  }
}

export function renderModelSuggestions(models) {
  const box = $("#model-suggestions");
  box.innerHTML = "";
  if (!models || !models.length) return;
  for (const m of models) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "model-chip";
    btn.textContent = m === "auto" ? "auto（默认）" : m;
    btn.addEventListener("click", () => { $("#pf-model").value = m; });
    box.appendChild(btn);
  }
}

export function applyPreset(preset) {
  const kind = preset.kind || (isCliKind(preset.id) ? preset.id : "http");
  $("#pf-kind").value = kind;
  $("#pf-preset").value = preset.id;
  $("#pf-name").value = preset.name;
  $("#pf-url").value = preset.base_url;
  $("#pf-model").value = preset.default_model;
  $("#preset-hint").textContent = preset.hint || "";
  $("#pf-key").placeholder = preset.needs_key ? "粘贴你的 API Key（如 sk-...）" : "无需 API Key，留空即可";
  renderPresetChips(preset.id);
  renderModelSuggestions(preset.models || []);
  updateCliAuthCard(kind);
}

export function renderProviderList() {
  const list = $("#provider-list");
  list.innerHTML = "";
  if (!state.providers.length) {
    list.innerHTML = '<div class="field-hint">尚未配置模型，请在右侧选择订阅或 API。</div>';
    return;
  }
  for (const p of state.providers) {
    const kind = p.kind || (isCliKind(p.preset) ? p.preset : "http");
    let authBadge = p.has_api_key ? `密钥：${escapeHtml(p.api_key_masked)}` : "免密";
    if (isCliKind(kind)) {
      authBadge = state.cliStatus[kind]?.logged_in ? "订阅：✅ 已登录" : "订阅：⚠ 点此登录";
    }
    const capTags = formatCapabilityTags(p.capabilities);
    const capHtml = capTags.length
      ? `<div class="cap-tags">${capTags.map((t) => `<span class="cap-tag">${escapeHtml(t)}</span>`).join("")}</div>`
      : "";
    const card = document.createElement("div");
    card.className = "provider-card" + (p.id === state.editingProviderId ? " active" : "");
    card.innerHTML = `
      <div class="provider-card-top">
        <strong>${escapeHtml(p.name)}</strong>
        ${p.is_default ? '<span class="default-tag">默认</span>' : ""}
      </div>
      <small>模型：${escapeHtml(p.default_model)}</small>
      <small>${authBadge}</small>
      ${capHtml}
      <div class="provider-card-actions">
        <button type="button" class="btn btn-outline btn-danger-hover btn-sm del-p">删除</button>
      </div>
    `;
    card.addEventListener("click", (e) => { if (!e.target.closest(".del-p")) loadProviderIntoForm(p); });
    card.querySelector(".del-p").addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm(`确定删除模型配置「${p.name}」吗？`)) return;
      try {
        await api(`/api/providers/${p.id}`, { method: "DELETE" });
        await loadProviders();
        if (state.editingProviderId === p.id) startNewProviderForm();
        renderProviderList();
        showToast("已删除模型配置");
      } catch (err) { showToast(err.message); }
    });
    list.appendChild(card);
  }
}

export function loadProviderIntoForm(p) {
  const kind = p.kind || (isCliKind(p.preset) ? p.preset : "http");
  state.editingProviderId = p.id;
  $("#pf-id").value = String(p.id);
  $("#pf-kind").value = kind;
  $("#pf-preset").value = p.preset || "custom";
  $("#pf-name").value = p.name;
  $("#pf-url").value = p.base_url;
  $("#pf-model").value = p.default_model;
  $("#pf-key").value = "";
  $("#pf-key").type = "password";
  $("#toggle-key-vis").textContent = "显示密钥";
  $("#pf-key-status").textContent = p.has_api_key ? `已保存密钥（${p.api_key_masked}），不修改请留空。` : "";
  $("#pf-default").checked = Boolean(p.is_default);
  $("#test-result").hidden = true;
  const preset = state.presets.find((x) => x.id === p.preset);
  $("#preset-hint").textContent = preset ? preset.hint : "";
  renderPresetChips(p.preset || "custom");
  renderModelSuggestions((preset && preset.models) || p.models || []);
  updateCliAuthCard(kind);
  renderProviderList();
}

export function startNewProviderForm() {
  state.editingProviderId = null;
  $("#pf-id").value = "";
  $("#pf-key").value = "";
  $("#pf-key").type = "password";
  $("#toggle-key-vis").textContent = "显示密钥";
  $("#pf-key-status").textContent = "";
  $("#pf-default").checked = true;
  $("#test-result").hidden = true;
  if (state.presets.length) applyPreset(state.presets[0]);
  renderProviderList();
}

// ---- 统一「插件 / MCP / 技能」面板 ----

export async function loadExtensions(silent = false) {
  try {
    const wsDir = state.selectedRun?.workspace_dir || (typeof getSidePanelWorkspace === "function" ? getSidePanelWorkspace().dir : "") || "";
    const url = wsDir ? `/api/extensions?dir=${encodeURIComponent(wsDir)}` : "/api/extensions";
    const data = await api(url);
    state.extensionsData = data;
    const badge = $("#sidebar-ext-badge");
    const enabledWb = Number(data?.summary?.workbench_skills_enabled || 0);
    if (badge) {
      if (enabledWb > 0) {
        badge.textContent = `${enabledWb} 共享`;
        badge.hidden = false;
      } else {
        badge.hidden = true;
      }
    }
    if ($("#extensions-dialog")?.open) {
      renderExtensionsDialog();
    }
  } catch (err) {
    if (!silent) showToast(`读取插件列表失败：${err.message}`);
  }
}

export function renderExtensionsDialog() {
  const data = state.extensionsData;
  if (!data) return;

  $("#ext-count-apps").textContent = String(data.summary?.apps ?? (data.apps || []).length);
  const rulesCntEl = $("#ext-count-rules");
  if (rulesCntEl) rulesCntEl.textContent = String(data.summary?.rules ?? (data.rules || []).length);
  $("#ext-count-mcps").textContent = String(data.summary?.mcps ?? (data.mcps || []).length);
  $("#ext-count-skills").textContent = String(data.summary?.skills ?? (data.skills || []).length);

  const banner = $("#ext-dsh-banner");
  if (banner) {
    banner.hidden = !(data.engines?.dsh_installed && !data.engines?.dsh_enabled_in_wb);
  }

  const budget = data.token_budget || { limit: 20000, used: 0, percent: 0, items: [] };
  const bVal = $("#ext-budget-val");
  const bFill = $("#ext-budget-fill");
  const bDet = $("#ext-budget-details");
  const bItems = $("#ext-budget-items");
  if (bVal) bVal.textContent = `${Number(budget.used || 0).toLocaleString()} / ${Number(budget.limit || 20000).toLocaleString()} tokens (${Number(budget.percent || 0).toFixed(1)}%)`;
  if (bFill) bFill.style.width = `${Math.max(0, Math.min(100, Number(budget.percent || 0)))}%`;
  if (bDet && bItems) {
    const items = Array.isArray(budget.items) ? budget.items : [];
    bDet.hidden = !items.length;
    bItems.innerHTML = items.map((x) => `<div class="ext-budget-item"><span>• ${escapeHtml(x.name)}</span><span>${Number(x.tokens || 0).toLocaleString()}</span></div>`).join("");
  }

  document.querySelectorAll(".ext-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.extTab === state.extTab);
  });
  document.querySelectorAll(".ext-chip").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.extSrc === state.extSource);
  });

  const rawList = state.extTab === "mcps"
    ? (data.mcps || [])
    : state.extTab === "skills"
      ? (data.skills || [])
      : state.extTab === "rules"
        ? (data.rules || [])
        : (data.apps || []);
  const q = state.extQuery.trim().toLowerCase();
  const filtered = rawList.filter((item) => {
    if (state.extSource !== "all" && item.source !== state.extSource) return false;
    if (q) {
      const hay = `${item.name} ${item.description} ${item.source_label} ${item.badge || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const listEl = $("#ext-list");
  listEl.innerHTML = "";
  if (state.extTab === "mcps") {
    const tip = document.createElement("div");
    tip.className = "ext-budget-item";
    tip.style.cssText = "padding:8px 12px;margin-bottom:6px;border-radius:8px;background:var(--bg-elevated,rgba(255,255,255,.04));font-size:12px;color:var(--text-muted)";
    tip.textContent = "精简原则：全局 MCP 保持留空；仓库专属 MCP 放在项目根目录 .mcp.json 或 .agents/mcp_config.json 按需启用；已有轻量 CLI（gh / git / 数据库命令行）优先直接调命令行。";
    listEl.appendChild(tip);
  } else if (state.extTab === "rules") {
    const tip = document.createElement("div");
    tip.className = "ext-budget-item";
    tip.style.cssText = "padding:8px 12px;margin-bottom:6px;border-radius:8px;background:var(--bg-elevated,rgba(255,255,255,.04));font-size:12px;color:var(--text-muted)";
    tip.textContent = "全局规则仅保留跨项目必守条款；领域知识与长流程已拆至「技能」按需渐进加载。";
    listEl.appendChild(tip);
  }
  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "ext-empty";
    empty.textContent = q ? "没有找到匹配的条目" : "当前分类暂无条目，可点击右上角「＋ 新建共享技能」添加";
    listEl.appendChild(empty);
    return;
  }

  const iconFor = (item) => {
    if (item.source === "workspace") return "⌘";
    if (item.source === "workbench") return "✦";
    if (item.source === "codex") return "◎";
    if (item.source === "antigravity") return "◈";
    if (item.source === "dsh") return "❖";
    return "•";
  };

  for (const item of filtered) {
    const row = document.createElement("div");
    row.className = "ext-row";
    const srcCls = `src-${item.source || "workbench"}`;
    const badgeHtml = item.badge
      ? `<span class="ext-src-tag ${item.source === "workbench" ? "src-workbench" : ""}">${escapeHtml(item.badge)}</span>`
      : "";
    const sourceTagHtml = item.source !== "workbench"
      ? `<span class="ext-src-tag">${escapeHtml(item.source_label || item.source)}</span>`
      : "";
    const shadowTagHtml = item.shadowed_by
      ? `<span class="ext-src-tag is-shadowed" title="当前项目或更近层级存在同名条目，此条已自动退让不重复注入">已被${escapeHtml(item.shadowed_by)}覆盖</span>`
      : "";

    let rightHtml = "";
    if (item.toggleable && item.editable) {
      rightHtml = `
        <button type="button" class="ext-mini-btn act-edit-skill">编辑</button>
        <button type="button" class="ext-mini-btn danger act-del-skill">删除</button>
        <button type="button" class="ext-switch ${item.enabled ? "is-on" : ""}" role="switch" aria-checked="${item.enabled ? "true" : "false"}" title="${item.enabled ? "已启用（点击关闭）" : "已关闭（点击启用）"}"></button>
      `;
    } else if (item.toggleable) {
      const openBtn = item.path
        ? `<button type="button" class="ext-mini-btn act-open-ext-path" title="打开所在本地目录">目录</button>`
        : "";
      rightHtml = `
        ${openBtn}
        <button type="button" class="ext-switch ${item.enabled ? "is-on" : ""}" role="switch" aria-checked="${item.enabled ? "true" : "false"}" title="${item.enabled ? "已跨全模型启用（点击关闭）" : "已关闭（点击启用）"}"></button>
      `;
    } else {
      const importBtn = item.importable && item.content
        ? `<button type="button" class="ext-mini-btn act-import-skill" title="复制到工作台共享技能，让 GPT / Gemini / DeepSeek 全部可用">复制为共享</button>`
        : "";
      const openBtn = item.path
        ? `<button type="button" class="ext-mini-btn act-open-ext-path" title="打开所在本地目录">目录</button>`
        : "";
      rightHtml = `
        ${importBtn}
        ${openBtn}
        <span class="ext-state-pill ${item.enabled ? "" : "is-off"}">${item.enabled ? "已启用" : "已停用"}</span>
      `;
    }

    row.innerHTML = `
      <div class="ext-row-left">
        <span class="ext-icon-box ${srcCls}" aria-hidden="true">${iconFor(item)}</span>
        <div class="ext-row-info">
          <div class="ext-row-title">
            <strong>${escapeHtml(item.name)}</strong>
            ${sourceTagHtml}
            ${badgeHtml}
            ${shadowTagHtml}
          </div>
          <div class="ext-row-desc" title="${escapeHtml(item.description || "")}">${escapeHtml(item.description || "")}</div>
        </div>
      </div>
      <div class="ext-row-right">${rightHtml}</div>
    `;

    row.querySelector(".ext-switch")?.addEventListener("click", async () => {
      try {
        if (item.editable) {
          await api(`/api/extensions/skills/${encodeURIComponent(item.id)}/toggle`, {
            method: "POST",
            body: JSON.stringify({ enabled: !item.enabled }),
          });
        } else {
          await api("/api/extensions/toggle", {
            method: "POST",
            body: JSON.stringify({ id: item.id, enabled: !item.enabled }),
          });
        }
        await loadExtensions(true);
        showToast(!item.enabled ? `已启用：${item.name}` : `已关闭：${item.name}`, 1600);
      } catch (err) {
        showToast(err.message);
      }
    });

    row.querySelector(".act-edit-skill")?.addEventListener("click", () => {
      openSkillEditor(item);
    });

    row.querySelector(".act-del-skill")?.addEventListener("click", async () => {
      if (!confirm(`确定删除工作台共享技能「${item.name}」吗？`)) return;
      try {
        await api(`/api/extensions/skills/${encodeURIComponent(item.id)}`, { method: "DELETE" });
        await loadExtensions(true);
        showToast("已删除共享技能", 1500);
      } catch (err) {
        showToast(err.message);
      }
    });

    row.querySelector(".act-import-skill")?.addEventListener("click", async () => {
      try {
        await api("/api/extensions/skills", {
          method: "POST",
          body: JSON.stringify({
            name: `${item.name}（共享）`,
            description: item.description || "",
            content: item.content || "",
            enabled: true,
          }),
        });
        state.extTab = "skills";
        state.extSource = "workbench";
        await loadExtensions(true);
        showToast(`已将「${item.name}」复制为工作台共享技能，全部模型均已生效`, 2600);
      } catch (err) {
        showToast(err.message);
      }
    });

    row.querySelector(".act-open-ext-path")?.addEventListener("click", async () => {
      try {
        await api("/api/extensions/open-path", {
          method: "POST",
          body: JSON.stringify({ path: item.path }),
        });
      } catch (err) {
        showToast(err.message);
      }
    });

    listEl.appendChild(row);
  }
}

export function openSkillEditor(skill = null) {
  const form = $("#ext-skill-form");
  if (!form) return;
  state.editingSkillId = skill ? skill.id : null;
  $("#ext-skill-form-title").textContent = skill ? `编辑共享技能：${skill.name}` : "新建工作台共享技能";
  $("#ext-skill-name").value = skill ? skill.name : "";
  $("#ext-skill-desc").value = skill ? (skill.description || "") : "";
  $("#ext-skill-content").value = skill ? (skill.content || "") : "";

  const tplBox = $("#ext-skill-templates");
  tplBox.innerHTML = "";
  if (!skill && Array.isArray(state.extensionsData?.templates)) {
    for (const tpl of state.extensionsData.templates) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "ext-tpl-btn";
      b.textContent = `模板：${tpl.name}`;
      b.addEventListener("click", () => {
        $("#ext-skill-name").value = tpl.name;
        $("#ext-skill-desc").value = tpl.description;
        $("#ext-skill-content").value = tpl.content;
      });
      tplBox.appendChild(b);
    }
  }
  form.hidden = false;
  $("#ext-skill-name").focus();
}

export async function openExtensionsDialog() {
  $("#extensions-dialog").showModal();
  $("#ext-skill-form").hidden = true;
  await loadExtensions(false);
  renderExtensionsDialog();
}

export async function openSettingsDialog() {
  await loadProviders();
  if (state.providers.length > 0) loadProviderIntoForm(getDefaultProvider());
  else startNewProviderForm();
  $("#settings-dialog").showModal();
}

// ---- 图片与文件上传（支持 Ctrl+V 粘贴截图/文件、拖放、点击选择） ----

export function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.readAsDataURL(file);
  });
}

export async function readFilesInto(fileList, targetArr, chipBox) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  let added = 0;
  for (const f of files) {
    if (f.size > 15 * 1024 * 1024) {
      showToast(`文件 ${f.name || "附件"} 超过 15MB，已跳过`);
      continue;
    }
    try {
      const dataUrl = await fileToDataUrl(f);
      const defaultName = f.name || (f.type && f.type.startsWith("image/") ? `截图_${Date.now()}.png` : `附件_${Date.now()}`);
      const res = await api("/api/uploads", {
        method: "POST",
        body: JSON.stringify({ name: defaultName, mime: f.type || "", data_b64: dataUrl }),
      });
      if (res.attachment) {
        targetArr.push(res.attachment);
        added++;
        renderChips(chipBox, targetArr);
      }
    } catch (err) {
      showToast(`上传 ${f.name || "文件"} 失败：${err.message}`);
    }
  }
  if (added > 0) showToast(`已添加 ${added} 个附件`, 1500);
}

export async function attachLocalPaths(paths, targetArr, chipBox) {
  let added = 0;
  for (const p of paths || []) {
    try {
      const res = await api("/api/uploads", {
        method: "POST",
        body: JSON.stringify({ local_path: p }),
      });
      if (res.attachment) {
        targetArr.push(res.attachment);
        added++;
        renderChips(chipBox, targetArr);
      }
    } catch (err) {
      showToast(`添加文件失败：${err.message}`);
    }
  }
  if (added > 0) showToast(`已粘贴 ${added} 个文件`, 1500);
}

export function bindComposerPasteAndDrop(formEl, textareaEl, getTargetArr, chipBox) {
  if (!formEl || !textareaEl) return;

  const handlePaste = async (e) => {
    const cd = e.clipboardData;
    const files = [];
    if (cd && cd.items) {
      for (const item of Array.from(cd.items)) {
        if (item.kind === "file") {
          const f = item.getAsFile();
          if (f) files.push(f);
        }
      }
    }
    if (!files.length && cd && cd.files && cd.files.length) {
      files.push(...Array.from(cd.files));
    }
    if (files.length) {
      e.preventDefault();
      await readFilesInto(files, getTargetArr(), chipBox);
      return;
    }
    // 兜底：从 Windows 资源管理器 Ctrl+C 复制的文件（CF_HDROP）
    const plainText = cd ? cd.getData("text/plain") : "";
    if (!plainText && window.pywebview?.api?.read_clipboard_files) {
      try {
        const paths = await window.pywebview.api.read_clipboard_files();
        if (Array.isArray(paths) && paths.length) {
          e.preventDefault();
          await attachLocalPaths(paths, getTargetArr(), chipBox);
        }
      } catch {
        // 忽略非文件剪贴板内容
      }
    }
  };

  textareaEl.addEventListener("paste", handlePaste);

  let dragDepth = 0;
  formEl.addEventListener("dragenter", (e) => {
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
      e.preventDefault();
      dragDepth++;
      formEl.classList.add("is-dragover");
    }
  });
  formEl.addEventListener("dragover", (e) => {
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
      e.preventDefault();
      e.dataTransfer.dropEffect = "copy";
    }
  });
  formEl.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) formEl.classList.remove("is-dragover");
  });
  formEl.addEventListener("drop", async (e) => {
    dragDepth = 0;
    formEl.classList.remove("is-dragover");
    const files = e.dataTransfer?.files;
    if (files && files.length) {
      e.preventDefault();
      await readFilesInto(files, getTargetArr(), chipBox);
    }
  });
}
