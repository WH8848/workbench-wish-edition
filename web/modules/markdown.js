import { $ } from "./state.js";
import { escapeHtml } from "./utils.js";

// ---- 安全渲染器 ----

export function sanitizeHtmlTable(html) {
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

export function renderInline(text) {
  let out = escapeHtml(text);
  out = out.replace(/&lt;br\s*\/?&gt;/gi, "<br>");
  out = out.replace(/`([^`\n]+)`/g, '<code class="inline-code">$1</code>');
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a class="msg-link" href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  out = out.replace(/\[([^\]]+)\]\((file:\/\/[^\n)]+)\)/gi, (_m, label, uri) => {
    let tip = uri;
    try { tip = decodeURIComponent(uri); } catch (_) {}
    return `<a class="msg-file-link" href="#" data-file-uri="${uri}" title="点击预览或打开：${tip}">${label}</a>`;
  });
  out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
  return out;
}

export function renderMarkdownSegment(segment) {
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

export function renderContent(rawText) {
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
export function splitStreamingMarkdownBlocks(rawText) {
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
