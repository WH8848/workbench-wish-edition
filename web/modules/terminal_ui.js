import { getSidePanelWorkspace } from "./sidepanel.js";
import { $, state } from "./state.js";
import { api, escapeHtml, formatDurationCompact, showToast } from "./utils.js";

const termHistory = [];
let termHistoryIdx = -1;

export function syncTerminalCwd() {
  const cwdEl = $("#sp-term-cwd");
  if (!cwdEl) return;
  const ctx = getSidePanelWorkspace();
  const wt = state.selectedRun?.worktree;
  const dir = ctx.dir || "";
  cwdEl.textContent = wt && wt.active ? `⎇ ${wt.branch} · ${dir}` : (dir || "当前工作区");
  cwdEl.title = dir;
}

function sendErrorToAi(entry) {
  const lines = [
    `我在工作区终端运行以下命令失败，请帮忙排查并修复：`,
    "",
    `- 目录：\`${entry.cwd || ""}\``,
    `- 命令：\`${entry.command}\``,
    `- 退出码：\`${entry.returncode}\``,
    "",
    "```text",
    (entry.stderr || entry.stdout || "（无输出）").trim().slice(0, 4000),
    "```",
  ];
  const promptText = lines.join("\n");
  const target = $("#detail-view")?.hidden ? $("#home-input") : $("#message");
  if (target) {
    target.value = target.value.trim() ? `${target.value.trim()}\n\n${promptText}` : promptText;
    target.focus();
    showToast("已将终端报错填入输入框", 1800);
  }
}

function appendTerminalBlock(entry) {
  const outEl = $("#sp-term-output");
  if (!outEl) return;
  const empty = outEl.querySelector(".sp-term-empty");
  if (empty) empty.remove();

  const card = document.createElement("div");
  card.className = "sp-term-entry" + (entry.ok ? " is-ok" : " is-err");
  const dur = formatDurationCompact(entry.duration_ms || 0);
  const combined = [entry.stdout, entry.stderr].filter((s) => s && s.trim()).join("\n").trim() || "（命令无输出）";
  card.innerHTML = `
    <div class="sp-term-entry-head">
      <code class="sp-term-cmd">$ ${escapeHtml(entry.command)}</code>
      <div class="sp-term-entry-meta">
        <span class="sp-term-code ${entry.ok ? "is-ok" : "is-err"}">exit ${entry.returncode}</span>
        <span>${escapeHtml(dur)}</span>
        ${entry.ok ? "" : '<button type="button" class="sp-mini-btn is-accent sp-term-fix-btn">发给 AI 修复</button>'}
      </div>
    </div>
    <pre class="sp-term-pre">${escapeHtml(combined)}</pre>
  `;
  card.querySelector(".sp-term-fix-btn")?.addEventListener("click", () => sendErrorToAi(entry));
  outEl.appendChild(card);
  outEl.scrollTop = outEl.scrollHeight;
}

export async function runTerminalCommand(rawCmd) {
  const cmd = String(rawCmd || "").trim();
  if (!cmd) return;
  const inputEl = $("#sp-term-input");
  const runBtn = $("#sp-term-run");
  const ctx = getSidePanelWorkspace();
  syncTerminalCwd();

  if (termHistory[termHistory.length - 1] !== cmd) {
    termHistory.push(cmd);
    if (termHistory.length > 50) termHistory.shift();
  }
  termHistoryIdx = termHistory.length;

  if (runBtn) {
    runBtn.disabled = true;
    runBtn.textContent = "运行中…";
  }
  try {
    const res = await api("/api/workspace/terminal/exec", {
      method: "POST",
      body: JSON.stringify({ dir: ctx.dir, command: cmd, timeout: 45 }),
    });
    appendTerminalBlock(res);
    if (inputEl) inputEl.value = "";
  } catch (err) {
    appendTerminalBlock({
      ok: false,
      returncode: -1,
      command: cmd,
      cwd: ctx.dir,
      stdout: "",
      stderr: err.message,
      duration_ms: 0,
    });
  } finally {
    if (runBtn) {
      runBtn.disabled = false;
      runBtn.textContent = "运行";
    }
    inputEl?.focus();
  }
}

export function initTerminalTab() {
  const form = $("#sp-term-form");
  const inputEl = $("#sp-term-input");
  form?.addEventListener("submit", (e) => {
    e.preventDefault();
    runTerminalCommand(inputEl?.value || "");
  });
  inputEl?.addEventListener("keydown", (e) => {
    if (e.key === "ArrowUp") {
      if (!termHistory.length) return;
      e.preventDefault();
      termHistoryIdx = Math.max(0, termHistoryIdx - 1);
      inputEl.value = termHistory[termHistoryIdx] || "";
    } else if (e.key === "ArrowDown") {
      if (!termHistory.length) return;
      e.preventDefault();
      termHistoryIdx = Math.min(termHistory.length, termHistoryIdx + 1);
      inputEl.value = termHistory[termHistoryIdx] || "";
    }
  });
  $("#sp-term-clear")?.addEventListener("click", () => {
    const outEl = $("#sp-term-output");
    if (outEl) {
      outEl.innerHTML = '<div class="quota-empty sp-term-empty" style="padding:14px">在当前工作区快速运行构建、测试或 Git 命令；若报错可一键发给 AI 修复。</div>';
    }
  });
  document.querySelectorAll(".sp-term-quick[data-cmd]").forEach((btn) => {
    btn.addEventListener("click", () => runTerminalCommand(btn.dataset.cmd));
  });
  syncTerminalCwd();
}
