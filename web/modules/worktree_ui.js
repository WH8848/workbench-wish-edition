import { loadRuns } from "./sidebar.js";
import { loadSidePanelDiff, loadSidePanelFiles, setSidePanelOpen, setSidePanelTab } from "./sidepanel.js";
import { $, state } from "./state.js";
import { api, escapeHtml, showToast } from "./utils.js";

export function renderWorktreeBadge(run) {
  const badge = $("#run-worktree-badge");
  if (!badge) return;
  const wt = run && run.worktree && run.worktree.active ? run.worktree : null;
  if (!wt) {
    badge.hidden = true;
    badge.textContent = "";
    return;
  }
  badge.hidden = false;
  badge.textContent = `⎇ ${wt.branch || "worktree"}`;
  badge.title = `独立 Git Worktree 隔离分支\n目录：${wt.path || ""}\n主仓库：${wt.base_repo || ""}\n点击打开「变更」面板进行合并或清理`;
  badge.onclick = () => {
    setSidePanelOpen(true);
    setSidePanelTab("diff");
  };
}

export async function createCurrentRunWorktree() {
  if (!state.selectedId) {
    showToast("请先打开或创建一个 Git 项目的会话");
    return;
  }
  try {
    showToast("正在创建 Git Worktree 隔离分支…", 3500);
    const res = await api(`/api/runs/${state.selectedId}/worktree/create`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (res.run) {
      state.selectedRun = res.run;
      renderWorktreeBadge(res.run);
    }
    await loadRuns(true);
    await loadSidePanelDiff();
    if (state.sidePanelTab === "files") loadSidePanelFiles("");
    showToast(`已开启隔离分支：${res.worktree?.branch || ""}`, 3200);
  } catch (err) {
    showToast(`创建隔离分支失败：${err.message}`, 4000);
  }
}

export async function mergeCurrentRunWorktree() {
  if (!state.selectedId) return;
  const wt = state.selectedRun?.worktree;
  const branch = wt?.branch || "隔离分支";
  if (!confirm(`确定将「${branch}」的改动合并回主仓库并清理临时目录吗？\n（合并前会自动为主仓库保存隐藏安全快照；若存在冲突将自动中止并保留隔离分支）`)) {
    return;
  }
  try {
    showToast("正在合并隔离分支回主仓库…", 3500);
    const res = await api(`/api/runs/${state.selectedId}/worktree/merge`, {
      method: "POST",
      body: JSON.stringify({ cleanup: true }),
    });
    if (res.run) {
      state.selectedRun = res.run;
      renderWorktreeBadge(res.run);
    }
    await loadRuns(true);
    await loadSidePanelDiff();
    if (state.sidePanelTab === "files") loadSidePanelFiles("");
    const info = res.result || {};
    showToast(
      info.merged
        ? `已合并 ${info.commits_merged || 1} 个提交到主仓库（${info.merge_commit || ""}）并清理隔离目录`
        : (info.message || "已处理隔离分支"),
      3600
    );
  } catch (err) {
    showToast(`合并失败：${err.message}`, 4800);
  }
}

export async function removeCurrentRunWorktree() {
  if (!state.selectedId) return;
  const wt = state.selectedRun?.worktree;
  const branch = wt?.branch || "隔离分支";
  if (!confirm(`确定放弃并清理隔离分支「${branch}」吗？\n隔离目录中未合并的修改将被删除，主仓库不受影响。`)) {
    return;
  }
  try {
    const res = await api(`/api/runs/${state.selectedId}/worktree/remove`, {
      method: "POST",
      body: JSON.stringify({ delete_branch: true }),
    });
    if (res.run) {
      state.selectedRun = res.run;
      renderWorktreeBadge(res.run);
    }
    await loadRuns(true);
    await loadSidePanelDiff();
    if (state.sidePanelTab === "files") loadSidePanelFiles("");
    showToast("已清理隔离分支并切回主仓库", 3000);
  } catch (err) {
    showToast(`清理失败：${err.message}`, 4000);
  }
}

export function renderWorktreeBar(wtStatus) {
  const bar = $("#sp-worktree-bar");
  if (!bar) return;
  if (!wtStatus || !wtStatus.is_git || !state.selectedId) {
    bar.hidden = true;
    bar.innerHTML = "";
    return;
  }
  bar.hidden = false;
  if (wtStatus.active && wtStatus.worktree) {
    const wt = wtStatus.worktree;
    const dirty = Number(wt.dirty_count || 0);
    const ahead = Number(wt.ahead_count || 0);
    const statParts = [];
    if (dirty > 0) statParts.push(`${dirty} 项未提交`);
    if (ahead > 0) statParts.push(`领先 ${ahead} 个提交`);
    const statTxt = statParts.length ? statParts.join(" · ") : "与主分支一致";
    bar.className = "sp-worktree-bar is-active";
    bar.innerHTML = `
      <div class="wt-bar-info">
        <div class="wt-bar-title">
          <span class="wt-dot"></span>
          <strong>隔离分支：${escapeHtml(wt.branch || "")}</strong>
        </div>
        <div class="wt-bar-sub" title="${escapeHtml(wt.path || "")}">${escapeHtml(statTxt)} · 基于 ${escapeHtml(wt.base_branch || "main")}</div>
      </div>
      <div class="wt-bar-actions">
        <button type="button" class="sp-mini-btn is-accent" id="wt-merge-btn" title="自动提交并合并回主仓库，同时清理隔离目录">合并回主分支</button>
        <button type="button" class="sp-mini-btn is-warn" id="wt-remove-btn" title="放弃隔离分支改动并切回主仓库">清理</button>
      </div>
    `;
    bar.querySelector("#wt-merge-btn")?.addEventListener("click", mergeCurrentRunWorktree);
    bar.querySelector("#wt-remove-btn")?.addEventListener("click", removeCurrentRunWorktree);
  } else {
    bar.className = "sp-worktree-bar";
    bar.innerHTML = `
      <div class="wt-bar-info">
        <div class="wt-bar-title"><strong>Git Worktree 分支隔离</strong></div>
        <div class="wt-bar-sub">为当前会话创建独立副本目录，多任务并行改代码互不冲突</div>
      </div>
      <div class="wt-bar-actions">
        <button type="button" class="sp-mini-btn" id="wt-create-btn" title="基于当前 HEAD 创建隔离 Worktree 分支">开启隔离分支</button>
      </div>
    `;
    bar.querySelector("#wt-create-btn")?.addEventListener("click", createCurrentRunWorktree);
  }
}
