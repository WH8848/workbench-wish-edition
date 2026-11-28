export const $ = (s) => document.querySelector(s);
export const STORAGE_LAST_RUN = "ai_workbench_last_run_id";
export const STORAGE_DRAFT_PREFIX = "ai_workbench_draft_";
export const STORAGE_SELECTED_MODEL = "ai_workbench_selected_model";
export const STORAGE_STAGE_MODELS = "ai_workbench_stage_models_v1";
export const STORAGE_LAYOUT = "ai_workbench_layout_v1";
export const STORAGE_SEND_MODE = "ai_workbench_send_mode_v1";
export const STORAGE_PERM_MODE = "ai_workbench_perm_mode_v1";

export const PERM_MODES = {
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

export const STAGE_ROLES = [
  { id: "coord", display_name: "协调员", role: "协调" },
  { id: "exec", display_name: "执行者", role: "执行" },
  { id: "review", display_name: "复核员", role: "复核" },
  { id: "report", display_name: "汇报员", role: "汇报" },
];

export const EFFORT_LABELS = { none: "关闭", low: "低", medium: "中", high: "高", xhigh: "超高", max: "Max" };
export const CODEX_EFFORT_LABELS = { low: "低", medium: "中", high: "高", xhigh: "极高" };

export function effortLabelFor(service, effort) {
  if (!effort) return "";
  if (service === "codex_cli") return CODEX_EFFORT_LABELS[effort] || effort;
  return EFFORT_LABELS[effort] || effort;
}

export const PHASE_LABELS = {
  direct: "直接对话",
  coordinator: "协调",
  executor: "执行",
  reviewer: "复核",
  reporter: "汇报",
};

export const ROLE_COLORS = {
  协调: "#2dd4bf",
  执行: "#60a5fa",
  复核: "#a78bfa",
  汇报: "#fb923c",
};

export const STATUS_TEXT = {
  queued: "排队中",
  running: "运行中",
  waiting_user: "待确认",
  stopped: "已停止",
  failed: "失败",
  completed: "已完成",
};

export const state = {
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
  editingQueueItem: null,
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
