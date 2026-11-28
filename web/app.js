(() => {
  const $ = (s) => document.querySelector(s);
  const STORAGE_LAST_RUN = "ai_workbench_last_run_id";
  const STORAGE_DRAFT_PREFIX = "ai_workbench_draft_";
  const STORAGE_SELECTED_MODEL = "ai_workbench_selected_model";
  const STORAGE_STAGE_MODELS = "ai_workbench_stage_models_v1";
  const STORAGE_LAYOUT = "ai_workbench_layout_v1";
  const STORAGE_SEND_MODE = "ai_workbench_send_mode_v1";
  const STORAGE_PERM_MODE = "ai_workbench_perm_mode_v1";

  const PERM_MODES = {
    read_only: {
      label: "仅可查看",
      cls: "",
      icon: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M8 1.8 13 3.8v3.9c0 3.2-2.1 5.6-5 6.6-2.9-1-5-3.4-5-6.6V3.8L8 1.8Z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/><path d="m5.8 8 1.5 1.5L10.4 6.4" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    },
    workspace_write: {
      label: "工作区内修改",
      cls: "is-write",
      icon: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M8 1.8 13 3.8v3.9c0 3.2-2.1 5.6-5 6.6-2.9-1-5-3.4-5-6.6V3.8L8 1.8Z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/><path d="M6.2 9.8 10 6m-1.3-.4 1.7 1.7M5.7 10.3l1.3-.3" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    },
    full_access: {
      label: "完全权限",
      cls: "is-full",
      icon: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M8 1.8 13 3.8v3.9c0 3.2-2.1 5.6-5 6.6-2.9-1-5-3.4-5-6.6V3.8L8 1.8Z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/><path d="M8 5.2v3.3" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/><circle cx="8" cy="10.8" r="0.8" fill="currentColor"/></svg>`,
    },
  };

  const STAGE_ROLES = [
    { id: "coord", display_name: "协调员", role: "协调" },
    { id: "exec", display_name: "执行者", role: "执行" },
    { id: "review", display_name: "复核员", role: "复核" },
    { id: "report", display_name: "汇报员", role: "汇报" },
  ];

  const EFFORT_LABELS = { none: "关闭", low: "低", medium: "中", high: "高", xhigh: "超高", max: "Max" };
  const CODEX_EFFORT_LABELS = { low: "低", medium: "中", high: "高", xhigh: "极高" };

  function effortLabelFor(service, effort) {
    if (!effort) return "";
    if (service === "codex_cli") return CODEX_EFFORT_LABELS[effort] || effort;
    return EFFORT_LABELS[effort] || effort;
  }

  const PHASE_LABELS = {
    direct: "直接对话",
    coordinator: "协调",
    executor: "执行",
    reviewer: "复核",
    reporter: "汇报",
  };

  const ROLE_COLORS = {
    协调: "#2dd4bf",
    执行: "#60a5fa",
    复核: "#a78bfa",
    汇报: "#fb923c",
  };

  const STATUS_TEXT = {
    queued: "排队中",
    running: "运行中",
    waiting_user: "待确认",
    stopped: "已停止",
    failed: "失败",
    completed: "已完成",
  };

  const state = {
    selectedId: null,
    selectedRun: null,
    messagesCache: [],
    after: 0,
    detailToken: 0,
    runs: [],
    projects: [],
    activeProjectId: null,
    menuProjectId: null,
    showArchived: false,
    filesContext: { dir: "", subpath: "", projectId: null, preview: null },
    providers: [],
    presets: [],
    modelSections: [],
    selectedModel: null,
    stageModels: {},
    autoRoute: { enabled: true, easy: null, hard: null },
    uiPrefs: {},
    layout: null,
    popoverContext: null,
    popoverMeta: null,
    submenuCloseTimer: null,
    cliStatus: {},
    defaultWorkspace: "",
    editingProviderId: null,
    homeMode: "direct",
    homeAttachments: [],
    attachments: [],
    messageQueues: {},
    sendMode: localStorage.getItem(STORAGE_SEND_MODE) === "now" ? "now" : "queue",
    permissionMode: ["read_only", "workspace_write", "full_access"].includes(localStorage.getItem(STORAGE_PERM_MODE))
      ? localStorage.getItem(STORAGE_PERM_MODE)
      : "read_only",
    dispatchingQueue: false,
    latestReportMd: "",
    activeStatTab: null,
    activeStatAnchor: null,
    sidePanelOpen: false,
    sidePanelFullscreen: false,
    sidePanelSide: "right",
    sidePanelTab: "files",
    sidePanelFiles: { dir: "", subpath: "", projectId: null, preview: null },
    sidePanelDiff: { baseRef: "", data: null, checkpoints: [], comments: [] },
    sidePanelMemory: { dir: "", data: null, dirty: false },
    cmdPalette: { open: false, query: "", items: [], selectedIdx: 0, timer: null },
    timelinePinned: false,
    timelineResizing: false,
    timelineHideTimer: null,
    timelineItems: [],
    timelineActiveId: null,
    timelineMode: "all",
    timelineHoveredId: null,
    seenNoticeId: null,
    extensionsData: null,
    extTab: "apps",
    extSource: "all",
    extQuery: "",
    editingSkillId: null,
    liveStreams: {},
    eventSource: null,
    sseConnected: false,
    sseRetryTimer: null,
    sseRefreshTimer: null,
    streamRaf: 0,
    streamTickTimer: null,
    pollTimer: null,
    toastTimer: null,
    toastHideTimer: null,
  };

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  function prefersReducedMotion() {
    return typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function triggerDiscreteAnimation(el, durationMs = 280) {
    if (!el || prefersReducedMotion()) return;
    el.dataset.animating = "1";
    clearTimeout(el._animGateTimer);
    el._animGateTimer = setTimeout(() => {
      delete el.dataset.animating;
      el._animGateTimer = null;
    }, durationMs);
  }

  function showToast(text, duration = 2600) {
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

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatRelativeTime(iso) {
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

  function formatTime(iso, withSeconds = false) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n) => String(n).padStart(2, "0");
    const base = `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return withSeconds ? `${base}:${pad(d.getSeconds())}` : base;
  }

  function formatZhMonthTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function formatTokens(n) {
    const val = Number(n || 0);
    if (val >= 10000) return `${(val / 10000).toFixed(1)} 万 tokens`;
    return `${val.toLocaleString()} tokens`;
  }

  function formatDuration(ms) {
    const sec = Number(ms || 0) / 1000;
    if (sec < 60) return `${sec.toFixed(1)} 秒`;
    return `${Math.floor(sec / 60)} 分 ${Math.round(sec % 60)} 秒`;
  }

  function formatDurationCompact(ms) {
    const val = Number(ms || 0);
    if (val <= 0) return "—";
    if (val < 1000) return `${Math.round(val)}毫秒`;
    const totalSec = Math.round(val / 1000);
    if (totalSec < 60) return `${(val / 1000).toFixed(val < 10000 ? 1 : 0).replace(/\.0$/, "")}秒`;
    const mins = Math.floor(totalSec / 60);
    const secs = totalSec % 60;
    return secs > 0 ? `${mins}分${secs}秒` : `${mins}分`;
  }

  function formatCompactTok(n) {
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

  function formatNumTok(n) {
    return `${Math.round(Number(n || 0)).toLocaleString()} tok`;
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        () => showToast("已复制到剪贴板"),
        () => fallbackCopy(text)
      );
    } else {
      fallbackCopy(text);
    }
  }

  function fallbackCopy(text) {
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

  // ---- 安全渲染器 ----

  function sanitizeHtmlTable(html) {
    const parser = new DOMParser();
    const doc = parser.parseFromString(html, "text/html");
    const allowedTags = new Set(["TABLE", "THEAD", "TBODY", "TFOOT", "TR", "TH", "TD", "CAPTION"]);
    function cleanNode(node) {
      if (node.nodeType === Node.TEXT_NODE) return escapeHtml(node.textContent);
      if (node.nodeType !== Node.ELEMENT_NODE) return "";
      const tag = node.tagName.toUpperCase();
      if (tag === "SCRIPT" || tag === "STYLE" || tag === "IFRAME") return "";
      const inner = Array.from(node.childNodes).map(cleanNode).join("");
      if (!allowedTags.has(tag)) return inner;
      const lower = tag.toLowerCase();
      let attrs = "";
      if (tag === "TH" || tag === "TD") {
        const colspan = parseInt(node.getAttribute("colspan"), 10);
        const rowspan = parseInt(node.getAttribute("rowspan"), 10);
        if (colspan > 1 && colspan <= 20) attrs += ` colspan="${colspan}"`;
        if (rowspan > 1 && rowspan <= 20) attrs += ` rowspan="${rowspan}"`;
      }
      return `<${lower}${attrs}>${inner}</${lower}>`;
    }
    const table = doc.body.querySelector("table");
    return table ? `<div class="table-wrap">${cleanNode(table)}</div>` : escapeHtml(html);
  }

  function renderInline(text) {
    let out = escapeHtml(text);
    out = out.replace(/&lt;br\s*\/?&gt;/gi, "<br>");
    out = out.replace(/`([^`\n]+)`/g, '<code class="inline-code">$1</code>');
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a class="msg-link" href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
    return out;
  }

  function renderMarkdownSegment(segment) {
    const lines = segment.replace(/\r\n/g, "\n").split("\n");
    const html = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        const parseRow = (r) => r.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
        const headers = parseRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          bodyRows.push(parseRow(lines[i]));
          i++;
        }
        html.push(`<div class="table-wrap"><table><thead><tr>${headers.map((h) => `<th>${renderInline(h)}</th>`).join("")}</tr></thead><tbody>${bodyRows.map((row) => `<tr>${row.map((c) => `<td>${renderInline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
        continue;
      }
      const hMatch = line.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) { html.push(`<h${hMatch[1].length}>${renderInline(hMatch[2])}</h${hMatch[1].length}>`); i++; continue; }
      if (/^>\s?/.test(line)) {
        const q = [];
        while (i < lines.length && /^>\s?/.test(lines[i])) { q.push(renderInline(lines[i].replace(/^>\s?/, ""))); i++; }
        html.push(`<blockquote>${q.join("<br>")}</blockquote>`);
        continue;
      }
      if (/^\s*[-*+]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) { items.push(`<li>${renderInline(lines[i].replace(/^\s*[-*+]\s+/, ""))}</li>`); i++; }
        html.push(`<ul>${items.join("")}</ul>`);
        continue;
      }
      if (/^\s*\d+\.\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) { items.push(`<li>${renderInline(lines[i].replace(/^\s*\d+\.\s+/, ""))}</li>`); i++; }
        html.push(`<ol>${items.join("")}</ol>`);
        continue;
      }
      const para = [];
      while (
        i < lines.length && lines[i].trim() &&
        !/^(#{1,4})\s+/.test(lines[i]) && !/^>\s?/.test(lines[i]) &&
        !/^\s*[-*+]\s+/.test(lines[i]) && !/^\s*\d+\.\s+/.test(lines[i])
      ) {
        if (lines[i].includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) break;
        para.push(renderInline(lines[i]));
        i++;
      }
      if (para.length) {
        html.push(`<p>${para.join("<br>")}</p>`);
      } else if (i < lines.length) {
        // 兜底推进游标，确保任何边界文本下都绝不发生死循环
        html.push(`<p>${renderInline(lines[i])}</p>`);
        i++;
      }
    }
    return html.join("");
  }

  function renderContent(rawText) {
    const text = String(rawText ?? "");
    const tokens = [];
    let rest = text;
    rest = rest.replace(/```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g, (_, lang, code) => {
      const idx = tokens.length;
      tokens.push(`<div class="code-wrap"><div class="code-head"><span>${escapeHtml(lang || "code")}</span><button class="copy" type="button">复制代码</button></div><pre>${escapeHtml(code.replace(/\n$/, ""))}</pre></div>`);
      return `\n@@TOKEN_${idx}@@\n`;
    });
    rest = rest.replace(/<table[\s\S]*?<\/table>/gi, (match) => {
      const idx = tokens.length;
      tokens.push(sanitizeHtmlTable(match));
      return `\n@@TOKEN_${idx}@@\n`;
    });
    return rest.split(/(@@TOKEN_\d+@@)/g).map((part) => {
      const m = part.match(/^@@TOKEN_(\d+)@@$/);
      return m ? tokens[Number(m[1])] : renderMarkdownSegment(part);
    }).join("");
  }

  /**
   * 将流式 Markdown 安全拆分为「已闭合稳定块」与「仍在增长的尾块」，
   * 绝不在未闭合的代码围栏或 HTML 表格中间截断，使流式渲染保持 O(1) 增量更新。
   */
  function splitStreamingMarkdownBlocks(rawText) {
    const text = String(rawText ?? "").replace(/\r\n/g, "\n");
    if (!text) return { stable: [], tail: "" };
    const lines = text.split("\n");
    const blocks = [];
    let buf = [];
    let inFence = false;
    let tableDepth = 0;

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();
      if (!tableDepth && /^```/.test(trimmed)) {
        inFence = !inFence;
        buf.push(line);
        continue;
      }
      if (!inFence) {
        const opens = (line.match(/<table\b/gi) || []).length;
        const closes = (line.match(/<\/table>/gi) || []).length;
        tableDepth = Math.max(0, tableDepth + opens - closes);
      }
      if (!inFence && tableDepth === 0 && trimmed === "") {
        if (buf.length > 0) {
          blocks.push(buf.join("\n"));
          buf = [];
        }
        continue;
      }
      buf.push(line);
    }

    if (buf.length > 0) {
      return { stable: blocks, tail: buf.join("\n") };
    }
    if (blocks.length > 0) {
      const last = blocks.pop();
      return { stable: blocks, tail: last };
    }
    return { stable: [], tail: "" };
  }

  // ---- 智能跟底滚动控制器（仿 DeepSeek Harness ScrollFollow） ----

  const scrollFollow = (() => {
    let following = true;
    let programmaticUntil = 0;
    let bound = false;
    let btnHideTimer = null;

    const getScroller = () => $("#messages-scroll");
    const getBtn = () => $("#scroll-bottom-btn");

    const distFromBottom = (el) => {
      if (!el) return 0;
      return Math.max(0, el.scrollHeight - el.scrollTop - el.clientHeight);
    };

    const syncUi = (el) => {
      if (!el) return;
      el.classList.toggle("is-following-tail", following);
      const btn = getBtn();
      if (!btn) return;
      const dist = distFromBottom(el);
      const shouldShow = !following && dist > 150 && !$("#detail-view")?.hidden;
      if (shouldShow) {
        clearTimeout(btnHideTimer);
        btn.hidden = false;
        requestAnimationFrame(() => btn.classList.add("is-visible"));
      } else if (!btn.hidden) {
        btn.classList.remove("is-visible");
        clearTimeout(btnHideTimer);
        btnHideTimer = setTimeout(() => {
          if (!btn.classList.contains("is-visible")) btn.hidden = true;
        }, 180);
      }
    };

    const setFollowing = (val) => {
      following = Boolean(val);
      syncUi(getScroller());
    };

    const follow = (force = false, smooth = false) => {
      const el = getScroller();
      if (!el) return;
      if (!force && !following) {
        syncUi(el);
        return;
      }
      following = true;
      const target = Math.max(0, el.scrollHeight - el.clientHeight);
      if (smooth && !prefersReducedMotion() && Math.abs(target - el.scrollTop) > 40) {
        programmaticUntil = Date.now() + 450;
        el.scrollTo({ top: target, behavior: "smooth" });
      } else {
        programmaticUntil = Date.now() + 80;
        el.scrollTop = target;
      }
      syncUi(el);
    };

    const init = () => {
      if (bound) return;
      const el = getScroller();
      if (!el) return;
      bound = true;

      el.addEventListener("wheel", (e) => {
        if (e.deltaY < 0) {
          programmaticUntil = 0;
          if (following) setFollowing(false);
        }
      }, { passive: true });

      el.addEventListener("touchstart", () => {
        programmaticUntil = 0;
      }, { passive: true });

      el.addEventListener("pointerdown", (e) => {
        // 点击滚动条轨道/滑块立即释放自动跟底，绝不与拖拽抢夺
        if (e.offsetX >= el.clientWidth - 14) {
          programmaticUntil = 0;
          if (following) setFollowing(false);
        }
      }, { passive: true });

      el.addEventListener("scroll", () => {
        const dist = distFromBottom(el);
        if (dist <= 36) {
          if (!following) setFollowing(true);
          else syncUi(el);
          return;
        }
        if (Date.now() > programmaticUntil && dist > 90) {
          if (following) setFollowing(false);
          else syncUi(el);
        } else {
          syncUi(el);
        }
      }, { passive: true });

      getBtn()?.addEventListener("click", () => {
        follow(true, true);
      });
    };

    return {
      init,
      follow,
      setFollowing,
      isFollowing: () => following,
      reset: () => { following = true; programmaticUntil = 0; syncUi(getScroller()); },
      hideButton: () => {
        const btn = getBtn();
        if (btn) { btn.classList.remove("is-visible"); btn.hidden = true; }
      },
    };
  })();

  // ---- 模型与订阅状态 ----

  function isCliKind(kind) {
    return kind === "codex_cli" || kind === "gemini_cli" || kind === "dsh_cli";
  }

  function getDefaultProvider() {
    return state.providers.find((p) => p.is_default) || state.providers[0] || null;
  }

  function buildEngineSelectOptions(selectEl, selectedValue) {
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

  function formatSelectedModelLabel(sel) {
    if (!sel) return "选择模型";
    const eff = effortLabelFor(sel.service, sel.effort);
    return `${sel.label || sel.model}${eff ? " " + eff : ""}`;
  }

  function persistUiPrefs(patch) {
    state.uiPrefs = { ...(state.uiPrefs || {}), ...patch };
    api("/api/config", {
      method: "POST",
      body: JSON.stringify({ ui_prefs: patch }),
    }).catch(() => {});
  }

  function pickInitialSelectedModel() {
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

  function loadSavedStageModels(fallback) {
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

  function saveStageModels() {
    localStorage.setItem(STORAGE_STAGE_MODELS, JSON.stringify(state.stageModels));
    persistUiPrefs({ stage_models: state.stageModels });
  }

  const STORAGE_AUTO_ROUTE = "ai_workbench_auto_route_v1";

  function findCatalogChoice(matcher) {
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

  function loadSavedAutoRoute(fallback) {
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

  function saveAutoRoute() {
    localStorage.setItem(STORAGE_AUTO_ROUTE, JSON.stringify(state.autoRoute));
    persistUiPrefs({ auto_route: state.autoRoute });
  }

  function updateModelTriggerLabels() {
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

  function findCatalogLabelForMember(member) {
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

  function updateSidebarProviderBadge() {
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

  function quotaLevelClass(bar) {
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

  function formatResetCountdown(iso) {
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

  function showQuotaHoverPill(rowEl, text) {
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

  function hideQuotaHoverPill() {
    const pill = $("#quota-hover-pill");
    if (pill) pill.hidden = true;
  }

  function renderQuotas(quotas) {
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

  async function loadQuotas(forceRefresh = false) {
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

  async function loadProviders() {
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

  function renderPermissionTriggers() {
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

  function closePermissionPopover() {
    const pop = $("#permission-popover");
    if (pop) pop.hidden = true;
    document.querySelectorAll(".perm-trigger.is-open").forEach((b) => b.classList.remove("is-open"));
  }

  function togglePermissionPopover(anchorEl) {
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

  function setPermissionMode(mode) {
    if (!PERM_MODES[mode]) return;
    state.permissionMode = mode;
    localStorage.setItem(STORAGE_PERM_MODE, mode);
    renderPermissionTriggers();
    closePermissionPopover();
    persistUiPrefs({ permission_mode: mode });
    showToast(`已切换权限模式：${PERM_MODES[mode].label}`, 1600);
  }

  function closeCollabPopovers() {
    const el = $("#collab-stages-popover");
    if (el) el.hidden = true;
    $("#home-stages-trigger")?.classList.remove("is-open");
  }

  function toggleCollabPopover(popSel, anchorEl) {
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

  function closeModelPopover() {
    $("#model-popover").hidden = true;
    $("#effort-submenu").hidden = true;
    document.querySelectorAll(".model-trigger.is-open, .stage-pill.is-open, .member-pill.is-open").forEach((el) =>
      el.classList.remove("is-open")
    );
    state.popoverContext = null;
    state.popoverMeta = null;
  }

  function getActiveModelRef(context) {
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

  async function applyModelSelection(choice, context) {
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

  function showEffortSubmenu(item, anchorRow, context) {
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

  function openModelPopover(triggerEl, context, meta = null) {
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

  // ---- 视图切换：主页 vs 会话详情 ----

  function showHomeView() {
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

  let _runListOrderSig = "";

  function normalizeFsPath(p) {
    return String(p || "").trim().replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
  }

  function isSubPathOf(childNorm, parentNorm) {
    if (!childNorm || !parentNorm) return false;
    return childNorm === parentNorm || childNorm.startsWith(parentNorm + "/");
  }

  function resolveRunProject(run, projects = state.projects) {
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

  function renderRunList() {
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

  function getActiveProject() {
    return state.projects.find((p) => p.id === state.activeProjectId) || state.projects[0] || null;
  }

  function syncHomeProjectLabel() {
    const lbl = $("#home-project-label");
    if (!lbl) return;
    const p = getActiveProject();
    lbl.textContent = p ? p.name : "默认目录";
  }

  function updateHomeProjectSelect() {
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

  let _runMenuId = null;
  let _runSubKind = null;
  let _runSubHideTimer = null;
  let _quickInputResolve = null;

  function openQuickInput({ title, label, value = "", placeholder = "", hint = "", submitText = "确定", allowEmpty = false }) {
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

  function closeRunSubmenu() {
    clearTimeout(_runSubHideTimer);
    const sub = $("#run-submenu");
    if (sub) sub.hidden = true;
    _runSubKind = null;
    document.querySelectorAll("#run-menu .cm-item.is-sub-open").forEach((el) => el.classList.remove("is-sub-open"));
  }

  function closeRunMenu() {
    closeRunSubmenu();
    const menu = $("#run-menu");
    if (menu) menu.hidden = true;
    _runMenuId = null;
    document.querySelectorAll(".run-item.is-menu-open, .proj-run-item.is-menu-open").forEach((el) => el.classList.remove("is-menu-open"));
  }

  function getMenuRun() {
    if (_runMenuId == null) return null;
    return state.runs.find((r) => r.id === _runMenuId) || null;
  }

  function openRunMenu(run, clientX, clientY, rowEl) {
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

  async function buildRunMarkdownTranscript(run) {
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

  function downloadTextFile(filename, content) {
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

  async function updateRunMeta(runId, patch, toastText = "") {
    await api(`/api/runs/${runId}/update`, {
      method: "POST",
      body: JSON.stringify(patch),
    });
    await loadRuns(runId === state.selectedId);
    if (toastText) showToast(toastText, 1600);
  }

  function openRunSubmenu(kind, anchorBtn) {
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

  async function handleRunMenuAction(act) {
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

  function initRunContextMenu() {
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

  function closeProjectMenu() {
    $("#project-menu").hidden = true;
    state.menuProjectId = null;
    document.querySelectorAll(".proj-row.is-menu-open").forEach((el) => el.classList.remove("is-menu-open"));
  }

  function openProjectMenu(project, anchorBtn, rowEl) {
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

  let _projTreeStructSig = "";
  const _virtualFolderCollapsed = new Map();

  const FOLDER_ICON_SVG =
    '<svg class="proj-folder-svg" viewBox="0 0 16 16" fill="none" aria-hidden="true">' +
    '<path d="M1.8 4.2A1.4 1.4 0 0 1 3.2 2.8h3.1l1.4 1.5h5.1a1.4 1.4 0 0 1 1.4 1.4v6.1a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4V4.2Z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>' +
    "</svg>";

  function buildProjectHierarchy() {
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

  function expandProjectAncestorsForRun(run) {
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

  function renderProjectTree() {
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

  async function loadProjects() {
    const data = await api("/api/projects");
    state.projects = data.projects || [];
    updateHomeProjectSelect();
    renderProjectTree();
    renderRunList();
  }

  function openProjectDialog(project = null) {
    $("#proj-id").value = project ? String(project.id) : "";
    $("#proj-path").value = project ? project.path : "";
    $("#proj-name").value = project ? project.name : "";
    $("#proj-section").value = project ? project.section || "默认" : "默认";
    $("#proj-create-dir").checked = false;
    $("#project-dialog-title").textContent = project ? `编辑项目：${project.name}` : "新建 / 添加项目";
    $("#project-dialog").showModal();
    $("#proj-path").focus();
  }

  async function handleProjectMenuAction(act) {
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

  function formatFileSize(bytes) {
    const b = Number(bytes || 0);
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / 1024 / 1024).toFixed(1)} MB`;
  }

  async function loadFilesList(subpath = "") {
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

  async function openFilesDialog({ projectId = null, dir = "", title = "工作区文件" }) {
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

  async function loadRuns(refreshDetail = true) {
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

  async function selectRun(id) {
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

  // ---- 主页直接发送创建任务 ----

  function buildMembersForSelection(mode, sel) {
    const makeBase = (choice) => {
      const chosen = choice || state.selectedModel || {
        service: "mock",
        model: "simulated",
        effort: "",
        provider_name: "模拟模型",
        provider_id: null,
        label: "AI 助手",
      };
      const base = {
        service: chosen.service || "mock",
        model: chosen.model || "auto",
        effort: chosen.effort || "",
        provider_name: chosen.provider_name || "AI",
      };
      if (chosen.provider_id != null) base.provider_id = chosen.provider_id;
      return { chosen, base };
    };

    if (mode === "direct") {
      const { chosen, base } = makeBase(sel);
      return [{ id: "assistant", display_name: chosen.label || chosen.provider_name || "AI 助手", role: "执行", ...base }];
    }
    return STAGE_ROLES.map((r) => {
      const { base } = makeBase(state.stageModels[r.role] || sel);
      const item = { id: r.id, display_name: r.display_name, role: r.role, ...base };
      if (r.role === "执行" && state.autoRoute?.enabled) {
        const easyChoice = state.autoRoute.easy || sel;
        const hardChoice = state.autoRoute.hard || sel;
        const toTarget = (c) => {
          const { chosen, base: b } = makeBase(c);
          return { ...b, label: formatSelectedModelLabel(chosen) };
        };
        item.auto_route = {
          enabled: true,
          easy: toTarget(easyChoice),
          hard: toTarget(hardChoice),
        };
      }
      return item;
    });
  }

  function formatFileSize(bytes) {
    const n = Number(bytes || 0);
    if (n <= 0) return "";
    if (n < 1024) return `${n}B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)}KB`;
    return `${(n / (1024 * 1024)).toFixed(1)}MB`;
  }

  function openImageLightbox(src) {
    if (!src) return;
    const lb = $("#img-lightbox");
    const img = $("#img-lightbox-pic");
    img.src = src;
    lb.hidden = false;
  }

  function renderChips(box, list) {
    box.innerHTML = "";
    if (!list.length) { box.hidden = true; return; }
    box.hidden = false;
    list.forEach((att, idx) => {
      if (att.kind === "image" && att.url) {
        const wrap = document.createElement("div");
        wrap.className = "attach-chip-img";
        wrap.title = att.name || "图片";
        wrap.innerHTML = `<img src="${escapeHtml(att.url)}" alt="${escapeHtml(att.name || "图片")}"><button type="button" title="移除">✕</button>`;
        wrap.querySelector("img").addEventListener("click", () => openImageLightbox(att.url));
        wrap.querySelector("button").addEventListener("click", (e) => {
          e.stopPropagation();
          list.splice(idx, 1);
          renderChips(box, list);
        });
        box.appendChild(wrap);
      } else {
        const chip = document.createElement("span");
        chip.className = "attach-chip";
        const sz = formatFileSize(att.size);
        chip.title = att.name || "文件";
        chip.innerHTML = `<span>📄</span><span class="attach-chip-name">${escapeHtml(att.name)}</span>${sz ? `<span class="attach-chip-size">${escapeHtml(sz)}</span>` : ""}<button type="button" title="移除">✕</button>`;
        chip.querySelector("button").addEventListener("click", () => {
          list.splice(idx, 1);
          renderChips(box, list);
        });
        box.appendChild(chip);
      }
    });
  }

  async function submitHomePrompt() {
    const input = $("#home-input");
    const rawText = input.value.trim();
    const atts = state.homeAttachments.slice();
    if (!rawText && !atts.length) return;

    const text = rawText || (atts.some((a) => a.kind === "image") ? "请查看并分析这些图片" : "请查看并分析这些文件");
    const firstLine = (rawText || atts[0]?.name || "新会话").split(/\r?\n/)[0].replace(/^#+\s*/, "").trim();
    const title = firstLine.length > 26 ? firstLine.slice(0, 26) + "…" : firstLine || "新会话";
    const mode = state.homeMode;
    const members = buildMembersForSelection(mode, state.selectedModel);
    const activeProj = getActiveProject();
    const wsDir = activeProj ? activeProj.path : state.defaultWorkspace;

    $("#home-send-btn").disabled = true;
    try {
      const created = await api("/api/runs", {
        method: "POST",
        body: JSON.stringify({
          title,
          goal: text,
          acceptance: "",
          mode,
          members,
          workspace_dir: wsDir,
          project_id: activeProj ? activeProj.id : null,
        }),
      });
      if (mode === "direct" || atts.length > 0) {
        await api(`/api/runs/${created.id}/messages`, {
          method: "POST",
          body: JSON.stringify({ content: text, continue_run: false, attachments: atts }),
        });
      }
      input.value = "";
      state.homeAttachments = [];
      renderChips($("#home-attach-chips"), state.homeAttachments);
      await selectRun(created.id);
      await sendAction("start");
    } catch (err) {
      showToast(err.message);
    } finally {
      $("#home-send-btn").disabled = false;
    }
  }

  // ---- 任务详情渲染 ----

  function renderRunDetail(run) {
    state.selectedRun = run;
    updateModelTriggerLabels();
    $("#run-title").textContent = run.title;

    const statusEl = $("#status");
    statusEl.textContent = STATUS_TEXT[run.status] || run.status;
    statusEl.className = `status-pill s-${run.status}`;

    const modeStr = run.mode === "direct" ? "直接对话" : "四角色协作";
    $("#header-stats").textContent = modeStr;
    renderSessionStatsBar(run);
    if (state.sidePanelOpen && state.sidePanelTab === "report") renderSidePanelReport();

    const phaseLabel = PHASE_LABELS[run.phase] || run.phase;
    $("#run-meta").textContent =
      run.mode === "collaboration"
        ? `当前阶段：${phaseLabel} · 负责人：${run.current_owner || "AI"}`
        : `${run.current_owner || "AI"} · ${run.current_model || "auto"}`;

    const primaryBtn = $("#btn-primary-action");
    if (run.status === "running" || run.status === "queued") {
      primaryBtn.textContent = "停止";
      primaryBtn.className = "btn btn-outline btn-sm";
      primaryBtn.dataset.action = "stop";
      primaryBtn.disabled = false;
    } else if (run.status === "stopped" || run.status === "failed") {
      primaryBtn.textContent = "继续";
      primaryBtn.className = "btn btn-primary btn-sm";
      primaryBtn.dataset.action = "retry";
      primaryBtn.disabled = false;
    } else if (run.status === "waiting_user") {
      primaryBtn.textContent = "继续";
      primaryBtn.className = "btn btn-primary btn-sm";
      primaryBtn.dataset.action = "start";
      primaryBtn.disabled = false;
    } else {
      primaryBtn.textContent = "已完成";
      primaryBtn.className = "btn btn-ghost btn-sm";
      primaryBtn.dataset.action = "";
      primaryBtn.disabled = true;
    }
    const restartBtn = $("#btn-restart");
    if (restartBtn) restartBtn.hidden = run.mode !== "collaboration";

    // 协作模式显示成员标签条，直接对话隐藏保持极简
    const pillsBox = $("#member-pills");
    if (run.mode === "collaboration") {
      pillsBox.hidden = false;
      pillsBox.innerHTML = "";
      for (const m of run.members || []) {
        const pill = document.createElement("button");
        pill.type = "button";
        const isWorking = (run.status === "running" || run.status === "queued") && m.id === run.current_owner_id;
        pill.className = "member-pill is-clickable" + (isWorking ? " is-active" : "");
        pill.title = `点击切换「${m.display_name}」使用的模型`;
        const color = ROLE_COLORS[m.role] || "#60a5fa";
        const label = findCatalogLabelForMember(m);
        pill.innerHTML = `<span class="member-dot" style="background:${color}"></span><strong>${escapeHtml(m.display_name)}</strong><span>${escapeHtml(label)} ⌄</span>`;
        pill.addEventListener("click", (e) => {
          e.stopPropagation();
          openModelPopover(pill, "detail-member", { memberId: m.id });
        });
        pillsBox.appendChild(pill);
      }
    } else {
      pillsBox.hidden = true;
    }

    const errBanner = $("#error-banner");
    if (run.last_error && run.status === "failed") {
      errBanner.hidden = false;
      $("#error-text").textContent = run.last_error;
    } else {
      errBanner.hidden = true;
    }

    const qBanner = $("#question");
    if (run.pending_question && run.status === "waiting_user") {
      qBanner.hidden = false;
      $("#question-text").textContent = run.pending_question;
    } else {
      qBanner.hidden = true;
    }

    const thinking = $("#thinking-line");
    const isBusy = run.status === "running" || run.status === "queued";
    const activeStream = state.liveStreams[run.id];
    if (run.live_stream && (!activeStream || activeStream.attempt_id !== run.live_stream.attempt_id)) {
      state.liveStreams[run.id] = { ...run.live_stream };
    } else if (!isBusy && state.liveStreams[run.id]) {
      delete state.liveStreams[run.id];
      removeLiveStreamCard();
    }
    const curStream = state.liveStreams[run.id];
    if (isBusy && !curStream) {
      thinking.hidden = false;
      $("#thinking-text").textContent =
        run.status === "running"
          ? `${run.current_owner || "AI"} 正在连接模型…`
          : "正在排队启动处理…";
    } else if (isBusy && curStream) {
      thinking.hidden = true;
      renderLiveStreamCard();
    } else {
      thinking.hidden = true;
    }

    const msgInput = $("#message");
    if (msgInput) {
      msgInput.placeholder = isBusy
        ? (state.sendMode === "now"
            ? "AI 正在回复中（当前：直接发送 · 发送将插队立即执行，Shift+Enter 换行）"
            : "AI 正在回复中（当前：排队等待 · 发送将排队等本轮完成后自动发出）")
        : "继续追问，支持 Ctrl+V 粘贴或拖入图片/文件…（Enter 发送，Shift+Enter 换行）";
    }
    renderSendModeToggle();
    renderQueuedPanel();
    maybeDispatchNextQueued(run);
  }

  // ---- 底部极简状态条 & 点击详情卡（会话统计 / Token 用量 / 上下文） ----

  function getRunStats(run) {
    if (run && run.stats) return run.stats;
    return {
      turns: 0,
      steps: 0,
      total_attempts: 0,
      model_duration_ms: 0,
      avg_step_ms: 0,
      tps: 0,
      tokens: { total: Number(run?.total_tokens || 0), input: 0, uncached_input: 0, cached: 0, output: 0, reasoning: 0, cache_hit_pct: null },
      context: { used: 0, limit: 128000, percent: 0, system: 0, tools: 0, messages: 0, model: run?.current_model || "auto" },
    };
  }

  function renderSessionStatsBar(run) {
    const s = getRunStats(run);
    const t = s.tokens || {};
    const c = s.context || {};

    // 1. 会话统计摘要
    const tpsPart = s.tps > 0 ? ` · ${s.tps} tok/s` : "";
    $("#stat-session-text").textContent = `${s.turns} 轮 ${s.steps} 步${tpsPart}`;

    // 2. Token 用量摘要
    const totalTok = Number(t.total || 0);
    const cachePart = t.cache_hit_pct != null && Number(t.cached || 0) > 0 ? ` · 缓存命中 ${t.cache_hit_pct}%` : "";
    $("#stat-tokens-text").textContent = `${formatCompactTok(totalTok)} tok${cachePart}`;

    // 3. 上下文圆环与百分比
    const pct = Math.max(0, Math.min(100, Number(c.percent || 0)));
    const pctLabel = pct > 0 && pct < 1 ? "<1%" : `${Math.round(pct)}%`;
    $("#stat-context-text").textContent = pctLabel;
    const ring = $("#stat-ctx-ring");
    if (ring) {
      const circ = 34.56;
      const offset = circ * (1 - pct / 100);
      ring.setAttribute("stroke-dashoffset", offset.toFixed(2));
      ring.classList.remove("lv-ok", "lv-warn", "lv-high");
      if (pct >= 85) ring.classList.add("lv-high");
      else if (pct >= 60) ring.classList.add("lv-warn");
      else if (pct > 0) ring.classList.add("lv-ok");
    }

    // 如果当前悬浮卡正开着，顺带实时刷新里面的数字
    if (state.activeStatTab && !$("#stats-popover").hidden) {
      renderStatsPopoverContent(state.activeStatTab, run);
    }
  }

  function renderStatsPopoverContent(tab, run) {
    const pop = $("#stats-popover");
    const s = getRunStats(run);
    const t = s.tokens || {};
    const c = s.context || {};

    if (tab === "session") {
      const totalAtt = Number(s.total_attempts || s.steps || 0);
      pop.innerHTML = `
        <div class="sp-head">
          <span class="sp-head-left">
            <svg class="stat-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M2.5 11.5a6 6 0 1 1 11 0" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/>
              <path d="M8 9.2 10.6 6" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/>
              <circle cx="8" cy="9.5" r="1.1" fill="currentColor"/>
            </svg>
            <span>会话统计</span>
          </span>
          <span class="sp-head-val">${s.turns} 轮 ${s.steps} 步</span>
        </div>
        <div class="sp-divider"></div>
        <div class="sp-rows">
          <div class="sp-row"><span class="sp-label">模型用时</span><span class="sp-val">${escapeHtml(formatDurationCompact(s.model_duration_ms))}</span></div>
          <div class="sp-row"><span class="sp-label">单步平均用时</span><span class="sp-val">${escapeHtml(formatDurationCompact(s.avg_step_ms))}</span></div>
          <div class="sp-row"><span class="sp-label">成功 / 总调用</span><span class="sp-val">${s.steps} / ${totalAtt} 步</span></div>
          <div class="sp-row"><span class="sp-label">输出速度 (TPS)</span><span class="sp-val">${s.tps > 0 ? `${s.tps} tok/s` : "—"}</span></div>
        </div>
      `;
    } else if (tab === "tokens") {
      const cacheText = t.cache_hit_pct != null ? `${t.cache_hit_pct}%` : "—";
      const hasDetail = Number(t.input || 0) > 0 || Number(t.output || 0) > 0;
      const reasonRow = Number(t.reasoning || 0) > 0
        ? `<div class="sp-row"><span class="sp-label">思考推理</span><span class="sp-val">${escapeHtml(formatNumTok(t.reasoning))}</span></div>`
        : "";
      pop.innerHTML = `
        <div class="sp-head">
          <span class="sp-head-left">
            <svg class="stat-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <ellipse cx="8" cy="4" rx="4.8" ry="1.8" stroke="currentColor" stroke-width="1.25"/>
              <path d="M3.2 4v4c0 1 2.15 1.8 4.8 1.8s4.8-.8 4.8-1.8V4" stroke="currentColor" stroke-width="1.25"/>
              <path d="M3.2 8v3.8c0 1 2.15 1.8 4.8 1.8s4.8-.8 4.8-1.8V8" stroke="currentColor" stroke-width="1.25"/>
            </svg>
            <span>Token 用量</span>
          </span>
          <span class="sp-head-val">${escapeHtml(formatNumTok(t.total))}</span>
        </div>
        <div class="sp-divider"></div>
        <div class="sp-rows">
          <div class="sp-row"><span class="sp-label">缓存命中</span><span class="sp-val">${escapeHtml(cacheText)}</span></div>
          <div class="sp-row"><span class="sp-label">未缓存输入</span><span class="sp-val">${hasDetail ? escapeHtml(formatNumTok(t.uncached_input)) : "—"}</span></div>
          <div class="sp-row"><span class="sp-label">缓存读取</span><span class="sp-val">${hasDetail ? escapeHtml(formatNumTok(t.cached)) : "—"}</span></div>
          <div class="sp-row"><span class="sp-label">输出</span><span class="sp-val">${hasDetail ? escapeHtml(formatNumTok(t.output)) : "—"}</span></div>
          ${reasonRow}
        </div>
      `;
    } else if (tab === "context") {
      const limit = Math.max(1, Number(c.limit || 128000));
      const used = Number(c.used || 0);
      const triggerTok = Number(c.trigger_tokens || Math.min(Math.round(limit * 0.7), 120000));
      const compactedCnt = Number(c.compacted_count || 0);
      const activeCnt = Number(c.active_messages || 0);
      const pct = Math.max(0, Math.min(100, Number(c.percent || 0)));
      const pctLabel = pct > 0 && pct < 1 ? "<1%" : `${Math.round(pct)}%`;
      const sysW = c.system > 0 ? Math.max(1.2, (c.system / limit) * 100) : 0;
      const toolsW = c.tools > 0 ? Math.max(1.0, (c.tools / limit) * 100) : 0;
      const msgsW = c.messages > 0 ? Math.max(1.2, (c.messages / limit) * 100) : 0;
      pop.innerHTML = `
        <div class="sp-head">
          <span class="sp-head-left is-muted">上下文已用 <strong>${escapeHtml(pctLabel)}</strong></span>
          <span class="sp-head-val">~${escapeHtml(formatCompactTok(used))} / ${escapeHtml(formatCompactTok(limit))}</span>
        </div>
        <div class="sp-ctx-bar">
          ${sysW > 0 ? `<div class="sp-ctx-seg seg-sys" style="width:${Math.min(100, sysW).toFixed(2)}%"></div>` : ""}
          ${toolsW > 0 ? `<div class="sp-ctx-seg seg-tools" style="width:${Math.min(100, toolsW).toFixed(2)}%"></div>` : ""}
          ${msgsW > 0 ? `<div class="sp-ctx-seg seg-msgs" style="width:${Math.min(100, msgsW).toFixed(2)}%"></div>` : ""}
        </div>
        <div class="sp-rows">
          <div class="sp-row"><span class="sp-label"><span class="sp-legend-dot dot-sys"></span>系统提示词</span><span class="sp-val">~${escapeHtml(formatCompactTok(c.system))}</span></div>
          <div class="sp-row"><span class="sp-label"><span class="sp-legend-dot dot-tools"></span>工作区与规则${c.memory > 0 ? `（含记忆 ~${escapeHtml(formatCompactTok(c.memory))}）` : ""}</span><span class="sp-val">~${escapeHtml(formatCompactTok(c.tools))}</span></div>
          <div class="sp-row"><span class="sp-label"><span class="sp-legend-dot dot-msgs"></span>有效对话消息</span><span class="sp-val">~${escapeHtml(formatCompactTok(c.messages))}</span></div>
          <div class="sp-row"><span class="sp-label">自动压缩阈值（${escapeHtml(c.model || "auto")}）</span><span class="sp-val">~${escapeHtml(formatCompactTok(triggerTok))}</span></div>
        </div>
        <div class="sp-divider"></div>
        <div class="sp-footer">
          <span class="sp-foot-hint">${compactedCnt > 0 ? `已折叠 ${compactedCnt} 条 · 保留 ${activeCnt} 条` : `当前有效 ${activeCnt} 条消息`}</span>
          <button type="button" id="sp-compact-btn" class="sp-compact-btn">一键压缩</button>
        </div>
      `;
      pop.querySelector("#sp-compact-btn")?.addEventListener("click", (e) => {
        e.stopPropagation();
        compactCurrentRun();
      });
    }
  }

  async function compactCurrentRun(keepRecent = 6) {
    const runId = state.selectedId;
    if (!runId) {
      showToast("请先打开一个会话", 1600);
      return;
    }
    const btn = $("#sp-compact-btn");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "压缩中…";
    }
    try {
      const res = await api(`/api/runs/${runId}/compact`, {
        method: "POST",
        body: JSON.stringify({ keep_recent: keepRecent }),
      });
      await loadDetail();
      if (state.activeStatTab === "context" && state.selectedRun) {
        renderStatsPopoverContent("context", state.selectedRun);
      }
      showToast(res.message || (res.compacted ? "已压缩早期上下文" : "当前对话较短，暂无需压缩"), 2200);
    } catch (err) {
      showToast(`压缩失败：${err.message}`);
    } finally {
      const curBtn = $("#sp-compact-btn");
      if (curBtn) {
        curBtn.disabled = false;
        curBtn.textContent = "一键压缩";
      }
    }
  }

  function closeStatsPopover() {
    const pop = $("#stats-popover");
    if (pop) pop.hidden = true;
    document.querySelectorAll(".stat-pill.is-open").forEach((b) => b.classList.remove("is-open"));
    state.activeStatTab = null;
    state.activeStatAnchor = null;
  }

  function openStatsPopover(tab, anchorEl) {
    if (!state.selectedRun) return;
    if (state.activeStatTab === tab && !$("#stats-popover").hidden) {
      closeStatsPopover();
      return;
    }
    closeModelPopover();
    closeProjectMenu();
    document.querySelectorAll(".stat-pill.is-open").forEach((b) => b.classList.remove("is-open"));
    anchorEl.classList.add("is-open");
    state.activeStatTab = tab;
    state.activeStatAnchor = anchorEl;

    const pop = $("#stats-popover");
    renderStatsPopoverContent(tab, state.selectedRun);
    pop.hidden = false;

    const rect = anchorEl.getBoundingClientRect();
    const popW = pop.offsetWidth || 296;
    const popH = pop.offsetHeight || 180;
    let left = rect.left + rect.width / 2 - popW / 2;
    left = Math.max(12, Math.min(window.innerWidth - popW - 12, left));
    let top = rect.top - popH - 10;
    if (top < 12) top = rect.bottom + 8;
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  const MSG_ICONS = {
    copy: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="5.2" y="5.2" width="7.8" height="8.2" rx="1.6" stroke="currentColor" stroke-width="1.25"/><path d="M10.8 5.2V3.8A1.4 1.4 0 0 0 9.4 2.4H3.8A1.4 1.4 0 0 0 2.4 3.8v5.8A1.4 1.4 0 0 0 3.8 11h1.4" stroke="currentColor" stroke-width="1.25"/></svg>`,
    up: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M5.2 7.4V13H3.3a1 1 0 0 1-1-1V8.4a1 1 0 0 1 1-1h1.9Zm0 0 2.2-4.3a1.3 1.3 0 0 1 2.4.65V6.6h2.4a1.3 1.3 0 0 1 1.28 1.54l-.72 3.8A1.5 1.5 0 0 1 11.29 13H5.2" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>`,
    down: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M10.8 8.6V3h1.9a1 1 0 0 1 1 1v3.6a1 1 0 0 1-1 1h-1.9Zm0 0-2.2 4.3a1.3 1.3 0 0 1-2.4-.65V9.4H3.8a1.3 1.3 0 0 1-1.28-1.54l.72-3.8A1.5 1.5 0 0 1 4.71 3h6.09" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>`,
    share: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><circle cx="11.8" cy="3.6" r="1.6" stroke="currentColor" stroke-width="1.2"/><circle cx="4.2" cy="8" r="1.6" stroke="currentColor" stroke-width="1.2"/><circle cx="11.8" cy="12.4" r="1.6" stroke="currentColor" stroke-width="1.2"/><path d="M5.6 7.2 10.4 4.4M5.6 8.8l4.8 2.8" stroke="currentColor" stroke-width="1.2"/></svg>`,
    db: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><ellipse cx="8" cy="4" rx="4.6" ry="1.7" stroke="currentColor" stroke-width="1.2"/><path d="M3.4 4v4c0 .95 2.06 1.7 4.6 1.7s4.6-.75 4.6-1.7V4" stroke="currentColor" stroke-width="1.2"/><path d="M3.4 8v3.7c0 .95 2.06 1.7 4.6 1.7s4.6-.75 4.6-1.7V8" stroke="currentColor" stroke-width="1.2"/></svg>`,
    chev: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M4.2 6.2 8 10l3.8-3.8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    chevRight: `<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M6.2 4.2 10 8l-3.8 3.8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    think: `<svg class="trace-item-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M5.6 5.6a2.4 2.4 0 1 1 2.4 2.4 2.4 2.4 0 1 1 2.4 2.4M10.4 5.6a2.4 2.4 0 1 0-2.4 2.4 2.4 2.4 0 1 0-2.4 2.4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>`,
    cmd: `<svg class="trace-item-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M6 2.8 4.8 13.2M11.2 2.8 10 13.2M3 6h10.2M2.6 10h10.2" stroke="currentColor" stroke-width="1.25" stroke-linecap="round"/></svg>`,
    tool: `<svg class="trace-item-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="3" y="2.8" width="10" height="10.4" rx="1.6" stroke="currentColor" stroke-width="1.2"/><path d="M5.5 6h5M5.5 8.5h5M5.5 11h3" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>`,
  };

  function traceFirstLinePreview(text) {
    const raw = String(text || "").replace(/\r\n/g, "\n");
    const lines = raw.split("\n");
    for (const line of lines) {
      const cleaned = line.trim().replace(/\*\*/g, "").replace(/^#+\s*/, "");
      if (cleaned) return cleaned;
    }
    return "";
  }

  const lazyTraceMarkdownStore = new Map();
  let lazyTraceMarkdownSeq = 0;

  function renderTraceStepRowHtml(step) {
    if (!step || typeof step !== "object") return "";
    if (step.type === "reasoning") {
      const fullText = String(step.text || "").trim();
      if (!fullText) return "";
      const preview = traceFirstLinePreview(fullText);
      const tid = String(++lazyTraceMarkdownSeq);
      lazyTraceMarkdownStore.set(tid, fullText);
      return `
        <details class="trace-step-details" data-kind="think" data-lazy-md="${tid}">
          <summary class="trace-step-summary">
            <span class="trace-leading" aria-hidden="true">
              <span class="trace-ico-idle">${MSG_ICONS.think}</span>
              <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
            </span>
            <span class="trace-step-label">思考</span>
            ${preview ? `<span class="trace-step-dot" aria-hidden="true"></span><span class="trace-step-preview">${escapeHtml(preview)}</span>` : ""}
          </summary>
          <div class="trace-step-body is-think"></div>
        </details>
      `;
    }
    const isCmd = step.type === "command";
    const icon = isCmd ? MSG_ICONS.cmd : MSG_ICONS.tool;
    const label = isCmd ? "代码" : (step.label || "工具");
    const title = String(step.title || (isCmd ? "运行命令" : "工具调用")).trim();
    const detail = String(step.detail || "").trim();
    if (detail) {
      return `
        <details class="trace-step-details" data-kind="${isCmd ? "code" : "tool"}">
          <summary class="trace-step-summary">
            <span class="trace-leading" aria-hidden="true">
              <span class="trace-ico-idle">${icon}</span>
              <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
            </span>
            <span class="trace-step-label">${escapeHtml(label)}</span>
            <span class="trace-step-dot" aria-hidden="true"></span>
            <span class="trace-step-preview">${escapeHtml(title)}</span>
          </summary>
          <div class="trace-step-body is-tool">
            <pre class="trace-step-code-out">${escapeHtml(detail)}</pre>
          </div>
        </details>
      `;
    }
    return `
      <div class="trace-step-flat" data-kind="${isCmd ? "code" : "tool"}">
        <span class="trace-leading" aria-hidden="true">${icon}</span>
        <span class="trace-step-label">${escapeHtml(label)}</span>
        <span class="trace-step-dot" aria-hidden="true"></span>
        <span class="trace-step-preview">${escapeHtml(title)}</span>
      </div>
    `;
  }

  function inferTraceGroupTitle(steps) {
    let hasCmd = false;
    let hasTool = false;
    let hasThink = false;
    for (const s of steps) {
      if (!s) continue;
      if (s.type === "command") hasCmd = true;
      else if (s.type === "reasoning") hasThink = true;
      else hasTool = true;
    }
    if (hasCmd && hasTool) return "运行了代码与工具";
    if (hasCmd) return "运行了代码";
    if (hasTool) return "调用了工具";
    if (hasThink) return "深度思考";
    return "执行过程";
  }

  function buildTraceHtml(m) {
    const meta = m.meta || {};
    const durText = meta.duration_ms ? `已完成，用时 ${formatDurationCompact(meta.duration_ms)}` : "已完成";
    const isCollab = meta.phase && meta.phase !== "direct";
    const roleColor = ROLE_COLORS[meta.role] || "#60a5fa";
    const rolePrefix = isCollab
      ? `<span class="trace-role-dot" style="background:${roleColor}"></span><span>${escapeHtml(m.sender_name || meta.role || "成员")} · </span>`
      : "";

    const routing = meta.routing && typeof meta.routing === "object" ? meta.routing : null;
    const routeBadge = routing
      ? `<span class="route-badge-inline ${routing.difficulty === "hard" ? "is-hard" : "is-easy"}">🧭 ${escapeHtml(routing.label || "")} → ${escapeHtml(routing.target_label || routing.target_model || "")}</span>`
      : "";

    const steps = [];
    if (routing) {
      const reasonTxt = routing.reason ? `（${routing.reason}）` : "";
      steps.push({
        type: "tool",
        label: "分流",
        title: `判定为「${routing.label || ""}」，已交由 ${routing.target_label || routing.target_model || ""} 执行`,
        detail: reasonTxt ? reasonTxt.slice(1, -1) : "",
      });
    }

    const traceArr = Array.isArray(meta.trace) ? meta.trace : [];
    const hasInterleavedReasoning = traceArr.some((s) => s && s.type === "reasoning" && String(s.text || "").trim());
    const reasoning = String(meta.reasoning || "").trim();

    if (reasoning && !hasInterleavedReasoning) {
      steps.push({ type: "reasoning", text: reasoning });
    }
    for (const step of traceArr) {
      if (!step || typeof step !== "object") continue;
      if (step.type === "reasoning" && !String(step.text || "").trim()) continue;
      steps.push(step);
    }

    const stepRowsHtml = steps.map(renderTraceStepRowHtml).filter(Boolean).join("");
    const groupTitle = inferTraceGroupTitle(steps);

    // 底部补充一行克制的模型 / token 摘要
    const infoParts = [];
    if (meta.provider_name) infoParts.push(meta.provider_name);
    if (meta.model) infoParts.push(meta.model);
    if (isCollab) infoParts.push(`阶段：${PHASE_LABELS[meta.phase] || meta.phase}`);
    if (meta.outcome) infoParts.push(`结论：${meta.outcome}`);
    const u = meta.usage || {};
    if (u.input_tokens || u.output_tokens) {
      const segs = [];
      if (u.uncached_input_tokens) segs.push(`输入 ${formatCompactTok(u.uncached_input_tokens)}`);
      if (u.cached_tokens) segs.push(`缓存 ${formatCompactTok(u.cached_tokens)}`);
      if (u.output_tokens) segs.push(`输出 ${formatCompactTok(u.output_tokens)}`);
      if (u.reasoning_tokens) segs.push(`思考 ${formatCompactTok(u.reasoning_tokens)}`);
      if (segs.length) infoParts.push(segs.join(" / "));
    }
    const groupBlock = stepRowsHtml
      ? `
        <details class="trace-group-details" open>
          <summary class="trace-group-summary">
            <span class="trace-group-chev" aria-hidden="true">${MSG_ICONS.chev}</span>
            <span>${escapeHtml(groupTitle)}</span>
          </summary>
          <div class="trace-steps-list">
            ${stepRowsHtml}
          </div>
        </details>
      `
      : "";
    const metaLine = infoParts.length
      ? `<div class="trace-meta-line">${escapeHtml(infoParts.join(" · "))}</div>`
      : "";

    return `
      <details class="msg-trace-details">
        <summary class="msg-trace-summary">${rolePrefix}<span>${escapeHtml(durText)}</span>${routeBadge}<span class="trace-chev">${MSG_ICONS.chev}</span></summary>
        <div class="msg-trace-divider"></div>
        <div class="msg-trace-body">
          ${groupBlock}
          ${metaLine}
        </div>
      </details>
      <div class="msg-trace-divider"></div>
    `;
  }

  function createMessageCard(m) {
    const timeStr = formatZhMonthTime(m.created_at);

    // 1. 用户消息：右置极简深灰圆角气泡（支持图片缩略图与文件胶囊）+ 下方时间与复制图标
    if (m.sender_type === "user") {
      const row = document.createElement("article");
      row.className = "msg-user-row";
      row.dataset.msgId = String(m.id);
      const atts = Array.isArray(m.meta?.attachments) ? m.meta.attachments : [];
      let attHtml = "";
      if (atts.length) {
        const itemsHtml = atts.map((a) => {
          if (a.kind === "image" && a.url) {
            return `<img class="msg-img-thumb" src="${escapeHtml(a.url)}" alt="${escapeHtml(a.name || "图片")}" title="点击查看大图">`;
          }
          const sz = formatFileSize(a.size);
          return `<span class="msg-file-pill" title="${escapeHtml(a.name || "文件")}"><span>📄 ${escapeHtml(a.name || "文件")}</span>${sz ? `<span class="attach-chip-size">${escapeHtml(sz)}</span>` : ""}</span>`;
        }).join("");
        attHtml = `<div class="msg-attachments">${itemsHtml}</div>`;
      }
      row.innerHTML = `
        <div class="msg-user-bubble">
          ${attHtml}
          <div class="msg-body">${renderContent(m.content)}</div>
        </div>
        <div class="msg-user-meta">
          <span>${escapeHtml(timeStr)}</span>
          <button type="button" class="msg-act-btn act-copy-msg" title="复制消息">${MSG_ICONS.copy}</button>
        </div>
      `;
      row.querySelectorAll(".msg-img-thumb").forEach((img) => {
        img.addEventListener("click", () => openImageLightbox(img.src));
      });
      row.querySelector(".act-copy-msg")?.addEventListener("click", () => copyText(m.content));
      return row;
    }

    // 2. 系统消息
    if (m.sender_type === "system") {
      const row = document.createElement("article");
      row.className = "msg-system-row";
      row.textContent = `${m.content} · ${timeStr}`;
      return row;
    }

    // 3. AI 回复：无框直出 + 顶部「已完成，用时 XX秒 ⌄」折叠区 + 底部极简操作/用量/时间栏
    const block = document.createElement("article");
    block.className = "msg-ai-block";
    block.dataset.msgId = String(m.id);

    const meta = m.meta || {};
    const tokTotal = Number(meta.tokens || meta.usage?.total_tokens || 0);
    const usageBtnHtml = tokTotal > 0
      ? `<button type="button" class="msg-usage-pill act-msg-usage" title="点击查看本条消息 Token 明细">${MSG_ICONS.db}<span>用量 ${escapeHtml(formatCompactTok(tokTotal))} tok</span></button>`
      : "";

    block.innerHTML = `
      ${buildTraceHtml(m)}
      <div class="msg-body-wrap"><div class="msg-body">${renderContent(m.content)}</div></div>
      <div class="msg-actions-bar">
        <button type="button" class="msg-act-btn act-copy-msg" title="复制 Markdown 回复">${MSG_ICONS.copy}</button>
        <button type="button" class="msg-act-btn act-thumb-up" title="赞">${MSG_ICONS.up}</button>
        <button type="button" class="msg-act-btn act-thumb-down" title="踩">${MSG_ICONS.down}</button>
        <button type="button" class="msg-act-btn act-share-msg" title="复制带标题摘要">${MSG_ICONS.share}</button>
        <span class="msg-act-sep"></span>
        ${usageBtnHtml}
        <span class="msg-time-label">${escapeHtml(timeStr)}</span>
      </div>
    `;

    block.querySelector(".act-copy-msg")?.addEventListener("click", () => copyText(m.content));
    block.querySelector(".act-share-msg")?.addEventListener("click", () => {
      const title = state.selectedRun?.title ? `【${state.selectedRun.title}】\n\n` : "";
      copyText(title + m.content);
    });
    const upBtn = block.querySelector(".act-thumb-up");
    const downBtn = block.querySelector(".act-thumb-down");
    upBtn?.addEventListener("click", () => {
      const on = upBtn.classList.toggle("is-active");
      if (on) downBtn?.classList.remove("is-active");
    });
    downBtn?.addEventListener("click", () => {
      const on = downBtn.classList.toggle("is-active");
      if (on) upBtn?.classList.remove("is-active");
    });
    block.querySelector(".act-msg-usage")?.addEventListener("click", () => {
      const u = meta.usage || {};
      const parts = [`总计 ${tokTotal.toLocaleString()} tok`];
      if (u.uncached_input_tokens) parts.push(`未缓存输入 ${u.uncached_input_tokens.toLocaleString()}`);
      if (u.cached_tokens) parts.push(`缓存读取 ${u.cached_tokens.toLocaleString()}`);
      if (u.output_tokens) parts.push(`输出 ${u.output_tokens.toLocaleString()}`);
      if (u.reasoning_tokens) parts.push(`思考 ${u.reasoning_tokens.toLocaleString()}`);
      if (meta.model) parts.push(`模型 ${meta.model}`);
      showToast(parts.join(" · "), 3800);
    });
    return block;
  }

  function applyFoldingIfLong(card) {
    const wrap = card.querySelector(".msg-body-wrap");
    const body = card.querySelector(".msg-body");
    if (!wrap || !body) return;
    if (body.scrollHeight > 1400) {
      wrap.classList.add("is-collapsed");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fold-btn";
      btn.textContent = "展开全文";
      btn.addEventListener("click", () => {
        const collapsed = wrap.classList.toggle("is-collapsed");
        btn.textContent = collapsed ? "展开全文" : "收起";
      });
      wrap.after(btn);
    }
  }

  function formatStreamElapsed(startedAt) {
    const sec = Math.max(0.1, (Date.now() / 1000) - Number(startedAt || (Date.now() / 1000)));
    if (sec < 60) return `${sec.toFixed(1)}秒`;
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}分${s}秒`;
  }

  function removeLiveStreamCard() {
    const el = $("#live-stream-card");
    if (el) el.remove();
  }

  function ensureStreamTicker() {
    const hasAny = Object.keys(state.liveStreams).length > 0;
    if (hasAny && !state.streamTickTimer) {
      state.streamTickTimer = setInterval(() => {
        const s = state.selectedId ? state.liveStreams[state.selectedId] : null;
        if (!s) {
          if (!Object.keys(state.liveStreams).length) {
            clearInterval(state.streamTickTimer);
            state.streamTickTimer = null;
          }
          return;
        }
        const labelEl = document.querySelector("#live-stream-card .stream-status-text");
        if (labelEl) {
          labelEl.textContent = `${s.stage_status || "思考"}中 · ${formatStreamElapsed(s.started_at)}`;
        }
      }, 450);
    } else if (!hasAny && state.streamTickTimer) {
      clearInterval(state.streamTickTimer);
      state.streamTickTimer = null;
    }
  }

  function ensureLiveStreamCardSkeleton(box) {
    let card = $("#live-stream-card");
    if (!card) {
      card = document.createElement("article");
      card.id = "live-stream-card";
      card.className = "msg-ai-block is-live-streaming";
      card.innerHTML = `
        <details class="msg-trace-details is-streaming">
          <summary class="msg-trace-summary">
            <span class="stream-spinner"></span>
            <span class="stream-role-slot"></span>
            <span class="stream-status-text stream-shimmer"></span>
            <span class="stream-model-slot"></span>
            <span class="stream-preview-sep" hidden></span>
            <span class="stream-preview-wrap" hidden><span class="stream-preview-text"></span></span>
            <span class="trace-chev">${MSG_ICONS.chev}</span>
          </summary>
          <div class="msg-trace-divider"></div>
          <div class="msg-trace-body">
            <div class="trace-steps-list stream-steps-wrap"></div>
            <div class="trace-meta-line stream-empty-hint">正在等待模型输出思考过程或正文…</div>
          </div>
        </details>
        <div class="msg-trace-divider"></div>
        <div class="msg-body-wrap">
          <div class="msg-body live-stream-body">
            <div class="stream-stable-blocks"></div>
            <div class="stream-tail-block"></div>
          </div>
        </div>
      `;
      card._refs = {
        roleSlot: card.querySelector(".stream-role-slot"),
        statusText: card.querySelector(".stream-status-text"),
        modelSlot: card.querySelector(".stream-model-slot"),
        previewSep: card.querySelector(".stream-preview-sep"),
        previewWrap: card.querySelector(".stream-preview-wrap"),
        previewText: card.querySelector(".stream-preview-text"),
        stepsWrap: card.querySelector(".stream-steps-wrap"),
        emptyHint: card.querySelector(".stream-empty-hint"),
        bodyEl: card.querySelector(".live-stream-body"),
        stableWrap: card.querySelector(".stream-stable-blocks"),
        tailWrap: card.querySelector(".stream-tail-block"),
      };
      card._streamState = {
        attemptId: null,
        roleKey: "",
        modelKey: "",
        stepSigs: [],
        committedTexts: [],
        lastTailText: null,
      };
      box.appendChild(card);
    }
    if (box.lastElementChild !== card) {
      box.appendChild(card);
    }
    return card;
  }

  function createLiveTraceStepNode(step) {
    if (step.type === "reasoning") {
      const det = document.createElement("details");
      det.className = "trace-step-details";
      det.dataset.kind = "think";
      det.innerHTML = `
        <summary class="trace-step-summary">
          <span class="trace-leading" aria-hidden="true">
            <span class="trace-ico-idle">${MSG_ICONS.think}</span>
            <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
          </span>
          <span class="trace-step-label">思考</span>
          <span class="trace-step-dot" aria-hidden="true"></span>
          <span class="trace-step-preview"></span>
        </summary>
        <div class="trace-step-body is-think stream-thinking-live"></div>
      `;
      det._stepRefs = {
        kind: "reasoning",
        preview: det.querySelector(".trace-step-preview"),
        body: det.querySelector(".stream-thinking-live"),
      };
      return det;
    }
    const isCmd = step.type === "command";
    const icon = isCmd ? MSG_ICONS.cmd : MSG_ICONS.tool;
    const label = isCmd ? "代码" : (step.label || "工具");
    const det = document.createElement("details");
    det.className = "trace-step-details";
    det.dataset.kind = isCmd ? "code" : "tool";
    det.innerHTML = `
      <summary class="trace-step-summary">
        <span class="trace-leading" aria-hidden="true">
          <span class="trace-ico-idle">${icon}</span>
          <span class="trace-ico-hover">${MSG_ICONS.chevRight}</span>
        </span>
        <span class="trace-step-label">${escapeHtml(label)}</span>
        <span class="trace-step-dot" aria-hidden="true"></span>
        <span class="trace-step-preview"></span>
      </summary>
      <div class="trace-step-body is-tool" hidden>
        <pre class="trace-step-code-out"></pre>
      </div>
    `;
    det._stepRefs = {
      kind: isCmd ? "command" : "tool",
      preview: det.querySelector(".trace-step-preview"),
      bodyWrap: det.querySelector(".trace-step-body"),
      codeOut: det.querySelector(".trace-step-code-out"),
    };
    return det;
  }

  function updateLiveTraceStepNode(node, step) {
    const r = node._stepRefs;
    if (!r) return;
    if (step.type === "reasoning") {
      const txt = String(step.text || "");
      const preview = traceFirstLinePreview(txt);
      if (r.preview && r.preview.textContent !== preview) r.preview.textContent = preview;
      if (r.body && r.body.textContent !== txt) r.body.textContent = txt;
    } else {
      const prefix = step.status === "completed" ? "" : "… ";
      const title = `${prefix}${String(step.title || "工具调用").trim()}`;
      const detail = String(step.detail || "").trim();
      if (r.preview && r.preview.textContent !== title) r.preview.textContent = title;
      if (r.bodyWrap) r.bodyWrap.hidden = !detail;
      if (r.codeOut && r.codeOut.textContent !== detail) r.codeOut.textContent = detail;
    }
  }

  function renderLiveStreamCard() {
    const box = $("#messages");
    const scroller = $("#messages-scroll");
    if (!box || !scroller) return;
    const runId = state.selectedId;
    const s = runId ? state.liveStreams[runId] : null;
    if (!s) {
      removeLiveStreamCard();
      ensureStreamTicker();
      return;
    }

    const emptyEl = box.querySelector(".msg-empty");
    if (emptyEl) emptyEl.remove();

    const card = ensureLiveStreamCardSkeleton(box);
    const refs = card._refs;
    const st = card._streamState;

    // 同一卡片切换新阶段/新 attempt 时轻量重置局部区域，无需整卡销毁
    const nextAttempt = s.attempt_id ?? `${s.phase || ""}:${s.started_at || ""}`;
    if (st.attemptId !== nextAttempt) {
      st.attemptId = nextAttempt;
      st.stepSigs = [];
      st.committedTexts = [];
      st.lastTailText = null;
      refs.stepsWrap.innerHTML = "";
      refs.stableWrap.innerHTML = "";
      refs.tailWrap.innerHTML = "";
    }

    const isCollab = s.mode === "collaboration" || (s.phase && s.phase !== "direct");
    const roleColor = ROLE_COLORS[s.role] || "#60a5fa";
    const roleKey = isCollab ? `${s.role || ""}|${s.owner_name || ""}` : "";
    if (st.roleKey !== roleKey) {
      st.roleKey = roleKey;
      refs.roleSlot.innerHTML = isCollab
        ? `<span class="trace-role-dot" style="background:${roleColor}"></span><span>${escapeHtml(s.owner_name || s.role || "成员")} · </span>`
        : "";
    }

    const toolSteps = Array.isArray(s.trace) ? s.trace.filter((x) => x && x.type === "tool").length : 0;
    const baseStatus = `${s.stage_status || "思考"}中`;
    const stepSuffix = toolSteps > 0 ? ` · 第 ${toolSteps} 步工具` : "";
    const statusText = `${baseStatus}${stepSuffix} · ${formatStreamElapsed(s.started_at)}`;
    if (refs.statusText.textContent !== statusText) {
      refs.statusText.textContent = statusText;
    }

    const modelName = s.model && s.model !== "auto" && s.model !== "simulated" ? String(s.model) : "";
    if (st.modelKey !== modelName) {
      st.modelKey = modelName;
      refs.modelSlot.innerHTML = modelName ? `<span class="stream-stage-tag">${escapeHtml(modelName)}</span>` : "";
    }

    // 按真实时间顺序增量同步每一条「思考 / 代码 / 工具」步骤（原地更新，不丢展开态）
    let timeline = Array.isArray(s.trace) ? s.trace.filter(Boolean) : [];
    const hasTraceReasoning = timeline.some((t) => t.type === "reasoning" && String(t.text || "").trim());
    if (!hasTraceReasoning && String(s.thinking || "").trim()) {
      timeline = [{ type: "reasoning", text: String(s.thinking) }, ...timeline];
    }

    while (refs.stepsWrap.children.length > timeline.length) {
      refs.stepsWrap.lastElementChild.remove();
      st.stepSigs.pop();
    }
    for (let i = 0; i < timeline.length; i++) {
      const step = timeline[i];
      const kindKey = step.type === "reasoning" ? "reasoning" : (step.type === "command" ? "command" : "tool");
      const sig = step.type === "reasoning"
        ? `r|${String(step.text || "").length}`
        : `${kindKey}|${step.status || ""}|${step.title || ""}|${String(step.detail || "").length}`;
      let node = refs.stepsWrap.children[i];
      if (!node || node._stepRefs?.kind !== kindKey) {
        const nextNode = createLiveTraceStepNode(step);
        if (node) refs.stepsWrap.replaceChild(nextNode, node);
        else refs.stepsWrap.appendChild(nextNode);
        node = nextNode;
        st.stepSigs[i] = "";
      }
      if (st.stepSigs[i] !== sig) {
        st.stepSigs[i] = sig;
        updateLiveTraceStepNode(node, step);
      }
    }

    refs.emptyHint.hidden = timeline.length > 0;

    // 折叠态单行流式摘要预览：始终取时间线最后一条的实时摘要
    let previewLine = "";
    if (timeline.length) {
      const lastStep = timeline[timeline.length - 1];
      if (lastStep.type === "reasoning") {
        const lines = String(lastStep.text || "").trim().split(/\n+/);
        previewLine = (lines[lines.length - 1] || "").trim().replace(/\*\*/g, "").slice(0, 120);
      } else if (lastStep.title) {
        previewLine = String(lastStep.title).trim().slice(0, 120);
      }
    }
    if (previewLine) {
      refs.previewSep.hidden = false;
      refs.previewWrap.hidden = false;
      if (refs.previewText.textContent !== previewLine) {
        refs.previewText.textContent = previewLine;
      }
    } else {
      refs.previewSep.hidden = true;
      refs.previewWrap.hidden = true;
    }

    // 增量分块 Markdown 正文渲染：已闭合段落锁死不重建，仅实时渲染末尾块
    const contentText = String(s.content || "");
    refs.bodyEl.classList.toggle("has-text", Boolean(contentText));
    if (!contentText) {
      if (st.committedTexts.length || st.lastTailText) {
        st.committedTexts = [];
        st.lastTailText = "";
        refs.stableWrap.innerHTML = "";
        refs.tailWrap.innerHTML = "";
      }
    } else {
      const { stable, tail } = splitStreamingMarkdownBlocks(contentText);
      // 检查已闭合前缀是否一致（若发生 content_replace 则只重绘变化的后缀）
      let common = 0;
      const limit = Math.min(st.committedTexts.length, stable.length);
      while (common < limit && st.committedTexts[common] === stable[common]) {
        common++;
      }
      while (refs.stableWrap.children.length > common) {
        refs.stableWrap.lastElementChild.remove();
        st.committedTexts.pop();
      }
      for (let i = common; i < stable.length; i++) {
        const chunkEl = document.createElement("div");
        chunkEl.className = "stream-md-chunk";
        chunkEl.innerHTML = renderContent(stable[i]);
        refs.stableWrap.appendChild(chunkEl);
        st.committedTexts.push(stable[i]);
      }
      if (st.lastTailText !== tail) {
        st.lastTailText = tail;
        refs.tailWrap.innerHTML = tail ? renderContent(tail) : "";
      }
    }

    const thinkingLine = $("#thinking-line");
    if (thinkingLine) thinkingLine.hidden = true;

    scrollFollow.follow(false, false);
    ensureStreamTicker();
  }

  function scheduleRenderLiveStream() {
    if (state.streamRaf) return;
    state.streamRaf = requestAnimationFrame(() => {
      state.streamRaf = 0;
      renderLiveStreamCard();
    });
  }

  function scheduleSseRunsRefresh() {
    if (state.sseRefreshTimer) return;
    state.sseRefreshTimer = setTimeout(() => {
      state.sseRefreshTimer = null;
      loadRuns(true).catch(() => {});
    }, 60);
  }

  function connectEventStream() {
    if (typeof EventSource === "undefined") return;
    if (state.eventSource) {
      try { state.eventSource.close(); } catch {}
      state.eventSource = null;
    }
    clearTimeout(state.sseRetryTimer);
    state.sseRetryTimer = null;

    const es = new EventSource("/api/events");
    state.eventSource = es;

    es.onopen = () => {
      state.sseConnected = true;
    };

    es.addEventListener("hello", (ev) => {
      state.sseConnected = true;
      try {
        const data = JSON.parse(ev.data || "{}");
        const active = data.active_streams || {};
        state.liveStreams = {};
        for (const [k, v] of Object.entries(active)) {
          if (v && v.run_id != null) state.liveStreams[Number(k)] = v;
        }
        if (state.selectedId && state.liveStreams[state.selectedId]) {
          scheduleRenderLiveStream();
        }
      } catch {}
    });

    es.addEventListener("stream_start", (ev) => {
      try {
        const d = JSON.parse(ev.data || "{}");
        const rid = Number(d.run_id);
        if (!rid) return;
        state.liveStreams[rid] = {
          run_id: rid,
          attempt_id: d.attempt_id,
          mode: d.mode || "direct",
          phase: d.phase || "direct",
          role: d.role || "",
          owner_name: d.owner_name || "AI",
          provider_name: d.provider_name || "",
          model: d.model || "",
          stage_status: d.stage_status || "连接模型",
          started_at: d.started_at || (Date.now() / 1000),
          thinking: "",
          content: "",
          trace: [],
        };
        if (rid === state.selectedId) {
          scheduleRenderLiveStream();
        }
      } catch {}
    });

    es.addEventListener("stream_phase", (ev) => {
      try {
        const d = JSON.parse(ev.data || "{}");
        const rid = Number(d.run_id);
        const s = state.liveStreams[rid];
        if (!s || (d.attempt_id && s.attempt_id !== d.attempt_id)) return;
        s.stage_status = d.stage_status || s.stage_status;
        if (rid === state.selectedId) {
          scheduleRenderLiveStream();
        }
      } catch {}
    });

    es.addEventListener("stream_delta", (ev) => {
      try {
        const d = JSON.parse(ev.data || "{}");
        const rid = Number(d.run_id);
        let s = state.liveStreams[rid];
        if (!s) {
          s = {
            run_id: rid,
            attempt_id: d.attempt_id,
            mode: "direct",
            phase: "direct",
            role: "",
            owner_name: state.selectedRun?.current_owner || "AI",
            model: state.selectedRun?.current_model || "",
            stage_status: d.stage_status || "生成回复",
            started_at: d.started_at || (Date.now() / 1000),
            thinking: "",
            content: "",
            trace: [],
          };
          state.liveStreams[rid] = s;
        }
        if (d.attempt_id && s.attempt_id && s.attempt_id !== d.attempt_id) return;
        if (d.stage_status) s.stage_status = d.stage_status;
        if (d.kind === "thinking" && d.delta) {
          s.thinking += d.delta;
          if (!Array.isArray(s.trace)) s.trace = [];
          const last = s.trace[s.trace.length - 1];
          if (last && last.type === "reasoning") {
            last.text = (last.text || "") + d.delta;
          } else {
            s.trace.push({ type: "reasoning", text: d.delta });
          }
        } else if (d.kind === "content" && d.delta) {
          s.content += d.delta;
        } else if (d.kind === "content_replace" && typeof d.content === "string") {
          s.content = d.content;
        } else if (d.kind === "tool" && d.tool) {
          if (!Array.isArray(s.trace)) s.trace = [];
          const last = s.trace[s.trace.length - 1];
          const sameLast = Boolean(
            last &&
            last.type !== "reasoning" &&
            ((d.tool.id && last.id === d.tool.id) || (!d.tool.id && last.title === d.tool.title))
          );
          if (sameLast) {
            s.trace[s.trace.length - 1] = d.tool;
          } else {
            s.trace.push(d.tool);
          }
        }
        if (rid === state.selectedId) {
          scheduleRenderLiveStream();
        }
      } catch {}
    });

    es.addEventListener("stream_end", (ev) => {
      try {
        const d = JSON.parse(ev.data || "{}");
        const rid = Number(d.run_id);
        const s = state.liveStreams[rid];
        if (s && (!d.attempt_id || s.attempt_id === d.attempt_id)) {
          s.finishing = true;
          // 等待 run_updated 拉回最终持久化消息后再无缝移除；兜底 1.5s 清理
          setTimeout(() => {
            if (state.liveStreams[rid]?.finishing && state.liveStreams[rid]?.attempt_id === s.attempt_id) {
              delete state.liveStreams[rid];
              if (rid === state.selectedId) removeLiveStreamCard();
              ensureStreamTicker();
            }
          }, 1500);
        }
      } catch {}
    });

    es.addEventListener("run_updated", () => {
      scheduleSseRunsRefresh();
    });

    es.addEventListener("workspace_changed", () => {
      if (state.sidePanelOpen && state.sidePanelTab === "diff") {
        loadSidePanelDiff();
      }
    });

    es.addEventListener("notice", (ev) => {
      try {
        const n = JSON.parse(ev.data || "{}");
        const nid = Number(n.id || 0);
        if (nid > (state.seenNoticeId || 0)) {
          state.seenNoticeId = nid;
          showToast(`🔔 ${n.text}`, 4600);
        }
      } catch {}
    });

    es.onerror = () => {
      state.sseConnected = false;
      try { es.close(); } catch {}
      state.eventSource = null;
      if (!state.sseRetryTimer) {
        state.sseRetryTimer = setTimeout(() => {
          state.sseRetryTimer = null;
          connectEventStream();
        }, 2500);
      }
    };
  }

  async function loadDetail() {
    if (!state.selectedId) return;
    const runId = state.selectedId;
    const token = state.detailToken;

    const [run, msgData] = await Promise.all([
      api(`/api/runs/${runId}`),
      api(`/api/runs/${runId}/messages?after=${state.after}`),
    ]);
    if (token !== state.detailToken || runId !== state.selectedId) return;

    const box = $("#messages");
    const scroller = $("#messages-scroll");
    const existingIds = new Set(state.messagesCache.map((x) => Number(x.id)));
    const newMsgs = (msgData.messages || []).filter(
      (m) => !existingIds.has(Number(m.id)) && !box.querySelector(`[data-msg-id="${m.id}"]`)
    );

    if (newMsgs.length > 0) {
      const emptyEl = box.querySelector(".msg-empty");
      if (emptyEl) emptyEl.remove();
      const isInitialLoad = state.after === 0 && state.messagesCache.length === 0;
      const liveCard = $("#live-stream-card");
      const replacingLive = Boolean(liveCard && (state.liveStreams[runId]?.finishing || (run.status !== "running" && run.status !== "queued")));
      if (replacingLive) {
        delete state.liveStreams[runId];
        if (liveCard) liveCard.remove();
      }
      const frag = document.createDocumentFragment();
      const appendedCards = [];
      for (const m of newMsgs) {
        existingIds.add(Number(m.id));
        state.messagesCache.push(m);
        const card = createMessageCard(m);
        if (!isInitialLoad && !replacingLive) {
          card.classList.add("msg-enter");
        }
        frag.appendChild(card);
        appendedCards.push(card);
      }
      const currentLive = $("#live-stream-card");
      if (currentLive) box.insertBefore(frag, currentLive);
      else box.appendChild(frag);
      for (const card of appendedCards) {
        applyFoldingIfLong(card);
      }
      state.after = Math.max(state.after, Number(msgData.next_after || 0));
      const hasNewUserMsg = !isInitialLoad && newMsgs.some((m) => m.sender_type === "user");
      scrollFollow.follow(isInitialLoad || hasNewUserMsg, false);
      renderTimeline();
      if (state.sidePanelOpen && state.sidePanelTab === "report") renderSidePanelReport();
    } else if (Number(msgData.next_after || 0) > state.after) {
      state.after = Number(msgData.next_after);
    } else if (state.after === 0 && !box.children.length && !state.liveStreams[runId] && !run.live_stream) {
      renderTimeline();
      box.innerHTML =
        run.status === "queued"
          ? '<div class="msg-empty">点击右上角「继续」或在下方发消息开始。</div>'
          : '<div class="msg-empty">正在等待 AI 返回第一条回复…</div>';
    }

    renderRunDetail(run);
    if (state.liveStreams[runId]) {
      renderLiveStreamCard();
    } else {
      removeLiveStreamCard();
    }
  }

  async function sendAction(name) {
    if (!state.selectedId || !name) return;
    try {
      await api(`/api/runs/${state.selectedId}/actions`, {
        method: "POST",
        body: JSON.stringify({ action: name }),
      });
      await loadRuns(true);
    } catch (err) {
      showToast(err.message);
    }
  }

  function getRunQueue(runId = state.selectedId) {
    if (!runId) return [];
    if (!state.messageQueues[runId]) state.messageQueues[runId] = [];
    return state.messageQueues[runId];
  }

  function renderQueuedPanel() {
    const panel = $("#queued-panel");
    const listEl = $("#queued-list");
    if (!panel || !listEl) return;
    const runId = state.selectedId;
    const q = getRunQueue(runId);
    if (!q.length) {
      panel.hidden = true;
      listEl.innerHTML = "";
      return;
    }
    const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
    panel.hidden = false;
    $("#queued-title").textContent = isBusy
      ? `排队等待（${q.length} 条 · 当前回复完成后自动发出）`
      : `待发送队列（${q.length} 条）`;
    const flushBtn = $("#queued-flush-btn");
    if (flushBtn) flushBtn.hidden = Boolean(isBusy);

    listEl.innerHTML = "";
    q.forEach((item, idx) => {
      const row = document.createElement("div");
      row.className = "queued-item";
      const attBadge = item.attachments?.length ? ` [📎${item.attachments.length}]` : "";
      row.innerHTML = `
        <div class="queued-item-main">
          <span class="queued-idx">#${idx + 1}</span>
          <span class="queued-text">${escapeHtml((item.content || "") + attBadge)}</span>
        </div>
        <div class="queued-item-acts">
          <button type="button" class="queued-mini-btn act-q-now" title="插队立即发送这条消息">立即发送</button>
          <button type="button" class="queued-mini-btn act-q-del" title="从队列移除">✕</button>
        </div>
      `;
      row.querySelector(".act-q-now").addEventListener("click", async () => {
        const [picked] = q.splice(idx, 1);
        renderQueuedPanel();
        if (picked) await sendMessagePayload(picked.content, picked.attachments, true);
      });
      row.querySelector(".act-q-del").addEventListener("click", () => {
        q.splice(idx, 1);
        renderQueuedPanel();
      });
      listEl.appendChild(row);
    });
  }

  async function maybeDispatchNextQueued(run) {
    if (!run || state.dispatchingQueue) return;
    if (run.status === "running" || run.status === "queued") return;
    if (run.status !== "completed" && run.status !== "waiting_user") return;
    const q = getRunQueue(run.id);
    if (!q.length || !q[0].autoDispatch) return;
    state.dispatchingQueue = true;
    const nextItem = q.shift();
    renderQueuedPanel();
    try {
      await sendMessagePayload(nextItem.content, nextItem.attachments, false);
    } finally {
      state.dispatchingQueue = false;
    }
  }

  function renderSendModeToggle() {
    const btn = $("#send-mode-btn");
    const lbl = $("#send-mode-label");
    if (!btn || !lbl) return;
    const isNow = state.sendMode === "now";
    lbl.textContent = isNow ? "直接发送" : "排队等待";
    btn.classList.toggle("is-direct", isNow);
    btn.title = isNow
      ? "当前：直接发送（AI 回复中也会立即插队发送）· 点击切换为「排队等待」"
      : "当前：排队等待（AI 回复中自动排队，完成后发出；空闲时直接发出）· 点击切换为「直接发送」";
  }

  function toggleSendMode() {
    state.sendMode = state.sendMode === "now" ? "queue" : "now";
    localStorage.setItem(STORAGE_SEND_MODE, state.sendMode);
    renderSendModeToggle();
    if (state.selectedRun) renderRunDetail(state.selectedRun);
    showToast(state.sendMode === "now" ? "已切换为：直接发送" : "已切换为：排队等待", 1400);
  }

  function enqueueComposerMessage() {
    if (!state.selectedId) return;
    const input = $("#message");
    const rawContent = input.value.trim();
    const atts = state.attachments.slice();
    if (!rawContent && !atts.length) return;
    const content = rawContent || (atts.some((a) => a.kind === "image") ? "请查看并分析这些图片" : "请查看并分析这些文件");
    const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
    const q = getRunQueue(state.selectedId);
    q.push({ content, attachments: atts, autoDispatch: Boolean(isBusy) });
    input.value = "";
    state.attachments = [];
    renderChips($("#attach-chips"), state.attachments);
    localStorage.removeItem(STORAGE_DRAFT_PREFIX + state.selectedId);
    renderQueuedPanel();
    input.focus();
    showToast(isBusy ? `已加入排队等待（第 ${q.length} 条），当前回复完自动发出` : `已加入待发送队列（共 ${q.length} 条）`, 2000);
  }

  async function sendMessagePayload(content, attachments, interrupt) {
    if (!state.selectedId) return;
    const nowBtn = $("#send-now-btn");
    if (nowBtn) nowBtn.disabled = true;
    try {
      const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
      const run = await api(`/api/runs/${state.selectedId}/messages`, {
        method: "POST",
        body: JSON.stringify({
          content,
          continue_run: true,
          interrupt: Boolean(interrupt && isBusy),
          attachments: attachments || [],
        }),
      });
      if (run.status === "queued" && !isBusy) {
        await api(`/api/runs/${state.selectedId}/actions`, {
          method: "POST",
          body: JSON.stringify({ action: "start" }),
        });
      }
      if (interrupt && isBusy) showToast("已插队直接发送", 1600);
      await loadRuns(true);
    } catch (err) {
      showToast(err.message);
    } finally {
      if (nowBtn) nowBtn.disabled = false;
      $("#message")?.focus();
    }
  }

  async function submitUserMessage(explicitMode = null) {
    if (!state.selectedId) return;
    const isBusy = state.selectedRun && (state.selectedRun.status === "running" || state.selectedRun.status === "queued");
    const mode = explicitMode || state.sendMode;
    // 排队等待模式下：仅在 AI 正在回复时入队；空闲时直接发送
    if (mode === "queue" && isBusy) {
      enqueueComposerMessage();
      return;
    }
    const input = $("#message");
    const rawContent = input.value.trim();
    const atts = state.attachments.slice();
    if (!rawContent && !atts.length) return;
    const content = rawContent || (atts.some((a) => a.kind === "image") ? "请查看并分析这些图片" : "请查看并分析这些文件");

    input.value = "";
    state.attachments = [];
    renderChips($("#attach-chips"), state.attachments);
    localStorage.removeItem(STORAGE_DRAFT_PREFIX + state.selectedId);
    await sendMessagePayload(content, atts, true);
  }

  function saveDraft() {
    if (!state.selectedId) return;
    const val = $("#message").value;
    if (val) localStorage.setItem(STORAGE_DRAFT_PREFIX + state.selectedId, val);
    else localStorage.removeItem(STORAGE_DRAFT_PREFIX + state.selectedId);
  }

  function restoreDraft(runId) {
    $("#message").value = localStorage.getItem(STORAGE_DRAFT_PREFIX + runId) || "";
  }

  // ---- 高级新建 & 成员编辑弹窗 ----

  function renderMemberRows(container, members, defaultEngineValue = null) {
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

  function collectMemberRows(container) {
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

  function defaultRolesForMode(mode) {
    return mode === "direct"
      ? [{ id: "assistant", display_name: "AI 助手", role: "执行" }]
      : [
          { id: "coord", display_name: "协调员", role: "协调" },
          { id: "exec", display_name: "执行者", role: "执行" },
          { id: "review", display_name: "复核员", role: "复核" },
          { id: "report", display_name: "汇报员", role: "汇报" },
        ];
  }

  function openCreateDialog() {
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

  function openMembersDialog() {
    if (!state.selectedRun) return;
    $("#edit-workspace").value = state.selectedRun.workspace_dir || "";
    renderMemberRows($("#edit-member-editor"), state.selectedRun.members || []);
    $("#members-dialog").showModal();
  }

  function openReportDialog() {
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

  function updateCliAuthCard(kind) {
    const card = $("#cli-auth-card");
    const httpFields = $("#http-only-fields");
    const urlInput = $("#pf-url");
    if (!isCliKind(kind)) {
      card.hidden = true;
      httpFields.hidden = false;
      urlInput.required = true;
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

  function renderPresetChips(activePresetId) {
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

  function renderModelSuggestions(models) {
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

  function applyPreset(preset) {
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

  function renderProviderList() {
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
      const card = document.createElement("div");
      card.className = "provider-card" + (p.id === state.editingProviderId ? " active" : "");
      card.innerHTML = `
        <div class="provider-card-top">
          <strong>${escapeHtml(p.name)}</strong>
          ${p.is_default ? '<span class="default-tag">默认</span>' : ""}
        </div>
        <small>模型：${escapeHtml(p.default_model)}</small>
        <small>${authBadge}</small>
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

  function loadProviderIntoForm(p) {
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

  function startNewProviderForm() {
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

  async function loadExtensions(silent = false) {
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

  function renderExtensionsDialog() {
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

  function openSkillEditor(skill = null) {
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

  async function openExtensionsDialog() {
    $("#extensions-dialog").showModal();
    $("#ext-skill-form").hidden = true;
    await loadExtensions(false);
    renderExtensionsDialog();
  }

  async function openSettingsDialog() {
    await loadProviders();
    if (state.providers.length > 0) loadProviderIntoForm(getDefaultProvider());
    else startNewProviderForm();
    $("#settings-dialog").showModal();
  }

  // ---- 图片与文件上传（支持 Ctrl+V 粘贴截图/文件、拖放、点击选择） ----

  function fileToDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("读取文件失败"));
      reader.readAsDataURL(file);
    });
  }

  async function readFilesInto(fileList, targetArr, chipBox) {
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

  async function attachLocalPaths(paths, targetArr, chipBox) {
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

  function bindComposerPasteAndDrop(formEl, textareaEl, getTargetArr, chipBox) {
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
        submitUserMessage();
      }
    });
    $("#message-form").addEventListener("submit", (e) => { e.preventDefault(); submitUserMessage(); });
    $("#send-mode-btn")?.addEventListener("click", toggleSendMode);
    renderSendModeToggle();
    $("#queued-flush-btn")?.addEventListener("click", async () => {
      const q = getRunQueue();
      if (!q.length) return;
      const nextItem = q.shift();
      renderQueuedPanel();
      if (nextItem) await sendMessagePayload(nextItem.content, nextItem.attachments, true);
    });
    $("#queued-clear-btn")?.addEventListener("click", () => {
      const q = getRunQueue();
      q.length = 0;
      renderQueuedPanel();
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

  // ---- 自由拉伸各组件布局（带持久化与双击复位） ----

  const DEFAULT_LAYOUT = {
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

  function loadLayout() {
    try {
      return { ...DEFAULT_LAYOUT, ...(JSON.parse(localStorage.getItem(STORAGE_LAYOUT) || "{}") || {}) };
    } catch {
      return { ...DEFAULT_LAYOUT };
    }
  }

  function computeMaxSidePanelWidth(sidebarW) {
    const splitEl = $("#workspace-split");
    const collapsed = $("#app-shell")?.classList.contains("sidebar-collapsed");
    const splitW = (splitEl && splitEl.clientWidth > 0)
      ? splitEl.clientWidth
      : Math.max(480, window.innerWidth - (collapsed ? 0 : Number(sidebarW || DEFAULT_LAYOUT.sidebarW)));
    return Math.max(240, splitW - 360);
  }

  function applyLayout(layout) {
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

  function saveLayout(layout) {
    state.layout = { ...layout };
    localStorage.setItem(STORAGE_LAYOUT, JSON.stringify(state.layout));
    persistUiPrefs({ layout: state.layout });
  }

  function initResizers() {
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

  // ---- 侧面板功能（开关 / 拖动与主面板交换位置 / 全屏 / 文件与报告与便签） ----

  const STORAGE_SP_NOTES = "ai_workbench_sp_notes_v1";

  function applySidePanelState(save = false) {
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

  function setSidePanelOpen(open) {
    const next = Boolean(open);
    if (next !== state.sidePanelOpen) {
      triggerDiscreteAnimation($("#workspace-split"), 280);
    }
    state.sidePanelOpen = next;
    if (!state.sidePanelOpen) state.sidePanelFullscreen = false;
    applySidePanelState(true);
    if (state.sidePanelOpen) refreshSidePanelTab();
  }

  function setSidePanelFullscreen(full) {
    if (full && !state.sidePanelOpen) state.sidePanelOpen = true;
    state.sidePanelFullscreen = Boolean(full);
    applySidePanelState(false);
    if (state.sidePanelOpen) refreshSidePanelTab();
  }

  function swapSidePanelPosition() {
    state.sidePanelSide = state.sidePanelSide === "left" ? "right" : "left";
    applySidePanelState(true);
    showToast(state.sidePanelSide === "left" ? "侧面板已移至左侧" : "侧面板已移至右侧", 1500);
  }

  function setSidePanelTab(tab) {
    state.sidePanelTab = tab || "files";
    document.querySelectorAll(".sp-tab[data-sp-tab]").forEach((b) => {
      b.classList.toggle("active", b.dataset.spTab === state.sidePanelTab);
    });
    $("#sp-pane-files").hidden = state.sidePanelTab !== "files";
    $("#sp-pane-diff").hidden = state.sidePanelTab !== "diff";
    $("#sp-pane-memory").hidden = state.sidePanelTab !== "memory";
    $("#sp-pane-report").hidden = state.sidePanelTab !== "report";
    $("#sp-pane-notes").hidden = state.sidePanelTab !== "notes";
    applySidePanelState(true);
    refreshSidePanelTab();
  }

  function getSidePanelWorkspace() {
    if (state.selectedRun) {
      return {
        projectId: state.selectedRun.project_id || null,
        dir: state.selectedRun.workspace_dir || state.defaultWorkspace,
      };
    }
    const p = getActiveProject();
    return { projectId: p?.id || null, dir: p?.path || state.defaultWorkspace };
  }

  async function loadSidePanelFiles(subpath = "") {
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

  async function loadSidePanelPreview(relPath, rowBtn) {
    document.querySelectorAll("#sp-files-list .file-entry.active").forEach((el) => el.classList.remove("active"));
    rowBtn?.classList.add("active");
    const box = $("#sp-file-preview");
    box.hidden = false;
    $("#sp-preview-name").textContent = relPath;
    $("#sp-preview-code").textContent = "正在读取…";
    try {
      const ctx = state.sidePanelFiles;
      const url = ctx.projectId
        ? `/api/projects/${ctx.projectId}/file-content?path=${encodeURIComponent(relPath)}`
        : `/api/workspace/file-content?dir=${encodeURIComponent(ctx.dir)}&path=${encodeURIComponent(relPath)}`;
      const data = await api(url);
      state.sidePanelFiles.preview = data;
      $("#sp-preview-name").textContent = `${data.name}${data.truncated ? "（已截断）" : ""}`;
      $("#sp-preview-code").textContent = data.content || "（空文件）";
    } catch (err) {
      state.sidePanelFiles.preview = null;
      $("#sp-preview-code").textContent = `无法预览：${err.message}`;
    }
  }

  function renderSidePanelReport() {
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

  function renderDiffCommentsBar() {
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

  async function loadSidePanelDiff(explicitBase = null) {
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

  async function loadSidePanelMemory() {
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

  async function saveSidePanelMemory(extraPatch = {}) {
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

  function buildStaticCommands() {
    return [
      { group: "快捷命令", title: "新建会话", sub: "返回主界面开始新任务", tag: "命令", run: () => showHomeView() },
      { group: "快捷命令", title: "压缩当前会话早期上下文", sub: "无损折叠早期对话为精简摘要，释放上下文窗口", tag: "上下文", run: () => compactCurrentRun(6) },
      { group: "快捷命令", title: "打开侧面板：变更 Diff 与检查点回滚", sub: "查看当前 Git 变更或回滚到历史隐藏快照", tag: "侧面板", run: () => { setSidePanelOpen(true); setSidePanelTab("diff"); } },
      { group: "快捷命令", title: "打开侧面板：项目记忆 (MEMORY.md)", sub: "编辑当前项目的持久规则与上下文记忆", tag: "侧面板", run: () => { setSidePanelOpen(true); setSidePanelTab("memory"); } },
      { group: "快捷命令", title: "打开侧面板：工作区文件", sub: "浏览并预览项目文件", tag: "侧面板", run: () => { setSidePanelOpen(true); setSidePanelTab("files"); } },
      { group: "快捷命令", title: "打开插件、MCP 与共享技能", sub: "管理 Codex / Antigravity / DSH 扩展与跨模型共享技能", tag: "插件", run: () => openExtensionsDialog() },
      { group: "快捷命令", title: "打开模型与订阅设置", sub: "管理账号登录与 API 配置", tag: "设置", run: () => openSettingsDialog() },
      { group: "快捷命令", title: "切换权限：仅可查看", sub: "最安全只读模式，禁止修改文件", tag: "权限", run: () => setPermissionMode("read_only") },
      { group: "快捷命令", title: "切换权限：工作区内修改", sub: "允许在当前项目目录内读写与运行测试", tag: "权限", run: () => setPermissionMode("workspace_write") },
      { group: "快捷命令", title: "切换权限：完全权限", sub: "开放完整文件与命令执行权限", tag: "权限", run: () => setPermissionMode("full_access") },
      { group: "快捷命令", title: "刷新用量与余额", sub: "立即重新查询 Codex / Antigravity / DeepSeek 额度", tag: "额度", run: () => loadQuotas(true) },
    ];
  }

  function renderCmdPaletteList() {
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

  async function jumpToRunAndMessage(runId, messageId = null) {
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

  function executeCmdPaletteItem(item) {
    closeCmdPalette();
    if (item && typeof item.run === "function") {
      Promise.resolve(item.run()).catch((err) => showToast(err.message));
    }
  }

  async function queryCmdPalette(rawQuery) {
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

  function openCmdPalette() {
    const ov = $("#cmd-palette-overlay");
    const inp = $("#cmd-palette-input");
    if (!ov || !inp) return;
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

  function closeCmdPalette() {
    const ov = $("#cmd-palette-overlay");
    if (ov) ov.hidden = true;
    state.cmdPalette.open = false;
  }

  function initCmdPalette() {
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

  function refreshSidePanelTab() {
    if (!state.sidePanelOpen) return;
    if (state.sidePanelTab === "files") loadSidePanelFiles(state.sidePanelFiles.subpath || "");
    else if (state.sidePanelTab === "diff") loadSidePanelDiff();
    else if (state.sidePanelTab === "memory") loadSidePanelMemory();
    else if (state.sidePanelTab === "report") renderSidePanelReport();
  }

  function initSidePanel() {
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
  }

  // ---- 对话视窗（左侧圆点导航 + 悬停/固定可拉伸跳转视窗） ----

  const WEEKDAYS_ZH = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

  function formatHHMM(iso) {
    if (!iso) return "--:--";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "--:--";
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function formatTimelineHeaderRange(items) {
    if (!items.length) return "";
    const first = new Date(items[0].created_at);
    const last = new Date(items[items.length - 1].created_at);
    if (Number.isNaN(first.getTime())) return "";
    const datePart = `${first.getMonth() + 1}月${first.getDate()}日${WEEKDAYS_ZH[first.getDay()]}`;
    const startHM = formatHHMM(items[0].created_at);
    const endHM = formatHHMM(items[items.length - 1].created_at);
    return startHM === endHM ? `${datePart}, ${startHM}` : `${datePart}, ${startHM} – ${endHM}`;
  }

  function buildTimelineItems() {
    const msgs = state.messagesCache || [];
    const userMsgs = msgs.filter((m) => m.sender_type === "user");
    const source = (state.selectedRun?.mode === "collaboration" && userMsgs.length <= 1)
      ? msgs.filter((m) => m.sender_type === "user" || m.sender_type === "model")
      : userMsgs;

    return source.map((m, idx) => {
      const raw = String(m.content || "").replace(/\s+/g, " ").trim();
      const atts = Array.isArray(m.meta?.attachments) ? m.meta.attachments : [];
      let suffix = "";
      if (atts.length) {
        const imgN = atts.filter((a) => a.kind === "image").length;
        const fileN = atts.length - imgN;
        const parts = [];
        if (imgN) parts.push(`${imgN} 张图片`);
        if (fileN) parts.push(`${fileN} 个文件`);
        suffix = ` (${parts.join("，")})`;
      }
      const prefix = m.sender_type === "model" && m.meta?.role ? `[${m.meta.role}] ` : "";

      // 找到该轮紧随其后的 AI 回复摘要（用于悬停单点时展示图二风格的预览卡）
      let replyPreview = "";
      if (m.sender_type === "user") {
        const msgPos = msgs.findIndex((x) => x.id === m.id);
        if (msgPos !== -1) {
          for (let j = msgPos + 1; j < msgs.length; j++) {
            if (msgs[j].sender_type === "user") break;
            if (msgs[j].sender_type === "model") {
              replyPreview = String(msgs[j].content || "").replace(/[#*`>]/g, "").replace(/\s+/g, " ").trim();
              break;
            }
          }
        }
      }

      return {
        id: m.id,
        index: idx + 1,
        total: source.length,
        created_at: m.created_at,
        time: formatHHMM(m.created_at),
        text: `${prefix}${raw || "附件消息"}${suffix}`,
        reply: replyPreview,
      };
    });
  }

  function positionTimelinePopoverParallel(anchorEl) {
    const pop = $("#timeline-popover");
    const stage = $(".messages-stage");
    if (!pop || !stage || !anchorEl) return;
    const stageRect = stage.getBoundingClientRect();
    const aRect = anchorEl.getBoundingClientRect();
    const popH = pop.offsetHeight || 140;
    const anchorCenterY = (aRect.top - stageRect.top) + aRect.height / 2;
    let top = Math.round(anchorCenterY - popH / 2);
    top = Math.max(10, Math.min(Math.max(10, stageRect.height - popH - 10), top));
    pop.style.top = `${top}px`;
  }

  function showTimelineAll(anchorEl) {
    const pop = $("#timeline-popover");
    if (!pop || !state.timelineItems.length) return;
    clearTimeout(state.timelineHideTimer);
    state.timelineMode = "all";
    state.timelineHoveredId = "all";
    pop.classList.remove("is-single");
    $("#tl-all-view").hidden = false;
    $("#tl-single-view").hidden = true;
    pop.hidden = false;
    document.querySelectorAll("#timeline-rail .tl-dot").forEach((d) => {
      d.classList.toggle("is-hovered", d.dataset.role === "overview");
    });
    positionTimelinePopoverParallel(anchorEl || $("#timeline-rail .tl-dot.is-overview"));
  }

  function showTimelineSingle(item, anchorEl) {
    const pop = $("#timeline-popover");
    if (!pop || !item) return;
    clearTimeout(state.timelineHideTimer);
    state.timelineMode = "single";
    state.timelineHoveredId = item.id;
    pop.classList.add("is-single");
    $("#tl-all-view").hidden = true;
    $("#tl-single-view").hidden = false;
    $("#tl-single-prompt").textContent = item.text;
    const replyEl = $("#tl-single-reply");
    replyEl.textContent = item.reply || "（等待或暂无助手回复）";
    $("#tl-single-idx").textContent = `${item.index} / ${item.total}`;
    $("#tl-single-time").textContent = item.time;
    pop.hidden = false;
    document.querySelectorAll("#timeline-rail .tl-dot").forEach((d) => {
      d.classList.toggle("is-hovered", Number(d.dataset.msgId) === Number(item.id));
    });
    positionTimelinePopoverParallel(anchorEl);
  }

  function jumpToTimelineMessage(msgId) {
    const target = document.querySelector(`#messages [data-msg-id="${msgId}"]`);
    if (!target) return;
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    target.classList.remove("msg-jump-flash");
    void target.offsetWidth;
    target.classList.add("msg-jump-flash");
    setTimelineActive(msgId);
  }

  function setTimelineActive(msgId) {
    state.timelineActiveId = msgId;
    document.querySelectorAll("#timeline-rail .tl-dot[data-msg-id]").forEach((dot) => {
      dot.classList.toggle("is-active", Number(dot.dataset.msgId) === Number(msgId));
    });
    document.querySelectorAll("#tl-list .tl-row").forEach((row) => {
      row.classList.toggle("is-active", Number(row.dataset.msgId) === Number(msgId));
    });
  }

  function syncTimelineActiveOnScroll() {
    const items = state.timelineItems;
    if (!items.length) return;
    const scroller = $("#messages-scroll");
    if (!scroller) return;
    const topEdge = scroller.getBoundingClientRect().top + 48;
    let activeId = items[0].id;
    for (const it of items) {
      const el = document.querySelector(`#messages [data-msg-id="${it.id}"]`);
      if (!el) continue;
      if (el.getBoundingClientRect().top <= topEdge) activeId = it.id;
      else break;
    }
    if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 24) {
      activeId = items[items.length - 1].id;
    }
    if (activeId !== state.timelineActiveId) setTimelineActive(activeId);
  }

  function renderTimeline() {
    const rail = $("#timeline-rail");
    const pop = $("#timeline-popover");
    const listEl = $("#tl-list");
    if (!rail || !pop || !listEl) return;

    const items = buildTimelineItems();
    state.timelineItems = items;
    if (!items.length) {
      rail.hidden = true;
      pop.hidden = true;
      rail.innerHTML = "";
      listEl.innerHTML = "";
      return;
    }

    rail.hidden = false;
    $("#tl-date-range").textContent = formatTimelineHeaderRange(items);
    $("#tl-turn-count").textContent = `${items.length} 轮对话`;

    rail.innerHTML = "";
    listEl.innerHTML = "";
    const latestId = items[items.length - 1].id;

    // 1. 最顶部专用竖胶囊：悬停显示全部对话总览视窗
    const overviewDot = document.createElement("button");
    overviewDot.type = "button";
    overviewDot.className = "tl-dot is-overview";
    overviewDot.dataset.role = "overview";
    overviewDot.title = "悬停查看全部对话目录";
    overviewDot.addEventListener("mouseenter", () => showTimelineAll(overviewDot));
    overviewDot.addEventListener("click", (e) => {
      e.stopPropagation();
      showTimelineAll(overviewDot);
    });
    rail.appendChild(overviewDot);

    // 2. 下方每一轮独立圆点：悬停平行显示该轮问答预览卡，点击直接跳转
    items.forEach((it) => {
      const dot = document.createElement("button");
      dot.type = "button";
      dot.className = "tl-dot" + (it.id === latestId ? " is-latest" : "");
      dot.dataset.msgId = String(it.id);
      dot.addEventListener("mouseenter", () => {
        if (state.timelinePinned && state.timelineMode === "all") return;
        showTimelineSingle(it, dot);
      });
      dot.addEventListener("click", (e) => {
        e.stopPropagation();
        jumpToTimelineMessage(it.id);
      });
      rail.appendChild(dot);

      const row = document.createElement("button");
      row.type = "button";
      row.className = "tl-row";
      row.dataset.msgId = String(it.id);
      row.innerHTML = `<span class="tl-row-time">${escapeHtml(it.time)}</span><span class="tl-row-text">${escapeHtml(it.text)}</span>`;
      row.addEventListener("click", () => {
        jumpToTimelineMessage(it.id);
        if (!state.timelinePinned) pop.hidden = true;
      });
      listEl.appendChild(row);
    });

    syncTimelineActiveOnScroll();
  }

  function initTimelineWindow() {
    const rail = $("#timeline-rail");
    const pop = $("#timeline-popover");
    const scroller = $("#messages-scroll");
    const pinBtn = $("#tl-pin-btn");
    const singleView = $("#tl-single-view");
    if (!rail || !pop) return;

    const scheduleClose = () => {
      if (state.timelinePinned || state.timelineResizing) return;
      clearTimeout(state.timelineHideTimer);
      state.timelineHideTimer = setTimeout(() => {
        if (!state.timelinePinned && !state.timelineResizing) {
          pop.hidden = true;
          document.querySelectorAll("#timeline-rail .tl-dot.is-hovered").forEach((d) => d.classList.remove("is-hovered"));
        }
      }, 220);
    };

    rail.addEventListener("mouseleave", scheduleClose);
    pop.addEventListener("mouseenter", () => clearTimeout(state.timelineHideTimer));
    pop.addEventListener("mouseleave", scheduleClose);

    singleView?.addEventListener("click", () => {
      if (state.timelineHoveredId && state.timelineHoveredId !== "all") {
        jumpToTimelineMessage(state.timelineHoveredId);
        if (!state.timelinePinned) pop.hidden = true;
      }
    });

    pinBtn?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.timelinePinned = !state.timelinePinned;
      pinBtn.classList.toggle("is-pinned", state.timelinePinned);
      pinBtn.title = state.timelinePinned ? "取消固定视窗" : "固定视窗（滚动对话时不自动收起）";
      showToast(state.timelinePinned ? "总览视窗已固定" : "已取消固定视窗", 1300);
    });

    scroller?.addEventListener("scroll", () => syncTimelineActiveOnScroll(), { passive: true });

    // 可拉伸视窗大小（右侧、底边、右下角）
    pop.querySelectorAll("[data-tl-resize]").forEach((handle) => {
      const dir = handle.dataset.tlResize;
      const bodyCls = dir === "e" ? "is-resizing-col" : dir === "s" ? "is-resizing-row" : "is-resizing-nwse";

      handle.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        clearTimeout(state.timelineHideTimer);
        state.timelineResizing = true;
        document.body.classList.add(bodyCls);

        const stage = $(".messages-stage");
        const stageRect = stage.getBoundingClientRect();
        const rect = pop.getBoundingClientRect();
        const startX = e.clientX;
        const startY = e.clientY;

        const onMove = (ev) => {
          if (dir === "e" || dir === "se") {
            const maxW = Math.max(260, stageRect.width - 48);
            const nextW = Math.round(Math.max(240, Math.min(maxW, rect.width + (ev.clientX - startX))));
            state.layout.timelineW = nextW;
          }
          if (dir === "s" || dir === "se") {
            const maxH = Math.max(180, stageRect.height - 28);
            const nextH = Math.round(Math.max(150, Math.min(maxH, rect.height + (ev.clientY - startY))));
            state.layout.timelineH = nextH;
          }
          applyLayout(state.layout);
        };

        const onUp = () => {
          state.timelineResizing = false;
          document.body.classList.remove(bodyCls);
          saveLayout(state.layout);
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
        };

        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      });

      handle.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        state.layout.timelineW = DEFAULT_LAYOUT.timelineW;
        state.layout.timelineH = DEFAULT_LAYOUT.timelineH;
        applyLayout(state.layout);
        saveLayout(state.layout);
        showToast("视窗已恢复默认大小", 1300);
      });
    });
  }

  // ---- 无边框窗口控制（拖动 / 最大化 / 边缘缩放 / 侧边栏折叠） ----

  function initWindowChrome() {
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

  function initDraggableModals() {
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

  function initLazyTraceDisclosure() {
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

  async function init() {
    initWindowChrome();
    initDraggableModals();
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
})();
