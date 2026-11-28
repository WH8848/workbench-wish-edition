import { $, state } from "./state.js";

function getSessionToken() {
  return document.querySelector('meta[name="workbench-token"]')?.getAttribute("content") || "";
}

export async function api(url, options = {}) {
  const token = getSessionToken();
  const extraHeaders = options.headers || {};
  const headers = {
    "Content-Type": "application/json",
    ...(token ? { "X-Workbench-Token": token } : {}),
    ...extraHeaders,
  };
  const res = await fetch(url, {
    ...options,
    headers,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
  return data;
}

export function prefersReducedMotion() {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function triggerDiscreteAnimation(el, durationMs = 280) {
  if (!el || prefersReducedMotion()) return;
  el.dataset.animating = "1";
  clearTimeout(el._animGateTimer);
  el._animGateTimer = setTimeout(() => {
    delete el.dataset.animating;
    el._animGateTimer = null;
  }, durationMs);
}

export function showToast(text, duration = 2600) {
  const el = $("#toast");
  if (!el) return;
  clearTimeout(state.toastTimer);
  clearTimeout(state.toastHideTimer);
  el.textContent = text;
  el.hidden = false;
  requestAnimationFrame(() => {
    el.classList.add("is-visible");
  });
  state.toastTimer = setTimeout(() => {
    el.classList.remove("is-visible");
    state.toastHideTimer = setTimeout(() => {
      if (!el.classList.contains("is-visible")) el.hidden = true;
    }, 200);
  }, duration);
}

export function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function formatRelativeTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (diffSec < 60) return "刚刚";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}分`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}时`;
  const days = Math.floor(diffSec / 86400);
  if (days < 30) return `${days}天`;
  if (days < 365) return `${Math.floor(days / 30)}个月`;
  return `${Math.floor(days / 365)}年`;
}

export function formatTime(iso, withSeconds = false) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  const base = `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return withSeconds ? `${base}:${pad(d.getSeconds())}` : base;
}

export function formatZhMonthTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatTokens(n) {
  const val = Number(n || 0);
  if (val >= 10000) return `${(val / 10000).toFixed(1)} 万 tokens`;
  return `${val.toLocaleString()} tokens`;
}

export function formatDuration(ms) {
  const sec = Number(ms || 0) / 1000;
  if (sec < 60) return `${sec.toFixed(1)} 秒`;
  return `${Math.floor(sec / 60)} 分 ${Math.round(sec % 60)} 秒`;
}

export function formatDurationCompact(ms) {
  const val = Number(ms || 0);
  if (val <= 0) return "—";
  if (val < 1000) return `${Math.round(val)}毫秒`;
  const totalSec = Math.round(val / 1000);
  if (totalSec < 60) return `${(val / 1000).toFixed(val < 10000 ? 1 : 0).replace(/\.0$/, "")}秒`;
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return secs > 0 ? `${mins}分${secs}秒` : `${mins}分`;
}

export function formatCompactTok(n) {
  const val = Number(n || 0);
  if (val >= 1_000_000) {
    const m = val / 1_000_000;
    return `${(m >= 10 || Number.isInteger(m) ? m.toFixed(0) : m.toFixed(1)).replace(/\.0$/, "")}M`;
  }
  if (val >= 1_000) {
    const k = val / 1_000;
    return `${(k >= 100 || Number.isInteger(k) ? k.toFixed(0) : k.toFixed(1)).replace(/\.0$/, "")}K`;
  }
  return String(Math.round(val));
}

export function formatNumTok(n) {
  return `${Math.round(Number(n || 0)).toLocaleString()} tok`;
}

export function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(
      () => showToast("已复制到剪贴板"),
      () => fallbackCopy(text)
    );
  } else {
    fallbackCopy(text);
  }
}

export function fallbackCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.left = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); showToast("已复制到剪贴板"); }
  catch { showToast("复制失败，请手动选中复制"); }
  document.body.removeChild(ta);
}


export function normalizeFsPath(p) {
  return String(p || "").trim().replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

export function isSubPathOf(childNorm, parentNorm) {
  if (!childNorm || !parentNorm) return false;
  return childNorm === parentNorm || childNorm.startsWith(parentNorm + "/");
}


export function downloadTextFile(filename, content) {
  const safeName = String(filename || "conversation").replace(/[\\/:*?"<>|]+/g, "_").slice(0, 80);
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = safeName.endsWith(".md") ? safeName : `${safeName}.md`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}


export function formatFileSize(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / 1024 / 1024).toFixed(1)} MB`;
}
